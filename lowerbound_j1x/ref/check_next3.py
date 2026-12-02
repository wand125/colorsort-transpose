"""Independent, unpruned destination products, Dig counts, and plan enumeration."""

import csv
import gzip
from collections import Counter
from itertools import combinations, permutations, product

from check_next import plans
from diagnose_depth import path_plan
from diagnose_next2 import VERIFY, encode
from jdepth import ROOT, bottom_run, direct_depth, parse_row
from jnext import Plan
from jnext3 import VERSIONS, applicable, dig_penalty, dig_terms, minima, through_push
from jthrough import through_penalty
from verify_next3 import read_board, read_plan


def literal(lanes, initial, steps):
    """Evaluate a complete assignment from scratch, keeping sets of physical ball IDs."""
    n = len(lanes) - 1
    rank = {s.lane: k for k, s in enumerate(steps, 1)}
    homes = {i: c for c, i in initial.items()}
    homes.update((s.lane, s.home) for s in steps if s.home)
    opening = {c: rank.get(i, 0) for i, c in homes.items()}
    weight = {}
    temps = []
    for i, lane in enumerate(lanes):
        k = rank.get(i, 0)
        retained = len(lane) if k == 0 else bottom_run(lane) if steps[k - 1].keep else 0
        for p, c in enumerate(lane, 1):
            if p <= retained:
                w = 0
            elif c in opening and opening[c] < k:
                w = 1
            else:
                w = 2
                temps.append((k, opening.get(c, k)))
            weight[i, p] = w
    candidates = [[i for i in range(n + 1) if not k <= rank.get(i, 0) <= m] + [-1]
                  for k, m in temps]
    cap = {c: n - sum(weight[i, p] == 0 for p in range(1, len(lanes[i]) + 1))
           for i, c in homes.items()}
    demand = Counter()
    for mu in range(1, len(steps) + 1):
        for (i, p), w in weight.items():
            if w == 1 and rank[i] <= mu:
                demand[mu, lanes[i][p - 1]] += 1

    best = len(temps)
    for assignment in product(*candidates):
        overflow = Counter()
        displaced = set()
        valid = True
        for mu in range(1, len(steps) + 1):
            load = Counter(i for i, (k, m) in zip(assignment, temps) if i >= 0 and k <= mu <= m)
            for i, count in load.items():
                j = rank.get(i, 0)
                if j < mu and i in homes:
                    c = homes[i]
                    overflow[c] = max(overflow[c], count + demand[mu, c] - cap[c])
                elif count > n:
                    valid = False
                elif mu < j:
                    for p, c in enumerate(lanes[i], 1):
                        if p > n - count and c in opening and mu <= opening[c] < j:
                            displaced.add((i, p))
        if valid:
            pushed = Counter(lanes[i][p - 1] for i, p in displaced)
            cost = assignment.count(-1) + sum(max(overflow[c], pushed[c]) for c in range(1, n + 1))
            best = min(best, cost)
            if best == 0:
                break

    digs = []
    for c, i in initial.items():
        outside = [(j, p) for j, p in weight if i != j]
        heights = [p for j, p in outside if lanes[j][p - 1] == c]
        r = len(lanes[i])
        if not heights or max(heights) > n - r - 1:
            continue
        need = n - r - max(heights) + 1
        least = []
        for mu in range(len(steps) + 1):
            prices = []
            for j, p in outside:
                z = lanes[j][p - 1]
                if z == c:
                    price = 1
                elif weight[j, p] == 0:
                    price = 2
                else:
                    price = 2 + (opening.get(z, len(steps) + 1) > mu) - weight[j, p]
                prices.append(price)
            sn = min(map(sum, combinations(prices, need)))
            least.append(max(1, demand[mu, c]) + min(sn, 1 + (0 if r else min(prices))))
        digs.append(min(least))
    return best, max(digs, default=0), bool(digs)


def check(lanes):
    best, ties, hits, winners = minima(lanes, collect=True)
    tally = [Counter() for _ in VERSIONS]
    full = set()
    count = 0
    for initial, steps in plans(lanes, best[-1]):
        g2, dig, hit = literal(lanes, initial, steps)
        jp, depth = direct_depth(lanes, initial, steps)
        plan = Plan(lanes, initial, steps)
        base = max(plan.stay(), sum(depth))
        assert through_penalty(plan) <= g2 == through_push(plan)
        assert through_push(plan, base) == max(base, g2)
        assert dig == dig_penalty(plan, applicable(lanes, initial))
        assert hit == bool(applicable(lanes, initial))
        values = [base, max(base, g2), max(base, dig), max(base, g2, dig)]
        if len(plan.open_at) == len(lanes) - 1:
            values.append(values[-1])
            if jp + values[-1] == best[-1]:
                full.add(encode(initial, steps))
        for v, p in enumerate(values):
            tally[v][jp + p, hit] += 1
        count += 1
    for v, counts in enumerate(tally):
        lb = min(value for value, _ in counts)
        assert (lb, counts[lb, False] + counts[lb, True], counts[lb, True]) == (best[v], ties[v], hits[v])
    assert full == {encode(initial, steps) for initial, steps in winners}
    return count


def check_paths(file, separator=','):
    """Compare fixed scores with actual surplus, also at the physical Dig cutoff."""
    count = moves = early = 0
    qualified = Counter()
    for row in csv.DictReader(file, delimiter='\t'):
        lanes = read_board(row['board'].replace(' ', ''))
        path = [tuple(int(x) - 1 for x in pair.split('>')) for pair in row['path'].split(separator)]
        initial, events, jp, depth = path_plan(lanes, path)
        encoded = encode(initial, [(i, keep, c, 0) for _, i, keep, c in events])
        if 'initial' in row:
            assert encoded == (row['initial'], row['plan'])
        _, steps = read_plan(*encoded)
        plan = Plan(lanes, initial, steps)
        homes = applicable(lanes, initial)
        surplus = len(path) - jp
        assert max(plan.stay(), sum(depth), through_push(plan), dig_penalty(plan, homes)) <= surplus
        # Origin IDs identify last moves into each initial home, including a returning old ball.
        stacks = [[(i, p) for p in range(len(lane))] for i, lane in enumerate(lanes)]
        last = {}
        for t, (a, b) in enumerate(path, 1):
            ball = stacks[a].pop()
            stacks[b].append(ball)
            last[ball] = t
            if t < len(path) and all(not col or (len(col) == plan.n and
                    len({lanes[j][p] for j, p in col}) == 1) for col in stacks):
                early += 1
        for c, i, required in homes:
            first_final = min(last[ball] for ball in stacks[i] if ball in last)
            mu = sum(t < first_final for t, *_ in events)
            term = list(dig_terms(plan, c, i, required))[mu]
            assert term[0] == mu and term[-1] <= surplus
            qualified[len(lanes[i])] += 1
        count += 1
        moves += len(path)
    print('paths / moves / Dig homes by r / intermediate goals', count, moves, sorted(qualified.items()), early)


def main():
    sequence = (1, 1, 2, 2)
    small = {tuple(sorted((s[:a], s[a:a+b], s[a+b:]))) for s in set(permutations(sequence))
             for a, b in product(range(3), repeat=2) if 0 <= 4 - a - b <= 2}
    count = 0
    for lanes in sorted(small):
        for initial, steps in plans(lanes, float('inf')):
            g2, dig, _ = literal(lanes, initial, steps)
            plan = Plan(lanes, initial, steps)
            assert through_push(plan) == g2 and dig_penalty(plan, applicable(lanes, initial)) == dig
            count += 1
        check(lanes)
    print('N=2 boards / all fixed plans', len(small), count)
    for n, selected in [(4, {4, 5542, 6215, 8523}), (5, {1, 2})]:
        with (ROOT / f'lowerbound/j1ref/pl{n}.txt').open() as src:
            for idx, line in enumerate(src, 1):
                if idx in selected:
                    lanes = parse_row(line, n)[-1]
                    print('N, row, J-eligible plans', n, idx, check(lanes), flush=True)
                if idx == max(selected):
                    break
    for board, homes, stages in [('12/121/232/3414/3443', '-', '1K1,2F4,4K3,5F2,3F0'),
                                  ('./1221/1223/3414/3443', '1=2', '3K1,2F4,4K3,5F0')]:
        g2, dig, _ = literal(read_board(board), *read_plan(homes, stages))
        assert (g2, dig) == ((1, 0) if homes == '-' else (1, 3))
    print('B4 and B1 matched the literal assignment and subset costs')

    with ((VERIFY / 'next2-plans4.tsv').open() as old, (VERIFY / 'next3-plans4.tsv').open() as new):
        def key(r):
            return r['row'], r['initial'], r['plan']
        distances = {key(r): r['d_plan'] for r in csv.DictReader(old, delimiter='\t')}
        matched = fresh = 0
        for row in csv.DictReader(new, delimiter='\t'):
            if key(row) in distances:
                assert row['d_plan'] == distances[key(row)]
                matched += 1
            else:
                fresh += 1
        print('N=4 diagnostic ties with previous exact distance / newly evaluated', matched, fresh)

    with gzip.open(VERIFY / 'next2-orbit-plans4.tsv.gz', 'rt') as old:
        check_paths(old)
    with (VERIFY / 'depth-paths4.tsv').open() as shortest:
        check_paths(shortest, separator=' ')
    for n in (4, 5):
        with (VERIFY / f'next3-plans{n}.tsv').open() as new:
            check_paths(new)


if __name__ == '__main__':
    main()
