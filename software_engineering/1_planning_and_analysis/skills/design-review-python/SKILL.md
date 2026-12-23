---
name: design-review-python
description: Software-design review of the Python code changed in a pull request or branch, based on John Ousterhout's "A Philosophy of Software Design". It looks for shallow modules, classitis, information leakage, temporal decomposition, pass-through methods and variables, errors that could be defined out of existence, and non-obvious code. Use when the user asks for a design, complexity, architecture or Ousterhout review of a Python PR (by number) or a branch compared against main. Asks for full or quick mode. Writes CODE-REVIEW/<pr-or-branch>/report.md plus metrics and optional HTML charts.
argument-hint: <pr-number | branch-name>
---

# Design review: Python PR or branch

This skill is a thin entry point into the shared Ousterhout core.

1. **Find the core.** `CORE` is the `ousterhout-core` directory next to this skill's own
   directory: `<this skill's base directory>/../ousterhout-core`. Resolve it to an absolute
   path and check that `CORE/workflow-pr.md` exists. If it doesn't, stop and tell the user
   the shared core is missing. It must be installed alongside this skill.
2. **Read `CORE/workflow-pr.md` and follow it exactly**, with these parameters:

| Parameter | Value |
|---|---|
| `LANG` | `python` |
| `GLOBS` | `'*.py'` |
| `LANG_GUIDE` | `CORE/languages/python.md` |
| `ARG` | `$ARGUMENTS` (a PR number such as `149` / `#149`, or a branch name; empty means ask) |

Scope: only `.py` files in the diff are reviewed. Other-language files are listed in the
report, with a pointer to `design-review-cpp` or `design-review-r`. T3 agents may still
read them to find cross-language leakage, for example Python code duplicating a format
that the C++ extension also encodes.
