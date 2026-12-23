import ast
import json
import os
import unittest

import helpers
from archgraph import analyze, config
from archgraph import extract as ext
from archgraph.extract import python as pyx

EXP = json.load(open(os.path.join(helpers.FIXTURES, "python-mini", "expected.json")))


class TestPythonMini(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = helpers.fixture_repo("python-mini")
        cfg = config.load(cls.repo)
        cls.g = ext.run(cls.repo, ["."], cfg)
        cls.a = analyze.run(cls.g, cfg)
        cls.nodes = cls.g.node_map()
        cls.rows = {r["id"]: r for r in cls.a["nodes"]}
        cls.edges = {(e.type, e.src, e.dst): e for e in cls.g.edges}

    @classmethod
    def tearDownClass(cls):
        helpers.cleanup(cls.repo)

    def test_roles_and_labels(self):
        self.assertEqual(sorted(n.id for n in self.g.nodes if n.role == "test"), EXP["tests"])
        for f, label in EXP["labels"].items():
            self.assertEqual(self.nodes[f].label, label)
        self.assertEqual(self.g.meta["lang_meta"]["python"]["roots"][0]["dir"], "src")

    def test_import_edges_and_attrs(self):
        prod = {n.id for n in self.g.nodes if n.role == "prod"}
        got = sorted([e.src, e.dst, e.attrs] for e in self.g.edges if e.type == "import" and e.src in prod)
        self.assertEqual(got, sorted(EXP["import_edges"]))

    def test_type_checking_import_makes_no_cycle(self):
        self.assertEqual(self.a["global"]["sccs"], EXP["sccs"])

    def test_symbol_edges(self):
        for a, b, name in EXP["symbol_edges_present"]:
            e = self.edges.get(("symbol", a, b))
            self.assertIsNotNone(e, "%s -> %s" % (a, b))
            self.assertIn(name, e.names)
        for a, b in EXP["symbol_edges_absent"]:
            self.assertNotIn(("symbol", a, b), self.edges)
        for a, b in EXP["inherit"]:
            self.assertIn(("inherit", a, b), self.edges)

    def test_unused_imports(self):
        self.assertEqual(sorted([u["src"], u["dst"]] for u in self.a["unused_imports"]), EXP["unused_imports"])

    def test_definitions(self):
        for f, defs in EXP["defs_present"].items():
            got = {(d["name"], d["kind"]) for d in self.nodes[f].defs}
            for name, kind in defs:
                self.assertIn((name, kind), got)
        for f, names in EXP["defs_absent"].items():
            got = {d["name"] for d in self.nodes[f].defs}
            for name in names:
                self.assertNotIn(name, got)

    def test_lazy_imports_excluded_from_pull_in(self):
        for f, n in EXP["pull_in"].items():
            self.assertEqual(self.rows[f]["pull_in"], n)
        for f, n in EXP["direct_tests"].items():
            self.assertEqual(self.rows[f]["direct_tests"], n)

    def test_flags(self):
        for f, flags in EXP["flags"].items():
            for k, v in flags.items():
                self.assertEqual(self.nodes[f].flags.get(k), v, "%s %s" % (f, k))
        self.assertIn("facade", self.rows["src/minipkg/__init__.py"]["classes"])
        for f, ext_ in EXP["external"].items():
            self.assertEqual(self.nodes[f].external, ext_)

    def test_weak_entry_markers_keep_package_a_layer(self):
        self.assertEqual(self.a["layers"]["entry"], EXP["entry"])
        self.assertEqual(self.a["layers"]["order"], EXP["order"])

    def test_dynamic_import(self):
        got = [[d["file"], d["module"], d["resolved"]] for d in self.a["dynamic_imports"]]
        self.assertEqual(got, EXP["dynamic"])
        self.assertIn("dynamic-import", {f["type"] for f in self.a["findings"]})

    def test_duplicates_identical_only(self):
        got = [[d["name"], sorted(s[0] for s in d["sites"])] for d in self.a["duplicates"]]
        self.assertEqual(got, EXP["duplicate_identical"])

    def test_fallback_when_unparseable(self):
        f = EXP["fallback_file"]
        try:
            ast.parse(open(os.path.join(self.repo, f)).read())
            parses = True
        except SyntaxError:
            parses = False
        fallback = self.g.meta["lang_meta"]["python"]["fallback_files"]
        if parses:
            self.assertEqual(fallback, [])
        else:
            self.assertEqual(fallback, [f])
            self.assertTrue(all(e.get("recovered") for e in self.g.errors))
            self.assertTrue(self.g.meta["approximate"].get("python"))
        self.assertIn(("symbol", f, "src/minipkg/core/utils.py"), self.edges)


class TestScanRegex(unittest.TestCase):
    def test_regex_scan(self):
        s = pyx.scan_regex("from .a import b, c\nimport x.y as z\n\ndef f():\n    import q\nclass K: pass\nN = 1\n")
        self.assertEqual([(i[0], i[1], i[3]) for i in s.imports], [("from", "a", 1), ("import", None, 0), ("import", None, 0)])
        self.assertTrue(s.imports[2][7])  # indented import is lazy
        self.assertEqual({d["name"] for d in s.defs}, {"f", "K", "N"})


if __name__ == "__main__":
    unittest.main()
