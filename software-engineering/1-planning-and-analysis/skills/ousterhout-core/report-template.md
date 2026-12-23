# report.md template

Fill this in and write it to `{OUT}/report.md`. Leave out a section only where the
template says it's optional. Use repo-relative `file:line` references. Findings are
numbered `F1`, `F2`, … in rank order.

````markdown
# Design review: {TARGET_DESC}

| | |
|---|---|
| Target | {PR #N "title" (url) \| branch `name`} \| audit scope |
| Revisions | base `{BASE_SHA:0:10}` → head `{HEAD_SHA:0:10}` ({N} commits) |
| Language | {LANG} ({n} files reviewed; other languages in diff: {list or "none"}) |
| Mode | {Full \| Quick: tiers T1, T3} |
| Agents | {list of agent IDs that ran; failed agents noted} |
| Tools | collect_metrics.py ({approximations}); {optional tools that ran} |
| Date | {YYYY-MM-DD} |

## Summary

**Complexity trend: {Reduced | Neutral | Increased}.** {2–4 sentences: what changed in
the design, the facts that drove the verdict, and the most important thing to fix.}

| Severity | Introduced | Worsened | Pre-existing (not graded) | Improvements |
|---|---|---|---|---|
| High | | | | |
| Medium | | | | |
| Low | | | | |

{Optional: a "Tactical pattern" note, from synthesis.md §6.}

## Metrics snapshot

| Metric | Base | Head | Δ |
|---|---|---|---|
| Functions touched (added / modified / deleted) | | | |
| Mean depth ratio, touched modules | | | |
| Total cyclomatic complexity, touched functions | | | |
| Pass-through methods (touched) | | | |
| Forwarded-only parameters (touched) | | | |
| Exception types raised (touched public API) | | | |
| Hidden-coupling pairs involving changed files | n/a | | |
| Files spanned by this change / modules | n/a | | |

{1–2 sentences interpreting the deltas. Mention any approximate metrics.}

## Findings

### F1 · {severity} · {red flag ID and name} · `{file}:{line}`
**{Symbol}** · provenance: {introduced|worsened} · symptom: {symptom} · confidence: {c}
{also exhibits: …}

**Problem.** {1–3 sentences.}

**Scenario.** If {change}, then {consequence}.

**Evidence.**
```{lang}
{quoted code}
```
{metric values}

**Deeper alternative.** {sketch}

---
{repeat for each finding, in rank order: severity, then confidence, then hotspot}

## Root-cause groups
{Only if findings were merged: one line per group naming the primary finding and the
findings it absorbed.}

## Design improvements in this change
{Findings with provenance "improved": one bullet each with file:line. Include this
section even if it says "None identified".}

## Pre-existing issues touched by this change
{At most 5 bullets: red flag, file:line, one sentence. Not graded.}

## Visualizations
{Optional. Link each chart: `[Module depth map](viz/depth.html)` with its takeaway.}

## Appendix A: Dismissed candidates
| Candidate | Source (agent / metric) | Reason |
|---|---|---|

## Appendix B: Methodology
- Framework: John Ousterhout, *A Philosophy of Software Design* (2nd ed.). Red-flag IDs refer to the tier files in `ousterhout-core/tiers/`.
- Severity and confidence: `ousterhout-core/rubric.md`.
- Verification: {T4-V verifier agent | orchestrator spot check}; {n} confirmed, {n} downgraded, {n} refuted.
- Raw data: `metrics.json`, `findings/`, `tools/`, `work/diff.patch`.
- Limits: metrics are heuristics and evidence, not verdicts; {approximations}; {skipped tiers}.
````

## Audit variant

Replace the "Revisions" row with "Scope: {whole repo | paths}" and "Commit:
{HEAD_SHA:0:10}". Drop the trend verdict, the Base and Δ metric columns, and the
"Design improvements" and "Pre-existing" sections. After the Summary, add these
sections:

- **Architecture overview:** a table of modules with interface size, implementation size, depth ratio, churn and hotspot score (top 20), and 2–3 sentences on the overall shape.
- **Hotspots:** the top 10 modules by hotspot score, with the findings in each.
- **Recommended strategic investments:** 3–5 numbered refactors. For each, give the findings it resolves, the symptom it reduces, a rough size (S, M or L), and what to do first.
