---
name: design-review-cpp
description: Software-design review of the C/C++ code changed in a pull request or branch, based on John Ousterhout's "A Philosophy of Software Design". It looks for shallow modules, classitis, header information leakage, temporal decomposition, pass-through methods and variables, errors that could be defined out of existence, getters and setters, and non-obvious code. Use when the user asks for a design, complexity, architecture or Ousterhout review of a C++ PR (by number) or a branch compared against main. Asks for full or quick mode. Writes CODE-REVIEW/<pr-or-branch>/report.md plus metrics and optional HTML charts.
argument-hint: <pr-number | branch-name>
---

# Design review: C/C++ PR or branch

This skill is a thin entry point into the shared Ousterhout core.

1. **Find the core.** `CORE` is the `ousterhout-core` directory next to this skill's own
   directory: `<this skill's base directory>/../ousterhout-core`. Resolve it to an absolute
   path and check that `CORE/workflow-pr.md` exists. If it doesn't, stop and tell the user
   the shared core is missing. It must be installed alongside this skill.
2. **Read `CORE/workflow-pr.md` and follow it exactly**, with these parameters:

| Parameter | Value |
|---|---|
| `LANG` | `cpp` |
| `GLOBS` | `'*.c' '*.cc' '*.cpp' '*.cxx' '*.c++' '*.h' '*.hh' '*.hpp' '*.hxx' '*.ipp' '*.tpp' '*.inl'` |
| `LANG_GUIDE` | `CORE/languages/cpp.md` |
| `ARG` | `$ARGUMENTS` (a PR number such as `149` / `#149`, or a branch name; empty means ask) |

Scope: only C/C++ sources and headers in the diff are reviewed. A header and its source
file (`foo.h` + `foo.cpp`) count as one module. Binding code (pybind11, nanobind, Rcpp,
cpp11) is reviewed as C++, and the Python/R side is read as context: leaking C++ details
into the Python or R API is in scope (see `languages/cpp.md` T3.4).

The C++ metrics come from a heuristic scanner, not a compiler. Treat them as approximate;
`metrics.json` → `meta.approximations` says so, and so must the report. Never run a
build.
