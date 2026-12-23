"""Directory-level collapse for large graphs (IMPLEMENTATION-PLAN.md §7.5).

Metrics stay at file level; only the network display starts collapsed. Files are grouped by
directory *within their component*, so a group never spans two layers (bands). The directory
depth is the deepest one that keeps the number of display units (groups plus ungrouped files)
at or below ``MAX_UNITS``; one-file groups stay as plain files.

* up to ``FILE_LEVEL_MAX`` files: no grouping (file-level view);
* above: the HTML opens with every group collapsed; clicking a group expands it.
"""
import os
from collections import defaultdict

FILE_LEVEL_MAX = 400
MAX_UNITS = 160


def _rel_parts(ids):
    """Directory parts of each id below the common directory prefix of the set."""
    dirs = [os.path.dirname(i).split("/") if os.path.dirname(i) else [] for i in ids]
    common = os.path.commonprefix(dirs) if dirs else []
    return [d[len(common):] for d in dirs]


def groups(vnodes, max_units=MAX_UNITS):
    """``vnodes``: viz node dicts (id, comp, band). Returns [{"id", "label", "comp", "band", "members"}].

    ``members`` are indices into ``vnodes``.
    """
    by_cb = defaultdict(list)
    for i, n in enumerate(vnodes):
        by_cb[(n["band"], n["comp"])].append(i)
    rel = {}
    for key, idx in by_cb.items():
        for i, parts in zip(idx, _rel_parts([vnodes[i]["id"] for i in idx])):
            rel[i] = parts
    max_depth = max((len(p) for p in rel.values()), default=0)

    def keyed(depth):
        out = defaultdict(list)
        for (band, comp), idx in by_cb.items():
            for i in idx:
                out[(band, comp, tuple(rel[i][:depth]))].append(i)
        return out

    chosen = keyed(0)
    for depth in range(1, max_depth + 1):
        k = keyed(depth)
        if len(k) > max_units:
            break
        chosen = k
    out = []
    for (band, comp, prefix), idx in sorted(chosen.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2])):
        if len(idx) < 2:
            continue
        label = (comp if not prefix else "%s/%s" % (comp.split("/")[-1], "/".join(prefix[-2:]))) + "/"
        out.append({"id": "dir:%s|%s" % (comp, "/".join(prefix)), "label": label, "comp": comp, "band": band,
                    "members": sorted(idx)})
    return out


def plan(vnodes, mode="auto"):
    """The ``agg`` block of the viz data, or None for a file-level view."""
    analysed = sum(1 for n in vnodes if not n.get("test"))
    if mode == "off" or (mode == "auto" and analysed <= FILE_LEVEL_MAX):
        return None
    gs = groups(vnodes)
    if not gs:
        return None
    return {"groups": gs, "start_collapsed": True, "files": analysed, "threshold": FILE_LEVEL_MAX}
