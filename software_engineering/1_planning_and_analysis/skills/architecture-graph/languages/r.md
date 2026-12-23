# R

Extractor: `scripts/archgraph/extract/r.py` + `r_extract.R`. Tokens come from base R's own parser
(`Rscript --vanilla r_extract.R`: `parse()` + `getParseData()`; parsing never evaluates code).
Without `Rscript` (or with `ARCHGRAPH_RSCRIPT=none`) a Python tokenizer emits the same token types
and the run is marked approximate. On the `r-mini` fixture the two token streams
are identical apart from operator names, so the fallback mostly loses robustness on unusual syntax.

## What the graphs mean
| Edge | Meaning |
|---|---|
| import | `source("x.R")` / `sys.source()` with a literal path that resolves to a tracked file in scope |
| symbol | A uses a name that resolves (see below) to a top-level definition in B |
| inherit | `setClass(contains = "B")`, `setRefClass(contains =)` or `R6Class(inherit = B)` |

**Packages** (a directory with `DESCRIPTION`): files under `R/` share **one namespace** and never
import each other, so there are no import edges between them. Their dependencies are symbol edges
only. These files carry `flags.shared_namespace`; their `blast` (`blast_basis: "symbol"`),
`direct_tests` and `test_reach` are computed on the symbol graph, and `pull_in` is not meaningful
(R loads the whole package), so it is 0. Use `sym_in` and `blast` for impact.

**Name resolution** (per file, in order; no global name matching):
1. the file's own top-level definitions (then the name isn't a cross-file use);
2. for package files and their tests (testthat runs inside the namespace): the package's files.
   If several files define the name, the **last in collation order** wins, as at load time; the
   repeat is a `duplicate-definition` candidate (`namespace` set);
3. files the script `source()`s, transitively;
4. in-scope packages it imports: NAMESPACE `import()`/`importFrom()`, DESCRIPTION `Depends`, and
   `library()`/`require()` in scripts (exported names only, if the NAMESPACE has exports).

`pkg::fn` (and `pkg:::fn`) resolves into in-scope packages; anything else is external and counted
in `node.external` by package name, as are `library()` calls of packages not in scope.

**Definitions:** top-level `name <- function`, `name = function`, `name <- value` (`const`), and
`name <- R6Class/setRefClass/setClass(...)` (`class`); `setGeneric("f")` (`generic`), `setClass("X")`,
`setRefClass("X")`, `setVirtualClass("X")`. **Usages:** function-call and symbol tokens, excluding
`obj$member`, `obj@slot`, assignment targets (`x <- …` inside functions is a local binding),
formals and named arguments; plus the string class/generic names in `new("X")`, `is(x, "X")`,
`setMethod("f", "X")` and `setValidity("X")`.

**Roles:** `test` for `tests/`, `testthat/`, `test-*.R`, `helper-*.R`, `setup-*.R`, `testthat.R`;
`generated` for `RcppExports.R`. **Entry markers:** scripts (outside a package's `R/`) that call
`commandArgs()` or start with a shebang (`rscript`, a weak marker).

**Components (default):** the package name for every file under a package directory; otherwise the
top two directories. A package named like a C++ include component becomes `name [r]`.

**Abstractness (Martin A):** `setGeneric`, `setVirtualClass`, or a class with `representation("VIRTUAL")`.
R6 and S3 have no abstract construct, so `A` understates it.

**Cross-language hooks:** `.Call(...)` targets and `Rcpp::loadModule("m")` names are recorded in
`flags.dot_call` / `flags.rcpp_modules`; `crosslang` turns them into `rcpp` edges.

## Known pitfalls (check these when verifying)
- **NSE** (`dplyr` verbs, `aes()`, formulas): column names used unquoted look like symbols. They only
  create an edge if a repo function has the same name. Check such edges by reading the call.
- **S3 dispatch** (`print.myclass`) isn't modelled: a generic call `print(x)` doesn't link to the method.
- **Local functions** with the same name as a package function: a call inside the local scope counts
  as a use of the package function.
- **`source()` with computed paths** (`file.path(dir, "x.R")`, `here::here()`) is unresolved; only
  literal paths are followed. Unresolved literal paths are listed in `unresolved`.
- **Collation order**: a `Collate:` field in DESCRIPTION changes which duplicate wins; it is not read.

## Verification hints
- Definitions: `grep -nE '^\s*<name>\s*(<-|=)' <pkg>/R/*.R`; uses: `grep -nw '<name>' <file>`.
- Exports and imports: read the package's `NAMESPACE`.
- History of a moved file: `git log --follow -- <file>`.
