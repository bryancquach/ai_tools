import json
import os
import shutil
import unittest

import helpers
from archgraph import analyze, config
from archgraph import extract as ext
from archgraph.extract import r as rx

EXP = json.load(open(os.path.join(helpers.FIXTURES, "r-mini", "expected.json")))
HAVE_R = shutil.which("Rscript") is not None


class _RMini:
    RSCRIPT = None  # value for ARCHGRAPH_RSCRIPT

    @classmethod
    def setUpClass(cls):
        cls.repo = helpers.fixture_repo("r-mini")
        old = os.environ.get("ARCHGRAPH_RSCRIPT")
        os.environ["ARCHGRAPH_RSCRIPT"] = cls.RSCRIPT
        try:
            cfg = config.load(cls.repo)
            cls.g = ext.run(cls.repo, ["."], cfg)
            cls.a = analyze.run(cls.g, cfg)
        finally:
            if old is None:
                del os.environ["ARCHGRAPH_RSCRIPT"]
            else:
                os.environ["ARCHGRAPH_RSCRIPT"] = old
        cls.nodes = cls.g.node_map()
        cls.rows = {r["id"]: r for r in cls.a["nodes"]}

    @classmethod
    def tearDownClass(cls):
        helpers.cleanup(cls.repo)

    def edges(self, type_):
        return sorted([e.src, e.dst] for e in self.g.edges if e.type == type_)

    def test_roles_and_labels(self):
        self.assertEqual(sorted(n.id for n in self.g.nodes if n.role == "test"), EXP["tests"])
        for f, label in EXP["labels"].items():
            self.assertEqual(self.nodes[f].label, label)

    def test_source_is_the_only_import(self):
        self.assertEqual(self.edges("import"), EXP["import_edges"])

    def test_cross_file_use_without_import(self):
        got = sorted([e.src, e.dst, sorted(e.names)] for e in self.g.edges if e.type == "symbol")
        self.assertEqual(got, EXP["symbol_edges"])
        self.assertEqual(self.edges("inherit"), EXP["inherit_edges"])

    def test_definitions_s4_r6(self):
        for f, defs in EXP["defs"].items():
            got = sorted([d["name"], d["kind"]] for d in self.nodes[f].defs)
            self.assertEqual(got, defs)

    def test_flags_and_external(self):
        for f, flags in EXP["flags"].items():
            for k, v in flags.items():
                self.assertEqual(self.nodes[f].flags.get(k), v)
        for f, e in EXP["external"].items():
            self.assertEqual(self.nodes[f].external, e)

    def test_namespace_duplicates(self):
        got = [[d["name"], d.get("namespace"), sorted(s[0] for s in d["sites"])] for d in self.a["duplicates"]]
        self.assertEqual(got, EXP["duplicates"])

    def test_symbol_based_blast(self):
        for f, exp in EXP["rows"].items():
            for k, v in exp.items():
                self.assertEqual(self.rows[f][k], v, "%s %s" % (f, k))

    def test_layers(self):
        self.assertEqual(self.a["layers"]["order"], EXP["order"])


@unittest.skipUnless(HAVE_R, "Rscript not installed")
class TestRMiniRscript(_RMini, unittest.TestCase):
    RSCRIPT = shutil.which("Rscript") or "none"

    def test_not_approximate(self):
        self.assertEqual(self.g.meta["approximate"], {})
        self.assertIn("getParseData", self.g.meta["extraction"]["r"])


class TestRMiniFallback(_RMini, unittest.TestCase):
    RSCRIPT = "none"

    def test_approximate(self):
        self.assertTrue(self.g.meta["approximate"]["r"])
        self.assertTrue(any("r extraction is approximate" in x for x in self.a["approximations"]))


class TestTokenizer(unittest.TestCase):
    def test_roles(self):
        toks = rx.tokenize_fallback('f <- function(a, b = 2) { x$y(z, n = 1); pkg::g(r"(raw)") }  # c\n')
        got = [(t.type, t.text) for t in toks if t.type.startswith(("SYMBOL", "EQ", "NS", "STR", "LEFT", "FUNC"))]
        self.assertEqual(got, [("SYMBOL", "f"), ("LEFT_ASSIGN", "<-"), ("FUNCTION", "function"),
                               ("SYMBOL_FORMALS", "a"), ("SYMBOL_FORMALS", "b"), ("EQ_FORMALS", "="),
                               ("SYMBOL", "x"), ("SYMBOL_FUNCTION_CALL", "y"), ("SYMBOL", "z"),
                               ("SYMBOL_SUB", "n"), ("EQ_SUB", "="), ("SYMBOL_PACKAGE", "pkg"),
                               ("NS_GET", "::"), ("SYMBOL_FUNCTION_CALL", "g"), ("STR_CONST", 'r"(raw)"')])

    @unittest.skipUnless(HAVE_R, "Rscript not installed")
    def test_matches_r_parser_on_fixture(self):
        repo = helpers.fixture_repo("r-mini")
        try:
            files = ["minir/R/geometry.R", "minir/R/counter.R", "minir/R/shapes.R", "scripts/run.R"]
            toks, errs = rx.run_rscript(shutil.which("Rscript"), repo, files)
            self.assertEqual(errs, {})
            for f in files:
                with open(os.path.join(repo, f)) as fh:
                    fb = rx.tokenize_fallback(fh.read())
                self.assertEqual([(t.line, t.type, t.text) for t in toks[f]], [(t.line, t.type, t.text) for t in fb], f)
        finally:
            helpers.cleanup(repo)


if __name__ == "__main__":
    unittest.main()
