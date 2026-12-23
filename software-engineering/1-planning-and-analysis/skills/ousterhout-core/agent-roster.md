# Agent roster and reviewer prompt template

## Roster

**Full mode** runs 7 reviewers in parallel, then 1 verifier, for 8 agents in total.

| Agent | Tier file | Red flags | Main `metrics.json` keys | Context allowed |
|---|---|---|---|---|
| T1-A | `tiers/t1-local.md` | T1.1–T1.7 | `functions[].doc_lines` | changed files only |
| T1-B | `tiers/t1-local.md` | T1.8, T1.9 | `functions[].complexity`, `max_nesting`, `null_checks`, `flags.complex`, `flags.null_check_growth` | changed files only |
| T2-A | `tiers/t2-module.md` | T2.1–T2.4, T2.9 | `modules`, `classes`, `flags.passthrough`, `flags.many_params`, `flags.constant_args` | changed modules + callee interfaces |
| T2-B | `tiers/t2-module.md` | T2.5–T2.8 | `flags.exception_burden`, `flags.single_callsite_public`, `flags.constant_args`, `functions[].raises/handlers` | changed modules + callee interfaces |
| T3-A | `tiers/t3-system.md` | T3.1, T3.2, T3.7 | `coupling`, `fanout`, `signature_ripple`, `diff.spread` | whole repo |
| T3-B | `tiers/t3-system.md` | T3.3, T3.4 | `flags.forwarded_only`, `flags.forwarded_chains`, `flags.passthrough` | whole repo |
| T3-C | `tiers/t3-system.md` | T3.5, T3.6 | `fanout.literals`, `{OUT}/tools/*` | whole repo |
| T4-V | `synthesis.md` §Verifier | (verifies all findings) | all | whole repo |

**Quick mode** runs one merged reviewer per tier the user selected (T1, T2, T3: any
subset), for 1–3 agents. The orchestrator verifies the findings itself; there's no T4-V.

| Agent | Red flags |
|---|---|
| T1 | T1.1–T1.9 |
| T2 | T2.1–T2.9 |
| T3 | T3.1–T3.7 |

**Audit mode** uses the same rosters. `workflow-audit.md` may split a tier across
several agents by module for large scopes; give each one a `SCOPE_FILES` list. Stay
under 10 agents in total.

Launch every reviewer in **one message** (parallel `Agent` calls), with
`subagent_type: general-purpose`. Give each agent a `name` equal to its ID so you can
reach it with `SendMessage` if its output file is malformed.

## Reviewer prompt template

Fill in every `{PLACEHOLDER}`. Use absolute paths. Send only the template; don't add
your own opinions about the code, so the review isn't anchored on yours.

```
You are design reviewer {AGENT_ID}. You apply John Ousterhout's "A Philosophy of
Software Design" to {MODE_DESC}.

RULES
- Read-only. Do not edit, create, stage, or commit files anywhere except your one
  output file. Do not install packages. Do not run builds or tests. Do not post to GitHub.
- {SCOPE_RULE}
- Quality over quantity: report each problem once, with evidence. Leave out lint and
  formatter nits.

READ FIRST
1. {CORE}/rubric.md: symptoms, severity, confidence, provenance, JSON schema. Mandatory.
2. {CORE}/{TIER_FILE}: read ONLY the sections for {RED_FLAGS}.
3. {LANG_GUIDES}: read only the parts for your tiers.

INPUTS
- Target: {TARGET_DESC}
- Code at the reviewed revision: {HEAD_TREE}  (read files here with Read and Grep)
- Files in scope: {OUT}/work/files.txt
- Diff (PR mode): {OUT}/work/diff.patch
- Metrics: {OUT}/metrics.json. Your leads: {METRIC_KEYS}. Treat every candidate listed
  under these keys as a lead. Either confirm it as a finding or add it to "dismissed"
  with a reason. Metrics are evidence, not verdicts.
- Tool output (may be empty): {OUT}/tools/
- Architecture graph (may be "none"): {GRAPH_INPUT}
- Context you may read: {CONTEXT_SCOPE}

METHOD
1. Go through your red flags one at a time. For each, search actively using the
   "Look for" heuristics, then check the "Not a problem when" guards.
2. For each finding, write the "If <change>, then <consequence>" scenario. If you
   can't write one, it isn't a finding.
3. Record design improvements too (provenance "improved"), for example a deeper
   module, an error defined away, or a pass-through removed.

OUTPUT
Write one JSON object matching the rubric schema to {OUT}/findings/{AGENT_ID}.json
(agent, tiers_reviewed, findings, dismissed). Then reply in 10 lines or fewer: counts
by severity, plus your top 3 findings as "red_flag, file:line, one sentence".
```

### Values for the placeholders

| Placeholder | PR mode | Audit mode |
|---|---|---|
| `MODE_DESC` | "the code changed by {LABEL} ({BASE_SHA:0:8}..{HEAD_SHA:0:8})" | "an architecture audit of {SCOPE_DESC}" |
| `SCOPE_RULE` | "Review only code affected by the diff. Problems in untouched code are out of scope unless the diff makes them worse or newly depends on them. Report at most 3 pre-existing items, with provenance 'pre-existing'." | "All code in scope is reviewed; provenance is 'pre-existing'. Rank problems in high-churn files (metrics modules[].churn) first." |
| `CONTEXT_SCOPE` | T1: "only the changed files". T2: "the changed modules in full, plus signatures and docs of what they call". T3: "anything in the repository; use git grep, git log -S and git log --follow in {HEAD_TREE}". | Same, with "files in scope" in place of "changed files" |
| `LANG_GUIDES` | `{CORE}/languages/{LANG}.md` | Every guide for a language present in scope |
| `GRAPH_INPUT` | "none" | T3 agents: the `architecture-graph` line from `workflow-audit.md` step 5, or "none". Other tiers: "none" |
