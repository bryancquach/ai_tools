"""Language registry and the language-neutral parts of extraction.

Each language module exposes an ``Extractor`` class with:

* ``lang``, ``extensions``, ``min_symbol_len``, ``stop``
* ``classify(f) -> role or None`` (test/generated detection beyond the shared rules)
* ``extract(nodes, roles) -> dict(imports, defs, inherits, namespaces, unresolved)``
* ``usages(f, names, namespaces) -> (Counter, {name: [lines]})``
* ``owner_ok(f, role)``: may this file own a symbol definition?
* ``label(f)``, ``default_component(f)``, ``meta()``
* optional ``local_names(f) -> set``: locally declared names; a use of one of them never links
  to an owner outside f's import closure (no missing-import edge from a shadowing local)

This module turns definitions and usages into **symbol edges**: file A uses a name whose
unique definer is file B. Ambiguous names are resolved through A's import closure,
preferring a direct import (IMPLEMENTATION-PLAN.md §12, lesson 5).
"""
import datetime
import os
import re
import subprocess
from collections import Counter, defaultdict

from .. import config as cfgmod
from ..graphalgo import Condensation, Digraph
from ..model import TOOL_VERSION, Edge, Graph, Node
from . import cpp, crosslang, kotlin, python, r, wdl

REGISTRY = {"cpp": cpp, "python": python, "r": r, "wdl": wdl, "kotlin": kotlin}
VENDORED_RE = re.compile(r"(^|/)(third_party|third-party|thirdparty|vendor|vendored|extern|external|node_modules)/")
GENERATED_RE = re.compile(r"(^|/)(build|generated|gen|_generated)/|_pb2(_grpc)?\.py$|\.pb\.(h|cc)$")


def language_of(path):
    low = path.lower()
    for lang, mod in REGISTRY.items():
        if low.endswith(mod.EXTENSIONS):
            return lang
    return None


def git_ls_files(repo, paths):
    out = subprocess.run(["git", "-C", repo, "ls-files", "-z", "--"] + list(paths),
                         check=True, capture_output=True, text=True).stdout
    return sorted(f for f in out.split("\0") if f)


def git_head(repo):
    try:
        return subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], check=True,
                              capture_output=True, text=True).stdout.strip()
    except subprocess.CalledProcessError:
        return None


def unsupported_counts(files):
    c = Counter()
    for f in files:
        if language_of(f):
            continue
        ext = os.path.splitext(f)[1].lower()
        if ext in (".py", ".pyi", ".r", ".wdl", ".kt", ".java", ".js", ".ts", ".go", ".rs", ".scala",
                   ".rmd", ".qmd", ".sh", ".jl", ".rb", ".swift", ".m", ".cs"):
            c[ext] += 1
    return dict(c)


def run(repo, paths=(".",), config=None, langs=None):
    """Extract graph.json content for ``paths`` (repo-relative) in ``repo``."""
    repo = os.path.abspath(repo)
    config = config or cfgmod.load(repo)
    paths = [p for p in paths] or ["."]
    all_tracked = git_ls_files(repo, ["."])
    in_scope = git_ls_files(repo, paths)
    ignore = config.get("ignore") or []
    if ignore:
        in_scope = [f for f in in_scope if not cfgmod.match_any(f, ignore)]
    by_lang = defaultdict(list)
    for f in in_scope:
        lang = language_of(f)
        if lang and (not langs or lang in langs):
            if getattr(REGISTRY[lang], "is_build_script", None) and REGISTRY[lang].is_build_script(f):
                continue  # packaging/build config (setup.py, *.gradle.kts): not part of the design
            by_lang[lang].append(f)

    g = Graph()
    g.meta = {
        "repo": repo, "head": git_head(repo), "scope": paths,
        "langs": {k: len(v) for k, v in sorted(by_lang.items())},
        "unsupported": unsupported_counts(in_scope),
        "approximate": {}, "generated": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "tool_version": TOOL_VERSION, "config": config.get("_path"),
        "lang_meta": {}, "unresolved": [], "namespaces": {}, "inheritance": [],
    }
    nodes, roles, extractors = {}, {}, {}
    default_comp = set()
    import_edges = []
    defs_by_file = {}
    for lang, files in sorted(by_lang.items()):
        ex = REGISTRY[lang].Extractor(repo, files, all_tracked, config, paths)
        extractors[lang] = ex
        for f in files:
            role = shared_role(f) or ex.classify(f) or "prod"
            roles[f] = role
            comp, configured = component_for(f, config, ex)
            nodes[f] = Node(id=f, label=ex.label(f), lang=lang, kind="", role=role, component=comp)
            if not configured:
                default_comp.add(f)
        res = ex.extract(nodes, roles)
        import_edges += res["imports"]
        defs_by_file.update(res["defs"])
        g.meta["lang_meta"][lang] = ex.meta()
        g.meta.setdefault("extraction", {})[lang] = ex.method
        g.meta["unresolved"] += res["unresolved"]
        g.meta["namespaces"][lang] = res["namespaces"]
        g.meta["inheritance"] += [[f, c, b] for f, c, b in res["inherits"]]
        g.errors += ex.errors
        if getattr(ex, "approximate", False):
            g.meta["approximate"][lang] = ex.approximate
    _dedupe_labels(nodes)
    _separate_components(nodes, default_comp)
    g.nodes = [nodes[f] for f in sorted(nodes)]

    # import edges (merge duplicates, keep up to 3 evidence samples)
    # attrs (type_only, lazy) hold only if every occurrence of the edge has them
    merged, flags = {}, {}
    for rec in import_edges:
        src, dst, ev = rec[:3]
        attrs = rec[3] if len(rec) > 3 else {}
        e = merged.get((src, dst))
        if e is None:
            merged[(src, dst)] = e = Edge(src=src, dst=dst, type="import", weight=1)
            flags[(src, dst)] = dict(attrs)
        else:
            flags[(src, dst)] = {k: v for k, v in flags[(src, dst)].items() if attrs.get(k)}
        if len(e.evidence) < 3:
            e.evidence.append(dict(ev, **{k: True for k in attrs}) if attrs else ev)
    for k, e in merged.items():
        e.attrs = flags[k]
    g.edges = [merged[k] for k in sorted(merged)]

    # symbol + inheritance edges per language
    imp = Digraph(nodes)
    for e in g.edges:
        imp.add_edge(e.src, e.dst)
    closure = Condensation(imp)
    for lang, ex in sorted(extractors.items()):
        lang_defs = {f: d for f, d in defs_by_file.items() if nodes[f].lang == lang}
        if hasattr(ex, "resolved_symbols"):
            sym_edges = aggregate_symbol_uses(ex.resolved_symbols())
            inh_edges = aggregate_inherits(ex.resolved_inherits())
        else:
            sym_edges, inh_edges = symbol_edges(ex, nodes, roles, lang_defs, closure, imp,
                                                g.meta["namespaces"][lang],
                                                [r for r in g.meta["inheritance"] if nodes[r[0]].lang == lang])
        g.edges += sym_edges + inh_edges
    g.edges += crosslang.build(repo, all_tracked, nodes, extractors)
    return g


def aggregate_symbol_uses(uses):
    """(src, dst, name, line) uses -> symbol edges (weight = references, top names, 3 sample lines)."""
    agg = {}
    for src, dst, name, line in uses:
        if src == dst:
            continue
        e = agg.get((src, dst))
        if e is None:
            agg[(src, dst)] = e = {"w": 0, "names": Counter(), "lines": []}
        e["w"] += 1
        e["names"][name] += 1
        if len(e["lines"]) < 3 and line:
            e["lines"].append({"line": line, "name": name})
    return [Edge(src=s_, dst=d, type="symbol", weight=e["w"], names=[n for n, _ in e["names"].most_common(8)],
                 evidence=e["lines"]) for (s_, d), e in sorted(agg.items())]


def aggregate_inherits(uses):
    """(src, dst, cls, base) -> inherit edges."""
    inh = {}
    for src, dst, cls, base in uses:
        if src == dst:
            continue
        e = inh.setdefault((src, dst), Edge(src=src, dst=dst, type="inherit", weight=0))
        e.weight += 1
        if len(e.names) < 8:
            e.names.append("%s : %s" % (cls, base))
    return [inh[k] for k in sorted(inh)]


def shared_role(f):
    if VENDORED_RE.search(f):
        return "vendored"
    if GENERATED_RE.search(f):
        return "generated"
    return None


def component_for(f, config, ex):
    """(component, from_config)."""
    for comp in config.get("components") or []:
        if cfgmod.match_any(f, comp.get("globs", [])):
            return comp["name"], True
    return ex.default_component(f), False


def _separate_components(nodes, default_comp):
    """Default component names shared by two languages get a language suffix (``acme [python]``).

    A C++ ``include/acme`` component and the Python ``acme`` package are different
    layers; merging them would hide the binding between them. Configured components are kept as is.
    """
    langs = defaultdict(set)
    for f in default_comp:
        langs[nodes[f].component].add(nodes[f].lang)
    for f in default_comp:
        n = nodes[f]
        if len(langs[n.component]) > 1 and n.lang != "cpp":
            n.component = "%s [%s]" % (n.component, n.lang)


def _dedupe_labels(nodes):
    seen = Counter(n.label for n in nodes.values())
    for n in nodes.values():
        if seen[n.label] > 1:
            n.label = n.id


def symbol_owners(ex, nodes, roles, defs_by_file):
    """name -> sorted list of files that may own it (language-specific eligibility + filters)."""
    owners = defaultdict(set)
    kinds = {}
    for f, defs in defs_by_file.items():
        if not ex.owner_ok(f, roles[f]):
            continue
        for d in defs:
            name = d["name"]
            if len(name) < ex.min_symbol_len or name in ex.stop:
                continue
            owners[name].add(f)
            kinds.setdefault(name, d["kind"])
    return {k: sorted(v) for k, v in owners.items()}, kinds


def symbol_edges(ex, nodes, roles, defs_by_file, closure, imp, namespaces, inherits):
    owners, kinds = symbol_owners(ex, nodes, roles, defs_by_file)
    names = set(owners)
    ns = set(namespaces)
    agg = {}
    for f in sorted(defs_by_file):
        counts, lines = ex.usages(f, names, ns)
        local = ex.local_names(f) if hasattr(ex, "local_names") else ()
        desc = None
        for name, c in counts.items():
            own = owners[name]
            if f in own:
                continue
            if len(own) > 1:
                if desc is None:
                    desc = set(closure.mask_to_nodes(closure.descendants_mask(f)))
                cand = [o for o in own if o in desc]
                direct = [o for o in cand if imp.has_edge(f, o)]
                own = direct or cand[:1]
            if name in local:
                # a local declaration shadows the repo symbol: keep only owners f can reach
                # through its imports, so a local never creates a missing-import edge
                if desc is None:
                    desc = set(closure.mask_to_nodes(closure.descendants_mask(f)))
                own = [o for o in own if o in desc]
            for o in own:
                e = agg.get((f, o))
                if e is None:
                    agg[(f, o)] = e = {"w": 0, "names": Counter(), "lines": []}
                e["w"] += c
                e["names"][name] += c
                for ln in lines.get(name, []):
                    if len(e["lines"]) < 3:
                        e["lines"].append({"line": ln, "name": name})
    sym = []
    for (src, dst), e in sorted(agg.items()):
        sym.append(Edge(src=src, dst=dst, type="symbol", weight=e["w"],
                        names=[n for n, _ in e["names"].most_common(8)], evidence=e["lines"]))
    # inheritance: class in file f derives from base owned by file b
    inh = {}
    ns = set(namespaces)
    for f, cls, base in inherits:
        parts = base.split("::")
        if len(parts) > 1 and parts[-2] not in ns:
            continue  # qualified by a namespace the repo doesn't declare (std::streambuf)
        base = parts[-1]
        own = owners.get(base) or []
        own = [o for o in own if o != f]
        if len(own) > 1:
            desc = set(closure.mask_to_nodes(closure.descendants_mask(f)))
            own = [o for o in own if o in desc][:1]
        for o in own:
            e = inh.setdefault((f, o), Edge(src=f, dst=o, type="inherit", weight=0))
            e.weight += 1
            if len(e.names) < 8:
                e.names.append("%s : %s" % (cls, base))
    return sym, [inh[k] for k in sorted(inh)]
