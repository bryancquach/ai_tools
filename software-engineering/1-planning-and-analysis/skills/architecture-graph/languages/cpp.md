# C / C++

Extractor: `scripts/archgraph/extract/cpp.py`. Scope-aware regex over comment- and string-stripped
source; no compiler, no build.

## What the graphs mean
| Edge | Meaning |
|---|---|
| import | `#include "x"` / `<x>` that resolves to a tracked file in scope |
| symbol | A uses a name defined at namespace scope in header B (weight = references) |
| inherit | a class in A derives from a class defined in B |

**Include resolution order:** the including file's directory → `include_dirs` from config →
`compile_commands.json` (`-I`, `-isystem`, `-iquote`) → CMake `target_include_directories` /
`include_directories` (only `${CMAKE_CURRENT_SOURCE_DIR}`-style paths) → every directory named
`include` → the repo and scope roots. Unresolved includes are external, keyed by their first path
segment (`boost`, `gtest`; `std` for extension-less names). Includes that resolve to tracked files
outside the scope count as `<out-of-scope>`. The dirs used are in `graph.json`
`meta.lang_meta.cpp.include_dirs`.

**Definitions** (only namespace scope; class bodies and function bodies are opaque):
`class/struct/union/enum [class]` with a body, free functions (not `X::name(` out-of-class member
definitions, constructors' initialiser lists or lambdas), `using X =`, `typedef … X;` (including
function-pointer typedefs), `constexpr`/`const` variables (including brace-initialised ones:
`inline const std::vector<T> name = {…};`, `constexpr std::array<…> name{…};`),
enumerators of unscoped enums, `#define` macros (include guards `*_H`, `*_HPP`, `*_H_` excluded).
Only headers own symbols. Names shorter than 4 characters and a small stop list (`Impl`, `Options`,
`Type`, …) are ignored.

**Usages:** identifier tokens after stripping comments, string literals (raw strings too) and
`#include` lines. Skipped: tokens after `.` or `->`; tokens qualified by a namespace that is not
declared in the repo (`std::`, `boost::`); declaration sites (`Type name(`), so a member function named
like a free function elsewhere is not a use. A name defined in several headers resolves through the
user's include closure, preferring a direct include. **Local names** (variables, including
comma-continued declarators such as `bool a = false, b = true;`, parameters, and enumerators of any
enum in the file, scoped or local) never link to a header outside the file's include closure, so a
local named like a repo symbol doesn't become a `missing-import`. Edges to headers the file does
reach are kept.

**Inheritance:** `class X : public Base<…>` at namespace scope. Template parameters of the class
(`template <class TBase> class X : public TBase`) are not bases, and bases qualified by a namespace
the repo doesn't declare (`std::streambuf`) are external. Only bases defined as repo classes count
in the hierarchy statistics.

**Roles:** `test` for paths with a `test`/`tests`/`*_test` component or files including
gtest/gmock/catch2/doctest; `generated` for `RcppExports.*`, `*.pb.h/.cc`, `moc_*`, `build/`, `generated/`;
`vendored` for `third_party/`, `vendor/`, `extern/`, `external/`.

**Entry markers:** `int main(`, `PYBIND11_MODULE`, `NB_MODULE`, `BOOST_PYTHON_MODULE`, `PyInit_*`,
`// [[Rcpp::export]]`, `RcppExports.*`.

**Components (default):** the directory below an `include/` root, at most two levels
(`acme`, `acme/io`); under another include dir, its first subdirectory; otherwise the
top two path segments.

**Pull-in** = transitive include closure (files and LOC): an estimate of compile cost per TU.

**Abstractness (Martin A):** a file counts as abstract if it declares a pure virtual (`= 0`).
Header-only templates are a form of abstraction this misses, so `A` understates it in template-heavy code.

**Test protection:** `direct_tests` counts test files that include a header **and** use a symbol
from it. A test that includes every header to check they compile (`test_headers.cpp`
style) shows up only in `direct_tests_include`.

## Known pitfalls (check these when verifying)
- **Overloads and locals** sharing a repo name (`split`) can still create false `missing-import`
  candidates (overloads, members) and false symbol edges to headers in the closure. Locals declared
  in the file are filtered for headers outside the closure only. Read the code.
- **Macros** defined in two headers behind `#ifndef`: the edge goes to the one in the include closure;
  `#undef`/redefine after includes changes only later expansions.
- **Generated headers in the build tree** (for example `*_version.h` from `configure_file`) are
  unresolved; that's expected.
- **Unused includes** can be false positives for headers that provide only macros used inside other
  macros, explicit template specialisations, operator overloads or ADL-found functions.
- **Members named like free functions**: handled (declaration sites aren't uses), but calls through
  unqualified names inside class bodies can still match a free function of the same name.
- **`using namespace`** isn't modelled: qualified uses through an alias namespace may be missed.

## Verification hints
- Include lines: `grep -n '#include' <file>`; who includes a header: `grep -rln 'X.h' <scope>`.
- Symbol use: `grep -nw '<Name>' <file>`; definition: `node.defs` in `graph.json` or `grep -n`.
- History of a moved file: always `git log --follow -- <file>`.
