"""Check subset/interval search against Cartesian products of actual destinations."""

import csv
import itertools
from collections import Counter

from jdepth import ROOT, Step, bottom_run, parse_row
from jnext import Plan, fixed_stay, minima
from jthrough import through_penalty, through_scores


def literal(lanes, initial, steps):
    n = len(lanes) - 1
    cleared = {s.lane: k for k, s in enumerate(steps)}
    homes = {i: c for c, i in initial.items()}
    cap = {c: n - len(lanes[i]) for c, i in initial.items()}
    out = []
    direct = []
    for step in steps:
        lane = lanes[step.lane]
        r = bottom_run(lane) if step.keep else 0
        if step.home:
            homes[step.lane] = step.home
            cap[step.home] = n - r
        out.append(lane[r:])
        direct.append(Counter(c for c in lane[r:] if step.opened & (1 << c)))
    opens = {c: cleared.get(i, -1) for i, c in homes.items()}
    temps = [(k, p, c, opens.get(c, k)) for k, row in enumerate(out)
             for p, c in enumerate(row) if not steps[k].opened & (1 << c)]
    demand = {(c, mu): sum(row[c] for row in direct[:mu + 1])
              for c in cap for mu in range(len(steps))}

    m1 = 0
    for k, step in enumerate(steps):
        xs = [x for x in temps if x[0] == k]
        dests = [i for i in range(n + 1) if i != step.lane] + [-1]
        best = len(xs)
        for assign in itertools.product(dests, repeat=len(xs)):
            cost = assign.count(-1)
            for i in set(assign) - {-1}:
                here = [x for x, lane in zip(xs, assign) if lane == i]
                j = cleared.get(i, -1)
                if j < k and i in homes:
                    c = homes[i]
                    beta = out[k][:max(p for _, p, _, _ in here)].count(c)
                    cost += beta + max([0] + [sum(end >= mu for _, _, _, end in here)
                                             + demand[c, mu] - beta - cap[c]
                                             for mu in range(k, len(steps))])
                elif j > k:
                    before = steps[j].opened
                    cost += sum(not before & (1 << c) for _, _, c, _ in here)
                    need = max(0, len(here) + len(lanes[i]) - n)
                    if need:
                        cost += sum(bool((before & ~step.opened) & (1 << c)) for c in lanes[i][-need:])
            best = min(best, cost)
            if best == 0:
                break
        m1 = max(m1, best)

    choices = [[i for i in range(n + 1) if not k <= cleared.get(i, -1) <= end] + [-1]
               for k, _, _, end in temps]
    g = len(temps)
    for assign in itertools.product(*choices):
        cost = assign.count(-1)
        for i in set(assign) - {-1}:
            peak = 0
            for mu in range(len(steps)):
                load = sum(lane == i and k <= mu <= end for lane, (k, _, _, end) in zip(assign, temps))
                if i in homes and cleared.get(i, -1) < mu:
                    c = homes[i]
                    peak = max(peak, load + demand[c, mu] - cap[c])
                elif load > n:
                    cost = float('inf')
            cost += peak
        g = min(g, cost)
        if g == 0:
            break
    return m1, g


def plans(lanes, budget):
    n = len(lanes) - 1
    choices = [range(n + 1) if not lane else (0, lane[0]) if len(set(lane)) == 1 else (0,)
               for lane in lanes]
    for root in itertools.product(*choices):
        initial = {c: i for i, c in enumerate(root) if c}
        if len(initial) != sum(bool(c) for c in root):
            continue
        rest = [i for i, lane in enumerate(lanes) if lane and not root[i]]
        for order in itertools.permutations(rest):
            def visit(seq, opened, cost):
                if cost > budget:
                    return
                if len(seq) == len(order):
                    yield initial, seq
                    return
                i = order[len(seq)]
                lane = lanes[i]
                options = [(False, c) for c in range(n + 1) if c not in opened]
                if len(set(lane)) > 1 and lane[0] not in opened:
                    options.append((True, lane[0]))
                for keep, home in options:
                    out = lane[bottom_run(lane):] if keep else lane
                    price = len(out) + sum(c not in opened for c in out)
                    step = Step(i, keep, home, sum(1 << c for c in opened))
                    yield from visit(seq + [step], opened | ({home} if home else set()), cost + price)
            yield from visit([], set(initial), 0)


def check(lanes, budget):
    best = None
    leaves = active = longer = 0
    for initial, steps in plans(lanes, budget):
        m1, g = literal(lanes, initial, steps)
        jp, m, fast, h = fixed_stay(lanes, initial, steps)
        plan = Plan(lanes, initial, steps)
        assert (m, m1, g) == (plan.stay(extend=False), fast, through_penalty(plan)), (lanes, initial, steps)
        values = (jp, jp + max(m1, h), jp + max(g, h), jp + max(m1, g, h))
        best = values if best is None else tuple(map(min, zip(best, values)))
        leaves += 1
        active += g > 0
        longer += m1 > m
    assert best == minima(lanes, through_scores, j_hint=0)
    return leaves, active, longer


def main():
    boards = {tuple(sorted((s[:a], s[a:a+b], s[a+b:])))
              for s in set(itertools.permutations((1, 1, 2, 2)))
              for a, b in itertools.product(range(3), repeat=2) if 0 <= 4 - a - b <= 2}
    small = [check(board, float('inf')) for board in sorted(boards)]
    print(f'N=2 boards={len(boards)} plans/positive-G/M1>M={tuple(map(sum, zip(*small)))}', flush=True)
    for n in (4, 5):
        with (ROOT / f'verification/next{n}.tsv').open() as f:
            rows = list(csv.DictReader(f, delimiter='\t'))
        gain = lambda row: int(row['stay']) - int(row['ii'])
        largest = max(map(gain, rows))
        # Affordable cases at both ends, including the greatest observed gain.
        ids = {int(min(rows, key=lambda r: int(r['d']))['row']),
               int(min((r for r in rows if gain(r) == largest), key=lambda r: int(r['d']))['row'])}
        with (ROOT / f'lowerbound/j1ref/pl{n}.txt').open() as f:
            for i, line in enumerate(f, 1):
                if i in ids:
                    _, _, _, lanes = parse_row(line, n)
                    upper = max(minima(lanes, through_scores))
                    print(f'N={n} row={i} J<={upper} plans/positive-G/M1>M={check(lanes, upper)}', flush=True)


if __name__ == '__main__':
    main()
