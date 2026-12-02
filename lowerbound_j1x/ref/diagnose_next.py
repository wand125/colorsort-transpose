"""Replay the 993 supplied shortest paths and measure plan costs and first-move heights."""

import argparse
import csv
from collections import Counter

from diagnose_depth import path_plan
from jdepth import ROOT, Step, bottom_run, parse_row
from jnext import Plan, fixed_stay
from joutside import forced_cases


def read_selected(path, wanted):
    with path.open() as f:
        return {int(row['row']): row for row in csv.DictReader(f, delimiter='\t') if int(row['row']) in wanted}


def first_moves(lanes, path, events, plan, forced):
    n = plan.n
    stacks = [[(i, p) for p in range(1, len(lane) + 1)] for i, lane in enumerate(lanes)]
    counts = Counter()
    first_time, last_time = {}, {}
    stages = {e[0]: k for k, e in enumerate(events)}
    clear = [-1] * (n + 1)
    weight, intervals = {}, {}
    for k, step in enumerate(plan.steps):
        clear[step.lane] = k
        lane = lanes[step.lane]
        r = bottom_run(lane) if step.keep else 0
        for p, c in enumerate(lane[r:], r + 1):
            token = (step.lane, p)
            weight[token] = 1 if step.opened & (1 << c) else 2
            if weight[token] == 2:
                intervals[token] = (events[k][0], events[plan.open_at[c]][0])
    records = []
    supports = {}
    for t, (a, b) in enumerate(path, 1):
        token = stacks[a][-1]
        c = lanes[token[0]][token[1] - 1]
        if not counts[token]:
            first_time[token] = t
            origin, p = token
            assert a == origin and len(stacks[a]) == p
            g = len(stacks[b])
            possible = [j for j, lane in enumerate(stacks) if j != a and len(lane) < n]
            slack = g - (n - p)
            assert b in possible and slack >= 0
            assert slack == sum(n - len(lane) for j, lane in enumerate(stacks) if j not in (a, b))
            assert (slack == 0) == (len(possible) == 1)
            kind = 'other'
            two_places = actual_in = ''
            if t in stages:
                k = stages[t]
                step = plan.steps[k]
                assert step.lane == a and c == lanes[a][p - 1]
                if step.keep and p <= bottom_run(lanes[a]):
                    kind = 'keep-prefix'  # b_k itself is outside J's charged balls
                elif step.opened & (1 << c):
                    kind = 'keep-direct' if step.keep else 'full-direct'
                else:
                    kind = 'keep-temp' if step.keep else 'full-temp'
                    end = plan.open_at[c]  # P* names the actual home of every colour
                    # For exactly two moves, its first destination must survive
                    # through end. This screen uses P* alone, before any heights.
                    dests = {i for i, j in enumerate(clear) if j < k or j > end}
                    two_places, actual_in = len(dests), int(b in dests)
                    if k in forced and b == forced[k][0]:
                        supports[token] = (tuple(stacks[b]), forced[k][1])
            records.append((t, a + 1, b + 1, c, p, g, slack, len(possible), kind,
                            two_places, actual_in, token))
        else:
            assert t not in stages
        counts[token] += 1
        last_time[token] = t
        stacks[b].append(stacks[a].pop())
    assert sorted(sorted(lanes[i][p - 1] for i, p in stack) for stack in stacks) == (
        [[]] + [[c] * n for c in range(1, n + 1)])
    for token, (start, end) in intervals.items():
        if counts[token] == 2:
            assert first_time[token] <= start <= end < last_time[token]
    for token, (below, upper) in supports.items():
        if counts[token] == 2:
            assert sum(counts[y] == weight.get(y, 0) for y in below) <= upper
    for *fields, token in records:
        if fields[-1] != '' and counts[token] == 2:
            assert fields[-1]
        yield (*fields, counts[token])


def diagnose(outside=False, through=False):
    directory = ROOT / 'verification'
    with (ROOT / 'ref/gap4.tsv').open() as f:
        wanted = {idx for idx, line in enumerate(f, 1) if int(line.split('\t', 1)[0]) >= 3}
    with (ROOT / 'lowerbound/j1ref/pl4.txt').open() as f:
        boards = {i: parse_row(line, 4) for i, line in enumerate(f, 1) if i in wanted}
    base = read_selected(directory / 'next4.tsv', wanted)
    if outside:
        outer = read_selected(directory / 'next-outside4.tsv', wanted)
    if through:
        from jthrough import through_penalty
        added = read_selected(directory / 'next-through4.tsv', wanted)
    fields = ['row', 'k3gap', 'd', 'j', 'jp', 'b', 'm', 'm1', 'h', 'a_j',
              'ii', 'fixed_ii', 'a_ii', 'r_ii', 'stay', 'fixed_stay', 'a_stay', 'r_stay']
    if outside:
        fields += ['forced_full', 'short_upper', 'outside', 'fixed_outside', 'a_outside', 'r_outside']
    if through:
        fields += ['g', 'through', 'fixed_through', 'a_through', 'r_through',
                   'combined', 'fixed_combined', 'a_combined', 'r_combined']
    with ((directory / 'depth-paths4.tsv').open() as paths,
          (directory / 'next-paths4.tsv').open('w', newline='') as out,
          (directory / 'next-first4.tsv').open('w', newline='') as first):
        out_rows = csv.writer(out, delimiter='\t', lineterminator='\n')
        out_rows.writerow(fields)
        move_rows = csv.writer(first, delimiter='\t', lineterminator='\n')
        move_rows.writerow(('row', 't', 'source', 'dest', 'color', 'p', 'g', 'slack', 'choices',
                            'kind', 'two_places', 'dest_in_two_places', 'moves_of_ball'))
        for row in csv.DictReader(paths, delimiter='\t'):
            idx = int(row['row'])
            wanted.remove(idx)  # checks missing and duplicate paths
            d, j, _, lanes = boards[idx]
            assert (d, j) == (int(row['d']), int(row['j'])) == (int(base[idx]['d']), int(base[idx]['j']))
            path = [tuple(int(v) - 1 for v in move.split('>')) for move in row['path'].split()]
            assert len(path) == d
            initial, events, jp, by_color = path_plan(lanes, path)
            assert jp == int(row['jp']) and by_color == tuple(map(int, row['by_color'].split(',')))
            homes = ','.join(f'{i + 1}={c}' for c, i in sorted(initial.items(), key=lambda item: item[1]))
            assert (homes or '-') == row['initial_homes']
            assert [f'{t}@{i + 1}{"K" if keep else "F"}{c}' for t, i, keep, c in events] == row['plan'].split()
            opened = sum(1 << c for c in initial)
            steps = []
            for _, i, keep, c in events:
                steps.append(Step(i, keep, c, opened))
                if c:
                    opened |= 1 << c
            assert opened == sum(1 << c for c in range(1, 5))
            plan = Plan(lanes, initial, steps)
            value, m, m1, h = fixed_stay(lanes, initial, steps)
            assert value == jp and plan.stay(extend=False) == m and sum(by_color) == h
            b = d - jp
            k3gap = d - int(row['max3'])
            result = [idx, k3gap, d, j, jp, b, m, m1, h, jp - j]

            def add_bound(minimum, charge):
                cost = jp + charge
                a, r = cost - minimum, d - cost
                assert a >= 0 and a + r == d - minimum
                result.extend((minimum, charge, a, r))

            add_bound(int(base[idx]['ii']), max(m, h))
            add_bound(int(base[idx]['stay']), max(m1, h))
            forced = {k: (dest, u) for k, dest, u in forced_cases(plan)}
            if outside:
                assert int(outer[idx]['stay']) == int(base[idx]['stay'])
                short = sum(u < plan.n - 1 for _, u in forced.values())
                result.extend((len(forced), short))
                add_bound(int(outer[idx]['outside']), max(m1, h, int(short > 0)))
            if through:
                assert int(added[idx]['stay']) == int(base[idx]['stay'])
                g = through_penalty(plan)
                result.append(g)
                add_bound(int(added[idx]['through']), max(g, h))
                add_bound(int(added[idx]['combined']), max(m1, g, h))
            out_rows.writerow(result)
            for move in first_moves(lanes, path, events, plan, forced):
                move_rows.writerow((idx, *move))
    assert not wanted
    print(f'N=4 replayed {len(boards)} shortest paths')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--outside', action='store_true', help='include the forced-destination special case')
    parser.add_argument('--through', action='store_true', help='include through and combined minima')
    args = parser.parse_args()
    diagnose(args.outside, args.through)
