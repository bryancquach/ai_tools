"""Node, component and global metrics; composite risk and god scores; node classes (§7.2)."""
import math
from collections import Counter, defaultdict

from . import graphalgo as ga
from . import layers as layermod

PARAMS = {
    "risk": {"impact": {"blast": 0.5, "pagerank_sym": 0.25, "betweenness": 0.25},
             "likelihood": {"commits": 0.4, "fixes": 0.35, "loc": 0.25},
             "exposure": {"0": 1.0, "1-2": 0.8, "3+": 0.6}},
    "god": ["loc", "sym_out", "fan_out", "blast", "pagerank_sym"],
    "classes": {"hub_blast_top": 0.10, "hub_max_fan_out": 2, "unstable_commits_top": 0.20,
                "god_top": 0.10, "god_sym_out_top": 0.10, "god_loc_top": 0.20,
                "integration_pull_in_top": 0.10, "bottleneck_top_n": 3,
                "unstable_min_commits": 10, "unstable_min_fixes": 3},
    "betweenness_exact_max_nodes": 2000, "betweenness_sample_k": 500, "betweenness_seed": 1,
    "transitive_reduction_max_nodes": 3000, "louvain_seed": 1,
    "transitive_reliance_min_weight": 3,
}


ENTRY_NAMES = {"main", "wmain", "WinMain"}


def pct_ranks(values):
    """Percentile rank in [0, 1]; ties take the lowest rank (matches the reference analysis)."""
    keys = list(values)
    vals = sorted(values[k] for k in keys)
    first = {}
    for i, v in enumerate(vals):
        first.setdefault(v, i)
    denom = max(1, len(vals) - 1)
    return {k: first[values[k]] / denom for k in keys}


def top_set(values, frac=None, n=None):
    """Keys in the top ``frac`` (or top ``n``) by value; zero values never qualify."""
    items = sorted(((v, k) for k, v in values.items() if v > 0), key=lambda x: (-x[0], x[1]))
    if not items:
        return set()
    if n is None:
        n = max(1, math.ceil(frac * len(values)))
    if n > len(items):
        n = len(items)
    thr = items[n - 1][0]
    return {k for v, k in items if v >= thr}


def build(graph, config):
    nodes = graph.node_map()
    analysed = sorted(n for n, x in nodes.items() if x.role in ("prod", "generated"))
    tests = sorted(n for n, x in nodes.items() if x.role == "test")
    A = set(analysed)

    imp_all = ga.Digraph(nodes)
    sym_all = ga.Digraph(nodes)
    lazy = set()
    imp_pairs, xl_pairs = set(), set()
    for e in graph.edges:
        if e.type == "import":
            imp_pairs.add((e.src, e.dst))
        elif e.type == "crosslang":
            xl_pairs.add((e.src, e.dst))
    # crosslang edges count for impact and layering, but carry no symbol use by construction:
    # keep them out of unused-import and upward-include checks
    xl_only = xl_pairs - imp_pairs
    for e in graph.edges:
        if e.type == "import" and not e.attrs.get("type_only"):
            imp_all.add_edge(e.src, e.dst)
            if e.attrs.get("lazy"):
                lazy.add((e.src, e.dst))
        elif e.type == "symbol":
            sym_all.add_edge(e.src, e.dst, e.weight)
        elif e.type == "crosslang":
            imp_all.add_edge(e.src, e.dst)
    imp = imp_all.subgraph(A)
    sym = sym_all.subgraph(A)
    n_nodes = len(A)

    c_imp = ga.Condensation(imp)
    c_all = ga.Condensation(imp_all)
    # pull-in counts what loading a file drags in: function-local (lazy) imports don't count
    if lazy:
        eager = ga.Digraph(A)
        for u, v, _ in imp.edges():
            if (u, v) not in lazy:
                eager.add_edge(u, v)
        c_pull = ga.Condensation(eager)
    else:
        c_pull = c_imp
    c_sym = ga.Condensation(sym)

    approx = []
    k = None
    if n_nodes > PARAMS["betweenness_exact_max_nodes"]:
        k = PARAMS["betweenness_sample_k"]
        approx.append("betweenness sampled from %d sources (seed %d)" % (k, PARAMS["betweenness_seed"]))
    btw = ga.betweenness(imp, k=k, seed=PARAMS["betweenness_seed"])
    btw_sym = ga.betweenness(sym, k=k, seed=PARAMS["betweenness_seed"])
    pr = ga.pagerank(imp.reverse(), weighted=False)
    pr_sym = ga.pagerank(sym.reverse(), weighted=True)
    und = imp.to_undirected()
    core = ga.core_number(und)
    artic = ga.articulation_points(und)

    hist = (graph.history or {}).get("files", {})
    # Impact runs on one dependency graph: import + crosslang edges, plus the implicit edges of
    # shared namespaces (R package sources never import each other; a use of a function defined
    # in a package file, from the package, its tests or a script calling pkg::fn, is that dependency).
    shared = {n for n in nodes if nodes[n].flags.get("shared_namespace")}
    ns_edges = []
    for u, v, _ in sym_all.edges():
        pkg = nodes[v].flags.get("shared_namespace")
        if pkg and u != v and nodes[u].lang == nodes[v].lang:  # R has no other way to depend on it
            ns_edges.append((u, v))
    if ns_edges:
        dep_all = ga.Digraph(nodes)
        for u, v, _ in imp_all.edges():
            dep_all.add_edge(u, v)
        for u, v in ns_edges:
            dep_all.add_edge(u, v)
        c_dep_all = ga.Condensation(dep_all)
        c_dep = ga.Condensation(dep_all.subgraph(A))
    else:
        dep_all, c_dep_all, c_dep = imp_all, c_all, c_imp
    test_bits = 0
    for t in tests:
        test_bits |= c_dep_all.bit[t]

    rows = {}
    for n in analysed:
        node = nodes[n]
        des_nodes = c_pull.mask_to_nodes(c_pull.descendants_mask(n))
        h = hist.get(n, {})
        commits = h.get("commits", 0)
        fixes = h.get("fixes", 0)
        basis = ("symbol" if node.lang == "r" else "import+package") if n in shared else "import"
        blast = c_dep.count(c_dep.ancestors_mask(n))
        dtests = sum(1 for p in dep_all.pred[n] if nodes[p].role == "test" and sym_all.has_edge(p, n))
        dtests_inc = sum(1 for p in dep_all.pred[n] if nodes[p].role == "test")
        treach = ga._popcount(c_dep_all.ancestors_mask(n) & test_bits)
        rows[n] = {
            "id": n, "label": node.label, "lang": node.lang, "kind": node.kind, "role": node.role,
            "component": node.component, "loc": node.loc,
            "fan_in": len(imp.pred[n]), "fan_out": len(imp.succ[n]),
            "sym_in": len(sym.pred[n]), "sym_out": len(sym.succ[n]),
            "blast": blast, "blast_basis": basis, "pull_in": len(des_nodes),
            "pull_in_loc": sum(nodes[d].loc for d in des_nodes),
            "betweenness": btw[n], "pagerank": pr[n], "betweenness_sym": btw_sym[n], "pagerank_sym": pr_sym[n],
            "k_core": core.get(n, 0), "articulation": n in artic,
            "commits": commits, "fixes": fixes, "fix_ratio": (fixes / commits) if commits else 0.0,
            "fixes_excluded": h.get("fixes_excluded", 0),
            "recent": h.get("recent", 0), "authors": h.get("authors", 0),
            # a test counts only if it imports the file AND uses one of its symbols; a test that just
            # includes every header (a "headers compile" check) gives no behavioural protection
            "direct_tests": dtests,
            "direct_tests_include": dtests_inc,
            "test_reach": treach,
            "abstract": bool(node.flags.get("abstract")), "entry_marker": node.flags.get("entry", []),
            "facade": node.flags.get("facade", 0),
        }

    # ---- composite scores
    pct = {key: pct_ranks({n: r[key] for n, r in rows.items()})
           for key in ("blast", "pagerank_sym", "betweenness", "commits", "fixes", "loc", "sym_out", "fan_out")}
    P = PARAMS["risk"]
    for n, r in rows.items():
        impact = sum(w * pct[k][n] for k, w in P["impact"].items())
        likely = sum(w * pct[k][n] for k, w in P["likelihood"].items())
        dt = r["direct_tests"]
        exposure = P["exposure"]["0"] if dt == 0 else P["exposure"]["1-2"] if dt <= 2 else P["exposure"]["3+"]
        r["impact"], r["likelihood"], r["exposure"] = impact, likely, exposure
        r["risk"] = impact * likely * exposure
        r["god"] = sum(pct[k][n] for k in PARAMS["god"]) / len(PARAMS["god"])

    # ---- layers
    lay = layermod.assign(nodes, A, imp, sym, config, skip=xl_only)
    entry = set(lay["entry"])
    for n, r in rows.items():
        r["band"] = "entry" if r["component"] in entry else r["component"]

    # ---- classes
    C = PARAMS["classes"]
    col = lambda key: {n: r[key] for n, r in rows.items()}
    hub_blast = top_set(col("blast"), C["hub_blast_top"])
    commits_top = top_set(col("commits"), C["unstable_commits_top"])
    total_c = sum(r["commits"] for r in rows.values())
    avg_fix_ratio = (sum(r["fixes"] for r in rows.values()) / total_c) if total_c else 0.0
    god_top = top_set(col("god"), C["god_top"])
    symout_top = top_set(col("sym_out"), C["god_sym_out_top"])
    loc_top = top_set(col("loc"), C["god_loc_top"])
    pull_top = top_set(col("pull_in"), C["integration_pull_in_top"])
    btw_top = top_set(col("betweenness"), n=C["bottleneck_top_n"])
    for n, r in rows.items():
        cls = []
        if n in hub_blast and r["fan_out"] <= C["hub_max_fan_out"]:
            cls.append("foundational-hub")
            enough = r["commits"] >= C["unstable_min_commits"] and r["fixes"] >= C["unstable_min_fixes"]
            if n in commits_top or (enough and r["fix_ratio"] > avg_fix_ratio):
                cls.append("unstable-hub")
        if n in god_top and n in symout_top and n in loc_top:
            cls.append("god-node")
        if r["blast"] == 0 and n in pull_top:
            cls.append("integration")
        if n in btw_top or (r["articulation"] and r["band"] != "entry"):
            cls.append("bottleneck")
        if r["facade"] and r["fan_in"]:
            cls.append("facade")  # re-exporting package __init__: a hub by design
        r["classes"] = cls

    # ---- components (Martin)
    comp_rows = martin(rows, imp)

    # ---- communities and modularity
    lw = {}
    for u, v, w in sym.edges():
        lw[(u, v)] = w
    und_w = {n: {} for n in A}
    for u, v, _ in imp.edges():
        if u != v:
            for a, b in ((u, v), (v, u)):
                und_w[a][b] = und_w[a].get(b, 0) + 1
    for (u, v), w in lw.items():
        if u != v:
            for a, b in ((u, v), (v, u)):
                und_w[a][b] = und_w[a].get(b, 0) + math.log1p(w)
    comms = ga.louvain(und_w, seed=PARAMS["louvain_seed"])
    q_louvain = ga.modularity(und_w, comms) if comms else 0.0
    by_comp = defaultdict(list)
    for n in A:
        by_comp[rows[n]["component"]].append(n)
    q_comp = ga.modularity(und_w, list(by_comp.values())) if by_comp else 0.0
    by_band = defaultdict(list)
    for n in A:
        by_band[rows[n]["band"]].append(n)
    q_band = ga.modularity(und_w, list(by_band.values())) if by_band else 0.0
    comm_of = {}
    for i, c in enumerate(comms):
        for n in c:
            comm_of[n] = i
    for n, r in rows.items():
        r["community"] = comm_of.get(n, -1)
    communities = [{"id": i, "size": len(c), "members": c,
                    "components": dict(Counter(rows[n]["component"] for n in c).most_common()),
                    "loc": sum(rows[n]["loc"] for n in c)} for i, c in enumerate(comms)]

    # ---- structure
    sccs = [c for c in c_imp.comps if len(c) > 1]
    sym_sccs = [c for c in c_sym.comps if len(c) > 1]
    chain = c_imp.longest_chain()
    red_max = PARAMS["transitive_reduction_max_nodes"]
    redundant = c_imp.redundant_edges(max_nodes=red_max)
    if redundant is None:
        approx.append("transitive reduction skipped (> %d nodes)" % red_max)
    wcc = ga.weakly_connected_components(imp)

    # ---- edge classification: unused imports, transitive reliance, missing imports
    unused, umbrella = [], []
    for u, v, _ in sorted(imp.edges()):
        if sym.has_edge(u, v) or (u, v) in xl_only:
            continue
        through = [x for x in c_imp.mask_to_nodes(c_imp.descendants_mask(v)) if sym.has_edge(u, x)]
        rec = {"src": u, "dst": v, "through": through[:5]}
        if not through:
            rec["reexport_for"] = reexport_dependents(imp_all, sym_all, c_all, u, v)
        (umbrella if through else unused).append(rec)
    reliance, missing = [], []
    ns_pairs = set(ns_edges)
    for u, v, w in sorted(sym.edges()):
        if imp.has_edge(u, v) or (u, v) in ns_pairs:
            continue  # same-namespace uses (R package, Kotlin package) need no import
        rec = {"src": u, "dst": v, "weight": w}
        if c_imp.descendants_mask(u) & c_imp.bit[v]:
            reliance.append(rec)
        else:
            missing.append(rec)
    sym_edge_obj = {(e.src, e.dst): e for e in graph.edges if e.type == "symbol"}
    for rec in reliance + missing + lay["violations"]:
        e = sym_edge_obj.get((rec["src"], rec["dst"]))
        if e is not None:
            rec["names"] = e.names[:6]
            rec["evidence"] = e.evidence

    # ---- inheritance hierarchy (class level)
    inh = ga.Digraph()
    repo_classes = {d["name"] for n in analysed for d in nodes[n].defs if d["kind"] == "class"}
    repo_ns = {x for v in (graph.meta.get("namespaces") or {}).values() for x in v}
    for f, cls, base in graph.meta.get("inheritance", []):
        parts = base.split("::")
        if f in A and parts[-1] in repo_classes and (len(parts) == 1 or parts[-2] in repo_ns):
            inh.add_edge(cls, parts[-1])
    inh_c = ga.Condensation(inh) if len(inh) else None
    inheritance = {
        "bases": sorted(([b, len(inh.pred[b]), inh_c.count(inh_c.ancestors_mask(b))] for b in inh.succ if inh.pred[b]),
                        key=lambda x: (-x[1], x[0]))[:15] if inh_c else [],
        "max_depth": (len(inh_c.longest_chain()) - 1) if inh_c else 0,
        "deepest": inh_c.longest_chain() if inh_c else [],
    }

    # ---- duplicate definitions (macros, functions, constants) across analysed files
    # C/C++ shares one global namespace, so any repeat is a candidate. Module-scoped languages
    # (Python, R scripts, Kotlin) reuse names freely: only byte-identical bodies count there.
    defs_at = defaultdict(list)
    for n in analysed:
        lang = nodes[n].lang
        for d in nodes[n].defs:
            if d["kind"] in ("macro", "func", "const") and len(d["name"]) >= 4 and d["name"] not in ENTRY_NAMES:
                if lang == "cpp":
                    defs_at[(d["name"], d["kind"], None)].append([n, d["line"]])
                elif d.get("ns"):  # one shared namespace (R package): a repeat silently overrides
                    defs_at[(d["name"], d["kind"], "ns:" + d["ns"])].append([n, d["line"]])
                elif d.get("hash") and not d["name"].startswith("__"):
                    defs_at[(d["name"], d["kind"], d["hash"])].append([n, d["line"]])
    duplicates = [dict({"name": k[0], "kind": k[1], "sites": v},
                       **({"namespace": k[2][3:]} if k[2] and k[2].startswith("ns:")
                          else {"identical": True} if k[2] else {}))
                  for k, v in sorted(defs_at.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2] or ""))
                  if len({s[0] for s in v}) > 1]

    # ---- history-derived
    hist_block = graph.history or {}
    cochange, cochange_shared = [], {}
    shared_dep = SharedDependency(graph, A, hist_block.get("commit_sets"))
    for a, b, c in hist_block.get("cochange", []):
        if a not in A or b not in A:
            continue
        link = ("import" if imp.has_edge(a, b) or imp.has_edge(b, a)
                else "symbol" if sym.has_edge(a, b) or sym.has_edge(b, a)
                else "transitive" if (c_imp.descendants_mask(a) & c_imp.bit[b]) or (c_imp.descendants_mask(b) & c_imp.bit[a])
                else "none")
        if link == "none":
            via = shared_dep.find(a, b)
            if via:
                link = "shared-dependency"
                cochange_shared["%s|%s" % (a, b)] = via
        cochange.append([a, b, c, link])

    total_loc = sum(r["loc"] for r in rows.values())
    sym_users = Counter()
    for u, v, _ in sym.edges():
        e = sym_edge_obj.get((u, v))
        if e:
            for name in e.names:
                sym_users[(name, v)] += 1
    global_ = {
        "files": n_nodes, "tests": len(tests), "loc": total_loc,
        "roles": dict(Counter(x.role for x in nodes.values())),
        "langs": dict(Counter(nodes[n].lang for n in A)),
        "edges": {"import": imp.number_of_edges(), "symbol": sym.number_of_edges(),
                  "inherit": sum(1 for e in graph.edges if e.type == "inherit" and e.src in A and e.dst in A),
                  "crosslang": sum(1 for e in graph.edges if e.type == "crosslang" and e.src in A and e.dst in A),
                  "import_all": imp_all.number_of_edges()},
        "density": {"import": imp.density(), "symbol": sym.density()},
        "sccs": sccs, "symbol_sccs": sym_sccs,
        "longest_chain": chain,
        "redundant_edges": None if redundant is None else len(redundant),
        "redundant_share": None if redundant is None or not imp.number_of_edges() else len(redundant) / imp.number_of_edges(),
        "unused_imports": len(unused), "umbrella_imports": len(umbrella),
        "transitive_reliance": len(reliance), "missing_imports": len(missing),
        "modularity": {"louvain": q_louvain, "component": q_comp, "band": q_band, "communities": len(comms)},
        "max_k_core": max(core.values()) if core else 0,
        "k_core_members": sorted(n for n, k_ in core.items() if core and k_ == max(core.values())),
        "articulation_points": sorted(artic),
        "weak_components": len(wcc), "isolated": sorted(n for n in A if not imp.pred[n] and not imp.succ[n]),
        "avg_fix_ratio": avg_fix_ratio, "total_commits": hist_block.get("total_commits"),
        "widely_used_symbols": [[nm, dst, c] for (nm, dst), c in sym_users.most_common(25)],
    }
    return {
        "rows": rows, "components": comp_rows, "layers": lay, "communities": communities,
        "global": global_, "unused": unused, "umbrella": umbrella, "reliance": reliance, "missing": missing,
        "redundant": redundant or [], "wcc": wcc, "inheritance": inheritance, "duplicates": duplicates,
        "cochange": cochange, "cochange_shared": cochange_shared, "_shared_dep": shared_dep,
        "approximations": approx, "params": PARAMS,
        "dynamic_imports": [dict(file=n, **d) for n in analysed for d in nodes[n].flags.get("dynamic_imports", [])],
        "_graphs": {"imp": imp, "sym": sym, "imp_all": imp_all, "c_imp": c_imp},
    }


class SharedDependency:
    """Co-change explained by a shared direct dependency (``shared-dependency`` link).

    Two files that both import, use or inherit from the same analysed file ``d`` and change
    together *with* ``d`` are coupled explicitly (an interface and its implementations change in
    the same commits), not hiddenly. ``commit_sets`` is the history block's commit-level
    membership: {"files": [...], "commits": [[sha, date, subject, [file indices]], ...]}.
    """
    MIN_SHARE = 0.5

    def __init__(self, graph, analysed, commit_sets):
        self.deps = defaultdict(set)
        for e in graph.edges:
            if e.type in ("import", "symbol", "inherit") and e.src in analysed and e.dst in analysed and e.src != e.dst:
                self.deps[e.src].add(e.dst)
        cs = commit_sets or {}
        files = cs.get("files", [])
        self.commits = cs.get("commits", [])
        self.member = defaultdict(set)  # file -> indices into self.commits
        for i, rec in enumerate(self.commits):
            for k in rec[3]:
                self.member[files[k]].add(i)

    def shared_commits(self, a, b):
        """Indices of the commits touching both a and b, newest first."""
        return sorted(self.member.get(a, set()) & self.member.get(b, set()))

    def commit_rows(self, a, b, limit=None):
        return [rec[:3] for rec in (self.commits[i] for i in self.shared_commits(a, b)[:limit])]

    def find(self, a, b):
        """[[dep, commits changed with the pair, shared commits], ...] for qualifying deps, strongest first."""
        both = self.shared_commits(a, b)
        if not both:
            return []
        out = []
        for d in sorted((self.deps.get(a, set()) & self.deps.get(b, set())) - {a, b}):
            k = len(self.member.get(d, set()).intersection(both))
            if k and k >= self.MIN_SHARE * len(both):
                out.append([d, k, len(both)])
        return sorted(out, key=lambda x: (-x[1], x[0]))


def reexport_dependents(imp_all, sym_all, c_all, u, v):
    """Files that rely on ``u``'s (unused) import of ``v`` as a re-export.

    A dependent ``d`` of ``u`` uses a symbol from ``v`` or ``v``'s closure that it can no longer
    reach once the edge u -> v is removed. Deleting that include would break ``d``.
    """
    provided = set(c_all.mask_to_nodes(c_all.descendants_mask(v))) | {v}
    out = []
    for d in sorted(c_all.mask_to_nodes(c_all.ancestors_mask(u))):
        needed = [x for x in sym_all.succ[d] if x in provided]
        if not needed:
            continue
        seen, stack = {d}, [d]
        while stack:
            a = stack.pop()
            for b in imp_all.succ[a]:
                if (a, b) == (u, v) or b in seen:
                    continue
                seen.add(b)
                stack.append(b)
        lost = [x for x in needed if x not in seen]
        if lost:
            out.append({"file": d, "needs": sorted(lost)[:5]})
    return out


def martin(rows, imp):
    """Martin package metrics per component; Ca/Ce count file edges crossing the boundary."""
    comp = defaultdict(lambda: {"files": 0, "loc": 0, "abstract": 0, "langs": Counter()})
    for r in rows.values():
        c = comp[r["component"]]
        c["files"] += 1
        c["loc"] += r["loc"]
        c["abstract"] += 1 if r["abstract"] else 0
        c["langs"][r["lang"]] += 1
    ca, ce = Counter(), Counter()
    for u, v, _ in imp.edges():
        cu, cv = rows[u]["component"], rows[v]["component"]
        if cu != cv:
            ce[cu] += 1
            ca[cv] += 1
    out = {}
    for name, c in comp.items():
        I = ce[name] / (ca[name] + ce[name]) if ca[name] + ce[name] else 0.0
        A_ = c["abstract"] / c["files"] if c["files"] else 0.0
        out[name] = {"files": c["files"], "loc": c["loc"], "Ca": ca[name], "Ce": ce[name], "I": I, "A": A_,
                     "D": abs(A_ + I - 1), "langs": dict(c["langs"])}
    return out
