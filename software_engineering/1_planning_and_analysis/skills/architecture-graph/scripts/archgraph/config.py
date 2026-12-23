"""Optional .archgraph.json config (repo root or --config), plus glob matching."""
import json
import os
import re

DEFAULTS = {
    "components": [],
    "allowed": [],
    "include_dirs": [],
    "ignore": [],
    "fix_regex": None,
    "fix_exclude_regex": None,
    "since": None,
}

# Whole words only: "fixed-size buffer", "fixedsizebuffer", "PathFixer" and "path fixing"
# are not fix commits. Override per repo with --fix-regex or .archgraph.json "fix_regex".
DEFAULT_FIX_REGEX = (r"\b(?:fix(?:es|ed)?(?![- ]?siz)|bug(?:s|fix(?:es)?)?|hotfix|crash(?:es|ed|ing)?|segfaults?"
                     r"|regressions?|wrong|broken|incorrect)\b")

# Fix commits that are not defect fixes: "fix build", "fixed warnings", "fix R build", "fix clang
# formatting", "fix typo", "fix lint", "fix CI", "docs fixes". A subject matching DEFAULT_FIX_REGEX
# and this is counted in fixes_excluded, not fixes. Override with --fix-exclude-regex or
# .archgraph.json "fix_exclude_regex"; an empty string disables the exclusion.
DEFAULT_FIX_EXCLUDE_REGEX = (
    r"\bfix(?:e[sd]|ing)?\s+(?:(?:the|a|an|some|more|minor|all)\s+)?(?:[\w.+-]+\s+)?"
    r"(?:build(?:s|ing)?|warnings?|compil(?:e|er|ation|ing)|format(?:s|ting)?|typos?|spelling|lint(?:ing|er)?"
    r"|ci|docs?|documentation)\b"
    r"|\b(?:build|warning|compiler?|compilation|format(?:ting)?|typo|lint|ci|docs?)\s+fix(?:es|ed)?\b")


def load(repo, path=None):
    cfg = dict(DEFAULTS)
    p = path or os.path.join(repo, ".archgraph.json")
    cfg["_path"] = None
    if os.path.exists(p):
        with open(p) as fh:
            text = fh.read()
        text = re.sub(r"(?m)^\s*//[^\n]*$", "", text)          # whole-line // comments
        text = re.sub(r'(?m)(?<=[,\[{}\]"0-9el])\s*//[^\n]*$', "", text)  # trailing // comments
        cfg.update(json.loads(text))
        cfg["_path"] = os.path.relpath(p, repo) if path is None else p
    elif path:
        raise FileNotFoundError(path)
    return cfg


_GLOB_CACHE = {}


def glob_to_regex(glob):
    """Translate a path glob with ``**`` (any depth), ``*`` and ``?`` into a compiled regex."""
    if glob in _GLOB_CACHE:
        return _GLOB_CACHE[glob]
    i, out = 0, []
    while i < len(glob):
        c = glob[i]
        if glob.startswith("**/", i):
            out.append(r"(?:.*/)?")
            i += 3
        elif glob.startswith("**", i):
            out.append(r".*")
            i += 2
        elif c == "*":
            out.append(r"[^/]*")
            i += 1
        elif c == "?":
            out.append(r"[^/]")
            i += 1
        else:
            out.append(re.escape(c))
            i += 1
    rx = re.compile("^" + "".join(out) + "$")
    _GLOB_CACHE[glob] = rx
    return rx


def match_any(path, globs):
    return any(glob_to_regex(g).match(path) for g in globs)
