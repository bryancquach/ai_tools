---
name: architecture-graph
description: Graph-theory and network analysis of a codebase's architecture (C/C++, Python, R, WDL and Kotlin, including cross-language edges between them). Builds include/import, symbol-use and inheritance dependency graphs, adds rename-aware git history, and reports complexity, layering and layer violations, cycles, hubs and god nodes, bottlenecks (betweenness, articulation points), blast radius, hidden co-change coupling, unused imports and high-risk failure points, with an interactive HTML dependency network. Use when the user asks to analyse dependency structure, architecture complexity, coupling, bottlenecks or risk across a repo or directory. For Ousterhout design audits use design-audit; for PRs use design-review-*. Writes CODE-REVIEW/graph-<scope>/.
argument-hint: "[path ...]"
---

# Architecture graph

A deterministic pipeline (`scripts/archgraph`, stdlib Python 3.9) extracts the graphs and computes
the metrics. You verify the candidate findings against the source and write the report.

1. **Find the skill directory.** `SKILL` is this skill's base directory, resolved to an absolute path.
   `CORE` is `SKILL/../ousterhout-core`; it supplies `scripts/output_dir.sh`. If it is missing, use
   the inline fallback in `workflow.md` step 3.
2. **Read `SKILL/workflow.md` and follow it exactly**, with `ARG` = `$ARGUMENTS` (optional paths).
   Always confirm the scope with the user (step 1), even when paths are given; the paths only
   pre-fill the answer.
3. Read `SKILL/findings.md` before verifying candidates, `SKILL/config.md` before writing a config, `SKILL/report-template.md` before writing,
   and `SKILL/languages/<lang>.md` for every language in scope.

Hard rules: read-only on the user's code; write only inside `{OUT}`; no installs; no GitHub posting;
never compile, import or execute the analysed code.
