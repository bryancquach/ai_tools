# C / C++ guide

How the red flags show up in C++, and which optional tools T0 may run. Read only the
sections for your assigned tiers.

**Interface:** the public declarations in headers (public class members, functions in
non-`detail` namespaces). **Implementation:** `.cpp` bodies plus inline and template
bodies in headers. `collect_metrics.py` pairs `foo.h` with `foo.cpp` as one module by
path or basename.

The metrics extractor is a heuristic scanner, not a compiler front end. Treat
`complexity`, `statements` and `public` as approximate; they're marked as such in
`meta.approximations`.

## T0 optional tools

Use a tool only if it's already installed. Never install anything, and never run a
build. Save raw output to `{OUT}/tools/`.

| Tool | Command | Feeds |
|---|---|---|
| lizard | `lizard --csv <files> > {OUT}/tools/lizard.csv` (also improves `complexity` in `metrics.json` if the Python module is importable) | cross-check for complexity |
| clang-tidy | Only if `compile_commands.json` exists: `clang-tidy -p <dir> --checks='-*,readability-function-cognitive-complexity,readability-identifier-naming,misc-non-private-member-variables-in-classes,cppcoreguidelines-special-member-functions' <changed .cpp files> > {OUT}/tools/clang-tidy.txt` | T1.3, T2.9, T3.6 |
| cppcheck | `cppcheck --enable=style --quiet <files> 2> {OUT}/tools/cppcheck.txt` | T1.8 |
| jscpd | `jscpd --silent --min-tokens 70 --reporters json --output {OUT}/tools/jscpd --format cpp <src-dirs>` | T3.5 |

## T1: Local

- **Vague names (T1.1):** `Impl`, `Manager`, `Helper`, `Util`, `Data`; abbreviations; units missing (`timeout`, `len` in bytes or elements?).
- **Inconsistent naming (T1.3):** mixed member conventions (`m_x`, `x_`, `_x`); mixed `snake_case` and `camelCase` methods.
- **Comments (T1.4, T1.5):** Doxygen `@brief Gets the foo.` on `getFoo()`; header comments narrating the `.cpp` implementation (put that in the `.cpp`).
- **Non-obvious code (T1.8):**
  - `std::pair` / `std::tuple` returns with `.first` / `.second` meaning something (the book's generic-container example).
  - Declared type differs from allocated type (`Base* p = new Derived` where behaviour depends on `Derived`).
  - `auto` hiding a type the reader needs (guard: iterators, `make_unique`, obvious RHS).
  - Macros that hide control flow or declarations.
  - Non-`explicit` single-argument constructors (implicit conversions).
  - Operator overloads with surprising semantics.
  - Non-const reference out-parameters.
  - Raw owning pointers with unclear ownership.
  - Callbacks and observers that hide control flow; side effects inside `assert`.
- **Special cases (T1.9):** repeated `nullptr` checks where a reference, an empty object or `std::optional` would remove them; separate paths for size 0 or 1.

## T2: Module

- **Shallow module and classitis (T2.1, T2.2):**
  - Classes whose public API mirrors their private members.
  - Abstract interface classes with one implementation (guard: test seams, ABI or plugin boundaries).
  - Deep inheritance hierarchies; many tiny policy or strategy classes; template parameter explosions for rare variation.
- **Pass-through (T2.3):** forwarding member functions in wrappers; `std::forward` wrappers. Guard: **pimpl** forwarders exist for ABI stability and compile time, so note the cost but don't demand removal.
- **Overexposure (T2.4):**
  - Constructors with many parameters.
  - An object unusable until `init()` / `configure()` is called (also T2.5).
  - Allocator or traits template parameters exposed for rare cases (guard: defaulted template parameters are fine).
- **Complexity pushed up (T2.5):**
  - Returning `bool` or error codes that callers must check.
  - `bool` flag parameters (`process(x, true, false)`).
  - Configuration structs with many knobs that the module could choose itself (buffer sizes, thresholds).
- **Errors (T2.7):**
  - Defining errors away and masking: RAII for cleanup; `std::optional` or empty results rather than errors for "not found" when that's a normal outcome; clamping like the book's substring example.
  - Aggregation: one `catch` at an API boundary, translating to the binding's error type.
  - Bad: `catch (...) {}` hides errors.
  - "Just crash" (`assert`, `std::abort`) is fine for internal invariants, but not for input a library user controls.
- **Exposed representation (T2.9):** a `get_x()` / `set_x()` per member; public data members in classes with invariants. Guard: plain aggregate `struct`s by design.

## T3: System

- **Leakage (T3.1):**
  - Headers exposing implementation: private members and heavy `#include`s (pimpl or forward declarations are the fix).
  - Templates forcing implementation into headers (guard: sometimes unavoidable; note it).
  - `friend` classes.
  - Binary layout or format knowledge in several translation units.
  - `detail::` / `internal::` used outside its owning module.
  - `protected` data used by subclasses (implementation inheritance).
- **Temporal decomposition (T3.2):** `Reader` / `Decoder` / `Writer` classes that each re-encode the format; multi-phase initialisation.
- **Pass-through variables (T3.3):** context, allocator, logger, pool and options parameters threaded through layers. The book's preferred fix is a context object held by the classes that need it.
- **Same abstraction (T3.4):** adapter chains; wrapper classes re-exposing a library type's API. **Bindings** (pybind11, nanobind, Rcpp, cpp11): the binding layer is expected to forward, but leaking C++ details (ownership, raw pointers, C++ naming, error codes) into the Python or R API is a finding.
- **Duplication (T3.5):** copy-paste across translation units; parallel `switch` statements over the same type enum (consider a table or polymorphism). Guard: templates that remove duplication but add obscurity.
- **Consistency (T3.6):** check what the repo already does for:
  - exceptions vs `Status` / `Result` / `arrow::Status`-style returns;
  - smart-pointer conventions;
  - naming;
  - `#include` style and order;
  - `.h` vs `.hpp`;
  - namespace layout.
