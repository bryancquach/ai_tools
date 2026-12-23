# Findings catalogue

`scripts/archgraph/findings.py` emits **candidates** into `analysis.json` `findings[]`:

```jsonc
{"id": "layer-violation-1", "type": "layer-violation", "severity_hint": "high",
 "nodes": ["<src>", "<dst>", ...], "edges": [["<src>", "<dst>"]], "metrics": {...},
 "evidence": [{"file": "...", "line": 12, "text": "#include ..."}, {"names": [...], "lines": [...]}],
 "verify": "<short recipe>", "status": "candidate"}
```

The agent verifies each candidate it reports and records `confirmed` / `false-positive` /
`uncertain` in `{OUT}/verification.md`. Nothing unverified goes in the report. Severity hints are
starting points; adjust them with what you learn from the code (blast radius, churn, tests).

Node classes (`analysis.json` `nodes[].classes`) are defined in `IMPLEMENTATION-PLAN.md` §7.2; all
thresholds are recorded in `analysis.json` `params`.

---

### `cycle`
- **Detected:** strongly connected component with more than one file in the import graph (type-only
  imports excluded).
- **Verify:** read every file in the cycle at the evidence lines. For each edge, check whether any
  symbol from the target is used; evidence entries carry `unused: true` when the analysis found none.
  An unused edge is the cheap break, **unless** its `reexport_for` lists files that reach the target
  only through that include: those need a direct include first.
- **Wording:** "`A` ⇄ `B` form an import cycle. `A` uses nothing from `B` (verified), so deleting
  that include breaks it (after adding direct includes to `C`, which relied on it)."

### `layer-violation`
- **Detected:** an import (or a symbol use reached transitively) from a lower component to a higher
  one, where the majority direction outweighs it 3:1 (inferred order) or a config declares the order.
  Requires symbol evidence; upward imports with no direct symbol use become `unused-import` with
  `crosses_layer`.
- **Verify:** open the source file at the listed lines; confirm the names in `evidence.names` really
  resolve to the higher-layer file (not a local, an overload or a same-named type in another namespace).
  Then decide whether the *code* is in the wrong layer (move it) or the *use* is (invert the dependency).
- **Wording:** name the used symbols and say why they sit in the wrong place.

### `library-depends-on-entry`
- **Detected:** a non-entry file imports a file in the entry band (CLI, binding, `main`).
- **Verify:** open the import; libraries must not depend on applications.

### `mutual-dependency`
- **Detected:** two components depend on each other without a 3:1 majority. Not a violation by itself.
- **Verify:** read both directions' edges and decide which one is intended; report it as an unclear
  boundary.

### `unused-import`
- **Detected:** import edge where neither the target nor anything in the target's closure provides
  a used symbol. Clusters are reported per source (3+ unused) and per target (3+ importers), plus
  every one that sits in a cycle or crosses a layer (`crosses_layer`, `reaches_through`).
- **Verify:** grep the source file for every name the target defines (`graph.json` node `defs`) and
  for names in the target's own includes. Macros, constants, enumerators, operator overloads,
  template specialisations cause false positives. For `reaches_through`, say which
  header should be included directly instead.
- **Re-exports:** an include can be unused by its own file yet relied on by files that include it.
  `metrics.reexports` (and `reexport_for` in `analysis.json` `unused_imports`) lists those
  dependents and the files they would lose. Recommend "add direct includes to X, then delete", never
  a bare delete, when the list is non-empty.
- **Report:** clusters only, unless a single edge causes a cycle or a violation. Give the total
  count from `analysis.json` `global.unused_imports` and point to `metrics.txt` for the list.

### `transitive-reliance`
- **Detected:** symbol edge (weight ≥ 3) with no direct import, where the target is in the source's
  import closure.
- **Verify:** confirm the names; check that no direct include exists.
- **Wording:** fragility, not a bug: "removing an unused include elsewhere can break `A`".

### `missing-import`
- **Detected:** symbol edge where the target is **not** in the import closure. Names the source file
  declares locally (C++: variables, parameters, enumerators of its own enums) are already filtered out.
- **High false-positive rate** (overloads, locals, same-named members, names from external libraries).
  Report only after reading the code; otherwise drop it and count it in the footnote.

### `god-node`
- **Detected:** god score in the top 10% **and** symbol fan-out in the top 10% **and** LOC in the top 20%.
- **Verify:** read the file; write one sentence on what it orchestrates and which dependencies it
  could shed (for example by depending on interfaces only). Separate **integration god nodes**
  (entry points, bindings) from **library god nodes**: the second kind is the smell.

### `unstable-hub`
- **Detected:** foundational hub (blast radius in the top 10%, fan-out ≤ 2) with commits in the top
  20%, or a fix ratio above the repo average with at least 10 commits and 3 fixes. `fixes` counts
  defect-like fix commits only: build, warning, format, typo, lint, CI and docs fixes are in
  `fixes_excluded` (`fix_exclude_regex`).
- **Verify:** `git log --follow --format='%h %ad %s' --date=short -- <file>`; read the fix commits.
  Say why a widely used file keeps changing (a growing grab-bag, unclear semantics, real bugs).

### `bottleneck`
- **Detected:** top 3 by betweenness, or an articulation point inside a library component.
- **Verify:** read the file; name the two sides it connects and whether a split would cut the path.

### `integration-hotspot`
- **Detected:** integration node (no dependents, pull-in in the top 10%) that is also in the top 10%
  by commits.
- **Verify:** read it; say whether the churn is feature work or fixes (`git log` subjects).

### `high-risk`
- **Detected:** top 10 by `risk = impact × likelihood × exposure` (`analysis.json` `params.risk`).
- **Verify:** quote the drivers (blast, PageRank, betweenness; commits, fixes, LOC; direct tests;
  all are in the finding's `metrics`, including `direct_tests_include` and `fixes_excluded`).
  Check the test claim: `direct_tests` counts test files that import the file **and** use one of
  its symbols; `direct_tests_include` also counts include-only tests (such as a test that compiles
  every header). Grep the test tree before saying "untested" or "no behavioural test". End the section with the pattern sentence ("the risk concentrates in …").

### `hidden-coupling`
- **Detected:** co-change pair (support ≥ 5, commits touching 2–15 files) with no import or symbol
  link in either direction, direct or transitive (transitively linked pairs are tagged `transitive`
  in `analysis.json` `cochange` and are not candidates). Pairs that share a direct dependency (an
  import, symbol or inherit edge from both files to the same analysed file) which itself changed in
  at least half of the pair's shared commits are tagged `shared-dependency` and are not candidates
  either: siblings that change with their common interface are coupled explicitly.
  `analysis.json` `cochange_shared` names that dependency (`[dep, commits it shared with the pair,
  pair's shared commits]`). The 25 strongest are emitted; the evidence lists every shared commit,
  newest first (`graph.json` `history.commit_sets` holds the commit-level membership). History stops at copies, so a file copied from another doesn't inherit
  its source's commits; `metrics.copied_from` names the copy source when one side was created that way.
- **Verify:** `git show <sha> -- <a> <b>` for two of the listed commits; name the duplicated concern
  (parallel implementations, copy-pasted front-ends, two bindings maintained in lock-step).

### `duplicate-definition`
- **Detected:** the same macro, free function or constant defined in two or more analysed files.
- **Verify:** compare the bodies (identical copies vs divergent). For macros, check `#ifndef` guards
  and `#undef`/redefine ordering after includes: a redefinition after the library headers were
  included does not change what those headers already expanded.

### `deep-chain`
- **Detected:** longest import chain of 8 or more files.
- **Verify:** name the middle "spine" nodes; check whether one link is avoidable.

### `island`
- **Detected:** weakly connected component of 3 or more analysed files with no edges to the rest.
- **Verify:** check whether they are built (CMake targets, entry points) or dead.

---

## Language-specific types
Emitted only when the language is in scope; details in `languages/<lang>.md`.

### `dynamic-import` (Python)
- **Detected:** `importlib.import_module("x")` / `__import__("x")`; `metrics.modules` lists the names
  (`null` when the argument isn't a literal).
- **Verify:** open the line; say what is loaded and why (plugins, optional dependencies, lazy
  loading). The target is not an edge, so its blast radius misses this file.

### `facade` (Python)
- **Detected:** an `__init__.py` that re-exports names (`metrics.reexports`) and has a blast radius.
- **Verify:** list what it re-exports. A facade hub is intended; report it only if it re-exports
  internals or makes every user import something heavy.

### `undeclared-module-dependency` (Kotlin)
- **Detected:** imports from a Gradle module that the importer's module doesn't declare as a
  `project(":x")` dependency; `metrics.transitive` says whether it is reachable through the declared ones.
- **Verify:** read the module's `build.gradle(.kts)` `dependencies { }`; check plugins and version
  catalogs before calling it accidental.

### `generated-dep` (Kotlin)
- **Detected:** the 10 generated packages (jOOQ, Smithy, protobuf; no source in the repo) with the
  most imports; `nodes` are up to 10 importers.
- **Verify:** confirm which build step generates the package. Present it as schema-change exposure,
  not as a defect.

### `dead-task` (WDL)
- **Detected:** a task in a production WDL file that no production workflow calls.
- **Verify:** grep the whole repo for the task name and its file name (Kotlin/Python services may
  submit it by name; workflows outside the scope may import it). Dead only if nothing does.

### `shared-task` (WDL)
- **Detected:** a task called by 3 or more workflows (`metrics.workflows`).
- **Verify:** read the task's inputs and outputs; check whether a recent change to it was tested
  against every caller.

### `deep-workflow` (WDL)
- **Detected:** sub-workflow nesting deeper than 3 levels (`metrics.depth`).
- **Verify:** follow the chain; say whether each level adds orchestration or only passes inputs.

### Cross-language edges
Not a finding type, but they change other findings. `crosslang` edges (`via`: `pybind11` (or `nanobind`,
`boost-python`, `cpython`), `cpython-ext`, `rcpp`, `wdl-command`, `kotlin-resource`) count for cycles, layering
and blast radius, but are never unused imports or upward includes. When a cycle or violation
includes one, read both ends: a binding TU that sits "above" the Python package that loads it is
expected.
