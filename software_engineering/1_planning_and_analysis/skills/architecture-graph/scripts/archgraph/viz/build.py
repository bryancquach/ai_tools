"""Inline graph.json + analysis.json into template.html -> {OUT}/viz/dependency-network.html."""
import json
import math
import os
from collections import Counter

from .. import aggregate as aggmod
from ..model import Graph

HERE = os.path.dirname(os.path.abspath(__file__))
LARGE_GRAPH = 400

METRICS = [
    ("blast", "Blast radius", "files that transitively depend on it"),
    ("fixes", "Fix commits",
     "commits whose subject mentions a fix/bug (build, warning, format, typo, lint, CI, docs fixes excluded)"),
    ("commits", "Commits", "rename-aware commit count"),
    ("pull_in_loc", "Pull-in", "LOC pulled in through transitive imports"),
    ("risk", "Risk score", "impact × likelihood × test exposure"),
]


def nice(v):
    """Round to a 'nice' 1/2/2.5/5 x 10^k value (keeps small floats readable)."""
    if v <= 0:
        return 0
    if v < 1:
        return float("%.2g" % v)
    e = 10 ** math.floor(math.log10(v))
    for m in (1, 2, 2.5, 5, 10):
        if v <= m * e:
            out = m * e
            return int(out) if out >= 1 and float(out).is_integer() else out
    return v


def thresholds(values, bins=6):
    """6 ascending thresholds from nice quantiles of the non-zero values."""
    nz = sorted(v for v in values if v > 0)
    if not nz:
        return [1]
    th = []
    for i in range(bins):
        q = nz[min(len(nz) - 1, int(i / bins * len(nz)))]
        t = nice(q)
        if not th or t > th[-1]:
            th.append(t)
    return th


def default_highlight(rows, entry_comps):
    """The Louvain community that holds most of the top-10 risk library files."""
    lib = [r for r in rows if r["component"] not in entry_comps]
    top = sorted(lib, key=lambda r: -r["risk"])[:10]
    if not top:
        return None, []
    comm = Counter(r["community"] for r in top).most_common(1)[0][0]
    members = [r["id"] for r in sorted(lib, key=lambda r: -r["risk"])[:15] if r["community"] == comm]
    return "Highest-risk cluster (community C%d)" % comm, members


MAX_DISPLAY_BANDS = 14


def display_bands(bands, sizes, large):
    """Large graphs: merge consecutive layer bands into at most MAX_DISPLAY_BANDS of similar size.

    Inferred layering of a big repo yields one band per component (often 100+), most holding a
    single directory. Merging neighbours keeps the top-to-bottom order; the layer analysis is
    unchanged (violations, matrix and metrics still use components).
    """
    layers = [b for b in bands if b["kind"] == "layer"]
    if not large or len(layers) <= MAX_DISPLAY_BANDS:
        return bands
    total = sum(sizes.get(c, 0) for b in layers for c in b["components"]) or 1
    target = total / MAX_DISPLAY_BANDS
    out, cur, acc = [b for b in bands if b["kind"] != "layer"], [], 0
    merged = []
    for b in layers:
        cur.append(b)
        acc += sum(sizes.get(c, 0) for c in b["components"])
        if acc >= target and len(merged) < MAX_DISPLAY_BANDS - 1:
            merged.append(cur)
            cur, acc = [], 0
    if cur:
        merged.append(cur)
    first = 1
    for grp in merged:
        comps = [c for b in grp for c in b["components"]]
        last = first + len(grp) - 1
        name = grp[0]["name"] if len(grp) == 1 else "layers %d–%d" % (first, last)
        first = last + 1
        out.append({"name": name, "kind": "layer", "components": comps})
    return out


def build_data(g, a, highlight=None, highlight_name=None, title=None, aggregate="auto"):
    gnodes = g.node_map()
    rows = {r["id"]: r for r in a["nodes"]}
    lay = a["layers"]
    entry = set(lay["entry"])
    tests = sorted(n.id for n in g.nodes if n.role == "test")
    # bands: entry, layers, tests
    bands = []
    band_of_comp = {}
    large = aggregate == "on" or (aggregate == "auto" and len(rows) > aggmod.FILE_LEVEL_MAX)
    for b in display_bands(lay["bands"], lay["sizes"], large):
        band_of_comp.update({c: len(bands) for c in b["components"]})
        bands.append({"name": b["name"], "kind": b["kind"], "comps": b["components"]})
    if tests:
        bands.append({"name": "tests", "kind": "test", "comps": []})
    order = [n for n in sorted(rows, key=lambda n: (band_of_comp.get(rows[n]["component"], 0), n))] + tests
    idx = {n: i for i, n in enumerate(order)}
    nodes = []
    for n in order:
        if n in rows:
            r = rows[n]
            nodes.append({
                "id": n, "label": r["label"], "lang": r["lang"], "comp": r["component"],
                "band": band_of_comp.get(r["component"], 0), "loc": r["loc"],
                "fin": r["fan_in"], "fout": r["fan_out"], "blast": r["blast"], "pull": r["pull_in"],
                "pull_in_loc": r["pull_in_loc"], "btw": round(r["betweenness"], 5),
                "sfin": r["sym_in"], "sfout": r["sym_out"], "commits": r["commits"], "fixes": r["fixes"],
                "recent": r["recent"], "auth": r["authors"], "dtests": r["direct_tests"], "treach": r["test_reach"],
                "risk": round(r["risk"], 4), "god": round(r["god"], 4), "core": r["k_core"],
                "art": r["articulation"], "comm": r["community"], "cls": r["classes"],
            })
        else:
            x = gnodes[n]
            nodes.append({"id": n, "label": x.label, "lang": x.lang, "comp": x.component, "band": len(bands) - 1,
                          "loc": x.loc, "test": True, "fin": 0, "fout": 0, "blast": 0, "pull": 0, "pull_in_loc": 0,
                          "btw": 0, "sfin": 0, "sfout": 0, "commits": 0, "fixes": 0, "recent": 0, "auth": 0,
                          "dtests": 0, "treach": 0, "risk": 0, "god": 0, "core": 0, "art": False, "comm": -1, "cls": []})
    viol = {(v["src"], v["dst"]) for v in lay["violations"]} | {(v["src"], v["dst"]) for v in lay["lib_to_entry"]}
    cyc = set()
    for scc in a["global"]["sccs"]:
        s = set(scc)
        cyc |= {(e.src, e.dst) for e in g.edges if e.type == "import" and e.src in s and e.dst in s}
    unused = {(u["src"], u["dst"]) for u in a["unused_imports"]}
    upward = {(u["src"], u["dst"]) for u in lay["upward_unused"]}
    inc, sym, xl = [], [], []
    for e in g.edges:
        if e.src not in idx or e.dst not in idx:
            continue
        k = (e.src, e.dst)
        if e.type == "import":
            flags = (1 if k in viol or k in upward else 0) | (2 if k in cyc else 0) | (4 if k in unused or k in upward else 0) \
                | (8 if k in upward else 0)
            inc.append([idx[e.src], idx[e.dst], flags])
        elif e.type == "symbol":
            sym.append([idx[e.src], idx[e.dst], e.weight])
        elif e.type == "crosslang":
            xl.append([idx[e.src], idx[e.dst], e.via or ""])
    # component matrix
    comps = [c for b in lay["bands"] for c in b["components"]]
    ci = {c: i for i, c in enumerate(comps)}
    viol_cells = {(d["src"], d["dst"]) for d in lay["dropped"] if d["kind"] == "violation"}
    viol_cells |= {(v["src_comp"], v["dst_comp"]) for v in lay["lib_to_entry"]}
    mutual_cells = {(d["src"], d["dst"]) for d in lay["dropped"] if d["kind"] == "mutual"}
    matrix = {
        "comps": comps, "entry": [c in entry for c in comps],
        "files": [lay["sizes"].get(c, 0) for c in comps],
        "imp": [[ci[x], ci[y], c] for x, y, c in lay["matrix"]["import"] if x in ci and y in ci],
        "sym": [[ci[x], ci[y], c] for x, y, c in lay["matrix"]["symbol"] if x in ci and y in ci],
        "viol": [[ci[x], ci[y]] for x, y in sorted(viol_cells) if x in ci and y in ci],
        "mutual": [[ci[x], ci[y]] for x, y in sorted(mutual_cells) if x in ci and y in ci],
    }
    metrics = []
    for key, label, desc in METRICS:
        vals = [r[key] for r in rows.values()]
        th = thresholds(vals)
        if key == "risk":
            th = sorted({round(t, 2) for t in th if round(t, 2) > 0}) or [0.01]
        metrics.append({"key": key if key != "pull_in_loc" else "pull_in_loc", "label": label, "desc": desc, "th": th})
    if highlight:
        hl_ids = [h for h in highlight if h in idx]
        missing = [h for h in highlight if h not in idx]
        # allow labels as well as ids
        by_label = {x["label"]: x["id"] for x in nodes}
        hl_ids += [by_label[h] for h in missing if h in by_label]
        hl_name = highlight_name or "Highlighted files"
    else:
        hl_name, hl_ids = default_highlight(list(rows.values()), entry)
        hl_name = highlight_name or hl_name
    gl = a["global"]
    repo_name = os.path.basename(a["meta"]["repo"] or "")
    cochange = [[idx[x], idx[y], c] for x, y, c, link in a["cochange"] if link == "none" and x in idx and y in idx][:10]
    findings_count = Counter(f["type"] for f in a["findings"])
    agg = aggmod.plan(nodes, aggregate)
    return {
        "agg": agg,
        "meta": {"repo": repo_name, "head": (a["meta"]["head"] or "")[:10], "generated": a["meta"]["generated"],
                 "scope": a["meta"]["scope"], "langs": gl["langs"], "approximations": a["approximations"],
                 "order_source": lay["order_source"], "history": bool(a.get("history")),
                 "recent_since": (a.get("history") or {}).get("recent_since"), "large": len(rows) > LARGE_GRAPH},
        "title": title or "%s: dependency network" % repo_name,
        "bands": bands, "nodes": nodes, "inc": inc, "sym": sym, "xl": xl,
        "longest": [idx[n] for n in gl["longest_chain"] if n in idx],
        "cochange": cochange, "matrix": matrix, "metrics": metrics,
        "highlight": {"name": hl_name, "ids": [idx[h] for h in hl_ids if h in idx]},
        "stats": {"files": gl["files"], "loc": gl["loc"], "imp": gl["edges"]["import"], "sym": gl["edges"]["symbol"],
                  "cycles": len(gl["sccs"]), "symcycles": len(gl["symbol_sccs"]),
                  "viol": len(lay["violations"]) + len(lay["lib_to_entry"]),
                  "unused": gl["unused_imports"], "chain": len(gl["longest_chain"]),
                  "q_louvain": gl["modularity"]["louvain"], "q_comp": gl["modularity"]["component"],
                  "findings": dict(findings_count)},
    }


def build(out_dir, highlight=None, highlight_name=None, title=None, aggregate="auto"):
    g = Graph.load(os.path.join(out_dir, "graph.json"))
    with open(os.path.join(out_dir, "analysis.json")) as fh:
        a = json.load(fh)
    data = build_data(g, a, highlight, highlight_name, title, aggregate)
    with open(os.path.join(HERE, "template.html")) as fh:
        tpl = fh.read()
    blob = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    html = tpl.replace("/*__DATA__*/null", blob).replace("__TITLE__", _esc(data["title"]))
    os.makedirs(os.path.join(out_dir, "viz"), exist_ok=True)
    path = os.path.join(out_dir, "viz", "dependency-network.html")
    with open(path, "w") as fh:
        fh.write(html)
    return path


def _esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
