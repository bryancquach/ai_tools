"""Cross-language edges (IMPLEMENTATION-PLAN.md §6): what makes a mixed repo one graph.

Each rule emits ``type: "crosslang"`` edges with ``via`` and evidence. Both ends must be in scope.

| via | detection | edge |
|---|---|---|
| ``pybind11`` (also ``nanobind``, ``boost-python``, ``cpython``) | C++ ``PYBIND11_MODULE(name, m)`` (or CMake ``pybind11_add_module(name src)``) and a Python import of ``<repo pkg>.name`` that has no ``.py`` source | Python file (and the ``.pyi`` stub) -> the TU |
| ``cpython-ext`` | ``Extension("pkg.mod", sources=[...])`` in ``setup.py`` / ``ext-modules`` in ``pyproject.toml`` | importer of ``pkg.mod`` -> each C/C++ source |
| ``rcpp`` | R ``.Call(`_pkg_fn`)`` -> the C++ file that has ``// [[Rcpp::export]]`` on ``fn``; R ``loadModule("m")`` -> the C++ file with ``RCPP_MODULE(m)`` | R file -> C++ file |

When several TUs define the same module name (``_core`` in several sub-projects), the one nearest
to the importing file (longest common path prefix) wins.
"""
import os
import re
from collections import defaultdict

from ..model import Edge

CMAKE_PYMOD_RE = re.compile(r"\b(pybind11_add_module|nanobind_add_module|python_add_library|Python_add_library|"
                            r"Python3_add_library)\s*\(([^)]*)\)", re.I)
CMAKE_KEYWORDS = {"MODULE", "SHARED", "STATIC", "THIN_LTO", "OPT_SIZE", "NO_EXTRAS", "WITH_SOABI", "EXCLUDE_FROM_ALL",
                  "SYSTEM", "NB_STATIC", "NB_SHARED", "STABLE_ABI", "FREE_THREADED", "LTO", "NOMINSIZE", "NOSTRIP",
                  "NB_DOMAIN", "PROTECT_STACK", "NB_SUPPRESS_WARNINGS"}
EXTENSION_RE = re.compile(r"\bExtension\s*\(\s*(?:name\s*=\s*)?[\"']([\w.]+)[\"']\s*,\s*(?:sources\s*=\s*)?\[([^\]]*)\]", re.S)
PYPROJECT_EXT_RE = re.compile(r"\bname\s*=\s*[\"']([\w.]+)[\"']\s*,\s*sources\s*=\s*\[([^\]]*)\]", re.S)
PY_VIA = {"pybind11": "pybind11", "nanobind": "nanobind", "boost-python": "boost-python", "cpython": "cpython"}


def _read(repo, f):
    try:
        with open(os.path.join(repo, f), errors="ignore") as fh:
            return fh.read()
    except OSError:
        return ""


def _common(a, b):
    n = 0
    for x, y in zip(a.split("/"), b.split("/")):
        if x != y:
            break
        n += 1
    return n


def nearest(cands, f):
    return sorted(cands, key=lambda c: (-_common(c, f), c))[0]


def cmake_python_modules(repo, tracked):
    """Module name -> source files from pybind11_add_module(...) and friends."""
    tracked_set = set(tracked)
    out = defaultdict(set)
    for cm in tracked:
        if os.path.basename(cm) != "CMakeLists.txt":
            continue
        base = os.path.dirname(cm)
        text = re.sub(r"#[^\n]*", "", _read(repo, cm))
        for m in CMAKE_PYMOD_RE.finditer(text):
            toks = [a or b for a, b in re.findall(r'"([^"]*)"|(\S+)', m.group(2))]
            if not toks:
                continue
            name, rest = toks[0], toks[1:]
            for t in rest:
                if t.upper() in CMAKE_KEYWORDS or "${" in t and "CMAKE_CURRENT_SOURCE_DIR" not in t:
                    continue
                t = t.replace("${CMAKE_CURRENT_SOURCE_DIR}/", "").replace("${CMAKE_CURRENT_LIST_DIR}/", "")
                p = os.path.normpath(os.path.join(base, t))
                if p in tracked_set:
                    out[name].add(p)
    return out


def cpython_extensions(repo, tracked):
    """Dotted extension module -> C/C++ sources, from setup.py Extension(...) / pyproject ext-modules."""
    tracked_set = set(tracked)
    out = defaultdict(set)
    for f in tracked:
        base = os.path.basename(f)
        if base not in ("setup.py", "pyproject.toml"):
            continue
        d = os.path.dirname(f)
        text = _read(repo, f)
        rx = EXTENSION_RE if base == "setup.py" else PYPROJECT_EXT_RE
        for m in rx.finditer(text):
            for src in re.findall(r"[\"']([^\"']+)[\"']", m.group(2)):
                p = os.path.normpath(os.path.join(d, src))
                if p in tracked_set:
                    out[m.group(1)].add(p)
    return out


class _Edges:
    def __init__(self, nodes):
        self.nodes = nodes
        self.edges = {}

    def add(self, src, dst, via, ev):
        if src == dst or src not in self.nodes or dst not in self.nodes:
            return
        e = self.edges.get((src, dst))
        if e is None:
            self.edges[(src, dst)] = e = Edge(src=src, dst=dst, type="crosslang", via=via)
        if len(e.evidence) < 3 and ev not in e.evidence:
            e.evidence.append(ev)

    def result(self):
        return [self.edges[k] for k in sorted(self.edges)]


def python_native(repo, tracked, nodes, py, out):
    mods = defaultdict(set)
    via_of = {}
    for f, n in nodes.items():
        if n.lang != "cpp":
            continue
        for m in (n.flags.get("bind") or {}).get("python_module", []):
            mods[m].add(f)
            tags = [t for t in n.flags.get("entry", []) if t in PY_VIA]
            via_of[f] = PY_VIA[tags[0]] if tags else "pybind11"
    for name, srcs in cmake_python_modules(repo, tracked).items():
        if not mods.get(name):
            for s_ in srcs:
                if s_ in nodes:
                    mods[name].add(s_)
                    via_of.setdefault(s_, "pybind11")
    exts = cpython_extensions(repo, tracked)
    if not mods and not exts:
        return
    for f in py.files:
        for dotted, line, text in py.imported.get(f, []):
            top = dotted.split(".")[0]
            resolved = py.lookup(dotted, f)
            if resolved and resolved.endswith(".py"):
                continue
            ev = {"line": line, "text": text}
            if dotted in exts:
                for s_ in sorted(exts[dotted]):
                    out.add(f, s_, "cpython-ext", ev)
                continue
            tail = dotted.rsplit(".", 1)[-1]
            if tail in mods and (top in py.top_packages or resolved):
                tu = nearest(mods[tail], f)
                out.add(f, tu, via_of.get(tu, "pybind11"), ev)
    # stubs describe the native module: stub -> TU
    for f in py.files:
        if not f.endswith(".pyi"):
            continue
        name = py.module_of.get(f)
        if not name:
            continue
        if py.lookup(name, f) != f:  # a .py with the same module name exists
            continue
        tail = name.rsplit(".", 1)[-1]
        if tail in mods:
            tu = nearest(mods[tail], f)
            out.add(f, tu, via_of.get(tu, "pybind11"), {"line": 1, "text": "stub for native module %s" % name})
        elif name in exts:
            for s_ in sorted(exts[name]):
                out.add(f, s_, "cpython-ext", {"line": 1, "text": "stub for extension %s" % name})


def r_native(nodes, rr, out):
    exports = defaultdict(set)
    modules = defaultdict(set)
    for f, n in nodes.items():
        if n.lang != "cpp":
            continue
        b = n.flags.get("bind") or {}
        for x in b.get("rcpp_export", []):
            exports[x].add(f)
        for x in b.get("rcpp_module", []):
            modules[x].add(f)
    if not exports and not modules:
        return
    pkg_names = {p["name"] for p in rr.packages.values()}
    for f in rr.files:
        s = rr.scans.get(f)
        if s is None:
            continue
        for target, line in s.calls:
            fn = target
            for p in pkg_names:
                if target.startswith("_%s_" % p):
                    fn = target[len(p) + 2:]
                    break
            if fn in exports:
                out.add(f, nearest(exports[fn], f), "rcpp", {"line": line, "text": ".Call(%s)" % target})
        for m, line in s.modules:
            if m in modules:
                out.add(f, nearest(modules[m], f), "rcpp", {"line": line, "text": 'loadModule("%s")' % m})


def resolve_script(path, f, tracked, by_base):
    """A script path seen in a command block -> tracked file, or None.

    Paths are usually container paths (``/app/scripts/x.py``), so the match is by path suffix: the
    longest trailing run of components that names exactly one tracked file. A bare basename
    matches only if it is unique in the repo.
    """
    path = re.sub(r"\$\{[^}]*\}|~\{[^}]*\}", "", path).lstrip("./")
    parts = [p for p in path.split("/") if p]
    if not parts:
        return None
    cands = by_base.get(parts[-1], [])
    for k in range(len(parts), 0, -1):
        suffix = "/".join(parts[-k:])
        hit = [c for c in cands if c == suffix or c.endswith("/" + suffix)]
        if len(hit) == 1:
            return hit[0]
        if len(hit) > 1 and k == len(parts):
            return nearest(hit, f)
    return None


def wdl_commands(tracked, nodes, wdl, out, py=None):
    by_base = defaultdict(list)
    for t in tracked:
        if t.endswith((".py", ".R", ".r", ".sh")):
            by_base[os.path.basename(t)].append(t)
    for f, scripts in wdl.scripts.items():
        for path, line in scripts:
            if path.startswith("python -m "):
                mod = path[len("python -m "):]
                tgt = None
                if py is not None:
                    tgt = py.lookup(mod + ".__main__", f) or py.lookup(mod, f)
                if tgt:
                    out.add(f, tgt, "wdl-command", {"line": line, "text": path})
                continue
            tgt = resolve_script(path, f, tracked, by_base)
            if tgt:
                out.add(f, tgt, "wdl-command", {"line": line, "text": path})


def kotlin_resources(tracked, nodes, kt, out):
    """String literals naming an in-repo resource (``"workflows/x.wdl"``) -> that file.

    Resolution is by path suffix, preferring a file under the same Gradle module's
    ``src/*/resources/``; ``${...}`` parts of templates are dropped first.
    """
    by_base = defaultdict(list)
    for t in tracked:
        if t.endswith((".wdl", ".py", ".R", ".sh")):
            by_base[os.path.basename(t)].append(t)
    for f, strings in kt.resource_strings.items():
        mod = kt.module_of(f)
        for line, lit in strings:
            lit = lit.replace("{}", "")
            if not os.path.basename(lit) or os.path.basename(lit).startswith("."):
                continue
            tgt = resolve_script(lit, f, tracked, by_base)
            if tgt is None and mod:
                local = [c for c in by_base.get(os.path.basename(lit), [])
                         if c.startswith((mod + "/") if mod != "." else "") and "/resources/" in c]
                if len(local) == 1:
                    tgt = local[0]
            if tgt:
                out.add(f, tgt, "kotlin-resource", {"line": line, "text": '"%s"' % lit})


def build(repo, tracked, nodes, extractors):
    out = _Edges(nodes)
    if "kotlin" in extractors:
        kotlin_resources(tracked, nodes, extractors["kotlin"], out)
    if "wdl" in extractors:
        wdl_commands(tracked, nodes, extractors["wdl"], out, extractors.get("python"))
    if "cpp" in extractors and "python" in extractors:
        python_native(repo, tracked, nodes, extractors["python"], out)
    if "cpp" in extractors and "r" in extractors:
        r_native(nodes, extractors["r"], out)
    return out.result()
