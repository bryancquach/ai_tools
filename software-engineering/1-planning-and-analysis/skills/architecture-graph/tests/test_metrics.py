import unittest

import helpers  # noqa: F401
from archgraph import metrics
from archgraph.config import glob_to_regex


class TestHelpers(unittest.TestCase):
    def test_pct_ranks_ties_take_lowest(self):
        self.assertEqual(metrics.pct_ranks({"a": 1, "b": 1, "c": 5}), {"a": 0.0, "b": 0.0, "c": 1.0})

    def test_top_set(self):
        vals = {str(i): i for i in range(10)}
        self.assertEqual(metrics.top_set(vals, 0.2), {"9", "8"})
        self.assertEqual(metrics.top_set({"a": 0, "b": 0}, 0.5), set())
        self.assertEqual(metrics.top_set(vals, n=1), {"9"})

    def test_globs(self):
        self.assertTrue(glob_to_regex("**/include/acme/**").match("x/src/include/acme/a/b.h"))
        self.assertTrue(glob_to_regex("codec_a/**").match("codec_a/a.h"))
        self.assertFalse(glob_to_regex("*/src/*.h").match("a/b/src/x.h"))


class TestScores(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from archgraph import analyze, config, extract, history
        cls.repo = helpers.fixture_repo("cpp-mini")
        cfg = config.load(cls.repo)
        g = extract.run(cls.repo, ["."], cfg)
        g.history = history.collect(cls.repo, [n.id for n in g.nodes if n.role == "prod"])
        cls.a = analyze.run(g, cfg)

    @classmethod
    def tearDownClass(cls):
        helpers.cleanup(cls.repo)

    def test_ranges_and_blast(self):
        rows = {r["id"]: r for r in self.a["nodes"]}
        for r in rows.values():
            self.assertGreaterEqual(r["risk"], 0)
            self.assertLessEqual(r["risk"], 1)
            self.assertLessEqual(r["god"], 1)
        # util.h <- feature.h, other.h <- main.cpp, up.h -> 4 dependents
        self.assertEqual(rows["include/core/util.h"]["blast"], 4)
        self.assertEqual(rows["src/main.cpp"]["blast"], 0)
        self.assertEqual(rows["include/core/util.h"]["exposure"], 0.8)
        self.assertIn("integration", rows["src/main.cpp"]["classes"])

    def test_martin(self):
        c = self.a["components"]
        self.assertEqual(c["core"]["Ce"], 1)  # up.h -> app/feature.h
        self.assertAlmostEqual(c["core"]["I"], 1 / (1 + c["core"]["Ca"]))

    def test_params_recorded(self):
        self.assertIn("risk", self.a["params"])


if __name__ == "__main__":
    unittest.main()
