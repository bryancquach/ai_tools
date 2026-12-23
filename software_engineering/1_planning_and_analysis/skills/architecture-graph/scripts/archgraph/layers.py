"""Layer assignment, inferred ordering and layer violations (IMPLEMENTATION-PLAN.md §7.3).

* Components come from config globs or the per-language default (set at extraction).
* Entry points form an ``entry`` band: components that hold an entry marker (``main``,
  a binding module, Rcpp exports), plus components whose only dependents are entry
  components. Tests are a separate band and take no part in layering.
* Without a configured order, the component graph (weights = number of file import edges)
  is made acyclic by dropping the minority direction of each cycle, then sorted by height.
  Dropped edges are layer violations when the majority direction outweighs them 3:1;
  otherwise they are reported as mutual dependencies.
"""
from collections import Counter, defaultdict

from .graphalgo import Digraph, tarjan_scc

VIOLATION_RATIO = 3.0
# Markers that also appear inside library packages (a module with a ``__main__`` guard, the target
# of a console script). They make a component an entry point only when at least half its files
# carry one; ``int main``, binding modules and Rcpp exports are decisive on their own.
WEAK_ENTRY = {"main-guard", "dunder-main", "console-script", "rscript", "controller"}
WEAK_ENTRY_SHARE = 0.5
SMALL_COMPONENT = 8  # same-height neighbours below this size share a display band


def component_edges(graph, comp_of, skip=()):
    w = Counter()
    for u, v, _ in graph.edges():
        if (u, v) in skip:
            continue
        cu, cv = comp_of.get(u), comp_of.get(v)
        if cu is not None and cv is not None and cu != cv:
            w[(cu, cv)] += 1
    return w


def detect_entry(comp_of, entry_files, comp_w, helper_w=None, never=()):
    """Entry components and their groups.

    Seeds are components holding an entry marker (``main``, a binding module, Rcpp exports)
    whose dependents are all entry components. A component without a marker joins the band
    only when every dependent belongs to the same entry group (a private helper of one entry
    point, such as a binding's header). A library shared by several entry points stays a layer.
    """
    comps = set(comp_of.values())
    dependents = defaultdict(set)
    for (a, b) in comp_w:
        dependents[b].add(a)
    seeds = {comp_of[f] for f in entry_files if f in comp_of}
    changed = True
    while changed:
        changed = False
        for c in sorted(seeds):
            if any(d not in seeds for d in dependents[c]):
                seeds.discard(c)
                changed = True
    group = {c: c for c in seeds}
    # helpers join through import edges only (a script a workflow runs is not its private helper),
    # and never when the component is a leaf library by design (WDL task files)
    helper_deps = defaultdict(set)
    for (a, b) in (comp_w if helper_w is None else helper_w):
        helper_deps[b].add(a)
    changed = True
    while changed:
        changed = False
        for c in sorted(comps - set(group) - set(never)):
            deps = helper_deps[c]
            if dependents[c] - deps:
                continue
            if deps and all(d in group for d in deps) and len({group[d] for d in deps}) == 1:
                group[c] = group[next(iter(deps))]
                changed = True
    return set(group)


def entry_marked(nodes, analysed, comp_of, sizes):
    strong, weak = [], Counter()
    weak_files = defaultdict(list)
    for n in analysed:
        tags = set(nodes[n].flags.get("entry") or [])
        if tags - WEAK_ENTRY:
            strong.append(n)
        elif tags:
            weak[comp_of[n]] += 1
            weak_files[comp_of[n]].append(n)
    for c, k in weak.items():
        if k >= WEAK_ENTRY_SHARE * sizes[c]:
            strong += weak_files[c]
    return strong


def infer_order(comps, comp_w, sizes):
    """Return (order top->bottom, heights, dropped edges)."""
    w = {k: v for k, v in comp_w.items() if k[0] in comps and k[1] in comps}
    dropped = []
    while True:
        g = Digraph(sorted(comps))
        for (a, b), x in w.items():
            g.add_edge(a, b, x)
        sccs = [c for c in tarjan_scc(g) if len(c) > 1]
        if not sccs:
            break
        for scc in sccs:
            members = set(scc)
            inside = {k: v for k, v in w.items() if k[0] in members and k[1] in members}
            pairs = [(a, b) for (a, b) in inside if (b, a) in inside and a < b]
            if pairs:
                for a, b in pairs:
                    lo, hi = ((a, b), (b, a)) if inside[(a, b)] < inside[(b, a)] else ((b, a), (a, b))
                    if inside[lo] == inside[hi]:
                        lo, hi = ((a, b), (b, a)) if sizes.get(a, 0) < sizes.get(b, 0) else ((b, a), (a, b))
                    dropped.append({"src": lo[0], "dst": lo[1], "weight": inside[lo], "majority": inside[hi],
                                    "cycle": [lo[0], lo[1]]})
                    del w[lo]
            else:
                lo = min(inside, key=lambda k: (inside[k], k))
                others = [v for k, v in inside.items() if k != lo]
                dropped.append({"src": lo[0], "dst": lo[1], "weight": inside[lo],
                                "majority": min(others) if others else 0, "cycle": sorted(members)})
                del w[lo]
    deps = defaultdict(set)
    for (a, b) in w:
        deps[a].add(b)
    height = {}

    def h(c):
        if c not in height:
            height[c] = 0  # provisional; graph is a DAG now
            height[c] = 1 + max((h(d) for d in deps[c]), default=-1)
        return height[c]

    for c in comps:
        h(c)
    order = sorted(comps, key=lambda c: (-height[c], -sizes.get(c, 0), c))
    for d in dropped:
        d["kind"] = "violation" if d["weight"] * VIOLATION_RATIO <= d["majority"] else "mutual"
    return order, height, dropped


def assign(nodes, analysed, imp, sym, config, skip=()):
    """Compute bands, ordering and file-level violations.

    ``nodes``: id -> Node; ``analysed``: ids of prod/generated nodes; ``imp``/``sym``: Digraphs
    over ``analysed``.
    """
    comp_of = {n: nodes[n].component for n in analysed}
    sizes = Counter(comp_of.values())
    comp_w = component_edges(imp, comp_of)
    sym_w = component_edges(sym, comp_of)
    configured = [c["name"] for c in (config.get("components") or [])]
    allowed = {tuple(p) for p in (config.get("allowed") or [])}
    entry_files = entry_marked(nodes, analysed, comp_of, sizes)

    if configured:
        entry = {c for c in configured if c == "entry"}
        rest = set(sizes) - set(configured)
        order_cfg = [c for c in configured if c in sizes and c not in entry]
        extra, height, dropped = infer_order(rest, comp_w, sizes) if rest else ([], {}, [])
        order = order_cfg + extra
        pos = {c: i for i, c in enumerate(order)}
        height = {c: len(order) - i for i, c in enumerate(order)}
        dropped = []
        for (a, b), x in sorted(comp_w.items()):
            if a in pos and b in pos and pos[a] > pos[b] and (a, b) not in allowed:
                dropped.append({"src": a, "dst": b, "weight": x, "majority": comp_w.get((b, a), 0),
                                "cycle": [a, b], "kind": "violation"})
        order_source = "config"
    else:
        helper_w = component_edges(imp, comp_of, skip) if skip else comp_w
        leaf = defaultdict(set)
        for n in analysed:
            leaf[comp_of[n]].add(nodes[n].lang == "wdl" and nodes[n].kind != "workflow")
        never = {c for c, v in leaf.items() if v == {True}}
        entry = detect_entry(comp_of, entry_files, comp_w, helper_w, never)
        order, height, dropped = infer_order(set(sizes) - entry, comp_w, sizes)
        order_source = "inferred"
    pos = {c: i for i, c in enumerate(order)}
    for c in entry:
        pos[c] = -1
    kind_of = {(d["src"], d["dst"]): d["kind"] for d in dropped}

    # file-level classification of upward edges
    violations, mutual, upward_unused, lib_to_entry = [], [], [], []
    desc_cache = {}
    for u, v, _ in sorted(imp.edges()):
        cu, cv = comp_of[u], comp_of[v]
        if cu == cv or (cu, cv) in allowed or (u, v) in skip:
            continue
        if cu not in entry and cv in entry:
            rec = {"src": u, "dst": v, "src_comp": cu, "dst_comp": cv, "symbol": sym.has_edge(u, v)}
            lib_to_entry.append(rec)
            continue
        if cu in entry or cv in entry:
            continue
        k = kind_of.get((cu, cv))
        if k is None:
            continue
        rec = {"src": u, "dst": v, "src_comp": cu, "dst_comp": cv}
        if k == "mutual":
            rec["symbol"] = sym.has_edge(u, v)
            mutual.append(rec)
        elif sym.has_edge(u, v):
            rec["names"] = []
            violations.append(rec)
        else:
            upward_unused.append(rec)
    for u, v, _ in sorted(sym.edges()):
        cu, cv = comp_of[u], comp_of[v]
        if cu == cv or cu in entry or cv in entry or imp.has_edge(u, v) or (cu, cv) in allowed:
            continue
        if kind_of.get((cu, cv)) == "violation":
            violations.append({"src": u, "dst": v, "src_comp": cu, "dst_comp": cv, "via": "transitive"})

    # display bands
    bands = []
    if entry:
        bands.append({"name": "entry", "kind": "entry", "components": sorted(entry)})
    for c in order:
        prev = bands[-1] if bands else None
        if (prev and prev["kind"] == "layer" and height.get(c) == prev["height"]
                and sizes[c] < SMALL_COMPONENT and all(sizes[x] < SMALL_COMPONENT for x in prev["components"])):
            prev["components"].append(c)
            prev["name"] = " · ".join(prev["components"])
            continue
        bands.append({"name": c, "kind": "layer", "components": [c], "height": height.get(c, 0)})
    return {
        "order_source": order_source,
        "entry": sorted(entry),
        "order": order,
        "height": {c: height.get(c) for c in order},
        "position": pos,
        "dropped": dropped,
        "violations": violations,
        "mutual": mutual,
        "upward_unused": upward_unused,
        "lib_to_entry": lib_to_entry,
        "bands": bands,
        "matrix": {"import": [[a, b, x] for (a, b), x in sorted(comp_w.items())],
                   "symbol": [[a, b, x] for (a, b), x in sorted(sym_w.items())]},
        "sizes": dict(sizes),
    }
