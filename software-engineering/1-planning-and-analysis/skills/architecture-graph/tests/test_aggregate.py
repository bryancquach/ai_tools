import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

import helpers
from archgraph import aggregate, analyze, config, extract
from archgraph.viz import build

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def vnode(i, comp, band, test=False):
    return {"id": i, "comp": comp, "band": band, "test": test}


class TestGroups(unittest.TestCase):
    def test_small_graph_stays_file_level(self):
        vn = [vnode("a/x%d.h" % i, "a", 1) for i in range(10)]
        self.assertIsNone(aggregate.plan(vn))
        self.assertIsNotNone(aggregate.plan(vn, "on"))
        self.assertIsNone(aggregate.plan([vnode("a/x%d.h" % i, "a", 1) for i in range(500)], "off"))

    def test_groups_stay_inside_component_and_band(self):
        vn = ([vnode("src/a/f%d.cpp" % i, "a", 1) for i in range(6)]
              + [vnode("src/a/f%d.h" % i, "b", 2) for i in range(6)])    # same directory, two components
        gs = aggregate.groups(vn)
        self.assertEqual(len(gs), 2)
        for g in gs:
            self.assertEqual({vn[m]["comp"] for m in g["members"]}, {g["comp"]})
            self.assertEqual({vn[m]["band"] for m in g["members"]}, {g["band"]})

    def test_depth_respects_unit_budget_and_singletons_stay_files(self):
        vn = [vnode("c/d%d/e%d/f%d.py" % (i % 8, i % 40, i), "c", 1) for i in range(400)]
        vn.append(vnode("c/lonely/x.py", "c", 1))
        gs = aggregate.groups(vn, max_units=50)
        self.assertLessEqual(len(gs), 50)
        self.assertGreater(len(gs), 1)                        # went deeper than the component
        grouped = {m for g in gs for m in g["members"]}
        self.assertNotIn(len(vn) - 1, grouped)                # one-file directory is not a group
        self.assertTrue(all(len(g["members"]) >= 2 for g in gs))
        self.assertTrue(all(g["label"].endswith("/") for g in gs))


class TestDisplayBands(unittest.TestCase):
    def test_merges_consecutive_layers_for_large_graphs(self):
        bands = [{"name": "entry", "kind": "entry", "components": ["e"]}]
        bands += [{"name": "c%d" % i, "kind": "layer", "components": ["c%d" % i]} for i in range(60)]
        sizes = {"c%d" % i: 1 + i % 5 for i in range(60)}
        self.assertEqual(build.display_bands(bands, sizes, False), bands)
        out = build.display_bands(bands, sizes, True)
        layers = [b for b in out if b["kind"] == "layer"]
        self.assertEqual(out[0]["kind"], "entry")
        self.assertLessEqual(len(layers), build.MAX_DISPLAY_BANDS)
        self.assertEqual([c for b in layers for c in b["components"]], ["c%d" % i for i in range(60)])  # order kept
        self.assertEqual(layers[0]["name"].split("–")[0], "layers 1")


def synthetic_repo(n_files=3000):
    """A C++ repo of n_files headers in 30 layered components with 10 sub-directories each."""
    tmp = tempfile.mkdtemp(prefix="archgraph-synth-")
    repo = os.path.join(tmp, "synth")
    per = n_files // 30
    for c in range(30):
        for k in range(per):
            d = os.path.join(repo, "c%02d" % c, "s%d" % (k % 10))
            os.makedirs(d, exist_ok=True)
            deps = []
            if c:
                deps.append("c%02d/s%d/f%d.h" % (c - 1, k % 10, k))
            if k:
                deps.append("c%02d/s%d/f%d.h" % (c, (k - 1) % 10, k - 1))
            body = "".join('#include "%s"\n' % p for p in deps)
            body += "inline int f_%d_%d() { return %s; }\n" % (
                c, k, " + ".join(["1"] + ["f_%d_%d()" % (c - 1, k)] * bool(c)))
            with open(os.path.join(d, "f%d.h" % k), "w") as fh:
                fh.write(body)
    for cmd in (["git", "init", "-q"], ["git", "add", "-A"], ["git", "commit", "-q", "-m", "initial"]):
        subprocess.run(cmd, cwd=repo, check=True, env=helpers.GIT_ENV)
    return repo


class TestLargeGraph(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = synthetic_repo()
        cls.out = tempfile.mkdtemp(prefix="archgraph-synth-out-")
        cfg = config.load(cls.repo)
        g = extract.run(cls.repo, ["."], cfg)
        a = analyze.run(g, cfg)
        g.dump(os.path.join(cls.out, "graph.json"))
        analyze.dump(a, os.path.join(cls.out, "analysis.json"))
        cls.path = build.build(cls.out)
        with open(cls.path) as fh:
            cls.html = fh.read()
        cls.data = json.loads(re.search(r"const DATA = (.*?);\n", cls.html).group(1))

    @classmethod
    def tearDownClass(cls):
        helpers.cleanup(cls.repo)
        shutil.rmtree(cls.out, ignore_errors=True)

    def test_data_is_aggregated(self):
        agg = self.data["agg"]
        self.assertEqual(agg["files"], 3000)
        self.assertTrue(agg["start_collapsed"])
        grouped = sum(len(g["members"]) for g in agg["groups"])
        units = len(agg["groups"]) + len(self.data["nodes"]) - grouped
        comps = {n["comp"] for n in self.data["nodes"] if not n.get("test")}
        # a group never spans components, so the floor is one unit per component
        self.assertLessEqual(units, max(aggregate.MAX_UNITS, len(comps)) + 30)
        self.assertLess(units, 3000 / 5)
        self.assertLessEqual(len([b for b in self.data["bands"] if b["kind"] == "layer"]), build.MAX_DISPLAY_BANDS)

    @unittest.skipUnless(os.path.exists(CHROME), "Google Chrome not installed")
    def test_renders_collapsed(self):
        dom = subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--virtual-time-budget=10000",
                              "--dump-dom", "file://" + self.path],
                             capture_output=True, text=True, timeout=120).stdout
        nodes = len(re.findall(r'<g class="node[^"]*" data-i=', dom))
        groups = len(re.findall(r'<g class="node[^"]* grp"', dom))
        self.assertGreater(groups, 0)
        self.assertEqual(groups, len(self.data["agg"]["groups"]))
        self.assertLess(nodes, 400)


if __name__ == "__main__":
    unittest.main()
