"""Stage profiles, crossed-stage 'nowhere' costs, and all-colour plan minima."""

import argparse
import csv
from functools import lru_cache
from math import inf
from typing import NamedTuple

from jdepth import ROOT, direct_depth, parse_row
from jnext import Plan, plan_search


@lru_cache(16384)
def placement_profile(count, homes, later):
    """f[u] is the least destination charge with exactly u balls unplaced."""
    if not count:
        return (0,)
    full = (1 << count) - 1
    sizes = tuple(s.bit_count() for s in range(full + 1))
    # dp[mask] places exactly mask at destinations already visited.
    dp = [0] + [inf] * full

    def add(eligible, costs):
        for mask in range(full, 0, -1):
            choices = mask & eligible
            sub = choices
            while sub and dp[mask]:
                dp[mask] = min(dp[mask], dp[mask ^ sub] + costs[sub])
                sub = (sub - 1) & choices

    for beta, windows in homes:
        if not beta[0] and all(active.bit_count() <= free for active, free in windows):
            return (0,) * (count + 1)
        costs = [0]
        for s in range(1, full + 1):
            highest = (s & -s).bit_length() - 1
            peak = max((s & active).bit_count() - free for active, free in windows)
            costs.append(max(beta[highest], peak))
        add(full, costs)
    for eligible, displacement in later:
        add(eligible, [displacement[t] for t in sizes])

    profile = [inf] * (count + 1)
    for mask, cost in enumerate(dp):
        u = count - sizes[mask]
        profile[u] = min(profile[u], cost)
    assert profile[-1] == 0
    return tuple(profile)


def stage_profiles(plan):
    buffer = bool(plan.buffers)
    for k, step in enumerate(plan.steps):
        count = len(plan.temps[k])
        if buffer or not count:
            yield (0,) * (count + 1)
        else:
            yield placement_profile(*plan.placement_inputs(k))
        buffer |= not step.home


def charges(profiles, h):
    m1 = max((min(u + f for u, f in enumerate(row)) for row in profiles), default=0)
    # At R=H, leaving every temp unplaced gives a finite upper bound.
    best = h + sum(len(row) - 1 for row in profiles)
    for r in range(h, best):
        if r >= best:
            break
        u_sum = sum(next(u for u, f in enumerate(row) if f <= r) for row in profiles)
        best = min(best, r + u_sum)
    assert best >= max(m1, h)
    return m1, best


class Witness(NamedTuple):
    initial: dict
    steps: tuple
    j: int
    m1: int
    h: int
    summed: int


def minima(lanes, j_hint=0, *, ties=False):
    """Return (base, a, b, ab) and optionally every labelled minimizer of ab."""
    roots, floor, options, fits = plan_search(lanes)
    roots = [(rem, initial, sum(1 << c for c in initial)) for rem, initial, _ in roots]
    n = len(lanes) - 1
    all_open = (2 << n) - 2
    best = [inf] * 4
    winners = []
    steps = []
    limit = max(j_hint, min(floor(rem, opened) for rem, _, opened in roots))
    previous = -1

    def ceiling():
        # Every score is >= J, and the all-colour sum dominates the other minima.
        return min(limit, best[3] - (0 if ties else 1))

    def visit(rem, opened, cost):
        if rem:
            for step, left, after, price in options(rem, opened):
                if fits(left, after, ceiling() - cost - price):
                    steps.append(step)
                    visit(left, after, cost + price)
                    steps.pop()
            return
        if cost <= previous:
            return
        closed = opened != all_open
        if closed and cost >= best[1]:
            return  # cannot improve either unrestricted minimum
        jp, by_color = direct_depth(lanes, initial, steps)
        assert cost == jp
        h = sum(by_color)
        m1, summed = charges(tuple(stage_profiles(Plan(lanes, initial, steps))), h)
        base, a = jp + max(m1, h), jp + summed
        best[0] = min(best[0], base)
        best[1] = min(best[1], a)
        if not closed:
            best[2] = min(best[2], base)
            if a < best[3]:
                best[3] = a
                winners.clear()
            if ties and a == best[3]:
                winners.append(Witness(initial, tuple(steps), jp, m1, h, summed))

    while True:
        for rem, initial, opened in roots:
            if fits(rem, opened, ceiling()):
                visit(rem, opened, 0)
        if best[3] <= limit + (0 if ties else 1):
            assert best[0] <= min(best[1:3]) <= max(best[1:3]) <= best[3]
            return tuple(best), winners
        previous = limit
        limit = limit + 1 if best[3] == inf else best[3] - (0 if ties else 1)


def scan(n):
    corpus = ROOT / f'lowerbound/j1ref/pl{n}.txt'
    baseline = ROOT / f'verification/next{n}.tsv'
    output = ROOT / f'verification/next2-{n}.tsv'
    with corpus.open() as boards, baseline.open() as old, output.open('w', newline='') as out:
        writer = csv.writer(out, delimiter='\t', lineterminator='\n')
        writer.writerow(('row', 'd', 'j', 'base', 'a', 'b', 'ab'))
        for idx, (line, row) in enumerate(zip(boards, csv.DictReader(old, delimiter='\t'), strict=True), 1):
            d, j, _, lanes = parse_row(line, n)
            values, _ = minima(lanes, j)
            assert (idx, d, j, values[0]) == tuple(int(row[c]) for c in ('row', 'd', 'j', 'stay'))
            writer.writerow((idx, d, j, *values))
            if idx % 10000 == 0:
                out.flush()
                print(f'N={n} rows={idx}', flush=True)
    print(f'N={n} rows={idx} complete', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('n', type=int, choices=(4, 5))
    scan(parser.parse_args().n)
