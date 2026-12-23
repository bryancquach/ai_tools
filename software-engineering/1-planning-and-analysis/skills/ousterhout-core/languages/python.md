# Python guide

How the red flags show up in Python, and which optional tools T0 may run. Read only
the sections for your assigned tiers.

## T0 optional tools

Run a tool only if it's already installed (`command -v <tool>`). Never install
anything. Run each one on the changed `.py` files at the head revision (`HEAD_TREE`),
save raw output to `{OUT}/tools/`, and list in the report which tools ran.

| Tool | Command | Feeds |
|---|---|---|
| ruff | `ruff check --output-format json --select N,B,SIM,C90,PLR <files> > {OUT}/tools/ruff.json` | T1.3, T1.8, T2.4 (`PLR0913` too many arguments), T3.6 |
| radon | `radon cc -j -s <files> > {OUT}/tools/radon.json` | cross-check for `complexity` |
| jscpd | `jscpd --silent --min-tokens 50 --reporters json --output {OUT}/tools/jscpd --format python <repo-python-dirs>` | T3.5 |

`collect_metrics.py` covers everything else, using the stdlib `ast` module.

## T1: Local

- **Vague names (T1.1):** `data`, `df`, `res`, `obj`, `info`, `params`, `kwargs` passed around as a concept, `utils.py` / `helpers.py` / `common.py` modules. Units missing from numbers (`timeout` rather than `timeout_s`).
- **Inconsistent naming (T1.3):** PEP 8 drift (`camelCase` functions next to `snake_case`); `get_` / `fetch_` / `load_` used for the same operation.
- **Comment repeats code (T1.4):** docstrings that repeat type hints (`x (int): the x`). Type hints already carry types; docstrings should add meaning, units and edge cases.
- **Implementation details in docs (T1.5):** docstrings describing internal caches, private helpers or algorithm steps.
- **Non-obvious code (T1.8):**
  - Tuple returns indexed by position: use a `NamedTuple` or `dataclass`.
  - `dict[str, Any]` bags passed between functions.
  - `**kwargs` that silently swallow misspelled arguments.
  - Decorators that change signatures or behaviour invisibly; metaclasses; `__getattr__` / `__getattribute__` magic; monkeypatching.
  - Import-time side effects; mutable default arguments.
  - Truthiness tests on values where `0`, `""` or an empty container is valid (`if not n_rows:`).
  - `isinstance` dispatch ladders.
- **Special cases (T1.9):** `if x is None: x = []` repeated across functions; early returns for empty inputs that the general path handles anyway.

## T2: Module

- **Shallow module and classitis (T2.1, T2.2):**
  - Classes with only `__init__` plus one method; these should be functions.
  - An `ABC` or `Protocol` with a single implementation and no test double.
  - Wrapper classes over a `dict`.
  - One class per file in a Java style; mixin towers.
  - `Manager` / `Service` / `Handler` classes holding one field.
- **Pass-through (T2.3):**
  - `def f(self, *args, **kwargs): return self._inner.f(*args, **kwargs)`.
  - `__getattr__` delegation is the same smell, hidden.
  - Guard: a facade that keeps a stable public API over private internals (re-exports in `__init__.py` are fine, since they add no code).
- **Overexposure (T2.4):** many required arguments where defaults exist; the common case needs a builder plus an options object plus a call.
- **Complexity pushed up (T2.5):**
  - Boolean or string mode flags (`strict=False`, `mode="fast"|"safe"`).
  - Returning `Optional[...]` so every caller checks for `None`.
  - Raising `KeyError` or `ValueError` for normal outcomes that callers then catch.
  - Requiring `open()` / `setup()` before use instead of a context manager or factory.
- **Errors (T2.7):**
  - Good examples of defining errors away and masking: `dict.get(k, default)`, `os.makedirs(..., exist_ok=True)`, `Path.unlink(missing_ok=True)`, context managers for cleanup.
  - Aggregation: one handler at the CLI or service boundary.
  - Bad: `except Exception: pass` and bare `except:` hide errors rather than mask them.
- **Exposed representation (T2.9):** trivial `@property` / setter pairs over `_attr`; `get_x` / `set_x`. Guard: `dataclass` and `attrs` records by design.

## T3: System

- **Leakage (T3.1):**
  - Imports of `_private` names from another module.
  - Column names, metadata keys or file-layout constants repeated across modules.
  - Subclasses using a parent's `_attributes`.
  - Python code duplicating format knowledge that lives in a C++ extension.
- **Temporal decomposition (T3.2):** `load.py` / `parse.py` / `transform.py` / `write.py`, each knowing the schema.
- **Pass-through variables (T3.3):** `config`, `ctx`, `logger`, `session` and `verbose` threaded through call chains; `**kwargs` forwarded through several layers (a hidden pass-through channel).
- **Same abstraction (T3.4):** wrapper layers re-exposing pyarrow or pandas objects with the same methods; thin binding wrappers over a C extension that just rename things.
- **Consistency (T3.6):** check what the repo already does for:
  - exceptions (custom hierarchy vs builtin);
  - `logging` vs `print`;
  - `pathlib` vs `os.path`;
  - type-hint coverage and style (`Optional[X]` vs `X | None`);
  - docstring style (numpy, Google, reST);
  - test layout (pytest fixtures vs unittest).
