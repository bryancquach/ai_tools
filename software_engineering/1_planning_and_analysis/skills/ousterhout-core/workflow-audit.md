# Workflow: architecture audit

The `design-audit` skill calls this workflow. `CORE` is the absolute path to
`ousterhout-core`. `ARG` holds optional paths given with the skill.

The hard rules are the same as `workflow-pr.md`: read-only on the user's code, write
only inside `{OUT}`, no installs, no GitHub posting.

Supported languages and their `collect_metrics.py --lang` values:

| Language | `--lang` | Extensions |
|---|---|---|
| Python | `python` | `.py` |
| R | `r` | `.R` `.r` |
| C / C++ | `cpp` | `.c` `.cc` `.cpp` `.cxx` `.h` `.hh` `.hpp` `.hxx` `.ipp` `.tpp` `.inl` |

---

## Step 1: Clarify the scope (always ask)
Use **AskUserQuestion**:
- question: "What should the architecture audit cover?"
- options:
  1. **Whole repository**: "Every supported-language file tracked by git."
  2. **Directory or module**: "One or more directories or packages; I'll ask for the paths."
  3. **Specific files**: "A list of files; I'll ask for the paths."

If the user picks 2 or 3 and `ARG` contains no paths, ask in plain text for the paths
and wait for the answer. Check that each path exists and is tracked
(`git ls-files -- <path> | head -1`). Re-ask for any path that isn't. `SCOPE_PATHS` is
`.` for the whole repo, otherwise the given paths. Set `SCOPE_DESC` to a short human
description, such as "whole repository" or "`src/parser/`, `include/mylib/`".

## Step 2: Detect languages
Count tracked files per supported language under `SCOPE_PATHS`
(`git ls-files -- <paths> | grep -E '<ext regex>' | wc -l`).
- `LANGS` = languages with at least 1 file. If `LANGS` is empty, tell the user and stop.
- Record the counts of unsupported languages for the report.
- `LANG_GUIDES` = `{CORE}/languages/<lang>.md` for each language in `LANGS`.

## Step 3: Ask for the mode
Ask exactly as in `workflow-pr.md` step 3. Name the scope and file counts in the
question, and add this to the T1 option's description: "In an audit, T1 samples the
15 highest-hotspot files."

## Step 4: Create the output directory
`LABEL` is `audit-` plus a slug: the repo directory name for the whole repo, or the
first path with `/` replaced by `-` (add `-and-N-more` if there are several paths).
```bash
OUT=$(bash {CORE}/scripts/output_dir.sh "{LABEL}")
git ls-files -- {SCOPE_PATHS} | grep -E '<all supported ext regex>' > "$OUT/work/files.txt"
```
`HEAD_TREE` is the repo root. The audit reviews the working tree as committed at
`HEAD`; if `git status --porcelain -- {SCOPE_PATHS}` isn't empty, say in the report
that uncommitted changes were included. Record `HEAD_SHA=$(git rev-parse HEAD)`.

## Step 5: T0 metrics
For each language in `LANGS`:
```bash
python3 {CORE}/scripts/collect_metrics.py audit --lang <lang> \
  --paths {SCOPE_PATHS} --out "$OUT/metrics-<lang>.json"
```
Run any optional tools from each language guide that are installed, saving output to
`$OUT/tools/`. In the prompts, replace `{OUT}/metrics.json` with the list of
`metrics-<lang>.json` files.

## Step 6: Partition and dispatch reviewers
Start from the roster in `{CORE}/agent-roster.md` for the chosen mode and `TIERS`.
Then fit it to the scope's size, with **at most 10 agents in total**, including T4-V:

- **T1** (audit sampling): give T1 agents only the 15 files with the highest `modules[].hotspot`, combined across languages.
- **T2:** if the scope has more than 40 files, split T2 work by top-level module (directory). Use up to 3 T2 agents in full mode or 2 in quick mode, each with a `SCOPE_FILES` list, and assign the highest-hotspot modules first. In full mode with splits, merge T2-A and T2-B into one T2 agent per partition (T2.1–T2.9).
- **T3:** always whole scope. T3 agents may read outside the scope only to understand callers.
- Mixed languages: each agent gets every guide in `LANG_GUIDES` and covers all languages in its files.

Fill in the prompt template with audit-mode values and launch everything in one
message.

## Step 7: Synthesise
Follow `{CORE}/synthesis.md` steps 1–5 and step 7 (audit ranking and strategic
investments). Skip step 6 (no trend verdict).

## Step 8: Visualise
Follow `{CORE}/visualization.md`, including the audit-only hotspot chart.

## Step 9: Write the report
Write `{OUT}/report.md` following the **audit variant** in `{CORE}/report-template.md`.

## Step 10: Reply to the user
Give:
- the report path;
- 2–3 sentences on the overall architecture;
- the top 3 strategic investments;
- the top 5 findings;
- links to any charts;
- the unsupported languages that weren't reviewed.
