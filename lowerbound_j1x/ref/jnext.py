"""Exact plan minima for the extended-stay penalty on the supplied colour-sort boards."""

import argparse
import csv
import random
from functools import cache, lru_cache
from pathlib import Path

from jdepth import (ROOT, Step, bottom_run, direct_depth, initial_choices, moved,
                    parse_row, plan_penalties)


class Plan:
    """Times are zero-based clearing steps, observed just AFTER their moves."""

    def __init__(self, lanes, initial, steps):
        self.n = len(lanes) - 1
        self.lanes = lanes
        self.steps = steps
        self.initial = initial
        self.buffers = sum(not lane for lane in lanes) - sum(not lanes[i] for i in initial.values())
        self.open_at = {c: -1 for c in initial}
        cap = {c: self.n - len(lanes[i]) for c, i in initial.items()}
        self.out = []
        self.temps = []  # top-down positions in out[k], indexed from its bottom
        for k, (i, keep, home, opened) in enumerate(steps):
            r = bottom_run(lanes[i]) if keep else 0
            out = lanes[i][r:]
            self.out.append(out)
            self.temps.append(tuple(p for p in reversed(range(len(out))) if not opened & (1 << out[p])))
            if home:
                self.open_at[home] = k
                cap[home] = self.n - r

        # free[c][mu] = cap_c - cumulative J-direct c balls through step mu.
        self.free = {}
        for c, remaining in cap.items():
            row = []
            for k, out in enumerate(self.out):
                if self.open_at[c] < k:
                    remaining -= out.count(c)
                row.append(remaining)
            self.free[c] = tuple(row)

    def end(self, k, p):
        # A paper plan may omit a colour entirely. Only its source step then
        # has a guaranteed occupancy in this relaxation. Real P* opens all colours.
        return self.open_at.get(self.out[k][p], k)

    def placement_inputs(self, k, extend=True):
        """Destinations and charges for the temporary balls of one source step."""
        pos = self.temps[k]
        out = self.out[k]
        ends = tuple(self.end(k, p) if extend else k for p in pos)
        active = {mu: sum(1 << a for a, end in enumerate(ends) if end >= mu)
                  for mu in sorted(set(ends))}
        homes = []
        for c in self.free:
            if self.open_at[c] < k:
                beta = tuple(out[:p].count(c) for p in pos)
                windows = tuple((mask, self.free[c][mu]) for mu, mask in active.items())
                homes.append((beta, windows))
        later = []
        for future in self.steps[k + 1:]:
            new = future.opened & ~self.steps[k].opened
            eligible = sum(1 << a for a, p in enumerate(pos) if new & (1 << out[p]))
            if eligible:
                lane = self.lanes[future.lane]
                displacement = [0]
                for load in range(1, len(pos) + 1):
                    p = self.n - load
                    pushed = p < len(lane) and bool(new & (1 << lane[p]))
                    displacement.append(displacement[-1] + int(pushed))
                later.append((eligible, tuple(displacement)))
        return len(pos), tuple(homes), tuple(later)

    def stay(self, extend=True, *, kmax=None):
        worst = 0
        # Limit only the sources. The opening times and future lanes still
        # come from the complete plan, including steps beyond kmax.
        for k, step in enumerate(self.steps[:kmax]):
            if self.buffers:
                break  # one free buffer fits this step's entire temporary set
            pos = self.temps[k]
            if len(pos) > worst:  # sending them all nowhere costs len(pos)
                v = local_placement(*self.placement_inputs(k, extend))
                worst = max(worst, v)
            if not step.home:
                break  # from the next stage this lane is a free buffer
        return worst


@lru_cache(16384)
def local_placement(count, homes, later):
    """Subset DP. Unassigned balls pay one each, including ineligible future placements."""
    full = (1 << count) - 1
    sizes = [s.bit_count() for s in range(full + 1)]
    dp = sizes.copy()

    def use(eligible, costs):
        for mask in range(full, 0, -1):
            if dp[mask]:
                choices = mask & eligible
                sub = choices
                while sub:
                    dp[mask] = min(dp[mask], dp[mask ^ sub] + costs[sub])
                    if dp[mask] == 0:
                        break
                    sub = (sub - 1) & choices

    for beta, windows in homes:
        if beta[0] == 0 and all(active.bit_count() <= free for active, free in windows):
            return 0
        costs = [0]
        for s in range(1, full + 1):
            below = beta[(s & -s).bit_length() - 1]
            peak = max((s & active).bit_count() - free for active, free in windows)
            costs.append(max(below, peak))
        use(full, costs)
        if dp[full] == 0:
            return 0
    for eligible, displacement in later:
        use(eligible, [displacement[t] for t in sizes])
        if dp[full] == 0:
            return 0
    return dp[full]


def fixed_stay(lanes, initial, steps):
    jp, by_color = direct_depth(lanes, initial, steps)
    plan = Plan(lanes, initial, steps)
    m = max((v for v, _ in plan_penalties(lanes, initial, plan.buffers, steps, None, 0)), default=0)
    m1 = plan.stay()
    assert m <= m1
    return jp, m, m1, sum(by_color)


def stay_scores(lanes, initial, steps):
    jp, m, m1, h = fixed_stay(lanes, initial, steps)
    return jp, jp + max(m, h), jp + max(m1, h)


def plan_search(lanes):
    """Shared J-cost pruning and clearing choices, including the final home."""
    n = len(lanes) - 1
    runs = tuple(map(bottom_run, lanes))

    @cache
    def members(rem):
        return tuple(i for i in range(n + 1) if rem & (1 << i))

    @cache
    def floor(rem, opened):
        savings = {}
        total = 0
        for i in members(rem):
            lane = lanes[i]
            total += len(lane)
            c = lane[0]
            if runs[i] < len(lane) and not opened & (1 << c):
                savings[c] = max(savings.get(c, 0), runs[i])
        return total - sum(savings.values())

    @cache
    def options(rem, opened):
        choices = []
        for i in members(rem):
            lane = lanes[i]
            c = lane[0]
            left = rem ^ (1 << i)
            if runs[i] < len(lane) and not opened & (1 << c):
                price, _ = moved(lane, True, opened)
                choices.append((Step(i, True, c, opened), left, opened | (1 << c), price))
            price, _ = moved(lane, False, opened)
            # Include named homes even on the last full clearing: the closing
            # endpoints of earlier temporary balls can depend on that name.
            for home in range(1, n + 1):
                if not opened & (1 << home):
                    choices.append((Step(i, False, home, opened), left, opened | (1 << home), price))
            choices.append((Step(i, False, 0, opened), left, opened, price))
        return choices

    @cache
    def fits(rem, opened, budget):
        if budget < floor(rem, opened):
            return False
        return not rem or any(fits(left, after, budget - price)
                              for _, left, after, price in options(rem, opened))

    return list(initial_choices(lanes, n)), floor, options, fits


def minima(lanes, scores=stay_scores, *, j_hint=0):
    """Enumerate all plans that can improve a minimum. scores returns J then bounds >= J.

    The hint changes only the first J budget. The ceiling comes from scored
    witnesses. No shortest distance or previously computed LB is used to prune.
    """
    roots, floor, options, fits = plan_search(lanes)
    steps = []
    best = None
    previous = -1
    limit = max(j_hint, min(floor(rem, sum(1 << c for c in initial)) for rem, initial, _ in roots))
    ceiling = limit

    def walk(rem, opened, cost):
        nonlocal best, ceiling
        if not rem:
            if cost <= previous:
                return
            values = scores(lanes, initial, steps)
            assert values[0] == cost and min(values) == cost
            best = values if best is None else tuple(map(min, zip(best, values)))
            ceiling = min(limit, max(best) - 1)
            return
        for step, left, after, price in options(rem, opened):
            if fits(left, after, ceiling - cost - price):
                steps.append(step)
                walk(left, after, cost + price)
                steps.pop()

    while True:
        for rem, initial, _ in roots:
            opened = sum(1 << c for c in initial)
            if fits(rem, opened, ceiling):
                walk(rem, opened, 0)
        if best is not None and max(best) <= limit + 1:
            return best
        previous = limit
        limit = limit + 1 if best is None else max(best) - 1
        ceiling = limit


def scan(n, output, scores, columns, sample, seed):
    corpus = ROOT / f'lowerbound/j1ref/pl{n}.txt'
    baseline = ROOT / f'verification/depth{n}.tsv'
    with corpus.open() as f:
        rows = f.read().splitlines()
    selected = (set(random.Random(seed).sample(range(1, len(rows) + 1), sample))
                if sample is not None else None)
    with baseline.open() as known, output.open('w', newline='') as out:
        writer = csv.writer(out, delimiter='\t', lineterminator='\n')
        writer.writerow(('row', 'd', *columns))
        count = 0
        for idx, (line, old) in enumerate(zip(rows, csv.DictReader(known, delimiter='\t'), strict=True), 1):
            if selected is not None and idx not in selected:
                continue
            d, j, _, lanes = parse_row(line, n)
            values = minima(lanes, scores, j_hint=j)
            assert (idx, d, j, j) == (int(old['row']), int(old['d']), int(old['j']), values[0])
            if 'ii' in columns:
                assert values[columns.index('ii')] == int(old['max_depth']), idx
            writer.writerow((idx, d, *values))
            count += 1
            if count % 5000 == 0:
                out.flush()
                print(f'N={n} {count} boards', flush=True)
    print(f'N={n} finished {count} boards', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('n', type=int, choices=(4, 5))
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--sample', type=int, help='uniform sample without replacement; default all rows')
    parser.add_argument('--seed', type=int, default=20261127)
    args = parser.parse_args()
    scan(args.n, args.output, stay_scores, ('j', 'ii', 'stay'), args.sample, args.seed)


if __name__ == '__main__':
    main()
