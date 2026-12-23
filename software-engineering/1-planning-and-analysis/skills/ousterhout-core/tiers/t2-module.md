# Tier 2: Module red flags

**Context needed:** each changed module, class or file read in full, plus the
*interfaces* (signatures and docs, not bodies) of what it calls. A "module" is
anything with an interface and an implementation: a function, class, file, package or
header/source pair.

Format: same as `t1-local.md`.

Agent split in full mode: **T2-A** covers T2.1–T2.4 and T2.9 (depth and interfaces).
**T2-B** covers T2.5–T2.8 (pushing complexity, generality, errors, cohesion).

Ousterhout's central test for this tier: **is the interface much simpler than the
implementation?** The *interface* includes informal parts: call order, preconditions,
side effects, error behaviour and performance assumptions.

---

### T2.1 Shallow module
**Book:** ch. 4. **Definition:** the interface is not much simpler than the implementation, so the module adds interface without hiding much.
**Look for:** classes or functions whose public surface mirrors their body one-to-one; wrappers that rename arguments; "manager", "service" or "handler" classes that hold a field and forward to it; a function with five parameters and five lines; abstractions callers must look inside to use correctly.
**Metrics:** `modules[].head.depth_ratio` (implementation statements ÷ interface units; low means shallow) and its `delta`; `classes[]` with `n_methods` ≤ 2; `flags.passthrough`.
**Not a problem when:** the module is an interface with several implementations (the polymorphism is the value); a framework or language requires the shape (entry points, bindings, test seams); it's a thin adapter at a system boundary whose purpose is translation. Note the cost anyway if it's large.
**Deeper alternative:** merge it into its caller or callee; widen what it hides (own the whole lifecycle or format, not one step); give it a smaller interface with sensible defaults.
**Symptom:** `cognitive_load`.

### T2.2 Classitis
**Book:** ch. 4. **Definition:** the belief that "classes should be small" produces many shallow classes. Each one is simple, but together they need many interfaces and a lot of glue. The book's example is Java I/O, which needs three objects to read a buffered file.
**Look for:** a PR that adds several small classes for one feature; the common case needing several objects composed by the caller; hierarchies or strategy objects with a single concrete implementation; one class per file mirroring a diagram rather than a hiding boundary; tiny value-holder classes with behaviour scattered elsewhere.
**Metrics:** `summary.classes_added`, the share of `classes[]` with `n_methods` ≤ 2, and the number of delegating methods among them.
**Not a problem when:** the classes hide different, independent knowledge and callers rarely need to compose them; they're plain data types (records) with no behaviour expected.
**Deeper alternative:** fewer, deeper classes; build in the common case (buffering on by default); give the caller one entry point that composes the internals.
**Symptom:** `cognitive_load`, `change_amplification`.

### T2.3 Pass-through method
**Book:** ch. 7. **Definition:** a method that does little except pass its arguments to another method, often with a similar signature. It adds interface without adding function, and couples the two classes.
**Look for:** bodies that are a single forwarding call; wrappers using `*args, **kwargs`, `...` or perfect forwarding; `__getattr__` or delegation helpers that forward everything.
**Metrics:** `flags.passthrough` (`forwarded_ratio` ≥ 0.8 with at most 1 extra argument), `functions[].passthrough.target`.
**Not a problem when:** it's a **dispatcher** that selects among implementations; it implements an interface with several implementations; it's a pimpl or ABI-stability forwarder (C++), a binding layer, or a deliberate public facade over private internals that callers mustn't see. For decorators, Ousterhout accepts them only when the alternatives are worse.
**Deeper alternative:** expose the lower class directly; move the functionality so each layer adds something; merge the classes.
**Symptom:** `cognitive_load`; `change_amplification`, because a signature change ripples through the wrapper.

### T2.4 Overexposure
**Book:** ch. 5. **Definition:** an API forces callers to learn about rarely used features in order to use the commonly used ones.
**Look for:** required parameters that nearly all callers set to the same value; constructors that must be followed by configuration calls before anything works; enums or modes exposed when there's one sensible behaviour; return types carrying internal detail most callers ignore.
**Metrics:** `functions[].n_required` against `n_params`; `flags.constant_args` (parameters every call site passes with the same literal); `flags.many_params`.
**Not a problem when:** the choice really differs per caller and no default is safe (for example a destructive mode).
**Deeper alternative:** defaults for the common case; separate "advanced" entry points; hide knobs that no current caller varies.
**Symptom:** `cognitive_load`.

### T2.5 Complexity pushed upward
**Book:** ch. 8 ("pull complexity downwards"). **Definition:** the module hands callers decisions or work it could handle itself. It's more important for a module to have a simple interface than a simple implementation.
**Look for:** configuration parameters, especially those whose right value the module could determine (buffer sizes, retry counts, timeouts); boolean or "mode" flags that switch behaviour; callers must call steps in order (`init`, `validate`, `run`); returning error codes or `None` for situations the module could resolve; raising exceptions for normal outcomes.
**Metrics:** `flags.many_params`, `flags.constant_args`, `functions[].raises` and `flags.exception_burden` (error types × callers).
**Not a problem when:** only the caller has the knowledge needed (a policy choice), or the right value varies across callers in ways the module can't see. Ousterhout's caution: don't pull down functionality that isn't closely related to the module.
**Deeper alternative:** compute the parameter internally (from measurements, size or context); merge steps into one call; resolve the condition inside the module.
**Symptom:** `cognitive_load`, `change_amplification` (every caller re-implements the decision).

### T2.6 Special-purpose interface / special-general mixture
**Book:** ch. 6, 9. **Definition:** the interface is shaped around one current use case rather than being "somewhat general-purpose": general enough to cover several uses while serving today's needs simply. Also covers code where special-purpose logic is mixed into a general mechanism rather than kept above it.
**Book's test questions** (answer them in the finding):
1. What is the simplest interface that will cover all my current needs?
2. In how many situations will this method be used?
3. Is this API easy to use for my current needs?

**Look for:** names and parameters that mention one caller's concept (`delete_selected_rows_for_export`); a family of near-duplicate methods each covering one case; general mechanisms with `if caller == X` branches; UI or CLI concerns inside a data layer.
**Metrics:** `flags.single_callsite_public` (a new public function with exactly 1 call site); several new functions that differ in one parameter.
**Not a problem when:** the code is the special-purpose layer itself (top-level glue, CLI handlers); a speculative generalisation would be bigger than the special case.
**Deeper alternative:** one general method (`delete(range)`) plus special-purpose code in the caller; move special cases up a layer, or down into a separate specialised module.
**Symptom:** `change_amplification`; `cognitive_load`.

### T2.7 Errors not defined out of existence
**Book:** ch. 10. **Definition:** the code throws, returns or checks for an error condition that a different definition of the operation would make normal. Exceptions are among the worst sources of complexity, because each one adds code at every caller.
**Techniques to consider, in order:**
1. **Define the error out of existence**: change the semantics so the case is normal. Examples from the book: `unset` of a missing variable succeeds, a substring with out-of-range indices clips, and deleting an open file succeeds.
2. **Mask the exception**: handle it completely at a low level (retry, fall back), so callers never see it.
3. **Aggregate exceptions**: one handler higher up for many error types rather than many local handlers.
4. **Just crash**: for errors that are rare and can't reasonably be recovered (out of memory, internal invariant broken), fail loudly rather than threading error handling everywhere.

**Look for:** new exception types or error codes in a public interface; `if x is None: raise` where `None` could mean "empty"; callers repeating the same try/except; many narrow `except` clauses doing the same thing; validation that rejects inputs the operation could handle naturally.
**Metrics:** `functions[].raises`, `handlers`, `broad_handlers`; `flags.exception_burden`.
**Not a problem when:** the caller must know (data loss, security, a contract violation, a partial write); masking would hide a bug. Swallowing exceptions (`except: pass`, `tryCatch(..., error = function(e) NULL)`, `catch (...) {}`) is **not** masking: report it as T1.8 or T2.7 with `unknown_unknowns`.
**Deeper alternative:** name which technique applies and show the redefined semantics.
**Symptom:** `cognitive_load`; `unknown_unknowns` if errors are silently swallowed.

### T2.8 Conjoined methods and over-splitting
**Book:** ch. 9. **Definition:** splitting code makes sense only if each piece can be understood independently. *Conjoined methods* can't be: to understand one you must read the other. The book also warns against splitting long methods mechanically: a long method with a clean structure is fine.
**Look for:** helpers that only make sense with their single caller and share many variables or state with it; a function split into `_part1` and `_part2`; methods that communicate through instance fields set in one and read in the other; a diff that extracts several tiny helpers each used once, with long parameter lists.
**Metrics:** helpers with 1 call site and large `n_params`; `flags.forwarded_only` within one module.
**Not a problem when:** the extracted piece is a general-purpose operation with a clean interface of its own; it's used in several places.
**Deeper alternative:** inline it back; or split along a real abstraction (a subtask the parent can call without knowing its details).
**Symptom:** `cognitive_load`.

### T2.9 Exposed representation (getters, setters and public fields)
**Book:** ch. 5, 19. **Definition:** trivial getters and setters, or public fields, expose a class's internal representation. It's information leakage at the interface: the class behaves like a struct, and callers do the work.
**Look for:** get/set pairs over every field; `@property` pairs that wrap a private attribute with no logic; R6 active bindings that are plain accessors; C++ classes with public data members or a `get_x()`/`set_x()` per member; callers that read state, decide something, and write it back.
**Metrics:** `classes[].public_fields` (C++); functions with `statements` ≤ 1 named `get_*`/`set_*` or properties.
**Not a problem when:** it's a plain data record by design (dataclass, struct, S4 class with accessor generics in a Bioconductor-style API where accessors are the convention).
**Deeper alternative:** methods that perform the operation callers are assembling; make the representation private.
**Symptom:** `change_amplification` when the representation changes.
