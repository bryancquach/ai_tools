import json
import os
import unittest

import helpers
from archgraph import analyze, config
from archgraph import extract as ext
from archgraph import history
from archgraph.scan import strip_c_family

EXP = json.load(open(os.path.join(helpers.FIXTURES, "cpp-mini", "expected.json")))


class TestLexer(unittest.TestCase):
    def test_strip_keeps_lines_and_includes(self):
        src = '#include "a.h" // x\nconst char* r = R"d(\n#include "evil.h"\n)d";\n/* c\n */ int y = 1\'000;\n'
        out = strip_c_family(src)
        self.assertEqual(src.count("\n"), out.count("\n"))
        self.assertIn('#include "a.h"', out)
        self.assertNotIn("evil", out)
        self.assertIn("1'000", out)


class TestCppMini(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = helpers.fixture_repo("cpp-mini")
        cfg = config.load(cls.repo)
        cls.g = ext.run(cls.repo, ["."], cfg)
        files = [n.id for n in cls.g.nodes if n.role in ("prod", "generated")]
        cls.g.history = history.collect(cls.repo, files)
        cls.a = analyze.run(cls.g, cfg)
        cls.nodes = cls.g.node_map()
        cls.imp = {(e.src, e.dst) for e in cls.g.edges if e.type == "import"}
        cls.sym = {(e.src, e.dst) for e in cls.g.edges if e.type == "symbol"}

    @classmethod
    def tearDownClass(cls):
        helpers.cleanup(cls.repo)

    def test_roles(self):
        analysed = sorted(n.id for n in self.g.nodes if n.role in ("prod", "generated"))
        self.assertEqual(analysed, EXP["analysed"])
        self.assertEqual(sorted(n.id for n in self.g.nodes if n.role == "test"), EXP["tests"])

    def test_import_edges(self):
        prod = set(EXP["analysed"])
        got = sorted([a, b] for a, b in self.imp if a in prod and b in prod)
        self.assertEqual(got, sorted(EXP["import_edges"]))

    def test_raw_string_and_comment_includes_ignored(self):
        self.assertEqual(len(self.a["unresolved"]), EXP["unresolved"])
        self.assertNotIn("core", self.nodes["src/main.cpp"].external)

    def test_cycle(self):
        self.assertEqual(self.a["global"]["sccs"], EXP["sccs"])

    def test_symbol_edges(self):
        for a, b in EXP["symbol_edges_present"]:
            self.assertIn((a, b), self.sym, "%s -> %s" % (a, b))
        for a, b in EXP["symbol_edges_absent"]:
            self.assertNotIn((a, b), self.sym, "%s -> %s" % (a, b))

    def test_definitions(self):
        for f, defs in EXP["defs_present"].items():
            got = {(d["name"], d["kind"]) for d in self.nodes[f].defs}
            for name, kind in defs:
                self.assertIn((name, kind), got, f)
        for f, names in EXP["defs_absent"].items():
            got = {d["name"] for d in self.nodes[f].defs}
            for name in names:
                self.assertNotIn(name, got, "%s should not define %s" % (f, name))

    def test_def_lines(self):
        line = {d["name"]: d["line"] for d in self.nodes["include/core/util.h"].defs}
        self.assertEqual(line["kLimitValue"], 9)
        self.assertEqual(line["makeWidget"], 14)

    def test_unused_and_violations(self):
        self.assertEqual(sorted([u["src"], u["dst"]] for u in self.a["unused_imports"]), EXP["unused_imports"])
        self.assertEqual(sorted([v["src"], v["dst"]] for v in self.a["layers"]["violations"]), EXP["violations"])
        names = self.a["layers"]["violations"][0]["names"]
        self.assertIn("FeatureThing", names)

    def test_layers(self):
        self.assertEqual(self.a["layers"]["entry"], EXP["entry"])
        self.assertEqual(self.a["layers"]["order"], EXP["order"])

    def test_duplicates_and_tests(self):
        dups = {d["name"] for d in self.a["duplicates"] if d["kind"] == "macro"}
        self.assertEqual(sorted(dups), EXP["duplicate_macros"])
        rows = {r["id"]: r for r in self.a["nodes"]}
        for f, n in EXP["direct_tests"].items():
            self.assertEqual(rows[f]["direct_tests"], n)

    def test_inheritance_skips_template_params_and_external_bases(self):
        inh = [(c, b.split("::")[-1]) for f, c, b in self.g.meta["inheritance"]]
        for c, b in EXP["inherit"]["present"]:
            self.assertIn((c, b), inh)
        bases = {b for _, b in inh}
        self.assertNotIn("TBase", bases)
        hier = {b for b, _, _ in self.a["inheritance"]["bases"]}
        self.assertNotIn("streambuf", hier)
        self.assertIn("Plain", hier)

    def test_reexport_for(self):
        got = {"%s|%s" % (u["src"], u["dst"]): [r["file"] for r in u.get("reexport_for", [])]
               for u in self.a["unused_imports"]}
        for k, v in EXP["reexport_for"].items():
            self.assertEqual(got[k], v)

    def test_compile_only_tests_do_not_count(self):
        rows = {r["id"]: r for r in self.a["nodes"]}
        for f, n in EXP["direct_tests_include"].items():
            self.assertEqual(rows[f]["direct_tests_include"], n)
            self.assertEqual(rows[f]["direct_tests"], EXP["direct_tests"][f])

    def test_locals_do_not_create_missing_imports(self):
        # locals.h shadows max_pos (auto), reverse_key (comma-continued), max_len (parameter) and
        # Region (enumerator of a local enum class); only regionCount() is a real missing include
        got = {"%s|%s" % (m["src"], m["dst"]): sorted(m["names"]) for m in self.a["missing_imports"]}
        self.assertEqual(got, EXP["missing_imports"])
        # narrow: a file that includes the owner keeps the edge even if a local shares the name
        self.assertIn(("include/core/near.h", "include/core/regions.h"), self.sym)

    def test_class_findings_quote_test_counts(self):
        risk = [f for f in self.a["findings"] if f["type"] == "high-risk"]
        self.assertTrue(risk)
        for f in risk:
            for k in ("direct_tests", "direct_tests_include", "fixes", "fixes_excluded"):
                self.assertIn(k, f["metrics"])

    def test_scan_local_names(self):
        from archgraph.extract.cpp import scan_local_names
        text = ("void f(const Foo& p, int q = 3) {\n auto max_pos = 1;\n bool a = false, b = g(1, 2), c;\n"
                " enum class Group { X, Region };\n for (auto& item : items) {}\n return Group::Region;\n}\n")
        got = scan_local_names(text)
        for name in ("p", "q", "max_pos", "a", "b", "c", "X", "Region", "item"):
            self.assertIn(name, got)
        for name in ("return", "Group", "g", "f"):
            self.assertNotIn(name, got)

    def test_regex_extraction_is_named(self):
        self.assertTrue(any(x.startswith("cpp extraction") for x in self.a["approximations"]))

    def test_history_and_findings(self):
        rows = {r["id"]: r for r in self.a["nodes"]}
        self.assertEqual(rows["src/main.cpp"]["commits"], 1)
        types = {f["type"] for f in self.a["findings"]}
        self.assertTrue({"cycle", "layer-violation", "duplicate-definition", "high-risk"} <= types)
        for f in self.a["findings"]:
            self.assertTrue(f["verify"])
            self.assertEqual(f["status"], "candidate")

    def test_graph_json_roundtrip(self):
        import tempfile
        from archgraph.model import Graph
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "graph.json")
            self.g.dump(p)
            g2 = Graph.load(p)
        self.assertEqual(len(g2.nodes), len(self.g.nodes))
        self.assertEqual(len(g2.edges), len(self.g.edges))


if __name__ == "__main__":
    unittest.main()
