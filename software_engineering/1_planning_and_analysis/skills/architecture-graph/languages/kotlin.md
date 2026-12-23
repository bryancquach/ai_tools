# Kotlin

Extractor: `scripts/archgraph/extract/kotlin.py`. A lexer that strips comments and string text
(keeping `${...}` template code), then regex and brace-depth scans. No compiler, no Gradle run.
Usage resolution is name-based within the visible scope, so the Kotlin graph is marked approximate.

## What the graphs mean
| Edge | Meaning |
|---|---|
| import | `import a.b.C` resolved to the file(s) declaring top-level `C` in package `a.b`; `import a.b.*` to the files of `a.b` whose names are used |
| symbol | A uses a top-level name declared in B that is visible in A (weight = references) |
| inherit | a top-level type in A extends or implements (including `by` delegation) a type in B |
| crosslang `kotlin-resource` | a string literal names a tracked `.wdl`/`.py`/`.R`/`.sh` file (`"workflows/x.wdl"`) |

**Module map.** `package` declarations map (package, name) to files; directories are only a hint.
Nested imports (`a.b.Outer.Inner`) fall back to `Outer`. `import x as y` binds an alias.

**Name resolution order:** explicit imports and aliases, then the file's own package, then
star-imported packages. `.name` member access counts only when `name` is a visible extension
function; other member calls aren't traced to the declaring class.

**Same-package references need no import**, so they are the main source of hidden dependencies.
Files carry `flags.shared_namespace = "kt:<package>"`. Symbol edges into a same-package file
count for blast radius and test reach (`blast_basis: "import+package"`) but are never reported as
missing imports.

**Definitions:** top-level `class`, `interface`, `object`, `enum`/`data`/`sealed`/`annotation`
classes, `fun` (an extension `fun Foo.bar(` defines `bar` with receiver `Foo`), `val`/`var`
(also extension properties) and `typealias`. Members are excluded by brace depth.

**Roles:** `test` for `src/test/`, `src/testFixtures/`, `src/integrationTest/` and other
`src/*Test*/` source sets; `generated` for `build/` and `generated/` directories.

**Generated code.** An import under the repo's own root namespace with no source in the repo
(jOOQ tables, Smithy or protobuf codegen) is grouped as an external `generated:<4-segment prefix>`
instead of being unresolved. Counts are in `meta.lang_meta.kotlin.generated`; the `generated-dep`
finding lists the biggest consumers.

**Entry markers:** top-level `fun main(` (`main`), `@SpringBootApplication` (`spring-boot`), and
`@Controller`/`@RestController` (`controller`, weak: it counts only when half the component's files
carry it).

**Components (default):** the Gradle module from `settings.gradle(.kts)` `include(...)`, named
`<rootProject.name>:<module path>` (`dm:app`). Modules with more than 40 files are split by the
first package segment below the module's common package (`workflow-executor-kt:server/pools`).
Files outside any module use their top two directories. `meta.lang_meta.kotlin.modules` lists the
modules and their `project(":x")` dependencies.

**Abstractness (Martin A):** interfaces, abstract classes and sealed classes/interfaces.

**Duplicate definitions:** not reported for Kotlin. Same names in different packages are normal,
and the scanner doesn't hash bodies.

## Findings specific to Kotlin
- `undeclared-module-dependency`: a file imports from a Gradle module that its own module doesn't
  declare directly in `build.gradle(.kts)`. `metrics.transitive` says whether the target is still
  reachable through the declared modules (an `api` chain). If it is, the import works but leans on
  another module's dependencies. If it isn't, the build gets the module some way the extractor
  can't see (a plugin, a version catalog bundle), or the import is accidental.
- `generated-dep`: heavy reliance on generated code (jOOQ, Smithy). Schema changes ripple through
  every listed consumer, which the source graph cannot show.

## Known pitfalls (check these when verifying)
- **Overloads and same-named declarations** in two visible packages both get the edge.
- **Local shadowing**: a local variable or parameter with the same name as a visible top-level
  declaration counts as a use.
- **Reflection, DI and Spring wiring** (`@Autowired`, `@Bean`, component scanning) are invisible;
  a class used only through DI looks unused and its consumers look unconnected.
- **Java sources** in the same module are not parsed; imports of them are unresolved.
- **Gradle conventions/plugins** (`buildSrc`, version catalogs) are not evaluated; module
  dependencies come only from literal `project(":x")` references.

## Verification hints
- Users of a declaration: `grep -rnw '<Name>' --include=*.kt <scope>`, then check the package or
  imports of each hit.
- Same-package edges: compare the `package` lines of the two files.
- Module dependencies: read the module's `build.gradle.kts` `dependencies { }` block.
