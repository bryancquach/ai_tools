"""C/C++ extractor: includes, scope-aware namespace-level definitions, identifier usages.

Design notes (IMPLEMENTATION-PLAN.md §12):
member functions are not free functions, include lines are not usages, identifiers are
tokenised first and qualification is checked by looking backwards, and ambiguous names are
resolved through the include closure (in extract/__init__.py).
"""
import json
import os
import re
from collections import Counter

from ..scan import IDENT_RE, LineIndex, blank_includes, count_loc, strip_c_family

LANG = "cpp"
EXTENSIONS = (".c", ".cc", ".cpp", ".cxx", ".c++", ".h", ".hh", ".hpp", ".hxx", ".ipp", ".tpp", ".inl")
HEADER_EXT = (".h", ".hh", ".hpp", ".hxx", ".ipp", ".tpp", ".inl")
MIN_SYMBOL_LEN = 4
STOP = {"Impl", "Options", "Config", "Type", "type", "Status", "impl", "Context", "Result", "Builder",
        "Entry", "Item", "Node", "State", "main", "size", "data", "value", "name"}

INCLUDE_RE = re.compile(r'^[ \t]*#[ \t]*(?:include|include_next)[ \t]*([<"])([^>"\n]+)[>"]', re.M)
TYPE_RE = re.compile(r"\b(class|struct|enum\s+class|enum\s+struct|enum|union)\s+(?:\[\[[^\]]*\]\]\s*)?"
                     r"(?:alignas\s*\([^)]*\)\s*)?(\w+)\s*(?:final\s*)?(?::[^;{]*)?\{")
FUNC_RE = re.compile(r"(~?\w+)\s*\([^;{}]*\)\s*(?:const\s*)?(?:noexcept(?:\s*\([^)]*\))?\s*)?"
                     r"(?:override\s*|final\s*)*(?:->\s*[\w:<>,\s\*&]+)?\{$")
USING_RE = re.compile(r"\busing\s+(\w+)\s*=")
TYPEDEF_RE = re.compile(r"\btypedef\b[^;]*?(?:\(\s*\*\s*(\w+)\s*\)[^;]*|\b(\w+)\s*(?:\[[^\]]*\])?\s*);$")
TEMPLATE_PARAMS_RE = re.compile(r"\btemplate\s*<(.*)>", re.S)
CONST_RE = re.compile(r"(?:^|\n)\s*(?:inline\s+|static\s+)*(?:constexpr|const)\s+[\w:<>\s,\*&]+?\s(\w+)\s*(?:=|\{|\[)")
# a namespace-scope constant whose initialiser is a brace list: ``inline const std::vector<T> name = {``,
# ``constexpr std::array<int, 3> name{``, ``static const char* const names[] = {``
CONST_BRACE_RE = re.compile(r"(?:^|\n)\s*(?:(?:inline|static|extern)\s+)*(?:constexpr|const)\s+[\w:<>\s,\*&]+?"
                            r"[\s\*&](\w+)\s*(?:\[[^\]]*\]\s*)*(?:=\s*)?\{$")
ENUM_RE = re.compile(r"\benum\s+(\w+)\s*(?::\s*[\w:]+)?\s*\{([^}]*)\}")
DEFINE_RE = re.compile(r"^[ \t]*#[ \t]*define[ \t]+(\w+)", re.M)
GUARD_RE = re.compile(r"_H(PP|H|XX)?_?$")
NAMESPACE_RE = re.compile(r"\bnamespace\s+([\w:]+)")
PURE_VIRTUAL_RE = re.compile(r"virtual[^;{}]*=\s*0\s*;")
INHERIT_RE = re.compile(r"\b(?:class|struct)\s+(?:\[\[[^\]]*\]\]\s*)?(\w+)\s*(?:final\s*)?:\s*([^{;]+)\{$")
KEYWORDS = {"if", "for", "while", "switch", "return", "catch", "sizeof", "decltype", "static_assert",
            "alignof", "noexcept", "defined", "do", "else", "try"}
ENTRY_PATTERNS = [
    (re.compile(r"\bint\s+main\s*\("), "main"),
    (re.compile(r"\bPYBIND11_MODULE\s*\("), "pybind11"),
    (re.compile(r"\bNB_MODULE\s*\("), "nanobind"),
    (re.compile(r"\bBOOST_PYTHON_MODULE\s*\("), "boost-python"),
    (re.compile(r"\bPyInit_\w+\s*\("), "cpython"),
]
RCPP_EXPORT_RE = re.compile(r"//\s*\[\[Rcpp::export")
# binding modules, for cross-language edges (extract/crosslang.py)
PY_MODULE_RE = re.compile(r"\b(?:PYBIND11_MODULE|NB_MODULE|BOOST_PYTHON_MODULE)\s*\(\s*(\w+)|\bPyInit_(\w+)\s*\(")
RCPP_MODULE_RE = re.compile(r"\bRCPP_MODULE\s*\(\s*(\w+)\s*\)")
RCPP_EXPORT_DEF_RE = re.compile(
    r"//\s*\[\[Rcpp::export(?:\(\s*(?:name\s*=\s*)?[\"']?([\w.]+)[\"']?\s*\))?\]\][^\n]*\n"
    r"(?:\s*//[^\n]*\n)*\s*[^;{()]*?\b(\w+)\s*\(")
TEST_INCLUDE_RE = re.compile(r"#\s*include\s*[<\"](gtest/|gmock/|catch2/|catch\.hpp|doctest)")


def is_test_path(path):
    parts = path.split("/")
    return any(re.search(r"(^|[_\-.])tests?($|[_\-.])", p, re.I) or p.lower() in ("testing", "unittests")
               for p in parts)


# --------------------------------------------------------------------------- include dirs
def discover_include_dirs(repo, tracked, config):
    """Ordered include search dirs (repo-relative): config, compile_commands, CMake, include/ dirs."""
    tracked_dirs = set()
    for f in tracked:
        d = os.path.dirname(f)
        while d and d not in tracked_dirs:
            tracked_dirs.add(d)
            d = os.path.dirname(d)
    dirs, sources = [], {}

    def add(d, src):
        d = os.path.normpath(d) if d else ""
        if d.startswith(".."):
            return
        d = "" if d == "." else d
        if (d == "" or d in tracked_dirs) and d not in sources:
            dirs.append(d)
            sources[d] = src

    for d in config.get("include_dirs") or []:
        add(d, "config")
    for cc in ("compile_commands.json", "build/compile_commands.json"):
        p = os.path.join(repo, cc)
        if os.path.exists(p):
            try:
                entries = json.load(open(p))
            except ValueError:
                entries = []
            for e in entries:
                args = e.get("arguments") or (e.get("command") or "").split()
                wd = e.get("directory", repo)
                for i, a in enumerate(args):
                    val = None
                    for flag in ("-I", "-isystem", "-iquote"):
                        if a == flag and i + 1 < len(args):
                            val = args[i + 1]
                        elif a.startswith(flag) and len(a) > len(flag) and flag == "-I":
                            val = a[2:]
                    if val:
                        ap = val if os.path.isabs(val) else os.path.join(wd, val)
                        add(os.path.relpath(ap, repo), "compile_commands")
    cmake_files = [f for f in tracked if os.path.basename(f) == "CMakeLists.txt"]
    for cm in sorted(cmake_files):
        try:
            text = open(os.path.join(repo, cm), errors="ignore").read()
        except OSError:
            continue
        text = re.sub(r"#[^\n]*", "", text)
        base = os.path.dirname(cm)
        for m in re.finditer(r"\b(target_include_directories|include_directories)\s*\((.*?)\)", text, re.S | re.I):
            toks = [a or b for a, b in re.findall(r'"([^"]*)"|(\S+)', m.group(2))]
            if m.group(1).lower() == "target_include_directories":
                toks = toks[1:]
            for t in toks:
                if t.upper() in ("PUBLIC", "PRIVATE", "INTERFACE", "SYSTEM", "BEFORE", "AFTER"):
                    continue
                t = re.sub(r"\$<BUILD_INTERFACE:([^>]*)>", r"\1", t)
                for var in ("CMAKE_CURRENT_SOURCE_DIR", "CMAKE_CURRENT_LIST_DIR", "PROJECT_SOURCE_DIR",
                            "CMAKE_SOURCE_DIR"):
                    t = t.replace("${%s}" % var, base if var != "CMAKE_SOURCE_DIR" else "")
                if "${" in t or "$<" in t or os.path.isabs(t):
                    continue
                add(os.path.join(base, t.lstrip("/")) if not t.startswith(base + "/") else t, "cmake")
    for d in sorted(tracked_dirs):
        if os.path.basename(d) == "include":
            add(d, "include-dir")
    return dirs, sources


# --------------------------------------------------------------------------- per-file scan
def split_bases(text):
    out, depth, cur = [], 0, []
    for ch in text:
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        if ch == "," and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    names = []
    for b in out:
        b = re.sub(r"<.*", "", b.strip(), flags=re.S)
        b = re.sub(r"\b(public|protected|private|virtual)\b", "", b).strip()
        if b:
            names.append(re.sub(r"\s+", "", b).lstrip(":"))
    return [n for n in names if re.match(r"^\w+(::\w+)*$", n)]


def scan_definitions(code):
    """Namespace-scope definitions in comment/string-stripped code (include lines blanked).

    Returns (defs, inherits, namespaces) where defs is a list of (name, kind, offset).
    Namespace and ``extern "C"`` braces are transparent; every other brace opens a block
    whose contents (members, locals) are ignored.
    """
    defs, inherits = [], []
    stack = []
    last = 0
    for m in re.finditer(r"[{};]", code):
        ch = m.group(0)
        seg = code[last:m.start() + 1]
        seg_start = last
        last = m.end()
        at_ns = all(x == "ns" for x in stack)
        if ch == "{":
            pre = seg.strip()
            lead = seg_start + len(seg) - len(seg.lstrip())
            if re.search(r"\bnamespace\b[\w:\s]*\{$", pre) or re.search(r'extern\s+""\s*\{$', pre):
                stack.append("ns")
                continue
            if at_ns:
                tm = TYPE_RE.search(pre)
                if tm and tm.end() == len(pre):
                    kind = re.sub(r"\s+", " ", tm.group(1))
                    defs.append((tm.group(2), "class" if kind in ("class", "struct", "union") else "enum",
                                 lead + tm.start(2)))
                    bm = INHERIT_RE.search(pre)
                    if bm:
                        tparams = set()
                        tp = TEMPLATE_PARAMS_RE.search(pre[:bm.start()])
                        if tp:
                            tparams = set(re.findall(r"\b(?:typename|class)\s*(?:\.\.\.)?\s*(\w+)", tp.group(1)))
                        for b in split_bases(bm.group(2)):
                            if b.split("::")[-1] not in tparams:
                                inherits.append((bm.group(1), b))
                elif CONST_BRACE_RE.search(pre):
                    cm = CONST_BRACE_RE.search(pre)
                    defs.append((cm.group(1), "const", lead + cm.start(1)))
                else:
                    fm = FUNC_RE.search(pre)
                    if fm:
                        name = fm.group(1)
                        head = pre[:fm.start(1)]
                        lines = head.splitlines()
                        lastline = lines[-1] if lines else ""
                        h = head.rstrip()
                        ok = (name not in KEYWORDS and not name.startswith("~")
                              and not h.endswith("::") and not h.endswith(",")
                              and not (h.endswith(":") and not h.endswith("::"))
                              and "=" not in lastline
                              and not re.search(r"\b(return|new|throw|co_return)\s*$", head)
                              and re.search(r"[\w>*&]\s*$", h) is not None)
                        if ok:
                            defs.append((name, "func", lead + fm.start(1)))
            stack.append("blk")
        elif ch == "}":
            if stack:
                stack.pop()
        else:
            if at_ns:
                vm = CONST_RE.search(seg)
                if vm:
                    defs.append((vm.group(1), "const", seg_start + vm.start(1)))
                um = USING_RE.search(seg)
                if um:
                    defs.append((um.group(1), "alias", seg_start + um.start(1)))
                tm2 = TYPEDEF_RE.search(seg)
                if tm2:
                    g = 1 if tm2.group(1) else 2
                    defs.append((tm2.group(g), "alias", seg_start + tm2.start(g)))
    for m in ENUM_RE.finditer(code):
        body_start = m.start(2)
        for em in re.finditer(r"(?:^|,)\s*(\w+)", m.group(2)):
            defs.append((em.group(1), "enumerator", body_start + em.start(1)))
    for m in DEFINE_RE.finditer(code):
        if not GUARD_RE.search(m.group(1)):
            defs.append((m.group(1), "macro", m.start(1)))
    namespaces = set()
    for m in NAMESPACE_RE.finditer(code):
        namespaces.update(x for x in m.group(1).split("::") if x)
    return defs, inherits, namespaces


DECL_PREV_KEYWORDS = {"return", "else", "new", "throw", "case", "co_return", "co_await", "co_yield", "delete",
                      "sizeof", "decltype", "typeid", "not", "and", "or", "do"}


def _is_declaration_site(pre, text, end):
    """``Type name(`` declares ``name`` (a member, local function or overload); it is not a use.

    A call is preceded by punctuation (``;`` ``{`` ``=`` ``(`` ``,``) or a keyword such as
    ``return``; a declaration is preceded by a type name or ``>``.
    """
    j = end
    while j < len(text) and text[j] in " \t":
        j += 1
    if j >= len(text) or text[j] != "(":
        return False
    if pre.endswith(">") and not pre.endswith("->"):
        return True
    pm = re.search(r"(\w+)$", pre)
    return bool(pm) and pm.group(1) not in DECL_PREV_KEYWORDS and not pm.group(1).isdigit()


def scan_usages(text, names_of_interest, repo_namespaces):
    """Count identifier usages, skipping member access and foreign-namespace qualification."""
    counts, lines = Counter(), {}
    idx = None
    for m in IDENT_RE.finditer(text):
        tok = m.group(0)
        if tok not in names_of_interest:
            continue
        s = m.start()
        pre = text[max(0, s - 64):s].rstrip()
        if pre.endswith(".") or pre.endswith("->"):
            continue
        if pre.endswith("::"):
            qm = re.search(r"(\w+)\s*::$", pre)
            if qm and qm.group(1) not in repo_namespaces and not qm.group(1)[0].isupper():
                continue
        elif _is_declaration_site(pre, text, m.end()):
            continue
        counts[tok] += 1
        ls = lines.setdefault(tok, [])
        if len(ls) < 3:
            if idx is None:
                idx = LineIndex(text)
            ls.append(idx.line(s))
    return counts, lines


# "Type name" followed by = ; , { [ ) or a single ':' (range-for): a local/member variable or a
# parameter. Starts after ; { } ( or , so that expressions such as "a < b" don't qualify.
LOCAL_DECL_RE = re.compile(r"(?:^|[;{}(,])\s*(?:(?:const|constexpr|static|unsigned|signed|volatile|mutable|register"
                           r"|thread_local)\s+)*([A-Za-z_][\w:]*(?:\s*<[^;{}()]*?>)?)\s*[\*&]*\s*(\w+)\s*"
                           r"(?=[=;,{\[)]|:(?!:))", re.M)
LOCAL_NOT_TYPE = {"return", "else", "case", "goto", "throw", "new", "delete", "using", "typedef", "namespace",
                  "co_return", "co_yield", "co_await", "sizeof", "typename", "template", "public", "private",
                  "protected", "struct", "class", "union", "enum", "operator", "friend", "virtual", "explicit",
                  "default", "break", "continue", "do", "and", "or", "not"}
ANY_ENUM_RE = re.compile(r"\benum\s+(?:class\s+|struct\s+)?(?:\w+\s*)?(?::\s*[\w:]+\s*)?\{([^}]*)\}")


def _continued_declarators(text, i):
    """Names declared after top-level commas of the declaration statement starting at ``i``.

    ``bool a = false, b = true;`` declares ``b`` too. Stops at ``;`` or an unbalanced closer.
    """
    names, depth, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                break
            depth -= 1
        elif c == ";" and depth == 0:
            break
        elif c == "," and depth == 0:
            m = re.match(r"\s*[\*&]*\s*(\w+)\s*(?=[=,;{\[])", text[i + 1:i + 200])
            if m:
                names.append(m.group(1))
        i += 1
    return names


def scan_local_names(text):
    """Names a file declares below namespace scope: variables (incl. comma-continued ones),
    parameters and enumerators of any enum (scoped or not, local or nested).

    Over-collecting is cheap: these names only stop a symbol edge to an owner that the file
    cannot reach through its includes (a ``missing-import`` that would be a local shadowing a
    repo symbol).
    """
    out = set()
    for m in LOCAL_DECL_RE.finditer(text):
        typ, name = m.group(1), m.group(2)
        if typ.split("<")[0].strip() in LOCAL_NOT_TYPE or name in LOCAL_NOT_TYPE or name in KEYWORDS:
            continue
        out.add(name)
        if text[m.end():m.end() + 1] in "=,{":
            out.update(_continued_declarators(text, m.end()))
    for m in ANY_ENUM_RE.finditer(text):
        out.update(re.findall(r"(?:^|,)\s*(\w+)", m.group(1)))
    return out


# --------------------------------------------------------------------------- extractor
class Extractor:
    lang = LANG
    method = "regex, scope-aware, no compiler (namespace-level definitions; see languages/cpp.md)"
    extensions = EXTENSIONS
    min_symbol_len = MIN_SYMBOL_LEN
    stop = STOP

    def __init__(self, repo, files, all_tracked, config, scope):
        self.repo, self.files, self.config, self.scope = repo, files, config, scope
        self.all_tracked = all_tracked
        self.repo_cpp = [f for f in all_tracked if f.lower().endswith(EXTENSIONS)]
        self.repo_set = set(self.repo_cpp)
        self.scope_set = set(files)
        self.include_dirs, self.include_dir_source = discover_include_dirs(repo, all_tracked, config)
        self.raw, self.code, self.usage_text = {}, {}, {}
        self.errors = []

    # ---- helpers
    def label(self, f):
        best = None
        for d in self.include_dirs:
            if d and f.startswith(d + "/") and (best is None or len(d) > len(best)):
                best = d
        if not best:
            return f
        rel = f[len(best) + 1:]
        if "/" not in rel and os.path.basename(best) != "include":
            return f  # e.g. src/cpp/_core.cpp: a bare "_core.cpp" is ambiguous
        return rel

    def owner_ok(self, f, role):
        return f.lower().endswith(HEADER_EXT) and role != "test"

    def resolve(self, f, inc):
        cands = [os.path.normpath(os.path.join(os.path.dirname(f), inc))]
        cands += [os.path.normpath(os.path.join(d, inc)) for d in self.include_dirs]
        roots = [""] + [s.rstrip("/") for s in self.scope if s not in (".", "")]
        cands += [os.path.normpath(os.path.join(r, inc)) for r in roots]
        for c in cands:
            if c in self.repo_set:
                return c
        return None

    def read(self, f):
        try:
            with open(os.path.join(self.repo, f), errors="ignore") as fh:
                raw = fh.read()
        except OSError as e:
            self.errors.append({"file": f, "error": str(e)})
            raw = ""
        self.raw[f] = raw
        code = strip_c_family(raw)
        self.code[f] = code
        self.usage_text[f] = blank_includes(code)
        return raw, code

    # ---- language hooks used by extract/__init__.py
    def classify(self, f):
        raw = self.raw.get(f) or self.read(f)[0]
        if is_test_path(f) or TEST_INCLUDE_RE.search(self.code[f]):
            return "test"
        base = os.path.basename(f)
        if base.startswith("RcppExports.") or base.endswith((".pb.h", ".pb.cc")) or base.startswith("moc_"):
            return "generated"
        return None

    def extract(self, nodes, roles):
        """Fill nodes, return (import_edges, defs_by_file, inherits, namespaces, external, unresolved)."""
        imports, defs_by_file, inherits = [], {}, []
        namespaces = set()
        unresolved = []
        # repo-level hints for "internal-looking" unresolved includes
        top_dirs = set()
        for d in self.include_dirs:
            if d:
                for f in self.repo_cpp:
                    if f.startswith(d + "/"):
                        top_dirs.add(f[len(d) + 1:].split("/")[0])
        for f in self.files:
            if f not in self.code:
                self.read(f)
        for f in self.files:
            node = nodes[f]
            code, raw = self.code[f], self.raw[f]
            node.loc = count_loc(code)
            node.kind = "header" if f.lower().endswith(HEADER_EXT) else "source"
            ext = Counter()
            idx = LineIndex(code)
            for m in INCLUDE_RE.finditer(code):
                inc = m.group(2).strip()
                tgt = self.resolve(f, inc)
                line = idx.line(m.start())
                if tgt and tgt != f:
                    if tgt in self.scope_set:
                        imports.append((f, tgt, {"line": line, "text": m.group(0).strip()}))
                    else:
                        ext["<out-of-scope>"] += 1
                elif not tgt:
                    top = inc.split("/")[0] if "/" in inc else ("std" if "." not in inc else inc)
                    ext[top] += 1
                    if m.group(1) == '"' or inc.split("/")[0] in top_dirs:
                        unresolved.append({"file": f, "include": inc, "line": line})
            node.external = dict(ext)
            defs, inh, ns = scan_definitions(self.usage_text[f])
            namespaces |= ns
            uidx = LineIndex(self.usage_text[f])
            node.defs = [{"name": n, "kind": k, "line": uidx.line(o)} for n, k, o in defs]
            defs_by_file[f] = node.defs
            for cls, base in inh:
                inherits.append((f, cls, base))
            flags = {}
            if PURE_VIRTUAL_RE.search(code):
                flags["abstract"] = True
            entry = [tag for rx, tag in ENTRY_PATTERNS if rx.search(code)]
            if RCPP_EXPORT_RE.search(raw) or os.path.basename(f).startswith("RcppExports."):
                entry.append("rcpp")
            bind = {}
            py_mods = sorted({a or b for a, b in PY_MODULE_RE.findall(code)})
            if py_mods:
                bind["python_module"] = py_mods
            rcpp_mods = sorted(set(RCPP_MODULE_RE.findall(code)))
            if rcpp_mods:
                bind["rcpp_module"] = rcpp_mods
                entry.append("rcpp")
            if not os.path.basename(f).startswith("RcppExports."):
                exports = sorted({a or b for a, b in RCPP_EXPORT_DEF_RE.findall(raw)})
                if exports:
                    bind["rcpp_export"] = exports
            if bind:
                flags["bind"] = bind
            if entry:
                flags["entry"] = sorted(set(entry))
            node.flags = flags
        return {"imports": imports, "defs": defs_by_file, "inherits": inherits,
                "namespaces": sorted(namespaces), "unresolved": unresolved}

    def usages(self, f, names, namespaces):
        return scan_usages(self.usage_text[f], names, namespaces)

    def local_names(self, f):
        """Optional hook (extract/__init__.py): names ``f`` declares locally (see scan_local_names)."""
        cache = self.__dict__.setdefault("_locals", {})
        if f not in cache:
            cache[f] = scan_local_names(self.usage_text[f])
        return cache[f]

    def default_component(self, f):
        """C++ default component.

        * Under an ``include/`` root: the directory below it, at most two levels
          (``acme``, ``acme/io``); files directly in the root take the name
          of the directory that holds ``include/``.
        * Under another include dir (CMake, compile_commands, config): its first subdirectory.
        * Otherwise: the top two path segments.
        """
        for d in sorted((d for d in self.include_dirs if d), key=len, reverse=True):
            if not f.startswith(d + "/"):
                continue
            parts = f[len(d) + 1:].split("/")[:-1]
            if os.path.basename(d) == "include":
                return "/".join(parts[:2]) if parts else os.path.basename(os.path.dirname(d)) or d
            if parts:
                return parts[0]
            break
        parts = f.split("/")[:-1]
        return "/".join(parts[:2]) if parts else "(root)"

    def meta(self):
        return {"include_dirs": [{"dir": d or ".", "source": self.include_dir_source[d]} for d in self.include_dirs]}
