import json
import os
import unittest

import helpers
from archgraph import analyze, config
from archgraph import extract as ext
from archgraph.extract import crosslang, wdl

EXP = json.load(open(os.path.join(helpers.FIXTURES, "wdl-mini", "expected.json")))


class TestWdlMini(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = helpers.fixture_repo("wdl-mini")
        cfg = config.load(cls.repo)
        cls.g = ext.run(cls.repo, ["."], cfg)
        cls.a = analyze.run(cls.g, cfg)
        cls.nodes = cls.g.node_map()
        cls.rows = {r["id"]: r for r in cls.a["nodes"]}

    @classmethod
    def tearDownClass(cls):
        helpers.cleanup(cls.repo)

    def test_roles(self):
        self.assertEqual(sorted(n.id for n in self.g.nodes if n.role == "test"), EXP["tests"])

    def test_imports_with_aliases(self):
        got = sorted([e.src, e.dst] for e in self.g.edges if e.type == "import" and e.src.endswith(".wdl"))
        self.assertEqual(got, EXP["import_edges"])

    def test_calls_and_structs(self):
        got = sorted([e.src, e.dst, e.weight, e.names] for e in self.g.edges
                     if e.type == "symbol" and e.src.endswith(".wdl"))
        self.assertEqual(got, EXP["symbol_edges"])

    def test_command_crosslang(self):
        got = sorted([e.src, e.dst, e.via] for e in self.g.edges if e.type == "crosslang")
        self.assertEqual(got, EXP["crosslang"])

    def test_defs(self):
        for f, defs in EXP["defs"].items():
            self.assertEqual(sorted([d["name"], d["kind"]] for d in self.nodes[f].defs), defs)

    def test_dead_task_and_entry(self):
        self.assertEqual(self.g.meta["lang_meta"]["wdl"]["dead_tasks"], EXP["dead_tasks"])
        self.assertIn("dead-task", {f["type"] for f in self.a["findings"]})
        self.assertEqual(self.a["layers"]["entry"], EXP["entry"])
        for f, n in EXP["blast"].items():
            self.assertEqual(self.rows[f]["blast"], n, f)


class TestHelpers(unittest.TestCase):
    def test_strip_comments_keeps_strings(self):
        self.assertEqual(wdl.strip_comments('String a = "x#y" # c\n# d\n'), 'String a = "x#y" \n\n')

    def test_resolve_script_by_suffix(self):
        tracked = ["a/scripts/x.py", "b/scripts/x.py", "c/tool/y.R"]
        by_base = {"x.py": tracked[:2], "y.R": tracked[2:]}
        self.assertEqual(crosslang.resolve_script("/app/b/scripts/x.py", "w.wdl", tracked, by_base), "b/scripts/x.py")
        self.assertIsNone(crosslang.resolve_script("/app/scripts/x.py", "z/w.wdl", tracked, by_base))
        self.assertEqual(crosslang.resolve_script("/opt/y.R", "w.wdl", tracked, by_base), "c/tool/y.R")


if __name__ == "__main__":
    unittest.main()
