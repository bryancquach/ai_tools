import json
import os
import unittest

import helpers
from archgraph import analyze, config
from archgraph import extract as ext
from archgraph.extract import kotlin as kt

EXP = json.load(open(os.path.join(helpers.FIXTURES, "kotlin-mini", "expected.json")))


class TestKotlinMini(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = helpers.fixture_repo("kotlin-mini")
        cfg = config.load(cls.repo)
        cls.g = ext.run(cls.repo, ["."], cfg)
        cls.a = analyze.run(cls.g, cfg)
        cls.nodes = cls.g.node_map()
        cls.rows = {r["id"]: r for r in cls.a["nodes"]}

    @classmethod
    def tearDownClass(cls):
        helpers.cleanup(cls.repo)

    def edges(self, t):
        return sorted([e.src, e.dst] for e in self.g.edges if e.type == t and e.src.endswith(".kt"))

    def test_roles_and_build_scripts(self):
        self.assertEqual(sorted(n.id for n in self.g.nodes if n.role == "test"), EXP["tests"])
        self.assertFalse(any(n.id.endswith(".kts") for n in self.g.nodes))

    def test_imports_star_alias(self):
        self.assertEqual(self.edges("import"), EXP["import_edges"])

    def test_symbols_same_package_extension(self):
        got = sorted([e.src, e.dst, sorted(e.names)] for e in self.g.edges if e.type == "symbol" and e.src.endswith(".kt"))
        self.assertEqual(got, EXP["symbol_edges"])
        self.assertEqual(self.edges("inherit"), EXP["inherit_edges"])
        self.assertEqual(self.a["missing_imports"], [])  # same-package uses need no import

    def test_resource_crosslang(self):
        got = sorted([e.src, e.dst, e.via] for e in self.g.edges if e.type == "crosslang")
        self.assertEqual(got, EXP["crosslang"])

    def test_defs_components_external(self):
        for f, d in EXP["defs"].items():
            self.assertEqual(sorted([x["name"], x["kind"]] for x in self.nodes[f].defs), d)
        for f, c in EXP["components"].items():
            self.assertEqual(self.nodes[f].component, c)
        for f, e in EXP["external"].items():
            self.assertEqual(self.nodes[f].external, e)
        self.assertEqual(self.g.meta["unresolved"], [])

    def test_gradle(self):
        mods = [[m["dir"], m["name"], m["deps"]] for m in self.g.meta["lang_meta"]["kotlin"]["modules"]]
        self.assertEqual(mods, EXP["modules"])
        got = [[f["metrics"]["module"], f["metrics"]["target_module"]] for f in self.a["findings"]
               if f["type"] == "undeclared-module-dependency"]
        self.assertEqual(got, EXP["undeclared"])
        self.assertIn("generated-dep", {f["type"] for f in self.a["findings"]})

    def test_blast_includes_same_package(self):
        for f, n in EXP["blast"].items():
            self.assertEqual(self.rows[f]["blast"], n)


class TestLexer(unittest.TestCase):
    def test_strip(self):
        code, strings = kt.strip_kotlin('val a = "x ${b.c} $d" /* /* n */ */ // e\nval r = """raw\n$f"""\n')
        self.assertNotIn("x", code.replace("val", ""))
        self.assertIn("b.c", code)
        self.assertIn(" d ", code)
        self.assertEqual(code.count("\n"), 3)
        self.assertEqual([s for _, s in strings], ["x {} {}", "raw\n{}"])

    def test_definitions(self):
        code, _ = kt.strip_kotlin("class A(val x: Int) : B(), C {\n  fun inner() {}\n}\n"
                                  "fun <T> List<T>.second(): T = this[1]\nobject O\ntypealias N = Int\n"
                                  "internal inline fun <reified E : Enum<E>> wireEnum(v: Any?): E? = null\n")
        defs, inh, _ = kt.scan_definitions(code)
        self.assertEqual(sorted((n, k) for n, k, _, _ in defs),
                         [("A", "class"), ("N", "alias"), ("O", "class"), ("second", "ext-func"), ("wireEnum", "func")])
        self.assertEqual(inh, [("A", "B"), ("A", "C")])


if __name__ == "__main__":
    unittest.main()
