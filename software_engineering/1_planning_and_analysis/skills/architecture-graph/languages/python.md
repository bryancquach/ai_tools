# Python

Extractor: `scripts/archgraph/extract/python.py`. Exact parsing with `ast.parse` on the file text;
the analysed code is never imported or executed.

## What the graphs mean
| Edge | Meaning |
|---|---|
| import | an `import` / `from … import` that resolves to a tracked `.py`/`.pyi` in scope |
| symbol | A uses a name that its import table resolves to a definition in B (weight = references) |
| inherit | a module-level class in A derives from a class defined in B |

**Module map.** Import roots come from packaging files: `pyproject.toml` / `setup.cfg` / `setup.py`
(`package-dir`, `packages.find where`, hatch or scikit-build `packages = ["src/pkg"]`) and any
`src/` directory beside one (src layout). Files outside a declared root get the dotted name of
their `__init__.py` chain. Every project directory (one holding a packaging file, and the repo
root) also registers each file under its path from there, at lower priority, so
`from tests.helpers import x` resolves as it does under pytest. When a name maps to several files
(monorepo with many `tests` packages), the file nearest the importer wins; `.py` beats `.pyi`.
The roots used are in `graph.json` `meta.lang_meta.python.roots`.

**Import edges.** `import a.b` adds edges to `a/__init__.py` and `a/b.py`; `from a.b import c` to
`a/b/c.py` if `c` is a submodule, else to `a/b.py`. Relative imports resolve against the file's
package. Edge attributes:
- `type_only`: under `if TYPE_CHECKING:`. Excluded from cycles, blast radius and pull-in.
- `lazy`: inside a function body. Counted in cycles and blast radius (they are real
  dependencies) but **not** in pull-in, which measures what importing a file drags in.

**Symbol edges** go through each file's import table, not global name matching:
`from m import f; f()` and `import m as y; y.f()` are uses of `f` in `m`. `from x import *` binds
`x`'s `__all__` (or public names). Re-exports are followed: `from .core import Model` in
`__init__.py` makes `pkg.Model` resolve to `core.py`. The `__init__` keeps the import edge and
gets a symbol edge for what it re-exports, so it is a **facade**, not an unused import.
Names in `__all__` and public names imported by an `__init__.py` count as used.

**Definitions:** module-level `def`, `async def`, `class` and `NAME =` (including inside module-level
`if`/`try`/`with` blocks); `__all__` is recorded in `flags.all`.

**Roles:** `test` for `tests/`, `test/`, `testing/`, `test_*.py`, `*_test.py`, `conftest.py`;
`generated` for `*_pb2.py`, `*_pb2_grpc.py`, `build/`, `generated/`.

**Entry markers:** `if __name__ == "__main__":` (`main-guard`), `__main__.py` (`dunder-main`),
targets of `[project.scripts]`/`console_scripts` (`console-script`). These are *weak* markers: a
component becomes an entry point only when at least half its files carry one, because CLIs
often live inside the library package.

**Components (default):** top-level package plus first subpackage (`acme/codecs`);
files outside any package use their top two directories. When a default component name is also
used by C/C++ (`include/acme` and the Python `acme` package), the Python one becomes
`acme [python]`.

**Abstractness (Martin A):** a file counts as abstract if a class derives from `ABC`/`Protocol`,
uses `metaclass=ABCMeta`, or a method has `@abstractmethod`. Duck typing means `A` understates it.

**Duplicate definitions:** only byte-identical function bodies (AST hash) in two or more files.
Same-named functions in different modules are normal in Python.

**Parser fallback.** The runtime is Python 3.9, so files using newer syntax (`match`, PEP 695
`type X = …`, 3.12 f-strings) fail `ast.parse`. They fall back to a regex scan of imports and
top-level definitions; their usages are approximate (any token that is an imported name counts).
They are listed in `meta.lang_meta.python.fallback_files` and in `errors[]` with
`recovered: true` (not counted towards the 5% failure limit), and the run is marked approximate.

## Findings specific to Python
- `dynamic-import`: `importlib.import_module("x")` / `__import__("x")`. The target is not an edge, so
  blast radius misses it. Unresolvable names (non-literal arguments) show `module: null`.
- `facade`: a re-exporting `__init__.py` that other files import. A hub by design.
- Package-init cycles (`pkg/__init__.py` ⇄ `pkg/mod.py` where `mod` does `import pkg`) are real
  import cycles; they work only because of statement order. Report them as fragile, not broken.

## Known pitfalls (check these when verifying)
- **Namespace packages** (no `__init__.py`) are found only under a declared root or project dir.
- **Extension modules** (`_core.so` from pybind11/Cython) have no source: imports of them resolve to a
  `.pyi` stub when there is one, else they are unresolved (`pkg._native`). Cross-language
  edges (phase 7) map them to the C++ translation unit.
- **Build-generated modules** (`_version.py` written by the build backend) are
  unresolved; that's expected.
- **Local shadowing**: a function parameter with the same name as an imported name counts as a use.
- **`sys.path` manipulation** and plugin loaders aren't modelled.
- **Attribute access on instances** (`obj.method()`) is not traced to the class's module; the
  edge comes from where the class name itself is used.

## Verification hints
- Who imports a module: `grep -rnE '^\s*(from|import)\s+pkg\.mod\b' <scope>`.
- Name use: `grep -nw '<Name>' <file>`; definition: `node.defs` in `graph.json`.
- Re-export chain: read the `__init__.py` named in the symbol edge's evidence.
