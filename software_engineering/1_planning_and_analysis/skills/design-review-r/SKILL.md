---
name: design-review-r
description: Software-design review of the R code changed in a pull request or branch, based on John Ousterhout's "A Philosophy of Software Design". It looks for shallow modules, classitis (S4/R6), information leakage, pass-through functions and `...` pass-through variables, errors that could be defined out of existence, and non-obvious code (NSE, global state). Use when the user asks for a design, complexity, architecture or Ousterhout review of an R PR (by number) or a branch compared against main. Asks for full or quick mode. Writes CODE-REVIEW/<pr-or-branch>/report.md plus metrics and optional HTML charts.
argument-hint: <pr-number | branch-name>
---

# Design review: R PR or branch

This skill is a thin entry point into the shared Ousterhout core.

1. **Find the core.** `CORE` is the `ousterhout-core` directory next to this skill's own
   directory: `<this skill's base directory>/../ousterhout-core`. Resolve it to an absolute
   path and check that `CORE/workflow-pr.md` exists. If it doesn't, stop and tell the user
   the shared core is missing. It must be installed alongside this skill.
2. **Read `CORE/workflow-pr.md` and follow it exactly**, with these parameters:

| Parameter | Value |
|---|---|
| `LANG` | `r` |
| `GLOBS` | `'*.R' '*.r'` |
| `LANG_GUIDE` | `CORE/languages/r.md` |
| `ARG` | `$ARGUMENTS` (a PR number such as `149` / `#149`, or a branch name; empty means ask) |

Scope: only `.R`/`.r` files in the diff are reviewed. Changes to `NAMESPACE`, `DESCRIPTION`
and roxygen-generated `man/*.Rd` files are read as context for the interface, but they
aren't reviewed as code. Rcpp or cpp11 sources (`src/*.cpp`) are listed in the report,
with a pointer to `design-review-cpp`. T3 agents may still read them to find
cross-language leakage.

The metrics extractor needs `Rscript` (base R only, no packages). If `Rscript` is
missing, per-function metrics are skipped; the metrics file says so, and so must the
report.
