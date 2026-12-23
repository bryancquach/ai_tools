"""Candidate findings with evidence (IMPLEMENTATION-PLAN.md §8; recipes in findings.md).

Scripts only propose. The agent verifies each candidate it reports against the source.
"""
from collections import defaultdict

RECIPES = {
    "cycle": "Read every file in the cycle at the evidence lines. For each edge, say whether any symbol from the "
             "target is used. Edges marked unused=true are the cheap breaks, unless reexport_for lists files "
             "that reach the target only through this include (give them a direct include first).",
    "layer-violation": "Open src at the evidence lines and confirm the used names really are defined in dst "
                       "(the higher layer), not a same-named local or overload.",
    "unused-import": "Grep src for every name dst defines (node.defs of dst and its closure). Macros, constants, "
                     "enumerators cause false positives. metrics.reexports lists edges other files rely on as a "
                     "re-export: those files need a direct include before this one can go. Report clusters of 3+, "
                     "or ones that cause a cycle or cross a layer.",
    "transitive-reliance": "Confirm src uses the names and does not import dst directly; report as fragility.",
    "missing-import": "High false-positive rate (overloads, locals). Read the code; drop unless the name truly "
                      "resolves to dst and dst is not reachable through src's imports.",
    "god-node": "Read the file; describe in one sentence what it orchestrates and which deps it could shed.",
    "unstable-hub": "Read the file and its fix commits (git log --follow); say why a widely used file keeps changing.",
    "bottleneck": "Read the file; name the two sides it connects and whether a split would cut the path.",
    "integration-hotspot": "Read the file; say what it integrates and whether the churn is feature work or fixes.",
    "high-risk": "State the drivers from the metrics (impact, likelihood, exposure); open the file to check the "
                 "test claim (direct test files).",
    "hidden-coupling": "Diff two of the listed shared commits (git show <sha> -- <a> <b>) and name the duplicated "
                       "concern.",
    "duplicate-definition": "Compare the bodies (identical vs divergent); check #undef/redefine ordering after includes.",
    "deep-chain": "Name the middle spine nodes and whether one link is avoidable.",
    "island": "Check whether the files are built/used (CMake targets, entry points) or dead.",
    "mutual-dependency": "Read both directions' evidence; decide which direction is intended.",
    "library-depends-on-entry": "Open src; a library file must not include an entry point / binding.",
    "dynamic-import": "Open the file at the line; say what is loaded by name and why (plugins, optional deps, "
                      "lazy loading). The target is not an edge in the graph, so blast radius misses it.",
    "undeclared-module-dependency": "Check the importing module's build.gradle(.kts): the import compiles only "
                                    "through a transitive api() dependency. Declare it, or remove the import.",
    "generated-dep": "List which modules import the generated package and check it is produced by the build "
                     "(jOOQ, Smithy, protobuf); a schema change there ripples into every importer.",
    "dead-task": "Grep the repo for the task name (call sites in other WDL, Kotlin/Python that submit it by name). "
                 "Unused only if nothing calls it and no workflow outside the scope imports the file.",
    "shared-task": "Read the task; a task called from 3+ workflows is a shared contract: check its inputs are "
                   "stable and that a change was tested against every caller.",
    "deep-workflow": "Follow the sub-workflow chain; say whether each level adds orchestration or just passes inputs.",
    "facade": "Read the __init__; list what it re-exports. A facade hub is intended; flag it only if it "
              "re-exports internals or forces heavy imports on every user.",
}

SEVERITY = {
    "cycle": "high", "layer-violation": "high", "library-depends-on-entry": "high", "god-node": "medium",
    "unstable-hub": "high", "high-risk": "high", "bottleneck": "medium", "integration-hotspot": "medium",
    "hidden-coupling": "medium", "unused-import": "low", "transitive-reliance": "low", "missing-import": "low",
    "duplicate-definition": "medium", "deep-chain": "medium", "island": "low", "mutual-dependency": "medium",
    "dynamic-import": "low", "facade": "low", "dead-task": "low", "shared-task": "medium", "undeclared-module-dependency": "medium", "generated-dep": "low", "deep-workflow": "medium",
}


HIDDEN_MIN_SUPPORT, HIDDEN_MAX = 5, 25


def _pick(r, keys):
    return {k: (round(r[k], 4) if isinstance(r[k], float) else r[k]) for k in keys}


def build(m, graph):
    rows, lay, glob = m["rows"], m["layers"], m["global"]
    imp = m["_graphs"]["imp"]
    sym = m["_graphs"]["sym"]
    import_ev = {(e.src, e.dst): e.evidence for e in graph.edges if e.type == "import"}
    sym_ev = {(e.src, e.dst): e for e in graph.edges if e.type == "symbol"}
    out = []

    def add(type_, nodes, edges=(), metrics=None, evidence=(), **extra):
        f = {"id": "%s-%d" % (type_, sum(1 for x in out if x["type"] == type_) + 1), "type": type_,
             "severity_hint": SEVERITY.get(type_, "low"), "nodes": list(nodes),
             "edges": [list(e) for e in edges], "metrics": metrics or {}, "evidence": list(evidence),
             "verify": RECIPES[type_], "status": "candidate"}
        f.update(extra)
        out.append(f)

    reexport = {(u["src"], u["dst"]): u.get("reexport_for") or [] for u in m["unused"]}

    # cycles
    for scc in glob["sccs"]:
        members = set(scc)
        edges = [(u, v) for u in scc for v in imp.succ[u] if v in members]
        ev = []
        for u, v in edges:
            used = sym.has_edge(u, v)
            for x in import_ev.get((u, v), [])[:1]:
                ev.append({"file": u, "line": x["line"], "text": x["text"], "edge": [u, v], "unused": not used,
                           "reexport_for": [r["file"] for r in reexport.get((u, v), [])]})
        add("cycle", scc, edges, {"size": len(scc)}, ev)

    # layer violations (grouped by src file)
    by_src = defaultdict(list)
    for v in lay["violations"]:
        by_src[v["src"]].append(v)
    for src, vs in sorted(by_src.items()):
        ev = []
        for v in vs:
            e = sym_ev.get((v["src"], v["dst"]))
            for x in import_ev.get((v["src"], v["dst"]), [])[:1]:
                ev.append({"file": src, "line": x["line"], "text": x["text"]})
            if e:
                ev.append({"file": src, "names": e.names[:6], "lines": [x["line"] for x in e.evidence], "dst": v["dst"]})
        add("layer-violation", [src] + [v["dst"] for v in vs], [(v["src"], v["dst"]) for v in vs],
            {"src_component": vs[0]["src_comp"], "dst_components": sorted({v["dst_comp"] for v in vs}),
             "blast": rows[src]["blast"]}, ev)
    for rec in lay["lib_to_entry"]:
        add("library-depends-on-entry", [rec["src"], rec["dst"]], [(rec["src"], rec["dst"])],
            {"src_component": rec["src_comp"], "dst_component": rec["dst_comp"], "symbol_use": rec["symbol"]},
            [dict(file=rec["src"], **x) for x in import_ev.get((rec["src"], rec["dst"]), [])[:1]])
    mutual = defaultdict(list)
    for rec in lay["mutual"]:
        mutual[tuple(sorted((rec["src_comp"], rec["dst_comp"])))].append(rec)
    for (a, b), recs in sorted(mutual.items()):
        d = [x for x in lay["dropped"] if {x["src"], x["dst"]} == {a, b}]
        add("mutual-dependency", sorted({r["src"] for r in recs}), [(r["src"], r["dst"]) for r in recs],
            {"components": [a, b], "weights": d[0] if d else {}}, [])

    # unused imports: per-src clusters of >= 3, plus any that cross a layer or sit in a cycle
    cyc_edges = {tuple(e) for f in out if f["type"] == "cycle" for e in f["edges"]}
    upward = {(r["src"], r["dst"]) for r in lay["upward_unused"]}
    unused_by_src = defaultdict(list)
    for u in m["unused"]:
        unused_by_src[u["src"]].append(u["dst"])
    for src, dsts in sorted(unused_by_src.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        flagged = [d for d in dsts if (src, d) in upward or (src, d) in cyc_edges]
        if len(dsts) >= 3 or flagged:
            add("unused-import", [src] + dsts, [(src, d) for d in dsts],
                {"count": len(dsts), "crosses_layer": sorted(d for d in dsts if (src, d) in upward),
                 "in_cycle": sorted(d for d in dsts if (src, d) in cyc_edges),
                 "reexports": {d: [r["file"] for r in reexport[(src, d)]] for d in dsts if reexport.get((src, d))}},
                [dict(file=src, **x) for d in dsts for x in import_ev.get((src, d), [])[:1]])
    unused_by_dst = defaultdict(list)
    for u in m["unused"]:
        unused_by_dst[u["dst"]].append(u["src"])
    for dst, srcs in sorted(unused_by_dst.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if len(srcs) >= 3:
            add("unused-import", srcs + [dst], [(s_, dst) for s_ in srcs],
                {"count": len(srcs), "cluster": "by-target", "target_blast": rows[dst]["blast"],
                 "target_fixes": rows[dst]["fixes"],
                 "reexports": {s_: [r["file"] for r in reexport[(s_, dst)]] for s_ in srcs if reexport.get((s_, dst))}},
                [dict(file=s_, **x) for s_ in srcs for x in import_ev.get((s_, dst), [])[:1]])
    for r in lay["upward_unused"]:
        if (r["src"], r["dst"]) in {(u["src"], u["dst"]) for u in m["unused"]}:
            continue
        # crosses a layer, no direct symbol use, but something in dst's closure is used
        through = [u for u in m["umbrella"] if u["src"] == r["src"] and u["dst"] == r["dst"]]
        add("unused-import", [r["src"], r["dst"]], [(r["src"], r["dst"])],
            {"count": 1, "crosses_layer": [r["dst"]], "reaches_through": through[0]["through"] if through else []},
            [dict(file=r["src"], **x) for x in import_ev.get((r["src"], r["dst"]), [])[:1]],
            note="upward include with no direct symbol use; include what is actually used instead")

    # transitive reliance (strongest) and missing imports
    thr = m["params"]["transitive_reliance_min_weight"]
    for rec in sorted((r for r in m["reliance"] if r["weight"] >= thr), key=lambda r: (-r["weight"], r["src"]))[:15]:
        add("transitive-reliance", [rec["src"], rec["dst"]], [(rec["src"], rec["dst"])],
            {"weight": rec["weight"], "names": rec.get("names", [])},
            [{"file": rec["src"], "lines": [x["line"] for x in rec.get("evidence", [])]}])
    for rec in m["missing"]:
        add("missing-import", [rec["src"], rec["dst"]], [(rec["src"], rec["dst"])],
            {"weight": rec["weight"], "names": rec.get("names", [])},
            [{"file": rec["src"], "lines": [x["line"] for x in rec.get("evidence", [])]}])

    # node classes
    keys = ["loc", "fan_in", "fan_out", "sym_out", "blast", "pull_in", "pull_in_loc", "betweenness",
            "commits", "fixes", "fixes_excluded", "fix_ratio", "authors", "direct_tests", "direct_tests_include",
            "risk", "god"]
    for n, r in sorted(rows.items(), key=lambda kv: -kv[1]["god"]):
        if "god-node" in r["classes"]:
            add("god-node", [n], metrics=_pick(r, keys))
    for n, r in sorted(rows.items(), key=lambda kv: -kv[1]["blast"]):
        if "unstable-hub" in r["classes"]:
            add("unstable-hub", [n], metrics=_pick(r, keys + ["recent"]))
    for n, r in sorted(rows.items(), key=lambda kv: -kv[1]["betweenness"]):
        if "bottleneck" in r["classes"]:
            add("bottleneck", [n], metrics=_pick(r, keys + ["articulation"]))
    commits_sorted = sorted(rows.values(), key=lambda r: -r["commits"])
    churn_top = {r["id"] for r in commits_sorted[:max(1, len(rows) // 10)] if r["commits"]}
    for n, r in sorted(rows.items(), key=lambda kv: -kv[1]["commits"]):
        if "integration" in r["classes"] and n in churn_top:
            add("integration-hotspot", [n], metrics=_pick(r, keys))
    for i, r in enumerate(sorted(rows.values(), key=lambda r: -r["risk"])[:10]):
        add("high-risk", [r["id"]], metrics=dict(_pick(r, keys + ["impact", "likelihood", "exposure"]), rank=i + 1))

    # hidden coupling
    # shared commits come from the history's commit-level membership (every pair has them);
    # graph.json files written before commit_sets existed only carry cochange_commits for the top pairs
    pair_commits = (graph.history or {}).get("cochange_commits", {})
    shared_dep = m.get("_shared_dep")
    hidden = [x for x in m["cochange"] if x[3] == "none" and x[2] >= HIDDEN_MIN_SUPPORT]
    copies = (graph.history or {}).get("copied_from", {})
    for a, b, c, link in hidden[:HIDDEN_MAX]:
        add("hidden-coupling", [a, b], metrics={"support": c,
                                                "copied_from": {x: copies[x] for x in (a, b) if x in copies}},
            evidence=[{"commits": (shared_dep.commit_rows(a, b) if shared_dep and shared_dep.commits
                                   else pair_commits.get("%s|%s" % (a, b), []))}])

    # duplicates, depth, islands
    for d in m["duplicates"]:
        if all(s[0] in rows for s in d["sites"]):
            add("duplicate-definition", sorted({s[0] for s in d["sites"]}),
                metrics={"name": d["name"], "kind": d["kind"]},
                evidence=[{"file": s[0], "line": s[1]} for s in d["sites"]])
    dyn = defaultdict(list)
    for d in m.get("dynamic_imports", []):
        dyn[d["file"]].append(d)
    for f, ds in sorted(dyn.items()):
        add("dynamic-import", [f] + sorted({d["resolved"] for d in ds if d.get("resolved")}),
            metrics={"count": len(ds), "modules": [d["module"] for d in ds]},
            evidence=[{"file": f, "line": d["line"], "module": d["module"]} for d in ds])
    km = (graph.meta.get("lang_meta") or {}).get("kotlin") or {}
    if km.get("modules"):
        gnodes = graph.node_map()
        mod_dirs = sorted((m["dir"] for m in km["modules"]), key=len, reverse=True)
        mod_of = lambda f: next((d for d in mod_dirs if d == "." or f.startswith(d + "/")), None)
        deps = {m["dir"]: {d for d, _ in m["deps"]} for m in km["modules"]}

        def closure(d):
            seen, stack = set(), [d]
            while stack:
                x = stack.pop()
                for y in deps.get(x, ()):
                    if y not in seen:
                        seen.add(y)
                        stack.append(y)
            return seen
        undeclared = defaultdict(list)
        for e in graph.edges:
            if e.type != "import" or e.src not in rows or e.dst not in rows or gnodes[e.src].lang != "kotlin":
                continue
            a, b = mod_of(e.src), mod_of(e.dst)
            if a and b and a != b and b not in deps.get(a, set()):
                undeclared[(a, b)].append(e)
        for (a, b), es in sorted(undeclared.items()):
            add("undeclared-module-dependency", sorted({e.src for e in es})[:10] + [es[0].dst],
                [(e.src, e.dst) for e in es[:20]],
                {"module": a, "target_module": b, "edges": len(es), "transitive": b in closure(a)},
                [dict(file=e.src, **e.evidence[0]) for e in es[:3] if e.evidence])
    if km.get("generated"):
        importers = defaultdict(set)
        for n in graph.nodes:
            if n.id in rows:
                for k in n.external:
                    if k.startswith("generated:"):
                        importers[k[len("generated:"):]].add(n.id)
        for prefix, c in sorted(km["generated"].items(), key=lambda kv: -kv[1])[:10]:
            add("generated-dep", sorted(importers.get(prefix, ()))[:10],
                metrics={"package": prefix, "imports": c, "importers": len(importers.get(prefix, ()))})
    wm = (graph.meta.get("lang_meta") or {}).get("wdl") or {}
    for f, name in wm.get("dead_tasks", []):
        if f in rows:
            add("dead-task", [f], metrics={"task": name}, evidence=[{"file": f, "task": name}])
    for f, name, n_ in wm.get("shared_tasks", []):
        if f in rows:
            add("shared-task", [f], metrics={"task": name, "workflows": n_})
    for f, name, depth in wm.get("deep_workflows", []):
        if f in rows:
            add("deep-workflow", [f], metrics={"workflow": name, "depth": depth})
    for n, r in sorted(rows.items(), key=lambda kv: -kv[1]["blast"]):
        if "facade" in r["classes"] and r["blast"]:
            add("facade", [n], metrics=dict(_pick(r, keys), reexports=r["facade"]))
    chain = glob["longest_chain"]
    if len(chain) >= 8:
        add("deep-chain", chain, [(chain[i], chain[i + 1]) for i in range(len(chain) - 1)], {"length": len(chain)})
    wcc = sorted(m["wcc"], key=len, reverse=True)
    for comp in wcc[1:]:
        if len(comp) >= 3:
            add("island", comp, metrics={"size": len(comp), "loc": sum(rows[n]["loc"] for n in comp)})
    return out
