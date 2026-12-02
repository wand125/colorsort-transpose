"""Independent destination products using original positions and explicit stage snapshots."""

import argparse
from collections import deque
from itertools import permutations, product
from math import inf

from check_next import plans
from check_next3 import literal as literal_g2_dig
from check_next4 import LiteralPlan
from jdepth import ROOT, direct_depth, parse_row
from jnext import Plan
from jnext5 import FREE, NOWHERE, Stacking, board_bound, penalty
from verify_next3 import read_board, read_plan, replay, rows
from verify_next5 import EXAMPLES, VERIFY, VERSIONS


def literal(p, version):
    """One-based times/heights. No assignment-cost pruning or interchangeable balls."""
    direct = set(p.direct)
    lowest = {i: min((x for x in direct if x[0] == i), default=None) for i in p.rank}
    keep = {i: (i, 1) not in direct and (i, 1) not in p.temps for i in p.rank}
    choices = {}
    for x in p.ball:
        k = p.rank.get(x[0], 0)
        if k and x not in direct:
            e = p.open.get(p.ball[x], k)
            choices[x] = [z for z in range(p.n + 1) if not k <= p.rank.get(z, 0) <= e] + [None]

    def price(dest, pay=frozenset(), move_early=frozenset()):
        start = {x: p.rank[x[0]] for x in p.temps}
        while True:
            end = {x: p.open.get(p.ball[x], p.rank[x[0]]) for x in start}
            residents = [x for x in start if dest.get(x) is not None]
            for upper in residents:
                for lower in residents:
                    if (upper[0] == lower[0] and upper[1] > lower[1]
                            and dest[upper] == dest[lower]):
                        end[upper] = max(end[upper], p.open.get(p.ball[lower], p.rank[lower[0]]))
            if any(start[x] <= p.rank.get(dest[x], 0) <= end[x] for x in residents):
                return inf
            charged = set(pay)
            peak = dict(p.depth)
            before = {}
            blockers = {}
            for mu in range(1, len(p.demand)):
                for z in range(p.n + 1):
                    here = [x for x in residents if dest[x] == z and start[x] <= mu <= end[x]]
                    if not here:
                        continue
                    j = p.rank.get(z, 0)
                    if z in p.home and j < mu:
                        c = p.home[z]
                        peak[c] = max(peak[c], len(here) + p.demand[mu][c] - p.cap[c])
                        for x in here:
                            charged.update(y for y in direct if y[0] == x[0] and y[1] < x[1]
                                           and p.ball[y] == c)
                            if version != 'r135' and start[x] < mu:
                                for y in direct:
                                    if p.rank[y[0]] == mu and p.ball[y] == c:
                                        blockers.setdefault(y, set()).add(start[x])
                    elif len(here) > p.n:
                        return inf
                    elif j > mu:
                        # Every resident at this snapshot traps the unmoved prefix.
                        deadline = min(start[x] for x in here)
                        for h in range(p.n - len(here) + 1, len(p.lanes[z]) + 1):
                            y = (z, h)
                            before[y] = min(before.get(y, inf), deadline)
            for y in move_early:
                for k in blockers.get(y, ()):
                    for h in range(y[1] + 1, len(p.lanes[y[0]]) + 1):
                        x = (y[0], h)
                        before[x] = min(before.get(x, inf), k)
            new = dict(start)
            for y, limit in before.items():
                if y in direct:
                    if p.open[p.ball[y]] >= limit:
                        charged.add(y)
                else:
                    new[y] = min(new.get(y, inf), limit)
            if new == start:
                break
            start = new
        missing = next((x for x in start if x not in dest), None)
        if missing is not None:
            return min(price({**dest, missing: z}, pay, move_early) for z in choices[missing])
        if version == 'r4':
            for i, y in lowest.items():
                if y is None:
                    continue
                k = min({p.rank[i], before.get(y, inf)} | blockers.get(y, set()))
                supply = 0
                for x, c in p.ball.items():
                    z, h = x
                    if c != p.ball[y] or (z == i and h <= y[1]):
                        continue
                    if x in residents and end[x] >= k:
                        continue
                    if (p.home.get(z) != c and p.rank.get(z, 0) >= k
                            and (h == 1 or (h == 2 and keep[z]))):
                        continue
                    supply += 1
                if supply < p.n - y[1]:
                    charged.add(y)
        undecided = blockers.keys() - charged - move_early
        if undecided:
            y = min(undecided)
            return min(price(dest, pay | {y}, move_early), price(dest, pay, move_early | {y}))
        counts = p.count(charged)
        return (sum(dest[x] is None for x in start)
                + sum(max(peak[c], counts[c]) for c in p.colors))

    if version == 'g3':
        return p.global_minima()[0]['g3']
    assert version in ('r135', 'r2', 'r4')
    return min(price(dict(zip(p.temps, zs))) for zs in product(*(choices[x] for x in p.temps)))


def check_fixed(lanes, initial, steps, v):
    p = LiteralPlan(lanes, initial, steps)
    expected = literal(p, v)
    jp, h = direct_depth(lanes, initial, steps)
    assert (jp, h) == (sum(p.j.values()), tuple(p.depth.values()))
    plan = Plan(lanes, initial, steps)
    for floor in {0, max(0, expected - 1), expected, expected + 1}:
        actual = penalty(plan, h, v, floor)
        assert actual == max(expected, floor), (lanes, initial, steps, v, actual, expected, floor)
        if v != 'g3':
            clipped = Stacking(plan, h).minimum(v, floor, ceiling=floor + 1)
            assert clipped == min(floor + 1, max(expected, floor))
    return expected


def check(v):
    small = {tuple(sorted((s[:a], s[a:a+b], s[a+b:]))) for s in set(permutations((1, 1, 2, 2)))
             for a, b in product(range(3), repeat=2) if 0 <= 4 - a - b <= 2}
    count = 0
    for lanes in sorted(small):
        best = inf
        for initial, steps in plans(lanes, inf):
            g = check_fixed(lanes, initial, steps, v)
            p = LiteralPlan(lanes, initial, steps)
            m1 = p.local_minimum()[0]
            _, dig, _ = literal_g2_dig(lanes, initial, steps)
            best = min(best, sum(p.j.values()) + max(g, m1, dig))
            count += 1
        assert best == board_bound(lanes, v) == board_bound(lanes, v, best + 2)
    print(v, 'N=2 boards / all plans:', len(small), count, flush=True)
    for board in ('1/212/233/13', '12/23/31/123', './312/123/231'):
        lanes = read_board(board)
        best = board_bound(lanes, v)
        values = []
        for initial, steps in plans(lanes, best):
            p = LiteralPlan(lanes, initial, steps)
            g = check_fixed(lanes, initial, steps, v)
            _, dig, _ = literal_g2_dig(lanes, initial, steps)
            values.append(sum(p.j.values()) + max(p.local_minimum()[0], g, dig))
        assert min(values) == best
        print(v, 'N=3 board / plans / LB:', board, len(values), best, flush=True)
    with (VERIFY / 'next4-plans4.tsv').open() as f:
        for r in rows(f):
            if r['plan'] == EXAMPLES.get(int(r['row'])):
                lanes = read_board(r['board'])
                print(v, r['row'], check_fixed(lanes, *read_plan(r['initial'], r['plan']), v), flush=True)
                if v == 'r4' and int(r['row']) == 33859:
                    # The lowest direct in 3F4 is actually at height 4. On
                    # move 2 it settles in an empty home and never moves again.
                    stacks = [[(i, h) for h in range(len(lane))] for i, lane in enumerate(lanes)]
                    moves = []
                    y = (2, 3)
                    for time, pair in enumerate(r['path'].split(','), 1):
                        a, z = (int(s) - 1 for s in pair.split('>'))
                        b = stacks[a].pop()
                        if b == y:
                            moves.append((time, z, len(stacks[z])))
                        stacks[z].append(b)
                    assert moves == [(2, 0, 0)]
    if v == 'r4':
        # An R4 gain not covered by the two specified plans.
        with (ROOT / 'lowerbound/j1ref/pl4.txt').open() as f:
            d, j, _, lanes = parse_row(next(s for i, s in enumerate(f, 1) if i == 82576), 4)
        initial, steps = read_plan('-', '2K1,1F2,3K4,4K3,5F0')
        raw = [check_fixed(lanes, initial, steps, v) for v in ('r2', 'r4')]
        lbs = [board_bound(lanes, v, j) for v in ('r2', 'r4')]
        assert (raw, lbs, d) == ([1, 2], [13, 14], 14)
        print('82576 R2/R4 fixed penalties / board LB / d:', raw, lbs, d)


def check_paths():
    """Use the actual first destinations and move counts of the previous 330 fixed-plan paths."""
    paths = total_moves = early_arrivals = extended = active_kept = 0
    with (VERIFY / 'next4-plans4.tsv').open() as f:
        for r in rows(f):
            replay(r)
            lanes = read_board(r['board'])
            initial, steps = read_plan(r['initial'], r['plan'])
            plan = Plan(lanes, initial, steps)
            jp, depth = direct_depth(lanes, initial, steps)
            model = Stacking(plan, depth)
            n = plan.n
            stacks = [[i * n + h for h in range(len(lane))] for i, lane in enumerate(lanes)]
            times = {b: [] for stack in stacks for b in stack}
            for time, pair in enumerate(r['path'].split(','), 1):
                a, z = (int(s) - 1 for s in pair.split('>'))
                b = stacks[a].pop()
                times[b].append((time, z))
                stacks[z].append(b)
            tau = [times[min(b for b in times if b // n == step.lane and times[b])][0][0]
                   for step in steps]
            assert tau == sorted(tau)
            singles = sum(1 << b for row in model.direct for b in row if len(times[b]) == 1)
            for v in VERSIONS[1:]:
                dest = [FREE] * len(model.balls)
                paid = 0
                while True:
                    state = model.assess(dest, v, paid, singles)
                    assert state is not None, (v, r)
                    cost, starts, ends, charged, _, pending = state
                    assert not charged & singles, (v, charged & singles, r)
                    missing = [t for t, s in enumerate(starts) if s < model.last and dest[t] == FREE]
                    if missing:
                        for t in missing:
                            moves = times[model.balls[t]]
                            assert len(moves) >= 2, (v, t, r)
                            dest[t] = moves[0][1] if len(moves) == 2 else NOWHERE
                        continue
                    if pending is None:
                        break
                    assert not singles & (1 << pending)
                    paid |= 1 << pending
                for t, z in enumerate(dest):
                    if z >= 0:
                        first, last = times[model.balls[t]]
                        assert first[0] <= tau[starts[t]] <= tau[ends[t]] < last[0], (v, t, r)
                if v == 'r4':
                    early_arrivals += sum(s < orig < model.last for s, orig in zip(starts, model.start))
                    extended += sum(e > orig for e, orig in zip(ends, model.end))
                    active_kept += sum(s < model.last == orig for s, orig in zip(starts, model.start))
                assert jp + cost <= int(r['d_plan']), (v, jp, cost, r)
            paths += 1
            total_moves += int(r['d_plan'])
    print('path audit: plans / moves / R4 earlier starts / extended ends / activated kept:',
          paths, total_moves, early_arrivals, extended, active_kept)


def small_distances():
    """Independent shortest distances on physical three-colour boards, modulo lane order."""
    goal = ((), (1, 1, 1), (2, 2, 2), (3, 3, 3))
    dist = {goal: 0}
    queue = deque([goal])
    while queue:
        board = queue.popleft()
        for i, src in enumerate(board):
            for j, dst in enumerate(board):
                if not src or i == j or len(dst) == 3:
                    continue
                child = list(board)
                child[i] = src[:-1]
                child[j] = dst + src[-1:]
                key = tuple(sorted(child))
                if key not in dist:
                    dist[key] = dist[board] + 1
                    queue.append(key)
    exact = [0] * len(VERSIONS)
    for board, d in dist.items():
        values = [board_bound(board, v) for v in VERSIONS]
        assert values == sorted(values) and values[-1] <= d, (board, values, d)
        for i, lb in enumerate(values):
            exact[i] += lb == d
    print('N=3 physical BFS: boards / excess / exact by version:', len(dist), 0, exact)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('version', choices=(*VERSIONS, 'paths', 'bfs3'))
    v = cli.parse_args().version
    if v == 'paths':
        check_paths()
    elif v == 'bfs3':
        small_distances()
    else:
        check(v)
