---
name: design-audit
description: Architecture audit of existing code based on John Ousterhout's "A Philosophy of Software Design". The scope is chosen by the user (whole repository, a directory or module, or specific files) and can cover Python, R and C/C++ together. Ranks deep and shallow modules, information leakage, hidden coupling, pass-throughs, duplication and complexity hotspots (churn × complexity), and recommends strategic refactors. Use when the user asks to audit, assess or review the design or architecture of a codebase or module, rather than a specific PR. For PR reviews use design-review-python, design-review-r or design-review-cpp. Writes CODE-REVIEW/audit-<scope>/report.md.
argument-hint: "[path ...]"
---

# Architecture audit (Ousterhout)

This skill is a thin entry point into the shared Ousterhout core.

1. **Find the core.** `CORE` is the `ousterhout-core` directory next to this skill's own
   directory: `<this skill's base directory>/../ousterhout-core`. Resolve it to an absolute
   path and check that `CORE/workflow-audit.md` exists. If it doesn't, stop and tell the
   user the shared core is missing.
2. **Read `CORE/workflow-audit.md` and follow it exactly**, with `ARG` = `$ARGUMENTS`
   (optional paths). Always confirm the scope with the user, as step 1 of the workflow
   describes, even when paths are given: the paths only pre-fill the answer.

An audit differs from a PR review in three ways:
- All findings are `pre-existing` and graded.
- Ranking puts **hotspots** first: complex code that changes often.
- The report ends with 3–5 **strategic investments** rather than a trend verdict.
