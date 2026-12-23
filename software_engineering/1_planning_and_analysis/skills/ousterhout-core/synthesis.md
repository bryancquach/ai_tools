# Synthesis (T4)

The orchestrator does this after all reviewers finish. In full mode, a verifier agent
(T4-V) does step 3.

## 1. Collect
Read every `{OUT}/findings/*.json`. If a file is missing or isn't valid JSON, ask that
agent once with `SendMessage` to rewrite it. If it still fails, record the agent as
failed in the report's methodology section. Don't fabricate its findings.

## 2. Validate
Drop findings with no `scenario`, `evidence` or `alternative`, and record them as
"dropped (incomplete)". Normalise `red_flag` to an ID from the tier files.

## 3. Verify
Check each `high` or `medium` finding by trying to **refute** it:
- Does the quoted evidence exist at `HEAD_TREE` at that location?
- Does any "Not a problem when" guard for that red flag apply?
- For leakage and duplication: are the other places real, and do they encode the *same* decision?
- For provenance `introduced` or `worsened`: is the problem actually in the diff (`{OUT}/work/diff.patch`)?

Outcomes: `confirmed`, `downgraded` (lower severity or confidence, with a reason) or
`refuted` (move it to the dismissed appendix, with a reason).

**Full mode:** spawn T4-V with the prompt below. **Quick mode:** do the check yourself
for `high` and `medium` findings; spot-check `low` ones.

### Verifier prompt (T4-V)

```
You are verifier T4-V for an Ousterhout-style design review. Your job is to try to
REFUTE each finding, not to confirm it. Read-only: write nothing except your output file.

Read: {CORE}/rubric.md, and the "Not a problem when" guards in {CORE}/tiers/*.md for
each red flag that appears in the findings.
Code at the reviewed revision: {HEAD_TREE}. Diff: {OUT}/work/diff.patch.
Findings: every file in {OUT}/findings/ except T4-V.json.

For each finding with severity high or medium: open the code, check the evidence, and
check every guard for that red flag. For provenance introduced or worsened, check that
the diff is responsible. Decide: confirmed, downgraded (give new severity and/or
confidence and the reason), or refuted (give the reason).

Write {OUT}/findings/T4-V.json:
{"verdicts": [{"id": "...", "verdict": "confirmed|downgraded|refuted", "severity": "...",
  "confidence": "...", "reason": "..."}]}
Reply in 5 lines or fewer: counts per verdict.
```

## 4. Merge by root cause
Several red flags often describe one underlying design problem. Group findings that
share a `symbol`, a file region or a design decision. Common clusters:

| Cluster | Usual primary flag |
|---|---|
| shallow module + pass-through method + classitis | T2.1, or T2.2 if there are many classes |
| temporal decomposition + information leakage + duplication | T3.1 (name the leaked decision) |
| pass-through variable + same abstraction in adjacent layers | T3.4 if layers are the cause, otherwise T3.3 |
| complexity pushed up + overexposure + errors not defined away | T2.5 |
| hard to pick a name + hard to describe + special-purpose interface | T2.6 (the naming difficulty is the symptom) |

Keep the most explanatory finding as the primary one. Move the others into its `also`
list and combine their evidence. The group's severity is the maximum of its members'.

## 5. Calibrate against metrics
- Contradicted: a "shallow module" finding with `depth_ratio` ≥ 5, or a "leakage" finding whose `fanout` count is 1. Recheck these before keeping them.
- Corroborated: findings backed by a metric that crosses a threshold get one level more confidence (never above `high`).
- Uncovered: candidates in `metrics.flags` that no agent confirmed or dismissed. Look at the top 3 yourself.

## 6. Trend verdict (PR mode)
Decide **Reduced / Neutral / Increased complexity** using judgment, informed by:
- weighted introduced + worsened findings (high = 3, medium = 2, low = 1) against `improved` findings (2 each);
- metric deltas: `modules[].delta.depth_ratio`, `summary` deltas for complexity, parameters, raises, passthroughs and hidden-coupling pairs.

State the verdict together with the two or three facts that drove it.

**Tactical-programming check** (ch. 3, "complexity is incremental"): if 3 or more
introduced findings come from the workaround family (T1.9, T2.3, T2.5, T2.7, T3.3,
T3.5), add a "Tactical pattern" note. It should say that the shortcuts are individually
small but together raise complexity, and name the one strategic investment that would
remove most of them.

## 7. Audit ranking
For audits, rank findings by severity first and then by **hotspot score**
(`modules[].hotspot` = churn × total complexity). Complexity that is modified often
costs the most. Then pick 3–5 **strategic investments**: refactors that each resolve
a root-cause group, with the symptom each one reduces and the findings it closes.
