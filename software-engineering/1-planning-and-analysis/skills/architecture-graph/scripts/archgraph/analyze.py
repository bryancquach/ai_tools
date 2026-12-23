"""analyze: graph.json -> analysis.json + metrics.txt."""
import json

from . import findings as findmod
from . import metrics as metmod

SCHEMA = 1


def run(graph, config):
    m = metmod.build(graph, config)
    fs = findmod.build(m, graph)
    rows = m["rows"]
    analysis = {
        "schema": SCHEMA,
        "meta": {k: graph.meta.get(k) for k in ("repo", "head", "scope", "langs", "unsupported", "approximate",
                                                "generated", "tool_version", "config", "extraction")},
        "params": m["params"],
        "approximations": ["%s extraction: %s" % (lang, how)
                           for lang, how in sorted((graph.meta.get("extraction") or {}).items())]
        + m["approximations"] + [
            "%s extraction is approximate (%s)" % (lang, v if isinstance(v, str) else "regex fallback")
            for lang, v in (graph.meta.get("approximate") or {}).items() if v],
        "history": {k: (graph.history or {}).get(k) for k in ("method", "fix_regex", "fix_exclude_regex", "since",
                                                               "recent_since", "total_commits")}
        if graph.history else None,
        "global": m["global"],
        "nodes": [rows[n] for n in sorted(rows)],
        "components": m["components"],
        "layers": m["layers"],
        "communities": m["communities"],
        "unused_imports": m["unused"],
        "umbrella_imports": m["umbrella"],
        "transitive_reliance": m["reliance"],
        "missing_imports": m["missing"],
        "redundant_edges": m["redundant"],
        "inheritance": m["inheritance"],
        "duplicates": m["duplicates"],
        "dynamic_imports": m["dynamic_imports"],
        "cochange": m["cochange"],
        "cochange_shared": m["cochange_shared"],
        "unresolved": graph.meta.get("unresolved", []),
        "extract_errors": graph.errors,
        "findings": fs,
    }
    return analysis


def dump(analysis, path):
    with open(path, "w") as fh:
        json.dump(analysis, fh, indent=1, default=_default)
        fh.write("\n")


def _default(o):
    if isinstance(o, set):
        return sorted(o)
    raise TypeError(type(o))


# --------------------------------------------------------------------------- metrics.txt
def _fmt(v):
    if isinstance(v, float):
        return "%.3f" % v
    if isinstance(v, bool):
        return "yes" if v else ""
    if isinstance(v, list):
        return ",".join(str(x) for x in v)
    return str(v)


def _table(rows, cols, label):
    out = ["| file | " + " | ".join(cols) + " |", "|---" * (len(cols) + 1) + "|"]
    for r in rows:
        out.append("| %s | %s |" % (label(r["id"]), " | ".join(_fmt(r[c]) for c in cols)))
    return "\n".join(out)


def write_metrics_txt(graph, a, path):
    nodes = {r["id"]: r for r in a["nodes"]}
    lab = lambda i: nodes[i]["label"] if i in nodes else i
    g = a["global"]
    L = []
    w = L.append
    w("# architecture-graph metrics: %s @ %s" % (a["meta"]["repo"], (a["meta"]["head"] or "")[:10]))
    w("scope: %s · langs: %s · generated %s" % (a["meta"]["scope"], a["meta"]["langs"], a["meta"]["generated"]))
    if a["meta"].get("unsupported"):
        w("unsupported files in scope (skipped): %s" % a["meta"]["unsupported"])
    w("approximations: %s" % ("; ".join(a["approximations"]) or "none"))
    w("")
    w("## Graph summary")
    w("- analysed files (prod+generated): %d · tests: %d · roles: %s" % (g["files"], g["tests"], g["roles"]))
    w("- LOC (non-blank, non-comment): %d" % g["loc"])
    w("- edges: %s" % g["edges"])
    w("- density: import %.4f · symbol %.4f" % (g["density"]["import"], g["density"]["symbol"]))
    w("- import SCCs (cycles): %d · symbol SCCs: %d" % (len(g["sccs"]), len(g["symbol_sccs"])))
    for c in g["sccs"]:
        w("  - import cycle (%d): %s" % (len(c), ", ".join(lab(x) for x in c)))
    for c in g["symbol_sccs"]:
        w("  - symbol cycle (%d): %s" % (len(c), ", ".join(lab(x) for x in c)))
    w("- longest import chain: %d · %s" % (len(g["longest_chain"]), " -> ".join(lab(x) for x in g["longest_chain"])))
    if g["redundant_edges"] is not None:
        w("- redundant import edges (transitive reduction): %d of %d (%.0f%%)" % (
            g["redundant_edges"], g["edges"]["import"], 100 * (g["redundant_share"] or 0)))
    w("- unused imports: %d · umbrella (used only through closure): %d · transitive reliance: %d · missing: %d" % (
        g["unused_imports"], g["umbrella_imports"], g["transitive_reliance"], g["missing_imports"]))
    mq = g["modularity"]
    w("- modularity: louvain %.3f (%d communities) · components %.3f · bands %.3f" % (
        mq["louvain"], mq["communities"], mq["component"], mq["band"]))
    w("- max k-core: %d (%d files) · articulation points: %d · weak components: %d · isolated: %s" % (
        g["max_k_core"], len(g["k_core_members"]), len(g["articulation_points"]), g["weak_components"],
        ", ".join(lab(x) for x in g["isolated"]) or "none"))
    if a.get("history"):
        h = a["history"]
        w("- history: method=%s · commits touching scope=%s · fix regex %s · recent since %s · repo fix ratio %.2f" % (
            h["method"], h["total_commits"], h["fix_regex"], h["recent_since"], g["avg_fix_ratio"]))
    rows = list(nodes.values())
    cols = ["component", "loc", "fan_in", "fan_out", "blast", "pull_in", "pull_in_loc", "betweenness",
            "sym_in", "sym_out", "commits", "fixes", "recent", "authors", "direct_tests"]
    sections = [
        ("Top blast radius (transitive dependents)", "blast", 15, cols),
        ("Top betweenness (import graph)", "betweenness", 12, cols),
        ("Top PageRank (symbol graph, reversed)", "pagerank_sym", 15, cols + ["pagerank_sym"]),
        ("Top symbol betweenness", "betweenness_sym", 10, cols + ["betweenness_sym"]),
        ("Top fan-out (imports)", "fan_out", 12, cols),
        ("Top pull-in (LOC of transitive dependencies)", "pull_in_loc", 12, cols),
        ("God score", "god", 15, cols + ["god", "classes"]),
        ("Risk score", "risk", 20, cols + ["impact", "likelihood", "exposure", "risk"]),
        ("Fix commits (defect-like; build/format/typo fixes excluded)", "fixes", 15,
         cols + ["fix_ratio", "fixes_excluded"]),
    ]
    for title, key, n, cs in sections:
        w("")
        w("## " + title)
        w(_table(sorted(rows, key=lambda r: (-r[key], r["id"]))[:n], cs, lab))
    w("")
    w("## Node classes")
    for cls in ("foundational-hub", "unstable-hub", "god-node", "integration", "bottleneck", "facade"):
        w("- %s: %s" % (cls, ", ".join(lab(r["id"]) for r in rows if cls in r["classes"]) or "none"))
    w("- articulation points: %s" % ", ".join(lab(x) for x in g["articulation_points"]))
    w("- max k-core members: %s" % ", ".join(lab(x) for x in g["k_core_members"]))
    lay = a["layers"]
    w("")
    w("## Layers (%s)" % lay["order_source"])
    w("- entry components: %s" % (", ".join(lay["entry"]) or "none"))
    w("- order top -> bottom: %s" % " > ".join(lay["order"]))
    w("- bands: %s" % " | ".join(b["name"] for b in lay["bands"]))
    if lay["order_source"] == "config":
        # nothing is dropped: every upward edge against the configured order is a violation candidate
        ups = lay["dropped"]
        w("- upward component edges against the configured order: %s" % (len(ups) or "none"))
        for d in ups:
            w("  - %s -> %s: %d file edges (%d the other way)" % (d["src"], d["dst"], d["weight"], d["majority"]))
    else:
        for d in lay["dropped"]:
            w("- dropped %s -> %s (w=%d vs majority %d): %s" % (d["src"], d["dst"], d["weight"], d["majority"], d["kind"]))
    w("")
    w("## Component metrics (Martin)")
    w("| component | files | loc | Ca | Ce | I | A | D |")
    w("|---|---|---|---|---|---|---|---|")
    for name, c in sorted(a["components"].items(), key=lambda kv: (-kv[1]["files"], kv[0])):
        w("| %s | %d | %d | %d | %d | %.2f | %.2f | %.2f |" % (name, c["files"], c["loc"], c["Ca"], c["Ce"], c["I"], c["A"], c["D"]))
    w("")
    w("## Component edge matrix (import edges; symbol edges in brackets)")
    sm = {(x, y): c for x, y, c in lay["matrix"]["symbol"]}
    for x, y, c in lay["matrix"]["import"]:
        w("- %s -> %s: %d [%d]" % (x, y, c, sm.get((x, y), 0)))
    w("")
    w("## Layer violations (with symbol evidence)")
    for v in lay["violations"]:
        w("- %s (%s) -> %s (%s)%s names=%s" % (lab(v["src"]), v["src_comp"], lab(v["dst"]), v["dst_comp"],
                                             " [transitive]" if v.get("via") else "", v.get("names", [])))
    w("## Upward imports with no direct symbol use")
    for v in lay["upward_unused"]:
        w("- %s (%s) -> %s (%s)" % (lab(v["src"]), v["src_comp"], lab(v["dst"]), v["dst_comp"]))
    if lay["mutual"]:
        w("## Mutual dependencies (no clear majority direction)")
        for v in lay["mutual"]:
            w("- %s (%s) -> %s (%s) symbol=%s" % (lab(v["src"]), v["src_comp"], lab(v["dst"]), v["dst_comp"], v["symbol"]))
    if lay["lib_to_entry"]:
        w("## Library files importing entry points")
        for v in lay["lib_to_entry"]:
            w("- %s -> %s" % (lab(v["src"]), lab(v["dst"])))
    w("")
    w("## Transitive reliance (uses symbols of dst without importing it; weight >= %d)" % a["params"]["transitive_reliance_min_weight"])
    for r in sorted(a["transitive_reliance"], key=lambda r: -r["weight"]):
        if r["weight"] >= a["params"]["transitive_reliance_min_weight"]:
            w("- %d %s -> %s %s" % (r["weight"], lab(r["src"]), lab(r["dst"]), r.get("names", [])))
    w("## Missing imports (symbol use, dst not in closure; verify before reporting)")
    for r in a["missing_imports"]:
        w("- %d %s -> %s %s" % (r["weight"], lab(r["src"]), lab(r["dst"]), r.get("names", [])))
    w("")
    w("## Unused imports (no symbol from dst or its closure is used)")
    for u in a["unused_imports"]:
        rx = u.get("reexport_for") or []
        w("- %s -> %s%s" % (lab(u["src"]), lab(u["dst"]),
                            "  [re-export relied on by: %s]" % ", ".join(lab(r["file"]) for r in rx) if rx else ""))
    w("")
    w("## Duplicate definitions (macro/func/const in 2+ files)")
    for d in a["duplicates"]:
        w("- %s [%s]: %s" % (d["name"], d["kind"], ", ".join("%s:%d" % (lab(s[0]), s[1]) for s in d["sites"])))
    if a.get("dynamic_imports"):
        w("")
        w("## Dynamic imports (by string; not edges in the graph)")
        for d in a["dynamic_imports"]:
            w("- %s:%d %s -> %s" % (lab(d["file"]), d["line"], d["module"], lab(d["resolved"]) if d.get("resolved") else "unresolved"))
    w("")
    w("## Inheritance")
    inh = a["inheritance"]
    for b, direct, trans in inh["bases"]:
        w("- %s <- %d direct, %d transitive subclasses" % (b, direct, trans))
    w("- max depth: %d %s" % (inh["max_depth"], " -> ".join(inh["deepest"])))
    w("")
    w("## Widely used symbols (files using, dst)")
    for name, dst, c in g["widely_used_symbols"]:
        w("- %s in %s: %d files" % (name, lab(dst), c))
    w("")
    w("## Communities (Louvain) vs components")
    for c in a["communities"]:
        w("- C%d (%d files, %d LOC): %s :: %s" % (c["id"], c["size"], c["loc"], c["components"],
                                                 ", ".join(lab(x) for x in c["members"])[:700]))
    w("")
    w("## Top co-change pairs (support, structural link)")
    for x, y, c, link in a["cochange"][:30]:
        via = a["cochange_shared"].get("%s|%s" % (x, y))
        w("- %d %s <-> %s [%s%s]" % (c, lab(x), lab(y), link,
                                     " via %s, in %d of %d" % (lab(via[0][0]), via[0][1], via[0][2]) if via else ""))
    w("")
    w("## External dependencies (unresolved imports by top-level name)")
    ext = {}
    for n in graph.nodes:
        if n.role in ("prod", "generated"):
            for k, v in n.external.items():
                ext[k] = ext.get(k, 0) + v
    w(", ".join("%s=%d" % kv for kv in sorted(ext.items(), key=lambda kv: -kv[1])[:30]))
    w("## Unresolved internal-looking imports: %d" % len(a["unresolved"]))
    for u in a["unresolved"][:30]:
        w("- %s:%d %s" % (u["file"], u["line"], u["include"]))
    if a["extract_errors"]:
        w("## Extraction errors: %d" % len(a["extract_errors"]))
        for e in a["extract_errors"][:30]:
            w("- %s: %s" % (e["file"], e["error"]))
    w("")
    w("## Findings (candidates; verify before reporting)")
    for f in a["findings"]:
        w("- %s [%s] %s %s" % (f["id"], f["severity_hint"], ", ".join(lab(x) for x in f["nodes"][:6]),
                               json.dumps(f["metrics"], default=str)[:200]))
    with open(path, "w") as fh:
        fh.write("\n".join(L) + "\n")
