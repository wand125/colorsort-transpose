"""Verify every tied fixed-plan path and display the colour terms of selected examples."""

import argparse
from collections import Counter, defaultdict

from check_next4 import LiteralPlan
from jnext import Plan
from jnext3 import applicable, dig_terms
from verify_next3 import read_board, read_plan, replay, rows
from verify_next4 import JOB_HEAD, VERIFY, WORK, fixed


def played(lanes, path):
    stacks = list(map(list, lanes))
    n = len(lanes) - 1
    moves = Counter()
    pairs = path.split(',') if path else []
    for t, pair in enumerate(pairs, 1):
        a, b = (int(x) - 1 for x in pair.split('>'))
        assert 0 <= a <= n and 0 <= b <= n and a != b and stacks[a] and len(stacks[b]) < n
        c = stacks[a].pop()
        stacks[b].append(c)
        moves[c] += 1
        solved = all(not lane or (len(lane) == n and len(set(lane)) == 1) for lane in stacks)
        assert solved == (t == len(pairs))
    return moves


def audit():
    with (VERIFY / 'next4-4.tsv').open() as f:
        expected = {int(r['row']): (int(r['d']), int(r['all']), int(r['all_ties']))
                    for r in rows(f) if int(r['d']) - int(r['all']) >= 3}
    with (VERIFY / 'next3-plans4.tsv').open() as f:
        old = {(int(r['row']), r['initial'], r['plan']): int(r['d_plan']) for r in rows(f)}
    lengths = defaultdict(list)
    seen = set()
    matched = total_moves = 0
    previous = ()
    with ((WORK / 'next4-jobs4.tsv').open() as jobs, (VERIFY / 'next4-plans4.tsv').open() as paths):
        for job, r in zip(rows(jobs), rows(paths), strict=True):
            assert job == {c: r[c] for c in JOB_HEAD}
            idx, d, lb, gap, dp = (int(r[c]) for c in ('row', 'd', 'lb', 'd_minus_lb_plan', 'd_plan'))
            key = idx, r['initial'], r['plan']
            order = -gap, *key
            assert previous < order and key not in seen
            previous = order
            seen.add(key)
            assert (d, lb) == expected[idx][:2] and d - lb == gap >= 3
            lanes = read_board(r['board'])
            initial, steps = read_plan(r['initial'], r['plan'])
            assert len(Plan(lanes, initial, steps).open_at) == len(lanes) - 1
            scores = fixed(lanes, initial, steps)
            assert scores == tuple(int(r[k]) for k in ('j_plan', 'm1', 'h', 'g2', 'g3', 'dig'))
            assert scores[0] + max(scores[1:]) == lb
            replay(r)  # reconstruct the plan from the identities of the original balls
            assert played(lanes, r['path']).total() == dp
            total_moves += dp
            lengths[idx].append(dp)
            if key in old:
                assert old[key] == dp
                matched += 1
    assert {idx: len(v) for idx, v in lengths.items()} == {idx: x[2] for idx, x in expected.items()}
    gaps, ties, status, plan_extra = (Counter() for _ in range(4))
    for idx, (d, lb, _) in expected.items():
        gap = d - lb
        gaps[gap] += 1
        ties[gap] += len(lengths[idx])
        exact = sum(dp == d for dp in lengths[idx])
        status[gap, 'all' if exact == len(lengths[idx]) else 'some' if exact else 'none'] += 1
        plan_extra.update(dp - d for dp in lengths[idx])
    print('d-LB(P): boards / plans', sorted(gaps.items()), sorted(ties.items()))
    print('boards with all / some / no tied plans attaining d:', sorted(status.items()))
    print('d(P)-d:', sorted(plan_extra.items()))
    print('plans / moves / common distances with next3:', len(seen), total_moves, matched)


def describe(r):
    lanes = read_board(r['board'])
    initial, steps = read_plan(r['initial'], r['plan'])
    p = LiteralPlan(lanes, initial, steps)
    plan = Plan(lanes, initial, steps)
    g, witnesses = p.global_minima()
    m1, local = p.local_minimum()
    digs = {c: min(x[-1] for x in dig_terms(plan, c, i, need)) for c, i, need in applicable(lanes, initial)}
    assert (sum(p.j.values()), m1, sum(p.depth.values()), g['g2'], g['g3'], max(digs.values(), default=0)
            ) == tuple(int(r[k]) for k in ('j_plan', 'm1', 'h', 'g2', 'g3', 'dig'))
    moved = played(lanes, r['path'])
    print(r['row'], r['board'], r['initial'], r['plan'], 'd/LB/d(P)', r['d'], r['lb'], r['d_plan'])
    print('  J / H / Dig / actual moves beyond J by colour:',
          [p.j[c] for c in p.colors], p.depth, digs, [moved[c] - p.j[c] for c in p.colors])
    if local:
        k, witnesses['m1'] = local
        print('  M1 stage', k)
    for kind, w in witnesses.items():
        def tokens(balls):
            return [(i + 1, h, p.ball[i, h]) for i, h in sorted(balls)]
        print(' ', kind, 'colour terms', p.charges(w, kind), 'nowhere', tokens(w.nowhere),
              'peak', {c: v for c, v in w.peak.items() if v}, 'Pi', tokens(w.pi), 'B', tokens(w.beta))
    print('  path', r['path'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('audit', 'examples'))
    parser.add_argument('row', type=int, nargs='*')
    args = parser.parse_args()
    if args.action == 'audit':
        audit()
    else:
        with (VERIFY / 'next4-plans4.tsv').open() as src:
            groups = defaultdict(list)
            for record in rows(src):
                groups[int(record['row'])].append(record)
        for idx in args.row:
            # Prefer a tie that isolates a G3 gain, then the shortest fixed-plan witness.
            def priority(r):
                old = max(int(r[k]) for k in ('m1', 'h', 'g2', 'dig'))
                return old - int(r['g3']), int(r['d_plan']), r['initial'], r['plan']
            describe(min(groups[idx], key=priority))
