"""Shared lexing: comment/string stripping that preserves line numbers, and tokenising."""
import bisect
import re

IDENT_RE = re.compile(r"[A-Za-z_]\w*")
_INCLUDE_AT = re.compile(r'#[ \t]*(?:include|import|include_next)[ \t]*(?:<[^>\n]*>|"[^"\n]*")')


def strip_c_family(src):
    """Remove comments and blank out string/char literals in C/C++ source.

    * Newlines are preserved, so offsets map to the original line numbers.
    * String literals become ``""`` and char literals ``''`` (contents dropped), including
      raw strings ``R"d(...)d"`` and prefixed literals (u8, L, u, U).
    * ``#include`` directives are kept verbatim (minus trailing comments) so the include
      target survives; callers that want usage text blank them with ``blank_includes``.
    """
    out = []
    i, n = 0, len(src)
    line_start = True
    while i < n:
        c = src[i]
        if line_start and c in " \t":
            out.append(c)
            i += 1
            continue
        if line_start and c == "#":
            m = _INCLUDE_AT.match(src, i)
            if m:
                out.append(m.group(0))  # directive and target kept verbatim
                i = m.end()
                line_start = False
                continue
        line_start = False
        if c == "\n":
            out.append(c)
            line_start = True
            i += 1
        elif c == "/" and i + 1 < n and src[i + 1] == "/":
            j = src.find("\n", i)
            # line continuation inside // comment is rare; ignore
            i = n if j < 0 else j
        elif c == "/" and i + 1 < n and src[i + 1] == "*":
            j = src.find("*/", i + 2)
            seg = src[i:(n if j < 0 else j + 2)]
            out.append("\n" * seg.count("\n"))
            i = n if j < 0 else j + 2
        elif c == '"' or (c == "R" and src.startswith('R"', i)) or (c in "uUL8" and _prefixed_string(src, i)):
            i = _skip_string(src, i, out)
        elif c == "'":
            prev = src[i - 1] if i else ""
            if prev.isalnum() and (i + 1 < n and src[i + 1].isalnum()) and _digit_separator(src, i):
                out.append(c)  # C++14 digit separator 1'000
                i += 1
                continue
            j = i + 1
            while j < n and src[j] != "'" and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            out.append("''")
            i = j + 1 if j < n and src[j] == "'" else j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _digit_separator(src, i):
    j = i - 1
    while j >= 0 and (src[j].isalnum() or src[j] == "'"):
        j -= 1
    tok = src[j + 1:i]
    return bool(tok) and tok[0].isdigit()


def _prefixed_string(src, i):
    m = re.match(r'(?:u8|u|U|L)R?"', src[i:i + 4])
    if not m:
        return False
    prev = src[i - 1] if i else ""
    return not (prev.isalnum() or prev == "_")


def _skip_string(src, i, out):
    n = len(src)
    m = re.match(r'(?:u8|u|U|L)?R"([^ ()\\\t\n]{0,16})\(', src[i:i + 24])
    if m and (i == 0 or not (src[i - 1].isalnum() or src[i - 1] == "_")):
        delim = ")" + m.group(1) + '"'
        j = src.find(delim, i + m.end())
        end = n if j < 0 else j + len(delim)
        out.append('""' + "\n" * src[i:end].count("\n"))
        return end
    q = src.find('"', i)
    j = q + 1
    while j < n and src[j] != '"':
        if src[j] == "\\":
            j += 2
            continue
        if src[j] == "\n":
            break
        j += 1
    out.append('""')
    return j + 1 if j < n and src[j] == '"' else j


def blank_lines(text, pattern):
    """Replace every line matching ``pattern`` (a compiled multiline regex) with an empty line."""
    return pattern.sub("", text)


INCLUDE_LINE_RE = re.compile(r"^[ \t]*#[ \t]*(?:include|include_next|import)\b[^\n]*", re.M)


def blank_includes(text):
    return INCLUDE_LINE_RE.sub("", text)


def count_loc(code):
    """Non-blank lines of comment-stripped code."""
    return sum(1 for line in code.splitlines() if line.strip())


class LineIndex:
    """Map character offsets to 1-based line numbers."""

    def __init__(self, text):
        self.starts = [0] + [m.end() for m in re.finditer(r"\n", text)]

    def line(self, offset):
        return bisect.bisect_right(self.starts, offset)
