# Rubric: complexity, severity, and the finding schema

Every reviewer and the synthesis step use this file. It is the shared standard that
makes findings from different agents comparable.

## 1. What counts as complexity (ch. 2)

> Complexity is anything related to the structure of a software system that makes it
> hard to understand and modify.

It has two **causes**:
- **Dependencies:** a piece of code can't be understood or changed in isolation.
- **Obscurity:** important information isn't obvious.

It shows up as three **symptoms**. Every finding must name exactly one primary
symptom and show it with a concrete future-change scenario.

| Symptom key | Meaning | Evidence that counts |
|---|---|---|
| `change_amplification` | A simple change needs edits in many places | The places that would need editing, counted and listed. Metrics: `fanout.*`, `signature_ripple`, `coupling.pairs`. |
| `cognitive_load` | A developer must know a lot to use or change this | What the reader must hold in mind: parameters, preconditions, modes, exception types, call order. Metrics: `n_params`, `n_required`, `complexity`, `max_nesting`, `raises`. |
| `unknown_unknowns` | It isn't obvious what must be known or changed, so a correct-looking change can be wrong | The hidden dependency and how someone would miss it. Metrics: `coupling.hidden`, shared literals with no common definition, global state. |

Unknown unknowns are the worst symptom, because they cause bugs. Change amplification
is the mildest, because the edits are at least findable.

## 2. Requirements for every finding

1. **One primary red flag**, by its ID from a tier file (for example `T2.1 Shallow module`). Related flags go in `also`.
2. **A symptom with a scenario**, written as "If <plausible future change>, then <concrete consequence>". Don't write "this is complex". Do write: "If the IPC metadata key is renamed, `reader.py:40`, `writer.cpp:212` and `schema.R:18` must change in lockstep, and nothing fails at build time if one is missed."
3. **Evidence**: quoted code (15 lines or fewer) with `file:line`, plus metric values when available.
4. **Guards considered**: why the book's exceptions (the "Not a problem when" lists in the tier files) don't apply.
5. **A deeper alternative**: a design sketch of a few sentences or a short signature, not a full patch. Prefer alternatives that **pull complexity downward** into the module rather than onto callers.
6. **Provenance, severity and confidence** as defined below.

Findings that are missing items 2, 3 or 5 are dropped in synthesis. Don't report
formatting or lint nits a formatter or linter would fix, unless the inconsistency
carries meaning (T1.3, T3.6).

## 3. Provenance

| Value | Meaning | In PR mode | In audit mode |
|---|---|---|---|
| `introduced` | The diff creates the problem | Graded and reported | n/a |
| `worsened` | The problem existed and the diff makes it measurably worse (more callers, more parameters, another copy) | Graded and reported | n/a |
| `pre-existing` | Exists in code the diff touches or depends on, unchanged by the diff | At most 3 per agent; listed separately and not graded | Graded (the default for all audit findings) |
| `improved` | The diff *reduces* complexity: deepens a module, defines an error away, removes a pass-through | Reported as a design improvement; no severity | Not used |

## 4. Severity

| Severity | Criteria (any one is enough) |
|---|---|
| `high` | Creates unknown unknowns that are likely to cause a bug on the next plausible change; **or** information leakage or change amplification across 3 or more modules or a public interface; **or** a public API whose shape forces complexity onto every caller (callers must check errors, choose modes, or call in order) |
| `medium` | Cognitive load or change amplification contained in one module or a few call sites; a shallow or pass-through layer that adds interface without hiding anything; an error or special case that could reasonably be defined away |
| `low` | Local obscurity a reader can resolve in a minute: a vague name, a missing "why" comment, a comment that repeats the code |

Adjustments: raise by one level if the code is public, exported or in a header and
has, or will have, several callers. Lower by one if it's private and used once. Unknown
unknowns are never lower than `medium`.

## 5. Confidence

| Confidence | Meaning |
|---|---|
| `high` | Evidence is in the code, a metric agrees or doesn't contradict it, and you checked that no guard applies |
| `medium` | The problem is real, but a guard might apply and you couldn't fully check it (for example, callers outside the repo) |
| `low` | Suspicion only. Report it only if severity would be `high`; otherwise put it in `dismissed` with your reasoning. |

## 6. Finding JSON schema

Each reviewer writes `{OUT}/findings/{AGENT_ID}.json`:

```json
{
  "agent": "T2-A",
  "tiers_reviewed": ["T2.1", "T2.2", "T2.3", "T2.4", "T2.9"],
  "findings": [
    {
      "id": "T2-A-1",
      "red_flag": "T2.1 Shallow module",
      "also": ["T2.3 Pass-through method"],
      "file": "pkg/io/reader.py",
      "line": 42,
      "end_line": 71,
      "symbol": "BatchReader",
      "provenance": "introduced",
      "symptom": "cognitive_load",
      "scenario": "If a caller wants to read one batch, they must construct BatchReader, call open(), then read(), then close(); every caller repeats this sequence.",
      "evidence": "class BatchReader:\n    def open(self, path): self._f = open_ipc(path)\n    ...",
      "metrics": {"depth_ratio_head": 1.1, "n_public_methods": 4},
      "guards_considered": "Not a polymorphic interface (single implementation); not required by a framework.",
      "alternative": "A single read_batches(path) -> Iterator[RecordBatch] that owns open and close internally.",
      "severity": "medium",
      "confidence": "high"
    }
  ],
  "dismissed": [
    {"candidate": "metrics.flags.passthrough: Table.num_rows", "reason": "Dispatcher over two storage backends; same-signature forwarding is the point (guard T2.3)."}
  ]
}
```

Use `null` for `severity` when `provenance` is `improved`. Keep `evidence` to code
quoted verbatim from the head revision.
