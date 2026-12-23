"""CLI: python3 -m archgraph extract | history | analyze | viz | all

Run with PYTHONPATH=<skill>/scripts. All output goes to --out (normally CODE-REVIEW/graph-<slug>/).
"""
import argparse
import os
import subprocess
import sys
import time

from . import analyze as anamod
from . import config as cfgmod
from . import extract as extmod
from . import history as histmod
from .model import Graph

ERROR_SHARE_LIMIT = 0.05


def _repo_root(path):
    return subprocess.run(["git", "-C", path, "rev-parse", "--show-toplevel"], check=True,
                          capture_output=True, text=True).stdout.strip()


def _log(msg):
    sys.stderr.write("[archgraph] %s\n" % msg)


def cmd_extract(args, cfg):
    t = time.time()
    g = extmod.run(args.repo, args.paths, cfg, langs=args.langs)
    n = len(g.nodes)
    if n == 0:
        _log("no supported files in scope %s" % args.paths)
        sys.exit(2)
    share = len([e for e in g.errors if not e.get("recovered")]) / n
    g.dump(os.path.join(args.out, "graph.json"))
    by_lang = {}
    for node in g.nodes:
        by_lang.setdefault(node.lang, [0, 0])[0] += 1
    for e in g.edges:
        by_lang.setdefault(g.node_map()[e.src].lang, [0, 0])[1] += 1
    _log("extract: %d files, %d edges, %d errors, %.1fs; per language (files, edges): %s"
         % (n, len(g.edges), len(g.errors), time.time() - t, by_lang))
    if share > ERROR_SHARE_LIMIT:
        _log("ERROR: extractor failed on %.0f%% of files (> %.0f%%); see graph.json errors[]"
             % (100 * share, 100 * ERROR_SHARE_LIMIT))
        sys.exit(3)
    return g


def cmd_history(args, cfg, g=None):
    t = time.time()
    path = os.path.join(args.out, "graph.json")
    g = g or Graph.load(path)
    files = [n.id for n in g.nodes if n.role in ("prod", "generated")]
    excl = args.fix_exclude_regex if args.fix_exclude_regex is not None else cfg.get("fix_exclude_regex")
    g.history = histmod.collect(args.repo, files, fix_regex=args.fix_regex or cfg.get("fix_regex"),
                                since=args.since or cfg.get("since"), fix_exclude_regex=excl)
    g.dump(path)
    _log("history: %d files, %d commits, %d co-change pairs, method=%s, %.1fs"
         % (len(files), g.history["total_commits"], len(g.history["cochange"]), g.history["method"], time.time() - t))
    return g


def cmd_analyze(args, cfg, g=None):
    t = time.time()
    g = g or Graph.load(os.path.join(args.out, "graph.json"))
    a = anamod.run(g, cfg)
    anamod.dump(a, os.path.join(args.out, "analysis.json"))
    anamod.write_metrics_txt(g, a, os.path.join(args.out, "metrics.txt"))
    _log("analyze: %d findings, %.1fs -> analysis.json, metrics.txt" % (len(a["findings"]), time.time() - t))
    return a


def cmd_viz(args, cfg):
    from .viz import build
    out = build.build(args.out, highlight=args.highlight, highlight_name=args.highlight_name, title=args.title,
                      aggregate=args.aggregate)
    _log("viz: %s" % out)


def main(argv=None):
    p = argparse.ArgumentParser(prog="archgraph")
    p.add_argument("cmd", choices=["extract", "history", "analyze", "viz", "all"])
    p.add_argument("--repo", default=".", help="any path inside the git repo (default: cwd)")
    p.add_argument("--paths", nargs="*", default=["."], help="scope, repo-relative (default: whole repo)")
    p.add_argument("--out", required=True, help="output directory")
    p.add_argument("--config", help="config file (default: <repo>/.archgraph.json if present)")
    p.add_argument("--langs", nargs="*", help="restrict to these languages (cpp python r wdl kotlin)")
    p.add_argument("--fix-regex", help="commit-subject regex for fix commits")
    p.add_argument("--fix-exclude-regex", help="fix commits matching this are not defects (build, warning, format, "
                                               "typo, lint, CI, docs fixes by default); '' disables")
    p.add_argument("--since", help="only history since this date (git --since)")
    p.add_argument("--no-history", action="store_true", help="skip git history in `all`")
    p.add_argument("--highlight", nargs="*", help="viz: node ids or labels to highlight in the scatter")
    p.add_argument("--highlight-name", help="viz: name of the highlighted group")
    p.add_argument("--title", help="viz: page title")
    p.add_argument("--aggregate", choices=["auto", "on", "off"], default="auto",
                   help="viz: start with directories collapsed (auto: above 400 files)")
    args = p.parse_args(argv)
    args.repo = _repo_root(args.repo)
    args.paths = [os.path.relpath(os.path.abspath(x), args.repo) if os.path.isabs(x) else x for x in args.paths]
    os.makedirs(args.out, exist_ok=True)
    cfg = cfgmod.load(args.repo, args.config)
    if args.cmd == "extract":
        cmd_extract(args, cfg)
    elif args.cmd == "history":
        cmd_history(args, cfg)
    elif args.cmd == "analyze":
        cmd_analyze(args, cfg)
    elif args.cmd == "viz":
        cmd_viz(args, cfg)
    else:
        g = cmd_extract(args, cfg)
        if not args.no_history:
            g = cmd_history(args, cfg, g)
        cmd_analyze(args, cfg, g)
        os.makedirs(os.path.join(args.out, "viz"), exist_ok=True)
        cmd_viz(args, cfg)


if __name__ == "__main__":
    main()
