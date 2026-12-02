"""J の段取り上で深さの罰と J1max を最小化する Python 参照実装。"""

import argparse
import csv
import itertools
import random
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple


ROOT = Path(__file__).resolve().parents[1]


class Step(NamedTuple):
    lane: int
    keep: bool
    home: int     # 0 means no new home
    opened: int   # colour bit mask BEFORE this step, bit c for colour c


class Values(NamedTuple):
    j: int
    max3: int
    jmax: int
    depth: int
    max_depth: int
    sum_depth: int
    temp_depth: int
    split_depth: int


def bottom_run(lane):
    return next((i for i, c in enumerate(lane) if c != lane[0]), len(lane))


def parse_row(line, n):
    d, j, j1, words = line.split(maxsplit=3)
    lanes = [tuple(int(c, 16) for c in word) if word != '.' else ()
             for word in words.split() if word != '/']
    lanes += [()] * (n + 1 - len(lanes))
    balls = sorted(itertools.chain.from_iterable(lanes))
    if (len(lanes) != n + 1 or any(len(lane) > n for lane in lanes)
            or balls != [c for c in range(1, n + 1) for _ in range(n)]):
        raise ValueError(f'invalid board: {words.strip()}')
    return int(d), int(j), int(j1), tuple(lanes)


def direct_depth(lanes, initial, steps):
    """Literal definition, also used on the path-derived plan in the diagnosis."""
    n = len(lanes) - 1
    heights = [[] for _ in range(n + 1)]
    retained = [0] * (n + 1)
    for c, i in initial.items():
        retained[c] = len(lanes[i])
    cost = 0
    for i, keep, home, opened in steps:
        start = bottom_run(lanes[i]) if keep else 0
        if keep:
            retained[home] = start
        for p, c in enumerate(lanes[i][start:], start + 1):
            if opened & (1 << c):
                cost += 1
                heights[c].append(p)
            else:
                cost += 2
    by_color = tuple(max([0] + [sum(p <= h for p in heights[c]) - h
                                for h in range(1, n - retained[c])])
                     for c in range(1, n + 1))
    return cost, by_color


def pen_depth(lanes, initial, steps):
    """Scalar depth penalty for a fixed plan (initial maps home colour to lane)."""
    _, by_color = direct_depth(lanes, initial, steps)
    return sum(by_color)


def initial_choices(lanes, n):
    empties = [i for i, lane in enumerate(lanes) if not lane]
    uniform = [i for i, lane in enumerate(lanes) if lane and bottom_run(lane) == len(lane)]
    occupied = sum(1 << i for i, lane in enumerate(lanes) if lane)
    for count in range(len(uniform), -1, -1):
        for keep in itertools.combinations(uniform, count):
            homes = {lanes[i][0]: i for i in keep}
            if len(homes) != count:
                continue
            rem = occupied ^ sum(1 << i for i in keep)
            available = [c for c in range(1, n + 1) if c not in homes]
            for size in range(min(len(empties), len(available)), -1, -1):
                for colors in itertools.combinations(available, size):
                    yield rem, {**homes, **dict(zip(colors, empties))}, len(empties) - size


@lru_cache(4096)
def moved(lane, keep, opened):
    start = bottom_run(lane) if keep else 0
    out = lane[start:]
    temps = tuple(c for c in reversed(out) if not (1 << c) & opened)
    return len(out) + len(temps), temps


@lru_cache(8192)
def placement_cost(temps, homes, later, depth):
    """Exact subset assignment. Homes give (free, beta by top-down temp index);
    later lanes give their eligible colours and displacement costs by load.
    dp[mask] places exactly that subset, without a 'nowhere' charge.
    Unassigned temps pay one each when we combine the two types of charge.
    """
    full = (1 << len(temps)) - 1
    sizes = [s.bit_count() for s in range(full + 1)]
    dp = [0] + [float('inf')] * full

    def add(eligible, costs):
        for mask in range(full, 0, -1):
            if not dp[mask]:
                continue
            sub = mask & eligible
            while sub:
                dp[mask] = min(dp[mask], dp[mask ^ sub] + costs[sub])
                if not dp[mask]:
                    break
                sub = (sub - 1) & (mask & eligible)

    for free, beta in homes:
        # beta + max(0, t + D - beta + q - cap).
        costs = [0] + [max(beta[(s & -s).bit_length() - 1], sizes[s] - free)
                       for s in range(1, full + 1)]
        add(full, costs)
        if not dp[full]:
            return 0, depth
    for opened, displacement in later:
        eligible = sum(1 << i for i, c in enumerate(temps) if (1 << c) & opened)
        # An ineligible temp costs one here. Sending it nowhere costs one
        # and only reduces the required displacement of this future lane.
        if eligible:
            add(eligible, [displacement[t] for t in sizes])
            if not dp[full]:
                return 0, depth
    base = split = float('inf')
    for mask, other in enumerate(dp):
        temp = len(temps) - sizes[mask]
        base = min(base, temp + other)
        split = min(split, temp + max(depth, other))
    return base, split


def plan_penalties(lanes, initial, buffers, steps, kmax, depth):
    """Return (pen_k, min_assignment[T + max(R, depth)]) for each requested k.
    Any omitted suffix has values (0, depth) because a free buffer exists.
    """
    n = len(lanes) - 1
    free = {c: n - len(lanes[i]) for c, i in initial.items()}
    penalties = []
    for k, (i, keep, home, opened) in enumerate(steps[:kmax]):
        if buffers:
            break  # all temps fit in one buffer, including for subsequent k
        lane = lanes[i]
        start = bottom_run(lane) if keep else 0
        out = lane[start:]
        _, temps = moved(lane, keep, opened)
        for c in free:
            free[c] -= out.count(c)
            # r retained balls and q+D direct balls are distinct in a valid board.
            assert free[c] >= 0
        value = (0, depth)
        if temps:
            # The first assigned temp has the greatest original height.
            beta = {c: [] for c in free}
            for p in range(len(out) - 1, -1, -1):
                if not opened & (1 << out[p]):
                    for c in free:
                        beta[c].append(out[:p].count(c))
            if not any(free[c] >= len(temps) and beta[c][0] == 0 for c in free):
                later = []
                for step in steps[k + 1:]:
                    other = lanes[step.lane]
                    new = step.opened & ~opened
                    displacement = [0]
                    for t in range(1, len(temps) + 1):
                        p = n - t
                        pushed = p < len(other) and new & (1 << other[p]) != 0
                        displacement.append(displacement[-1] + int(pushed))
                    later.append((new, tuple(displacement)))
                homes = tuple((free[c], tuple(beta[c])) for c in free)
                value = placement_cost(temps, homes, tuple(later), depth)
        penalties.append(value)
        if home:
            free[home] = n - start
        else:
            buffers += 1
    return penalties


def temporary_only(lanes, initial, buffers, steps):
    """Minimum of just 'nowhere' and 'still closed at a later lane'.

    One open home can take every temp when all home penalties are dropped;
    likewise one buffer suffices. After the first step one of these exists.
    Without either, the last future lane accepts every colour ever eligible.
    """
    if initial or buffers or not steps:
        return 0
    i, keep, _, opened = steps[0]
    _, temps = moved(lanes[i], keep, opened)
    last_opened = steps[-1].opened
    return sum(not last_opened & (1 << c) for c in temps)


def bounds(lanes, *, kmax=None, j_hint=None):
    """Exact plan minima. kmax=None uses all steps. j_hint only sets the
    first search ceiling; even a wrong hint cannot change the answer.
    """
    lanes = tuple(tuple(lane) for lane in lanes)
    n = len(lanes) - 1
    if kmax is not None and kmax < 1:
        raise ValueError('kmax must be positive')
    runs = [bottom_run(lane) for lane in lanes]
    mixed = [bool(lane) and runs[i] < len(lane) for i, lane in enumerate(lanes)]
    colors = range(1, n + 1)

    @lru_cache(None)
    def members(mask):
        return tuple(i for i in range(n + 1) if mask & (1 << i))

    @lru_cache(None)
    def depth_at_open(rem, c, r):
        # Exactly the occurrences of c in the remaining lanes will be direct.
        if n - r <= 1:
            return 0
        by_height = [0] * (n + 1)
        for i in members(rem):
            for h, ball in enumerate(lanes[i][:n - r - 1], 1):
                if ball == c:
                    by_height[h] += 1
        count = best = 0
        for h in range(1, n - r):
            count += by_height[h]
            best = max(best, count - h)
        return best

    @lru_cache(None)
    def floor(rem, opened):
        # All balls leave, except at most one largest retainable run per colour.
        savings = {}
        total = 0
        for i in members(rem):
            lane = lanes[i]
            total += len(lane)
            c = lane[0]
            if mixed[i] and not opened & (1 << c):
                savings[c] = max(runs[i], savings.get(c, 0))
        return total - sum(savings.values())

    @lru_cache(None)
    def options(rem, opened):
        choices = []
        for i in members(rem):
            lane = lanes[i]
            c = lane[0]
            left = rem ^ (1 << i)
            if mixed[i] and not opened & (1 << c):
                price, _ = moved(lane, True, opened)
                choices.append((Step(i, True, c, opened), left, opened | (1 << c), price))
            price, _ = moved(lane, False, opened)
            if left:  # a final full opening cannot change any pre-step O or depth
                for home in colors:
                    if not opened & (1 << home):
                        choices.append((Step(i, False, home, opened), left, opened | (1 << home), price))
            choices.append((Step(i, False, 0, opened), left, opened, price))
        return choices

    @lru_cache(None)
    def fits(rem, opened, budget):
        if budget < floor(rem, opened):
            return False
        if not rem:
            return True
        return any(fits(left, after, budget - price)
                   for _, left, after, price in options(rem, opened))

    best = dict.fromkeys(Values._fields, float('inf'))
    steps = []
    roots = list(initial_choices(lanes, n))
    limit = j_hint if j_hint is not None else min(
        floor(rem, sum(1 << c for c in initial)) for rem, initial, _ in roots)
    previous = -1

    def ceiling():
        # The simple sum dominates every requested value except possibly
        # the K=3 control when the caller explicitly requests K=1 or 2.
        return min(limit, max(best['sum_depth'], best['max3']) - 1)

    def walk(rem, opened, cost, depth):
        if not fits(rem, opened, ceiling() - cost):
            return
        if not rem:
            if cost <= previous:
                return
            best['j'] = min(best['j'], cost)
            best['depth'] = min(best['depth'], cost + depth)
            temp = temporary_only(lanes, initial, buffers, steps)
            best['temp_depth'] = min(best['temp_depth'], cost + depth + temp)
            if cost >= max(best['max3'], best['jmax']) and cost + depth >= best['sum_depth']:
                return
            upto = None if kmax is None else max(3, kmax)
            penalties = plan_penalties(lanes, initial, buffers, steps, upto, depth)
            p3 = max((p for p, _ in penalties[:3]), default=0)
            pk = max((p for p, _ in penalties[:kmax]), default=0)
            split = max((s for _, s in penalties[:kmax]), default=depth)
            best['max3'] = min(best['max3'], cost + p3)
            best['jmax'] = min(best['jmax'], cost + pk)
            best['max_depth'] = min(best['max_depth'], cost + max(depth, pk))
            best['sum_depth'] = min(best['sum_depth'], cost + depth + pk)
            best['split_depth'] = min(best['split_depth'], cost + split)
            return
        for step, left, after, price in options(rem, opened):
            if not fits(left, after, ceiling() - cost - price):
                continue
            extra = 0
            if step.home:
                extra = depth_at_open(left, step.home, runs[step.lane] if step.keep else 0)
            steps.append(step)
            walk(left, after, cost + price, depth + extra)
            steps.pop()

    while True:
        for rem, initial, buffers in roots:
            opened = sum(1 << c for c in initial)
            if fits(rem, opened, ceiling()):
                depth = sum(depth_at_open(rem, c, len(lanes[i])) for c, i in initial.items())
                walk(rem, opened, 0, depth)
        largest = max(best['sum_depth'], best['max3'])
        if largest <= limit + 1:
            return Values(**best)
        previous = limit
        limit = limit + 1 if largest == float('inf') else largest - 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('n', type=int, choices=(4, 5))
    parser.add_argument('--sample', type=int, help='sample without replacement')
    parser.add_argument('--seed', type=int, default=20261127)
    parser.add_argument('--kmax', type=int, help='default: evaluate all k')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    with (ROOT / f'lowerbound/j1ref/pl{args.n}.txt').open() as f:
        rows = f.read().splitlines()
    with (ROOT / f'ref/gap{args.n}.tsv').open() as f:
        gaps = f.read().splitlines()
    if len(rows) != len(gaps):
        raise ValueError('pl and gap lengths differ')
    ids = range(len(rows))
    if args.sample is not None:
        ids = sorted(random.Random(args.seed).sample(ids, args.sample))
    with args.output.open('w', newline='') as f:
        writer = csv.writer(f, delimiter='\t', lineterminator='\n')
        writer.writerow(('row', 'd', *Values._fields))
        for count, idx in enumerate(ids, 1):
            d, j, _, lanes = parse_row(rows[idx], args.n)
            gap, gd, gj, _, old, original = gaps[idx].split('\t', 5)
            if original != rows[idx] or (int(gd), int(gj), int(gap)) != (d, j, d - int(old)):
                raise ValueError(f'pl/gap row mismatch at {idx + 1}')
            v = bounds(lanes, kmax=args.kmax, j_hint=j)
            if v.j != j or v.max3 != int(old):
                raise ValueError(f'baseline mismatch at {idx + 1}: {v}, expected J={j}, K3={old}')
            writer.writerow((idx + 1, d, *v))
            if count % 1000 == 0:
                f.flush()
                print(f'N={args.n} {count}/{len(ids)}', flush=True)


if __name__ == '__main__':
    main()
