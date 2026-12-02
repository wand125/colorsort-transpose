"""Reconstruct one certified shortest path for each large pl4 gap and read its J plan."""

import argparse
import csv
import itertools
from collections import deque
from functools import lru_cache
from pathlib import Path

from jdepth import ROOT, Step, bottom_run, direct_depth, parse_row


def pack(lane):
    # A leading 1 followed by two bits per ball, bottom first.
    code = 1
    for c in lane:
        code = code * 4 + c - 1
    return code


def moves(board):
    for a, x in enumerate(board):
        if x == 1:
            continue
        for b, y in enumerate(board):
            if a == b or y >= 256:
                continue
            child = list(board)
            child[a] = x >> 2
            child[b] = y * 4 + (x & 3)
            yield (a, b), tuple(child)


class Distances:
    radius = 11

    def __init__(self):
        # Lane sorting handles arbitrary physical lane order. Colour renaming
        # also preserves distance and makes more pl4 entries usable as anchors.
        rename = []
        for perm in itertools.permutations(range(4)):
            table = [0, 1] + [0] * 510
            for code in range(4, 512):
                table[code] = 4 * table[code >> 2] + perm[code & 3]
            rename.append(table)
        self.rename = rename
        least = [min(table[x] for table in rename) for x in range(512)]
        self.least = least
        self.perms = [tuple(p for p, table in enumerate(rename) if table[x] == least[x])
                      for x in range(512)]
        self.labelled = {}
        self.orbits = {}
        with (ROOT / 'lowerbound/j1ref/pl4.txt').open() as f:
            for line in f:
                d, _, _, lanes = parse_row(line, 4)
                key = tuple(sorted(pack(lane) for lane in lanes))
                assert key not in self.labelled
                self.labelled[key] = d
                other = self.orbits.setdefault(self.orbit(key), d)
                assert other == d
        # pl4 is not closed under shortest successors. A small goal-side BFS
        # supplies anchors in the thinly represented part near the goal.
        goal = (1, 256, 341, 426, 511)
        self.near = {goal: 0}
        layer = [goal]
        for d in range(1, self.radius + 1):
            following = []
            for board in layer:
                for _, child in moves(board):
                    key = self.orbit(tuple(sorted(child)))
                    if key not in self.near:
                        self.near[key] = d
                        following.append(key)
            layer = following
        assert all(self.orbits.get(key, d) == d for key, d in self.near.items())

    @lru_cache(65536)
    def orbit(self, key):
        smallest = min(self.least[x] for x in key if x != 1)
        # A minimising permutation sends some nonempty lane to 'smallest'.
        candidates = {p for x in key if self.least[x] == smallest for p in self.perms[x]}
        return min(tuple(sorted(self.rename[p][x] for x in key)) for p in candidates)

    def known(self, board):
        key = tuple(sorted(board))
        d = self.labelled.get(key)
        if d is not None:
            return d, 'L'
        orbit = self.orbit(key)
        if orbit in self.orbits:
            return self.orbits[orbit], 'C'
        return self.near.get(orbit), 'B'

    def bridge(self, board, d):
        """Shortest legal bridge to a recorded d-length anchor, in move order."""
        labelled = []
        for move, child in moves(board):
            actual, kind = self.known(child)
            if actual == d - 1:
                if kind == 'L':
                    return child, (move,), kind
                labelled.append((kind, move, child))
        if labelled:
            kind, move, child = min(labelled, key=lambda x: (x[0] != 'C', x[1]))
            return child, (move,), kind
        queue = deque([(board, ())])
        seen = {self.orbit(tuple(sorted(board)))}
        while queue:
            state, prefix = queue.popleft()
            left = d - len(prefix) - 1
            for move, child in moves(state):
                actual, kind = self.known(child)
                if actual is not None:
                    if actual == left:
                        return child, prefix + (move,), kind
                    continue
                key = self.orbit(tuple(sorted(child)))
                if left > self.radius and key not in seen:
                    seen.add(key)
                    queue.append((child, prefix + (move,)))
        raise ValueError(f'no shortest continuation from {board} at d={d}')

    def descend(self, lanes, d):
        board = tuple(map(pack, lanes))
        assert self.known(board) == (d, 'L')
        path = []
        sources = []
        while d:
            board, segment, kind = self.bridge(board, d)
            d -= len(segment)
            # Distances on an m-edge bridge from d0 to d0-m must decrease
            # on EVERY edge, since an edge changes distance by at most one.
            path.extend(segment)
            sources.extend('.' * (len(segment) - 1) + kind)
        return path, ''.join(sources)


def path_plan(lanes, path):
    n = len(lanes) - 1
    # Tokens (original lane, zero-based position) retain their physical identity.
    stacks = [[(i, p) for p in range(len(lane))] for i, lane in enumerate(lanes)]
    first = [[0] * len(lane) for lane in lanes]
    counts = [[0] * len(lane) for lane in lanes]
    for t, (a, b) in enumerate(path, 1):
        assert a != b and stacks[a] and len(stacks[b]) < n
        i, p = stacks[a].pop()
        stacks[b].append((i, p))
        if not first[i][p]:
            first[i][p] = t
        counts[i][p] += 1
    final = {}
    for i, stack in enumerate(stacks):
        if stack:
            colors = {lanes[j][p] for j, p in stack}
            assert len(colors) == 1 and len(stack) == n
            final[i] = colors.pop()
    assert set(final.values()) == set(range(1, n + 1))

    initial = {}
    events = []
    for i, lane in enumerate(lanes):
        s = next((p for p, t in enumerate(first[i]) if t), len(lane))
        assert all(first[i][s:]) and (not s or final[i] == lane[0])
        if not lane or (s and bottom_run(lane) == len(lane)):
            if i in final:
                initial[final[i]] = i
        else:
            events.append((first[i][s], i, bool(s), final.get(i, 0)))
    events.sort()
    assert len({e[0] for e in events}) == len(events)
    steps = []
    opened = sum(1 << c for c in initial)
    extra_direct = [0] * (n + 1)
    for _, i, keep, home in events:
        assert not home or not opened & (1 << home)
        steps.append(Step(i, keep, home, opened))
        start = bottom_run(lanes[i]) if keep else 0
        for p in range(start, len(lanes[i])):
            c = lanes[i][p]
            direct = bool(opened & (1 << c))
            assert counts[i][p] >= (1 if direct else 2)
            if direct and counts[i][p] >= 2:
                extra_direct[c] += 1
        if home:
            opened |= 1 << home
    jp, by_color = direct_depth(lanes, initial, steps)
    assert all(h <= a for h, a in zip(by_color, extra_direct[1:]))
    return initial, events, jp, by_color


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    distances = Distances()
    columns = ('row', 'board', 'd', 'j', 'max3', 'jmax', 'jp', 'jp_minus_j', 'd_minus_jp',
               'pen_depth', 'unexplained', 'by_color', 'initial_homes', 'plan', 'path', 'anchors')
    with (args.output.open('w', newline='') as out,
          (ROOT / 'ref/gap4.tsv').open() as gaps,
          (ROOT / 'verification/depth4.tsv').open() as values):
        writer = csv.writer(out, delimiter='\t', lineterminator='\n')
        writer.writerow(columns)
        for row, (line, bound) in enumerate(zip(gaps, csv.DictReader(values, delimiter='\t'), strict=True), 1):
            g, _, _, _, k3, original = line.rstrip().split('\t', 5)
            assert int(bound['row']) == row and int(k3) == int(bound['max3'])
            if int(g) < 3:
                continue  # all-k J1max >= K=3, so this covers both target sets
            d, j, _, lanes = parse_row(original, 4)
            path, sources = distances.descend(lanes, d)
            initial, events, jp, by_color = path_plan(lanes, path)
            h = sum(by_color)
            assert len(path) == d and j <= jp <= d - h
            homes = ','.join(f'{i + 1}={c}' for c, i in sorted(initial.items(), key=lambda pair: pair[1]))
            steps = ' '.join(f'{t}@{i + 1}{"K" if keep else "F"}{c}' for t, i, keep, c in events)
            played = ' '.join(f'{a + 1}>{b + 1}' for a, b in path)
            writer.writerow((row, original.split(None, 3)[3], d, j, k3, bound['jmax'], jp,
                             jp - j, d - jp, h, d - jp - h, ','.join(map(str, by_color)),
                             homes or '-', steps, played, sources))


if __name__ == '__main__':
    main()
