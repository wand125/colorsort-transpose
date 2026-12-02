"""Check each stacking version before advancing. Times cover a fresh board minimization."""

import argparse
import random
from collections import Counter
from pathlib import Path
from statistics import median
from time import process_time_ns

from jdepth import ROOT, moved, parse_row, placement_cost
from jnext import Plan, local_placement
from jnext3 import deep_candidates, through_push
from jnext5 import Stacking, board_bound
from verify_next3 import read_board, read_plan, replay, rows, writer
from verify_next4 import VERIFY, fixed


VERSIONS = ('g3', 'r135', 'r2', 'r4')
SIZES = {4: 128331, 5: 3000}
EXAMPLES = {33859: '1F2,3F4,5K3,4K1,2F0', 2117: '2K1,1F3,5K4,3K2,4F0'}


def examples(through):
    from jdepth import direct_depth
    with (VERIFY / 'next4-plans4.tsv').open() as f:
        for r in rows(f):
            idx = int(r['row'])
            if r['plan'] != EXAMPLES.get(idx):
                continue
            replay(r)
            lanes = read_board(r['board'])
            initial, steps = read_plan(r['initial'], r['plan'])
            jp, depth = direct_depth(lanes, initial, steps)
            plan = Plan(lanes, initial, steps)
            assert fixed(lanes, initial, steps) == (jp, 0, 0, 0, 0, 0)
            print(idx, r['board'], r['plan'], 'd / d(P)', r['d'], r['d_plan'])
            for v in VERSIONS[:VERSIONS.index(through) + 1]:
                if v == 'g3':
                    value = through_push(plan, depth=depth)
                    details = ''
                else:
                    model = Stacking(plan, depth)
                    value, w = model.minimum(v, witness=True)
                    dest, starts, ends, charged, peaks, paid, early = w
                    def position(ball):
                        return (ball // plan.n + 1, ball % plan.n + 1)
                    details = ([(position(ball), z + 1 if z >= 0 else '-', s + 1, e + 1)
                                for ball, z, s, e in zip(model.balls, dest, starts, ends)
                                if s < model.last],
                               [position(b) for b in range((plan.n + 1) * plan.n) if charged >> b & 1],
                               peaks[1:], [position(b) for b in pbits(paid)],
                               [position(b) for b in pbits(early)])
                lb = board_bound(lanes, v)
                print(' ', v, 'penalty / LB(P) / LB:', value, jp + value, lb, details)
                assert jp + value <= int(r['d_plan']) and lb <= int(r['d'])


def pbits(mask):
    return (i for i in range(mask.bit_length()) if mask >> i & 1)


def scan(args):
    n = args.n
    size = SIZES[n]
    if args.sample is not None and not 1 <= args.sample <= size:
        raise ValueError('sample size outside corpus')
    selected = (None if args.sample is None else
                set(random.Random(args.seed).sample(range(1, size + 1), args.sample)))
    tag = '' if selected is None else f'-sample{len(selected)}-s{args.seed}'
    target = args.output or VERIFY / f'next5-{n}{tag}.tsv'
    boards = []
    with ((ROOT / f'lowerbound/j1ref/pl{n}.txt').open() as corpus,
          (VERIFY / f'next4-{n}.tsv').open() as previous):
        for i, (line, old) in enumerate(zip(corpus, rows(previous), strict=True), 1):
            if selected is None or i in selected:
                d, j, _, lanes = parse_row(line, n)
                assert (i, d, j) == tuple(int(old[key]) for key in ('row', 'd', 'j'))
                boards.append((i, d, j, lanes, int(old['all'])))
        assert i == size
    data = [dict(row=i, d=d, j=j) for i, d, j, _, _ in boards]
    if args.stage and args.stage != 'g3':
        with target.open() as f:
            data = [{k: int(v) for k, v in r.items()} for r in rows(f)]
    first = VERSIONS.index(args.stage) if args.stage else 0
    last = VERSIONS.index(args.stage or args.through)
    for vi in range(first, last + 1):
        v = VERSIONS[vi]
        for cached in (moved, placement_cost, local_placement, deep_candidates):
            cached.cache_clear()
        for count, (r, (idx, d, j, lanes, old)) in enumerate(zip(data, boards, strict=True), 1):
            assert (r['row'], r['d'], r['j']) == (idx, d, j)
            start = process_time_ns()
            bound = board_bound(lanes, v, j)
            r[v + '_ns'] = process_time_ns() - start
            r[v] = bound
            if vi == 0:
                assert bound == old, (idx, bound, old)
            else:
                assert bound >= r[VERSIONS[vi - 1]], (idx, v, bound, r)
            if bound > d:
                raise ValueError(f'N={n} row={idx} {v}={bound} > d={d}, {lanes}')
            if count % 1000 == 0:
                print(n, v, count, flush=True)
        fields = ['row', 'd', 'j']
        for name in VERSIONS[:vi + 1]:
            fields.extend((name, name + '_ns'))
        with target.with_suffix('.tmp').open('w', newline='') as f:
            table = writer(f, fields)
            table.writerows([r[k] for k in fields] for r in data)
        target.with_suffix('.tmp').replace(target)
        print(n, v, 'count / excess / gap sum / up vs G3 / up vs previous / ms per board:',
              len(data), sum(r[v] > r['d'] for r in data), sum(r['d'] - r[v] for r in data),
              sum(r[v] > r['g3'] for r in data), sum(r[v] > r[VERSIONS[max(0, vi-1)]] for r in data),
              round(sum(r[v+'_ns'] for r in data) / len(data) / 1e6, 4), flush=True)


def summarize(path):
    with path.open() as f:
        data = [{k: int(v) for k, v in r.items()} for r in rows(f)]
    for i, v in enumerate(VERSIONS):
        if v not in data[0]:
            break
        gaps = Counter(r['d'] - r[v] for r in data)
        inc = Counter(r[v] - r[VERSIONS[max(i - 1, 0)]] for r in data)
        gains = Counter(r[v] - r['g3'] for r in data)
        times = sorted(r[v + '_ns'] / 1e6 for r in data)
        count = len(data)
        gap = sum(g * k for g, k in gaps.items())
        print(v, 'n / excess / sum / mean gap / exact:', count, sum(k for g, k in gaps.items() if g < 0),
              gap, f'{gap/count:.6f}', gaps[0], 'gains vs previous / G3:', sorted(inc.items()),
              sorted(gains.items()), 'mean / median / p95 CPU ms:', f'{sum(times)/count:.4f}',
              f'{median(times):.4f}', f'{times[(95*count + 99)//100 - 1]:.4f}')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest='action', required=True)
    ex = actions.add_parser('examples')
    ex.add_argument('--through', choices=VERSIONS, default='r4')
    scan_cli = actions.add_parser('scan')
    scan_cli.add_argument('n', type=int, choices=SIZES)
    scan_cli.add_argument('--sample', type=int)
    scan_cli.add_argument('--seed', type=int, default=20261127)
    scan_cli.add_argument('--output', type=Path)
    group = scan_cli.add_mutually_exclusive_group()
    group.add_argument('--through', choices=VERSIONS, default='r4')
    group.add_argument('--stage', choices=VERSIONS, help='continue a saved table by one stage')
    stats = actions.add_parser('summarize')
    stats.add_argument('table', type=Path)
    args = cli.parse_args()
    if args.action == 'examples':
        examples(args.through)
    elif args.action == 'summarize':
        summarize(args.table)
    else:
        scan(args)
