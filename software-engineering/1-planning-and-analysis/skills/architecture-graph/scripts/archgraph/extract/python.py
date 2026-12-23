"""Python extractor: exact imports, definitions and usages via ``ast`` (never imports the code).

* **Module map.** Import roots come from ``pyproject.toml`` / ``setup.cfg`` / ``setup.py``
  (``package-dir``, ``packages.find where``, hatch ``packages``, src layout), else the first
  ancestor directory without ``__init__.py``. Project directories (those holding a
  ``pyproject.toml`` and the repo root) register every file a second time at lower priority,
  so ``from tests.helpers import x`` resolves the way pytest's rootdir does. When a dotted
  name maps to several files (monorepos), the one nearest to the importing file wins.
* **Import edges.** ``import a.b`` -> ``a/__init__.py`` and ``a/b.py``; ``from a.b import c`` ->
  ``a/b/c.py`` if ``c`` is a submodule, else ``a/b.py``. Relative imports resolve against the
  file's package. Imports under ``if TYPE_CHECKING:`` are ``type_only`` (excluded from cycles and
  blast radius); imports inside a function are ``lazy`` (excluded from pull-in).
* **Symbol edges** are resolved through the file's import table, not by global name matching:
  ``from m import f`` then ``f()`` is a use of ``f`` in ``m``; ``import m as y`` then ``y.f`` too.
  Re-exports (``from .x import F`` in ``__init__.py``) are followed to the defining file, so the
  package ``__init__`` keeps the import edge and is labelled a facade.
* ``importlib.import_module("x")`` / ``__import__("x")`` with a literal are recorded as dynamic.
* Files that the running interpreter (3.9) can't parse (``match``, PEP 695) fall back to a regex
  scan of imports and top-level definitions, and the run is marked approximate.
"""
import ast
import hashlib
import os
import re
from collections import Counter, defaultdict

LANG = "python"
EXTENSIONS = (".py", ".pyi")
MIN_SYMBOL_LEN = 1
STOP = set()
PROJECT_FILES = ("pyproject.toml", "setup.cfg", "setup.py")
IDENT = re.compile(r"^[A-Za-z_]\w*$")
ABSTRACT_BASES = {"ABC", "Protocol", "ABCMeta"}
FALLBACK_IMPORT_RE = re.compile(r"^[ \t]*(?:from[ \t]+(\.*[\w.]*)[ \t]+import[ \t]+([^\n#]+)|import[ \t]+([^\n#]+))", re.M)
FALLBACK_DEF_RE = re.compile(r"^(?:async[ \t]+)?(def|class)[ \t]+(\w+)|^([A-Za-z_]\w*)[ \t]*(?::[^=\n]+)?=(?!=)", re.M)


BUILD_SCRIPTS = ("setup.py", "noxfile.py", "fabfile.py")


def is_build_script(path):
    return os.path.basename(path) in BUILD_SCRIPTS


def is_test_path(path):
    parts = path.split("/")
    base = parts[-1]
    if base == "conftest.py" or base.startswith("test_") or re.search(r"_tests?\.pyi?$", base):
        return True
    return any(p in ("tests", "test", "testing") for p in parts[:-1])


# --------------------------------------------------------------------------- project config
def _read(repo, f):
    try:
        with open(os.path.join(repo, f), errors="ignore") as fh:
            return fh.read()
    except OSError:
        return ""


def declared_roots(repo, tracked, tracked_dirs):
    """Import roots declared by packaging files: {root_dir: source}."""
    roots = {}

    def add(d, src):
        d = os.path.normpath(d)
        d = "" if d == "." else d
        if (d == "" or d in tracked_dirs) and d not in roots:
            roots[d] = src

    for f in tracked:
        base = os.path.basename(f)
        if base not in PROJECT_FILES:
            continue
        p = os.path.dirname(f)
        text = _read(repo, f)
        for m in re.finditer(r'package[-_]dir\s*=\s*\{[^}]*?["\']{2}\s*[:=]\s*["\']([^"\']+)["\']', text):
            add(os.path.join(p, m.group(1)), base)
        for m in re.finditer(r"package_dir\s*=\s*\n?\s*=\s*(\S+)", text):  # setup.cfg "package_dir = =src"
            add(os.path.join(p, m.group(1)), base)
        for m in re.finditer(r"\bwhere\s*=\s*\[([^\]]*)\]", text):
            for w in re.findall(r'["\']([^"\']+)["\']', m.group(1)):
                add(os.path.join(p, w), base)
        for m in re.finditer(r"\bpackages\s*=\s*\[([^\]]*)\]", text):  # hatch / scikit-build wheel.packages
            for w in re.findall(r'["\']([^"\']+/[^"\']+)["\']', m.group(1)):
                add(os.path.join(p, os.path.dirname(w)), base)
        src = os.path.join(p, "src") if p else "src"
        if src in tracked_dirs:
            add(src, "src-layout")
    return roots


def console_scripts(repo, tracked):
    """Modules named by [project.scripts] / console_scripts entry points: {module: [script names]}."""
    out = defaultdict(list)
    for f in tracked:
        if os.path.basename(f) not in PROJECT_FILES:
            continue
        text = _read(repo, f)
        sec = re.search(r"(?ms)^\[(?:project\.scripts|project\.gui-scripts|tool\.poetry\.scripts)\]\s*\n(.*?)(?=^\[|\Z)", text)
        if sec:
            for name, target in re.findall(r'(?m)^\s*["\']?([\w.\-]+)["\']?\s*=\s*["\']([\w.]+):', sec.group(1)):
                out[target].append(name)
        for name, target in re.findall(r'["\']([\w.\-]+)\s*=\s*([\w.]+):\w+', text):
            if "console_scripts" in text:
                out[target].append(name)
    return out


# --------------------------------------------------------------------------- AST walk
class _FileScan:
    """Everything the extractor needs from one parsed file."""

    def __init__(self):
        self.imports = []      # (kind, module, names, level, line, text, type_only, lazy); kind: import|from
        self.defs = []         # {"name", "kind", "line", ["hash"]}
        self.all = None        # __all__ if literal
        self.names = []        # (name, line): Name loads
        self.attrs = []        # ([base, a1, a2, ...], line): attribute chains on a Name
        self.classes = []      # (cls, [base chains], line)
        self.dynamic = []      # (module string, line)
        self.abstract = False
        self.main_guard = False
        self.local_names = set()


def _is_type_checking(test):
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or \
           (isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING")


def _chain(node):
    """``a.b.c`` -> ["a", "b", "c"]; None if the base isn't a plain name."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return parts[::-1]
    return None


def _hash(node):
    try:
        body = ast.dump(ast.Module(body=node.body, type_ignores=[]), annotate_fields=False)
    except Exception:  # pragma: no cover
        return None
    return hashlib.sha1(body.encode()).hexdigest()[:12]


def scan_ast(tree, lines):
    s = _FileScan()

    def line_text(n):
        return lines[n - 1].strip() if 0 < n <= len(lines) else ""

    def visit(node, type_only, lazy, top):
        for child in ast.iter_child_nodes(node):
            handle(child, type_only, lazy, top)

    def add_def(name, kind, line, node=None):
        d = {"name": name, "kind": kind, "line": line}
        if node is not None and kind == "func":
            h = _hash(node)
            if h:
                d["hash"] = h
        s.defs.append(d)

    def handle(n, type_only, lazy, top):
        if isinstance(n, ast.Import):
            s.imports.append(("import", None, [(a.name, a.asname) for a in n.names], 0, n.lineno,
                              line_text(n.lineno), type_only, lazy))
            return
        if isinstance(n, ast.ImportFrom):
            s.imports.append(("from", n.module or "", [(a.name, a.asname) for a in n.names], n.level or 0,
                              n.lineno, line_text(n.lineno), type_only, lazy))
            return
        if isinstance(n, ast.If) and _is_type_checking(n.test):
            for c in n.body:
                handle(c, True, lazy, top)
            for c in n.orelse:
                handle(c, type_only, lazy, top)
            return
        if isinstance(n, ast.If) and top and _is_main_guard(n.test):
            s.main_guard = True
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if top:
                add_def(n.name, "func", n.lineno, n)
            for d in n.decorator_list:
                ch = _chain(d.func if isinstance(d, ast.Call) else d)
                if ch and ch[-1] in ("abstractmethod", "abstractproperty"):
                    s.abstract = True
            for d in n.decorator_list:
                handle(d, type_only, lazy, False)
            for a in (n.args.defaults + n.args.kw_defaults):
                if a is not None:
                    handle(a, type_only, lazy, False)
            for a in _arg_annotations(n):
                handle(a, type_only, lazy, False)
            for c in n.body:
                handle(c, type_only, True, False)
            return
        if isinstance(n, ast.ClassDef):
            if top:
                add_def(n.name, "class", n.lineno)
            bases = []
            for b in n.bases:
                ch = _chain(b.value if isinstance(b, ast.Subscript) else b)
                if ch:
                    bases.append(ch)
                    if ch[-1] in ABSTRACT_BASES:
                        s.abstract = True
            for k in n.keywords:
                ch = _chain(k.value)
                if k.arg == "metaclass" and ch and ch[-1] == "ABCMeta":
                    s.abstract = True
            s.classes.append((n.name, bases, n.lineno, top))
            for d in n.decorator_list + n.bases + [k.value for k in n.keywords]:
                handle(d, type_only, lazy, False)
            for c in n.body:
                handle(c, type_only, lazy, False)
            return
        if top and isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = n.targets if isinstance(n, ast.Assign) else [n.target]
            for t in targets:
                for el in (t.elts if isinstance(t, (ast.Tuple, ast.List)) else [t]):
                    if isinstance(el, ast.Name):
                        if el.id == "__all__" and isinstance(n.value, (ast.List, ast.Tuple)):
                            s.all = [e.value for e in n.value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
                        elif el.id != "__all__" and not isinstance(n, ast.AugAssign):
                            add_def(el.id, "const", n.lineno)
        if isinstance(n, ast.Call):
            ch = _chain(n.func)
            if ch and ((ch[-1] == "import_module" and (len(ch) == 1 or ch[-2] == "importlib")) or ch == ["__import__"]):
                if n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str):
                    s.dynamic.append((n.args[0].value, n.lineno))
                else:
                    s.dynamic.append((None, n.lineno))
        if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load):
            ch = _chain(n)
            if ch:
                s.attrs.append((ch, n.lineno))
                return  # the base Name is accounted for by the chain
        if isinstance(n, ast.Name):
            if isinstance(n.ctx, ast.Load):
                s.names.append((n.id, n.lineno))
            elif not top:
                s.local_names.add(n.id)
            return
        # module-level if/try/with/for bodies still define module-level names
        nested_top = top and isinstance(n, (ast.If, ast.Try, ast.With, ast.For, ast.While)) or \
            (top and type(n).__name__ in ("TryStar", "AsyncWith", "AsyncFor"))
        visit(n, type_only, lazy, nested_top)

    for n in tree.body:
        handle(n, False, False, True)
    return s


def _arg_annotations(fn):
    a = fn.args
    out = [x.annotation for x in a.args + a.kwonlyargs + getattr(a, "posonlyargs", []) if x.annotation is not None]
    for x in (a.vararg, a.kwarg):
        if x is not None and x.annotation is not None:
            out.append(x.annotation)
    if fn.returns is not None:
        out.append(fn.returns)
    return out


def _is_main_guard(test):
    return (isinstance(test, ast.Compare) and isinstance(test.left, ast.Name) and test.left.id == "__name__"
            and any(isinstance(c, ast.Constant) and c.value == "__main__" for c in test.comparators))


def scan_regex(text):
    """Fallback for files the interpreter can't parse: imports and top-level definitions only."""
    s = _FileScan()
    lines = text.splitlines()
    for m in FALLBACK_IMPORT_RE.finditer(text):
        line = text.count("\n", 0, m.start()) + 1
        lazy = bool(re.match(r"[ \t]+", m.group(0)))
        if m.group(3):
            names = [(x.split(" as ")[0].strip(), None) for x in m.group(3).split(",")]
            s.imports.append(("import", None, [n for n in names if n[0]], 0, line, lines[line - 1].strip(), False, lazy))
        else:
            mod = m.group(1)
            level = len(mod) - len(mod.lstrip("."))
            names = [(x.split(" as ")[0].strip(" ()\\"), None) for x in m.group(2).split(",")]
            s.imports.append(("from", mod.lstrip("."), [n for n in names if n[0]], level, line,
                              lines[line - 1].strip(), False, lazy))
    for m in FALLBACK_DEF_RE.finditer(text):
        line = text.count("\n", 0, m.start()) + 1
        if m.group(2):
            s.defs.append({"name": m.group(2), "kind": "func" if m.group(1) == "def" else "class", "line": line})
        elif m.group(3) and m.group(3) != "__all__":
            s.defs.append({"name": m.group(3), "kind": "const", "line": line})
    tokens = re.findall(r"\b[A-Za-z_]\w*\b", re.sub(r"(?m)^[ \t]*(from|import)[ \t][^\n]*", "", text))
    s.names = [(t, 0) for t in tokens]
    s.main_guard = bool(re.search(r"(?m)^if\s+__name__\s*==\s*['\"]__main__['\"]", text))
    return s


def count_loc(text, tree):
    """Non-blank lines that aren't comments or docstrings."""
    doc = set()
    if tree is not None:
        for n in ast.walk(tree):
            if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body:
                first = n.body[0]
                if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                    end = getattr(first, "end_lineno", first.lineno)
                    doc.update(range(first.lineno, end + 1))
    return sum(1 for i, line in enumerate(text.splitlines(), 1)
               if line.strip() and not line.lstrip().startswith("#") and i not in doc)


# --------------------------------------------------------------------------- extractor
class Extractor:
    lang = LANG
    method = "exact (ast), import-table name resolution; see languages/python.md"
    extensions = EXTENSIONS
    min_symbol_len = MIN_SYMBOL_LEN
    stop = STOP

    def __init__(self, repo, files, all_tracked, config, scope):
        self.repo, self.files, self.config, self.scope = repo, files, config, scope
        self.scope_set = set(files)
        self.repo_py = [f for f in all_tracked if f.endswith(EXTENSIONS)]
        tracked_dirs = set()
        for f in all_tracked:
            d = os.path.dirname(f)
            while d and d not in tracked_dirs:
                tracked_dirs.add(d)
                d = os.path.dirname(d)
        self.pkg_dirs = {os.path.dirname(f) for f in self.repo_py if os.path.basename(f) in ("__init__.py", "__init__.pyi")}
        self.roots = declared_roots(repo, all_tracked, tracked_dirs)
        self.project_dirs = sorted({os.path.dirname(f) for f in all_tracked if os.path.basename(f) in PROJECT_FILES} | {""})
        self.scripts = console_scripts(repo, all_tracked)
        self.errors = []
        self.fallback = []
        self.scans = {}
        self.module_of = {}            # file -> primary dotted name
        self.index = defaultdict(list)  # dotted name -> [(priority, file)]
        self.top_packages = set()
        for f in self.repo_py:
            for prio, name in self._module_names(f):
                self.index[name].append((prio, f))
                if prio == 0:
                    self.module_of.setdefault(f, name)
                    self.top_packages.add(name.split(".")[0])
        self.symbol_uses = []
        self.inherit_uses = []
        self.imported = defaultdict(list)  # file -> [(absolute dotted module, line, text)] for crosslang

    # ---- module map
    def _module_names(self, f):
        base = os.path.basename(f)
        stem = re.sub(r"\.pyi?$", "", base)
        d = os.path.dirname(f)
        out = []
        primary = None
        for r in sorted(self.roots, key=len, reverse=True):
            if r == "" or d == r or d.startswith(r + "/"):
                rel = os.path.relpath(d, r) if r else d
                parts = [] if rel in (".", "") else rel.split("/")
                primary = parts
                break
        if primary is None:
            parts = []
            x = d
            while x and x in self.pkg_dirs:
                parts.insert(0, os.path.basename(x))
                x = os.path.dirname(x)
            primary = parts
        names = []
        mod = primary + ([] if stem == "__init__" else [stem])
        if mod and all(IDENT.match(p) for p in mod):
            names.append((0, ".".join(mod)))
        for p in self.project_dirs:
            if p == "" or d == p or d.startswith(p + "/"):
                rel = os.path.relpath(d, p) if p else d
                parts = [] if rel in (".", "") else rel.split("/")
                mod2 = parts + ([] if stem == "__init__" else [stem])
                if mod2 and all(IDENT.match(x) for x in mod2) and (0, ".".join(mod2)) not in names:
                    out.append((1, ".".join(mod2)))
        return names + out

    def lookup(self, name, near):
        """File for dotted module ``name``, preferring primary names, then .py over .pyi, then proximity."""
        cands = self.index.get(name)
        if not cands:
            return None
        best = min(p for p, _ in cands)
        files = [f for p, f in cands if p == best]
        if len(files) > 1:
            files.sort(key=lambda f: (-_common_prefix(f, near), f.endswith(".pyi"), f))
        return files[0]

    def package_of(self, f):
        name = self.module_of.get(f)
        if name is None:
            return None
        if re.match(r"__init__\.pyi?$", os.path.basename(f)):
            return name
        return name.rpartition(".")[0]

    # ---- language hooks
    def label(self, f):
        name = self.module_of.get(f)
        if not name:
            return f
        tail = "/".join(name.split(".")) + ("/" + os.path.basename(f) if re.match(r"__init__\.pyi?$", os.path.basename(f))
                                            else os.path.splitext(f)[1])
        return tail

    def owner_ok(self, f, role):
        return role != "test"

    def classify(self, f):
        if is_test_path(f):
            return "test"
        base = os.path.basename(f)
        if re.search(r"_pb2(_grpc)?\.pyi?$", base) or base in ("_version.py", "version.py") and "generated" in _read(self.repo, f)[:300].lower():
            return "generated"
        return None

    def default_component(self, f):
        name = self.module_of.get(f)
        if name:
            parts = name.split(".")
            pkg = parts if re.match(r"__init__\.pyi?$", os.path.basename(f)) else parts[:-1]
            if pkg:
                return "/".join(pkg[:2])
        parts = f.split("/")[:-1]
        return "/".join(parts[:2]) if parts else "(root)"

    def meta(self):
        return {"roots": [{"dir": d or ".", "source": s} for d, s in sorted(self.roots.items())],
                "project_dirs": [d or "." for d in self.project_dirs],
                "fallback_files": self.fallback}

    # ---- extraction
    def _parse(self, f):
        text = _read(self.repo, f)
        tree = None
        try:
            tree = ast.parse(text, filename=f, type_comments=False)
            scan = scan_ast(tree, text.splitlines())
        except (SyntaxError, ValueError, RecursionError) as e:
            scan = scan_regex(text)
            self.fallback.append(f)
            self.errors.append({"file": f, "error": "ast.parse failed (%s); regex fallback used" % type(e).__name__,
                                "recovered": True})
        return text, tree, scan

    def extract(self, nodes, roles):
        imports, defs_by_file, inherits, unresolved = [], {}, [], []
        bindings = {}
        for f in self.files:
            text, tree, scan = self._parse(f)
            self.scans[f] = scan
            node = nodes[f]
            node.loc = count_loc(text, tree)
            base = os.path.basename(f)
            node.kind = ("package" if re.match(r"__init__\.pyi?$", base) else "stub" if f.endswith(".pyi") else "module")
            node.defs = scan.defs
            defs_by_file[f] = scan.defs
            ext = Counter()
            b = {}
            for kind, module, names, level, line, text_, type_only, lazy in scan.imports:
                attrs = {}
                if type_only:
                    attrs["type_only"] = True
                if lazy:
                    attrs["lazy"] = True
                ev = {"line": line, "text": text_[:160]}
                targets, bound = self._resolve_import(f, kind, module, names, level, line)
                if kind == "import":
                    for name, _ in names:
                        self.imported[f].append((name, line, text_[:160]))
                else:
                    base_mod = self._abs_base(f, module, level)
                    if base_mod:
                        self.imported[f].append((base_mod, line, text_[:160]))
                        for name, _ in names:
                            if name != "*":
                                self.imported[f].append((base_mod + "." + name, line, text_[:160]))
                for tgt in targets:
                    if tgt is None:
                        continue
                    if tgt[0] == "ext":
                        ext[tgt[1]] += 1
                        if tgt[1] in self.top_packages or level:
                            unresolved.append({"file": f, "include": tgt[2], "line": line})
                    elif tgt[1] != f:
                        if tgt[1] in self.scope_set:
                            imports.append((f, tgt[1], ev, attrs))
                        else:
                            ext["<out-of-scope>"] += 1
                for name, val in bound.items():
                    if name not in b or not type_only:
                        b[name] = val
            for mod, line in scan.dynamic:
                node.flags.setdefault("dynamic_imports", []).append(
                    {"line": line, "module": mod, "resolved": self.lookup(mod, f) if mod else None})
            node.external = dict(ext)
            bindings[f] = b
            if scan.abstract:
                node.flags["abstract"] = True
            entry = []
            mod = self.module_of.get(f)
            if scan.main_guard:
                entry.append("main-guard")
            if base == "__main__.py":
                entry.append("dunder-main")
            if mod and mod in self.scripts:
                entry.append("console-script")
            if entry:
                node.flags["entry"] = entry
            if scan.all is not None:
                node.flags["all"] = scan.all[:50]
            for cls, bases, line, top in scan.classes:
                if top:
                    for ch in bases:
                        inherits.append((f, cls, ch[-1]))
        self.bindings = bindings
        self._resolve_symbols(nodes)
        return {"imports": imports, "defs": defs_by_file, "inherits": inherits, "namespaces": [],
                "unresolved": unresolved}

    def _abs_base(self, f, module, level):
        if not level:
            return module
        pkg = self.package_of(f)
        if pkg is None:
            # not inside a known package: relative to the directory
            return None
        parts = pkg.split(".") if pkg else []
        if level - 1 > len(parts):
            return None
        parts = parts[:len(parts) - (level - 1)]
        if module:
            parts += module.split(".")
        return ".".join(parts)

    def _resolve_import(self, f, kind, module, names, level, line=0):
        """Return (targets, bindings) where targets are ("file", path) | ("ext", top, text)."""
        targets, bound = [], {}
        if kind == "import":
            for name, asname in names:
                parts = name.split(".")
                found = False
                for i in range(1, len(parts) + 1):
                    p = self.lookup(".".join(parts[:i]), f)
                    if p:
                        targets.append(("file", p))
                        found = True
                if not found:
                    targets.append(("ext", parts[0], name))
                if asname:
                    bound[asname] = ("mod", name, line)
                else:
                    bound[parts[0]] = ("mod", parts[0], line)
            return targets, bound
        base = self._abs_base(f, module, level)
        if base is None:
            targets.append(("ext", "." * level + (module or ""), "." * level + (module or "")))
            return targets, bound
        base_file = self.lookup(base, f) if base else None
        any_found = bool(base_file)
        for name, asname in names:
            if name == "*":
                if base_file:
                    targets.append(("file", base_file))
                    bound.setdefault("*", []).append(base)
                continue
            sub = (base + "." + name) if base else name
            sub_file = self.lookup(sub, f)
            if sub_file:
                targets.append(("file", sub_file))
                bound[asname or name] = ("mod", sub, line)
                any_found = True
            elif base_file:
                targets.append(("file", base_file))
                bound[asname or name] = ("name", base, name, line)
        if not any_found:
            top = base.split(".")[0] if base else "."
            targets.append(("ext", top, "." * level + (module or "")))
        return targets, bound

    # ---- symbol resolution through import tables
    def _defines(self, f):
        scan = self.scans.get(f)
        return {d["name"] for d in scan.defs} if scan else set()

    def _resolve_name(self, module, name, near, depth=0):
        """Where is ``module.name`` defined? -> ("def", file, name) | ("mod", dotted) | None."""
        if depth > 8:
            return None
        sub = module + "." + name if module else name
        if self.lookup(sub, near):
            return ("mod", sub)
        f = self.lookup(module, near)
        if not f:
            return None
        if f not in self.scans:  # out of scope: the edge goes to the import target only
            return ("def", f, name)
        if name in self._defines(f):
            return ("def", f, name)
        b = self.bindings.get(f, {})
        val = b.get(name)
        if val:
            if val[0] == "mod":
                return ("mod", val[1])
            return self._resolve_name(val[1], val[2], f, depth + 1) or ("def", f, name)
        for star in b.get("*", []):
            sf = self.lookup(star, f)
            if sf and (name in self._defines(sf) or name in self.bindings.get(sf, {})):
                return self._resolve_name(star, name, f, depth + 1)
        return ("def", f, name)

    def _resolve_symbols(self, nodes):
        uses = []
        facade = Counter()
        for f in self.files:
            scan = self.scans[f]
            b = self.bindings.get(f, {})
            local = self._defines(f)
            star_mods = b.get("*", [])
            star_names = {}
            for sm in star_mods:
                sf = self.lookup(sm, f)
                if sf and sf in self.scans:
                    pub = self.scans[sf].all
                    for d in (pub if pub is not None else [x["name"] for x in self.scans[sf].defs if not x["name"].startswith("_")]):
                        star_names.setdefault(d, sm)

            def resolve_head(name):
                if name in local:
                    return None
                val = b.get(name)
                if val is None and name in star_names:
                    val = ("name", star_names[name], name)
                return val

            def emit(r, line):
                if r and r[0] == "def" and r[1] != f:
                    uses.append((f, r[1], r[2], line))

            for name, line in scan.names:
                val = resolve_head(name)
                if val is None:
                    continue
                if val[0] == "name":
                    emit(self._resolve_name(val[1], val[2], f), line)
            for ch, line in scan.attrs:
                val = resolve_head(ch[0])
                if val is None:
                    continue
                if val[0] == "name":
                    r = self._resolve_name(val[1], val[2], f)
                    if r is None or r[0] == "def":
                        emit(r, line)
                        continue
                    cur = r[1]
                else:
                    cur = val[1]
                for part in ch[1:]:
                    r = self._resolve_name(cur, part, f)
                    if r is None:
                        break
                    if r[0] == "mod":
                        cur = r[1]
                        continue
                    emit(r, line)
                    break
            # re-exports are uses: names in __all__, and public names an __init__ imports
            is_init = nodes[f].kind == "package"
            exported = set(scan.all or [])
            for name, val in b.items():
                if name == "*" or not (name in exported or (is_init and not name.startswith("_"))):
                    continue
                if val[0] == "name":
                    emit(self._resolve_name(val[1], val[2], f), val[3])
                else:
                    tgt = self.lookup(val[1], f)
                    if tgt and tgt != f and (is_init or name in exported):
                        uses.append((f, tgt, name, val[2]))
            for cls, bases, line, top in scan.classes:
                if not top:
                    continue
                for ch in bases:
                    r = self._resolve_chain(f, ch, local, resolve_head)
                    if r and r[0] == "def" and r[1] != f:
                        self.inherit_uses.append((f, r[1], cls, ch[-1]))
            # facade: __init__ files re-exporting names defined elsewhere
            if nodes[f].kind == "package":
                re_exported = [n for n, v in b.items() if n != "*" and v[0] == "name"]
                if re_exported:
                    facade[f] = len(re_exported)
        for f, c in facade.items():
            nodes[f].flags["facade"] = c
        self.symbol_uses = uses

    def _resolve_chain(self, f, ch, local, resolve_head):
        if ch[0] in local and len(ch) == 1:
            return None
        val = resolve_head(ch[0])
        if val is None:
            return None
        if val[0] == "name":
            r = self._resolve_name(val[1], val[2], f)
            if len(ch) == 1 or r is None or r[0] == "def":
                return r
            cur = r[1]
        else:
            cur = val[1]
        for part in ch[1:]:
            r = self._resolve_name(cur, part, f)
            if r is None or r[0] == "def":
                return r
            cur = r[1]
        return None

    @property
    def approximate(self):
        return "regex fallback for %d file(s) the ast parser rejected" % len(self.fallback) if self.fallback else False

    # exact resolution: extract/__init__.py uses these instead of name matching
    def resolved_symbols(self):
        return self.symbol_uses

    def resolved_inherits(self):
        return self.inherit_uses

    def usages(self, f, names, namespaces):  # pragma: no cover - not used (resolved_symbols)
        return Counter(), {}


def _common_prefix(a, b):
    pa, pb = a.split("/"), b.split("/")
    n = 0
    for x, y in zip(pa, pb):
        if x != y:
            break
        n += 1
    return n
