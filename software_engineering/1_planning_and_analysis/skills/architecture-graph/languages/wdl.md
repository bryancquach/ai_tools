# WDL

Extractor: `scripts/archgraph/extract/wdl.py`. A regex and brace scanner over the file text
(comments stripped). Exact for imports and calls; `miniwdl` is not used and nothing is run.

## What the graphs mean
| Edge | Meaning |
|---|---|
| import | `import "x.wdl" [as alias]`, resolved relative to the importing file (http(s) imports are external) |
| symbol | `call alias.task` (or `call alias.workflow`) into the imported file, plus uses of structs it declares; weight = calls and type uses |
| crosslang `wdl-command` | a command block runs a tracked script: `python[3] x.py`, `python -m pkg.mod`, `Rscript x.R`, `bash x.sh`, or a direct `./dir/x.py` |

The default alias is the imported file's basename without `.wdl`, as in WDL itself. `call name`
with no alias is a local call and makes no edge. Command-block paths are usually container
paths (`/app/scripts/x.py`), so they are matched to tracked files by path suffix: the longest
trailing run of components that names exactly one file wins, and a bare basename matches only
if it is unique in the repo. `python -m` goes through the Python module map.

**Definitions:** `workflow`, `task` and `struct` blocks (`node.defs`, with line spans).

**Roles:** `test` for files under `test/`/`tests/` or named `*_test.wdl`, `*Test.wdl`,
`*_tests.wdl`. Tests' calls don't count as callers when finding dead or shared tasks.

**Entry markers:** a file that defines a `workflow` and is not imported by any production WDL
(`wdl-workflow`). Components that only hold task libraries never join the entry band.

**Labels and components:** a path is shortened to the part after `/resources/` (WDL often lives
in a Kotlin/Java resource tree), and the component is that shortened directory.

## Findings specific to WDL
Counts are in `graph.json` `meta.lang_meta.wdl` (`workflows`, `tasks`, `calls`).
- `dead-task`: a task in a production file that no production workflow calls. It may still be
  run directly by an engine or service (look for its name in Kotlin/Python strings).
- `shared-task`: a task called by three or more workflows. Its blast radius is the set of
  workflows, so input/output changes need care.
- `deep-workflow`: sub-workflow nesting deeper than three levels.

## Known pitfalls (check these when verifying)
- **Dynamic imports** (paths built at submission time, zipped dependency bundles) are not modelled;
  an import that resolves nowhere is listed under unresolved.
- **Inline scripts** (a heredoc of Python inside `command`) make no cross-language edge; only
  invoked files do.
- **Docker images** are not followed: a script baked into an image from another repo is unresolved.
- Struct uses are found in declarations (`Foo x`, `Array[Foo]`); member access through untyped
  `Object` values is not.

## Verification hints
- Callers of a task: `grep -rn 'call [A-Za-z_]*\.\?<task>\b' --include=*.wdl <scope>`.
- Who imports a file: `grep -rn 'import ".*<basename>.wdl"' --include=*.wdl <scope>`.
- Before calling a task dead, grep the non-WDL code for its name and for its file name.
