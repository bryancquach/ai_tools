# Report template: `{OUT}/report.md`

Follow the structure below. Aim for density: tables for numbers, short paragraphs for
interpretation, every claim tied to a metric and a verified reading of the code. Derive every
conclusion from this run.

**Rules**
- Every number comes from `analysis.json` (or `metrics.txt`). Don't round in ways that change the meaning.
- Every finding says how it was verified ("read lines 40–58", "`git show a1b2c3`", "grep found no use of …").
- Nothing is reported that you didn't verify. A footnote counts the dropped candidates per type
  (false positive / uncertain).
- Name every approximation: `analysis.json` `approximations` lists them (extraction method per
  language, sampled betweenness, skipped transitive reduction, R fallback). Add the history ones:
  fix commits are a keyword proxy (build/warning/format/typo/lint/CI/docs fixes excluded; give the
  excluded count), and the count of files whose history starts at a copy.
- Use file labels (`analysis.json` `nodes[].label`), not full paths, except where the path matters.
- Link to the visualisation (`viz/dependency-network.html`) and give the `#pin=<label>` link for key files.

---

```markdown
# <repo / scope>: a graph and network analysis of the architecture

One paragraph: what was analysed (languages, file counts), at which commit, and the headline result
in two sentences.

Reproduce with: `PYTHONPATH=<skill>/scripts python3 -m archgraph all --paths <...> --out <...>`.
Raw output: `metrics.txt`, `graph.json`, `analysis.json`. Interactive view: `viz/dependency-network.html`.

## 1. Method
- Graphs built and what an edge means (table: graph | edge A → B means | edges).
- Production vs test vs generated files; tests are used only for test reach.
- History: `git log --follow` per file, fix regex, recent window, total commits.
- Layering: inferred (with the rule) or from config; any re-runs and why.
- Caveats: extraction precision, what verification removed, fix commits are a proxy.
- Unsupported languages skipped (with counts) and uncommitted changes, if any.

## 2. At a glance
Table: files / LOC, density, import cycles, symbol cycles, longest chain, redundant edges, unused
imports, max k-core, Louvain vs component modularity.
Paragraph comparing Louvain communities with the component structure: where do natural clusters
agree with directories, and where does a component split into several clusters (or several components
merge into one)?

## 3. Dependency structure
### 3.1 Layer coupling — component matrix (import edges), mark ✗ on violation cells; one paragraph.
### 3.2 Martin metrics — table (component | files | LOC | Ca | Ce | I | A | D); interpret the zone of
pain / zone of uselessness; note that header-only templates / duck typing make A understate abstraction.
### 3.3 Layer violations (verified) — numbered, with the used symbols and the fix.
### 3.4 Cycles — each cycle, which edge is the cheap break.
### 3.5 Depth — the longest chain as a code block; name the spine.

## 4. God nodes
### 4.1 Foundational hubs — table (file | LOC | direct users | transitive dependents (%) | commits | fixes | verdict).
### 4.2 God nodes — table (file | LOC | imports | symbol deps | pull-in files / LOC | notes).
Keep integration god nodes (entry points, bindings) separate from library god nodes.

## 5. Bottlenecks
Betweenness leaders and what they connect; articulation points; pull-in / compile cost table for the
heaviest translation units or modules.

## 6. High-risk failure points
State the risk formula. Table of the top 10 (# | file | dependents | LOC | commits | fixes (ratio) |
direct test files | why it's risky). Then **the pattern sentence**: "the risk concentrates in …".
List the fix-commit hot spots (fixes / commits).

## 7. Hidden and implicit coupling
- Co-change without structural links (verified with commits), grouped by the duplicated concern.
  Pairs tagged `shared-dependency` (siblings that change with a common dependency, such as an
  interface and its implementations) are explicit coupling: mention them only as context.
- Reliance on transitive imports (count + strongest examples).
- Duplicate definitions / macro shadowing.
- Unused imports: total, biggest clusters, and which ones matter (cycles, layers, unstable targets).

## 8. Recommendations, ordered by value / effort
Numbered. Each: the change, why (finding ids, e.g. `cycle-1`, `unused-import-3`), expected effect on
the metrics, and risk. Cheap structural fixes first, then test hardening of the risk cluster, then
splits and moves.

---
<sup>Verification: N candidates checked; X confirmed, Y false positives (by type), Z uncertain.
Approximations: …</sup>
```
