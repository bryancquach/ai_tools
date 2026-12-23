#!/usr/bin/env python3
"""T0 metrics for the Ousterhout design-review skills (stdlib only).

  collect_metrics.py pr    --lang {python,r,cpp} --base SHA --head SHA --out metrics.json
  collect_metrics.py audit --lang {python,r,cpp} --paths P [P ...]     --out metrics.json

Run from anywhere inside the target git repository. Reads code with `git archive`
(PR mode) or from the working tree (audit mode). It never executes the code it analyses.

Metrics are evidence for reviewers, not verdicts. Heuristic values are listed in
meta.approximations.

Extractor schema (py_metrics.py / r_metrics.R / cpp_metrics.py print this):
  functions: [{file, module, name, qualname, kind, line, end_line, params, n_params,
               n_required, statements, complexity, max_nesting, public, doc_lines,
               raises, handlers, broad_handlers, null_checks,
               passthrough: null | {target, forwarded_ratio, extra_args},
               forwarded_only: [{param, callees}]}]
  classes:   [{file, module, name, line, end_line, n_methods, n_public_methods, bases, public_fields}]
  interface: [{module, file, name, n_params}]     public surface per module
  deps:      {file: [raw dependency strings]}      imports / includes / calls
  calls:     [{file, callee, line, args, kwargs}]  call sites with literal args (Python only)
  errors:    [{file, error}]
  approximate: bool
"""
import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
CPP_EXTS = (".c", ".cc", ".cpp", ".cxx", ".c++", ".h", ".hh", ".hpp", ".hxx", ".ipp", ".tpp", ".inl")
LANGS = {
    "python": {"exts": (".py",), "cmd": [sys.executable, os.path.join(HERE, "py_metrics.py")]},
    "r": {"exts": (".R", ".r"), "cmd": ["Rscript", "--vanilla", os.path.join(HERE, "r_metrics.R")]},
    "cpp": {"exts": CPP_EXTS, "cmd": [sys.executable, os.path.join(HERE, "cpp_metrics.py")]},
}
NUMERIC = ("n_params", "n_required", "statements", "complexity", "max_nesting", "handlers",
           "broad_handlers", "null_checks", "doc_lines")
MAX_COMMITS = 2000
MAX_FILES_PER_COMMIT = 30
MIN_SUPPORT = 3
TRIVIAL_NUMBERS = {"100", "1000", "1024", "255", "256", "0.5", "1.0", "0.0", "2.0", "10.0"}
STRING_RE = re.compile(r'"([^"\\\n]{3,80})"' + r"|'([^'\\\n]{3,80})'")
NUMBER_RE = re.compile(r"(?<![\w.])(\d+\.\d+|\d{3,})(?![\w.])")
COMMENT_LINE_RE = re.compile(r"^\s*(#|//|\*|/\*)")

REPO = None


# --------------------------------------------------------------------------- git
def git(*args, check=True, binary=False):
    r = subprocess.run(["git", *args], cwd=REPO, capture_output=True,
                       **({} if binary else {"text": True, "errors": "replace"}))
    if check and r.returncode != 0:
        err = r.stderr if not binary else r.stderr.decode("utf-8", "replace")
        sys.exit("git %s failed: %s" % (" ".join(args[:3]), err.strip()[:500]))
    return r.stdout


def is_lang(path, lang):
    return path.endswith(LANGS[lang]["exts"])


def tracked_files(rev, lang):
    return [p for p in git("ls-tree", "-r", "--name-only", rev).splitlines() if is_lang(p, lang)]


def materialize(rev, paths, dest):
    """Write the given paths at rev into dest using git archive (chunked)."""
    os.makedirs(dest, exist_ok=True)
    for k in range(0, len(paths), 400):
        chunk = paths[k:k + 400]
        if not chunk:
            continue
        data = git("archive", "--format=tar", rev, "--", *chunk, binary=True)
        with tarfile.open(fileobj=io.BytesIO(data)) as tf:
            members = [m for m in tf.getmembers() if m.isfile() and not os.path.isabs(m.name) and ".." not in m.name.split("/")]
            tf.extractall(dest, members=members)


def run_extractor(lang, root, files, approximations):
    if not files:
        return empty_extract()
    cmd = LANGS[lang]["cmd"]
    if shutil.which(cmd[0]) is None and not os.path.exists(cmd[0]):
        approximations.append("%s extractor unavailable (%s not found); per-function metrics missing" % (lang, cmd[0]))
        return empty_extract()
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
        fh.write("\n".join(files))
        listfile = fh.name
    try:
        r = subprocess.run(cmd + ["--root", root, "--filelist", listfile], capture_output=True, text=True,
                           errors="replace")
    finally:
        os.unlink(listfile)
    if r.returncode != 0:
        approximations.append("%s extractor failed: %s" % (lang, r.stderr.strip()[:300]))
        return empty_extract()
    data = json.loads(r.stdout)
    if isinstance(data.get("deps"), list):  # R writes {} as [] when empty
        data["deps"] = {}
    for key in ("functions", "classes", "interface", "calls", "errors"):
        data.setdefault(key, [])
    return data


def empty_extract():
    return {"functions": [], "classes": [], "interface": [], "deps": {}, "calls": [], "errors": [], "approximate": True}


# --------------------------------------------------------------------------- diff
def changed_files(base, head):
    out = []
    for line in git("diff", "--name-status", "-M", base, head).splitlines():
        parts = line.split("\t")
        status = parts[0][0]
        if status == "R" or status == "C":
            out.append({"status": status, "old": parts[1], "new": parts[2]})
        elif status == "D":
            out.append({"status": status, "old": parts[1], "new": None})
        elif status == "A":
            out.append({"status": status, "old": None, "new": parts[1]})
        else:
            out.append({"status": status, "old": parts[1], "new": parts[1]})
    return out


HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def diff_hunks(base, head, paths):
    """Return ({new_path: [(s,e)]}, {old_path: [(s,e)]}, {new_path: [added lines]}, numstat)."""
    head_r, base_r, added = defaultdict(list), defaultdict(list), defaultdict(list)
    if not paths:
        return head_r, base_r, added
    text = git("diff", "-U0", "--no-color", "-M", base, head, "--", *paths)
    old = new = None
    for line in text.splitlines():
        if line.startswith("--- "):
            old = None if line[4:] == "/dev/null" else line[6:]
        elif line.startswith("+++ "):
            new = None if line[4:] == "/dev/null" else line[6:]
        elif line.startswith("@@"):
            m = HUNK_RE.match(line)
            if not m:
                continue
            a, b = int(m.group(1)), int(m.group(2) or 1)
            c, d = int(m.group(3)), int(m.group(4) or 1)
            if new:
                head_r[new].append((c, c + max(d, 1) - 1))
            if old:
                base_r[old].append((a, a + max(b, 1) - 1))
        elif line.startswith("+") and not line.startswith("+++") and new:
            added[new].append(line[1:])
    return head_r, base_r, added


def overlaps(rng, ranges):
    s, e = rng
    if s is None:
        return False
    e = e or s
    return any(not (e < a or s > b) for a, b in ranges)


# --------------------------------------------------------------------------- aggregates
def keyed(functions):
    """Map (file, qualname#k) -> record, disambiguating duplicates by order."""
    out, seen = {}, Counter()
    for f in functions:
        base_key = (f["file"], f["qualname"])
        k = seen[base_key]
        seen[base_key] += 1
        out[(f["file"], "%s#%d" % (f["qualname"], k) if k else f["qualname"])] = f
    return out


def module_stats(extract):
    stats = defaultdict(lambda: {"interface_units": 0, "interface_size": 0, "impl_size": 0,
                                 "complexity_total": 0, "n_functions": 0, "files": set()})
    for it in extract["interface"]:
        m = stats[it["module"]]
        m["interface_units"] += 1
        m["interface_size"] += 1 + int(it.get("n_params") or 0)
        m["files"].add(it["file"])
    for f in extract["functions"]:
        m = stats[f["module"]]
        m["impl_size"] += int(f.get("statements") or 0)
        m["complexity_total"] += int(f.get("complexity") or 0)
        m["n_functions"] += 1
        m["files"].add(f["file"])
    for m in stats.values():
        m["depth_ratio"] = round(m["impl_size"] / m["interface_size"], 2) if m["interface_size"] else None
        m["files"] = sorted(m["files"])
    return stats


def resolve_deps(lang, extract, all_files):
    """file -> set(files) it statically depends on."""
    index = defaultdict(set)
    for p in all_files:
        parts = p.split("/")
        for k in range(len(parts)):
            index["/".join(parts[k:])].add(p)
    defs = defaultdict(set)
    if lang == "r":
        for f in extract["functions"]:
            if f["kind"] == "function":
                defs[f["name"]].add(f["file"])
    edges = defaultdict(set)
    for src, deps in extract["deps"].items():
        for d in deps:
            targets = set()
            if lang == "python":
                path = d.replace(".", "/")
                targets |= index.get(path + ".py", set()) | index.get(path + "/__init__.py", set())
            elif lang == "cpp":
                targets |= index.get(d.lstrip("./"), set())
            elif lang == "r":
                if d.startswith("call:"):
                    targets |= defs.get(d[5:], set())
                elif d.startswith("source:"):
                    targets |= index.get(d[7:].lstrip("./"), set())
            targets.discard(src)
            edges[src] |= targets
    return edges


def co_change(targets, all_lang_files, rev, lang):
    """Co-change pairs (support >= MIN_SUPPORT) with at least one file in targets."""
    log = git("log", "--format=@@%H", "--name-only", "--no-renames", "-n", str(MAX_COMMITS), rev)
    commits, cur = [], None
    for line in log.splitlines():
        if line.startswith("@@"):
            cur = []
            commits.append(cur)
        elif line.strip() and cur is not None:
            cur.append(line.strip())
    changes, pairs = Counter(), Counter()
    targets = set(targets)
    for files in commits:
        files = sorted(set(files))
        if len(files) > MAX_FILES_PER_COMMIT:
            continue
        changes.update(files)
        tset = [f for f in files if f in targets]
        if not tset:
            continue
        for t in tset:
            for o in files:
                if o != t and (o not in targets or t < o):
                    pairs[(t, o)] += 1
    out = []
    for (a, b), n in pairs.items():
        if n < MIN_SUPPORT:
            continue
        out.append({"a": a, "b": b, "support": n, "confidence": round(n / max(changes[a], 1), 2),
                    "b_is_lang": b in all_lang_files})
    out.sort(key=lambda x: (-x["support"], -x["confidence"]))
    return out[:60], changes, len(commits)


def is_test(path):
    """Heuristic: path is test code (works for files and extension-less module keys)."""
    parts = path.split("/")
    for d in parts[:-1]:
        dl = d.lower()
        if dl in ("test", "tests", "testthat", "testing", "unittests") or dl.endswith(("_test", "_tests", "-test", "-tests")) \
                or dl.startswith(("test_", "tests_")):
            return True
    stem = os.path.splitext(parts[-1])[0]
    sl = stem.lower()
    return sl.startswith(("test_", "test-")) or sl.endswith(("_test", "_tests", "-test")) or stem.endswith(("Test", "Tests"))


def annotate_hidden(pairs, edges, module_of):
    hidden = []
    for p in pairs:
        a, b = p["a"], p["b"]
        if not p["b_is_lang"]:
            p["static_edge"] = None
            continue
        linked = b in edges.get(a, ()) or a in edges.get(b, ()) or (module_of.get(a) and module_of.get(a) == module_of.get(b))
        p["static_edge"] = bool(linked)
        if not linked and not (is_test(a) or is_test(b)):
            hidden.append(p)
    return hidden


def literal_candidates(lines):
    lits = Counter()
    for line in lines:
        if COMMENT_LINE_RE.match(line):
            continue
        for m in STRING_RE.finditer(line):
            s = m.group(1) or m.group(2)
            if s.count(" ") > 3 or not re.search(r"[A-Za-z0-9]", s) or re.fullmatch(r"[%{}\s\w.:]*\{\}[%{}\s\w.:]*", s):
                continue
            lits[s] += 1
        for m in NUMBER_RE.finditer(line):
            if m.group(1) not in TRIVIAL_NUMBERS:
                lits[m.group(1)] += 1
    return lits


CODE_PATHSPECS = ["*" + e for e in sorted({e for l in LANGS.values() for e in l["exts"]} | {".pyi", ".pyx", ".pxd"})]


def grep_files(rev, needle, word=False):
    """Code files (all supported languages) at rev containing needle."""
    args = ["grep", "-l", "-I", "-F"] + (["-w"] if word else []) + ["-e", needle]
    if rev:
        args.append(rev)
    out = git(*args, "--", *CODE_PATHSPECS, check=False)
    files = []
    for line in out.splitlines():
        files.append(line.split(":", 1)[1] if rev and ":" in line else line)
    return files


def grep_count(rev, needle, pathspecs):
    out = git("grep", "-n", "-I", "-F", "-w", "-e", needle, rev, "--", *pathspecs, check=False)
    hits = []
    for line in out.splitlines():
        parts = line.split(":", 3)
        if len(parts) >= 3:
            hits.append((parts[1], int(parts[2]) if parts[2].isdigit() else 0))
    return hits


def slim(f, extra=None):
    keep = ("file", "qualname", "kind", "line", "end_line", "public", "n_params", "n_required",
            "statements", "complexity", "max_nesting", "raises", "null_checks", "passthrough")
    d = {k: f.get(k) for k in keep}
    if extra:
        d.update(extra)
    return d


# --------------------------------------------------------------------------- flags
def compute_flags(funcs, all_head_funcs, calls, lang, status_of=None):
    flags = defaultdict(list)
    by_name = defaultdict(list)
    for f in all_head_funcs:
        by_name[f["name"]].append(f)
    project_names = set(by_name)
    for f in funcs:
        st = {"status": status_of(f)} if status_of else {}
        if f.get("passthrough"):
            flags["passthrough"].append(slim(f, st))
        for fo in f.get("forwarded_only") or []:
            # Only forwarding into this project's own functions is a pass-through-variable lead;
            # handing a parameter to a library call is ordinary use.
            if fo["callees"] and all(_simple(c) in project_names for c in fo["callees"]):
                flags["forwarded_only"].append({"file": f["file"], "qualname": f["qualname"], "line": f["line"],
                                                "param": fo["param"], "callees": fo["callees"], **st})
        if (f.get("n_params") or 0) >= 5:
            flags["many_params"].append(slim(f, st))
        if (f.get("complexity") or 0) >= 10 or (f.get("max_nesting") or 0) >= 4 or (f.get("delta", {}).get("complexity") or 0) >= 5:
            flags["complex"].append(slim(f, dict(st, delta=f.get("delta"))))
        if (f.get("delta", {}).get("null_checks") or 0) >= 1 or (status_of and status_of(f) == "added" and (f.get("null_checks") or 0) >= 2):
            flags["null_check_growth"].append(slim(f, dict(st, delta=f.get("delta"))))
    # forwarded chains: param forwarded to a callee that also only forwards the same name
    fo_index = {(f["name"], fo["param"]) for f in all_head_funcs for fo in (f.get("forwarded_only") or [])}
    for item in flags["forwarded_only"]:
        chain = [item["qualname"]]
        own = _simple(item["qualname"])
        frontier = [c for c in (_simple(x) for x in item["callees"]) if c != own]  # skip overload self-delegation
        seen = {own}
        while frontier:
            nxt = []
            for c in frontier:
                if (c, item["param"]) in fo_index and c not in seen:
                    seen.add(c)
                    chain.append(c)
                    for g in by_name.get(c, []):
                        for fo in g.get("forwarded_only") or []:
                            if fo["param"] == item["param"]:
                                nxt += [_simple(x) for x in fo["callees"]]
            frontier = nxt
        if len(chain) >= 2:
            flags["forwarded_chains"].append({"param": item["param"], "chain": chain, "file": item["file"], "line": item["line"]})
    # constant args (Python): public touched functions whose every call site passes the same literal
    if calls:
        calls_by = defaultdict(list)
        for c in calls:
            if not is_test(c["file"]):  # literals in tests say nothing about production callers
                calls_by[c["callee"]].append(c)
        for f in funcs:
            if not f.get("public"):
                continue
            sites = calls_by.get(f["name"], [])
            if len(sites) < 2:
                continue
            params = [p for p in f.get("params", []) if not p.startswith("*")]
            for idx, pname in enumerate(params):
                vals = []
                for s in sites:
                    v = s["kwargs"].get(pname) if pname in s["kwargs"] else (s["args"][idx] if idx < len(s["args"]) and s["args"][idx] != "*" else "<absent>")
                    vals.append(v)
                present = [v for v in vals if v != "<absent>"]
                if len(present) >= 2 and len(set(present)) == 1 and present[0] is not None and len(present) == len(vals):
                    flags["constant_args"].append({"file": f["file"], "qualname": f["qualname"], "param": pname,
                                                   "value": present[0], "call_sites": len(sites)})
    return flags


# --------------------------------------------------------------------------- modes
def run_pr(args):
    lang = args.lang
    approximations = []
    base, head = args.base, args.head
    changes = [c for c in changed_files(base, head) if (c["new"] and is_lang(c["new"], lang)) or (c["old"] and is_lang(c["old"], lang))]
    all_changes = changed_files(base, head)
    head_files = tracked_files(head, lang)
    base_files = tracked_files(base, lang)
    tmp = tempfile.mkdtemp(prefix="design-review-metrics-")
    try:
        materialize(head, head_files, os.path.join(tmp, "head"))
        materialize(base, base_files, os.path.join(tmp, "base"))
        hx = run_extractor(lang, os.path.join(tmp, "head"), head_files, approximations)
        bx = run_extractor(lang, os.path.join(tmp, "base"), base_files, approximations)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if hx.get("approximate"):
        approximations.append("%s per-function metrics are heuristic (%s)" % (lang, hx.get("tool", "?")))

    paths = sorted({p for c in changes for p in (c["old"], c["new"]) if p})
    head_r, base_r, added = diff_hunks(base, head, paths)
    renamed = {c["old"]: c["new"] for c in changes if c["old"] and c["new"]}
    changed_new = {c["new"] for c in changes if c["new"]}
    deleted_old = {c["old"] for c in changes if c["status"] == "D"}

    hk, bk = keyed(hx["functions"]), keyed(bx["functions"])
    bk_by_new = {(renamed.get(f, f), q): rec for (f, q), rec in bk.items()}
    touched = []
    status = {}
    for key, f in hk.items():
        if f["file"] not in changed_new:
            continue
        b = bk_by_new.get(key)
        hit = overlaps((f["line"], f["end_line"]), head_r.get(f["file"], []))
        if b is not None and not hit:
            hit = overlaps((b["line"], b["end_line"]), base_r.get(b["file"], []))
        if b is None:
            st = "added"
        elif hit:
            st = "modified"
        else:
            continue
        rec = dict(f)
        rec["status"] = st
        if b is not None:
            rec["delta"] = {k: (f.get(k) or 0) - (b.get(k) or 0) for k in NUMERIC}
            rec["delta"]["raises"] = len(f.get("raises") or []) - len(b.get("raises") or [])
            rec["params_changed"] = f.get("params") != b.get("params")
            rec["base_params"] = b.get("params")
        touched.append(rec)
        status[id(f)] = st
    head_keys = set(hk)
    deleted = []
    for (bf, q), b in bk.items():
        nf = renamed.get(bf, bf)
        if bf in deleted_old or (nf in changed_new and (nf, q) not in head_keys):
            deleted.append(slim(b, {"status": "deleted"}))

    # modules
    hs, bs = module_stats(hx), module_stats(bx)
    touched_modules = {f["module"] for f in touched} | {f.get("module") for f in hx["functions"] if f["file"] in changed_new}
    touched_modules |= {b.get("module") for b in bx["functions"] if b["file"] in deleted_old or b["file"] in renamed}
    touched_modules.discard(None)
    modules = []
    for m in sorted(touched_modules):
        if is_test(m):
            continue
        h, b = hs.get(m), bs.get(m)
        entry = {"module": m, "base": _mstat(b), "head": _mstat(h)}
        if h and b:
            entry["delta"] = {k: _sub(h.get(k), b.get(k)) for k in ("interface_size", "impl_size", "depth_ratio", "complexity_total")}
        modules.append(entry)

    # classes in changed files
    base_cls = {(c["module"], c["name"]) for c in bx["classes"]}
    classes = []
    for c in hx["classes"]:
        if c["file"] in changed_new and not is_test(c["file"]):
            classes.append(dict(c, status="existing" if (c["module"], c["name"]) in base_cls else "added"))

    # flags (test code is excluded from flags, modules and the summary)
    prod = [f for f in touched if not is_test(f["file"])]
    flags = compute_flags(prod, hx["functions"], hx.get("calls"), lang, status_of=lambda f: f.get("status"))
    pathspecs = ["*" + e for e in LANGS[lang]["exts"]]
    for f in prod:
        if f["status"] == "added" and f.get("public"):
            hits = [h for h in grep_count(head, f["name"], pathspecs)
                    if not (h[0] == f["file"] and f["line"] <= h[1] <= (f["end_line"] or f["line"]))]
            if len(hits) <= 1:
                flags["single_callsite_public"].append(slim(f, {"call_sites": len(hits), "sites": hits[:3]}))
        if f.get("public") and f.get("raises"):
            n_callers = len({h[0] for h in grep_count(head, f["name"], pathspecs)} - {f["file"]})
            flags["exception_burden"].append({"file": f["file"], "qualname": f["qualname"], "raises": f["raises"],
                                              "caller_files": n_callers,
                                              "burden": len(f["raises"]) * max(n_callers, 1), "status": f["status"]})
    approximations.append("call-site counts use name-based git grep (homonyms inflate counts)")

    # signature ripple
    ripple = []
    changed_all = {c["new"] for c in all_changes if c["new"]}
    for f in prod:
        if f.get("params_changed") and len(f["name"]) >= 3:
            refs = set(grep_files(head, f["name"], word=True)) - {f["file"]}
            if refs:
                ripple.append({"qualname": f["qualname"], "file": f["file"], "line": f["line"],
                               "base_params": f.get("base_params"), "head_params": f.get("params"),
                               "referencing_files": len(refs), "edited_in_pr": len(refs & changed_all),
                               "not_edited": sorted(refs - changed_all)[:15]})
    ripple.sort(key=lambda r: -r["referencing_files"])

    # literal fan-out
    lits = literal_candidates([l for p in added for l in added[p]])
    fan = []
    for lit, _ in lits.most_common(80):
        files = grep_files(head, lit)
        if len(files) >= 2:
            fan.append({"literal": lit, "n_files": len(files), "files": sorted(files)[:12]})
    fan.sort(key=lambda x: -x["n_files"])

    # coupling
    targets = sorted(changed_new)
    pairs, churn, n_commits = co_change(targets, set(head_files), head, lang)
    edges = resolve_deps(lang, hx, head_files)
    module_of = {f["file"]: f["module"] for f in hx["functions"]}
    module_of.update({i["file"]: i["module"] for i in hx["interface"]})
    hidden = annotate_hidden(pairs, edges, module_of)

    # spread
    spread_files = [c["new"] or c["old"] for c in all_changes]
    dirs = Counter(os.path.dirname(p) or "." for p in spread_files)

    summary = _summary_pr(prod, deleted, modules, classes, flags, hidden, spread_files, dirs)
    summary["test_functions_touched"] = len(touched) - len(prod)
    out = {
        "meta": {"mode": "pr", "lang": lang, "base": base, "head": head, "extractor": hx.get("tool"),
                 "approximations": approximations, "history_commits_scanned": n_commits,
                 "extractor_errors": hx.get("errors", [])[:20]},
        "summary": summary,
        "diff": {"files": [{"status": c["status"], "old": c["old"], "new": c["new"]} for c in changes],
                 "spread": {"files_changed_all_languages": len(spread_files), "directories": dict(dirs.most_common())}},
        "functions": [_trim(f) for f in touched],
        "deleted_functions": deleted,
        "modules": modules,
        "classes": classes,
        "flags": {k: v[:60] for k, v in flags.items()},
        "signature_ripple": ripple[:30],
        "fanout": {"literals": fan[:40]},
        "coupling": {"pairs": pairs, "hidden": hidden, "churn": {t: churn.get(t, 0) for t in targets}},
        "friends": {k: v for k, v in (hx.get("friends") or {}).items() if k in changed_new and v},
    }
    return out


def run_audit(args):
    lang = args.lang
    approximations = []
    scope = [p for p in git("ls-files", "--", *args.paths).splitlines() if is_lang(p, lang)]
    all_files = [p for p in git("ls-files").splitlines() if is_lang(p, lang)]
    root = git("rev-parse", "--show-toplevel").strip()
    hx = run_extractor(lang, root, scope, approximations)
    if hx.get("approximate"):
        approximations.append("%s per-function metrics are heuristic (%s)" % (lang, hx.get("tool", "?")))
    stats = module_stats(hx)
    pairs, churn, n_commits = co_change(scope, set(all_files), "HEAD", lang)
    mod_files = defaultdict(set)
    for f in hx["functions"]:
        mod_files[f["module"]].add(f["file"])
    for i in hx["interface"]:
        mod_files[i["module"]].add(i["file"])
    modules = []
    for m, s in stats.items():
        if is_test(m):
            continue
        ch = sum(churn.get(f, 0) for f in mod_files.get(m, ()))
        modules.append({"module": m, **_mstat(s), "churn": ch, "hotspot": ch * s["complexity_total"]})
    modules.sort(key=lambda x: -x["hotspot"])
    prod = [f for f in hx["functions"] if not is_test(f["file"])]
    flags = compute_flags(prod, hx["functions"], hx.get("calls"), lang)
    for f in prod:
        if f.get("public") and f.get("raises"):
            flags["exception_burden"].append({"file": f["file"], "qualname": f["qualname"], "raises": f["raises"]})
    edges = resolve_deps(lang, hx, all_files)
    module_of = {f["file"]: f["module"] for f in hx["functions"]}
    hidden = annotate_hidden(pairs, edges, module_of)
    # literal fan-out within scope
    per_lit = defaultdict(set)
    for p in scope:
        try:
            with open(os.path.join(root, p), encoding="utf-8", errors="replace") as fh:
                for lit in literal_candidates(fh.read().splitlines()):
                    per_lit[lit].add(p)
        except OSError:
            continue
    fan = sorted(({"literal": k, "n_files": len(v), "files": sorted(v)[:12]} for k, v in per_lit.items() if len(v) >= 3),
                 key=lambda x: -x["n_files"])[:50]
    funcs = sorted(prod, key=lambda f: -(f.get("complexity") or 0))
    shallow_classes = [c for c in hx["classes"] if c.get("n_methods") is not None and c["n_methods"] <= 2 and not is_test(c["file"])]
    summary = {
        "files_in_scope": len(scope), "functions": len(hx["functions"]), "classes": len(hx["classes"]),
        "modules": len(modules),
        "median_depth_ratio": _median([m["depth_ratio"] for m in modules if m["depth_ratio"] is not None]),
        "passthrough": len(flags["passthrough"]), "forwarded_only_params": len(flags["forwarded_only"]),
        "forwarded_chains": len(flags["forwarded_chains"]), "complex_functions": len(flags["complex"]),
        "classes_with_le_2_methods": len(shallow_classes), "hidden_coupling_pairs": len(hidden),
        "shared_literals_3plus_files": len(fan),
    }
    return {
        "meta": {"mode": "audit", "lang": lang, "head": git("rev-parse", "HEAD").strip(), "paths": args.paths,
                 "extractor": hx.get("tool"), "approximations": approximations,
                 "history_commits_scanned": n_commits, "extractor_errors": hx.get("errors", [])[:20]},
        "summary": summary,
        "modules": modules,
        "functions_top": [_trim(f) for f in funcs[:60]],
        "classes_small": shallow_classes[:60],
        "flags": {k: v[:80] for k, v in flags.items()},
        "fanout": {"literals": fan},
        "coupling": {"pairs": pairs, "hidden": hidden},
        "friends": {k: v for k, v in (hx.get("friends") or {}).items() if v},
    }


# --------------------------------------------------------------------------- helpers
def _simple(name):
    return re.split(r"\.|::|\$", name)[-1]


def _mstat(s):
    if not s:
        return None
    return {k: s[k] for k in ("interface_units", "interface_size", "impl_size", "depth_ratio", "complexity_total", "n_functions", "files")}


def _sub(a, b):
    if a is None or b is None:
        return None
    return round(a - b, 2)


def _median(xs):
    xs = sorted(xs)
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else round((xs[n // 2 - 1] + xs[n // 2]) / 2, 2)


def _trim(f):
    d = dict(f)
    d.pop("module", None) if d.get("module") == d.get("file") else None
    return d


def _summary_pr(touched, deleted, modules, classes, flags, hidden, spread_files, dirs):
    def tot(key, rows):
        return sum((r.get(key) or 0) for r in rows)
    base_like = [f for f in touched if f["status"] == "modified"]
    depth_h = [m["head"]["depth_ratio"] for m in modules if m.get("head") and m["head"]["depth_ratio"] is not None]
    depth_b = [m["base"]["depth_ratio"] for m in modules if m.get("base") and m["base"]["depth_ratio"] is not None]
    return {
        "functions_added": sum(1 for f in touched if f["status"] == "added"),
        "functions_modified": len(base_like),
        "functions_deleted": len(deleted),
        "complexity_touched_head": tot("complexity", touched),
        "complexity_delta_modified": sum((f.get("delta") or {}).get("complexity", 0) for f in base_like),
        "params_delta_modified": sum((f.get("delta") or {}).get("n_params", 0) for f in base_like),
        "mean_depth_ratio_base": round(sum(depth_b) / len(depth_b), 2) if depth_b else None,
        "mean_depth_ratio_head": round(sum(depth_h) / len(depth_h), 2) if depth_h else None,
        "passthrough_touched": len(flags.get("passthrough", [])),
        "forwarded_only_params_touched": len(flags.get("forwarded_only", [])),
        "raises_types_touched_public": len({r for f in touched if f.get("public") for r in (f.get("raises") or [])}),
        "classes_added": sum(1 for c in classes if c["status"] == "added"),
        "hidden_coupling_pairs": len(hidden),
        "files_changed_all_languages": len(spread_files),
        "directories_changed": len(dirs),
    }


def main():
    global REPO
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="mode", required=True)
    p = sub.add_parser("pr")
    p.add_argument("--lang", choices=sorted(LANGS), required=True)
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--out", required=True)
    a = sub.add_parser("audit")
    a.add_argument("--lang", choices=sorted(LANGS), required=True)
    a.add_argument("--paths", nargs="+", required=True)
    a.add_argument("--out", required=True)
    args = ap.parse_args()
    REPO = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True).stdout.strip()
    if not REPO:
        sys.exit("not inside a git repository")
    result = run_pr(args) if args.mode == "pr" else run_audit(args)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=1, default=list)
    s = result["summary"]
    print("metrics: %s" % args.out)
    print("summary: " + ", ".join("%s=%s" % (k, v) for k, v in s.items()))
    if result["meta"]["approximations"]:
        print("approximations: " + "; ".join(result["meta"]["approximations"]))


if __name__ == "__main__":
    main()
