"""Graph algorithms, stdlib only (Python 3.9).

Directed graphs are ``Digraph`` objects: ``succ[u][v] = weight``. Undirected graphs are
plain ``dict[node, dict[node, weight]]`` adjacency maps, symmetric, with self-loops stored
once as ``adj[u][u]``.

Every algorithm is deterministic: nodes are visited in sorted order and any randomness
uses a fixed seed.
"""
import random
from collections import deque


class Digraph:
    """Minimal weighted directed graph."""

    def __init__(self, nodes=(), edges=()):
        self.succ = {}
        self.pred = {}
        for n in nodes:
            self.add_node(n)
        for e in edges:
            self.add_edge(*e)

    def add_node(self, n):
        if n not in self.succ:
            self.succ[n] = {}
            self.pred[n] = {}

    def add_edge(self, u, v, w=1):
        self.add_node(u)
        self.add_node(v)
        self.succ[u][v] = self.succ[u].get(v, 0) + w
        self.pred[v][u] = self.succ[u][v]

    def has_edge(self, u, v):
        return v in self.succ.get(u, ())

    def nodes(self):
        return list(self.succ)

    def edges(self):
        return [(u, v, w) for u in self.succ for v, w in self.succ[u].items()]

    def number_of_edges(self):
        return sum(len(s) for s in self.succ.values())

    def __len__(self):
        return len(self.succ)

    def __contains__(self, n):
        return n in self.succ

    def subgraph(self, keep):
        keep = set(keep)
        g = Digraph(n for n in self.succ if n in keep)
        for u in g.succ:
            for v, w in self.succ[u].items():
                if v in keep:
                    g.add_edge(u, v, w)
        return g

    def reverse(self):
        g = Digraph(self.succ)
        for u, v, w in self.edges():
            g.add_edge(v, u, w)
        return g

    def to_undirected(self, weight=lambda w: 1):
        """Symmetric adjacency; parallel u->v and v->u edges add their weights."""
        adj = {n: {} for n in self.succ}
        for u, v, w in self.edges():
            if u == v:
                continue
            x = weight(w)
            adj[u][v] = adj[u].get(v, 0) + x
            adj[v][u] = adj[v].get(u, 0) + x
        return adj

    def density(self):
        n = len(self.succ)
        return self.number_of_edges() / (n * (n - 1)) if n > 1 else 0.0


def _popcount(x):
    return bin(x).count("1")


# --------------------------------------------------------------------------- SCC
def tarjan_scc(g):
    """Strongly connected components (iterative Tarjan). Returns a list of sorted lists."""
    index, low, on_stack, stack, comps = {}, {}, set(), [], []
    counter = 0
    for root in sorted(g.succ):
        if root in index:
            continue
        work = [(root, iter(sorted(g.succ[root])))]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            v, it = work[-1]
            advanced = False
            for w in it:
                if w not in index:
                    index[w] = low[w] = counter
                    counter += 1
                    stack.append(w)
                    on_stack.add(w)
                    work.append((w, iter(sorted(g.succ[w]))))
                    advanced = True
                    break
                if w in on_stack:
                    low[v] = min(low[v], index[w])
            if advanced:
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                comps.append(sorted(comp))
    return comps


class Condensation:
    """Condensation DAG of a digraph, with node-level reachability bitsets."""

    def __init__(self, g):
        self.g = g
        self.comps = tarjan_scc(g)
        self.comp_of = {n: i for i, c in enumerate(self.comps) for n in c}
        self.dag = Digraph(range(len(self.comps)))
        for u, v, _ in g.edges():
            cu, cv = self.comp_of[u], self.comp_of[v]
            if cu != cv:
                self.dag.add_edge(cu, cv, 1)
        # Tarjan emits components in reverse topological order (sinks first).
        self.topo = list(range(len(self.comps)))[::-1]
        self.order = sorted(g.succ)
        self.bit = {n: 1 << i for i, n in enumerate(self.order)}
        self.members_mask = [0] * len(self.comps)
        for i, c in enumerate(self.comps):
            for n in c:
                self.members_mask[i] |= self.bit[n]
        self._down = None
        self._up = None

    def _reach(self, forward):
        reach = [0] * len(self.comps)
        seq = self.topo[::-1] if forward else self.topo
        nbrs = self.dag.succ if forward else self.dag.pred
        for c in seq:
            acc = 0
            for d in nbrs[c]:
                acc |= self.members_mask[d] | reach[d]
            reach[c] = acc
        return reach

    def descendants_mask(self, n):
        if self._down is None:
            self._down = self._reach(True)
        c = self.comp_of[n]
        m = self._down[c]
        if len(self.comps[c]) > 1:
            m |= self.members_mask[c]
        return m & ~self.bit[n]

    def ancestors_mask(self, n):
        if self._up is None:
            self._up = self._reach(False)
        c = self.comp_of[n]
        m = self._up[c]
        if len(self.comps[c]) > 1:
            m |= self.members_mask[c]
        return m & ~self.bit[n]

    def mask_to_nodes(self, m):
        out = []
        i = 0
        while m:
            if m & 1:
                out.append(self.order[i])
            m >>= 1
            i += 1
        return out

    def count(self, m):
        return _popcount(m)

    def longest_chain(self):
        """Longest path on the condensation DAG, counted in components.

        Returns file ids, one representative per component, chosen so consecutive entries
        are joined by a real file edge where possible. Ties are broken by sorted id.
        """
        if not self.comps:
            return []
        key = lambda c: self.comps[c][0]
        best, nxt = {}, {}
        for c in self.topo[::-1]:  # sinks first
            succ = self.dag.succ[c]
            if succ:
                top = max(best[d] for d in succ)
                best[c] = top + 1
                nxt[c] = min((d for d in succ if best[d] == top), key=key)
            else:
                best[c], nxt[c] = 1, None
        top = max(best.values())
        comp_chain = [min((c for c in best if best[c] == top), key=key)]
        while nxt[comp_chain[-1]] is not None:
            comp_chain.append(nxt[comp_chain[-1]])
        reps, prev = [], None
        for i, c in enumerate(comp_chain):
            members = self.comps[c]
            nxt_members = set(self.comps[comp_chain[i + 1]]) if i + 1 < len(comp_chain) else set()
            leaving = [m for m in members if nxt_members & set(self.g.succ[m])]
            entered = [m for m in members if prev is not None and self.g.has_edge(prev, m)]
            both = [m for m in entered if m in leaving]
            rep = (both or entered or leaving or members)[0]
            reps.append(rep)
            prev = rep if (not nxt_members or rep in leaving) else (leaving or [rep])[0]
        return reps

    def redundant_edges(self, max_nodes=3000):
        """File edges between different components that the transitive reduction removes.

        Returns None when the graph is above ``max_nodes`` (skipped for cost).
        """
        if len(self.g) > max_nodes:
            return None
        if self._down is None:
            self._down = self._reach(True)
        red_comp = set()
        for c in self.dag.succ:
            for d in self.dag.succ[c]:
                for e in self.dag.succ[c]:
                    if e != d and (self._down[e] & self.members_mask[d]):
                        red_comp.add((c, d))
                        break
        out = []
        for u, v, _ in self.g.edges():
            cu, cv = self.comp_of[u], self.comp_of[v]
            if cu != cv and (cu, cv) in red_comp:
                out.append((u, v))
        return sorted(out)


def weakly_connected_components(g):
    adj = g.to_undirected()
    seen, comps = set(), []
    for s in sorted(adj):
        if s in seen:
            continue
        comp, dq = [], deque([s])
        seen.add(s)
        while dq:
            u = dq.popleft()
            comp.append(u)
            for v in adj[u]:
                if v not in seen:
                    seen.add(v)
                    dq.append(v)
        comps.append(sorted(comp))
    return comps


# --------------------------------------------------------------------------- centrality
def betweenness(g, k=None, seed=1, normalized=True):
    """Brandes betweenness centrality for an unweighted directed graph.

    With ``k`` set (and k < n), uses ``k`` sampled sources and rescales by n/k.
    Normalisation matches networkx for directed graphs: 1/((n-1)(n-2)).
    """
    nodes = sorted(g.succ)
    n = len(nodes)
    bc = dict.fromkeys(nodes, 0.0)
    sources = nodes
    if k is not None and k < n:
        sources = random.Random(seed).sample(nodes, k)
    for s in sources:
        stack, pred = [], {w: [] for w in nodes}
        sigma = dict.fromkeys(nodes, 0.0)
        sigma[s] = 1.0
        dist = {s: 0}
        dq = deque([s])
        while dq:
            v = dq.popleft()
            stack.append(v)
            for w in g.succ[v]:
                if w not in dist:
                    dist[w] = dist[v] + 1
                    dq.append(w)
                if dist[w] == dist[v] + 1:
                    sigma[w] += sigma[v]
                    pred[w].append(v)
        delta = dict.fromkeys(nodes, 0.0)
        while stack:
            w = stack.pop()
            for v in pred[w]:
                delta[v] += sigma[v] / sigma[w] * (1 + delta[w])
            if w != s:
                bc[w] += delta[w]
    scale = 1.0
    if normalized and n > 2:
        scale = 1.0 / ((n - 1) * (n - 2))
    if k is not None and k < n:
        scale *= n / k
    return {v: c * scale for v, c in bc.items()}


def pagerank(g, alpha=0.85, max_iter=100, tol=1.0e-6, weighted=True):
    """PageRank by power iteration; dangling mass is redistributed uniformly."""
    nodes = sorted(g.succ)
    n = len(nodes)
    if n == 0:
        return {}
    out_w = {}
    for u in nodes:
        out_w[u] = sum((w if weighted else 1) for w in g.succ[u].values())
    x = dict.fromkeys(nodes, 1.0 / n)
    for _ in range(max_iter):
        last = x
        x = dict.fromkeys(nodes, 0.0)
        dangling = alpha * sum(last[u] for u in nodes if out_w[u] == 0)
        for u in nodes:
            if out_w[u] == 0:
                continue
            share = alpha * last[u] / out_w[u]
            for v, w in g.succ[u].items():
                x[v] += share * (w if weighted else 1)
        base = (1.0 - alpha) / n + dangling / n
        for v in nodes:
            x[v] += base
        if sum(abs(x[v] - last[v]) for v in nodes) < n * tol:
            break
    return x


# --------------------------------------------------------------------------- undirected structure
def core_number(adj):
    """k-core number of every node (Batagelj-Zaversnik); self-loops ignored."""
    deg = {u: sum(1 for v in adj[u] if v != u) for u in adj}
    if not deg:
        return {}
    maxd = max(deg.values())
    bins = [[] for _ in range(maxd + 1)]
    for u in sorted(adj):
        bins[deg[u]].append(u)
    core, removed = {}, set()
    pos = {u: deg[u] for u in adj}
    buckets = [set(b) for b in bins]
    d = 0
    remaining = len(adj)
    while remaining:
        while d <= maxd and not buckets[d]:
            d += 1
        u = min(buckets[d])
        buckets[d].discard(u)
        core[u] = d
        removed.add(u)
        remaining -= 1
        for v in adj[u]:
            if v == u or v in removed:
                continue
            if pos[v] > d:
                buckets[pos[v]].discard(v)
                pos[v] -= 1
                buckets[pos[v]].add(v)
        # a neighbour may now sit in a lower bucket than d; never below d by construction
    return core


def articulation_points(adj):
    """Articulation points of an undirected graph (iterative Tarjan)."""
    disc, low, aps = {}, {}, set()
    t = 0
    for root in sorted(adj):
        if root in disc:
            continue
        disc[root] = low[root] = t
        t += 1
        children = 0
        stack = [(root, None, iter(sorted(v for v in adj[root] if v != root)))]
        while stack:
            u, parent, it = stack[-1]
            advanced = False
            for v in it:
                if v == parent:
                    continue
                if v not in disc:
                    disc[v] = low[v] = t
                    t += 1
                    if u == root:
                        children += 1
                    stack.append((v, u, iter(sorted(x for x in adj[v] if x != v))))
                    advanced = True
                    break
                low[u] = min(low[u], disc[v])
            if advanced:
                continue
            stack.pop()
            if stack:
                p = stack[-1][0]
                low[p] = min(low[p], low[u])
                if p != root and low[u] >= disc[p]:
                    aps.add(p)
        if children > 1:
            aps.add(root)
    return aps


# --------------------------------------------------------------------------- communities
def _degrees(adj):
    return {u: sum(w for v, w in adj[u].items() if v != u) + 2 * adj[u].get(u, 0) for u in adj}


def _total_weight(adj):
    m = 0.0
    for u in adj:
        for v, w in adj[u].items():
            if u < v or u == v:
                m += w
    return m


def modularity(adj, communities):
    """Newman modularity of a partition of an undirected weighted graph."""
    m = _total_weight(adj)
    if m == 0:
        return 0.0
    deg = _degrees(adj)
    comm_of = {n: i for i, c in enumerate(communities) for n in c}
    inner = [0.0] * len(communities)
    tot = [0.0] * len(communities)
    for u in adj:
        tot[comm_of[u]] += deg[u]
        for v, w in adj[u].items():
            if comm_of[v] == comm_of[u] and (u < v or u == v):
                inner[comm_of[u]] += w
    return sum(inner[c] / m - (tot[c] / (2 * m)) ** 2 for c in range(len(communities)))


def louvain(adj, seed=1, resolution=1.0, threshold=1e-7):
    """Louvain community detection. Returns a list of sorted node lists (largest first)."""
    if not adj:
        return []
    m = _total_weight(adj)
    if m == 0:
        return sorted([[n] for n in adj])
    rng = random.Random(seed)
    graph = {u: dict(nbrs) for u, nbrs in adj.items()}
    members = {u: {u} for u in graph}
    q = modularity(adj, list(members.values()))
    while True:
        improved, node2com = _one_level(graph, m, resolution, rng)
        if not improved:
            break
        groups = {}
        for node, c in node2com.items():
            groups.setdefault(c, set()).add(node)
        new_members = {c: set().union(*(members[x] for x in g)) for c, g in groups.items()}
        new_q = modularity(adj, list(new_members.values()))
        if new_q - q <= threshold:
            if new_q > q:
                members = new_members
            break
        members, q = new_members, new_q
        graph = _aggregate(graph, node2com, groups)
    out = [sorted(c) for c in members.values()]
    return sorted(out, key=lambda c: (-len(c), str(c[0])))


def _one_level(graph, m, resolution, rng):
    deg = _degrees(graph)
    node2com = {u: u for u in graph}
    stot = dict(deg)
    order = sorted(graph, key=str)
    rng.shuffle(order)
    improved = False
    moved = True
    while moved:
        moved = False
        for u in order:
            best = node2com[u]
            k = deg[u]
            w2c = {}
            for v, w in graph[u].items():
                if v == u:
                    continue
                w2c[node2com[v]] = w2c.get(node2com[v], 0) + w
            stot[best] -= k
            remove = -w2c.get(best, 0) / m + resolution * stot[best] * k / (2 * m * m)
            gain_best = 0.0
            for c in sorted(w2c, key=str):
                gain = remove + w2c[c] / m - resolution * stot[c] * k / (2 * m * m)
                if gain > gain_best + 1e-12:
                    gain_best, best = gain, c
            stot[best] += k
            if best != node2com[u]:
                node2com[u] = best
                moved = True
                improved = True
    return improved, node2com


def _aggregate(graph, node2com, groups):
    new = {c: {} for c in groups}
    for u in graph:
        cu = node2com[u]
        for v, w in graph[u].items():
            cv = node2com[v]
            if u == v:
                new[cu][cu] = new[cu].get(cu, 0) + w
            elif str(u) < str(v):
                if cu == cv:
                    new[cu][cu] = new[cu].get(cu, 0) + w
                else:
                    new[cu][cv] = new[cu].get(cv, 0) + w
                    new[cv][cu] = new[cv].get(cu, 0) + w
    return new
