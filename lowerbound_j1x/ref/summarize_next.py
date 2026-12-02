"""Tabulate the full runs, the fixed-plan gap decomposition and the first-move diagnostics."""

import csv
from collections import Counter
from contextlib import ExitStack

from jdepth import ROOT


DATA = ROOT / 'verification'


def read_tsv(path):
    with path.open() as f:
        yield from csv.DictReader(f, delimiter='\t')


def boards(n):
    names = [f'depth{n}.tsv', f'next{n}.tsv', f'next-outside{n}.tsv', f'next-through{n}.tsv']
    with ExitStack() as stack:
        readers = [csv.DictReader(stack.enter_context((DATA / name).open()), delimiter='\t') for name in names]
        for i, batch in enumerate(zip(*readers, strict=True), 1):
            merged = {}
            for row in batch:
                for key, raw in row.items():
                    value = int(raw)
                    if key in merged and merged[key] != value:
                        raise ValueError(f'N={n} row={i} {key} mismatch')
                    merged[key] = value
            assert merged['row'] == i and merged['ii'] == merged['max_depth']
            yield merged


def corpus_summary(n):
    rows = list(boards(n))
    print(f'N={n} boards={len(rows)}')
    for key in ('j', 'ii', 'stay', 'outside', 'through', 'combined'):
        gaps = Counter(r['d'] - r[key] for r in rows)
        total = sum(g * v for g, v in gaps.items())
        excess = sum(v for g, v in gaps.items() if g < 0)
        print(key, 'excess/sum/mean/hist', excess, total, f'{total / len(rows):.6f}', dict(sorted(gaps.items())))
        if excess:
            print('counterexample rows', [r['row'] for r in rows if r[key] > r['d']])
    for new, old in [('stay', 'ii'), ('outside', 'stay'), ('through', 'depth'), ('combined', 'stay')]:
        print(f'{new}-{old}', dict(sorted(Counter(r[new] - r[old] for r in rows).items())))


def paths_summary():
    rows = [{k: int(v) for k, v in r.items()} for r in read_tsv(DATA / 'next-paths4.tsv')]
    columns = ('b', 'm', 'm1', 'h', 'fixed_ii', 'fixed_stay', 'r_ii', 'r_stay', 'a_ii', 'a_stay')
    print('B group', 'count', *columns)
    for b in sorted({r['b'] for r in rows}) + [None]:
        group = [r for r in rows if b is None or r['b'] == b]
        print(b, len(group), *(sum(r[k] for r in group) for k in columns))
    for a, r in [('a_j', 'b')] + [(f'a_{s}', f'r_{s}') for s in ('ii', 'stay', 'outside', 'through', 'combined')]:
        print(a, 'A/R/d-LB', sum(x[a] for x in rows), sum(x[r] for x in rows), sum(x[a]+x[r] for x in rows),
              'negative residuals', sum(x[r] < 0 for x in rows))
    for new, old in [('m1', 'm'), ('fixed_stay', 'fixed_ii'), ('a_stay', 'a_ii'), ('a_through', 'a_stay')]:
        print(f'{new}-{old}', dict(sorted(Counter(r[new] - r[old] for r in rows).items())))
    print('forced_full/short_upper', sum(r['forced_full'] for r in rows), sum(r['short_upper'] for r in rows))
    print('G on P*', dict(Counter(r['g'] for r in rows)))


def moves_summary():
    rows = list(read_tsv(DATA / 'next-first4.tsv'))
    for p in range(1, 5):
        print(f'p={p} slack', dict(sorted(Counter(r['slack'] for r in rows if int(r['p']) == p).items())))
    for kind in ('full-temp', 'keep-temp'):
        cases = [r for r in rows if r['kind'] == kind]
        for key in ('choices', 'two_places'):
            print(kind, key, dict(sorted(Counter(r[key] for r in cases).items())))
        forced = [r for r in cases if r['two_places'] == '1']
        print(kind, 'forced by both / two moves / first dest matched',
              sum(r['choices'] == '1' for r in forced), sum(r['moves_of_ball'] == '2' for r in forced),
              sum(r['dest_in_two_places'] == '1' for r in forced))
    print('first moves', len(rows), 'slack', dict(sorted(Counter(r['slack'] for r in rows).items())))


if __name__ == '__main__':
    for size in (4, 5):
        corpus_summary(size)
    paths_summary()
    moves_summary()
