# Tier 1: Local red flags

**Context needed:** the changed lines plus the rest of their function or file. Don't
explore beyond the changed files; a T3 agent does that.

Each entry has the same parts. **Book** gives the chapter. **Look for** lists
detection heuristics. **Metrics** lists the `metrics.json` keys to check. **Not a
problem when** lists guards (check them before reporting). **Deeper alternative** gives
the usual fix. **Symptom** gives the usual primary symptom.

Agent split in full mode: **T1-A** covers T1.1–T1.7 (names and comments). **T1-B**
covers T1.8–T1.9 (obviousness and special cases).

---

### T1.1 Vague name
**Book:** ch. 14. **Definition:** a name broad enough to refer to many different things, so it doesn't create a precise picture of what the entity is.
**Look for:** `data`, `info`, `obj`, `val`, `tmp`, `result`, `item`, `thing`, `handle`, `process`, `manager`, `helper`, `util`; booleans not phrased as predicates; names that omit units or kind (`timeout`, `size`: bytes or rows?); a name that means different things in different places; single letters outside tight loops.
**Not a problem when:** the scope is a few lines and the meaning is obvious from immediate use (loop indices, `i`, `k, v`); the name is the established term in the domain or codebase.
**Deeper alternative:** a name that would let a reader guess the meaning without reading the code, for example `n_rows`, `timeout_s`, `is_dictionary_encoded`.
**Symptom:** `cognitive_load`, or `unknown_unknowns` if two meanings get confused.

### T1.2 Hard to pick a name
**Book:** ch. 14. **Definition:** if it's hard to find a simple name that is precise and intuitive, the entity probably doesn't have a clean design.
**Look for:** names joined with `And`/`Or` (`parse_and_validate`); names that need qualifiers to be accurate (`maybe_`, `try_`, `_or_none_unless_`); names that list steps rather than say what is produced; a name that's accurate for some callers and wrong for others.
**Not a problem when:** the conjunction is the domain term (`read_write_lock`).
**Deeper alternative:** split the responsibilities, or find the single abstraction that covers both. Report this as a design finding, not a naming one.
**Symptom:** `cognitive_load`.

### T1.3 Inconsistent naming (local)
**Book:** ch. 14, 17. **Definition:** within the diff or a single file, the same name refers to different things, or different names refer to the same thing.
**Look for:** `cfg`/`config`/`opts`/`settings` for one concept; `n_rows` next to `row_count`; `idx` meaning a row in one function and a column in another; mixed naming styles within one file (`camelCase` next to `snake_case`) where they carry no meaning.
**Not a problem when:** the style difference is required by a framework or binding (for example a C++ API mirrored in Python).
**Deeper alternative:** one name per concept, used everywhere. Consistency across the whole codebase is checked in T3.6.
**Symptom:** `cognitive_load`; `unknown_unknowns` when the same name means two things.

### T1.4 Comment repeats code
**Book:** ch. 13. **Definition:** the comment says only what is obvious from the code next to it, often reusing the same words as the code.
**Look for:** `# increment i`, `/** Gets the name. @return the name */`, docstrings that restate the signature and types without adding meaning, units, ranges or ownership.
**Metrics:** none reliable. Judge by eye: a high overlap between the comment's words and the identifiers next to it.
**Not a problem when:** the comment adds information at a different level, either more precise (units, ranges, null semantics) or more intuitive (why, intent).
**Deeper alternative:** replace it with what the code can't say: why, invariants, units, edge-case semantics.
**Symptom:** `cognitive_load`. Severity is usually `low`.

### T1.5 Implementation details in interface documentation
**Book:** ch. 13. **Definition:** an interface comment (docstring, header comment, roxygen) describes how the code works rather than what callers need in order to use it.
**Look for:** public docs that mention internal data structures, private helpers, algorithm steps or caching details that callers can't observe; header comments that duplicate the `.cpp` implementation narrative.
**Not a problem when:** the detail is observable and callers rely on it (complexity guarantees, thread-safety, ordering).
**Deeper alternative:** move the "how" to implementation comments inside the body. Keep the interface comment to behaviour, arguments, return value, side effects, errors and preconditions.
**Symptom:** `cognitive_load`. Leaked detail also invites callers to depend on it, which leads to T3.1.

### T1.6 Hard to describe
**Book:** ch. 15. **Definition:** an accurate interface comment has to be long or full of caveats. That suggests the interface is complicated.
**Look for:** docstrings with many "except when", "note that", "if X is set then Y is ignored" clauses; parameter docs that depend on other parameters.
**Deeper alternative:** simplify the interface (fewer modes, better defaults, errors defined away), then re-describe it. Report this as a design finding that points at the interface.
**Symptom:** `cognitive_load`.

### T1.7 Missing non-obvious information
**Book:** ch. 12, 13. **Definition:** something a reader needs can't be found in the code: why it is done this way, units, invariants, ownership and lifetime, valid ranges, thread-safety, or a design decision that spans modules.
**Look for:** magic numbers; workarounds with no reason given (`sleep(0.5)`, special-casing a value); new public functions with no interface comment; a non-obvious ordering requirement; a decision that other files must match but that is documented nowhere.
**Not a problem when:** the information is obvious from types or names, or is documented in one canonical place that's referenced.
**Deeper alternative:** a comment at the right level, or a named constant. For cross-module decisions, one canonical note that the other places reference.
**Symptom:** `unknown_unknowns`.

### T1.8 Non-obvious code
**Book:** ch. 18. **Definition:** you can't understand the code from a quick read, so readers have to reverse-engineer it.
**Look for:**
- **Generic containers**: returning or passing `tuple`/`pair`/`list`/`dict` bags whose positions or keys carry meaning (`result[1]`, `p.second`).
- **Declared type differs from allocated type**: the reader sees one type and the behaviour comes from another.
- **Hidden control flow**: event handlers, callbacks, decorators, signals or magic methods that make the call path invisible.
- **Code that breaks reader expectations**: functions named `get_` with side effects, a constructor that does I/O, a "pure" helper that mutates its argument, truthiness checks where `0` or `""` are valid values.
- Dense one-liners or clever idioms that hide more than one decision.

**Metrics:** `functions[].complexity`, `max_nesting` (high values combined with low comment density).
**Not a problem when:** the idiom is standard and widely known in the language or codebase (see the language guide).
**Deeper alternative:** a named type (dataclass, struct, R6 or S4 class with named fields); explicit calls rather than implicit dispatch; splitting a decision into named intermediate variables; a comment where the obscurity can't be avoided.
**Symptom:** `unknown_unknowns`, or `cognitive_load` if the reader can work it out with effort.

### T1.9 Special cases that could be designed away (local)
**Book:** ch. 10 ("design special cases out of existence"). **Definition:** extra branches handle a situation that a better representation would make normal.
**Look for:** `if not items: return []` before a loop that already handles empty input; checking for `None`/`NULL`/`nullptr` repeatedly where an empty object or a default would do; sentinel values (`-1`, `""`) needing checks downstream; separate code paths for "first element" or "no selection".
**Metrics:** `functions[].null_checks`, `flags.null_check_growth`, `delta.complexity`.
**Not a problem when:** the special case has really different semantics callers must know about; the branch is a deliberate early return for clarity and the general path wouldn't handle it.
**Deeper alternative:** an empty or neutral representation (empty range, empty vector, identity value) so the general path covers the special case.
**Symptom:** `cognitive_load`; `unknown_unknowns` when a check is forgotten somewhere.
