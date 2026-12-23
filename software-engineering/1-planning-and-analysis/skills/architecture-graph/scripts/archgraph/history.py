"""Git history: rename-aware churn, fix commits, authors, recent activity and co-change.

``git log --follow`` per file is mandatory (IMPLEMENTATION-PLAN.md §12, lesson 1): without
it, files that moved lose almost all their history. Above ``FOLLOW_CAP`` files, a single
``git log --name-status -M`` pass with a rename map is used instead.
"""
import datetime
import re
import subprocess
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations

from .config import DEFAULT_FIX_EXCLUDE_REGEX, DEFAULT_FIX_REGEX

FOLLOW_CAP = 3000
COCHANGE_MIN_FILES, COCHANGE_MAX_FILES, COCHANGE_MIN_SUPPORT = 2, 15, 3


SEP = "\x1f"


def _log_follow(repo, f, since):
    """Rename-aware history of one file that stops where the file was created by a copy.

    ``git log --follow`` follows copies as well as renames: a file created by copying another
    inherits the source's whole history. Each commit's ``--name-status`` entry is read newest
    first; the walk ends at the first ``C`` (copy) entry, which is kept as the creation commit.
    Returns (file, rows, copied_from) with copied_from = {"from", "commit", "date"} or None.
    """
    cmd = ["git", "-C", repo, "log", "--follow", "--no-merges", "--name-status",
           "--format=@@" + SEP.join(["%H", "%ae", "%ad", "%s"]), "--date=short"]
    if since:
        cmd.append("--since=" + since)
    out = subprocess.run(cmd + ["--", f], capture_output=True, text=True, errors="replace").stdout
    rows, copied = [], None
    current = None
    for line in out.splitlines():
        if line.startswith("@@"):
            if copied:
                break
            parts = line[2:].split(SEP, 3)
            current = parts if len(parts) == 4 else None
            if current:
                rows.append(current)
            continue
        if current and line[:1] == "C" and "\t" in line:
            fields = line.split("\t")
            copied = {"from": fields[1], "commit": current[0][:10], "date": current[2]}
    return f, rows, copied


def _log_bulk(repo, files, since):
    """One pass over history with rename tracking; maps old paths onto current ones."""
    cmd = ["git", "-C", repo, "log", "--no-merges", "--name-status", "-M", "--format=@@%H|%ae|%ad|%s", "--date=short"]
    if since:
        cmd.append("--since=" + since)
    out = subprocess.run(cmd, capture_output=True, text=True, errors="replace").stdout
    current = set(files)
    alias = {f: f for f in files}  # historical path -> current path
    per_file = defaultdict(list)
    commit = None
    # git log is newest first, so renames are seen before the older path's commits
    for line in out.splitlines():
        if line.startswith("@@"):
            commit = line[2:].split("|", 3)
            continue
        if not line.strip() or commit is None:
            continue
        parts = line.split("\t")
        status = parts[0]
        if status.startswith("R") and len(parts) == 3:
            old, new = parts[1], parts[2]
            if new in alias:
                alias[old] = alias[new]
                per_file[alias[new]].append(commit)
        elif len(parts) >= 2 and parts[-1] in alias:
            per_file[alias[parts[-1]]].append(commit)
    return {f: per_file.get(f, []) for f in current}


def _commit_order(repo):
    out = subprocess.run(["git", "-C", repo, "log", "--no-merges", "--format=%H"],
                         capture_output=True, text=True, errors="replace").stdout
    return {h: i for i, h in enumerate(out.split())}


def collect(repo, files, fix_regex=None, since=None, today=None, workers=8, fix_exclude_regex=None):
    """History for ``files``. Returns the ``history`` block of graph.json.

    ``fixes`` counts defect-like fix commits: the subject matches ``fix_regex`` and not
    ``fix_exclude_regex`` (build, warning, format, typo, lint, CI and docs fixes; those are counted
    in ``fixes_excluded``). ``fix_exclude_regex=""`` disables the exclusion.
    """
    fix_rx = re.compile(fix_regex or DEFAULT_FIX_REGEX, re.I)
    if fix_exclude_regex is None:
        fix_exclude_regex = DEFAULT_FIX_EXCLUDE_REGEX
    excl_rx = re.compile(fix_exclude_regex, re.I) if fix_exclude_regex else None
    today = today or datetime.date.today()
    try:
        recent_cut = today.replace(year=today.year - 2).isoformat()
    except ValueError:  # 29 February
        recent_cut = (today - datetime.timedelta(days=730)).isoformat()
    method = "follow-stop-at-copy"
    copies = {}
    if len(files) > FOLLOW_CAP:
        method = "bulk-rename-map"
        logs = _log_bulk(repo, files, since)
    else:
        with ThreadPoolExecutor(workers) as pool:
            results = list(pool.map(lambda f: _log_follow(repo, f, since), sorted(files)))
        logs = {f: rows for f, rows, _ in results}
        copies = {f: c for f, _, c in results if c}
    per_file = {}
    commit_files = defaultdict(set)
    subjects = {}
    for f in sorted(logs):
        rows = logs[f]
        seen = set()
        commits = fixes = excluded = recent = 0
        authors = set()
        dates = []
        for h, ae, ad, subj in rows:
            if h in seen:
                continue
            seen.add(h)
            commits += 1
            authors.add(ae.lower())
            dates.append(ad)
            if fix_rx.search(subj):
                if excl_rx is not None and excl_rx.search(subj):
                    excluded += 1
                else:
                    fixes += 1
            if ad >= recent_cut:
                recent += 1
            commit_files[h].add(f)
            subjects[h] = (ad, subj)
        per_file[f] = {"commits": commits, "fixes": fixes, "fixes_excluded": excluded, "recent": recent,
                       "authors": len(authors),
                       "first": min(dates) if dates else None, "last": max(dates) if dates else None}
    co = Counter()
    order = _commit_order(repo)  # git log order: newest first, stable for same-day commits
    bounded = sorted((h for h, fs in commit_files.items() if COCHANGE_MIN_FILES <= len(fs) <= COCHANGE_MAX_FILES),
                     key=lambda h: (order.get(h, len(order)), h))
    for h in bounded:
        for a, b in combinations(sorted(commit_files[h]), 2):
            co[(a, b)] += 1
    pairs = [[a, b, c] for (a, b), c in sorted(co.items(), key=lambda kv: (-kv[1], kv[0])) if c >= COCHANGE_MIN_SUPPORT]
    # commit-level membership of the co-change commits (2-15 in-scope files), newest first, so
    # analysis can find a pair's shared commits and the files that changed with both
    paired = sorted({f for h in bounded for f in commit_files[h]})
    pos = {f: i for i, f in enumerate(paired)}
    commit_sets = {"files": paired,
                   "commits": [[h[:10], subjects[h][0], subjects[h][1][:100], sorted(pos[f] for f in commit_files[h])]
                               for h in bounded]}
    return {
        "files": per_file, "copied_from": copies, "cochange": pairs, "commit_sets": commit_sets,
        "fix_regex": fix_rx.pattern, "fix_exclude_regex": excl_rx.pattern if excl_rx else None,
        "since": since, "recent_since": recent_cut, "method": method,
        "total_commits": len(commit_files),
    }
