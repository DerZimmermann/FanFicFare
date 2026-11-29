# -*- coding: utf-8 -*-

# Copyright 2026 FanFicFare team
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#

'''
Force directed (Fruchterman-Reingold) graph layout in pure Python for
the Calibre plugin's Story Map.

Each connected component gets its own round frame, frames are packed
in rows, nodes without edges go in a grid at the end.  Repulsion only
counts nodes closer than 2k (grid hashed), so an iteration is about
linear in the number of nodes.

With positions given, only the nodes without a position move (new
stories found), the others stay where the user saw them.

The layout runs in steps so a GUI can animate it and stay responsive:

    layout = ForceLayout(keys, edges, radii)
    while not layout.step(5):
        show(layout.positions)
'''

import math
import random

GOLDEN_ANGLE = math.pi * (3.0 - math.sqrt(5.0))

class ForceLayout(object):

    def __init__(self, keys, edges, radii=None, seed=1, positions=None,
                 k=None, max_iter=None, order=None):
        '''
        keys: node keys (any sortable).  edges: [(a, b, weight)].
        radii: {key: node radius} (default 8).  positions: {key:(x, y)}
        of nodes that keep their place.  order: {key: sort key} for
        nodes without edges.
        '''
        self.keys = sorted(set(keys))
        self.index = dict( (key, i) for i, key in enumerate(self.keys) )
        n = self.n = len(self.keys)
        radii = radii or {}
        self.radii = [ float(radii.get(key, 8.0)) for key in self.keys ]
        self.rmax = max(self.radii) if n else 8.0
        meanr = sum(self.radii) / n if n else 8.0
        self.k = float(k) if k else max(70.0, 6.0 * meanr)
        self.seed = seed
        self.order = order or {}

        self.adj = [ [] for i in range(n) ]
        seen = set()
        self.edges = []
        for (a, b, w) in edges:
            if a not in self.index or b not in self.index or a == b:
                continue
            i, j = sorted((self.index[a], self.index[b]))
            if (i, j) in seen:
                continue
            seen.add((i, j))
            self.edges.append((i, j, float(w)))
        self.edges.sort()
        for (i, j, w) in self.edges:
            self.adj[i].append(j)
            self.adj[j].append(i)

        self.xs = [0.0] * n
        self.ys = [0.0] * n
        self.movable = [False] * n
        ## per node: frame center, radius and iterations to run.
        self.frame = [None] * n
        self.temp0 = [0.0] * n
        self.iters = [0] * n
        self.it = 0
        self.max_iter = 0
        self.done = False

        positions = positions or {}
        if any( key in positions for key in self.keys ):
            self._init_incremental(positions, max_iter)
        else:
            self._init_full(max_iter)
        self._active = [ i for i in range(n) if self.movable[i] ]
        if not self._active:
            self._finish()

    ## -- setup

    def _components(self, nodes):
        '''Connected components of nodes (indexes), biggest first.'''
        parent = dict( (i, i) for i in nodes )
        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        for (i, j, w) in self.edges:
            if i in parent and j in parent:
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[max(ri, rj)] = min(ri, rj)
        comps = {}
        for i in sorted(nodes):
            comps.setdefault(find(i), []).append(i)
        return sorted(comps.values(), key=lambda c : (-len(c), c[0]))

    def _iterations(self, m, max_iter):
        if max_iter:
            return max_iter
        if m < 500:
            return 300
        if m < 2000:
            return 150
        return 80

    def _init_full(self, max_iter, origin=(0.0, 0.0), nodes=None):
        '''Frames for all components, packed in rows starting at origin.'''
        if nodes is None:
            nodes = range(self.n)
        comps = self._components(nodes)
        connected = [ c for c in comps if len(c) > 1 ]
        isolated = sorted( (c[0] for c in comps if len(c) == 1),
                           key=lambda i : (self.order.get(self.keys[i], ''), self.keys[i]) )
        gap = self.k
        boxes = []
        for ci, comp in enumerate(connected):
            m = len(comp)
            R = 0.75 * self.k * math.sqrt(m) + 2 * self.rmax
            boxes.append(('comp', comp, 2 * R, R, ci))
        if isolated:
            spacing = 2 * self.rmax + 0.6 * self.k
            cols = int(math.ceil(math.sqrt(len(isolated))))
            rows = int(math.ceil(len(isolated) / float(cols)))
            boxes.append(('grid', isolated, max(cols, rows) * spacing, spacing, cols))
        total = sum( b[2] * b[2] for b in boxes )
        width = max([ b[2] for b in boxes ] + [math.sqrt(total) * 1.3]) if boxes else 0
        x = y = 0.0
        rowh = 0.0
        for box in boxes:
            (kind, members, side, extra, info) = box
            if x > 0 and x + side > width:
                x = 0.0
                y += rowh + gap
                rowh = 0.0
            cx = origin[0] + x + side / 2.0
            cy = origin[1] + y + side / 2.0
            if kind == 'comp':
                R = extra
                rng = random.Random(self.seed * 1000003 + info)
                iters = self._iterations(len(members), max_iter)
                self.max_iter = max(self.max_iter, iters)
                for i in members:
                    ang = rng.random() * 2 * math.pi
                    rad = R * math.sqrt(rng.random()) * 0.9
                    self.xs[i] = cx + rad * math.cos(ang)
                    self.ys[i] = cy + rad * math.sin(ang)
                    self.movable[i] = True
                    self.frame[i] = (cx, cy, R)
                    self.temp0[i] = R / 5.0
                    self.iters[i] = iters
            else:
                spacing = extra
                cols = info
                left = cx - side / 2.0 + spacing / 2.0
                top = cy - side / 2.0 + spacing / 2.0
                for n, i in enumerate(members):
                    self.xs[i] = left + (n % cols) * spacing
                    self.ys[i] = top + (n // cols) * spacing
            x += side + gap
            rowh = max(rowh, side)

    def _init_incremental(self, positions, max_iter):
        placed = [False] * self.n
        for i, key in enumerate(self.keys):
            if key in positions:
                (self.xs[i], self.ys[i]) = positions[key]
                placed[i] = True
        new = [ i for i in range(self.n) if not placed[i] ]
        iters = max_iter or 60
        ## place new nodes next to their placed neighbors, round by
        ## round so chains of new nodes grow out from the old ones.
        count = [0] * self.n
        frontier = [ i for i in new if any(placed[j] for j in self.adj[i]) ]
        while frontier:
            for i in frontier:
                nbrs = [ j for j in self.adj[i] if placed[j] ]
                anchor = nbrs[0]
                cx = sum( self.xs[j] for j in nbrs ) / len(nbrs)
                cy = sum( self.ys[j] for j in nbrs ) / len(nbrs)
                c = count[anchor]
                count[anchor] += 1
                rad = self.k * (1.2 + 0.35 * math.sqrt(c))
                ang = c * GOLDEN_ANGLE + (anchor % 7)
                self.xs[i] = cx + rad * math.cos(ang)
                self.ys[i] = cy + rad * math.sin(ang)
            for i in frontier:
                placed[i] = True
                self.movable[i] = True
                self.frame[i] = None
                self.temp0[i] = self.k
                self.iters[i] = iters
            frontier = [ i for i in new if not placed[i]
                         and any(placed[j] for j in self.adj[i]) ]
        ## new components without placed nodes: their own frames,
        ## right of everything placed so far.
        rest = [ i for i in new if not placed[i] ]
        if rest:
            old = [ i for i in range(self.n) if placed[i] ]
            ox = max( self.xs[i] + self.radii[i] for i in old ) + 2 * self.k
            oy = min( self.ys[i] - self.radii[i] for i in old )
            self._init_full(max_iter, origin=(ox, oy), nodes=rest)
        self.max_iter = max([ self.iters[i] for i in range(self.n) if self.movable[i] ] + [0])

    ## -- iterations

    def step(self, count=1):
        '''Run up to count iterations, True when the layout is done.'''
        for c in range(count):
            if self.done:
                break
            self._iterate()
            self.it += 1
            if self.it >= self.max_iter:
                self._finish()
        return self.done

    def run(self):
        while not self.step(50):
            pass
        return self.positions

    def _finish(self):
        if not self.done:
            self.done = True
            movable = [ i for i in range(self.n) if self.movable[i] ]
            if movable:
                remove_overlaps(self.xs, self.ys, self.radii, movable,
                                pad=0.15 * self.k)

    def _iterate(self):
        xs, ys = self.xs, self.ys
        k = self.k
        k2 = k * k
        cut = 2.0 * k
        cut2 = cut * cut
        it = self.it
        active = [ i for i in self._active if it < self.iters[i] ]
        if not active:
            self.it = self.max_iter
            return
        isactive = set(active)
        ## grid of everything near active nodes.
        grid = {}
        for i in range(self.n):
            grid.setdefault((int(math.floor(xs[i] / cut)), int(math.floor(ys[i] / cut))), []).append(i)
        dx = {}
        dy = {}
        cells = {}
        for i in active:
            cell = (int(math.floor(xs[i] / cut)), int(math.floor(ys[i] / cut)))
            near = cells.get(cell)
            if near is None:
                near = []
                (cx, cy) = cell
                for ox in (-1, 0, 1):
                    for oy in (-1, 0, 1):
                        members = grid.get((cx + ox, cy + oy))
                        if members:
                            near.extend(members)
                cells[cell] = near
            xi = xs[i]
            yi = ys[i]
            fx = fy = 0.0
            for j in near:
                if j == i:
                    continue
                ddx = xi - xs[j]
                ddy = yi - ys[j]
                d2 = ddx * ddx + ddy * ddy
                if d2 >= cut2:
                    continue
                if d2 < 1e-4:
                    ## same spot, push apart in a fixed direction.
                    ang = ((i * 7919 + j * 104729) % 360) * math.pi / 180.0
                    ddx = 0.01 * math.cos(ang)
                    ddy = 0.01 * math.sin(ang)
                    d2 = 1e-4
                f = k2 / d2
                fx += ddx * f
                fy += ddy * f
            dx[i] = fx
            dy[i] = fy
        for (i, j, w) in self.edges:
            ai = i in isactive
            aj = j in isactive
            if not (ai or aj):
                continue
            ddx = xs[i] - xs[j]
            ddy = ys[i] - ys[j]
            d = math.sqrt(ddx * ddx + ddy * ddy)
            if d < 1e-6:
                continue
            f = d * w / k
            if ai:
                dx[i] -= ddx * f
                dy[i] -= ddy * f
            if aj:
                dx[j] += ddx * f
                dy[j] += ddy * f
        for i in active:
            fx = dx[i]
            fy = dy[i]
            frame = self.frame[i]
            if frame:
                (cx, cy, R) = frame
                ## weak pull to the frame's center.
                gx = xs[i] - cx
                gy = ys[i] - cy
                g = 0.3 * k / R
                fx -= gx * g
                fy -= gy * g
            t = self.temp0[i] * (1.0 - float(it) / self.iters[i]) + 0.5
            d = math.sqrt(fx * fx + fy * fy)
            if d > 1e-9:
                move = min(d, t)
                xs[i] += fx / d * move
                ys[i] += fy / d * move
            if frame:
                (cx, cy, R) = frame
                gx = xs[i] - cx
                gy = ys[i] - cy
                gd = math.sqrt(gx * gx + gy * gy)
                limit = R - self.radii[i]
                if gd > limit > 0:
                    xs[i] = cx + gx / gd * limit
                    ys[i] = cy + gy / gd * limit

    @property
    def positions(self):
        return dict( (key, (self.xs[i], self.ys[i])) for i, key in enumerate(self.keys) )

    @property
    def moving_positions(self):
        '''Positions of the nodes the layout moves.'''
        return dict( (self.keys[i], (self.xs[i], self.ys[i])) for i in self._active )

def remove_overlaps(xs, ys, radii, movable, pad=4.0, passes=6):
    '''
    Push overlapping nodes apart, in place.  Only nodes in movable
    (indexes) move, others push.
    '''
    if not movable:
        return
    n = len(xs)
    canmove = [False] * n
    for i in movable:
        canmove[i] = True
    rmax = max(radii) if radii else 1.0
    cell = 2 * rmax + pad
    for p in range(passes):
        grid = {}
        for i in range(n):
            grid.setdefault((int(math.floor(xs[i] / cell)), int(math.floor(ys[i] / cell))), []).append(i)
        moved = False
        for i in sorted(movable):
            cx = int(math.floor(xs[i] / cell))
            cy = int(math.floor(ys[i] / cell))
            for ox in (-1, 0, 1):
                for oy in (-1, 0, 1):
                    for j in grid.get((cx + ox, cy + oy), ()):
                        if j == i:
                            continue
                        need = radii[i] + radii[j] + pad
                        ddx = xs[i] - xs[j]
                        ddy = ys[i] - ys[j]
                        d2 = ddx * ddx + ddy * ddy
                        if d2 >= need * need:
                            continue
                        d = math.sqrt(d2)
                        if d < 1e-6:
                            ang = ((i * 7919 + j * 104729) % 360) * math.pi / 180.0
                            ddx = math.cos(ang)
                            ddy = math.sin(ang)
                            d = 1.0
                        else:
                            ddx /= d
                            ddy /= d
                        over = need - d
                        if canmove[j] and j > i:
                            share = over / 2.0
                            xs[j] -= ddx * share
                            ys[j] -= ddy * share
                        elif canmove[j]:
                            ## j moves on its own turn.
                            share = over / 2.0
                        else:
                            share = over
                        xs[i] += ddx * share
                        ys[i] += ddy * share
                        moved = True
        if not moved:
            break
