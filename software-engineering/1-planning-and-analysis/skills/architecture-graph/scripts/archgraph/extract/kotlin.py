"""Kotlin extractor: packages, imports, top-level declarations, usages, Gradle modules.

* **Module map:** ``package a.b`` declarations map (package, name) to files; directories are a hint
  only. ``import a.b.C`` resolves to the file(s) declaring top-level ``C`` in ``a.b`` (nested
  ``a.b.Outer.Inner`` falls back to ``Outer``); ``import a.b.*`` makes the package's names visible;
  ``import x as y`` binds an alias.
* **Same-package references need no import.** They are the main source of hidden edges, so files
  carry ``flags.shared_namespace = "kt:<package>"``: such uses count as dependencies for impact
  (see metrics.py) but are never "missing imports".
* **Definitions:** top-level ``class``/``interface``/``object``/``enum class``/``data class``/
  ``sealed``/``annotation class``, ``fun`` (extension ``fun Foo.bar(`` is ``bar`` with receiver
  ``Foo``), ``val``/``var``, ``typealias``. Members are excluded by brace depth.
* **Usages:** identifiers after stripping comments and string text (``${...}`` template code is kept)
  and import/package lines. ``.name`` member access counts only for visible extension functions.
* **Gradle:** ``settings.gradle(.kts)`` ``include(...)`` gives modules (components); each module's
  ``project(":x")`` dependencies are recorded so undeclared cross-module imports can be flagged.
* **Generated code:** imports under the repo's own root namespace with no source in the repo (jOOQ,
  Smithy codegen) are grouped as ``generated:<prefix>`` externals, never "unresolved".
"""
import bisect
import os
import re
from collections import Counter, defaultdict

LANG = "kotlin"
EXTENSIONS = (".kt",)
MIN_SYMBOL_LEN = 1
STOP = set()
LARGE_MODULE = 40

PACKAGE_RE = re.compile(r"^[ \t]*package[ \t]+([\w.`]+)", re.M)
IMPORT_RE = re.compile(r"^[ \t]*import[ \t]+([\w.`]+?)(\.\*)?(?:[ \t]+as[ \t]+(\w+))?[ \t]*;?[ \t]*$", re.M)
HEADER_LINE_RE = re.compile(r"^[ \t]*(?:package|import)[ \t][^\n]*", re.M)
TYPE_RE = re.compile(r"(?<!::)\b(?:(fun)\s+)?(class|interface|object|typealias)\s+([A-Za-z_]\w*)")
GENERIC = r"<(?:[^<>]|<(?:[^<>]|<[^<>]*>)*>)*>"
FUN_RE = re.compile(r"\bfun\s+(?:" + GENERIC + r"\s*)?(?:([\w.<>?,* ]+?)\.)?([A-Za-z_]\w*|`[^`]+`)\s*\(")
PROP_RE = re.compile(r"\b(?:val|var)\s+(?:" + GENERIC + r"\s*)?(?:([\w.<>?,* ]+?)\.)?([A-Za-z_]\w*)\b")
ABSTRACT_RE = re.compile(r"\b(?:interface|abstract\s+class|sealed\s+(?:class|interface))\b")
IDENT_RE = re.compile(r"`[^`\n]+`|[A-Za-z_]\w*")
DECL_KEYWORDS = {"fun", "class", "interface", "object", "val", "var", "typealias", "package", "import"}
ENTRY_PATTERNS = [(re.compile(r"(?m)^fun\s+main\s*\("), "main"),
                  (re.compile(r"@SpringBootApplication\b"), "spring-boot"),
                  (re.compile(r"@(?:Rest)?Controller\b"), "controller")]


def is_test_path(path):
    return bool(re.search(r"(^|/)src/(test|testFixtures|integrationTest|[A-Za-z]*[Tt]est[A-Za-z]*)/", path))


# --------------------------------------------------------------------------- lexing
def strip_kotlin(src):
    """(code, strings): comments removed, string text blanked (template code kept), lines kept.

    ``strings`` holds (line, literal) with templates replaced by ``{}``.
    """
    out, strings = [], []
    i, n, line = 0, len(src), 1

    def template(j, buf):
        """Copy ``${ ... }`` contents starting after ``${`` at j; return index after ``}``."""
        depth = 1
        while j < n and depth:
            c = src[j]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if not depth:
                    break
            buf.append(c)
            j += 1
        return j + 1

    while i < n:
        c = src[i]
        if c == "/" and src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
        elif c == "/" and src.startswith("/*", i):
            depth, j = 1, i + 2
            while j < n and depth:
                if src.startswith("/*", j):
                    depth += 1
                    j += 2
                elif src.startswith("*/", j):
                    depth -= 1
                    j += 2
                else:
                    j += 1
            out.append("\n" * src.count("\n", i, j))
            line += src.count("\n", i, j)
            i = j
        elif c == '"':
            raw = src.startswith('"""', i)
            j = i + (3 if raw else 1)
            lit, code = [], []
            start_line = line
            while j < n:
                if raw and src.startswith('"""', j):
                    j += 3
                    while j < n and src[j] == '"':
                        j += 1
                    break
                ch = src[j]
                if not raw and ch == '"':
                    j += 1
                    break
                if not raw and ch == "\\":
                    lit.append(src[j:j + 2])
                    j += 2
                    continue
                if not raw and ch == "\n":
                    break
                if ch == "$" and j + 1 < n and src[j + 1] == "{":
                    code.append(" ")
                    j = template(j + 2, code)
                    code.append(" ")
                    lit.append("{}")
                    continue
                if ch == "$" and j + 1 < n and (src[j + 1].isalpha() or src[j + 1] == "_"):
                    m = re.match(r"[A-Za-z_]\w*", src[j + 1:])
                    code.append(" " + m.group(0) + " ")
                    lit.append("{}")
                    j += 1 + len(m.group(0))
                    continue
                if ch == "\n":
                    line += 1
                lit.append(ch)
                j += 1
            strings.append((start_line, "".join(lit)))
            body = "".join(code).replace("\n", " ")
            out.append('""' + body + "\n" * src.count("\n", i, j))
            i = j
        elif c == "'":
            m = re.match(r"'(?:\\u[0-9a-fA-F]{4}|\\.|[^'\\\n])'", src[i:i + 8])
            if m:
                out.append("''")
                i += len(m.group(0))
            else:
                out.append(c)
                i += 1
        else:
            if c == "\n":
                line += 1
            out.append(c)
            i += 1
    return "".join(out), strings


def depth0_text(code):
    """Blank everything inside {} and () (keeping the brackets and newlines): top-level view."""
    out = []
    brace = paren = 0
    for ch in code:
        if ch == "{":
            out.append(ch if brace == 0 and paren == 0 else " ")
            brace += 1
            continue
        if ch == "}":
            brace = max(0, brace - 1)
            out.append(ch if brace == 0 and paren == 0 else " ")
            continue
        if brace == 0 and ch == "(":
            out.append(ch if paren == 0 else " ")
            paren += 1
            continue
        if brace == 0 and ch == ")":
            paren = max(0, paren - 1)
            out.append(ch if paren == 0 else " ")
            continue
        out.append(ch if (brace == 0 and paren == 0) or ch == "\n" else " ")
    return "".join(out)


def split_top(text, sep=","):
    out, cur, depth = [], [], 0
    for ch in text:
        if ch in "<(":
            depth += 1
        elif ch in ">)":
            depth -= 1
        if ch == sep and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return out


def scan_definitions(code):
    """Top-level (defs, inherits, abstract). defs: (name, kind, offset, receiver)."""
    top = depth0_text(code)
    defs, inherits = [], []
    for m in TYPE_RE.finditer(top):
        kind = "alias" if m.group(2) == "typealias" else "class"
        defs.append((m.group(3), kind, m.start(3), None))
        if kind != "class":
            continue
        # header up to the body or the next declaration: "class X(...) : Base(...), Iface {"
        rest = top[m.end(3):]
        stop = re.search(r"[{\n]\s*(?:@|\b(?:class|interface|object|fun|val|var|typealias|enum|data|sealed|"
                         r"abstract|open|private|internal|public)\b)|\{|$", rest)
        header = rest[:stop.start()] if stop else rest
        header = re.sub(r"^\s*<[^>]*>", "", header)
        header = re.sub(r"^[^:(]*\(\s*\)", "", header, count=1)  # primary constructor
        cm = re.search(r"(?<!:):(?!:)(.*)", header, re.S)
        if cm:
            body = re.split(r"\bwhere\b", cm.group(1))[0]
            for b in split_top(body):
                b = re.sub(r"\bby\b.*", "", b, flags=re.S)
                b = re.sub(r"[(<].*", "", b.strip(), flags=re.S).strip()
                if re.match(r"^[A-Za-z_][\w.]*$", b):
                    inherits.append((m.group(3), b))
    for m in FUN_RE.finditer(top):
        name = m.group(2).strip("`")
        recv = (m.group(1) or "").strip() or None
        defs.append((name, "ext-func" if recv else "func", m.start(2), recv))
    for m in PROP_RE.finditer(top):
        recv = (m.group(1) or "").strip() or None
        defs.append((m.group(2), "ext-val" if recv else "const", m.start(2), recv))
    return defs, inherits, bool(ABSTRACT_RE.search(top))


# --------------------------------------------------------------------------- gradle
def _read(repo, f):
    try:
        with open(os.path.join(repo, f), errors="ignore") as fh:
            return fh.read()
    except OSError:
        return ""


def gradle_modules(repo, tracked):
    """{module dir: {"name", "path", "deps": [module dirs]}} from settings.gradle(.kts) and build files."""
    tracked_set = set(tracked)
    tracked_dirs = set()
    for f in tracked:
        d = os.path.dirname(f)
        while d and d not in tracked_dirs:
            tracked_dirs.add(d)
            d = os.path.dirname(d)
    modules = {}
    for s in tracked:
        if os.path.basename(s) not in ("settings.gradle", "settings.gradle.kts"):
            continue
        root = os.path.dirname(s)
        text = re.sub(r"//[^\n]*", "", _read(repo, s))
        rm = re.search(r"rootProject\.name\s*=\s*[\"']([^\"']+)[\"']", text)
        rname = rm.group(1) if rm else (os.path.basename(root) or "root")
        dirs = {}
        for m in re.finditer(r"\binclude\s*\(?([^)\n]*)\)?", text):
            for p in re.findall(r"[\"']([^\"']+)[\"']", m.group(1)):
                p = p.lstrip(":")
                dirs[p] = os.path.normpath(os.path.join(root, p.replace(":", "/")))
        for m in re.finditer(r"project\(\s*[\"']:?([^\"']+)[\"']\s*\)\.projectDir\s*=\s*file\(\s*[\"']([^\"']+)[\"']", text):
            dirs[m.group(1)] = os.path.normpath(os.path.join(root, m.group(2)))
        for p, d in dirs.items():
            if d in tracked_dirs:
                modules[d] = {"name": "%s:%s" % (rname, p), "path": ":" + p, "root": root, "deps": []}
        if root not in modules and (os.path.join(root, "build.gradle.kts") in tracked_set
                                    or os.path.join(root, "build.gradle") in tracked_set):
            modules[root or "."] = {"name": rname, "path": ":", "root": root, "deps": []}
    by_path = {(m["root"], m["path"]): d for d, m in modules.items()}
    for d, mod in modules.items():
        for b in ("build.gradle.kts", "build.gradle"):
            bf = os.path.join(d, b) if d != "." else b
            if bf not in tracked_set:
                continue
            text = re.sub(r"//[^\n]*", "", _read(repo, bf))
            for m in re.finditer(r"\b(\w+)\s*\(\s*(?:testFixtures\(\s*)?project\(\s*[\"'](:[^\"']*)[\"']", text):
                tgt = by_path.get((mod["root"], m.group(2)))
                if tgt and tgt != d:
                    mod["deps"].append([tgt, m.group(1)])
    return modules


# --------------------------------------------------------------------------- extractor
class Extractor:
    lang = LANG
    method = "regex over comment/string-stripped Kotlin, brace-depth scoping, package-aware resolution; see languages/kotlin.md"
    extensions = EXTENSIONS
    min_symbol_len = MIN_SYMBOL_LEN
    stop = STOP

    def __init__(self, repo, files, all_tracked, config, scope):
        self.repo, self.files, self.config, self.scope = repo, files, config, scope
        self.scope_set = set(files)
        self.errors = []
        self.modules = gradle_modules(repo, all_tracked)
        self.module_dirs = sorted(self.modules, key=len, reverse=True)
        self.data = {}
        self.symbol_uses, self.inherit_uses = [], []
        self.resource_strings = {}
        self.generated = Counter()
        self._component = {}

    def module_of(self, f):
        for d in self.module_dirs:
            if d == "." or f.startswith(d + "/"):
                return d
        return None

    def label(self, f):
        d = self.module_of(f)
        if d is None:
            return f
        return "%s/%s" % (self.modules[d]["name"], os.path.basename(f))

    def owner_ok(self, f, role):
        return True

    def classify(self, f):
        if is_test_path(f):
            return "test"
        if re.search(r"(^|/)(build|generated)/", f):
            return "generated"
        return None

    def default_component(self, f):
        if f in self._component:
            return self._component[f]
        d = self.module_of(f)
        return self.modules[d]["name"] if d else ("/".join(f.split("/")[:2]) or "(root)")

    def meta(self):
        return {"modules": [{"dir": d, "name": m["name"], "deps": m["deps"]} for d, m in sorted(self.modules.items())],
                "generated": dict(self.generated.most_common())}

    # ---- extraction
    def extract(self, nodes, roles):
        pkg_files = defaultdict(list)
        decl = defaultdict(list)         # (package, name) -> files
        ext_funcs = defaultdict(list)    # (package, name) -> files, extension functions/properties
        for f in self.files:
            raw = _read(self.repo, f)
            code, strings = strip_kotlin(raw)
            pm = PACKAGE_RE.search(code)
            pkg = pm.group(1).replace("`", "") if pm else ""
            usage = HEADER_LINE_RE.sub("", code)
            defs, inh, abstract = scan_definitions(usage)
            line_starts = [0] + [m.end() for m in re.finditer("\n", usage)]
            line_of = lambda off: bisect.bisect_right(line_starts, off)
            node = nodes[f]
            node.loc = sum(1 for ln in code.splitlines() if ln.strip())
            node.kind = "source"
            node.defs = [dict({"name": n, "kind": k, "line": line_of(o)}, **({"receiver": r} if r else {}))
                         for n, k, o, r in defs]
            node.flags["shared_namespace"] = "kt:" + pkg
            if abstract:
                node.flags["abstract"] = True
            entry = [tag for rx, tag in ENTRY_PATTERNS if rx.search(code)]
            if entry:
                node.flags["entry"] = entry
            self.data[f] = {"pkg": pkg, "code": code, "usage": usage, "inherits": inh,
                            "imports": [(m.group(1).replace("`", ""), bool(m.group(2)), m.group(3),
                                         code.count("\n", 0, m.start()) + 1, m.group(0).strip())
                                        for m in IMPORT_RE.finditer(code)]}
            self.resource_strings[f] = [(ln, s_) for ln, s_ in strings if re.search(r"\.(wdl|py|R|sh)$", s_)]
            pkg_files[pkg].append(f)
            for n, k, _, _ in defs:
                decl[(pkg, n)].append(f)
                if k in ("ext-func", "ext-val"):
                    ext_funcs[(pkg, n)].append(f)
        self.pkg_files, self.decl = pkg_files, decl
        roots = Counter(".".join(p.split(".")[:2]) for p in pkg_files for _ in pkg_files[p] if p)
        total = sum(roots.values()) or 1
        self.root_ns = {r for r, c in roots.items() if c >= 0.1 * total}
        repo_pkgs = set(pkg_files)
        self._components(nodes)

        imports, defs_by_file, inherits, unresolved = [], {}, [], []
        uses = []
        for f in self.files:
            d = self.data[f]
            node = nodes[f]
            defs_by_file[f] = node.defs
            own = {x["name"] for x in node.defs}
            bind = {}        # visible name -> [files]
            star_pkgs = []
            ext = Counter()
            for target, star, alias, line, text in d["imports"]:
                ev = {"line": line, "text": text[:160]}
                if star:
                    if target in repo_pkgs:
                        star_pkgs.append((target, ev))
                    else:
                        files = self._lookup_nested(target, star=True)
                        if files:
                            for t in files:
                                imports.append((f, t, ev))
                        else:
                            self._external(target + ".*", ext, unresolved, f, line, repo_pkgs, is_pkg=True)
                    continue
                files = self._lookup_nested(target)
                name = alias or target.rsplit(".", 1)[-1]
                if files:
                    bind[name] = files
                    for t in files:
                        if t != f:
                            imports.append((f, t, ev))
                else:
                    self._external(target, ext, unresolved, f, line, repo_pkgs)
            node.external = dict(ext)
            same = d["pkg"]
            text = d["usage"]
            star_used = set()
            for m in IDENT_RE.finditer(text):
                tok = m.group(0).strip("`")
                s = m.start()
                pre = text[max(0, s - 40):s]
                prs = pre.rstrip()
                member = prs.endswith(".") and not prs.endswith("..")
                if prs.endswith("?."):
                    member = True
                pm = re.search(r"(\w+)\s*$", pre)
                if pm and pm.group(1) in DECL_KEYWORDS:
                    continue
                if not member and re.match(r"\s*=(?!=)", text[m.end():m.end() + 3]) and re.search(r"[(,]\s*$", pre):
                    continue  # named argument
                if tok in own:
                    continue
                tgt, how = None, None
                if member:
                    # only extension functions/properties are reachable through "."
                    if tok in bind and any(tok in [x["name"] for x in nodes[t].defs if x["kind"].startswith("ext")] for t in bind[tok]):
                        tgt, how = bind[tok], "import"
                    elif (same, tok) in ext_funcs:
                        tgt, how = ext_funcs[(same, tok)], "package"
                    else:
                        for p, ev in star_pkgs:
                            if (p, tok) in ext_funcs:
                                tgt, how = ext_funcs[(p, tok)], ("star", p, ev)
                                break
                    if not tgt:
                        continue
                elif tok in bind:
                    tgt, how = bind[tok], "import"
                elif (same, tok) in decl:
                    tgt, how = decl[(same, tok)], "package"
                else:
                    for p, ev in star_pkgs:
                        if (p, tok) in decl:
                            tgt, how = decl[(p, tok)], ("star", p, ev)
                            break
                if not tgt:
                    continue
                line = text.count("\n", 0, s) + 1
                for t in tgt:
                    if t == f:
                        continue
                    uses.append((f, t, tok, line))
                    if isinstance(how, tuple) and (t, how[2]["line"]) not in star_used:
                        star_used.add((t, how[2]["line"]))
                        imports.append((f, t, how[2]))
            for cls, base in d["inherits"]:
                name = base.rsplit(".", 1)[-1]
                tgt = bind.get(name) or decl.get((same, name)) or \
                    next((decl[(p, name)] for p, _ in star_pkgs if (p, name) in decl), None)
                if tgt:
                    for t in tgt:
                        if t != f:
                            self.inherit_uses.append((f, t, cls, name))
                inherits.append((f, cls, name))
        self.symbol_uses = uses
        return {"imports": imports, "defs": defs_by_file, "inherits": inherits, "namespaces": [],
                "unresolved": unresolved}

    def _lookup_nested(self, target, star=False):
        """Files for ``a.b.C`` (or ``a.b.Outer.Inner``, ``a.b.Outer.*``)."""
        parts = target.split(".")
        rng = range(len(parts), 0, -1) if star else range(len(parts) - 1, 0, -1)
        for k in rng:
            pkg, name = ".".join(parts[:k - 1]) if star else ".".join(parts[:k]), parts[k - 1] if star else parts[k]
            files = self.decl.get((pkg, name))
            if files:
                return files
        return None

    def _external(self, target, ext, unresolved, f, line, repo_pkgs, is_pkg=False):
        parts = target.rstrip(".*").split(".")
        pkg = ".".join(parts if is_pkg else parts[:-1])
        root = ".".join(parts[:2])
        if root in self.root_ns:
            # the repo's own namespace: a package with source in the repo is a broken/nested
            # reference; one without any source is generated (jOOQ, Smithy, protobuf)
            if pkg in repo_pkgs or any(p.startswith(pkg + ".") for p in repo_pkgs if len(pkg.split(".")) > 2):
                if pkg in repo_pkgs:
                    unresolved.append({"file": f, "include": target, "line": line})
                    return
            prefix = ".".join(parts[:4])
            ext["generated:" + prefix] += 1
            self.generated[prefix] += 1
            return
        ext[root if parts[0] in ("com", "org", "io", "net", "dev", "me", "de", "uk") else parts[0]] += 1

    def _components(self, nodes):
        """Gradle module; modules above LARGE_MODULE files split by the first package segment below
        the module's common package prefix."""
        by_mod = defaultdict(list)
        for f in self.files:
            by_mod[self.module_of(f)].append(f)
        for d, files in by_mod.items():
            base = self.modules[d]["name"] if d else None
            if base is None:
                continue
            if len(files) <= LARGE_MODULE:
                for f in files:
                    self._component[f] = base
                continue
            pkgs = [self.data[f]["pkg"].split(".") for f in files if self.data[f]["pkg"]]
            common = os.path.commonprefix(pkgs) if pkgs else []
            for f in files:
                parts = self.data[f]["pkg"].split(".") if self.data[f]["pkg"] else []
                seg = parts[len(common)] if len(parts) > len(common) else None
                self._component[f] = "%s/%s" % (base, seg) if seg else base
        for f in self.files:
            nodes[f].component = self.default_component(f)

    def resolved_symbols(self):
        return self.symbol_uses

    def resolved_inherits(self):
        return self.inherit_uses

    def usages(self, f, names, namespaces):  # pragma: no cover
        return Counter(), {}
