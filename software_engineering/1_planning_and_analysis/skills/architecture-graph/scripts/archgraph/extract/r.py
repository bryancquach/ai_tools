"""R extractor: packages (DESCRIPTION/NAMESPACE), scripts (``source()``), definitions and usages.

Tokens come from base R's parser (``r_extract.R``: ``parse()`` + ``getParseData()``, which never
evaluates code). Without ``Rscript`` (or with ``ARCHGRAPH_RSCRIPT=none``), a Python tokenizer
emits the same token names, and the run is marked approximate. All analysis runs on the token
stream, so both paths share one code path.

* **Packages** (a ``DESCRIPTION``): files under ``R/`` share one namespace and never import each
  other. File edges come only from symbol use, so these files carry ``flags.shared_namespace``
  and their blast radius is measured on the symbol graph.
* **Scripts:** ``source("x.R")`` is an import edge, resolved against the file's directory, then
  the repo and scope roots.
* **Name resolution** (exact, no global matching): the file's own definitions, then its package's
  files, then in-scope packages it imports (NAMESPACE ``import``/``importFrom``, DESCRIPTION
  ``Depends``, ``library()``/``require()`` in scripts), then files it ``source()``s. ``pkg::fn``
  resolves into in-scope packages; other packages are external.
"""
import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter, defaultdict

LANG = "r"
EXTENSIONS = (".r",)  # matched case-insensitively: .R and .r
MIN_SYMBOL_LEN = 1
STOP = set()
HERE = os.path.dirname(os.path.abspath(__file__))
R_SCRIPT = os.path.join(HERE, "r_extract.R")

CLASS_CALLS = {"R6Class", "setRefClass", "setClass"}
LIB_CALLS = {"library", "require", "requireNamespace", "loadNamespace", "suppressPackageStartupMessages"}
STRING_CLASS_CALLS = {"new", "is", "as", "setValidity", "validity", "methods::new", "callNextMethod"}
OPEN = {"(": ")", "{": "}", "[": "]"}
R_KEYWORDS = {"function": "FUNCTION", "if": "IF", "else": "ELSE", "for": "FOR", "while": "WHILE",
              "repeat": "REPEAT", "in": "IN", "next": "NEXT", "break": "BREAK", "TRUE": "NUM_CONST",
              "FALSE": "NUM_CONST", "NULL": "NULL_CONST", "NA": "NUM_CONST", "Inf": "NUM_CONST",
              "NaN": "NUM_CONST", "NA_integer_": "NUM_CONST", "NA_real_": "NUM_CONST",
              "NA_character_": "NUM_CONST"}


def is_test_path(path):
    parts = path.split("/")
    base = parts[-1]
    if re.match(r"(test|helper|setup)[-_].*\.[rR]$", base) or base in ("testthat.R", "tinytest.R"):
        return True
    return any(p in ("tests", "test", "testthat", "inst/tinytest") for p in parts[:-1])


# --------------------------------------------------------------------------- tokens
class Tok:
    __slots__ = ("line", "col", "type", "text")

    def __init__(self, line, col, type_, text):
        self.line, self.col, self.type, self.text = line, col, type_, text

    def __repr__(self):  # pragma: no cover
        return "%s:%s(%s)" % (self.line, self.type, self.text)


def _norm(tok):
    """getParseData punctuation tokens are quoted ("'('"); strip the quotes."""
    if len(tok) == 3 and tok[0] == "'" and tok[2] == "'":
        return tok[1]
    return tok


def run_rscript(rscript, repo, files):
    """Tokens per file via Rscript; returns ({file: [Tok]}, {file: error})."""
    toks, errs = {}, {}
    with tempfile.TemporaryDirectory(prefix="archgraph-r-") as d:
        lst, out = os.path.join(d, "files.txt"), os.path.join(d, "tokens.tsv")
        with open(lst, "w", encoding="utf-8") as fh:
            fh.write("\n".join(os.path.join(repo, f) for f in files) + "\n")
        proc = subprocess.run([rscript, "--vanilla", R_SCRIPT, lst, out], capture_output=True, text=True)
        if proc.returncode != 0 or not os.path.exists(out):
            raise RuntimeError("Rscript failed: %s" % proc.stderr.strip()[:300])
        prefix = repo.rstrip("/") + "/"
        cur = None
        with open(out, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.rstrip("\n").split("\t")
                if parts[0] == "F":
                    cur = parts[1][len(prefix):] if parts[1].startswith(prefix) else parts[1]
                    toks[cur] = []
                elif parts[0] == "T" and cur is not None and len(parts) >= 5:
                    toks[cur].append(Tok(int(parts[1]), int(parts[2]), _norm(parts[3]), parts[4]))
                elif parts[0] == "E":
                    f = parts[1][len(prefix):] if parts[1].startswith(prefix) else parts[1]
                    errs[f] = parts[2] if len(parts) > 2 else "parse error"
    return toks, errs


_TOKEN_RE = re.compile(r"""
    (?P<nl>\n) | (?P<ws>[ \t\r\f]+) | (?P<comment>\#[^\n]*)
  | (?P<raw>[rR]["'](?P<dash>-*)(?P<open>[(\[{]))
  | (?P<str>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
  | (?P<bt>`[^`]*`)
  | (?P<num>(?:0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)[iL]?)
  | (?P<id>(?:[A-Za-z]|\.(?![0-9]))[\w.]*|\.)
  | (?P<op>:::|::|<<-|->>|<-|->|:=|==|!=|<=|>=|&&|\|\||\|>|%[^%\n]*%|\[\[|[-+*/^~?!&|<>=:$@(){}\[\],;\\])
""", re.X | re.S)


def tokenize_fallback(text):
    """Approximate getParseData terminal tokens (names and positions) without R."""
    out = []
    line, line_start = 1, 0
    i, n = 0, len(text)
    while i < n:
        m = _TOKEN_RE.match(text, i)
        if not m:
            i += 1
            continue
        kind = m.lastgroup
        s = m.group(0)
        col = i - line_start + 1
        if kind == "raw":
            close = {"(": ")", "[": "]", "{": "}"}[m.group("open")] + m.group("dash") + s[1]
            j = text.find(close, m.end())
            end = n if j < 0 else j + len(close)
            body = text[i:end]
            out.append(Tok(line, col, "STR_CONST", body.replace("\n", " ")))
            line += body.count("\n")
            if "\n" in body:
                line_start = i + body.rfind("\n") + 1
            i = end
            continue
        if kind == "nl":
            line += 1
            line_start = m.end()
        elif kind == "str":
            out.append(Tok(line, col, "STR_CONST", s.replace("\n", " ")))
            if "\n" in s:
                line += s.count("\n")
                line_start = i + s.rfind("\n") + 1
        elif kind == "bt":
            out.append(Tok(line, col, "SYMBOL", s))
        elif kind == "num":
            out.append(Tok(line, col, "NUM_CONST", s))
        elif kind == "id":
            out.append(Tok(line, col, R_KEYWORDS.get(s, "SYMBOL"), s))
        elif kind == "op":
            t = {"<-": "LEFT_ASSIGN", "<<-": "LEFT_ASSIGN", ":=": "LEFT_ASSIGN", "->": "RIGHT_ASSIGN",
                 "->>": "RIGHT_ASSIGN", "::": "NS_GET", ":::": "NS_GET_INT", "[[": "LBB"}.get(s)
            if t is None:
                t = "SPECIAL" if s.startswith("%") else s
            out.append(Tok(line, col, t, s))
        i = m.end()
    # second pass: call / formals / sub / package / assignment roles, as getParseData would
    stack = []  # entries: "(" | "call(" | "formals(" | "{" | "["
    for k, t in enumerate(out):
        nxt = out[k + 1] if k + 1 < len(out) else None
        prev = out[k - 1] if k else None
        if t.type == "(":
            kind = "formals(" if prev is not None and prev.type == "FUNCTION" else \
                "call(" if prev is not None and prev.type in ("SYMBOL_FUNCTION_CALL", ")", "]") else "("
            stack.append(kind)
        elif t.type in ("{", "["):
            stack.append(t.type)
        elif t.type == "LBB":
            stack += ["[", "["]
        elif t.type in (")", "}", "]"):
            if stack:
                stack.pop()
        elif t.type == "SYMBOL":
            top = stack[-1] if stack else None
            if prev is not None and prev.type == "@":
                t.type = "SLOT"
            elif nxt is not None and nxt.type == "(":
                t.type = "SYMBOL_FUNCTION_CALL"
            elif nxt is not None and nxt.type == "NS_GET" or (nxt is not None and nxt.type == "NS_GET_INT"):
                t.type = "SYMBOL_PACKAGE"
            elif top == "formals(" and prev is not None and prev.type in ("(", ","):
                t.type = "SYMBOL_FORMALS"
            elif top in ("call(", "[") and nxt is not None and nxt.type == "=" and prev is not None and prev.type in ("(", ",", "["):
                t.type = "SYMBOL_SUB"
        elif t.type == "=":
            top = stack[-1] if stack else None
            t.type = "EQ_FORMALS" if top == "formals(" else "EQ_SUB" if top in ("call(", "[") else "EQ_ASSIGN"
        elif t.type == "STR_CONST" and nxt is not None and nxt.type in ("NS_GET", "NS_GET_INT"):
            t.type = "SYMBOL_PACKAGE"
    return out


def _unquote(s):
    s = s.strip()
    if len(s) >= 2 and s[0] in "\"'`" and s[-1] == s[0]:
        return s[1:-1]
    m = re.match(r'^[rR]["\'](-*)[(\[{](.*)[)\]}]\1["\']$', s, re.S)
    return m.group(2) if m else s


# --------------------------------------------------------------------------- per-file analysis
class _RScan:
    def __init__(self):
        self.defs = []          # {"name", "kind", "line"}
        self.uses = []          # (name, line)
        self.ns_uses = []       # (pkg, name, line, internal)
        self.sources = []       # (path, line)
        self.libs = []          # (pkg, line)
        self.inherits = []      # (cls, base, line)
        self.calls = []         # (".Call" target, line)
        self.modules = []       # (Rcpp module name, line)
        self.abstract = False
        self.rscript = False


def _call_args(toks, k):
    """Tokens of the call whose name is at ``k`` (``k+1`` is '('), split at top-level commas."""
    args, cur, depth = [], [], 0
    j = k + 2
    while j < len(toks):
        t = toks[j]
        if t.type in ("(", "{", "["):
            depth += 1
        elif t.type == "LBB":
            depth += 2
        elif t.type in (")", "}", "]"):
            if depth == 0:
                break
            depth -= 1
        if t.type == "," and depth == 0:
            args.append(cur)
            cur = []
        else:
            cur.append(t)
        j += 1
    if cur or args:
        args.append(cur)
    return args


def _arg(args, name=None, pos=None):
    """The tokens of a named argument, else the ``pos``-th unnamed one."""
    if name:
        for a in args:
            if len(a) >= 2 and a[0].type == "SYMBOL_SUB" and a[0].text == name and a[1].type == "EQ_SUB":
                return a[2:]
    if pos is not None:
        unnamed = [a for a in args if not (len(a) >= 2 and a[0].type == "SYMBOL_SUB" and a[1].type == "EQ_SUB")]
        if pos < len(unnamed):
            return unnamed[pos]
    return None


def analyse_tokens(toks):
    s = _RScan()
    depth = 0
    defined_at = set()
    n = len(toks)
    for k, t in enumerate(toks):
        prev = toks[k - 1] if k else None
        nxt = toks[k + 1] if k + 1 < n else None
        if t.type in ("(", "{", "["):
            depth += 1
        elif t.type == "LBB":
            depth += 2
        elif t.type in (")", "}", "]"):
            depth = max(0, depth - 1)
        # top-level definitions: NAME <- / = ...
        if (depth == 0 and t.type in ("SYMBOL", "STR_CONST") and nxt is not None
                and nxt.type in ("LEFT_ASSIGN", "EQ_ASSIGN") and nxt.text != "<<-"
                and (prev is None or prev.line < t.line or prev.type in (";", "}"))):
            name = _unquote(t.text)
            rhs = toks[k + 2] if k + 2 < n else None
            kind = "const"
            if rhs is not None and rhs.type == "FUNCTION":
                kind = "func"
            elif rhs is not None:
                j = k + 2
                if rhs.type == "SYMBOL_PACKAGE" and k + 4 < n:
                    j = k + 4
                if toks[j].type == "SYMBOL_FUNCTION_CALL" and toks[j].text in CLASS_CALLS:
                    kind = "class"
            s.defs.append({"name": name, "kind": kind, "line": t.line})
            defined_at.add(k)
            continue
        if t.type == "SYMBOL_FUNCTION_CALL" and prev is not None and prev.type in ("$", "@"):
            continue  # obj$method(): a member call, not a use of a repo function
        if t.type == "SYMBOL_FUNCTION_CALL":
            name = t.text
            qualified = prev is not None and prev.type in ("NS_GET", "NS_GET_INT")
            args = _call_args(toks, k) if nxt is not None and nxt.type == "(" else []
            first = _arg(args, pos=0)
            first_str = _unquote(first[0].text) if first and len(first) == 1 and first[0].type == "STR_CONST" else None
            first_sym = first[0].text if first and len(first) == 1 and first[0].type == "SYMBOL" else None
            if name in ("source", "sys.source") and not qualified and first_str:
                s.sources.append((first_str, t.line))
            elif name in LIB_CALLS and (first_str or first_sym):
                if name == "suppressPackageStartupMessages":
                    pass
                else:
                    s.libs.append((first_str or first_sym, t.line))
            elif name in ("setGeneric", "setVirtualClass") and depth == 0 and first_str:
                s.defs.append({"name": first_str, "kind": "generic" if name == "setGeneric" else "class", "line": t.line})
                s.abstract = True
            elif name in ("setClass", "setRefClass") and depth == 0 and first_str:
                s.defs.append({"name": first_str, "kind": "class", "line": t.line})
                contains = _arg(args, "contains")
                for x in contains or []:
                    if x.type == "STR_CONST":
                        if _unquote(x.text) == "VIRTUAL":
                            s.abstract = True
                        else:
                            s.inherits.append((first_str, _unquote(x.text), t.line))
                rep = _arg(args, "representation") or []
                if any(x.type == "STR_CONST" and _unquote(x.text) == "VIRTUAL" for x in rep):
                    s.abstract = True
            elif name == "setMethod" and first_str:
                s.uses.append((first_str, t.line))
                sig = _arg(args, "signature", pos=1)
                for x in sig or []:
                    if x.type == "STR_CONST":
                        s.uses.append((_unquote(x.text), t.line))
            elif name == "R6Class":
                cls = first_str
                inh = _arg(args, "inherit")
                if cls and inh and inh[-1].type == "SYMBOL":
                    s.inherits.append((cls, inh[-1].text, t.line))
            elif name in STRING_CLASS_CALLS and first_str:
                s.uses.append((first_str, t.line))
            elif name in (".Call", ".External") and first:
                s.calls.append((_unquote(first[0].text), t.line))
            elif name == "loadModule" and first_str:
                s.modules.append((first_str, t.line))
            elif name == "commandArgs":
                s.rscript = True
            if qualified:
                pkg = toks[k - 2].text if k >= 2 else ""
                s.ns_uses.append((_unquote(pkg), name, t.line, prev.type == "NS_GET_INT"))
            else:
                s.uses.append((name, t.line))
            continue
        if t.type == "SYMBOL":
            if prev is not None and prev.type in ("$", "@"):
                continue
            if nxt is not None and nxt.type in ("LEFT_ASSIGN", "EQ_ASSIGN"):
                continue  # a (local) binding, not a use
            if prev is not None and prev.type in ("NS_GET", "NS_GET_INT"):
                pkg = toks[k - 2].text if k >= 2 else ""
                s.ns_uses.append((_unquote(pkg), t.text, t.line, prev.type == "NS_GET_INT"))
                continue
            s.uses.append((_unquote(t.text), t.line))
    return s


# --------------------------------------------------------------------------- packages
def parse_dcf(text):
    fields, key = {}, None
    for line in text.splitlines():
        if not line.strip():
            continue
        if line[0] in " \t" and key:
            fields[key] += " " + line.strip()
            continue
        if ":" in line:
            key, _, val = line.partition(":")
            key = key.strip()
            fields[key] = val.strip()
    return fields


def dcf_packages(value):
    out = []
    for x in (value or "").split(","):
        name = re.sub(r"\(.*?\)", "", x).strip()
        if name and name != "R":
            out.append(name)
    return out


def parse_namespace(text):
    ns = {"export": [], "exportPattern": [], "import": [], "importFrom": defaultdict(list), "useDynLib": []}
    text = re.sub(r"#[^\n]*", "", text)
    for m in re.finditer(r"\b(export|exportPattern|exportClasses|exportMethods|import|importFrom|useDynLib|S3method)\s*\(([^)]*)\)", text):
        kind = m.group(1)
        args = [_unquote(a.strip()) for a in m.group(2).split(",") if a.strip()]
        args = [a for a in args if "=" not in a]
        if kind in ("export", "exportClasses", "exportMethods"):
            ns["export"] += args
        elif kind == "exportPattern":
            ns["exportPattern"] += args
        elif kind == "import":
            ns["import"] += args
        elif kind == "importFrom" and args:
            ns["importFrom"][args[0]] += args[1:]
        elif kind == "useDynLib" and args:
            ns["useDynLib"].append(args[0])
    ns["importFrom"] = dict(ns["importFrom"])
    return ns


def _read(repo, f):
    try:
        with open(os.path.join(repo, f), errors="ignore", encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


# --------------------------------------------------------------------------- extractor
class Extractor:
    lang = LANG
    extensions = EXTENSIONS
    min_symbol_len = MIN_SYMBOL_LEN
    stop = STOP

    def __init__(self, repo, files, all_tracked, config, scope, rscript=None):
        self.repo, self.files, self.config, self.scope = repo, files, config, scope
        self.scope_set = set(files)
        self.all_tracked = all_tracked
        self.tracked_set = set(all_tracked)
        self.errors = []
        env = os.environ.get("ARCHGRAPH_RSCRIPT")
        if rscript is None:
            rscript = env if env else shutil.which("Rscript")
        self.rscript = None if (rscript or "").lower() in ("", "none", "0", "false") else rscript
        self.approximate = False if self.rscript else "regex tokenizer (Rscript not available)"
        self.method = ("base R parser (parse + getParseData via Rscript --vanilla); see languages/r.md"
                       if self.rscript else "regex tokenizer fallback (no Rscript); see languages/r.md")
        self.packages = {}
        for f in all_tracked:
            if os.path.basename(f) == "DESCRIPTION":
                d = os.path.dirname(f)
                desc = parse_dcf(_read(repo, f))
                if not desc.get("Package"):
                    continue
                nsf = os.path.join(d, "NAMESPACE") if d else "NAMESPACE"
                ns = parse_namespace(_read(repo, nsf)) if nsf in self.tracked_set else parse_namespace("")
                self.packages[d] = {
                    "name": desc["Package"], "dir": d or ".",
                    "imports": dcf_packages(desc.get("Imports")), "depends": dcf_packages(desc.get("Depends")),
                    "linking_to": dcf_packages(desc.get("LinkingTo")), "suggests": dcf_packages(desc.get("Suggests")),
                    "namespace": ns,
                }
        self.pkg_by_name = {p["name"]: d for d, p in self.packages.items()}
        self.scans = {}

    # ---- helpers
    def package_dir(self, f):
        best = None
        for d in self.packages:
            if d == "" or f.startswith(d + "/"):
                if best is None or len(d) > len(best):
                    best = d
        return best

    def in_namespace(self, f):
        """Package dir if ``f`` is a package source file (under <pkg>/R/), else None."""
        d = self.package_dir(f)
        if d is None:
            return None
        rel = f[len(d) + 1:] if d else f
        return d if rel.startswith("R/") and rel.count("/") == 1 else None

    def label(self, f):
        d = self.in_namespace(f)
        if d is not None:
            return "%s/%s" % (self.packages[d]["name"], os.path.basename(f))
        return f

    def owner_ok(self, f, role):
        return role != "test"

    def classify(self, f):
        if is_test_path(f):
            return "test"
        if os.path.basename(f) == "RcppExports.R":
            return "generated"
        return None

    def default_component(self, f):
        d = self.package_dir(f)
        if d is not None:
            return self.packages[d]["name"]
        parts = f.split("/")[:-1]
        return "/".join(parts[:2]) if parts else "(root)"

    def meta(self):
        return {"rscript": self.rscript, "packages": [
            {k: v for k, v in p.items() if k != "namespace"} for p in self.packages.values()]}

    def resolve_source(self, f, path):
        cands = [os.path.normpath(os.path.join(os.path.dirname(f), path)), os.path.normpath(path)]
        cands += [os.path.normpath(os.path.join(r, path)) for r in self.scope if r not in (".", "")]
        d = self.package_dir(f)
        if d:
            cands.append(os.path.normpath(os.path.join(d, path)))
        for c in cands:
            if c in self.tracked_set:
                return c
        return None

    # ---- extraction
    def _tokens(self):
        toks, errs = {}, {}
        if self.rscript:
            try:
                toks, errs = run_rscript(self.rscript, self.repo, self.files)
            except (RuntimeError, OSError) as e:
                self.errors.append({"file": "(Rscript)", "error": str(e), "recovered": True})
                self.rscript = None
                self.approximate = "regex tokenizer (Rscript failed)"
                self.method = "regex tokenizer fallback (Rscript failed); see languages/r.md"
        for f in self.files:
            if f in errs or f not in toks:
                if f in errs:
                    self.errors.append({"file": f, "error": "R parse error (%s); regex tokenizer used" % errs[f][:120],
                                        "recovered": True})
                    if not self.approximate:
                        self.approximate = "regex tokenizer for files R could not parse"
                toks[f] = tokenize_fallback(_read(self.repo, f))
        return toks

    def extract(self, nodes, roles):
        toks = self._tokens()
        imports, defs_by_file, inherits, unresolved = [], {}, [], []
        for f in self.files:
            s = analyse_tokens(toks[f])
            self.scans[f] = s
            node = nodes[f]
            text = _read(self.repo, f)
            node.loc = sum(1 for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#"))
            ns_dir = self.in_namespace(f)
            node.kind = "package-file" if ns_dir is not None else "script"
            pkg_dir = self.package_dir(f)
            for d in s.defs:
                if ns_dir is not None:
                    d["ns"] = self.packages[ns_dir]["name"]
            node.defs = s.defs
            defs_by_file[f] = s.defs
            ext = Counter()
            for path, line in s.sources:
                tgt = self.resolve_source(f, path)
                if tgt and tgt != f:
                    if tgt in self.scope_set:
                        imports.append((f, tgt, {"line": line, "text": 'source("%s")' % path}))
                    else:
                        ext["<out-of-scope>"] += 1
                elif not tgt:
                    unresolved.append({"file": f, "include": path, "line": line})
            for pkg, line in s.libs:
                if pkg not in self.pkg_by_name:
                    ext[pkg] += 1
            for pkg, name, line, internal in s.ns_uses:
                if pkg not in self.pkg_by_name:
                    ext[pkg] += 1
            node.external = dict(ext)
            flags = {}
            if ns_dir is not None:
                flags["shared_namespace"] = self.packages[ns_dir]["name"]
            if s.abstract:
                flags["abstract"] = True
            if s.calls:
                flags["dot_call"] = sorted({c for c, _ in s.calls})[:50]
            if s.modules:
                flags["rcpp_modules"] = sorted({m for m, _ in s.modules})
            if ns_dir is None and (s.rscript or text.startswith("#!")):
                flags["entry"] = ["rscript"]
            node.flags.update(flags)
            for cls, base, line in s.inherits:
                inherits.append((f, cls, base))
            if pkg_dir is not None and ns_dir is None and node.kind == "script":
                node.flags.setdefault("package", self.packages[pkg_dir]["name"])
        self._resolve(nodes, roles, imports)
        return {"imports": imports, "defs": defs_by_file, "inherits": inherits, "namespaces": [],
                "unresolved": unresolved}

    def _resolve(self, nodes, roles, imports):
        # definers per package namespace, and per file
        ns_defs = defaultdict(lambda: defaultdict(list))   # pkg dir -> name -> [files]
        file_defs = {}
        for f, s in self.scans.items():
            names = {d["name"] for d in s.defs}
            file_defs[f] = names
            d = self.in_namespace(f)
            if d is not None and roles.get(f) != "test":
                for name in names:
                    ns_defs[d][name].append(f)

        def definer(pkg_dir, name, exported_only):
            files = ns_defs.get(pkg_dir, {}).get(name)
            if not files:
                return None
            if exported_only:
                ns = self.packages[pkg_dir]["namespace"]
                if ns["export"] or ns["exportPattern"]:
                    ok = name in ns["export"] or any(re.search(p, name) for p in ns["exportPattern"])
                    if not ok:
                        return None
            return sorted(files)[-1]  # collation order: the last definition wins at load time

        src_of = defaultdict(list)
        for src, dst, _ in imports:
            src_of[src].append(dst)

        def sourced_closure(f):
            seen, order, stack = {f}, [], list(src_of.get(f, []))
            while stack:
                x = stack.pop(0)
                if x in seen:
                    continue
                seen.add(x)
                order.append(x)
                stack += src_of.get(x, [])
            return order

        uses, inh = [], []
        for f, s in self.scans.items():
            own = file_defs[f]
            home = self.in_namespace(f)
            pkg_dir = self.package_dir(f)
            if home is None and roles.get(f) == "test" and pkg_dir is not None:
                home = pkg_dir  # testthat runs tests inside the package namespace
            visible = []  # (pkg_dir, exported_only, only_names)
            if home is not None:
                ns = self.packages[home]["namespace"]
                for p in ns["import"]:
                    if p in self.pkg_by_name:
                        visible.append((self.pkg_by_name[p], True, None))
                for p, names in ns["importFrom"].items():
                    if p in self.pkg_by_name:
                        visible.append((self.pkg_by_name[p], True, set(names)))
                for p in self.packages[home]["depends"]:
                    if p in self.pkg_by_name:
                        visible.append((self.pkg_by_name[p], True, None))
            for p, _ in s.libs:
                if p in self.pkg_by_name:
                    visible.append((self.pkg_by_name[p], True, None))
            sourced = sourced_closure(f)

            def resolve(name):
                if name in own:
                    return None
                if home is not None:
                    tgt = definer(home, name, False)
                    if tgt:
                        return tgt
                for x in sourced:
                    if name in file_defs.get(x, ()):
                        return x
                for pd, exp_only, only in visible:
                    if only is not None and name not in only:
                        continue
                    tgt = definer(pd, name, exp_only)
                    if tgt:
                        return tgt
                return None

            for name, line in s.uses:
                tgt = resolve(name)
                if tgt and tgt != f:
                    uses.append((f, tgt, name, line))
            for pkg, name, line, internal in s.ns_uses:
                if pkg in self.pkg_by_name:
                    tgt = definer(self.pkg_by_name[pkg], name, not internal)
                    if tgt and tgt != f:
                        uses.append((f, tgt, name, line))
            for cls, base, line in s.inherits:
                tgt = resolve(base)
                if tgt and tgt != f:
                    inh.append((f, tgt, cls, base))
        self.symbol_uses, self.inherit_uses = uses, inh

    def resolved_symbols(self):
        return self.symbol_uses

    def resolved_inherits(self):
        return self.inherit_uses

    def usages(self, f, names, namespaces):  # pragma: no cover - resolved_symbols is used
        return Counter(), {}
