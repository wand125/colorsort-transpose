"""Scan both corpora and collect every labelled plan attaining a diagnostic minimum."""

import argparse
from collections import Counter
from contextlib import ExitStack

from diagnose_next2 import VERIFY, encode
from jdepth import ROOT, direct_depth, parse_row
from jnext import Plan
from jnext3 import G3_VERSIONS, applicable, dig_penalty, minima, through_push
from verify_next3 import board_text, read_board, read_plan, rows, writer


WORK = VERIFY / '.work'
JOB_HEAD = ('row', 'board', 'd', 'lb', 'initial', 'plan', 'd_minus_lb_plan',
            'j_plan', 'm1', 'h', 'g2', 'g3', 'dig')


def fixed(lanes, initial, steps):
    jp, depth = direct_depth(lanes, initial, steps)
    plan = Plan(lanes, initial, steps)
    return (jp, plan.stay(), sum(depth), through_push(plan), through_push(plan, depth=depth),
            dig_penalty(plan, applicable(lanes, initial)))


def b1():
    lanes = read_board('./1221/1223/3414/3443')
    initial, steps = read_plan('1=2', '3K1,2F4,4K3,5F0')
    scores = fixed(lanes, initial, steps)
    assert scores == (15, 1, 1, 1, 2, 3)
    values, ties, _, winners = minima(lanes, with_g3=True, collect=True)
    print('B1 fixed J M1 H G2 G3 Dig:', *scores)
    print('board minima:', values, 'tie counts:', ties)
    for initial, steps in winners:
        print('  ', *encode(initial, steps), fixed(lanes, initial, steps))


def scan(n):
    report = VERIFY / f'next4-{n}.tsv'
    jobs = []
    with ExitStack() as stack:
        corpus = stack.enter_context((ROOT / f'lowerbound/j1ref/pl{n}.txt').open())
        old = rows(stack.enter_context((VERIFY / f'next3-{n}.tsv').open()))
        out = stack.enter_context(report.with_suffix('.tmp').open('w', newline=''))
        table = writer(out, ('row', 'd', 'j', *G3_VERSIONS, *(v + '_ties' for v in G3_VERSIONS)))
        for idx, (line, previous) in enumerate(zip(corpus, old, strict=True), 1):
            d, j, _, lanes = parse_row(line, n)
            # This filter only controls witness storage. It does not prune the search.
            collect = n == 4 and d - int(previous['both']) >= 3
            values, ties, _, winners = minima(lanes, j, with_g3=True, collect=collect)
            assert (idx, d, j, values[0], ties[0]) == tuple(
                int(previous[key]) for key in ('row', 'd', 'j', 'both', 'both_ties'))
            table.writerow((idx, d, j, *values, *ties))
            lb = values[-1]
            if n == 4 and d - lb >= 3:
                assert collect and ties[-1] == len(winners)
                seen = set()
                for initial, steps in winners:
                    key = encode(initial, steps)
                    assert key not in seen
                    seen.add(key)
                    scores = fixed(lanes, initial, steps)
                    lb_plan = scores[0] + max(scores[1:])
                    assert lb_plan == lb
                    jobs.append((idx, board_text(lanes), d, lb, *key, d - lb_plan, *scores))
            if idx % 5000 == 0:
                out.flush()
                print(f'N={n} rows={idx}', flush=True)
    assert idx == {4: 128331, 5: 3000}[n]
    if n == 4:
        WORK.mkdir(exist_ok=True)
        with (WORK / 'next4-jobs4.tsv').open('w', newline='') as out:
            table = writer(out, JOB_HEAD)
            table.writerows(sorted(jobs, key=lambda r: (-r[6], r[0], r[4], r[5])))
    report.with_suffix('.tmp').replace(report)
    print(f'N={n} finished {idx} rows', flush=True)


def summarize(n):
    with (VERIFY / f'next4-{n}.tsv').open() as src:
        boards = [{k: int(v) for k, v in r.items()} for r in rows(src)]
    for v in G3_VERSIONS:
        gaps = Counter(r['d'] - r[v] for r in boards)
        gains = Counter(r[v] - r['both'] for r in boards)
        total = sum(g * c for g, c in gaps.items())
        print(v, 'excess', sum(c for g, c in gaps.items() if g < 0),
              'sum/mean', total, total / len(boards), 'gaps', sorted(gaps.items()),
              'gains', sorted(gains.items()), 'ties', sum(r[v + '_ties'] for r in boards))
    print('two new versions differ (value / tie count)',
          sum(r['g3_dig'] != r['all'] for r in boards),
          sum(r['g3_dig_ties'] != r['all_ties'] for r in boards))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('b1', 'scan', 'summarize'))
    parser.add_argument('n', nargs='?', type=int, choices=(4, 5))
    args = parser.parse_args()
    if args.action == 'b1':
        b1()
    elif args.n is None:
        parser.error('scan and summarize need the board size')
    elif args.action == 'scan':
        scan(args.n)
    else:
        summarize(args.n)
