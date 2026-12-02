"""Small independent exhaustive checks of the profiles, all tied minima, and path lengths."""

import argparse
import csv
import itertools
import subprocess
from collections import Counter
from functools import lru_cache
from math import inf

from check_next import plans
from diagnose_depth import Distances, moves, pack, path_plan
from diagnose_next2 import HEAD, VERIFY, encode
from jdepth import ROOT, bottom_run, direct_depth, parse_row
from jnext import Plan
from jnext2 import charges, minima, stage_profiles


def literal_profiles(lanes, initial, steps):
    n = len(lanes) - 1
    clears = {s.lane: k for k, s in enumerate(steps)}
    homes = {i: c for c, i in initial.items()}
    capacity = {c: n - len(lanes[i]) for c, i in initial.items()}
    out = []
    for step in steps:
        cut = bottom_run(lanes[step.lane]) if step.keep else 0
        out.append(lanes[step.lane][cut:])
        if step.home:
            homes[step.lane] = step.home
            capacity[step.home] = n - cut
    opens = {c: clears.get(i, -1) for i, c in homes.items()}
    profiles = []
    for k, step in enumerate(steps):
        temps = [(p, c) for p, c in enumerate(out[k]) if not step.opened & (1 << c)]
        choices = [[-1] + [i for i in range(n + 1) if i != step.lane and
                           (clears.get(i, -1) < k or steps[clears[i]].opened & (1 << c))]
                   for _, c in temps]
        profile = [inf] * (len(temps) + 1)
        for assigned in itertools.product(*choices):
            cost = 0
            for i in set(assigned) - {-1}:
                group = [ball for ball, dest in zip(temps, assigned) if dest == i]
                j = clears.get(i, -1)
                if j > k:
                    pushed = lanes[i][n - len(group):]
                    cost += sum(bool((steps[j].opened & ~step.opened) & (1 << c)) for c in pushed)
                elif i in homes:
                    c = homes[i]
                    beta = out[k][:max(p for p, _ in group)].count(c)
                    peak = beta
                    for mu in range(k, len(steps)):
                        stay = sum(opens.get(color, k) >= mu for _, color in group)
                        direct = sum(out[t].count(c) for t in range(mu + 1) if opens[c] < t)
                        peak = max(peak, stay + direct - capacity[c])
                    cost += peak
            u = assigned.count(-1)
            profile[u] = min(profile[u], cost)
        profiles.append(tuple(profile))
    return tuple(profiles)


def check_plan(lanes, initial, steps):
    jp, by_color = direct_depth(lanes, initial, steps)
    h = sum(by_color)
    plan = Plan(lanes, initial, steps)
    profiles = literal_profiles(lanes, initial, steps)
    assert profiles == tuple(stage_profiles(plan))
    # Independent enumeration over all per-stage u, with no search over R.
    penalty = min(sum(u) + max([h] + [row[v] for row, v in zip(profiles, u)])
                  for u in itertools.product(*(range(len(row)) for row in profiles)))
    m1 = plan.stay()
    assert charges(profiles, h) == (m1, penalty)
    return jp + max(m1, h), jp + penalty


def check_minima(lanes, budget):
    best = [inf] * 4
    tied = set()
    count = stronger = 0
    for initial, steps in plans(lanes, budget):
        base, a = check_plan(lanes, initial, steps)
        full = len(initial) + sum(bool(s.home) for s in steps) == len(lanes) - 1
        if full and a < best[3]:
            tied.clear()
        if full and a <= best[3]:
            tied.add(encode(initial, steps))
        values = (base, a, base if full else inf, a if full else inf)
        best = list(map(min, zip(best, values)))
        count += 1
        stronger += a > base
    assert best[3] <= budget
    fast, witnesses = minima(lanes, ties=True)
    assert tuple(best) == fast
    keys = [encode(w.initial, w.steps) for w in witnesses]
    assert set(keys) == tied and len(keys) == len(tied)
    return count, stronger


def short_paths():
    # All legal labelled walks through depth five, retaining histories even when
    # colour boards coincide. A plan first observed at t has true distance t.
    boards = ('1112/222/3333/4444/1', '111/2221/3334/444/23')
    records = []
    expected = []
    for idx, word in enumerate(boards, 1):
        lanes = tuple(tuple(map(int, s)) for s in word.split('/'))
        lengths = {}
        path = []

        def visit(board):
            if all(code == 1 or code in (256, 341, 426, 511) for code in board):
                homes, events, _, _ = path_plan(lanes, path)
                key = encode(homes, [(i, keep, c, t) for t, i, keep, c in events])
                lengths[key] = min(lengths.get(key, inf), len(path))
            if len(path) < 5:
                for move, child in moves(board):
                    path.append(move)
                    visit(child)
                    path.pop()
        visit(tuple(map(pack, lanes)))
        assert lengths
        for (homes, stages), length in lengths.items():
            records.append((idx, word, 0, 0, homes, stages, 0, 0, 0, 0))
            expected.append(length)
    work = VERIFY / '.work'
    source, result = (work / f'next2-short-{s}.tsv' for s in ('in', 'out'))
    with source.open('w') as out:
        writer = csv.writer(out, delimiter='\t', lineterminator='\n')
        writer.writerow(HEAD)
        writer.writerows(records)
    subprocess.run([work / 'next2-distance4', source, result], check=True)
    with result.open() as src:
        actual = [int(r['d_plan']) for r in csv.DictReader(src, delimiter='\t')]
    assert actual == expected
    print('walk enumeration and A*:', sorted(Counter(actual).items()))


def shortest_dag():
    """Independent P* reconstruction over all d-decreasing walks on the pl4 gap set."""
    symmetry = Distances()
    # Reuse integer objects for lane codes in the 1.56 million dictionary keys.
    codes = tuple(range(512))
    distance = {}
    with (VERIFY / '.work/next2-orbits4.txt').open() as src:
        for line in src:
            d, _, _, *board = map(int, line.split())
            distance[tuple(codes[x] for x in board)] = d
    assert len(distance) == 1561821

    @lru_cache(131072)
    def down(board, d):
        return tuple((a, child) for (a, _), child in moves(board)
                     if distance[symmetry.orbit(tuple(sorted(child)))] == d - 1)

    total = hits = number = 0
    with (VERIFY / 'next2-plans4.tsv').open() as src:
        for _, group in itertools.groupby(csv.DictReader(src, delimiter='\t'), key=lambda r: r['row']):
            entries = list(group)
            first = entries[0]
            lanes = tuple(tuple(map(int, s)) if s != '.' else () for s in first['board'].split('/'))
            start = tuple(map(pack, lanes))
            assert distance[symmetry.orbit(tuple(sorted(start)))] == int(first['d'])
            initial_low = tuple(map(len, lanes))
            uniform = [bottom_run(lane) == len(lane) for lane in lanes]
            reached = set()
            seen = set()

            def walk(board, d, low, order):
                state = board, low, order
                if state in seen:
                    return
                seen.add(state)
                if not d:
                    final = [0 if code == 1 else (code & 3) + 1 for code in board]
                    initial = {c: i for i, c in enumerate(final) if c and
                               (not lanes[i] or (uniform[i] and low[i] > 0))}
                    steps = [(i, low[i] > 0, final[i], 0) for i in order
                             if not uniform[i] or low[i] == 0]
                    reached.add(encode(initial, steps))
                    return
                for a, child in down(board, d):
                    height = (child[a].bit_length() - 1) // 2
                    if height < low[a]:
                        # The most recent new low is the first move of this
                        # lane's deepest original ball moved so far.
                        new_low = low[:a] + (height,) + low[a + 1:]
                        walk(child, d - 1, new_low, tuple(i for i in order if i != a) + (a,))
                    else:
                        walk(child, d - 1, low, order)
            walk(start, int(first['d']), initial_low, ())
            for r in entries:
                hit = (r['initial'], r['plan']) in reached
                assert hit == (r['d_plan'] == r['d'])
                hits += hit
            total += len(entries)
            number += 1
    print(f'all shortest walks: boards={number} tied plans={total} attained at d={hits}')


def main():
    small = {tuple(sorted((s[:a], s[a:a+b], s[a+b:])))
             for s in set(itertools.permutations((1, 1, 2, 2)))
             for a, b in itertools.product(range(3), repeat=2) if 0 <= 4 - a - b <= 2}
    stats = [check_minima(lanes, inf) for lanes in sorted(small)]
    print(f'N=2 boards={len(small)} (plans, strictly stronger)={tuple(map(sum, zip(*stats)))}')
    for n, ids in [(4, {4, 17143}), (5, {1, 2})]:
        with ((ROOT / f'lowerbound/j1ref/pl{n}.txt').open() as boards,
              (VERIFY / f'next2-{n}.tsv').open() as bounds):
            for idx, (line, row) in enumerate(zip(boards, csv.DictReader(bounds, delimiter='\t'), strict=True), 1):
                if idx in ids:
                    _, _, _, lanes = parse_row(line, n)
                    print(f'N={n} row={idx} (plans, strictly stronger)={check_minima(lanes, int(row["ab"]))}')
                if idx == max(ids):
                    break
    short_paths()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shortest-dag', action='store_true', help='use the complete reverse BFS distance file')
    if parser.parse_args().shortest_dag:
        shortest_dag()
    else:
        main()
