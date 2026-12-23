import random
import unittest

import helpers  # noqa: F401
from archgraph import graphalgo as ga

try:
    import networkx as nx
except ImportError:  # optional cross-checks only
    nx = None


def dg(edges, nodes=()):
    return ga.Digraph(nodes, edges)


def undirected(edges):
    adj = {}
    for u, v in edges:
        adj.setdefault(u, {})[v] = 1
        adj.setdefault(v, {})[u] = 1
    return adj


class TestSCC(unittest.TestCase):
    def test_cycle_and_tail(self):
        g = dg([(1, 2), (2, 3), (3, 1), (3, 4)])
        self.assertEqual(sorted(ga.tarjan_scc(g)), [[1, 2, 3], [4]])

    def test_deep_chain_is_iterative(self):
        n = 5000
        g = dg([(i, i + 1) for i in range(n)] + [(n, 0)])
        comps = ga.tarjan_scc(g)
        self.assertEqual(len(comps), 1)
        self.assertEqual(len(comps[0]), n + 1)

    def test_condensation_reach(self):
        g = dg([("a", "b"), ("b", "c"), ("c", "b"), ("c", "d")])
        c = ga.Condensation(g)
        self.assertEqual(sorted(c.mask_to_nodes(c.descendants_mask("a"))), ["b", "c", "d"])
        self.assertEqual(sorted(c.mask_to_nodes(c.descendants_mask("b"))), ["c", "d"])
        self.assertEqual(sorted(c.mask_to_nodes(c.ancestors_mask("d"))), ["a", "b", "c"])
        self.assertEqual(c.count(c.ancestors_mask("a")), 0)


class TestDag(unittest.TestCase):
    def test_longest_chain(self):
        g = dg([("a", "b"), ("b", "c"), ("a", "c"), ("c", "d")])
        self.assertEqual(ga.Condensation(g).longest_chain(), ["a", "b", "c", "d"])

    def test_longest_chain_through_cycle(self):
        g = dg([("a", "b"), ("b", "c"), ("c", "b"), ("c", "d")])
        chain = ga.Condensation(g).longest_chain()
        self.assertEqual(chain[0], "a")
        self.assertEqual(chain[-1], "d")
        self.assertEqual(len(chain), 3)  # a, {b,c}, d

    def test_redundant_edges(self):
        g = dg([("a", "b"), ("b", "c"), ("a", "c")])
        self.assertEqual(ga.Condensation(g).redundant_edges(), [("a", "c")])
        self.assertIsNone(ga.Condensation(g).redundant_edges(max_nodes=2))


class TestCentrality(unittest.TestCase):
    def test_betweenness_path(self):
        b = ga.betweenness(dg([("a", "b"), ("b", "c")]))
        self.assertAlmostEqual(b["b"], 0.5)
        self.assertEqual(b["a"], 0.0)

    def test_betweenness_diamond(self):
        # a -> {b, c} -> d : b and c each carry half of the single a->d pair
        b = ga.betweenness(dg([("a", "b"), ("a", "c"), ("b", "d"), ("c", "d")]), normalized=False)
        self.assertAlmostEqual(b["b"], 0.5)
        self.assertAlmostEqual(b["c"], 0.5)

    def test_pagerank_three_cycle(self):
        pr = ga.pagerank(dg([(1, 2), (2, 3), (3, 1)]))
        for v in pr.values():
            self.assertAlmostEqual(v, 1 / 3, places=6)

    def test_pagerank_sums_to_one_with_dangling(self):
        rng = random.Random(3)
        g = dg([(rng.randrange(30), rng.randrange(30)) for _ in range(80)], nodes=range(35))
        self.assertAlmostEqual(sum(ga.pagerank(g).values()), 1.0, places=6)

    def test_pagerank_star_closed_form(self):
        # leaves -> hub, hub dangling. Fixed point: hub = (1-d)/n + d*(3 leaves + hub)/n ... solve numerically
        pr = ga.pagerank(dg([("l1", "h"), ("l2", "h"), ("l3", "h")]))
        n, d = 4, 0.85
        leaf = pr["l1"]
        self.assertAlmostEqual(leaf, (1 - d) / n + d * pr["h"] / n, places=6)
        self.assertGreater(pr["h"], leaf)


class TestUndirected(unittest.TestCase):
    def test_articulation(self):
        self.assertEqual(ga.articulation_points(undirected([("a", "b"), ("b", "c")])), {"b"})
        two_triangles = [(1, 2), (2, 3), (3, 1), (3, 4), (4, 5), (5, 6), (6, 4)]
        self.assertEqual(ga.articulation_points(undirected(two_triangles)), {3, 4})
        self.assertEqual(ga.articulation_points(undirected([(1, 2), (2, 3), (3, 1)])), set())

    def test_k_core(self):
        core = ga.core_number(undirected([(1, 2), (2, 3), (3, 1), (3, 4)]))
        self.assertEqual(core, {1: 2, 2: 2, 3: 2, 4: 1})
        k4 = [(a, b) for a in range(4) for b in range(a + 1, 4)]
        self.assertEqual(set(ga.core_number(undirected(k4)).values()), {3})

    def test_weak_components(self):
        g = dg([(1, 2), (3, 4), (4, 5)], nodes=[6])
        self.assertEqual(ga.weakly_connected_components(g), [[1, 2], [3, 4, 5], [6]])


class TestLouvain(unittest.TestCase):
    def two_cliques(self):
        edges = [(a, b) for a in range(4) for b in range(a + 1, 4)]
        edges += [(a + 4, b + 4) for a, b in edges] + [(3, 4)]
        return undirected(edges)

    def test_two_cliques_bridge(self):
        adj = self.two_cliques()
        comms = ga.louvain(adj, seed=1)
        self.assertEqual(sorted(comms), [[0, 1, 2, 3], [4, 5, 6, 7]])
        # m = 13; each side: 6 inner edges, degree 13 -> Q = 2 * (6/13 - 1/4)
        self.assertAlmostEqual(ga.modularity(adj, comms), 2 * (6 / 13 - 0.25), places=9)

    def test_deterministic(self):
        rng = random.Random(7)
        adj = undirected([(rng.randrange(40), rng.randrange(40)) for _ in range(120)])
        for u in adj:
            adj[u].pop(u, None)
        self.assertEqual(ga.louvain(adj, seed=1), ga.louvain(adj, seed=1))

    def test_modularity_single_community(self):
        adj = self.two_cliques()
        self.assertAlmostEqual(ga.modularity(adj, [list(adj)]), 0.0)


@unittest.skipIf(nx is None, "networkx not installed (optional cross-check)")
class TestNetworkxCrossCheck(unittest.TestCase):
    def random_graph(self, seed=11, n=60, m=200):
        rng = random.Random(seed)
        edges = {(rng.randrange(n), rng.randrange(n)) for _ in range(m)}
        edges = [(u, v) for u, v in edges if u != v]
        return dg(edges, nodes=range(n)), nx.DiGraph(edges)

    def test_betweenness(self):
        g, h = self.random_graph()
        h.add_nodes_from(range(60))
        ours, theirs = ga.betweenness(g), nx.betweenness_centrality(h)
        for k in theirs:
            self.assertAlmostEqual(ours[k], theirs[k], places=9)

    def test_pagerank(self):
        g, h = self.random_graph()
        h.add_nodes_from(range(60))
        ours, theirs = ga.pagerank(g), nx.pagerank(h)
        for k in theirs:
            self.assertAlmostEqual(ours[k], theirs[k], places=4)

    def test_scc_core_articulation(self):
        g, h = self.random_graph()
        h.add_nodes_from(range(60))
        self.assertEqual(sorted(map(sorted, nx.strongly_connected_components(h))), sorted(ga.tarjan_scc(g)))
        u = g.to_undirected()
        self.assertEqual(ga.core_number(u), nx.core_number(h.to_undirected()))
        self.assertEqual(ga.articulation_points(u), set(nx.articulation_points(h.to_undirected())))


if __name__ == "__main__":
    unittest.main()
