# `.archgraph.json` (optional config)

Read from the repo root automatically, or from `--config FILE`. Without it, components and the layer
order are inferred. Every key is optional. `//` comments are allowed on their own line or after a value.

```jsonc
{
  // Ordered top (entry points) to bottom (foundations). Each file takes the FIRST component whose
  // globs match its repo-relative path, so list specific globs before general ones (io before core).
  // A component named "entry" is the entry-point band (CLIs, bindings, main): it is drawn on top and
  // takes no part in layering. Files matching no glob keep their default component, and those
  // components are ordered by inference below the configured ones.
  "components": [
    {"name": "entry",    "globs": ["*/src/cli/**", "**/bindings.cpp", "rpkg/**"]},
    {"name": "domain",   "globs": ["**/include/acme_domain/**"]},
    {"name": "io",       "globs": ["**/include/acme/io/**"]},
    {"name": "core",     "globs": ["**/include/acme/**"]},
    {"name": "codecs",   "globs": ["codec_a/**", "codec_b/**"]}
  ],
  // Extra allowed edges beyond strict top-to-bottom: [from, to] component names.
  "allowed": [["domain", "codecs"]],
  // C/C++ include search dirs (repo-relative), tried after the including file's own directory and
  // before compile_commands.json / CMake / include/ dirs.
  "include_dirs": ["libacme/src/acme/include"],
  // Files to leave out entirely (globs).
  "ignore": ["**/docker/**"],
  // Commit-subject regex for "fix commits" (case-insensitive) and a history start date.
  "fix_regex": null,
  // Fix commits that are not defects (default: build, warning(s), compile/compilation, format(ting),
  // typo, spelling, lint, CI, docs fixes). They are counted in fixes_excluded, not fixes, so they
  // don't drive risk or unstable hubs. "" disables the exclusion.
  "fix_exclude_regex": null,
  "since": null
}
```

**Globs:** `**` matches any number of directories (including none), `*` matches within one path
segment, `?` matches one character. Globs match the whole path.

**With a configured order:** a layer violation is any import from a component to one listed above
it (unless the pair is in `allowed`). The 3:1 majority rule of the inferred order doesn't apply.

**Writing one from a run:** start from `metrics.txt` `## Layers`. The entry band lists the entry
components; turn each into globs under one `"entry"` component. Then add one component per layer in
the printed order, with globs that match that component's files (`analysis.json` `nodes[].component`
tells you which files belong where). Save it as `{OUT}/archgraph.json` and run the check into a
separate directory, so the main outputs aren't overwritten:
`PYTHONPATH="{SKILL}/scripts" python3 -m archgraph all --paths {SCOPE_PATHS} --config "$OUT/archgraph.json" --out "$OUT/config-check" --no-history`.
Check that `## Layers` lists the same order (with a configured order it prints the upward edges
against it instead of "dropped … majority") and that the violations come out the same, then delete
`$OUT/config-check` before proposing the config.
