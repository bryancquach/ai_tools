import json
import os
import re
import tempfile
import unittest

import helpers  # noqa: F401
from archgraph import analyze, config, extract
from archgraph.viz import build


class TestVizBuild(unittest.TestCase):
    def test_build_inlines_data(self):
        repo = helpers.fixture_repo("cpp-mini")
        try:
            cfg = config.load(repo)
            g = extract.run(repo, ["."], cfg)
            a = analyze.run(g, cfg)
            with tempfile.TemporaryDirectory() as out:
                g.dump(os.path.join(out, "graph.json"))
                analyze.dump(a, os.path.join(out, "analysis.json"))
                path = build.build(out, highlight=["core/util.h"], highlight_name="Core")
                html = open(path).read()
        finally:
            helpers.cleanup(repo)
        self.assertNotIn("/*__DATA__*/null", html)
        self.assertNotIn("__TITLE__", html)
        m = re.search(r"const DATA = (.*?);\n", html)
        data = json.loads(m.group(1))
        self.assertEqual(len([n for n in data["nodes"] if not n.get("test")]), 15)  # = cpp-mini "analysed"
        self.assertEqual(data["highlight"]["name"], "Core")
        self.assertEqual(len(data["highlight"]["ids"]), 1)
        self.assertEqual([b["kind"] for b in data["bands"]], ["entry", "layer", "layer", "test"])
        self.assertTrue(any(f & 1 for _, _, f in data["inc"]))   # violation flagged
        self.assertTrue(any(f & 2 for _, _, f in data["inc"]))   # cycle flagged
        self.assertEqual(len(data["matrix"]["viol"]), 1)
        self.assertEqual(html.count("</script>"), 1)
        for m_ in data["metrics"]:
            self.assertEqual(m_["th"], sorted(set(m_["th"])))

    def test_thresholds(self):
        self.assertEqual(build.thresholds([0, 0, 0]), [1])
        th = build.thresholds(list(range(100)))
        self.assertEqual(th, sorted(th))
        self.assertLessEqual(len(th), 6)


if __name__ == "__main__":
    unittest.main()
