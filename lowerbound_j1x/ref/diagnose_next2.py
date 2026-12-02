"""Enumerate tied plans and independently replay the fixed-plan shortest paths."""

import argparse
import csv
import gzip
import shutil
from collections import Counter

from diagnose_depth import pack, path_plan
from jdepth import ROOT, parse_row
from jnext2 import minima


VERIFY = ROOT / 'verification'
HEAD = ('row', 'board', 'd', 'lb', 'initial', 'plan', 'j_plan', 'm1', 'h', 'a_pen')


def encode(initial, steps):
    homes = ','.join(f'{i + 1}={c}' for c, i in sorted(initial.items(), key=lambda p: p[1]))
    stages = ','.join(f'{i + 1}{"K" if keep else "F"}{c}' for i, keep, c, _ in steps)
    return homes or '-', stages or '-'


def plan_jobs(idx, lanes, d, lb, ties):
    board = '/'.join(''.join(map(str, lane)) or '.' for lane in lanes)
    seen = set()
    for w in ties:
        key = encode(w.initial, w.steps)
        assert key not in seen and w.j + w.summed == lb
        seen.add(key)
        yield (idx, board, d, lb, *key, w.j, w.m1, w.h, w.summed)
    assert seen


def jobs():
    with ((ROOT / 'lowerbound/j1ref/pl4.txt').open() as boards,
          (VERIFY / 'next2-4.tsv').open() as bounds):
        for idx, (line, row) in enumerate(zip(boards, csv.DictReader(bounds, delimiter='\t'), strict=True), 1):
            d, j, _, lanes = parse_row(line, 4)
            assert (idx, d, j) == tuple(int(row[c]) for c in ('row', 'd', 'j'))
            lb = int(row['ab'])
            if d - lb < 3:
                continue
            values, ties = minima(lanes, j, ties=True)
            assert values == tuple(int(row[c]) for c in ('base', 'a', 'b', 'ab'))
            yield from plan_jobs(idx, lanes, d, lb, ties)


def prepare():
    with (VERIFY / '.work/next2-jobs4.tsv').open('w', newline='') as out:
        writer = csv.writer(out, delimiter='\t', lineterminator='\n')
        writer.writerow(HEAD)
        writer.writerows(jobs())


def orbit_jobs():
    with (VERIFY / '.work/next2-orbit-jobs4.tsv').open() as src:
        reader = csv.reader(src, delimiter='\t')
        assert next(reader) == list(HEAD)
        yield from reader


def verify(orbits=False):
    distribution = Counter()
    differences = Counter()
    boards = set()
    early_goals = 0
    solved_lanes = {1, 256, 341, 426, 511}
    raw = (VERIFY / '.work/next2-orbit-paths4.tsv' if orbits else VERIFY / 'next2-plans4.tsv')
    expected = orbit_jobs() if orbits else jobs()
    with raw.open() as src:
        records = csv.DictReader(src, delimiter='\t')
        assert records.fieldnames == [*HEAD, 'd_plan', 'path']
        for job, row in zip(expected, records, strict=True):
            assert tuple(map(str, job)) == tuple(row[c] for c in HEAD)
            idx, d, lb, jp, h = (int(row[c]) for c in ('row', 'd', 'lb', 'j_plan', 'h'))
            boards.add(idx)
            if row['d_plan'] == 'inf':
                assert row['path'] == '-'
                distribution['inf'] += 1
                continue
            lanes = tuple(tuple(map(int, s)) if s != '.' else () for s in row['board'].split('/'))
            path = [tuple(int(x) - 1 for x in move.split('>')) for move in row['path'].split(',')]
            length = int(row['d_plan'])
            assert length == len(path) >= d >= lb
            board = list(map(pack, lanes))
            for t, (a, b) in enumerate(path, 1):
                board[b] = (board[b] << 2) | (board[a] & 3)
                board[a] >>= 2
                if t < length and all(lane in solved_lanes for lane in board):
                    early_goals += 1
                    break
            actual, events, cost, by_color = path_plan(lanes, path)
            assert encode(actual, [(i, keep, c, t) for t, i, keep, c in events]) == (row['initial'], row['plan'])
            assert (jp, h) == (cost, sum(by_color))
            distribution[length - lb] += 1
            differences[length - d] += 1
    if orbits:
        with (VERIFY / 'next2-orbit-gaps4.tsv').open() as src:
            gaps = list(csv.DictReader(src, delimiter='\t'))
        assert boards == {int(row['row']) for row in gaps}
        assert sum(distribution.values()) == sum(int(row['plans']) for row in gaps)
        with (raw.open('rb') as inp,
              gzip.GzipFile(VERIFY / 'next2-orbit-plans4.tsv.gz', 'wb', mtime=0) as compressed):
            shutil.copyfileobj(inp, compressed)
    print(f'boards={len(boards)} plans={sum(distribution.values())}')
    print('d_plan - LB', distribution)
    print('d_plan - d', differences)
    print('witnesses passing an earlier goal', early_goals)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare', 'verify'))
    parser.add_argument('--orbits', action='store_true', help='verify the complete four-colour orbit set')
    args = parser.parse_args()
    if args.action == 'prepare':
        (VERIFY / '.work').mkdir(exist_ok=True)
        prepare()
    else:
        verify(args.orbits)
