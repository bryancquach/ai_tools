import json
import os
import unittest

import helpers
from archgraph import analyze, config
from archgraph import extract as ext

EXP = json.load(open(os.path.join(helpers.FIXTURES, "mixed-mini", "expected.json")))


class TestMixedMini(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = helpers.fixture_repo("mixed-mini")
        old = os.environ.pop("ARCHGRAPH_RSCRIPT", None)
        os.environ["ARCHGRAPH_RSCRIPT"] = "none"  # crosslang doesn't depend on the R parser
        try:
            cfg = config.load(cls.repo)
            cls.g = ext.run(cls.repo, ["."], cfg)
            cls.a = analyze.run(cls.g, cfg)
        finally:
            del os.environ["ARCHGRAPH_RSCRIPT"]
            if old is not None:
                os.environ["ARCHGRAPH_RSCRIPT"] = old
        cls.rows = {r["id"]: r for r in cls.a["nodes"]}

    @classmethod
    def tearDownClass(cls):
        helpers.cleanup(cls.repo)

    def test_crosslang_edges(self):
        got = sorted([e.src, e.dst, e.via] for e in self.g.edges if e.type == "crosslang")
        self.assertEqual(got, EXP["crosslang"])
        for e in self.g.edges:
            if e.type == "crosslang":
                self.assertTrue(e.evidence)

    def test_crosslang_counts_in_blast_across_languages(self):
        for f, n in EXP["blast"].items():
            self.assertEqual(self.rows[f]["blast"], n, f)

    def test_not_unused_and_bindings_not_entry(self):
        self.assertEqual(self.a["unused_imports"], [])
        self.assertEqual(self.a["layers"]["upward_unused"], [])
        for c in EXP["not_entry"]:
            self.assertNotIn(c, self.a["layers"]["entry"])
        self.assertEqual(self.a["global"]["edges"]["crosslang"], len(EXP["crosslang"]))

    def test_build_scripts_skipped(self):
        ids = {n.id for n in self.g.nodes}
        for f in EXP["not_nodes"]:
            self.assertNotIn(f, ids)


if __name__ == "__main__":
    unittest.main()
