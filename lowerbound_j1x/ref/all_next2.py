"""Independent goal-side distance enumeration over all four-colour board orbits."""

import argparse
import csv
from collections import Counter
from functools import cache
from heapq import merge
from math import factorial, prod

from diagnose_depth import Distances, moves, pack
from diagnose_next2 import HEAD, VERIFY, plan_jobs
from jdepth import ROOT, parse_row
from jnext2 import minima


WORK = VERIFY / '.work'
ORBITS = WORK / 'next2-orbits4.txt'
HIST_HEAD = ('d', 'base', 'a', 'b', 'ab', 'orbits', 'lane_sorted', 'labelled')
GAP_HEAD = ('row', 'd', 'lb', 'board', 'lane_sorted', 'labelled', 'plans')


@cache
def decode(code):
    return decode(code >> 2) + (1 + (code & 3),) if code != 1 else ()


def orbits():
    symmetry = Distances()
    goal = (1, 256, 341, 426, 511)
    layer = [goal]
    seen = {goal}
    total_sorted = total_labelled = 0
    d = 0
    with ORBITS.open('w') as out:
        while layer:
            following = []
            for board in layer:
                recolored = {tuple(sorted(table[x] for x in board)) for table in symmetry.rename}
                lane_sorted = len(recolored)
                labelled = lane_sorted * factorial(5) // prod(factorial(v) for v in Counter(board).values())
                total_sorted += lane_sorted
                total_labelled += labelled
                print(d, lane_sorted, labelled, *board, file=out)
                for _, child in moves(board):
                    key = symmetry.orbit(tuple(sorted(child)))
                    if key not in seen:
                        seen.add(key)
                        following.append(key)
            print(f'd={d} orbits={len(layer)}', flush=True)
            layer = following
            d += 1
    assert (len(seen), total_sorted, total_labelled) == (1561821, 37449732, 4414410000)


def scan(part):
    # Independent agreement on every pl4 orbit, including distances from our BFS.
    symmetry = Distances()
    known = {}
    with ((ROOT / 'lowerbound/j1ref/pl4.txt').open() as corpus,
          (VERIFY / 'next2-4.tsv').open() as src):
        for line, row in zip(corpus, csv.DictReader(src, delimiter='\t'), strict=True):
            d, _, _, lanes = parse_row(line, 4)
            key = symmetry.orbit(tuple(sorted(map(pack, lanes))))
            values = (d, *(int(row[c]) for c in ('base', 'a', 'b', 'ab')))
            assert known.setdefault(key, values) == values
    hist = {}
    with (ORBITS.open() as boards, (WORK / f'next2-alljobs{part}.tsv').open('w') as jobs,
          (WORK / f'next2-allgaps{part}.tsv').open('w') as gaps):
        plan_writer = csv.writer(jobs, delimiter='\t', lineterminator='\n')
        gap_writer = csv.writer(gaps, delimiter='\t', lineterminator='\n')
        plan_writer.writerow(HEAD)
        gap_writer.writerow(GAP_HEAD)
        for idx, line in enumerate(boards, 1):
            if (idx - 1) % 2 != part:
                continue
            d, lane_sorted, labelled, *codes = map(int, line.split())
            lanes = tuple(map(decode, codes))
            values, _ = minima(lanes)
            bucket = (d, *values)
            existing = known.pop(tuple(codes), None)
            assert existing is None or existing == bucket
            counts = hist.setdefault(bucket, [0, 0, 0])
            counts[0] += 1
            counts[1] += lane_sorted
            counts[2] += labelled
            lb = values[-1]
            if d - lb >= 3:
                check, ties = minima(lanes, ties=True)
                assert check == values and ties
                records = list(plan_jobs(idx, lanes, d, lb, ties))
                plan_writer.writerows(records)
                gap_writer.writerow((idx, d, lb, records[0][1], lane_sorted, labelled, len(ties)))
            if idx % 200000 == part + 1:
                print(f'part={part} orbit={idx}', flush=True)
    with (WORK / f'next2-allhist{part}.tsv').open('w') as out:
        writer = csv.writer(out, delimiter='\t', lineterminator='\n')
        writer.writerow(HIST_HEAD)
        writer.writerows((*key, *counts) for key, counts in sorted(hist.items()))
    # This half must also have encountered precisely its complement of supplied orbits.
    with (WORK / f'next2-unseen{part}.txt').open('w') as out:
        for key in known:
            print(*key, file=out)


def combine():
    with ((WORK / 'next2-unseen0.txt').open() as first,
          (WORK / 'next2-unseen1.txt').open() as second):
        assert set(first).isdisjoint(second)
    hist = {}
    for part in (0, 1):
        with (WORK / f'next2-allhist{part}.tsv').open() as src:
            for row in csv.DictReader(src, delimiter='\t'):
                key = tuple(int(row[c]) for c in HIST_HEAD[:5])
                totals = hist.setdefault(key, [0, 0, 0])
                for i, c in enumerate(HIST_HEAD[5:]):
                    totals[i] += int(row[c])
    assert tuple(map(sum, zip(*hist.values()))) == (1561821, 37449732, 4414410000)
    with (VERIFY / 'next2-orbits4.tsv').open('w') as out:
        writer = csv.writer(out, delimiter='\t', lineterminator='\n')
        writer.writerow(HIST_HEAD)
        writer.writerows((*key, *counts) for key, counts in sorted(hist.items()))
    for name, destination in [('alljobs', WORK / 'next2-orbit-jobs4.tsv'),
                              ('allgaps', VERIFY / 'next2-orbit-gaps4.tsv')]:
        with ((WORK / f'next2-{name}0.tsv').open() as first,
              (WORK / f'next2-{name}1.tsv').open() as second, destination.open('w') as out):
            header = next(first)
            assert header == next(second)
            out.write(header)
            out.writelines(merge(first, second, key=lambda s: int(s.split('\t', 1)[0])))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('orbits', 'scan', 'combine'))
    parser.add_argument('--part', type=int, choices=(0, 1))
    args = parser.parse_args()
    WORK.mkdir(exist_ok=True)
    if args.action == 'orbits':
        orbits()
    elif args.action == 'scan' and args.part is not None:
        scan(args.part)
    elif args.action == 'combine':
        combine()
    else:
        parser.error('scan needs --part 0 or --part 1')
