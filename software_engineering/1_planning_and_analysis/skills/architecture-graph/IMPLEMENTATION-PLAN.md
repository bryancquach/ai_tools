# Implementation plan: `architecture-graph` skill

This is a hand-off document for a new Claude Code session. It describes a skill that builds dependency graphs
of a codebase, measures them with graph theory and network analysis, adds git history, and produces a verified
report plus an interactive HTML visualisation. It has to work for **C/C++, Python and R**, with **WDL and Kotlin**
as later phases.

The design is generalised from a one-off C++ analysis of a private repo, done in December 2026.

Read this whole document before writing code. §12 (lessons learned) explains why several requirements exist.

---

## 1. Goal and non-goals

**Goal.** Running `/architecture-graph [path ...]` answers these questions for a codebase:

- How complex is it?
- What is the dependency structure? Covers layers, cycles, depth and modularity.
- Where are the hubs, god nodes and bottlenecks?
- Where are the high-risk failure points?
- Which couplings are hidden or unnecessary?

Every claim in the answer must be backed by numbers, and the agent must check each one against the source before
reporting it.

**Non-goals.**
- Not a PR reviewer. `design-review-*` covers PRs.
- Not an Ousterhout design audit. `design-audit` covers that; this skill complements it (§2).
- No compiler, interpreter or build-system execution, and no package installs.

## 2. Fit with the existing skills

The new skill lives next to the existing family in
`~/devspace/dev_tools/ai_tools/software_engineering/1_planning_and_analysis/skills/` and is rsynced to `~/.claude/skills/` like
the others. The rsync command in `ousterhout-core/README.md` needs `architecture-graph` added to its list.

Conventions to inherit from `ousterhout-core` (read `ousterhout-core/README.md`, `workflow-audit.md` and
`visualization.md` first):

| Convention | Apply it as |
|---|---|
| Output dir via `ousterhout-core/scripts/output_dir.sh <label>` | `LABEL = graph-<slug>`, giving `CODE-REVIEW/graph-<slug>/` (git-ignored). Call the script by relative path `../ousterhout-core/scripts/output_dir.sh`. If it's missing, fall back to the same logic inline. |
| Hard rules | Read-only on the user's code. Write only inside `{OUT}`. No installs. No GitHub posting. Never execute the analysed code. |
| **stdlib-only Python, compatible with Python 3.9** | The system `python3` is **3.9.6**. No `match`, no `X \| Y` type unions at runtime, no `tomllib` (3.11+). networkx is **not** allowed at runtime (§7.1). |
| R extraction | `Rscript --vanilla` with base R only (`parse()` + `getParseData()`), as `r_metrics.R` does. If `Rscript` is absent, use the regex fallback and set `meta.approximate = true`. |
| Charts | Invoke the `dataviz` skill before writing chart code. Charts must be self-contained HTML with inlined data. |
| Scope question | Always confirm scope with AskUserQuestion (whole repo / directories / files), as in `workflow-audit.md` step 1. |

**Integration hook (later phase).** `design-audit`'s T3 agents can read `graph.json` and `analysis.json` from a
previous `architecture-graph` run, to inform hidden-coupling and blast-radius findings. Add this only after the
skill works on its own.

## 3. Architecture

A deterministic pipeline of scripts produces JSON. The agent (the skill workflow) verifies, interprets and
writes. Each stage has a JSON contract, so stages can be tested and swapped independently.

```
extract (per language) ─► graph.json ─► analyze ─► analysis.json ─► viz ─► viz/dependency-network.html
         + history ──────────┘                          │
                                                        └─► agent verification ─► report.md
```

### 3.1 File layout

```
architecture-graph/
  SKILL.md                    thin entry point: name, description, argument-hint, "follow workflow.md"
  workflow.md                 end-to-end procedure the agent follows (§11)
  report-template.md          structure of report.md (§10)
  findings.md                 catalogue of finding types: detection rule, verification recipe, wording (§8)
  languages/
    cpp.md python.md r.md wdl.md kotlin.md   per-language semantics, pitfalls, verification hints
  scripts/
    archgraph/                Python package; run as `python3 -m archgraph <cmd>` with PYTHONPATH=scripts
      __main__.py             CLI: extract | history | analyze | viz | all
      model.py                Node/Edge dataclasses, JSON (de)serialisation, schema version
      scan.py                 shared lexing: comment/string stripping per language, identifier tokenising
      extract/
        __init__.py           language registry: extensions -> extractor
        cpp.py  python.py  r.py  r_extract.R  wdl.py  kotlin.py
        crosslang.py          binding edges between languages (§6)
      config.py               reads optional .archgraph.json (§5.3)
      layers.py               layer assignment, inferred ordering, violations (§7.3)
      history.py              git --follow churn, fix commits, authors, co-change (§7.4)
      graphalgo.py            stdlib graph algorithms (§7.1)
      metrics.py              node, package and global metrics, plus risk and god scores (§7.2)
      findings.py             candidate findings with evidence (§8)
      aggregate.py            directory-level collapse for big repos (§7.5)
      viz/
        template.html         the visualisation template (§9)
        build.py              inlines data and writes viz/dependency-network.html
  tests/
    fixtures/{cpp,python,r,wdl,kotlin,mixed}-mini/   tiny synthetic repos with known answers
    test_graphalgo.py test_extract_<lang>.py test_layers.py test_metrics.py test_viz_build.py
```

Tests use `unittest` (stdlib). Run them with `python3 -m unittest discover -s tests`.

## 4. Data model: `graph.json`

```jsonc
{
  "schema": 1,
  "meta": {"repo": "<abs path>", "head": "<sha>", "scope": ["."], "langs": {"cpp": 120, "python": 40},
           "approximate": {"r": false}, "generated": "<iso8601>", "tool_version": "0.1.0"},
  "nodes": [{
    "id": "libacme/include/acme/Sorter.h",       // repo-relative path; unique
    "label": "acme/Sorter.h",                   // short display id (strip known include/source roots)
    "lang": "cpp",                               // cpp | python | r | wdl | kotlin
    "kind": "header",                            // header | source | module | script | package-file | workflow | test
    "role": "prod",                              // prod | test | generated | vendored
    "component": "acme/core",                    // layer/component (§7.3), from config or inferred
    "loc": 186,                                  // non-blank, non-comment lines
    "defs": [{"name": "Sorter", "kind": "class", "line": 31}],
    "external": {"boost": 6, "std": 9}           // count of unresolved/external imports by top-level name
  }],
  "edges": [{
    "src": "...", "dst": "...",
    "type": "import",          // import | symbol | inherit | crosslang
    "weight": 1,               // symbol: number of references; import: 1
    "evidence": [{"line": 9, "text": "#include \"Helpers.h\""}],   // up to 3 samples
    "via": null                // crosslang: "pybind11" | "rcpp" | "wdl-command" | "kotlin-resource"
  }],
  "history": {                 // added by `history`
    "files": {"<id>": {"commits": 33, "fixes": 7, "recent": 3, "authors": 6, "first": "2018-02-01", "last": "2026-11-30"}},
    "cochange": [["<id>", "<id>", 14]],
    "fix_regex": "\\b(fix|fixes|fixed|bug|crash|segfault|regression|wrong|broken|incorrect)", "since": null
  }
}
```

`analysis.json` holds the per-node metric table, per-component (Martin) metrics, global stats, communities, the
longest chain, and `findings[]` (§8). It also stores the parameters used (weights, thresholds), so a report can
quote them.

## 5. Language extractors

Every extractor yields the same three things:

1. **Nodes:** one per file.
2. **Import edges:** direct file-to-file dependencies the language declares.
3. **Definitions and usages:** names defined at module or namespace scope, and identifier usages. `extract/__init__.py`
   turns these into **symbol edges**: file A uses a name whose unique definer is file B.

Ambiguous names (defined in several files) are resolved through A's import closure (§12, lesson 5). Each language
also declares how tests are recognised and what "pull-in" means.

### 5.1 Per-language specification

#### C/C++ (`cpp.py`)

- **Files:** `.c .cc .cpp .cxx .c++ .h .hh .hpp .hxx .ipp .tpp .inl`.
- **Import edges:** `#include "x"` and `<x>`, resolved in this order:
  1. relative to the including file's directory;
  2. include dirs from `compile_commands.json` (`-I`, `-isystem`), if present;
  3. dirs from `CMakeLists.txt` `target_include_directories`/`include_directories` (parse `${CMAKE_CURRENT_SOURCE_DIR}`);
  4. every directory named `include` under the scope;
  5. the scope roots.

  Unresolved includes are external, keyed by the first path segment (`boost`, `fmt`, `gtest`, `std` for
  extension-less names).
- **Definitions:** a scope-aware scan (brace stack, where namespace braces are transparent) of:
  - `class/struct/union/enum [class]` with a body;
  - free functions (name followed by `(...)` and `{` at namespace scope; reject `X::name(` out-of-class member
    definitions by checking the token *immediately* before the name, not the whole return type);
  - `using X =`;
  - namespace-scope `constexpr/const` variables;
  - unscoped enumerators;
  - `#define` macros, excluding include guards `*_H`, `*_HPP`, `*_H_`.
- **Usages:** identifier tokens after stripping comments, string literals (including raw strings) and
  **`#include` lines**. Skip tokens preceded by `.` or `->`. Skip tokens qualified by a namespace that is not
  defined in the repo (`std::`, `boost::`). Gather the set of repo namespaces from `namespace X` declarations.
- **Inheritance:** `class X [final] : [public|protected|private] [virtual] Base<...>` at namespace scope.
- **Tests:** paths containing `test`/`tests`/`_test`, or files including `gtest/gtest.h` or `catch2`.
- **Pull-in:** total LOC of the transitive include closure, which approximates compile cost.
- **Pitfalls (§12):** member functions mistaken for free functions; include-path tokens counted as usage;
  qualified names mis-tokenised; duplicate `#ifndef`-guarded macros; overloads and local variables shadowing a
  repo name; `#undef`/redefine after includes.

#### Python (`python.py`): exact, via `ast`

- **Files:** `.py` and `.pyi`. Treat `__init__.py` as the package node.
- **Module map:** find import roots in this order: `pyproject.toml` (`[tool.setuptools] package-dir`,
  `packages.find where`, `[tool.hatch...]`, src-layout detection); else every directory containing a top-level
  package (has `__init__.py`); else the scope roots. Map dotted module name to file. uv workspaces (several
  `pyproject.toml` files) each contribute roots.
- **Import edges:**
  - `import a.b` adds edges to `a/__init__.py` and `a/b.py`.
  - `from a.b import c` adds an edge to `a/b/c.py` if `c` is a submodule, else to `a/b.py`.
  - Resolve relative imports against the file's package.
  - Mark imports inside `if TYPE_CHECKING:` as `type_only` (an edge attribute), and exclude them from cycles by
    default. Mark function-local imports as `lazy`.
- **Definitions:** module-level `def`, `async def`, `class` and `NAME =`, plus `__all__`.
- **Usages:** `ast.Name` loads, and `ast.Attribute` chains whose base is an imported module alias
  (`m.func` → `func` in m). Aliases (`import numpy as np`) resolve through the import table. `from x import *`
  makes every public name of x a candidate.
- **Inheritance:** `ClassDef.bases`, resolved via the import table.
- **Tests:** `tests/`, `test_*.py`, `*_test.py`, `conftest.py`.
- **Pull-in:** the transitive import closure at import time, counting only non-lazy, non-type-only edges.
- **Pitfalls:** namespace packages without `__init__.py`; re-exports through `__init__.py` (this makes the package
  node a hub, which is real but should be labelled "facade"); `importlib`/`__import__` with string names
  (record as `dynamic`, unresolved).

#### R (`r.py` + `r_extract.R`)

- **Files:** `.R` and `.r`. Also `.Rmd` and `.qmd` code chunks (later). Packages are detected by `DESCRIPTION`.
- **Import edges:**
  - In scripts: `source("x.R")` edges, resolved relative to the file and then the repo root.
  - In packages: **files don't import each other**, because all of `R/` shares one namespace. File edges come only
    from symbol usage. Package-level edges come from `DESCRIPTION` (`Imports`, `Depends`, `LinkingTo`) and
    `NAMESPACE` (`import`, `importFrom`, `export`).
  - `library()`, `require()`, `requireNamespace()` and `pkg::fn` count as external, unless the package is in scope
    (monorepo), in which case add an edge to that package's files that define `fn`.
- **Definitions (base R `getParseData`):** top-level `name <- function` and `name = function`; `setClass`,
  `setGeneric`, `setMethod`, `setRefClass`; `R6Class("X", ...)` assigned to a name.
- **Usages:** `SYMBOL_FUNCTION_CALL` and `SYMBOL` tokens; `pkg::fn` via `NS_GET`. Ignore names inside formulas
  and NSE contexts (`aes()`, `dplyr` verbs) for symbol edges only if they shadow repo names; flag them as
  approximate.
- **Tests:** `tests/testthat/`, `test-*.R`.
- **Pull-in:** not meaningful (R loads the whole package). Report "n/a" and use the namespace-level fan-in instead.
- **Fallback when `Rscript` is missing:** regex for `^\s*([.\w]+)\s*(<-|=)\s*function` and call tokens
  `\b([.\w]+)\s*\(`. Set `approximate`.

#### WDL (`wdl.py`): later phase

- **Files:** `.wdl`. They are often stored as resources inside other projects (for example
  `src/main/resources/workflows/`).
- **Import edges:** `import "path.wdl" as alias`, resolved relative to the importing file. http(s) imports count
  as external.
- **Definitions:** `workflow X`, `task X`, `struct X`.
- **Usages:** `call alias.task [as name]` and `call task` (a local task). Struct type references. Symbol edge
  weight = number of calls.
- **Components:** the directory. Workflows are "entry points" and task libraries are "leaves", which gives a
  natural layering.
- **Extra metrics:** tasks never called (dead tasks); tasks called from 3 or more workflows (shared hubs);
  workflows with call depth above 3 (sub-workflow chains).
- **Tests:** files under `test*` directories, or names ending `_test.wdl`/`Test.wdl`.
- **Pull-in:** the transitive import closure (files that must be shipped with the workflow).
- **Cross-language:** see §6 (command blocks invoking scripts; Kotlin loading WDL resources).
- **Optional:** if `miniwdl` happens to be installed, `miniwdl check` can validate imports, but it must never be
  required.

#### Kotlin (`kotlin.py`): later phase

- **Files:** `.kt`. `.kts` files are build scripts and count as config, not as nodes.
- **Module map:** `package a.b.c` declarations map fully qualified names to files. Directory layout is a hint
  only, because Kotlin doesn't require directories to match packages.
- **Import edges:** `import a.b.C` resolves to the file declaring top-level `C` in package `a.b`.
  `import a.b.*` targets all files in package `a.b`. Aliases use `import x as y`. **Same-package references
  need no import**, so for symbol usage every file in the same package is a candidate definer. This is the
  biggest source of hidden edges in Kotlin.
- **Definitions:** top-level `class`/`interface`/`object`/`enum class`/`data class`/`sealed class`/
  `annotation class`, `fun` (including extension functions `fun Foo.bar(`, recorded as `bar` with receiver
  `Foo`), `val`/`var`, `typealias`. Exclude members by brace-depth scanning, as in C++.
- **Usages:** identifiers after stripping comments, strings (`"..."` and `"""..."""`, but keep `${...}`
  template contents) and `import`/`package` lines.
- **Inheritance:** `class X(...) : Base(...), Iface`.
- **Gradle:** parse `settings.gradle(.kts)` `include(":a:b")` and each module's
  `dependencies { implementation(project(":x")) }` into **component** edges. These give the intended layering
  for free (§7.3).
- **Generated code:** imports of packages with no source in the repo (for example jOOQ
  `com.example.database.tables`) are `generated` external nodes. Show them grouped; never count them as
  "unresolved".
- **Tests:** `src/test/`, `src/testFixtures/`, `src/integrationTest/`.
- **Pull-in:** the transitive import closure of the file, which approximates compile cost.
- **Spring wiring:** constructor-injected types are ordinary usages, so they are captured. `@Autowired` field
  types need no special handling.

### 5.2 Shared extractor rules

- Only `git ls-files` within the scope. Skip vendored (`third_party/`, `vendor/`, `extern/`, `node_modules/`)
  and generated code (`build/`, `generated/`, `*_pb2.py`, `RcppExports.*`); mark them with `role`, don't drop
  them silently.
- Never import or execute the analysed code. Python uses `ast.parse` on the file text only.
- Each extractor must report `errors[]` (files it couldn't parse) and keep going.

### 5.3 Optional config: `.archgraph.json` at the repo root, or `--config`

```jsonc
{
  "components": [   // ordered top (entry points) to bottom (foundations); first matching glob wins
    {"name": "entry", "globs": ["*/src/cli/**", "**/bindings.cpp", "rpkg/**"]},
    {"name": "domain", "globs": ["**/include/acme_domain/**"]},
    {"name": "io", "globs": ["**/include/acme/io/**"]},
    {"name": "core", "globs": ["**/include/acme/**"]},
    {"name": "codecs", "globs": ["codec_a/**", "codec_b/**"]}
  ],
  "allowed": [["domain", "codecs"]],   // extra allowed edges beyond strict top-to-bottom
  "include_dirs": ["libacme/src/acme/include"],
  "ignore": ["**/docker/**"],
  "fix_regex": null, "since": null
}
```

Without a config, the analysis infers everything (§7.3). The agent may offer to write a config after the first
run, but never writes into the repo without asking.

## 6. Cross-language edges (`crosslang.py`)

These are what make a mixed repo one graph instead of several. Each rule emits `type: "crosslang"` with `via`
and evidence:

| Via | Detect | Edge |
|---|---|---|
| `pybind11` | C++ `PYBIND11_MODULE(name, m)`, plus Python `import pkg.name` / `from pkg import name` where the build maps `name` to that TU (CMake `pybind11_add_module(name ...)`) | Python file → the C++ TU |
| `rcpp` | R `.Call(\`_pkg_fn\`...)` or `.Call(_pkg_fn` → `RcppExports.cpp` symbol → the `// [[Rcpp::export]]` definer | R file → C++ file |
| `cpython-ext` | `setup.py`/`pyproject` `Extension(sources=[...])` | Python package → C/C++ sources |
| `wdl-command` | WDL `command <<< ... >>>` / `command { ... }` containing `python3? <path>.py`, `Rscript <path>.R` or a binary that matches a repo script name | WDL task → script file (only if it resolves to a tracked file) |
| `kotlin-resource` | Kotlin string literals ending `.wdl` (or other in-repo resource paths) that resolve under `src/main/resources/` | Kotlin file → WDL file |
| `subprocess` (optional) | Python `subprocess.*([... "x.R"/"x.py" ...])`, R `system2("python", ...)` | caller → script |

Cross-language edges are drawn with their own legend entry, and they count in blast radius.

## 7. Analysis (`analyze`)

### 7.1 Graph algorithms: stdlib only (`graphalgo.py`)

Implement these with unit tests against hand-computed answers. If networkx happens to be importable in the
**test** environment, add cross-check tests that are skipped when it's absent.

| Algorithm | Notes |
|---|---|
| Tarjan SCC (iterative; Python recursion limits bite at around 1000 nodes) | Cycles. Condensation graph for everything that needs a DAG. |
| Ancestors/descendants (BFS) | Blast radius and pull-in. For large graphs, compute them on the condensation graph. |
| Longest path on the condensation DAG | Depth and longest chain. Report the actual chain. |
| Transitive reduction (on the DAG) | Redundant edges. Skip above 3000 nodes. |
| Brandes betweenness (unweighted, directed) | Use exact computation up to 2000 nodes; above that, sample `k = 500` sources with a fixed seed and say "approximate". |
| PageRank (power iteration, damping 0.85, dangling-mass redistribution, weighted) | Run on the **reversed** graph, so importance flows to depended-upon nodes. |
| k-core (undirected, Batagelj–Zaversnik) | Dense core. |
| Articulation points (iterative Tarjan, undirected) | Single points of failure. |
| Louvain (one-level modularity optimisation plus aggregation; fixed seed and fixed node order) | Communities. Also compute **modularity of the component partition**, so you can compare natural clusters with the directory/layer structure. |
| Weakly connected components | Islands. |

### 7.2 Metrics (`metrics.py`)

**Per node:**
- `loc`
- `fan_in` / `fan_out` (import edges)
- `sym_in` / `sym_out` (symbol edges)
- `blast` = number of transitive dependents (prod only)
- `pull_in` = number of transitive dependencies, and `pull_in_loc`
- `betweenness`, `pagerank` (both graphs), `k_core`, `articulation`
- `commits`, `fixes`, `fix_ratio`, `recent`, `authors`
- `direct_tests` = test files with an edge to it; `test_reach` = test files with it in their closure

**Per component (Martin):**
- `Ca`/`Ce` counted as edges crossing the boundary
- `I = Ce/(Ca+Ce)`
- `A` = abstract units / units. Per language: C++ = has a pure virtual `= 0`; Python = `ABC`/`Protocol`/
  `abstractmethod`; Kotlin = `interface`/`abstract class`/`sealed`; R = `setGeneric`/`setVirtualClass`;
  WDL = n/a.
- `D = |A + I − 1|`

Note in the report that header-only templates (C++) and duck typing (Python/R) make `A` understate abstraction.

**Global:** files, LOC, edges per type, density, SCC count and members, longest chain, redundant-edge share,
unused-import count, modularity (Louvain vs components), max k-core.

**Composite scores** (percentile-ranked inputs; weights stored in `analysis.json`):
- `risk = impact × likelihood × exposure`
  - `impact = 0.5·pct(blast) + 0.25·pct(pagerank_sym) + 0.25·pct(betweenness)`
  - `likelihood = 0.4·pct(commits) + 0.35·pct(fixes) + 0.25·pct(loc)`
  - `exposure = 1.0` with no direct tests, `0.8` with 1–2, `0.6` otherwise
- `god = mean(pct(loc), pct(sym_out), pct(fan_out), pct(blast), pct(pagerank_sym))`

**Node classes** (used in the report and the visualisation):

| Class | Rule | Meaning |
|---|---|---|
| Foundational hub | blast in the top 10% and fan_out ≤ 2 | Fine if stable; flag it if `fix_ratio` is above the repo average or commits are in the top 20% ("unstable hub") |
| God node | god in the top 10% **and** sym_out in the top 10% **and** loc in the top 20% | Design smell |
| Integration node | blast = 0 and pull_in in the top 10% (entry points, bindings) | Expected, but tell the user if it's also the churn leader |
| Bottleneck | betweenness in the top 3, or an articulation point inside a library component | — |

### 7.3 Layers (`layers.py`)

1. **Assign components:** use the config globs if present. Otherwise use the per-language default:
   - C++: the first directory under an `include/` root (for example `acme`, `acme_domain`), else the
     top two path segments;
   - Python: the top-level package plus first subpackage;
   - R: the package name;
   - Kotlin: the Gradle module, then the package prefix that is shared by fewer than 50% of files;
   - WDL: the directory.

   Entry points (CLIs, bindings, `main`, files with zero dependents and high pull-in) are grouped into an
   `entry` band. Tests are a separate band and excluded from layering.
2. **Infer the ordering** if it isn't configured: build the component graph with edge weights = number of file
   edges. Repeatedly break 2-cycles and larger cycles by dropping the **minority direction** (the lighter
   weight), then topologically sort. The dropped edges are the **inferred layer violations**. Only report a
   violation when the majority direction is at least 3× the minority, or when a config declares the ordering;
   otherwise report "mutual dependency between components X and Y".
3. **Violations** = edges from a lower component to a higher one. Each needs symbol evidence: an import edge
   with no symbol use is reported as an *unused* include/import that also crosses layers, not as a violation.

### 7.4 History (`history.py`)

- Per file, run `git log --follow --no-merges --format=%H|%ae|%ad|%s --date=short -- <file>`. **`--follow` is
  mandatory** (§12, lesson 1). Use `ThreadPoolExecutor(8)` to parallelise. Cap at 3000 files; above that, use
  one `git log --name-status -M` pass and build a rename map instead.
- Count fix commits by subject regex (configurable).
- Count recent commits since `today − 2 years`.
- Authors = distinct emails.
- Co-change: pairs within commits that touch 2–15 in-scope prod files, with support ≥ 3. Tag each pair `import`,
  `symbol` or `none` (structural link either way). `none` pairs are **hidden coupling**.

### 7.5 Scale (`aggregate.py`)

- **Up to 400 nodes:** file-level visualisation.
- **400–3000 nodes:** compute metrics at file level, but the visualisation starts **collapsed to directories**
  (node = directory, size = LOC, edge weight = number of file edges), and clicking a directory expands it. The
  JSON keeps both levels.
- **Above 3000 nodes:** the same, plus sampled betweenness and no transitive reduction. Tell the user which
  approximations were used.
- The scale test is a synthetic 3,000-file repo (§13.3).

## 8. Findings (`findings.py` + `findings.md`)

Scripts emit **candidate** findings. The agent verifies each one it reports (§11, step 6). Each candidate has
`{id, type, severity_hint, nodes, edges, metrics, evidence[], verify: "<recipe>"}`.

| Type | Detection | Verification recipe for the agent |
|---|---|---|
| `cycle` | SCC with more than 1 node on import edges (excluding type-only) | Read both ends; say whether any edge is unused (an easy break) |
| `layer-violation` | §7.3, with symbol evidence | Open the src file at the evidence lines; confirm the used names really come from the higher layer |
| `unused-import` | import edge with no symbol use to dst **or anything in dst's closure** | Grep the src file for every name dst defines; macros/constants/enumerators/re-exports produce false positives. Only report clusters of 3 or more, or ones that cause a cycle or violation. |
| `transitive-reliance` | symbol edge without an import edge where dst is in the closure | Report as fragility, not a bug |
| `missing-import` | symbol edge with dst **not** in the closure | **High false-positive rate** (overloads, locals, same-package Kotlin). Report only after reading the code; otherwise drop it. |
| `god-node`, `unstable-hub`, `bottleneck`, `integration-hotspot` | §7.2 classes | Read the file; describe what it orchestrates in one sentence |
| `high-risk` | top 10 by risk | State the risk drivers from the metrics |
| `hidden-coupling` | co-change pairs tagged `none` with support ≥ 5 | Diff two co-changing commits to name the duplicated concern |
| `duplicate-definition` | the same macro/function/constant defined in 2 or more prod files | Compare the bodies (identical copies vs divergent); check for `#undef`/redefine-after-include ordering |
| `deep-chain` | longest chain ≥ 8 | Name the middle "spine" nodes |
| `island` | weakly connected component of 3 or more prod nodes with no edges to the rest | Possibly dead or separate code |
| WDL `dead-task`, Python `dynamic-import`, Kotlin `generated-dep` | language-specific | — |

## 9. Visualisation (`viz/`)

Start from the one-off visualisation template. It already passes the `dataviz` checks. Keep its tokens, layout
and interactions. Generalise as follows:

- **Bands** = ordered components from §7.3 (entry at the top, foundations at the bottom), plus a collapsible
  test band hidden by default. Band labels show the component name, language mix, file count and LOC.
- **Nodes:** size = LOC (sqrt scale), fill = selected metric on the **sequential blue ramp** (6 bins from
  configurable thresholds, computed as nice quantiles of non-zero values; zero = hollow). Language is shown by
  **shape** (circle C/C++, rounded square Python, diamond R, triangle WDL, hexagon Kotlin), never by colour.
  The legend lists the shapes present.
- **Ordering within a band:** barycentre iterations (12 rounds), with 2 staggered rows when a band has more than
  30 nodes. Keep that from the reference.
- **Edges:**

  | Edge kind | Style | When shown |
  |---|---|---|
  | Problems (violations, cycles) | `--critical`: dashed for violations, solid 2.5 px for cycles, with ⛔ icon labels in the legend | Shown by default |
  | Unused imports | dotted `--text-secondary` | Toggle |
  | All edges | faint `--axis` | Toggle |
  | Longest chain | `--text-primary` | Toggle |
  | Cross-language | `--text-primary`, dash-dot | Toggle |

  On hover, "depends on" is `--series-2` (orange) and "depended on by" is `--series-3` (aqua).
  **Don't use violet with blue:** the validator failed that pair in both themes (§12, lesson 9).
- **Controls:**
  - colour-by: Blast radius / Fix commits / Commits / Pull-in / Risk;
  - edges: Import / Symbol;
  - toggles;
  - search;
  - `#pin=<id>` deep link;
  - a directory collapse/expand control in aggregated mode.
- **Secondary charts:**
  - the failure-concentration scatter: x = blast, y = fix commits, size = LOC; highlight one named group in
    `--series-1`, with everything else muted; labels go on the highlighted group first, with a fallback pass that
    may cover dots but never other labels;
  - hidden-coupling bars;
  - **component matrix** (new): heatmap of edge counts between components, with the cells for violation
    direction outlined in `--critical`;
  - a sortable table with every metric (the accessibility view).
- **Build:** `build.py` inlines `graph.json` + `analysis.json` (compacted; escape `</`) into the template, and
  writes `{OUT}/viz/dependency-network.html`.
- **Render check (mandatory):** headless Chrome screenshots in dark and light themes, plus one pinned state:

  ```bash
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --disable-gpu --hide-scrollbars \
    --window-size=1300,2900 --screenshot=out.png "file://...html#pin=<id>"
  ```

  For the light theme, render a temp copy with `<html data-theme="light">`. Find Chrome with
  `command -v google-chrome chromium` or the macOS app path. The agent must look at the screenshots for label
  collisions and overflow. If no Chrome is found, say so in the report.

## 10. Report (`report-template.md`)

`{OUT}/report.md` has this structure:

1. **Method** (graphs, counts, caveats)
2. **At a glance** (global table, plus a paragraph comparing Louvain and component modularity)
3. **Dependency structure:** layer matrix, Martin table, verified violations, cycles, depth chain
4. **God nodes:** foundational hubs vs god nodes, kept in separate tables
5. **Bottlenecks:** betweenness, articulation points, pull-in or compile cost
6. **High-risk failure points:** top 10 with drivers, plus the pattern sentence ("the risk concentrates in …")
7. **Hidden coupling:** co-change without links, transitive reliance, duplicate definitions, unused imports
8. **Recommendations** ordered by value/effort, each tied to finding ids

Rules:
- Every number comes from `analysis.json`.
- Every finding states how it was verified.
- Approximations are named: regex extraction, sampled betweenness, R fallback.
- Nothing is reported that the agent didn't verify; dropped candidates are counted in a footnote.

## 11. Workflow (`workflow.md`), followed by the agent

1. **Scope:** AskUserQuestion (whole repo / directories / files), as in `design-audit`. Check the paths with
   `git ls-files`.
2. **Detect languages:** count files per supported extension. List the unsupported ones for the report. If both
   WDL and Kotlin are absent, don't mention them.
3. **Output dir:** `OUT=$(bash <skills>/ousterhout-core/scripts/output_dir.sh graph-<slug>)`.
4. **Run the pipeline:**
   `PYTHONPATH=<skill>/scripts python3 -m archgraph all --paths ... --out "$OUT"`. This writes `graph.json`,
   `analysis.json` and `metrics.txt` (the human-readable dump, as in the reference). Fail loudly on extractor
   errors above 5% of files.
5. **Sanity-check the extraction** before analysing:
   - print node and edge counts per language;
   - check that the top 5 hubs make sense;
   - check that the share of unresolved internal-looking imports is below 5%.

   If the checks fail, fix the configuration (include dirs, package roots) and re-run. Mention any re-runs in the
   report.
6. **Verify candidates:** for each candidate the report will use (at most about 30), follow its `verify` recipe
   by reading the source. Mark each one `confirmed`, `false-positive` or `uncertain`. For repos with more than
   1000 files, the agent *may* split verification across at most 3 subagents by finding type, giving each the
   candidate JSON and the recipe; it must not delegate interpretation.
7. **Visualise:** invoke `dataviz`, run `viz/build.py`, then do the render check from §9.
8. **Write the report** (§10).
9. **Reply** with:
   - the report and HTML paths;
   - 3 sentences on the architecture;
   - the top 3 risks;
   - the top 3 recommendations;
   - the approximations used;
   - the unsupported languages that were skipped.

`SKILL.md` frontmatter:

```yaml
name: architecture-graph
description: Graph-theory and network analysis of a codebase's architecture (C/C++, Python, R; WDL and Kotlin when present).
  Builds include/import, symbol-use, inheritance and cross-language dependency graphs, adds git history, and reports
  complexity, layering and layer violations, cycles, hubs and god nodes, bottlenecks (betweenness, articulation points),
  blast radius, hidden co-change coupling, unused imports and high-risk failure points, with an interactive HTML
  dependency network. Use when the user asks to analyse dependency structure, architecture complexity, coupling,
  bottlenecks or risk across a repo or directory. For Ousterhout design audits use design-audit; for PRs use design-review-*.
  Writes CODE-REVIEW/graph-<scope>/.
argument-hint: "[path ...]"
```

## 12. Lessons learned from the one-off analysis (they set the requirements above)

1. **Renames hide history.** Plain `git log --name-only` gave a central header 2 commits; `--follow` gave 56.
   The tree had been moved three times. Without `--follow`, all churn and risk numbers are wrong.
2. **Treating member functions as free functions** (`process`, `write`, `num_rows`) created fake library → binding
   and library → CLI dependencies and a fake 31-node cycle. That led to the requirement for scope-aware definitions.
3. **`#include <…/Converter.h>` counted as a usage** of `Converter`. Strip import lines
   before counting usages (in every language: `import`, `package`, `library()` lines).
4. **The qualified-name tokenising bug:** the regex matched from the whitespace before `ns::Helpers`,
   so it saw `ns` and never saw `Helpers`. Tokenise identifiers first, then look backwards for
   `.`, `->` or `ns::`.
5. **Ambiguous symbols:** some macros are each defined in 2 headers behind `#ifndef`. Dropping ambiguous
   names lost real edges, so resolve them through the user's include closure (direct include first).
6. **Missed definition forms** (constants, enumerators, macros, functions whose return type contains `::`)
   inflated "unused includes" about threefold. Extractor tests need a fixture for each form.
7. **"Missing include" candidates were all false positives** (overloads, a local variable shadowing a repo
   name). Hence that type's verify-before-report rule.
8. **Real findings looked implausible at first** (a pure-data header with many unused includes causing the only
   cycle). Verification exists to confirm the true ones as well as to reject the false ones.
9. **Palette:** the violet/blue pair failed the CVD and normal-vision floors in both themes. The first three
   categorical slots (blue, orange, aqua) pass all-pairs. Orange is below 3:1 on white, so tooltips and the table
   view carry the information.
10. **Scatter labels:** greedy placement starved the most important label (it overlapped a neighbour's).
    Place the highlighted group's labels first, then use the fallback pass.
11. **A global `svg { width: 100% }` rule** blew up the inline legend icons. Scope the sizing rule to the chart
    SVGs.
12. **Hard-coded layer orders don't generalise.** §7.3's inference replaces the one-off analyzer's manual
    `ORDER` dict.

## 13. Testing and acceptance

### 13.1 Unit fixtures (`tests/fixtures/*-mini`)

Write each fixture with known answers in `expected.json`. Include at least:

- **cpp-mini:**
  - a 2-file include cycle;
  - an upward include with symbol use (a violation);
  - an include with no symbol use (unused);
  - a macro defined twice under `#ifndef`;
  - a constant, an enumerator, and a function returning `std::shared_ptr<T>`;
  - a member function named like a free function elsewhere (it must not create an edge);
  - an out-of-class `Foo::bar()` definition;
  - a qualified `ns::Type` use;
  - a raw string containing `#include`.
- **python-mini:**
  - src layout with relative imports;
  - an `__init__` re-export;
  - a `TYPE_CHECKING` import (no cycle);
  - a lazy import;
  - `import x as y` attribute usage;
  - a star import;
  - an `importlib` string import (reported as dynamic);
  - a test dir.
- **r-mini:**
  - a package with `DESCRIPTION`/`NAMESPACE`;
  - a cross-file function use with no import;
  - S4 `setGeneric`/`setMethod`;
  - R6;
  - a `pkg::fn` call;
  - a script that uses `source()`;
  - testthat tests;
  - the run without `Rscript` (fallback path, `approximate = true`).
- **wdl-mini:**
  - a workflow importing 2 task files with aliases;
  - an unused task;
  - a struct;
  - a command calling `python3 scripts/x.py` (a crosslang edge).
- **kotlin-mini:**
  - 2 Gradle modules with `project(":core")`;
  - same-package usage without an import;
  - a star import;
  - an alias import;
  - an extension function;
  - a generated-package import;
  - a `"x.wdl"` resource string;
  - `src/test`.
- **mixed-mini:** a pybind11 module + a Python wrapper, and an Rcpp export + an R `.Call`.
- **graphalgo:** small graphs with hand-computed SCCs, betweenness, PageRank (sums to 1, matches the power-
  iteration closed form on a 3-cycle), articulation points, k-core, longest path, and the Louvain result on two
  cliques joined by a bridge.

### 13.2 Real-repo checks (local only)

Before a phase is done, run the pipeline on at least one real multi-language repo and sanity-check the
counts, cycles, layers, churn and findings by hand. Real-repo expectations are not committed.

### 13.3 Scale and smoke test

A synthetic 3,000-file repo, plus a large real repo (Kotlin, Python and WDL) when one is available. Acceptance:

- a whole-repo run finishes in under 5 minutes on a laptop;
- unresolved internal imports stay below 5%;
- generated imports are grouped;
- the HTML opens in aggregated mode and stays responsive;
- the WDL `import ... as` / `call alias.task` edges resolve;
- at least one `kotlin-resource` edge to a `.wdl` file is found.

## 14. Implementation phases

Each phase ends with its tests green and a short note appended to this file under "Progress".

| Phase | Deliverable | Exit criterion |
|---|---|---|
| 0 | Package skeleton, `model.py`, CLI stubs, `graphalgo.py` with tests | graphalgo tests pass; networkx cross-checks pass when it's available |
| 1 | C++ extractor with the §12 fixes; `cpp-mini` | cpp-mini passes; §13.2 extraction checks are sane |
| 2 | `history.py`, `metrics.py`, `layers.py`, `findings.py`, `metrics.txt` writer | §13.2 checks are sane, including inferred layers |
| 3 | Generalised viz (bands from components, shapes, component matrix, build + render check) | real-repo HTML reviewed; screenshots in both themes |
| 4 | `SKILL.md`, `workflow.md`, `findings.md`, `report-template.md`, `languages/cpp.md`; rsync | A fresh session runs `/architecture-graph` on a real repo end-to-end and writes a verified report |
| 5 | Python extractor + `languages/python.md` | python-mini passes; a mixed real-repo run is sane |
| 6 | R extractor (`r_extract.R` + fallback) + `languages/r.md` | r-mini passes both with and without Rscript |
| 7 | `crosslang.py` (pybind11, Rcpp, cpython-ext) | mixed-mini passes; real-repo crosslang edges appear |
| 8 | `aggregate.py` + viz collapse/expand | 3k-node synthetic graph renders responsively |
| 9 | WDL extractor + `wdl-command` crosslang | wdl-mini passes; §13.3 WDL checks pass |
| 10 | Kotlin extractor + Gradle components + `kotlin-resource` | kotlin-mini passes; §13.3 fully passes |
| 11 (optional) | `design-audit` integration hook (§2) | `design-audit` T3 agents cite graph metrics when present |

Phases 0–4 give a usable C++ skill. Stop and get user feedback there before continuing.

## 15. Decisions already made, and what's left open

**Decided:**
- **stdlib only, Python 3.9.** This matches the existing core and the "no installs" rule. networkx is used only
  for optional test cross-checks.
- **Regex/scope-aware extraction rather than compiler front-ends** for C++ and Kotlin. Using libclang or the
  Kotlin compiler would mean installs and builds. The verification step compensates for the lower precision.
- **File-level nodes**, aggregated to directories for display only.
- **A separate skill**, not a mode of `design-audit`. The questions it answers differ, and its cost profile is
  different: deterministic and cheap, with no reviewer-agent fan-out.

**Decided at the phase-4 checkpoint (2026-12-23, the user accepted the recommendations):**
- **Use `compile_commands.json` when present: yes.** Already implemented; it comes after the file's
  directory and config `include_dirs` in the §5.1 resolution order.
- **Offer to write `.archgraph.json` into the repo after the first run: yes, with confirmation.**
  `workflow.md` step 9 shows the proposed content and writes it only if the user agrees.
- **User-configurable risk weights: no, not until someone asks.** They stay in `metrics.PARAMS` and
  are recorded in `analysis.json` `params`.

## Progress

**2026-12-23: phases 0–4** (in `1_planning_and_analysis/skills/architecture-graph/`, next to
`ousterhout-core`, so `../ousterhout-core/scripts/output_dir.sh` resolves).

- **Phase 0.** `model.py`, `scan.py`, `config.py`, CLI (`extract | history | analyze | viz | all`),
  `graphalgo.py` (iterative Tarjan + condensation with bitset reachability, longest chain, transitive
  reduction, Brandes, PageRank, k-core, articulation points, Louvain + modularity, WCC). Unit tests
  against hand-computed answers; networkx cross-checks (betweenness, PageRank, SCC, k-core,
  articulation) pass via `uv run --no-project --python 3.9 --with networkx --with numpy --with scipy
  python -m unittest test_graphalgo` (run from `tests/`); they skip without networkx.
- **Phase 1.** `extract/cpp.py` with include discovery from CMake / compile_commands / `include/`
  dirs. `cpp-mini` covers every §13.1 case. Extra fix beyond §12: declaration sites (`Type name(`)
  are not usages; without it a member `void execute()` created a fake upward edge to a free
  `execute()` elsewhere.
- **Phase 2.** `history.py`, `layers.py`, `metrics.py`, `findings.py`, `analyze.py` (`metrics.txt`).
  Decisions: generated files (`RcppExports.cpp`) are analysed alongside prod. LOC counts `#include`
  lines. Entry band = marker components (main/pybind/Rcpp) plus components whose dependents all
  belong to one entry group; same-height components are ordered by size; small same-height
  neighbours share a band. Unstable-hub via fix ratio needs ≥ 10 commits and ≥ 3 fixes.
- **Phase 3.** `viz/template.html` + `viz/build.py`: bands from layers, language shapes, collapsible
  test band, cross-language toggle, labels on pin, component matrix with violation outlines,
  data-driven scatter axes and highlight group (`--highlight`, `--highlight-name`). Render-checked in
  headless Chrome (dark, light, pinned).
- **Phase 4.** `SKILL.md`, `workflow.md`, `findings.md`, `report-template.md`, `languages/cpp.md`;
  `ousterhout-core/README.md` rsync list updated.
- **Decided at the phase-4 checkpoint:** see §15.
- **Fixes from end-to-end runs:**
  - **History stops at copies.** `git log --follow` follows copies too, so copied files inherited
    their source's history and produced fake co-change pairs. `history.copied_from` records the
    source. This overrides §7.4.
  - **Fix regex** is whole-word and skips "fixed-size"; `fix_exclude_regex` (`--fix-exclude-regex`,
    config key) moves build/warning/compile/format/typo/spelling/lint/CI/docs fixes to
    `fixes_excluded`.
  - **Tests:** `direct_tests` needs an include *and* a symbol use (compile-every-header tests no longer
    count); `direct_tests_include` keeps the raw count. Exposure uses the former.
  - **Re-exports:** unused imports carry `reexport_for` (dependents that reach something only through
    that include); recipes say "add direct includes first".
  - **Co-change links:** `transitive` and `shared-dependency` (the pair shares a direct dependency that
    changed in ≥ half of their shared commits) are not hidden coupling. `history.commit_sets` stores
    commit-level membership of the 2–15-file commits, so every `hidden-coupling` finding lists all
    its shared commits.
  - **Extractor:** `typedef` defines aliases; template parameters aren't bases; bases qualified by a
    non-repo namespace are external; brace-initialised namespace-scope constants are defs; a
    `local_names` hook keeps locals and enumerators from linking to owners outside the include
    closure; files directly in a non-`include/` dir keep their full path as label.
  - **Reporting and docs:** `approximations` always names the extraction method; the viz tile
    separates violations from upward unused imports; `config.md` documents `.archgraph.json`; the
    workflow's verification selection is an always-verify set plus sampling.

**2026-12-23: phases 5–11.**
- **Phase 5 (Python)** `extract/python.py`: `ast` with a regex fallback for syntax the 3.9 parser
  rejects (errors marked `recovered`, not counted towards the 5% limit; run marked approximate).
  Roots come from pyproject/setup.cfg/setup.py and src layout. Import attrs `type_only` (out of
  cycles, blast and pull-in) and `lazy` (out of pull-in only). Extractor hooks
  `resolved_symbols()`/`resolved_inherits()` replace global name matching (also used by R, WDL,
  Kotlin). Re-exports are followed, so an `__init__` is a `facade`. Duplicates count only identical
  AST-hash bodies. New findings: `dynamic-import`, `facade`. **Decision: weak entry markers**
  (`main-guard`, `dunder-main`, `console-script`, R `rscript`, Kotlin `controller`): a component is
  an entry only if ≥50% of its files carry one.
- **Phase 6 (R)** `extract/r_extract.R` (base R `getParseData` via `Rscript --vanilla`) and a
  Python tokenizer fallback that gives the same tokens apart from operator names. Resolution order:
  own defs, then the package's collation order, then the `source()` closure, then imported packages.
  **Decision: one dependency graph for impact (`dep_all`)** = import + crosslang + same-language
  symbol edges into files that share a namespace (R package, `kt:<package>`). Same-namespace symbol
  edges are never missing imports.
- **Phase 7 (crosslang)** pybind11/nanobind, `cpython-ext`, Rcpp `.Call` → `[[Rcpp::export]]` and
  `loadModule` → `RCPP_MODULE`; nearest-path disambiguation for repeated module names.
  **Decision:** crosslang edges count for cycles, layering and blast radius but never for
  unused-import or upward-include checks (`xl_only`). Python components that share a name with C++
  get a ` [python]` suffix (configured names are kept).
- **Phase 8 (aggregation)** `aggregate.py`: above 400 analysed files the viz opens with directory
  groups (within component and band; deepest depth with ≤160 units); click or `#pin=` expands, and
  "Group by directory" toggles all. Metrics stay per file. **Decision: display bands:** large graphs
  merge consecutive inferred layers into ≤14 display bands of similar size. `--aggregate
  {auto,on,off}`. Tests include a synthetic 3,000-file repo with a headless-Chrome DOM check.
- **Phase 9 (WDL)** `extract/wdl.py`: imports with aliases, `call alias.x`, struct uses, and
  command-block scripts as `wdl-command` crosslang edges. Findings `dead-task`, `shared-task`,
  `deep-workflow`. Entry = workflow file not imported by production WDL.
- **Phase 10 (Kotlin)** `extract/kotlin.py`: lexer (nested comments, templates), depth-0
  declarations, package-aware resolution (import/alias, then same package, then star). Gradle
  modules are components. Generated code becomes `generated:<prefix>`, not unresolved. Findings
  `undeclared-module-dependency` and `generated-dep`. String literals naming .wdl/.py/.R/.sh become
  `kotlin-resource` crosslang edges.
- **Phase 11 (design-audit hook).** `ousterhout-core/workflow-audit.md` step 5 looks for the newest
  `CODE-REVIEW/graph-*/analysis.json` covering the scope; T3 prompts get `{GRAPH_INPUT}`, and
  `tiers/t3-system.md` maps finding types to T3 red flags.
- Left open: `layers.assign`'s configured-order branch overwrites `infer_order`'s `dropped` (dead
  code, harmless).
