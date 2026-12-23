# Workflow: PR or branch design review

The `design-review-{python,r,cpp}` skills call this workflow with these parameters:

| Parameter | Meaning |
|---|---|
| `LANG` | `python`, `r` or `cpp`; passed to `collect_metrics.py --lang` |
| `GLOBS` | git pathspecs for the language (for example `'*.py'`) |
| `LANG_GUIDE` | `{CORE}/languages/{LANG}.md` |
| `CORE` | absolute path to `ousterhout-core` |
| `ARG` | the skill argument: a PR number (`149` or `#149`) or a branch name |

Hard rules for the whole workflow:
- Never modify the user's code, never commit, never push, and never comment on the PR.
- Write only inside `{OUT}`, plus a temporary worktree if step 5 needs one.
- Never install tools.

Run everything from the repository root (`git rev-parse --show-toplevel`).

---

## Step 1: Resolve the target
If `ARG` is empty, ask the user (plain text) for a PR number or a branch name to
compare against `main`, and stop until they answer.

```bash
bash {CORE}/scripts/resolve_target.sh "{ARG}"
```
This prints `KEY=VALUE` lines: `KIND`, `LABEL`, `TARGET_DESC`, `HEAD_SHA`, `BASE_REF`,
`BASE_SHA` (the merge-base), `COMMITS`, `PR_URL`, `PR_TITLE`, `HEAD_IS_CHECKED_OUT`.
If it fails, show the error and stop. Typical causes are `gh` not being authenticated
or an unknown branch.

## Step 2: Check scope
```bash
git diff --name-only -M {BASE_SHA} {HEAD_SHA} -- {GLOBS}      # files for this skill
git diff --name-only -M {BASE_SHA} {HEAD_SHA}                 # all changed files
```
- If no files match `GLOBS`, tell the user which languages the diff does contain and which `design-review-*` skill fits them, then stop.
- Note the other-language changed files for the report header. T3 agents may still read them as context.

## Step 3: Ask for the mode (always ask; never assume)
Use **AskUserQuestion**:
- question: "Which review mode should I run for {TARGET_DESC} ({n} {LANG} files changed)?"
- options:
  1. **Full**: "All tiers with 7 parallel reviewers plus a verifier agent (8 agents). Most thorough and most tokens."
  2. **Quick**: "You choose which tiers to run; one reviewer per tier; I verify the findings myself."

If the user picks **Quick**, ask a second **AskUserQuestion** with `multiSelect: true`:
- question: "Which tiers should the quick review run?"
- options:
  - **T1 Local**: "Names, comments, non-obvious code, special cases. Reads the changed files only. Cheapest."
  - **T2 Module**: "Shallow modules, classitis, pass-through methods, overexposure, errors defined away, getters and setters."
  - **T3 System**: "Information leakage, temporal decomposition, pass-through variables, layering, duplication, consistency. Explores the repo. Most expensive."

If the user selects nothing, ask again. The selected set is `TIERS`. Full mode means
`TIERS = {T1, T2, T3}`.

## Step 4: Create the output directory
```bash
OUT=$(bash {CORE}/scripts/output_dir.sh "{LABEL}")
git diff -M {BASE_SHA} {HEAD_SHA} -- {GLOBS} > "$OUT/work/diff.patch"
git diff --name-only -M --diff-filter=d {BASE_SHA} {HEAD_SHA} -- {GLOBS} > "$OUT/work/files.txt"
```
`output_dir.sh` behaves as follows:
- Every review gets its own subdirectory, `CODE-REVIEW/{LABEL}/`, with a `-YYYYmmdd-HHMMSS` suffix if that already exists.
- If `CODE-REVIEW/.gitignore` is missing, it creates one containing `*`, so review output is never tracked. An existing `.gitignore` is left unchanged.

It creates `work/`, `findings/`, `tools/` and `viz/` inside the chosen directory and
prints the path. Use that absolute path as `{OUT}` from now on.

## Step 5: Get the head revision as a readable tree
- If `HEAD_IS_CHECKED_OUT=yes` and `git status --porcelain -- $(cat "$OUT/work/files.txt")` is empty, set `HEAD_TREE` to the repo root.
- Otherwise create a temporary detached worktree. Delete it in step 10.
  ```bash
  HEAD_TREE="${TMPDIR:-/tmp}/design-review-{LABEL}-$$"
  git worktree add --detach "$HEAD_TREE" {HEAD_SHA}
  ```

## Step 6: T0 metrics (always runs, deterministic)
```bash
python3 {CORE}/scripts/collect_metrics.py pr --lang {LANG} \
  --base {BASE_SHA} --head {HEAD_SHA} --out "$OUT/metrics.json"
```
It prints a one-paragraph summary. Read `metrics.json` → `summary` and `meta`. Then
run any optional tools from `LANG_GUIDE` §T0 that are installed, only for the tiers
in `TIERS`, and save their output to `$OUT/tools/`. Note which tools ran.

## Step 7: Dispatch reviewers
Read `{CORE}/agent-roster.md`. From the roster for the chosen mode, pick the agents
whose tier is in `TIERS`. Fill in the prompt template for each with PR-mode values.
Launch them all **in one message**.

Wait for every agent's completion notification. Don't predict or summarise results
before they arrive.

## Step 8: Synthesise
Follow `{CORE}/synthesis.md` steps 1–6. In full mode, launch T4-V after all reviewers
have finished.

## Step 9: Visualise (only if T2 or T3 ran)
Follow `{CORE}/visualization.md`.

## Step 10: Write the report and clean up
1. Write `{OUT}/report.md` following `{CORE}/report-template.md`.
2. If step 5 created a worktree, remove it with `git worktree remove --force "$HEAD_TREE"`. Remove only that worktree.
3. Leave `metrics.json`, `findings/`, `tools/`, `viz/` and `work/` in place as the audit trail.

## Step 11: Reply to the user
Keep it to about 15 lines:
- the report path;
- the trend verdict;
- severity counts;
- the top 3–5 findings as `F#  severity  red flag  file:line  one sentence`;
- links to any charts;
- the other-language files that weren't reviewed, with the skill to run for them.

If `output_dir.sh` created `CODE-REVIEW/.gitignore` on this run, mention it once.
