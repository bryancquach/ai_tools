#!/usr/bin/env python3
"""C/C++ extractor for collect_metrics.py (heuristic scanner; stdlib only).

Usage: cpp_metrics.py --root DIR --filelist FILE
Prints the shared extractor JSON schema (see collect_metrics.py) to stdout.

This is not a compiler front end. It blanks comments, strings and preprocessor
lines, then tracks namespace/class/function braces. Results are approximate. If the
`lizard` Python module is importable, its cyclomatic complexity replaces ours.
"""
import argparse
import bisect
import json
import os
import re
import sys

HEADER_EXTS = {".h", ".hh", ".hpp", ".hxx", ".ipp", ".tpp", ".inl"}
NOT_FUNC = {"if", "for", "while", "switch", "catch", "return", "sizeof", "alignof", "decltype",
            "static_assert", "defined", "alignas", "noexcept", "throw", "typeid", "new", "delete",
            "__attribute__", "__declspec", "template", "requires", "co_return", "co_await"}
HIDDEN_NS = {"detail", "details", "internal", "impl", "priv", "private_"}
QUALIFIERS_RE = re.compile(
    r"^(?:\s|const\b|volatile\b|noexcept\b(?:\s*\([^)]*\))?|override\b|final\b|&&|&|"
    r"throw\s*\([^)]*\)|->\s*[^{;=]+?|=\s*0\b|=\s*default\b|=\s*delete\b|requires\b[^{;]*)*$")
NAME_PAREN_RE = re.compile(
    r"(operator\s*\(\s*\)|operator\s*[^\s\w(]+|(?:[A-Za-z_]\w*\s*(?:<[^<>;{}()]*>)?\s*::\s*)*~?[A-Za-z_]\w*)\s*\(")
INCLUDE_RE = re.compile(r'^\s*#\s*include\s*[<"]([^>"]+)[>"]', re.M)


def strip_code(text):
    """Blank comments, string/char literals and preprocessor lines; keep newlines."""
    out = list(text)
    n = len(text)
    i = 0
    at_line_start = True

    def blank(a, b):
        for k in range(a, min(b, n)):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        c = text[i]
        if at_line_start:
            j = i
            while j < n and text[j] in " \t":
                j += 1
            if j < n and text[j] == "#":
                k = j
                while k < n and not (text[k] == "\n" and text[k - 1] != "\\"):
                    k += 1
                blank(j, k)
                i = k
                at_line_start = False
                continue
            at_line_start = False
        if c == "\n":
            at_line_start = True
            i += 1
        elif text.startswith("//", i):
            k = text.find("\n", i)
            k = n if k < 0 else k
            blank(i, k)
            i = k
        elif text.startswith("/*", i):
            k = text.find("*/", i + 2)
            k = n if k < 0 else k + 2
            blank(i, k)
            i = k
        elif c == "R" and i + 1 < n and text[i + 1] == '"' and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")):
            m = re.match(r'R"([^()\\\s]{0,16})\(', text[i:])
            if m:
                end = text.find(")" + m.group(1) + '"', i)
                end = n if end < 0 else end + len(m.group(1)) + 2
                blank(i, end)
                i = end
            else:
                i += 1
        elif c == '"' or (c == "'" and not (i > 0 and text[i - 1].isalnum())):
            q = c
            k = i + 1
            while k < n and text[k] != q and text[k] != "\n":
                k += 2 if text[k] == "\\" else 1
            blank(i, k + 1)
            i = k + 1
        else:
            i += 1
    return "".join(out)


def match_close(s, i, open_c, close_c):
    depth = 0
    for k in range(i, len(s)):
        if s[k] == open_c:
            depth += 1
        elif s[k] == close_c:
            depth -= 1
            if depth == 0:
                return k
    return None


def split_top(s, sep=","):
    parts, depth, cur = [], 0, []
    for ch in s:
        if ch in "(<[{":
            depth += 1
        elif ch in ")>]}":
            depth -= 1
        if ch == sep and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if "".join(cur).strip():
        parts.append("".join(cur))
    return parts


def parse_params(text):
    text = text.strip()
    if text in ("", "void"):
        return [], 0
    names, required = [], 0
    for p in split_top(text):
        p = p.strip()
        has_default = bool(split_top(p, "=")[1:]) if "=" in p else False
        p = split_top(p, "=")[0].strip() if "=" in p else p
        if p == "...":
            names.append("...")
            continue
        p = re.sub(r"\[[^\]]*\]\s*$", "", p)
        m = re.search(r"([A-Za-z_]\w*)\s*$", p)
        tokens = re.findall(r"[A-Za-z_]\w*", p)
        if m and len(tokens) >= 2 and m.group(1) not in ("const", "int", "char", "bool", "float", "double",
                                                           "long", "short", "unsigned", "signed", "auto"):
            names.append(m.group(1))
        else:
            names.append("_unnamed%d" % len(names))
        if not has_default:
            required += 1
    return names, required


def find_function_header(h):
    """Return (name, params_text, rest) if header h looks like a function signature."""
    h2 = h.strip()
    if not h2 or "=" in re.split(r"\(", h2, 1)[0] and not re.search(r"\boperator\b", h2):
        return None
    for m in NAME_PAREN_RE.finditer(h2):
        name = re.sub(r"\s+", "", m.group(1))
        simple = name.split("::")[-1]
        if simple in NOT_FUNC or simple.startswith("__"):
            continue
        open_i = m.end() - 1
        close_i = match_close(h2, open_i, "(", ")")
        if close_i is None:
            return None
        rest = h2[close_i + 1:].strip()
        return name, h2[open_i + 1:close_i], rest
    return None


def classify(header, scope_type):
    h = header.strip()
    if re.search(r"\bnamespace\b", h) and "(" not in h:
        m = re.search(r"\bnamespace\s+([\w:]+)", h)
        return ("namespace", m.group(1) if m else "")
    if re.fullmatch(r"extern\s*", h):
        return ("namespace", None)  # extern "C" block: transparent
    if re.search(r"\benum\b", h):
        return ("block",)
    m = re.search(r"\b(class|struct|union)\b([^;(){}]*)$", h)
    if m:
        decl = re.split(r"(?<!:):(?!:)", m.group(2), 1)[0]
        idents = [t for t in re.findall(r"[A-Za-z_]\w*", decl) if t not in ("final", "alignas")]
        if idents:
            return ("class", idents[-1], m.group(1))
    f = find_function_header(h)
    if f:
        name, params, rest = f
        if rest.startswith(":") and not rest.startswith("::"):
            return ("function", name, params, h)
        if QUALIFIERS_RE.match(rest):
            return ("function", name, params, h)
    return ("block",)


class Scanner:
    def __init__(self, rel, raw):
        self.rel = rel
        self.raw = raw
        self.s = strip_code(raw)
        self.line_starts = [0] + [m.end() for m in re.finditer(r"\n", raw)]
        self.raw_lines = raw.split("\n")
        self.functions, self.decls, self.classes = [], [], []
        self.friends = 0

    def line_of(self, off):
        return bisect.bisect_right(self.line_starts, off)

    def scan(self):
        s = self.s
        n = len(s)
        scopes = [{"type": "namespace", "name": "", "access": "public", "hidden": False, "cls": None}]
        i, seg = 0, 0
        while i < n:
            c = s[i]
            top = scopes[-1]
            if c == "{":
                header = s[seg:i]
                kind = classify(header, top["type"])
                if kind[0] == "function":
                    prev = header.rstrip()[-1:] if header.rstrip() else ""
                    rest_has_init = re.search(r"\)\s*(?:noexcept\s*)?:(?!:)", header) is not None
                    if rest_has_init and (prev.isalnum() or prev in "_>"):
                        j = match_close(s, i, "{", "}")  # member brace-init inside ctor init list
                        i = (j if j is not None else n - 1) + 1
                        continue
                    j = match_close(s, i, "{", "}")
                    j = n - 1 if j is None else j
                    self.add_function(kind, header, seg, i, j, scopes)
                    i, seg = j + 1, j + 1
                    continue
                if kind[0] == "namespace":
                    name = kind[1]
                    hidden = top["hidden"] or (name == "") or (name is not None and name.split("::")[-1] in HIDDEN_NS)
                    scopes.append({"type": "namespace", "name": name or "", "access": "public",
                                   "hidden": hidden if name is not None else top["hidden"], "cls": None})
                    i += 1
                    seg = i
                    continue
                if kind[0] == "class":
                    cls = {"file": self.rel, "name": kind[1], "line": self.line_of(i), "n_methods": 0,
                           "_public": not top["hidden"] and (top["type"] != "class" or top["access"] == "public"),
                           "n_public_methods": 0, "public_fields": 0, "bases": [],
                           "qual": "::".join([x["name"] for x in scopes if x["name"]] + [kind[1]])}
                    m = re.search(r"(?<!:):(?!:)(.*)$", header.strip(), re.S)
                    if m:
                        cls["bases"] = [b.strip() for b in split_top(m.group(1)) if b.strip()]
                    self.classes.append(cls)
                    default = "private" if kind[2] == "class" else "public"
                    scopes.append({"type": "class", "name": kind[1], "access": default,
                                   "hidden": top["hidden"] or top["access"] != "public", "cls": cls})
                    i += 1
                    seg = i
                    continue
                j = match_close(s, i, "{", "}")
                i = (j if j is not None else n - 1) + 1
                continue
            if c == "}":
                if len(scopes) > 1:
                    closed = scopes.pop()
                    if closed["cls"] is not None:
                        closed["cls"]["end_line"] = self.line_of(i)
                i += 1
                seg = i
                continue
            if c == ";":
                self.add_decl(s[seg:i], scopes, seg)
                seg = i + 1
            elif c == ":" and top["type"] == "class" and s[i + 1:i + 2] != ":" and s[i - 1:i] != ":":
                word = s[seg:i].strip()
                if re.fullmatch(r"(public|private|protected)(\s+\w+)?", word):
                    top["access"] = word.split()[0]
                    seg = i + 1
            i += 1

    def qual(self, scopes, name):
        return "::".join([x["name"] for x in scopes if x["name"]] + [name])

    def visibility(self, scopes, header):
        top = scopes[-1]
        if top["type"] == "class":
            return (top["access"] == "public") and not top["hidden"]
        if top["hidden"] or re.search(r"(^|\s)static\s", " " + header.strip()):
            return False
        return True

    def add_decl(self, stmt, scopes, seg):
        top = scopes[-1]
        st = stmt.strip()
        if not st or top["type"] not in ("namespace", "class"):
            return
        if st.startswith("friend"):
            self.friends += 1
            return
        if re.match(r"(using|typedef|static_assert|template\s*<[^>]*>\s*using)\b", st):
            return
        f = find_function_header(st)
        if f and QUALIFIERS_RE.match(f[2]):
            name, ptxt, _ = f
            params, req = parse_params(ptxt)
            pub = self.visibility(scopes, st)
            self.decls.append({"qualname": self.qual(scopes, name), "name": name.split("::")[-1],
                               "n_params": len(params), "public": pub, "line": self.line_of(seg)})
            if top["cls"] is not None:
                top["cls"]["n_methods"] += 1
                if pub:
                    top["cls"]["n_public_methods"] += 1
        elif top["type"] == "class" and top["access"] == "public" and "(" not in st and not st.startswith(("enum", "class", "struct")):
            top["cls"]["public_fields"] += 1

    def add_function(self, kind, header, seg, open_i, close_i, scopes):
        _, name, ptxt, h = kind
        s = self.s
        body = s[open_i + 1:close_i]
        params, n_required = parse_params(ptxt)
        start_off = seg + (len(header) - len(header.lstrip()))
        line = self.line_of(start_off)
        end_line = self.line_of(close_i)
        top = scopes[-1]
        qual = self.qual(scopes, name)
        is_method = top["type"] == "class" or "::" in name
        if top["cls"] is not None:
            top["cls"]["n_methods"] += 1
            if self.visibility(scopes, h):
                top["cls"]["n_public_methods"] += 1
        real = [p for p in params if not p.startswith("_unnamed")]
        complexity = 1 + len(re.findall(r"\b(if|for|while|case|catch)\b", body)) + body.count("&&") + body.count("||") + body.count("?")
        depth = maxd = 0
        for ch in body:
            if ch == "{":
                depth += 1
                maxd = max(maxd, depth)
            elif ch == "}":
                depth -= 1
        statements = max(body.count(";") - 2 * len(re.findall(r"\bfor\s*\(", body)), 0)
        rec = {
            "file": self.rel, "module": None, "name": name.split("::")[-1], "qualname": qual,
            "kind": "method" if is_method else "function", "line": line, "end_line": end_line,
            "params": params, "n_params": len(params), "n_required": n_required,
            "statements": statements, "complexity": complexity, "max_nesting": maxd,
            "public": self.visibility(scopes, h) if top["type"] == "class" or not self.rel_is_source() else None,
            "doc_lines": self.doc_lines_above(line),
            "raises": sorted(set(re.findall(r"\bthrow\s+([A-Za-z_][\w:]*)", body))),
            "handlers": len(re.findall(r"\bcatch\s*\(", body)),
            "broad_handlers": len(re.findall(r"\bcatch\s*\(\s*(?:\.\.\.|(?:const\s+)?std\s*::\s*exception\b)", body)),
            "null_checks": len(re.findall(r"\bnullptr\b|\bNULL\b", body)),
            "passthrough": self.passthrough(body, real),
            "forwarded_only": [],
            "_hidden": top["hidden"] or bool(re.search(r"(^|\s)static\s", " " + h.strip())) and top["type"] != "class",
        }
        if rec["passthrough"] is None:
            rec["forwarded_only"] = self.forwarded_only(body, real)
        self.functions.append(rec)

    def rel_is_source(self):
        return os.path.splitext(self.rel)[1] not in HEADER_EXTS

    def doc_lines_above(self, line):
        n, i = 0, line - 2
        while i >= 0 and re.match(r"\s*(//|/\*|\*|\*/)", self.raw_lines[i]):
            n += 1
            i -= 1
        return n

    @staticmethod
    def unwrap(arg):
        a = arg.strip()
        m = re.fullmatch(r"std\s*::\s*(?:move|forward\s*<[^>]*>)\s*\(\s*([A-Za-z_]\w*)\s*\)", a)
        return m.group(1) if m else a

    def passthrough(self, body, params):
        stmt = body.strip()
        if stmt.count(";") != 1 or not stmt.endswith(";") or re.search(r"\b(if|for|while|switch|try)\b", stmt):
            return None
        m = re.fullmatch(r"(?:return\s+)?(.+?)\s*\((.*)\)\s*;", stmt, re.S)
        if not m or "=" in m.group(1):
            return None
        args = [self.unwrap(a) for a in split_top(m.group(2))]
        pset = set(params)
        fwd = {a for a in args if a in pset}
        extra = sum(1 for a in args if a not in pset)
        ratio = len(fwd) / len(pset) if pset else 1.0
        if ratio >= 0.8 and extra <= 1:
            return {"target": re.sub(r"\s+", "", m.group(1)), "forwarded_ratio": round(ratio, 2), "extra_args": extra}
        return None

    def forwarded_only(self, body, params):
        out = []
        for p in params:
            occ = [m.start() for m in re.finditer(r"(?<![\w.>:])%s\b" % re.escape(p), body)]
            if not occ:
                continue
            callees = set()
            ok = True
            for pos in occ:
                before = body[:pos].rstrip()
                before = re.sub(r"std\s*::\s*(?:move|forward\s*<[^>]*>)\s*\($", "", before).rstrip()
                after = body[pos + len(p):].lstrip()
                after = after[1:].lstrip() if after.startswith(")") and body[:pos].rstrip().endswith("(") and before != body[:pos].rstrip() else after
                if not before.endswith(("(", ",")) or not after.startswith((")", ",")):
                    ok = False
                    break
                depth, k = 0, len(before) - 1
                while k >= 0:
                    ch = before[k]
                    if ch == ")":
                        depth += 1
                    elif ch == "(":
                        if depth == 0:
                            break
                        depth -= 1
                    k -= 1
                m = re.search(r"([A-Za-z_][\w:]*(?:\s*(?:\.|->)\s*[A-Za-z_]\w*)*)\s*$", before[:max(k, 0)])
                callee = re.sub(r"\s+", "", m.group(1)) if m else ""
                if not callee or callee.split("::")[-1] in NOT_FUNC:
                    ok = False
                    break
                callees.add(callee)
            if ok:
                out.append({"param": p, "callees": sorted(callees)})
        return out


def lizard_ccn(path):
    try:
        import lizard  # type: ignore
    except ImportError:
        return None
    try:
        info = lizard.analyze_file(path)
    except Exception:
        return None
    return {f.start_line: f.cyclomatic_complexity for f in info.function_list}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--filelist", required=True)
    a = ap.parse_args()
    with open(a.filelist, encoding="utf-8") as fh:
        files = [l.strip() for l in fh if l.strip()]
    result = {"functions": [], "classes": [], "interface": [], "deps": {}, "calls": [],
              "errors": [], "approximate": True, "tool": "cpp-heuristic-scanner"}
    used_lizard = False
    scanners = []
    for rel in files:
        path = os.path.join(a.root, rel)
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                raw = fh.read()
        except OSError as exc:
            result["errors"].append({"file": rel, "error": str(exc)[:200]})
            continue
        sc = Scanner(rel, raw)
        try:
            sc.scan()
        except Exception as exc:  # keep going on pathological files
            result["errors"].append({"file": rel, "error": "scan failed: %s" % exc})
            continue
        ccn = lizard_ccn(path)
        if ccn:
            used_lizard = True
            for f in sc.functions:
                if f["line"] in ccn:
                    f["complexity"] = ccn[f["line"]]
        result["deps"][rel] = sorted(set(INCLUDE_RE.findall(raw)))
        scanners.append(sc)

    # Module key: path without extension; a source file with no same-path header
    # adopts the unique header with the same basename elsewhere (src/x.cpp <-> include/x.h).
    headers = {}
    for sc in scanners:
        stem, ext = os.path.splitext(sc.rel)
        if ext in HEADER_EXTS:
            headers.setdefault(os.path.basename(stem), []).append(stem)
    stems = {os.path.splitext(sc.rel)[0] for sc in scanners if os.path.splitext(sc.rel)[1] in HEADER_EXTS}

    def module_of(rel):
        stem, ext = os.path.splitext(rel)
        if ext in HEADER_EXTS or stem in stems:
            return stem
        cands = headers.get(os.path.basename(stem), [])
        return cands[0] if len(cands) == 1 else stem

    decl_by_module = {}
    for sc in scanners:
        mod = module_of(sc.rel)
        if not sc.rel_is_source():
            for d in sc.decls:
                decl_by_module.setdefault(mod, []).append(d)

    for sc in scanners:
        mod = module_of(sc.rel)
        public_decls = [d for d in decl_by_module.get(mod, []) if d["public"]]
        suffixes = {"::".join(d["qualname"].split("::")[-2:]) for d in public_decls} | {d["name"] for d in public_decls}
        for f in sc.functions:
            f["module"] = mod
            hidden = f.pop("_hidden")
            if f["public"] is None:  # free/qualified definition in a source file
                key2 = "::".join(f["qualname"].split("::")[-2:])
                f["public"] = (not hidden) and (key2 in suffixes or (f["name"] in suffixes and "::" not in f["qualname"]))
            result["functions"].append(f)
        for c in sc.classes:
            c["module"] = mod
            c.setdefault("end_line", c["line"])
            c.pop("qual", None)
            result["classes"].append(c)
        if not sc.rel_is_source():
            seen = set()
            for d in sc.decls:
                if d["public"]:
                    seen.add((d["qualname"], d["n_params"]))
                    result["interface"].append({"module": mod, "file": sc.rel, "name": d["qualname"], "n_params": d["n_params"]})
            for f in sc.functions:
                if f["public"] and (f["qualname"], f["n_params"]) not in seen:
                    result["interface"].append({"module": mod, "file": sc.rel, "name": f["qualname"], "n_params": f["n_params"]})
            for c in sc.classes:
                if c["_public"]:
                    result["interface"].append({"module": mod, "file": sc.rel, "name": c["name"], "n_params": 0})
        result.setdefault("friends", {})[sc.rel] = sc.friends
    for c in result["classes"]:
        c["public"] = c.pop("_public", True)
    if used_lizard:
        result["tool"] += "+lizard-ccn"
    json.dump(result, sys.stdout)


if __name__ == "__main__":
    main()
