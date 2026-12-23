# Tier 3: System red flags

**Context needed:** the diff plus the rest of the repository. Find callers, callees,
siblings, tests and history with `git grep`, `git log -S`, `git log --follow`, and by
reading code. This is the most expensive tier: spend the budget on the leads that
`metrics.json` provides first.

Format: same as `t1-local.md`.

Agent split in full mode: **T3-A** covers T3.1, T3.2 and T3.7 (hiding, decomposition,
metric-driven coupling). **T3-B** covers T3.3 and T3.4 (layering). **T3-C** covers T3.5
and T3.6 (duplication and consistency).

**Architecture graph.** When the prompt gives an `architecture-graph` `analysis.json`, use it
before grepping. Take `hidden-coupling` pairs (co-change with no dependency, with the shared
commits listed) as T3.1/T3.2 leads. Take `cycle`, `layer-violation` and `mutual-dependency` as
T3.3/T3.4 leads, and `duplicate-definition` as T3.5 leads. Use `nodes[].blast` (files that
transitively depend on a file) and `test_reach` to state the "then <consequence>" part of a
scenario: "if X changes, N files are affected and M tests reach it". Cite the metric by name
(`blast 57`, `analysis.json` hidden-coupling-3). Each item is a candidate; read the code before
reporting it, and put rejected ones in "dismissed".

Cross-language rule: in repositories that mix languages (for example C++ with Python
or R bindings), leakage and duplication across the language boundary are in scope.
Read the other-language files as context, even though the PR skill only reviews files
in its own language.

---

### T3.1 Information leakage
**Book:** ch. 5. **Definition:** one design decision (a file format, protocol, schema, key name, invariant, ordering assumption or data layout) is reflected in more than one module, so changing it means changing all of them. **Back-door leakage** is the subtle kind: two modules depend on the same knowledge without it appearing in either interface.
**Look for:** the same string keys, column names, magic numbers or byte offsets in several files; two modules that both know a format (a reader and a writer each hand-coding the layout); importing another module's private names (`_x`, `pkg:::x`, `detail::`); subclasses reaching into parent internals (implementation inheritance, ch. 19); `friend`; tests or callers that must change whenever an internal detail changes.
**Metrics:** `fanout.literals` (literals in the diff found in 2 or more files: use `files`); `coupling.hidden` (pairs that change together in history with no static dependency, which is the strongest back-door signal); `signature_ripple`.
**Not a problem when:** the shared knowledge is a published, stable interface (a public spec, a public constant in one canonical place, imported by name); tests asserting on documented behaviour.
**Deeper alternative:** put the decision in one module (one reader/writer class, a single schema definition, one constants module) and have others use it through an interface.
**Symptom:** `change_amplification`; `unknown_unknowns` for back-door leakage.

### T3.2 Temporal decomposition
**Book:** ch. 5. **Definition:** the code's structure follows the order operations happen in (read, then modify, then write) rather than what knowledge each module hides. As a result, knowledge such as a file format is split across the phases, which leaks it.
**Look for:** new modules or classes named by phase (`loader`, `parser`, `transformer`, `writer`, `step1_`, `01_clean.R`) that all need the same format or schema details; a pipeline whose stages pass loosely typed bags that each stage must interpret; multi-phase initialisation (`init`, `configure`, `start`).
**Metrics:** `coupling.pairs` between the phase modules; shared literals in `fanout.literals` across them.
**Not a problem when:** each phase really owns independent knowledge and the data passed between them is an explicit, typed interface.
**Deeper alternative:** organise around knowledge, for example one module that owns the format for both reading and writing, so callers see operations rather than phases.
**Symptom:** `change_amplification`, `unknown_unknowns`.

### T3.3 Pass-through variable
**Book:** ch. 7. **Definition:** a variable passed down through a long chain of methods that don't use it, only so a deep method can reach it. Every intermediate method must know about it.
**Look for:** `config`, `ctx`, `logger`, `session`, `verbose`, `options`, `...` or an allocator threaded through layers; a parameter added in the diff to several signatures just to reach one callee.
**Metrics:** `flags.forwarded_only` (parameters that are only forwarded, never used, together with their `callees`); `flags.forwarded_chains` (chains of 2 or more functions forwarding the same name).
**Not a problem when:** each layer really uses the value; the chain is 1 hop.
**Deeper alternative:** a **context object** stored in instances that need it (the book's preferred option); attach the value to an object already shared by the endpoints. Treat globals and `contextvars`-style ambient state with caution: they make the dependency obscure.
**Symptom:** `change_amplification` (adding a new one touches every layer), `cognitive_load`.

### T3.4 Same abstraction in adjacent layers
**Book:** ch. 7. **Definition:** in a well-designed system each layer provides a different abstraction from the layers above and below it. Adjacent layers with similar abstractions, or interfaces that simply mirror their implementation, mean a layer isn't earning its keep.
**Look for:** `service → repository → dao` stacks with the same method names; decorator or wrapper classes that add one small behaviour while re-exposing the whole interface; a public interface that mirrors internal data structures one-to-one; a binding layer that exposes C++ implementation details rather than the target language's idioms.
**Metrics:** `flags.passthrough` targets in another module; `modules[].depth_ratio` low across a chain of modules.
**Not a problem when:** the layer is a deliberate boundary (process, language, network, plugin API) and its value is isolation.
**Deeper alternative:** collapse the layers; give the upper layer a higher-level operation; turn a decorator into a feature of the underlying class or merge it into its single user.
**Symptom:** `cognitive_load`, `change_amplification`.

### T3.5 Repetition (duplication)
**Book:** ch. 9. **Definition:** the same nontrivial code appears in several places. The book treats it as a sign that the right abstraction hasn't been found.
**Look for:** the diff copying an existing block with small edits; the same validation, conversion or error handling in several call sites; parallel `if`/`switch` ladders over the same type tags in different files.
**Metrics:** jscpd output in `{OUT}/tools/` if present; `fanout.literals`; search for distinctive lines from the diff with `git grep -F`.
**Not a problem when:** the copies are small (a few lines) or are expected to diverge; removing the duplication would need a shallow abstraction or obscure generic code; test fixtures where explicitness helps.
**Deeper alternative:** factor out a function or method that hides the shared knowledge; replace type-tag ladders with polymorphism or a table.
**Symptom:** `change_amplification`; `unknown_unknowns` (one copy gets fixed, another doesn't).

### T3.6 Inconsistency with codebase conventions
**Book:** ch. 17. **Definition:** once a convention exists, similar things should be done in similar ways. Consistency lets readers reuse what they already know. Breaking it makes a reader think a difference matters when it doesn't, or hides one that does.
**Look for:** the diff doing something the codebase already does in another established way: error handling (exceptions vs codes vs status objects), resource management, logging, path handling, configuration, naming patterns for similar entities, module layout, docstring or comment style, test structure. Find the convention first with `git grep` across several existing examples.
**Metrics:** linter output in `{OUT}/tools/` (only violations that carry meaning).
**Not a problem when:** the diff deliberately introduces a better convention and says so (in the PR description or a comment), ideally with a plan to migrate; in that case note it as `improved`.
**Deeper alternative:** follow the existing convention, or document the new one and its migration.
**Symptom:** `cognitive_load`, `unknown_unknowns`.

### T3.7 Change amplification and hidden-coupling hotspots
**Book:** ch. 2. **Definition:** a catch-all for system-level evidence from the metrics that doesn't fit T3.1–T3.6 but still shows one of the three symptoms.
**Check, in order:**
1. `coupling.hidden`: for each pair, find what the two files share. If it's a design decision, report it under T3.1. If it's an unavoidable process artefact (version bumps, changelogs), dismiss it.
2. `signature_ripple`: a signature change that is referenced in N files but edited in fewer than N means call sites may have been missed, or it's being absorbed by `**kwargs`/`...`. Check them.
3. `diff.spread`: a PR touching many modules for one logical change shows change amplification. Identify the decision that forced it.

**Symptom:** whichever applies. Always state the counted number of places.
