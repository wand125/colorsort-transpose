"""Literal destination products for G3 and colour witnesses for the diagnostic plans."""

from collections import Counter
from itertools import permutations, product
from math import inf
from typing import NamedTuple

from check_next import plans
from check_next3 import literal as previous_literal
from diagnose_next2 import encode
from jdepth import ROOT, bottom_run, direct_depth, parse_row
from jnext import Plan
from jnext3 import applicable, dig_penalty, minima, through_push
from verify_next3 import read_board, read_plan


class Witness(NamedTuple):
    nowhere: tuple
    peak: Counter
    pi: set
    beta: set


class LiteralPlan:
    """Positions are (lane, original height from 1). Stage 0 denotes an initial home."""

    def __init__(self, lanes, initial, steps):
        self.lanes = lanes
        self.n = len(lanes) - 1
        self.colors = range(1, self.n + 1)
        self.rank = {s.lane: k for k, s in enumerate(steps, 1)}
        self.home = {i: c for c, i in initial.items()}
        self.home.update((s.lane, s.home) for s in steps if s.home)
        self.open = {c: self.rank.get(i, 0) for i, c in self.home.items()}
        self.cap = {}
        self.direct = []
        self.temps = []
        self.j = Counter()
        self.ball = {(i, p): c for i, lane in enumerate(lanes) for p, c in enumerate(lane, 1)}
        for i, lane in enumerate(lanes):
            k = self.rank.get(i, 0)
            r = len(lane) if not k else bottom_run(lane) if steps[k - 1].keep else 0
            if i in self.home:
                self.cap[self.home[i]] = self.n - r
            for p in range(r + 1, len(lane) + 1):
                c = self.ball[i, p]
                if self.open.get(c, inf) < k:
                    self.direct.append((i, p))
                    self.j[c] += 1
                else:
                    self.temps.append((i, p))
                    self.j[c] += 2
        self.demand = [self.count(x for x in self.direct if self.rank[x[0]] <= mu)
                       for mu in range(len(steps) + 1)]
        self.depth = {c: max([0] + [sum(p <= h and self.ball[i, p] == c for i, p in self.direct) - h
                                    for h in range(1, self.cap.get(c, self.n))]) for c in self.colors}

    def count(self, balls):
        return Counter(self.ball[x] for x in balls)

    def products(self, temps, single_stage=None):
        """No symmetry pruning. Rebuild loads and both sets from each complete assignment."""
        choices = []
        for i, p in temps:
            k = self.rank[i]
            end = self.open.get(self.ball[i, p], k)
            # M1 charges an ineligible placement on a later lane one. Moving it
            # to "nowhere" has the same unit charge and cannot increase displacement.
            latest = inf if single_stage is not None and self.ball[i, p] not in self.open else end
            choices.append([z for z in range(self.n + 1) if not k <= self.rank.get(z, 0) <= latest] + [-1])
        for dest in product(*choices):
            load = [Counter() for _ in self.demand]
            highest = {}
            nowhere = []
            for (i, p), z in zip(temps, dest):
                if z == -1:
                    nowhere.append((i, p))
                    continue
                k = self.rank[i]
                if z in self.home and self.rank.get(z, 0) < k:
                    pair = i, self.home[z]
                    highest[pair] = max(highest.get(pair, 0), p)
                for mu in range(k, self.open.get(self.ball[i, p], k) + 1):
                    load[mu][z] += 1
            beta = {(i, p) for i, p in self.direct if p < highest.get((i, self.ball[i, p]), 0)}
            peak = Counter()
            pi = set()
            valid = True
            for mu, counts in enumerate(load):
                for z, t in counts.items():
                    j = self.rank.get(z, 0)
                    if z in self.home and j < mu:
                        c = self.home[z]
                        peak[c] = max(peak[c], t + self.demand[mu][c] - self.cap[c])
                    elif t > self.n:
                        valid = False
                    elif mu < j and (single_stage is None or mu == single_stage):
                        for p, c in enumerate(self.lanes[z], 1):
                            if p > self.n - t and mu <= self.open.get(c, inf) < j:
                                pi.add((z, p))
            if valid:
                yield Witness(tuple(nowhere), peak, pi, beta)

    def charges(self, w, kind):
        """Colour terms of one assignment; nowhere balls are reported separately."""
        if kind == 'g3':
            union = self.count(w.pi | w.beta)
            return {c: max(w.peak[c], union[c], self.depth[c]) for c in self.colors}
        pushed = self.count(w.pi)
        if kind == 'g2':
            return {c: max(w.peak[c], pushed[c]) for c in self.colors}
        assert kind == 'm1'
        below = self.count(w.beta)
        return {c: max(w.peak[c], below[c]) + pushed[c] for c in self.colors}

    def global_minima(self):
        best = {'g2': inf, 'g3': inf}
        witnesses = {}
        for witness in self.products(self.temps):
            for kind in best:
                cost = len(witness.nowhere) + sum(self.charges(witness, kind).values())
                if cost < best[kind]:
                    best[kind] = cost
                    witnesses[kind] = witness
            if best['g2'] == 0 and best['g3'] == sum(self.depth.values()):
                break
        return best, witnesses

    def local_minimum(self):
        """For M1 take the worst stage, using an optimal assignment for that stage."""
        worst = 0
        winner = None
        for i, k in self.rank.items():
            temps = [x for x in self.temps if x[0] == i]
            best = inf
            for w in self.products(temps, single_stage=k):
                cost = len(w.nowhere) + sum(self.charges(w, 'm1').values())
                if cost < best:
                    best, here = cost, w
                if best == 0:
                    break
            if best > worst:
                worst, winner = best, (k, here)
        return worst, winner


def check(lanes, *, all_plans=False):
    best, ties, _, winners = minima(lanes, with_g3=True, collect=True)
    counts = [Counter() for _ in best]
    keys = set()
    count = 0
    for initial, steps in plans(lanes, inf if all_plans else best[-1]):
        literal = LiteralPlan(lanes, initial, steps)
        g, _ = literal.global_minima()
        m1, _ = literal.local_minimum()
        previous_g2, dig, _ = previous_literal(lanes, initial, steps)
        jp = sum(literal.j.values())
        depth = tuple(literal.depth.values())
        h = sum(depth)
        plan = Plan(lanes, initial, steps)
        assert (jp, depth) == direct_depth(lanes, initial, steps)
        assert m1 == plan.stay(), (lanes, initial, steps, m1, plan.stay())
        assert dig == dig_penalty(plan, applicable(lanes, initial))
        assert previous_g2 == through_push(plan) == g['g2']
        assert g['g3'] >= max(g['g2'], h)
        for floor in {0, max(m1, dig), max(0, g['g3'] - 1), g['g3'], g['g3'] + 1}:
            assert through_push(plan, floor, depth=depth) == max(floor, g['g3']), (lanes, initial, steps)
        old = max(m1, h, g['g2'], dig)
        lean = max(m1, g['g3'], dig)
        values = [jp + old, jp + lean, jp + max(old, lean)]
        for tally, value in zip(counts, values):
            tally[value] += 1
        if values[-1] == best[-1]:
            keys.add(encode(initial, steps))
        count += 1
    assert [min(t) for t in counts] == best
    assert [t[min(t)] for t in counts] == ties
    assert keys == {encode(initial, steps) for initial, steps in winners}
    return count


def check_position_identity():
    # Two colour-2 balls share an interval, with a direct colour-1 ball between them.
    # Exchange the two destination labels: in either labelling only one assignment costs zero.
    for board, home, stages in [('1/212/233/13', '1=1', '2F3,3K2,4F0'),
                                ('13/212/233/1', '4=1', '2F3,3K2,1F0')]:
        lanes = read_board(board)
        initial, steps = read_plan(home, stages)
        p = LiteralPlan(lanes, initial, steps)
        costs = [len(w.nowhere) + sum(p.charges(w, 'g3').values()) for w in p.products(p.temps)]
        assert len(costs) == 9 and costs.count(0) == 1
        assert through_push(Plan(lanes, initial, steps), depth=tuple(p.depth.values())) == min(costs)

    # The same direct ball (lane 4, height 3) is displaced early and sits below
    # a later temp sent to its home. Counting these sets separately changes the minimum.
    lanes = read_board('2211/332/2/3314/4441')
    initial, steps = read_plan('-', '1K2,2K3,3F1,4F0,5K4')
    p = LiteralPlan(lanes, initial, steps)
    best, w = p.global_minima()
    assert w['g3'].pi == w['g3'].beta == {(3, 3)}
    separate = inf
    for assignment in p.products(p.temps):
        pi, beta = p.count(assignment.pi), p.count(assignment.beta)
        cost = sum(max(assignment.peak[c], p.depth[c], pi[c] + beta[c]) for c in p.colors)
        separate = min(separate, len(assignment.nowhere) + cost)
    assert through_push(Plan(lanes, initial, steps), depth=tuple(p.depth.values())) == best['g3'] == 1
    assert separate == 2
    print('position checks: one zero-cost placement in each labelling; union 1, separate counts 2')


def main():
    check_position_identity()
    small = {tuple(sorted((s[:a], s[a:a+b], s[a+b:]))) for s in set(permutations((1, 1, 2, 2)))
             for a, b in product(range(3), repeat=2) if 0 <= 4 - a - b <= 2}
    print('N=2 boards / all plans', len(small), sum(check(b, all_plans=True) for b in sorted(small)),
          flush=True)
    for n, selected in [(4, {4, 5542, 6215, 8523}), (5, {1, 2})]:
        with (ROOT / f'lowerbound/j1ref/pl{n}.txt').open() as src:
            for idx, line in enumerate(src, 1):
                if idx in selected:
                    print('N / row / plans:', n, idx, check(parse_row(line, n)[-1]), flush=True)
                if idx == max(selected):
                    break
    lanes = read_board('./1221/1223/3414/3443')
    p = LiteralPlan(lanes, *read_plan('1=2', '3K1,2F4,4K3,5F0'))
    g, w = p.global_minima()
    assert g == {'g2': 1, 'g3': 2}
    costs = [tuple(len(x.nowhere) + sum(p.charges(x, kind).values()) for kind in ('g2', 'g3'))
             for x in p.products(p.temps)]
    assert costs == [(1, 2)] * 3
    print('B1 (G2,G3) for all three destinations:', costs, 'H:', p.depth, 'G3 optimum:', w['g3'])


if __name__ == '__main__':
    main()
