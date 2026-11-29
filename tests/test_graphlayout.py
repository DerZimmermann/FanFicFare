"""Tests for fanficfare/graphlayout.py."""
import math
import random
import time

from fanficfare.graphlayout import ForceLayout, remove_overlaps


def random_graph(n, m, seed=1):
    rng = random.Random(seed)
    keys = ['k%03d' % i for i in range(n)]
    edges = []
    for i in range(m):
        a, b = rng.sample(keys, 2)
        edges.append((a, b, 1.0))
    return keys, edges


def hub_graph(hubs=10, leaves=15, isolated=8):
    keys = []
    edges = []
    for h in range(hubs):
        hub = 'h%02d' % h
        keys.append(hub)
        for l in range(leaves):
            leaf = 'h%02dl%02d' % (h, l)
            keys.append(leaf)
            edges.append((hub, leaf, 1.0))
        if h % 2:
            edges.append(('h%02d' % (h - 1), hub, 0.5))
    keys += ['iso%02d' % i for i in range(isolated)]
    return keys, edges


def test_deterministic_and_order_independent():
    keys, edges = random_graph(80, 90)
    p1 = ForceLayout(keys, edges, seed=3).run()
    p2 = ForceLayout(keys, edges, seed=3).run()
    assert p1 == p2
    rk = list(keys)
    re_ = list(edges)
    random.Random(1).shuffle(rk)
    random.Random(2).shuffle(re_)
    assert ForceLayout(rk, re_, seed=3).run() == p1


def test_positions_finite_and_no_overlaps():
    keys, edges = hub_graph()
    radii = dict((k, 6.0 + (len(k) % 3) * 3) for k in keys)
    layout = ForceLayout(keys, edges, radii=radii)
    pos = layout.run()
    assert set(pos) == set(keys)
    for (x, y) in pos.values():
        assert math.isfinite(x) and math.isfinite(y)
    pad = 0.15 * layout.k
    bad = 0
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            d = math.hypot(pos[a][0] - pos[b][0], pos[a][1] - pos[b][1])
            if d < radii[a] + radii[b] - 0.5:
                bad += 1
    assert bad == 0


def test_edges_shorter_than_random_pairs():
    keys, edges = hub_graph(isolated=0)
    pos = ForceLayout(keys, edges).run()
    def dist(a, b):
        return math.hypot(pos[a][0] - pos[b][0], pos[a][1] - pos[b][1])
    edge_mean = sum(dist(a, b) for a, b, w in edges) / len(edges)
    rng = random.Random(4)
    pairs = [rng.sample(keys, 2) for i in range(500)]
    pair_mean = sum(dist(a, b) for a, b in pairs) / len(pairs)
    assert edge_mean < pair_mean / 2


def test_components_in_separate_frames():
    keys = ['a1', 'a2', 'a3', 'b1', 'b2', 'b3', 'lone1', 'lone2']
    edges = [('a1', 'a2', 1), ('a2', 'a3', 1), ('b1', 'b2', 1), ('b2', 'b3', 1)]
    layout = ForceLayout(keys, edges)
    pos = layout.run()
    def box(ks):
        xs = [pos[k][0] for k in ks]
        ys = [pos[k][1] for k in ks]
        return (min(xs), min(ys), max(xs), max(ys))
    a = box(['a1', 'a2', 'a3'])
    b = box(['b1', 'b2', 'b3'])
    lone = box(['lone1', 'lone2'])
    def disjoint(p, q):
        return p[2] < q[0] or q[2] < p[0] or p[3] < q[1] or q[3] < p[1]
    assert disjoint(a, b) and disjoint(a, lone) and disjoint(b, lone)


def test_incremental_keeps_old_positions():
    keys, edges = hub_graph(hubs=4, leaves=5, isolated=2)
    old = ForceLayout(keys, edges).run()
    newkeys = keys + ['new1', 'new2', 'newchain', 'island1', 'island2']
    newedges = edges + [('h00', 'new1', 1.0), ('h01', 'new2', 1.0),
                        ('new2', 'newchain', 1.0), ('island1', 'island2', 1.0)]
    layout = ForceLayout(newkeys, newedges, positions=old)
    pos = layout.run()
    for k in keys:
        assert pos[k] == old[k]
    k = layout.k
    for key, anchor in (('new1', 'h00'), ('new2', 'h01')):
        d = math.hypot(pos[key][0] - old[anchor][0], pos[key][1] - old[anchor][1])
        assert d < 4 * k
    ## the new component goes right of the old layout.
    maxx = max(x for x, y in old.values())
    assert pos['island1'][0] > maxx and pos['island2'][0] > maxx


def test_nothing_to_move():
    layout = ForceLayout(['a', 'b'], [('a', 'b', 1)], positions={'a': (0, 0), 'b': (50, 0)})
    assert layout.done
    assert layout.positions == {'a': (0, 0), 'b': (50, 0)}
    assert ForceLayout([], []).run() == {}


def test_remove_overlaps():
    xs = [0.0, 1.0, 2.0, 0.0]
    ys = [0.0, 0.0, 0.0, 0.0]
    radii = [5.0, 5.0, 5.0, 5.0]
    remove_overlaps(xs, ys, radii, [1, 2, 3], pad=1.0, passes=20)
    assert (xs[0], ys[0]) == (0.0, 0.0)
    for i in range(4):
        for j in range(i + 1, 4):
            assert math.hypot(xs[i] - xs[j], ys[i] - ys[j]) >= 10.0 - 0.5


def test_speed_500_nodes():
    keys, edges = random_graph(500, 600)
    start = time.time()
    ForceLayout(keys, edges).run()
    assert time.time() - start < 20
