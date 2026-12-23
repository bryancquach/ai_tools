# ousterhout-core

Shared core for the design-review skills based on John Ousterhout's
*A Philosophy of Software Design* (2nd ed.). This directory is **not a skill**
(it has no `SKILL.md`). The skills next to it reference it by relative path, so it must
sit in the same parent directory as they do:

```
skills/
  ousterhout-core/        <- this directory
  design-review-python/   PR review, Python
  design-review-r/        PR review, R
  design-review-cpp/      PR review, C/C++
  design-audit/           architecture audit, scope chosen by the user
  architecture-graph/     graph/network analysis of dependencies (uses scripts/output_dir.sh only)
```

## Layout

| Path | Purpose | Read by |
|---|---|---|
| `rubric.md` | Complexity symptoms, severity, confidence, provenance, finding JSON schema | every reviewer agent, synthesis |
| `tiers/t1-local.md` | Red flags that need only the changed lines and their surroundings | T1 agents |
| `tiers/t2-module.md` | Red flags that need a whole module and its interface | T2 agents |
| `tiers/t3-system.md` | Red flags that need callers, callees, siblings, and history | T3 agents |
| `languages/{python,r,cpp}.md` | How each red flag shows up in that language, plus the optional T0 tools | reviewer agents, T0 step |
| `agent-roster.md` | Agent roster for full and quick mode, plus the reviewer prompt template | orchestrator |
| `synthesis.md` | Verification, root-cause merging, ranking, trend verdict, verifier brief | orchestrator |
| `visualization.md` | When and how to make HTML charts (uses the `dataviz` skill) | orchestrator |
| `report-template.md` | Structure of `report.md` | orchestrator |
| `workflow-pr.md` | End-to-end procedure for a PR or branch review | `design-review-*` skills |
| `workflow-audit.md` | End-to-end procedure for an architecture audit | `design-audit` skill |
| `scripts/` | Deterministic T0 metrics (stdlib Python; base R for R files) | orchestrator |

## Scripts

| Script | What it does |
|---|---|
| `resolve_target.sh <pr-number\|branch>` | Resolves base and head SHAs (merge-base against the PR base, or `main` for a branch) and prints `KEY=VALUE` lines |
| `output_dir.sh <label>` | Creates `CODE-REVIEW/<label>/` for every review, adding a timestamp if it already exists. Adds `CODE-REVIEW/.gitignore` (`*`) if it's missing. |
| `collect_metrics.py pr\|audit ...` | All T0 metrics in one call. Writes `metrics.json`. |
| `py_metrics.py`, `r_metrics.R`, `cpp_metrics.py` | Per-language extractors used by `collect_metrics.py`. They share one JSON schema. |

The tiers also exist so the work splits cleanly between subagents. Each tier needs a
different amount of context (lines, then a module, then the whole system), which sets
the cost of the agents assigned to it.

## Updating

The canonical copy lives in
`~/devspace/dev_tools/ai_tools/software_engineering/1_planning_and_analysis/skills/`. The copy in
`~/.claude/skills/` is the installed one. After editing the canonical copy, re-sync:

```bash
rsync -a --delete ~/devspace/dev_tools/ai_tools/software_engineering/1_planning_and_analysis/skills/{ousterhout-core,design-review-python,design-review-r,design-review-cpp,design-audit,architecture-graph} ~/.claude/skills/
```
