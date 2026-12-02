"""Recompute the next2 comparison, tie distributions, and example rows from the TSVs."""

import csv
import gzip
from collections import Counter, defaultdict
from itertools import groupby

from diagnose_depth import Distances, pack, path_plan
from diagnose_next2 import VERIFY


def rows(name):
    path = VERIFY / name
    with (gzip.open(path, 'rt') if name.endswith('.gz') else path.open()) as src:
        yield from csv.DictReader(src, delimiter='\t')


def bounds(records, weights):
    totals = defaultdict(Counter)
    for row in records:
        d, base = int(row['d']), int(row['base'])
        for version in ('base', 'a', 'b', 'ab'):
            lb = int(row[version])
            for weight in weights:
                n = 1 if weight == 'rows' else int(row[weight])
                tally = totals[weight, version]
                tally['n'] += n
                tally['over'] += n * (d < lb)
                tally['gap'] += n * (d - lb)
                tally['gain'] += n * (lb > base)
                tally['tight'] += n * (lb == d)
                tally['large'] += n * (d - lb >= 3)
    for key, t in totals.items():
        print(*key, t['n'], t['over'], t['gap'], f'{t["gap"]/t["n"]:.6f}',
              t['gain'], t['tight'], t['large'])


def diagnoses(records, weights=None):
    by_gap = defaultdict(Counter)
    by_delay = defaultdict(Counter)
    by_board = defaultdict(Counter)
    boards = 0
    path_moves = 0
    # Each input group contains the different labelled minimizers of this board.
    for idx, group in groupby(records, key=lambda r: int(r['row'])):
        entries = list(group)
        boards += 1
        status = []
        multiplicities = {'representative': 1}
        if weights is not None:
            multiplicities.update(weights[idx])
        for r in entries:
            if r['d_plan'] == 'inf':
                gap = delay = 'inf'
            else:
                dp = int(r['d_plan'])
                path_moves += dp
                gap, delay = dp - int(r['lb']), dp - int(r['d'])
            status.append(delay == 0)
            for name, weight in multiplicities.items():
                by_gap[name][gap] += weight
                by_delay[name][delay] += weight
        which = 'all' if all(status) else 'mixed' if any(status) else 'none'
        for name, weight in multiplicities.items():
            by_board[name][which] += weight
    print('input boards, witness moves', boards, path_moves)
    for name in by_gap:
        print(name, 'd_plan-LB', by_gap[name])
        print(name, 'd_plan-d', by_delay[name])
        print(name, 'boards with all/mixed/none at d', by_board[name])


def board_key(word):
    return tuple(sorted(pack(tuple(map(int, s)) if s != '.' else ()) for s in word.split('/')))


def crosscheck_plans(orbit_plans, supplied, symmetry):
    def signature(r):
        return tuple(r[c] for c in ('j_plan', 'm1', 'h', 'a_pen', 'd_plan'))

    target = {symmetry.orbit(board_key(r['board'])) for r in supplied}
    expected = defaultdict(Counter)
    for r in orbit_plans:
        key = board_key(r['board'])
        if key in target:
            expected[key][signature(r)] += 1
    for _, group in groupby(supplied, key=lambda r: r['row']):
        entries = list(group)
        key = symmetry.orbit(board_key(entries[0]['board']))
        assert expected[key] == Counter(map(signature, entries))
    print('matched plan-cost and distance multisets in', len(target), 'supplied-board orbits')


def examples(supplied, orbits, symmetry):
    # Five supplied boards where every minimizer misses d by at least one,
    # then five different complete-space boards with the largest d(P)-LB.
    shortest_misses = []
    used = set()
    for _, group in groupby(supplied, key=lambda r: r['row']):
        entries = list(group)
        if all(int(r['d_plan']) > int(r['d']) for r in entries):
            example = min(entries, key=lambda r: int(r['d_plan']))
            key = symmetry.orbit(board_key(example['board']))
            if key not in used and int(example['d_plan']) == int(example['d']) + 1:
                shortest_misses.append(example)
                used.add(key)
        if len(shortest_misses) == 5:
            break
    biggest = []
    for _, group in groupby(orbits, key=lambda r: r['row']):
        example = max(group, key=lambda r: int(r['d_plan']) - int(r['lb']))
        if board_key(example['board']) not in used:
            biggest.append(example)
    biggest.sort(key=lambda r: int(r['d_plan']) - int(r['lb']), reverse=True)
    for label, entries in [('pl4', shortest_misses), ('orbit', biggest[:5])]:
        for r in entries:
            lanes = tuple(tuple(map(int, s)) if s != '.' else () for s in r['board'].split('/'))
            path = [tuple(int(x) - 1 for x in move.split('>')) for move in r['path'].split(',')]
            _, events, _, _ = path_plan(lanes, path)
            tau = {t for t, *_ in events}
            replay = ' '.join(f'{a+1}{b+1}' + (' /' if t in tau else '')
                              for t, (a, b) in enumerate(path, 1)).removesuffix(' /')
            print(label, *(r[c] for c in ('row', 'board', 'initial', 'plan', 'j_plan', 'm1', 'h',
                                          'a_pen', 'lb', 'd', 'd_plan')), replay, sep='\t')


def main():
    print('population version count excess gap_sum mean_gap raised tight gap>=3')
    for n in (4, 5):
        bounds(rows(f'next2-{n}.tsv'), ['rows'])
    bounds(rows('next2-orbits4.tsv'), ['orbits', 'lane_sorted', 'labelled'])
    supplied = list(rows('next2-plans4.tsv'))
    diagnoses(supplied)
    weights = {int(r['row']): {c: int(r[c]) for c in ('lane_sorted', 'labelled')}
               for r in rows('next2-orbit-gaps4.tsv')}
    all_plans = list(rows('next2-orbit-plans4.tsv.gz'))
    diagnoses(all_plans, weights)
    symmetry = Distances()
    crosscheck_plans(all_plans, supplied, symmetry)
    if all(r['d_plan'] != 'inf' for r in all_plans):
        examples(supplied, all_plans, symmetry)


if __name__ == '__main__':
    main()
