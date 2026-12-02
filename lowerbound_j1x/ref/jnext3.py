"""Fixed-plan G2, G3 and Dig, and exact minima with labelled ties."""

from functools import lru_cache
from math import inf

from jdepth import direct_depth
from jnext import Plan, plan_search


def through_push(plan, floor=0, *, depth=None):
    """Return max(floor, G2), or max(floor, G3) with per-colour depth H_1,...,H_n."""
    n, steps = plan.n, plan.steps
    h = sum(depth) if depth is not None else 0
    floor = max(floor, h)
    best = sum(map(len, plan.temps)) + h  # send them all nowhere
    if best <= floor:
        return floor

    rank = [-1] * (n + 1)
    home = [0] * (n + 1)
    for c, i in plan.initial.items():
        home[i] = c
    for k, step in enumerate(steps):
        rank[step.lane] = k
        home[step.lane] = step.home

    # Bits identify original balls, even when two stages displace the same one.
    colors = [0] * (n + 1)
    for i, lane in enumerate(plan.lanes):
        for p, c in enumerate(lane):
            colors[c] |= 1 << (i * n + p)

    # The third field identifies all lower J-direct balls in the same Y_k.
    # Equal intervals alone no longer make two balls interchangeable for G3.
    intervals = []
    destinations = {}
    for k, out in enumerate(plan.out):
        i = steps[k].lane
        start = len(plan.lanes[i]) - len(out)
        below = 0
        for p, c in enumerate(out):
            if steps[k].opened & (1 << c):
                if depth is not None:
                    below |= 1 << (i * n + start + p)
            else:
                end = plan.end(k, p)
                intervals.append((k, end, below))
                if (k, end) not in destinations:
                    destinations[k, end] = [z for z, j in enumerate(rank) if not k <= j <= end]
    intervals.sort(key=lambda item: (len(destinations[item[:2]]), item))
    load = [[0] * len(steps) for _ in rank]
    # Start each running peak at H_c. Bits in pushed denote Pi union B.
    peaks = [0, *depth] if depth is not None else [0] * (n + 1)

    def place(index, first, pushed, cost):
        nonlocal best
        if cost >= best or best <= floor:
            return
        if index == len(intervals):
            best = cost
            return
        k, end, below = intervals[index]
        times = range(k, end + 1)
        same = index + 1 < len(intervals) and intervals[index + 1] == intervals[index]
        for i in destinations[k, end]:
            if i < first:
                continue
            j = rank[i]
            c = home[i] if j < k else 0
            old_peak = peaks[c]
            displaced = pushed
            extra = 0
            if c:
                peak = max(old_peak, max(load[i][mu] + 1 - plan.free[c][mu] for mu in times))
                displaced |= below & colors[c]
                before = (colors[c] & pushed).bit_count()
                after = (colors[c] & displaced).bit_count()
                extra = max(peak, after) - max(old_peak, before)
                peaks[c] = peak
            else:
                if any(load[i][mu] >= n for mu in times):
                    continue
                if j > end:
                    lane = plan.lanes[i]
                    for mu in times:
                        p = n - 1 - load[i][mu]  # newly displaced original height, zero based
                        if p < len(lane) and (steps[j].opened & ~steps[mu].opened) & (1 << lane[p]):
                            displaced |= 1 << (i * n + p)
                    if displaced != pushed:
                        for color in range(1, n + 1):
                            before = (pushed & colors[color]).bit_count()
                            after = (displaced & colors[color]).bit_count()
                            extra += max(peaks[color], after) - max(peaks[color], before)
            if cost + extra < best:
                for mu in times:
                    load[i][mu] += 1
                place(index + 1, i if same else 0, displaced, cost + extra)
                for mu in times:
                    load[i][mu] -= 1
            peaks[c] = old_peak
            if best <= floor:
                return
        place(index + 1, n + 1 if same else 0, pushed, cost + 1)

    place(0, 0, 0, h)
    return max(floor, best)


@lru_cache(128)
def deep_candidates(lanes):
    """Map a possible (initial colour, lane) to (r, p*, required outsiders)."""
    n = len(lanes) - 1
    found = {}
    for i, lane in enumerate(lanes):
        r = len(lane)
        if len(set(lane)) > 1 or r >= n - 1:
            continue
        for c in (lane[:1] or range(1, n + 1)):
            pstar = max((p for j, other in enumerate(lanes) if j != i
                         for p, ball in enumerate(other, 1) if ball == c), default=0)
            if 0 < pstar <= n - r - 1:
                found[c, i] = (r, pstar, n - r - pstar + 1)
    return found


def dig_terms(plan, c, i, required):
    """Yield (mu, D_c, S_n, S', value); mu counts clearings strictly before t_c."""
    r = len(plan.lanes[i])
    sources = {step.lane: k for k, step in enumerate(plan.steps)}
    outsiders = []  # colour, J weight; candidates stay distinct, including repeated colours
    for j, lane in enumerate(plan.lanes):
        if j == i:
            continue
        k = sources.get(j)
        retained = len(lane) if k is None else len(lane) - len(plan.out[k])
        for p, color in enumerate(lane):
            w = 0 if p < retained else 1 if plan.steps[k].opened & (1 << color) else 2
            outsiders.append((color, w))
    direct = 0
    for mu in range(len(plan.steps) + 1):
        if mu:
            direct += plan.out[mu - 1].count(c)  # c was open from the start
        costs = []
        for color, w in outsiders:
            if color == c:
                costs.append(1)
            elif w == 0:
                costs.append(2)
            else:
                # open_at is zero based. A colour omitted from a paper plan is still closed.
                closed = plan.open_at.get(color, len(plan.steps)) >= mu
                costs.append(2 - w + closed)
        costs.sort()
        small = sum(costs[:required])
        first = costs[0] if r == 0 else 0
        yield mu, direct, small, first, max(1, direct) + min(small, 1 + first)


def dig_penalty(plan, homes):
    return max((min(row[-1] for row in dig_terms(plan, c, i, required))
                for c, i, required in homes), default=0)


def applicable(lanes, initial):
    candidates = deep_candidates(lanes)
    return [(c, i, candidates[c, i][2]) for c, i in initial.items() if (c, i) in candidates]


def fixed(lanes, initial, steps):
    jp, depth = direct_depth(lanes, initial, steps)
    plan = Plan(lanes, initial, steps)
    return jp, plan.stay(), sum(depth), through_push(plan), dig_penalty(plan, applicable(lanes, initial))


VERSIONS = ('base', 'g2', 'dig', 'both', 'full_both')
G3_VERSIONS = ('both', 'g3_dig', 'all')


def minima(lanes, j_hint=0, *, collect=False, with_g3=False):
    """Return minima, tie counts, Dig-condition counts, and optional last-version winners.

    With G3, all three versions include paper plans with unnamed final colours.
    """
    roots, floor, options, fits = plan_search(lanes)
    roots = [(rem, initial, sum(1 << c for c in initial), applicable(lanes, initial))
             for rem, initial, _ in roots]
    all_open = (2 << (len(lanes) - 1)) - 2
    best = [inf] * len(G3_VERSIONS if with_g3 else VERSIONS)
    ties = [0] * len(best)
    hits = [0] * len(best)
    winners = []
    steps = []
    previous = -1
    limit = max(j_hint, min(floor(rem, opened) for rem, _, opened, _ in roots))

    def visit(rem, opened, jp):
        if rem:
            for step, left, after, price in options(rem, opened):
                if fits(left, after, min(limit, best[-1]) - jp - price):
                    steps.append(step)
                    visit(left, after, jp + price)
                    steps.pop()
            return
        if jp <= previous:
            return
        cost, depth = direct_depth(lanes, initial, steps)
        assert jp == cost
        plan = Plan(lanes, initial, steps)
        m1 = plan.stay()
        base = max(sum(depth), m1)
        if jp + (m1 if with_g3 else base) > best[-1]:
            return
        dig = dig_penalty(plan, homes)
        if with_g3:
            both = through_push(plan, floor=max(base, dig))
            g3_dig = through_push(plan, floor=max(m1, dig), depth=depth)
            values = (both, g3_dig, max(both, g3_dig))
        else:
            g2 = through_push(plan, floor=base)
            dig = max(base, dig)
            both = max(g2, dig)
            values = (base, g2, dig, both, both) if opened == all_open else (base, g2, dig, both)
        for v, penalty in enumerate(values):
            lb = jp + penalty
            if lb < best[v]:
                best[v] = lb
                ties[v] = hits[v] = 0
                if v == len(best) - 1:
                    winners.clear()
            if lb == best[v]:
                ties[v] += 1
                hits[v] += bool(homes)
                if collect and v == len(best) - 1:
                    winners.append((initial, tuple(steps)))

    while True:
        for rem, initial, opened, homes in roots:
            if fits(rem, opened, min(limit, best[-1])):
                visit(rem, opened, 0)
        if best[-1] <= limit:
            if not with_g3:
                assert best[0] <= min(best[1:3]) <= max(best[1:3]) <= best[3] <= best[4]
            return best, ties, hits, winners
        previous = limit
        limit = limit + 1 if best[-1] == inf else best[-1]
