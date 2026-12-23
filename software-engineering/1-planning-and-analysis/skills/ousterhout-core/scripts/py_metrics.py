#!/usr/bin/env python3
"""Python extractor for collect_metrics.py (stdlib ast only; Python 3.8+).

Usage: py_metrics.py --root DIR --filelist FILE
Prints the shared extractor JSON schema (see collect_metrics.py) to stdout.
Source files are parsed, never imported or executed.
"""
import argparse
import ast
import json
import os
import sys

DEF_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef)
SCOPE_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
NEST_TYPES = tuple(
    t for t in (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith,
                getattr(ast, "TryStar", None), getattr(ast, "Match", None)) if t is not None
)
BRANCH_TYPES = tuple(
    t for t in (ast.If, ast.For, ast.AsyncFor, ast.While, ast.IfExp, ast.ExceptHandler,
                getattr(ast, "match_case", None)) if t is not None
)
BROAD_EXC = {"Exception", "BaseException"}


def unparse(node):
    try:
        return ast.unparse(node)
    except Exception:  # pragma: no cover - very old Python
        return type(node).__name__


def walk_local(node):
    """Descendants of node, not descending into nested function/class bodies."""
    stack = list(ast.iter_child_nodes(node))
    while stack:
        n = stack.pop()
        yield n
        if not isinstance(n, SCOPE_TYPES + (ast.Lambda,)):
            stack.extend(ast.iter_child_nodes(n))


def max_nesting(node, depth=0):
    best = depth
    for field, value in ast.iter_fields(node):
        children = value if isinstance(value, list) else [value]
        for child in children:
            if not isinstance(child, ast.AST) or isinstance(child, SCOPE_TYPES + (ast.Lambda,)):
                continue
            # `elif` is an If alone in the parent's orelse: same depth.
            is_elif = (isinstance(node, ast.If) and field == "orelse"
                       and isinstance(child, ast.If) and len(children) == 1)
            nd = depth + 1 if isinstance(child, NEST_TYPES) and not is_elif else depth
            best = max(best, max_nesting(child, nd))
    return best


def exc_name(node):
    if node is None:
        return None
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return unparse(node)


def is_broad_handler(h):
    if h.type is None:
        return True
    types = h.type.elts if isinstance(h.type, ast.Tuple) else [h.type]
    return any(exc_name(t) in BROAD_EXC for t in types)


def body_without_docstring(fn):
    body = list(fn.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
            and isinstance(body[0].value.value, str):
        body = body[1:]
    return body


def param_names(fn, is_method):
    a = fn.args
    pos = list(getattr(a, "posonlyargs", [])) + list(a.args)
    names = [p.arg for p in pos]
    n_pos_defaults = len(a.defaults)
    required = names[: len(names) - n_pos_defaults] if n_pos_defaults else list(names)
    if a.vararg:
        names.append("*" + a.vararg.arg)
    for p, d in zip(a.kwonlyargs, a.kw_defaults):
        names.append(p.arg)
        if d is None:
            required.append(p.arg)
    if a.kwarg:
        names.append("**" + a.kwarg.arg)
    if is_method and names and names[0] in ("self", "cls", "mcs", "metacls"):
        if required and required[0] == names[0]:
            required = required[1:]
        names = names[1:]
    return names, len(required)


def bare(p):
    return p.lstrip("*")


def direct_call_args(call):
    """(Name node, kind) pairs that are passed directly as arguments to call."""
    out = []
    for a in call.args:
        if isinstance(a, ast.Starred) and isinstance(a.value, ast.Name):
            out.append(a.value)
        elif isinstance(a, ast.Name):
            out.append(a)
    for k in call.keywords:
        if isinstance(k.value, ast.Name):
            out.append(k.value)
    return out


def passthrough_info(fn, params):
    body = body_without_docstring(fn)
    if len(body) != 1 or not isinstance(body[0], (ast.Return, ast.Expr)):
        return None
    value = body[0].value
    if isinstance(value, ast.Await):
        value = value.value
    if not isinstance(value, ast.Call):
        return None
    pset = {bare(p) for p in params}
    direct = {n.id for n in direct_call_args(value)}
    forwarded = pset & direct
    n_args = len(value.args) + len(value.keywords)
    extra = n_args - len([1 for n in direct_call_args(value) if n.id in pset])
    ratio = (len(forwarded) / len(pset)) if pset else 1.0
    if ratio >= 0.8 and extra <= 1:
        return {"target": unparse(value.func), "forwarded_ratio": round(ratio, 2), "extra_args": extra}
    return None


def forwarded_only(fn, params):
    pset = {bare(p) for p in params}
    if not pset:
        return []
    loads = {}
    for n in ast.walk(fn):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in pset:
            loads.setdefault(n.id, []).append(id(n))
    direct = {}
    for n in ast.walk(fn):
        if isinstance(n, ast.Call):
            callee = unparse(n.func)
            for a in direct_call_args(n):
                if a.id in pset:
                    direct.setdefault(a.id, {})[id(a)] = callee
    out = []
    for p in sorted(pset):
        ids = loads.get(p, [])
        d = direct.get(p, {})
        if ids and all(i in d for i in ids):
            out.append({"param": p, "callees": sorted(set(d.values()))})
    return out


def function_record(fn, rel, qualname, kind, public):
    is_method = kind == "method"
    params, n_required = param_names(fn, is_method)
    local = list(walk_local(fn))
    complexity = 1
    for n in local:
        if isinstance(n, BRANCH_TYPES):
            complexity += 1
        elif isinstance(n, ast.BoolOp):
            complexity += len(n.values) - 1
        elif isinstance(n, ast.comprehension):
            complexity += len(n.ifs)
    raises = sorted({exc_name(n.exc) for n in local if isinstance(n, ast.Raise) and n.exc is not None})
    handlers = [n for n in local if isinstance(n, ast.ExceptHandler)]
    null_checks = 0
    for n in local:
        if isinstance(n, ast.Compare):
            operands = [n.left] + list(n.comparators)
            if any(isinstance(o, ast.Constant) and o.value is None for o in operands):
                null_checks += 1
    doc = ast.get_docstring(fn)
    pt = passthrough_info(fn, params)
    return {
        "file": rel, "module": rel, "name": fn.name, "qualname": qualname, "kind": kind,
        "line": fn.lineno, "end_line": getattr(fn, "end_lineno", fn.lineno),
        "params": params, "n_params": len(params), "n_required": n_required,
        "statements": sum(1 for n in local if isinstance(n, ast.stmt)),
        "complexity": complexity, "max_nesting": max_nesting(fn),
        "public": public, "doc_lines": len(doc.splitlines()) if doc else 0,
        "raises": raises, "handlers": len(handlers),
        "broad_handlers": sum(1 for h in handlers if is_broad_handler(h)),
        "null_checks": null_checks, "passthrough": pt,
        "forwarded_only": [] if pt else forwarded_only(fn, params),
    }


def is_public_name(name):
    return not name.startswith("_") or (name.startswith("__") and name.endswith("__"))


def module_all(tree):
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets):
            if isinstance(node.value, (ast.List, ast.Tuple)):
                return {e.value for e in node.value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)}
    return None


def resolve_import(rel, node):
    if isinstance(node, ast.Import):
        return [a.name for a in node.names]
    parts = rel[:-3].split("/") if rel.endswith(".py") else rel.split("/")
    package = parts[:-1]  # a/b/c.py -> a.b ; a/b/__init__.py -> a.b
    if node.level:
        keep = len(package) - (node.level - 1)
        base = package[:max(keep, 0)]
    else:
        base = []
    mod = base + (node.module.split(".") if node.module else [])
    out = []
    if mod:
        out.append(".".join(mod))
    for a in node.names:
        if a.name != "*":
            out.append(".".join(mod + [a.name]))
    return out


def analyse(root, rel, result):
    path = os.path.join(root, rel)
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            src = fh.read()
        tree = ast.parse(src, filename=rel)
    except (SyntaxError, ValueError, OSError) as exc:
        result["errors"].append({"file": rel, "error": str(exc).splitlines()[0][:200]})
        return
    exported = module_all(tree)

    def top_public(name):
        return (name in exported) if exported is not None else is_public_name(name)

    def visit(body, prefix, owner_public, in_class, class_name=None):
        for node in body:
            if isinstance(node, DEF_TYPES):
                qual = prefix + node.name
                if in_class:
                    kind, public = "method", owner_public and is_public_name(node.name)
                elif prefix:
                    kind, public = "nested", False
                else:
                    kind, public = "function", top_public(node.name)
                rec = function_record(node, rel, qual, kind, public)
                result["functions"].append(rec)
                if public and kind == "function":
                    result["interface"].append({"module": rel, "file": rel, "name": qual, "n_params": rec["n_params"]})
                elif public and kind == "method" and not (node.name.startswith("__") and node.name not in ("__init__", "__call__")):
                    if node.name != "__init__":
                        result["interface"].append({"module": rel, "file": rel, "name": qual, "n_params": rec["n_params"]})
                visit(node.body, qual + ".", False, False)
            elif isinstance(node, ast.ClassDef):
                qual = prefix + node.name
                public = (top_public(node.name) if not prefix else owner_public and is_public_name(node.name))
                methods = [n for n in node.body if isinstance(n, DEF_TYPES)]
                init = next((m for m in methods if m.name == "__init__"), None)
                result["classes"].append({
                    "file": rel, "module": rel, "name": qual, "line": node.lineno,
                    "end_line": getattr(node, "end_lineno", node.lineno),
                    "n_methods": len(methods),
                    "n_public_methods": sum(1 for m in methods if is_public_name(m.name) and not m.name.startswith("__")),
                    "bases": [unparse(b) for b in node.bases],
                    "public_fields": None,
                })
                if public:
                    n_init = param_names(init, True)[0] if init else []
                    result["interface"].append({"module": rel, "file": rel, "name": qual, "n_params": len(n_init)})
                visit(node.body, qual + ".", public, True, qual)

    visit(tree.body, "", True, False)

    deps = []
    calls = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            deps.extend(resolve_import(rel, node))
        elif isinstance(node, ast.Call) and (node.args or node.keywords):
            f = node.func
            callee = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else None)
            if callee is None:
                continue
            args = []
            for a in node.args:
                if isinstance(a, ast.Starred):
                    args.append("*")
                    break
                args.append(repr(a.value) if isinstance(a, ast.Constant) else None)
            kwargs = {k.arg: (repr(k.value.value) if isinstance(k.value, ast.Constant) else None)
                      for k in node.keywords if k.arg is not None}
            calls.append({"file": rel, "callee": callee, "line": node.lineno, "args": args, "kwargs": kwargs})
    result["deps"][rel] = sorted(set(deps))
    result["calls"].extend(calls)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--filelist", required=True)
    a = ap.parse_args()
    with open(a.filelist, encoding="utf-8") as fh:
        files = [l.strip() for l in fh if l.strip()]
    result = {"functions": [], "classes": [], "interface": [], "deps": {}, "calls": [],
              "errors": [], "approximate": False, "tool": "python-ast"}
    for rel in files:
        analyse(a.root, rel, result)
    json.dump(result, sys.stdout)


if __name__ == "__main__":
    main()
