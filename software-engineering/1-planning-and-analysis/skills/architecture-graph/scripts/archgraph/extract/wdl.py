"""WDL extractor: imports, workflows/tasks/structs, calls, and scripts run by command blocks.

* ``import "x.wdl" [as alias]`` resolves relative to the importing file (http(s) is external).
  The default alias is the file's basename without ``.wdl``.
* ``call alias.name [as y]`` is a symbol use of ``name`` in the aliased file; ``call name`` is local.
  Struct types declared in imported files and used in declarations are uses too. Weight = calls.
* Command blocks (``command <<< >>>`` / ``command { }``) running ``python[3] <x>.py``, ``Rscript <x>.R``
  or ``bash <x>.sh`` are recorded for ``wdl-command`` cross-language edges.
* WDL-specific results (dead tasks, tasks shared by 3+ workflows, sub-workflow depth) are in
  ``meta.lang_meta.wdl`` and become findings.
"""
import os
import re
from collections import Counter, defaultdict

LANG = "wdl"
EXTENSIONS = (".wdl",)
MIN_SYMBOL_LEN = 1
STOP = set()

IMPORT_RE = re.compile(r'^[ \t]*import[ \t]+"([^"]+)"(?:[ \t]+as[ \t]+(\w+))?', re.M)
DEF_RE = re.compile(r"^[ \t]*(workflow|task|struct)[ \t]+(\w+)[ \t]*\{", re.M)
CALL_RE = re.compile(r"\bcall[ \t]+([\w.]+)(?:[ \t]+as[ \t]+(\w+))?")
COMMAND_RE = re.compile(r"\bcommand[ \t]*(<<<|\{)")
SCRIPT_RE = re.compile(r"(?:^|[\s;&|(`'\"])(?:python3?|Rscript|bash|sh)[ \t]+(?:-[\w-]+[ \t]+)*"
                       r"[\"']?([~\w./${}-]+\.(?:py|R|r|sh))\b")
PY_MODULE_RUN_RE = re.compile(r"\bpython3?[ \t]+-m[ \t]+([A-Za-z_][\w.]*)")
DIRECT_SCRIPT_RE = re.compile(r"(?:^|[\s;&|(])((?:/|\./)?[\w./-]+/[\w.-]+\.(?:py|R|r))\b")


def is_test_path(path):
    parts = path.split("/")
    base = parts[-1]
    return bool(re.search(r"(_test|Test|_tests|Tests)\.wdl$", base)) or \
        any(re.match(r"tests?$", p, re.I) for p in parts[:-1])


def strip_comments(text):
    """Drop ``#`` comments outside strings; keep line structure."""
    out = []
    for line in text.split("\n"):
        q = None
        cut = len(line)
        for i, ch in enumerate(line):
            if q:
                if ch == q and line[i - 1] != "\\":
                    q = None
            elif ch in "\"'":
                q = ch
            elif ch == "#":
                cut = i
                break
        out.append(line[:cut])
    return "\n".join(out)


def blocks(text, start_re):
    """(start, end, body) of each command block."""
    out = []
    for m in start_re.finditer(text):
        if m.group(1) == "<<<":
            j = text.find(">>>", m.end())
            end = len(text) if j < 0 else j
        else:
            depth, j = 1, m.end()
            while j < len(text) and depth:
                if text[j] == "{" and text[j - 1] != "$" and text[j - 1] != "~":
                    depth += 1
                elif text[j] == "}":
                    depth -= 1
                j += 1
            end = j - 1
        out.append((m.start(), end, text[m.end():end]))
    return out


def definition_spans(text):
    """[(kind, name, start, end)] of top-level workflow/task/struct bodies."""
    out = []
    for m in DEF_RE.finditer(text):
        depth, j = 1, m.end()
        while j < len(text) and depth:
            c = text[j]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
            elif text.startswith("<<<", j):
                k = text.find(">>>", j + 3)
                j = len(text) if k < 0 else k + 3
                continue
            j += 1
        out.append((m.group(1), m.group(2), m.start(), j))
    return out


class Extractor:
    lang = LANG
    method = "regex over comment-stripped WDL (imports, calls, structs); see languages/wdl.md"
    extensions = EXTENSIONS
    min_symbol_len = MIN_SYMBOL_LEN
    stop = STOP

    def __init__(self, repo, files, all_tracked, config, scope):
        self.repo, self.files, self.config, self.scope = repo, files, config, scope
        self.scope_set = set(files)
        self.tracked_set = set(all_tracked)
        self.errors = []
        self.parsed = {}
        self.scripts = {}  # file -> [(script path, line)]
        self.symbol_uses, self.inherit_uses = [], []
        self.report = {}

    def label(self, f):
        i = f.find("/resources/")
        return f[i + len("/resources/"):] if i >= 0 else f

    def owner_ok(self, f, role):
        return role != "test"

    def classify(self, f):
        return "test" if is_test_path(f) else None

    def default_component(self, f):
        d = os.path.dirname(self.label(f))
        if d:
            return d
        return os.path.basename(os.path.dirname(f)) or "(root)"

    def meta(self):
        return self.report

    def _read(self, f):
        try:
            with open(os.path.join(self.repo, f), errors="ignore") as fh:
                return fh.read()
        except OSError as e:
            self.errors.append({"file": f, "error": str(e)})
            return ""

    def extract(self, nodes, roles):
        imports, defs_by_file, unresolved = [], {}, []
        aliases = {}
        for f in self.files:
            raw = self._read(f)
            text = strip_comments(raw)
            node = nodes[f]
            node.loc = sum(1 for line in text.splitlines() if line.strip())
            line_of = lambda off, t=text: t.count("\n", 0, off) + 1
            spans = definition_spans(text)
            node.defs = [{"name": n, "kind": k, "line": line_of(s)} for k, n, s, _ in spans]
            defs_by_file[f] = node.defs
            node.kind = "workflow" if any(k == "workflow" for k, _, _, _ in spans) else "tasks"
            ext = Counter()
            al = {}
            for m in IMPORT_RE.finditer(text):
                path, alias = m.group(1), m.group(2)
                alias = alias or os.path.splitext(os.path.basename(path))[0]
                line = line_of(m.start())
                if re.match(r"https?://", path):
                    ext[path.split("/")[2]] += 1
                    continue
                tgt = os.path.normpath(os.path.join(os.path.dirname(f), path))
                if tgt in self.tracked_set:
                    al[alias] = tgt
                    if tgt in self.scope_set:
                        imports.append((f, tgt, {"line": line, "text": m.group(0).strip()}))
                    else:
                        ext["<out-of-scope>"] += 1
                else:
                    unresolved.append({"file": f, "include": path, "line": line})
            aliases[f] = al
            node.external = dict(ext)
            calls = []
            for kind, name, s, e in spans:
                if kind != "workflow":
                    continue
                for m in CALL_RE.finditer(text, s, e):
                    calls.append((name, m.group(1), line_of(m.start())))
            scripts = []
            for start, end, body in blocks(text, COMMAND_RE):
                base = line_of(start)
                for rx in (SCRIPT_RE, DIRECT_SCRIPT_RE):
                    for m in rx.finditer(body):
                        scripts.append((m.group(1), base + body.count("\n", 0, m.start())))
                for m in PY_MODULE_RUN_RE.finditer(body):
                    scripts.append(("python -m " + m.group(1), base + body.count("\n", 0, m.start())))
            self.scripts[f] = scripts
            self.parsed[f] = {"spans": spans, "calls": calls, "text": text}
        self._resolve(nodes, roles, aliases)
        return {"imports": imports, "defs": defs_by_file, "inherits": [], "namespaces": [],
                "unresolved": unresolved}

    def _resolve(self, nodes, roles, aliases):
        kinds = {}  # (file, name) -> kind
        for f, p in self.parsed.items():
            for k, n, _, _ in p["spans"]:
                kinds[(f, n)] = k
        call_edges = []  # ((file, workflow), (file, callee), line)
        uses = []
        for f, p in self.parsed.items():
            for wf, target, line in p["calls"]:
                if "." in target:
                    alias, name = target.split(".", 1)
                    tf = aliases[f].get(alias)
                else:
                    name, tf = target, f
                if tf is None:
                    continue
                call_edges.append(((f, wf), (tf, name), line))
                if tf != f:
                    uses.append((f, tf, name, line))
            # struct types from imported files used in declarations
            imported_structs = {}
            for alias, tf in aliases[f].items():
                q = self.parsed.get(tf)
                for k, n, _, _ in (q["spans"] if q else []):
                    if k == "struct":
                        imported_structs[n] = tf
            if imported_structs:
                text = p["text"]
                for m in re.finditer(r"\b([A-Z]\w*)\b[?+]?\s+\w+", text):
                    tf = imported_structs.get(m.group(1))
                    if tf:
                        uses.append((f, tf, m.group(1), text.count("\n", 0, m.start()) + 1))
        self.symbol_uses = uses
        # workflow-level analysis: dead tasks, shared tasks, sub-workflow depth
        callers = defaultdict(set)
        sub = defaultdict(set)
        for (wf_f, wf), (tf, name), _ in call_edges:
            if roles.get(wf_f) == "test":
                continue
            callers[(tf, name)].add((wf_f, wf))
            if kinds.get((tf, name)) == "workflow":
                sub[(wf_f, wf)].add((tf, name))
        prod = [f for f in self.parsed if roles.get(f) != "test"]
        dead = sorted([f, n] for f in prod for k, n, _, _ in self.parsed[f]["spans"]
                      if k == "task" and not callers.get((f, n)))
        shared = sorted(([f, n, len(c)] for (f, n), c in callers.items() if len(c) >= 3 and kinds.get((f, n)) == "task"),
                        key=lambda x: (-x[2], x[0], x[1]))
        depth = {}

        def d(w, seen=()):
            if w in depth:
                return depth[w]
            if w in seen:
                return 0
            depth[w] = 1 + max((d(x, seen + (w,)) for x in sub.get(w, ())), default=0)
            return depth[w]

        workflows = [(f, n) for f in prod for k, n, _, _ in self.parsed[f]["spans"] if k == "workflow"]
        deep = sorted(([f, n, d((f, n))] for f, n in workflows if d((f, n)) > 3), key=lambda x: (-x[2], x[0]))
        imported = {t for f, al in aliases.items() if roles.get(f) != "test" for t in al.values()}
        for f in prod:
            if nodes[f].kind == "workflow" and f not in imported:
                nodes[f].flags["entry"] = ["wdl-workflow"]
        self.report = {"dead_tasks": dead, "shared_tasks": shared, "deep_workflows": deep,
                       "workflows": len(workflows),
                       "tasks": sum(1 for f in prod for k, _, _, _ in self.parsed[f]["spans"] if k == "task"),
                       "calls": len(call_edges)}

    def resolved_symbols(self):
        return self.symbol_uses

    def resolved_inherits(self):
        return self.inherit_uses

    def usages(self, f, names, namespaces):  # pragma: no cover
        return Counter(), {}
