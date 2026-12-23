# Workflow: architecture graph

`SKILL` is the absolute path of the `architecture-graph` skill directory; `CORE` is
`SKILL/../ousterhout-core`. `ARG` holds optional paths given with the skill.

**Hard rules.** Read-only on the user's code. Write only inside `{OUT}`. No installs, no GitHub
posting. Never compile, import or execute the analysed code. Never write into the repo (including
`.archgraph.json`) without asking first.

Supported languages:

| Language | `--langs` | Extensions | Guide |
|---|---|---|---|
| C / C++ | `cpp` | `.c .cc .cpp .cxx .c++ .h .hh .hpp .hxx .ipp .tpp .inl` | `languages/cpp.md` |
| Python | `python` | `.py .pyi` | `languages/python.md` |
| R | `r` | `.R .r` (plus `DESCRIPTION`, `NAMESPACE`) | `languages/r.md` |
| WDL | `wdl` | `.wdl` | `languages/wdl.md` |
| Kotlin | `kotlin` | `.kt` (plus `settings.gradle(.kts)`, `build.gradle(.kts)`) | `languages/kotlin.md` |

A mixed repo is one graph: cross-language edges (pybind11/CPython extensions, Rcpp, WDL command
blocks running scripts, Kotlin resource strings naming WDL files) join the languages. Build
scripts (`setup.py`, `noxfile.py`, `fabfile.py`) are read for configuration but not analysed; Gradle files are read only for the module structure.
R uses `Rscript --vanilla` (base R only) when it is on `PATH`, and a built-in tokenizer otherwise.

---

## Step 1: Clarify the scope (always ask)
Use **AskUserQuestion**:
- question: "What should the architecture graph cover?"
- options:
  1. **Whole repository**: "Every supported-language file tracked by git."
  2. **Directory or module**: "One or more directories; I'll ask for the paths."
  3. **Specific files**: "A list of files; I'll ask for the paths. Graph metrics are weak on small sets."

If the user picks 2 or 3 and `ARG` has no paths, ask in plain text and wait. Check each path with
`git ls-files -- <path> | head -1`; re-ask for any that isn't tracked. `SCOPE_PATHS` is `.` for the
whole repo, otherwise the given paths (repo-relative). `SCOPE_DESC` is a short human description.

## Step 2: Detect languages
Count tracked files per supported extension under `SCOPE_PATHS`
(`git ls-files -- <paths> | grep -E '<ext regex>' | wc -l`). If no supported files exist, tell the
user and stop. Note the unsupported languages and their counts (`.java`, `.js`, `.go`, …) for
the report; `graph.json` `meta.unsupported` records them too. Read `languages/<lang>.md` for each
supported language found. Keep the per-language total: step 5 compares it with the pipeline's prod + generated +
test (+ vendored) count, since the pipeline splits tracked files by role.

## Step 3: Create the output directory
`SLUG` is the repo directory name for the whole repo, otherwise the first path with `/` replaced by
`-` (add `-and-N-more` for several paths).
```bash
OUT=$(bash "{CORE}/scripts/output_dir.sh" "graph-{SLUG}")
```
If `CORE/scripts/output_dir.sh` is missing, do the same inline: `ROOT=$(git rev-parse --show-toplevel)`;
create `$ROOT/CODE-REVIEW/` with a `.gitignore` containing `*` if it has none; use
`CODE-REVIEW/graph-{SLUG}/`, adding `-$(date +%Y%m%d-%H%M%S)` if it exists; `mkdir -p` it with `viz/`.

The shared script also creates `work/`, `findings/` and `tools/`, which this skill doesn't use:
`rmdir "$OUT/work" "$OUT/findings" "$OUT/tools" 2>/dev/null || true`.

Record `HEAD_SHA=$(git rev-parse HEAD)`. If `git status --porcelain -- {SCOPE_PATHS}` is not empty,
note in the report that the working tree (including uncommitted edits) was analysed, while history
covers commits only.

## Step 4: Run the pipeline
```bash
PYTHONPATH="{SKILL}/scripts" python3 -m archgraph all --paths {SCOPE_PATHS} --out "$OUT" [--config FILE]
```
This writes `graph.json`, `analysis.json`, `metrics.txt` and `viz/dependency-network.html`.
The stages can also be run one at a time (`extract`, `history`, `analyze`, `viz`) with the same `--out`.
Useful options: `--langs cpp python`, `--aggregate {auto,on,off}` (directory groups in the viz), `--fix-regex '<regex>'`, `--fix-exclude-regex '<regex>'`, `--since 2022-01-01`,
`--no-history`.
The command exits non-zero if the extractor fails on more than 5% of files; report that and stop.

A `.archgraph.json` at the repo root is used automatically (format and examples: `config.md`).
Without one, layers are inferred.

**Fix commits.** The default regex matches whole words (`fix`, `fixes`, `fixed`, `bug`, `bugfix`,
`crash`, `segfault`, `regression`, `wrong`, `broken`, `incorrect`) and skips "fixed-size". If the
repo's domain vocabulary collides with it (a type called `Bug*`, "crash" as a domain term), pass a
tighter `--fix-regex` and say so in the report. Fix commits whose subject also matches the exclusion
regex (default: "fix build", "fixed warnings", "fix R build", "fix compile/compilation", "fix
format(ting)", "fix typo", "fix spelling", "fix lint", "fix CI", "fix docs", "build fixes", …) are not
defects: they are counted per file in `fixes_excluded` and don't feed `fixes`, risk or the
unstable-hub class. Change it with `--fix-exclude-regex` (or `fix_exclude_regex` in `config.md`;
`''` disables it). Either way, read the subjects of the fix commits behind any claim you make; mixed
subjects ("fixed build and the offset bug") are excluded too, so check a hot spot's `fixes_excluded`.

## Step 5: Sanity-check the extraction (before interpreting anything)
Read the top of `metrics.txt` and check:
1. **Counts**: analysed files + tests (`roles` in the summary line) should add up to the step 2
   per-language totals, minus any `ignore` globs. Check the edges per type are non-zero.
2. **Top 5 hubs** (blast radius table): are they plausible foundations (logging, utilities, core types)?
   A CLI or a test at the top means the roles or include resolution are wrong.
3. **Unresolved internal-looking imports** (`## Unresolved` in `metrics.txt`): below 5% of import
   edges. Above that, look at the include dirs in `graph.json` `meta.lang_meta.cpp.include_dirs` and
   add the missing roots via `--config` (`include_dirs`). For Python check
   `meta.lang_meta.python.roots`; for Kotlin, generated code (jOOQ, Smithy) is counted separately
   under `meta.lang_meta.kotlin.generated`, not as unresolved. Generated headers that live in the build
   tree (for example `*_version.h`) are expected to be unresolved; say so.
4. **Layers**: `## Layers` lists entry components and the inferred order. If the order is clearly
   wrong (for example a utility library above its users), write a config in `{OUT}/archgraph.json`
   (not in the repo; format in `config.md`) with ordered `components` and re-run with
   `--config "$OUT/archgraph.json"`.
5. **Copied files**: `graph.json` `history.copied_from` lists files created by copying another file.
   Their history starts at the copy (renames are still followed). Mention the count in the Method section.

Mention every re-run and why in the report's Method section.

## Step 6: Verify candidates
`analysis.json` `findings[]` holds **candidates** (`status: "candidate"`). Each has `type`, `nodes`,
`edges`, `metrics`, `evidence` and a `verify` recipe. `findings.md` has the full recipe per type.

1. Pick the candidates the report will use. **Always verify:** every `cycle`, `layer-violation`,
   `library-depends-on-entry`, `unstable-hub`, `god-node`, `deep-chain`, `island`, and the top 10
   `high-risk`. **Then sample** the rest, strongest first: the 5 biggest `unused-import` clusters, the
   10 strongest `hidden-coupling` pairs, `duplicate-definition` (macros first), and every
   `missing-import`. Expect 30–60 candidates in a mid-sized repo; don't report on any type you
   didn't check, and count the unchecked ones in the footnote.
2. For each, follow the recipe by **reading the source** at the evidence lines (Read/Grep;
   `git show`/`git log --follow` for history claims). Mark it `confirmed`, `false-positive` or
   `uncertain`, with one line on how you checked. Keep this ledger in `{OUT}/verification.md`.
3. `missing-import` candidates have a high false-positive rate: report one only after reading the code.
4. **Before recommending that an include be deleted**, check `reexport_for` (in `unused_imports`,
   cycle evidence and `metrics.reexports` of unused-import findings): those files reach something
   only through that include and need a direct include first.
5. **Test claims:** `direct_tests` counts test files that import a file *and* use one of its symbols;
   `direct_tests_include` also counts tests that only include it (for example a "headers compile"
   test). Say "no behavioural test" only after grepping the test tree.
6. Expect true findings that look implausible (for example a pure-data header with a dozen unused
   includes causing the only cycle). Verification is there to confirm them as well as reject them.
7. For repos with more than 1000 files you *may* split verification across at most 3 subagents by
   finding type, giving each the candidate JSON and the recipe from `findings.md`. Don't delegate
   interpretation or the report.

## Step 7: Visualise
1. Invoke the **`dataviz`** skill (Skill tool, `skill: "dataviz"`) and follow its checks for anything
   you change. The template already uses its validated palette.
2. Optionally re-build the HTML with a named highlight group for the scatter, once you know what the
   risk cluster is (for example the sort/merge engine):
   ```bash
   PYTHONPATH="{SKILL}/scripts" python3 -m archgraph viz --out "$OUT" \
     --highlight <file ids or labels> --highlight-name "Sort/compare/merge engine" [--title "..."]
   ```
3. **Render check (mandatory).** Find Chrome (`command -v google-chrome chromium`, or
   `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`). Screenshot the dark theme, the
   light theme, and one pinned state (use the top risk file):
   ```bash
   V="$OUT/viz"; sed 's/<html lang="en">/<html lang="en" data-theme="light">/' "$V/dependency-network.html" > "$V/_light.html"
   sed 's/<html lang="en">/<html lang="en" data-theme="dark">/' "$V/dependency-network.html" > "$V/_dark.html"
   "$CHROME" --headless=new --disable-gpu --hide-scrollbars --window-size=1300,3400 --screenshot="$V/shot-dark.png" "file://$V/_dark.html"
   "$CHROME" --headless=new --disable-gpu --hide-scrollbars --window-size=1300,3400 --screenshot="$V/shot-light.png" "file://$V/_light.html"
   "$CHROME" --headless=new --disable-gpu --hide-scrollbars --window-size=1300,1400 --screenshot="$V/shot-pin.png" "file://$V/_light.html#pin=<label>"
   ```
   To check the substitution, look at the tag itself (`head -2 "$V/_light.html"` shows
   `<html lang="en" data-theme="light">`). Don't count `data-theme="light"` with `grep -c`: the
   template's CSS selector `[data-theme="light"]` matches too, so a correct copy gives 2.
   Look at each screenshot (Read tool) for label collisions, overflow and empty sections. Fix what you
   can (a highlight group, a title), then delete the `_light.html`/`_dark.html` copies. If no Chrome is
   found, say so in the report.
   **Large graphs.** Above 400 analysed files the network opens with each directory (within a
   component) collapsed into one group node, and consecutive layers are merged into at most 14
   display bands. The screenshots then show groups. Also take one with a group expanded or a file
   pinned (`#pin=<label>` expands its group). Say in the report that the network opens collapsed.

## Step 8: Write the report
Write `{OUT}/report.md` following `report-template.md`. Every number comes from `analysis.json`
(or `metrics.txt`, which is generated from it); every finding states how it was verified; dropped
candidates are counted in a footnote; approximations are named.

## Step 9: Reply
Reply with:
- the paths of `report.md` and `viz/dependency-network.html`;
- three sentences on the architecture;
- the top 3 risks;
- the top 3 recommendations;
- the approximations used;
- unsupported languages that were skipped (with file counts).

Then offer to write a `.archgraph.json` at the repo root so later runs are reproducible. Build it
from this run, following "Writing one from a run" in `config.md`: the component order (`analysis.json` `layers.order`, with `entry` first and its globs
covering the entry components), any `include_dirs` you had to add, and `fix_regex`/`since` if you set
them. Show the exact content and ask with **AskUserQuestion** ("Write this `.archgraph.json` to the
repo root?": "Write it" / "Don't write it"). Write it only if the user picks "Write it", and never
overwrite an existing one without showing the diff first.
