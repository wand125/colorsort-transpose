"""Scan the next3 corpora, write all diagnostic ties, and replay fixed-plan solutions."""

import argparse
import csv
import gzip
from collections import Counter
from contextlib import ExitStack
from itertools import groupby

from diagnose_depth import path_plan
from diagnose_next2 import VERIFY, encode
from jdepth import ROOT, Step, parse_row
from jnext import Plan
from jnext3 import VERSIONS, applicable, deep_candidates, dig_terms, fixed, minima
from jthrough import through_penalty


def writer(file, header):
    out = csv.writer(file, delimiter='\t', lineterminator='\n')
    out.writerow(header)
    return out


def rows(file):
    return csv.DictReader(file, delimiter='\t')


def board_text(lanes):
    return '/'.join(''.join(map(str, lane)) or '.' for lane in lanes)


def read_board(text):
    return tuple(tuple(map(int, s)) if s != '.' else () for s in text.split('/'))


def read_plan(homes, stages):
    initial = {int(s[2]): int(s[0]) - 1 for s in homes.split(',') if s != '-'}
    opened = sum(1 << c for c in initial)
    steps = []
    for stage in stages.split(',') if stages != '-' else ():
        i, keep, c = int(stage[0]) - 1, stage[1] == 'K', int(stage[2])
        steps.append(Step(i, keep, c, opened))
        if c:
            opened |= 1 << c
    return initial, tuple(steps)


JOB_HEAD = ('row', 'board', 'd', 'lb', 'initial', 'plan', 'j_plan', 'm1', 'h', 'g2', 'dig')


def scan(n):
    report = VERIFY / f'next3-{n}.tsv'
    jobs = VERIFY / f'.work/next3-jobs{n}.tsv'
    jobs.parent.mkdir(exist_ok=True)
    with ExitStack() as stack:
        corpus = stack.enter_context((ROOT / f'lowerbound/j1ref/pl{n}.txt').open())
        baseline = rows(stack.enter_context((VERIFY / f'next2-{n}.tsv').open()))
        out = stack.enter_context(report.with_suffix('.tmp').open('w', newline=''))
        diag = stack.enter_context(jobs.with_suffix('.tmp').open('w', newline=''))
        counts = [v + ending for ending in ('_ties', '_hits') for v in VERSIONS]
        table = writer(out, ('row', 'd', 'j', *VERSIONS, *counts))
        plans = writer(diag, JOB_HEAD)
        for idx, (line, old) in enumerate(zip(corpus, baseline, strict=True), 1):
            d, j, _, lanes = parse_row(line, n)
            old_base = int(old['base'])
            # The known baseline selects which witnesses to keep, never which plans to score.
            values, ties, hits, winners = minima(lanes, j, collect=d - old_base >= 3)
            assert (idx, d, j, values[0]) == (int(old['row']), int(old['d']), int(old['j']), old_base)
            table.writerow((idx, d, j, *values, *ties, *hits))
            if d - values[-1] >= 3:
                assert len(winners) == ties[-1]
                seen = set()
                for initial, steps in winners:
                    key = encode(initial, steps)
                    assert key not in seen
                    seen.add(key)
                    scores = fixed(lanes, initial, steps)
                    assert scores[0] + max(scores[1:]) == values[-1]
                    plans.writerow((idx, board_text(lanes), d, values[-1], *key, *scores))
            if idx % 5000 == 0:
                out.flush()
                print(f'N={n} rows={idx}', flush=True)
    assert idx == {4: 128331, 5: 3000}[n]
    report.with_suffix('.tmp').replace(report)
    jobs.with_suffix('.tmp').replace(jobs)
    print(f'N={n} finished {idx} rows', flush=True)


def replay(row):
    lanes = read_board(row['board'])
    moves = [tuple(int(x) - 1 for x in pair.split('>')) for pair in row['path'].split(',')]
    initial, events, jp, depth = path_plan(lanes, moves)
    stages = [(i, keep, c, 0) for _, i, keep, c in events]
    assert encode(initial, stages) == (row['initial'], row['plan'])
    assert (jp, sum(depth)) == (int(row['j_plan']), int(row['h']))
    assert len(moves) == int(row['d_plan']) >= int(row['d'])


def examples():
    # Physical lane labels and the exact tied plan printed in RESULTS-next2.
    chosen = {
        1480252: ('B4', '1K1,2F4,4K3,5F2,3F0'), 1484982: ('B1', '3K1,2F4,4K3,5F0'),
        1485047: ('B2', '4K3,5F1,3K2,2F0'), 1540276: ('B3', '4K3,5F2,3F1,2F0'),
        1480254: ('B5', '2K2,1K1,3F4,4K3,5F0'),
        5542: ('A1', '2K3,3F1,4K4,5F0'), 6215: ('A2', '1K1,2K3,3F4,5K2,4F0'),
        7538: ('A3', '2K2,1K3,5K4,4K1,3F0'), 8009: ('A4', '1K2,3F1,4K4,5K3,2F0'),
        8523: ('A5', '5K1,2K2,3K3,4F0'),
    }
    found = {}
    with (gzip.open(VERIFY / 'next2-orbit-plans4.tsv.gz', 'rt') as orbits,
          (VERIFY / 'next2-plans4.tsv').open() as supplied):
        for file in (orbits, supplied):
            for row in rows(file):
                choice = chosen.get(int(row['row']))
                if choice and choice[1] == row['plan']:
                    label = choice[0]
                    assert label not in found
                    found[label] = row
    print('example J M1 H old_G G2 Dig old_LB(P) new_LB(P) old_LB new_LB d d(P)')
    for label in ('B4', 'B1', 'B2', 'B3', 'B5', 'A1', 'A2', 'A3', 'A4', 'A5'):
        row = found[label]
        replay(row)
        lanes = read_board(row['board'])
        initial, steps = read_plan(row['initial'], row['plan'])
        jp, m1, h, g2, dig = fixed(lanes, initial, steps)
        plan = Plan(lanes, initial, steps)
        old_g = through_penalty(plan)
        old_lb, lb = jp + max(m1, h), jp + max(m1, h, g2, dig)
        if label == 'B4':
            assert old_g == 0 and g2 >= 1 and lb >= old_lb + 1
        if label == 'B1':
            assert (old_lb, dig, lb) == (16, 3, 18)
            for c, i, required in applicable(lanes, initial):
                print('B1 (r,p*,n)', deep_candidates(lanes)[c, i],
                      '(mu,D,S_n,S_prime,value)', list(dig_terms(plan, c, i, required)))
        values, _, _, winners = minima(lanes, collect=label in ('B4', 'B1'))
        assert values[0] == old_lb == int(row['lb']) and lb <= int(row['d_plan'])
        print(label, jp, m1, h, old_g, g2, dig, old_lb, lb, values[0], values[3],
              row['d'], row['d_plan'])
        if winners:
            alt, order = winners[0]
            print('  new minimum', *encode(alt, order), 'J/M1/H/G2/Dig', fixed(lanes, alt, order))


def summarize(n):
    with (VERIFY / f'next3-{n}.tsv').open() as src:
        data = [{k: int(v) for k, v in row.items()} for row in rows(src)]
    print('version rows excess gap_sum mean raised exact large ties hits boards_with_hit')
    for v in VERSIONS:
        gaps = [r['d'] - r[v] for r in data]
        print(v, len(data), sum(g < 0 for g in gaps), sum(gaps), f'{sum(gaps) / len(data):.6f}',
              sum(r[v] > r['base'] for r in data), gaps.count(0), sum(g >= 3 for g in gaps),
              sum(r[v + '_ties'] for r in data), sum(r[v + '_hits'] for r in data),
              sum(bool(r[v + '_hits']) for r in data))
    print('gain (G2, Dig, both)', Counter(tuple(r[v] - r['base'] for v in ('g2', 'dig', 'both'))
                                          for r in data))
    print('full vs unrestricted LB differences', sum(r['both'] != r['full_both'] for r in data))
    large = [r for r in data if r['d'] - r['both'] >= 3]
    print('board gap', Counter(r['d'] - r['both'] for r in large))
    print('large unrestricted ties/hits', sum(r['both_ties'] for r in large),
          sum(r['both_hits'] for r in large))
    with ((VERIFY / f'.work/next3-jobs{n}.tsv').open() as jobs,
          (VERIFY / f'next3-plans{n}.tsv').open() as paths):
        records = []
        for job, row in zip(rows(jobs), rows(paths), strict=True):
            assert all(row[k] == v for k, v in job.items())
            assert row['d_plan'] != 'inf'  # full-colour plans admit the next2 construction
            replay(row)
            records.append(row)
    assert Counter(int(r['row']) for r in records) == {
        r['row']: r['full_both_ties'] for r in data if r['d'] - r['full_both'] >= 3}
    print('full d(P)-LB', Counter(int(r['d_plan']) - int(r['lb']) for r in records))
    print('full d(P)-d', Counter(int(r['d_plan']) - int(r['d']) for r in records))
    statuses = Counter()
    for _, group in groupby(records, key=lambda r: r['row']):
        at_d = [r['d_plan'] == r['d'] for r in group]
        statuses['all' if all(at_d) else 'mixed' if any(at_d) else 'none'] += 1
    print('all/mixed/none', statuses, 'replayed moves', sum(int(r['d_plan']) for r in records))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('examples', 'scan', 'summarize'))
    parser.add_argument('n', type=int, choices=(4, 5), nargs='?')
    args = parser.parse_args()
    if args.action == 'examples':
        examples()
    elif args.n is None:
        parser.error('scan and summarize need the board size')
    elif args.action == 'scan':
        scan(args.n)
    else:
        summarize(args.n)
