# Visualizations (optional)

Make a chart only when it shows tier 2 or tier 3 complexity better than a table would.
Charts are HTML files in `{OUT}/viz/`, linked from `report.md` with a one-sentence
takeaway each.

**Before writing any chart code, invoke the `dataviz` skill** (Skill tool,
`skill: "dataviz"`) and follow it for form, palette, marks and interaction. Make each
HTML file self-contained, with the data embedded from `metrics.json`: no network
fetches and no local file reads. If the `dataviz` skill isn't available, skip the
charts and say so in the report.

## When to make which chart

| Chart | Make it when | Data | Encoding |
|---|---|---|---|
| **Module depth map** (`viz/depth.html`) | T2 ran and 3 or more entries in `modules` have a numeric depth | `modules[].{base,head}.{interface_size,impl_size}` | Scatter: x = interface size, y = implementation size, both on log scale. A reference line marks depth ratio = 1. PR mode: an arrow from the base to the head point for each module (new modules have no tail). Label modules that have findings. Deep modules sit top-left; shallow ones sit near the line. |
| **Co-change coupling** (`viz/coupling.html`) | T3 ran and `coupling.pairs` has 3 or more entries | `coupling.pairs[]`, with `hidden` set on `coupling.hidden` entries | Node-link diagram or adjacency matrix of files. Edge weight = co-change support. Hidden-coupling edges (no static dependency) use the accent colour; others are neutral. Files changed by the PR are marked. |
| **Decision fan-out** (`viz/fanout.html`) | T3 ran and `fanout.literals` plus `signature_ripple` have 3 or more entries with `n_files` ≥ 2 | `fanout.literals[]`, `signature_ripple[]` | Horizontal bars: places that encode each decision. For signatures, split each bar into "edited in this PR" and "not edited". |
| **Hotspots** (`viz/hotspots.html`, audit only) | 5 or more modules | `modules[].{churn,complexity_total}` | Scatter: x = churn, y = total complexity. Label the top 10 by `hotspot`. |

With fewer data points than the threshold, use a markdown table in the report instead.
Don't make charts for T1 or for findings counts.
