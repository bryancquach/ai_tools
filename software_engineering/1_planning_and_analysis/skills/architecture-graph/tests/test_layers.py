import unittest

import helpers
from archgraph import layers


class TestInferOrder(unittest.TestCase):
    def test_minority_direction_is_violation(self):
        w = {("app", "core"): 10, ("core", "app"): 2, ("core", "base"): 4}
        order, height, dropped = layers.infer_order({"app", "core", "base"}, w, {"app": 3, "core": 5, "base": 2})
        self.assertEqual(order, ["app", "core", "base"])
        self.assertEqual([(d["src"], d["dst"], d["kind"]) for d in dropped], [("core", "app", "violation")])

    def test_balanced_is_mutual(self):
        w = {("a", "b"): 3, ("b", "a"): 2}
        _, _, dropped = layers.infer_order({"a", "b"}, w, {"a": 1, "b": 1})
        self.assertEqual(dropped[0]["kind"], "mutual")

    def test_three_cycle_drops_lightest(self):
        w = {("a", "b"): 9, ("b", "c"): 9, ("c", "a"): 1}
        order, _, dropped = layers.infer_order({"a", "b", "c"}, w, {})
        self.assertEqual((dropped[0]["src"], dropped[0]["dst"], dropped[0]["kind"]), ("c", "a", "violation"))
        self.assertEqual(order, ["a", "b", "c"])

    def test_same_height_ordered_by_size(self):
        w = {("top", "big"): 5, ("top", "small"): 5}
        order, _, _ = layers.infer_order({"top", "big", "small"}, w, {"top": 3, "big": 40, "small": 2})
        self.assertEqual(order, ["top", "big", "small"])


class TestEntry(unittest.TestCase):
    def test_absorbs_private_helpers_only(self):
        comp_of = {"m1.cpp": "cli1", "m2.cpp": "cli2", "h.h": "cli1helpers", "lib.h": "lib"}
        w = {("cli1", "cli1helpers"): 1, ("cli1helpers", "lib"): 1, ("cli1", "lib"): 1, ("cli2", "lib"): 1}
        self.assertEqual(layers.detect_entry(comp_of, ["m1.cpp", "m2.cpp"], w), {"cli1", "cli2", "cli1helpers"})

    def test_marker_component_with_library_dependents_is_not_entry(self):
        comp_of = {"m.cpp": "tool", "x.h": "other"}
        w = {("other", "tool"): 2}
        self.assertEqual(layers.detect_entry(comp_of, ["m.cpp"], w), set())


class TestConfiguredOrder(unittest.TestCase):
    def test_config_matches_inferred_on_fixture(self):
        import json
        import os
        from archgraph import analyze, config, extract
        repo = helpers.fixture_repo("cpp-mini")
        try:
            json.dump({"components": [{"name": "entry", "globs": ["src/**"]},
                                      {"name": "app", "globs": ["include/app/**"]},
                                      {"name": "core", "globs": ["include/core/**"]}]},
                      open(os.path.join(repo, ".archgraph.json"), "w"))
            cfg = config.load(repo)
            g = extract.run(repo, ["."], cfg)
            a = analyze.run(g, cfg)
            lay = a["layers"]
            txt = os.path.join(os.path.dirname(repo), "metrics.txt")
            analyze.write_metrics_txt(g, a, txt)
            with open(txt) as fh:
                layers_txt = fh.read().split("## Layers", 1)[1].split("\n## ", 1)[0]
        finally:
            helpers.cleanup(repo)
        # a configured order drops nothing: metrics.txt lists the upward edges, not "dropped ... majority"
        self.assertNotIn("dropped", layers_txt)
        self.assertIn("against the configured order: 1", layers_txt)
        self.assertIn("core -> app: 1 file edges", layers_txt)
        self.assertEqual(lay["order_source"], "config")
        self.assertEqual((lay["entry"], lay["order"]), (["entry"], ["app", "core"]))
        self.assertEqual([(v["src"], v["dst"]) for v in lay["violations"]],
                         [("include/core/up.h", "include/app/feature.h")])


if __name__ == "__main__":
    unittest.main()
