"""Fixed-plan stacking penalties. A stage is observed just after its clearing move."""

from functools import cached_property
from math import inf

from jdepth import direct_depth
from jnext import Plan, plan_search
from jnext3 import applicable, dig_penalty, through_push


FREE, NOWHERE = -2, -1


class Stacking:
    def __init__(self, plan, depth):
        self.plan = plan
        self.n = n = plan.n
        self.last = len(plan.steps)
        self.depth = (0, *depth)
        self.rank = [-1] * (n + 1)
        self.home = [0] * (n + 1)
        for c, i in plan.initial.items():
            self.home[i] = c
        for k, step in enumerate(plan.steps):
            self.rank[step.lane] = k
            self.home[step.lane] = step.home

        self.color_bits = [0] * (n + 1)
        for i, lane in enumerate(plan.lanes):
            for p, c in enumerate(lane):
                self.color_bits[c] |= 1 << (i * n + p)
        self.temp_at = {}
        self.balls = []
        self.start = []
        self.end = []
        self.mandatory = []
        self.direct = []
        self.beta = []
        self.choices = []
        for k, step in enumerate(plan.steps):
            i = step.lane
            lane = plan.lanes[i]
            retained = len(lane) - len(plan.out[k])
            below = [0] * (n + 1)
            direct = []
            for p, c in enumerate(lane):
                ball = i * n + p
                bit = 1 << ball
                if step.opened & (1 << c):
                    assert p >= retained
                    direct.append(ball)
                    below[c] |= bit
                    continue
                t = len(self.balls)
                self.temp_at[ball] = t
                self.balls.append(ball)
                # A kept prefix has no G3 interval. Only actual displacement
                # in this assignment activates one of its original balls.
                self.start.append(k if p >= retained else self.last)
                end = plan.open_at.get(c, k)
                self.end.append(end)
                if p >= retained:
                    self.mandatory.append(t)
                self.beta.append(tuple(below))
                self.choices.append(tuple(z for z, j in enumerate(self.rank)
                                          if not k <= j <= end))
            self.direct.append(direct)
        self.mandatory.sort(key=lambda t: (len(self.choices[t]), -(self.balls[t] % n)))

    def intervals(self, dest):
        # Bottom-up in each original lane: an upper original arrives first on
        # the destination and cannot leave before the lower original leaves.
        ends = self.end.copy()
        below = {}
        for t, z in enumerate(dest):
            if z >= 0:
                pair = (self.balls[t] // self.n, z)
                ends[t] = below[pair] = max(ends[t], below.get(pair, -1))
        return ends

    @cached_property
    def depth_targets(self):
        """For each lowest direct ball, permissive sets of supplies by its first-move deadline."""
        n = self.n
        anchors = [0] * (self.last + 1)
        for k in reversed(range(self.last)):
            step = self.plan.steps[k]
            # F: its original bottom moves at tau_k. K: at least its bottom
            # never moves, so the second original cannot move before tau_k.
            prefix = 3 if step.keep else 1
            anchors[k] = anchors[k + 1] | (prefix << (n * step.lane))
        targets = []
        for k, direct in enumerate(self.direct):
            if not direct:
                continue
            y = direct[0]
            i, p = divmod(y, n)
            need = n - p - 1  # p is zero-based, the depth lemma uses the actual original height
            if need == 0:
                continue
            c = self.plan.lanes[i][p]
            own_home = self.home.index(c)
            home_bits = ((1 << n) - 1) << (n * own_home)
            same_prefix = ((2 << p) - 1) << (n * i)
            other = self.color_bits[c] & ~same_prefix
            possible = [other & ~(a & ~home_bits) for a in anchors[:k + 1]]
            targets.append((y, k, need, possible))
        return targets

    def timed_depth(self, placed, starts, ends, blocked, forced):
        delayed = [0] * self.last
        for t, _ in placed:
            if starts[t] <= ends[t]:
                # R1 can keep this supplier outside its own home through tau_e.
                for mu in range(ends[t] + 1):
                    delayed[mu] |= 1 << self.balls[t]
        charged = 0
        for y, k, need, possible in self.depth_targets:
            deadline = min(k, blocked.get(y, k), forced.get(y, k))
            if (possible[deadline] & ~delayed[deadline]).bit_count() < need:
                charged |= 1 << y
        return charged

    def assess(self, dest, version, paid, early):
        """Close the current choices under all enabled rules; None means infeasible."""
        n, plan = self.n, self.plan
        starts = self.start.copy()
        ends = self.intervals(dest)
        placed = [(t, z) for t, z in enumerate(dest) if z >= 0]
        charged = paid
        forced = {}
        while True:
            load = [[0] * self.last for _ in self.rank]
            for t, z in placed:
                s, e = starts[t], ends[t]
                if s <= self.rank[z] <= e:
                    return None
                for mu in range(s, e + 1):
                    load[z][mu] += 1
            updated = starts.copy()
            peaks = list(self.depth)
            blocked = {}

            def force(z, first, deadline):
                nonlocal charged
                for p in range(first, len(plan.lanes[z])):
                    ball = z * n + p
                    other = self.temp_at.get(ball)
                    if other is not None:
                        updated[other] = min(updated[other], deadline)
                    else:
                        if version == 'r4':
                            forced[ball] = min(deadline, forced.get(ball, deadline))
                        if not plan.steps[deadline].opened & (1 << plan.lanes[z][p]):
                            charged |= 1 << ball

            for t, z in placed:
                s, e, j = starts[t], ends[t], self.rank[z]
                if s > e:  # a conditional ball whose displacement is not derived yet
                    continue
                if j < s and self.home[z]:
                    c = self.home[z]
                    charged |= self.beta[t][c]
                    for mu in range(s, e + 1):
                        peaks[c] = max(peaks[c], load[z][mu] - plan.free[c][mu])
                    if version != 'r135':
                        for j2 in range(s + 1, e + 1):
                            for y in self.direct[j2]:
                                if self.color_bits[c] & (1 << y):
                                    blocked[y] = min(s, blocked.get(y, s))
                    continue
                peak = max(load[z][s:e + 1])
                if peak > n:
                    return None
                if j <= e:  # previously cleared or initially empty buffer
                    continue
                # The unmoved prefix under x was already short enough when
                # x arrived, even when this peak occurs much later.
                force(z, n - peak, s)
            for y, deadline in blocked.items():
                if early & (1 << y):
                    force(y // n, y % n + 1, deadline)
            if updated == starts:
                break
            starts = updated
        if version == 'r4':
            charged |= self.timed_depth(placed, starts, ends, blocked, forced)
        active = [t for t, s in enumerate(starts) if s < self.last]
        cost = sum(dest[t] == NOWHERE for t in active)
        cost += sum(max(peak, (charged & bits).bit_count())
                    for peak, bits in zip(peaks, self.color_bits))
        pending = None
        for y, deadline in blocked.items():
            if (charged | early) & (1 << y):
                continue
            # If moving all upper balls early would add no constraint, this
            # escape is free. No upper direct is its lane's R4 target (y is lower).
            z, p = divmod(y, n)
            for h in range(p + 1, len(plan.lanes[z])):
                ball = z * n + h
                t = self.temp_at.get(ball)
                if t is not None:
                    matters = starts[t] > deadline
                else:
                    matters = (not plan.steps[deadline].opened & (1 << plan.lanes[z][h])
                               and not charged & (1 << ball))
                if matters:
                    pending = y
                    break
            if pending is not None:
                break
        return cost, starts, ends, charged, peaks, pending

    def minimum(self, version='r135', floor=0, *, witness=False, ceiling=inf):
        """Return the minimum clipped to [floor, ceiling], or an exact minimizing witness."""
        dest = [FREE] * len(self.balls)
        best = inf
        best_witness = None
        base = sum(self.depth)
        if version == 'r4':
            static = self.timed_depth([], (), (), {}, {})
            base = sum(max(h, (bits & static).bit_count())
                       for h, bits in zip(self.depth, self.color_bits))
        lower = base if witness else max(floor, base)

        def search(paid, early):
            nonlocal best, best_witness
            result = self.assess(dest, version, paid, early)
            if result is None:
                return
            cost, starts, ends, charged, peaks, pending = result
            if cost >= best:
                return
            t = next((t for t in self.mandatory if dest[t] == FREE), None)
            if t is None:
                t = next((t for t, s in enumerate(starts) if s < self.last and dest[t] == FREE), None)
            if t is None:
                if pending is not None:
                    bit = 1 << pending
                    search(paid, early | bit)
                    if best > lower:
                        search(paid | bit, early)
                    return
                best = cost
                if witness:
                    best_witness = (tuple(dest), starts, ends, charged, peaks, paid, early)
                return
            for z in (*self.choices[t], NOWHERE):
                dest[t] = z
                search(paid, early)
                dest[t] = FREE
                if best <= lower:
                    break

        if not witness:
            best = min(ceiling, len(self.mandatory) + base)  # all original temps nowhere
        if witness or best > lower:
            search(0, 0)
        return (best, best_witness) if witness else max(best, floor)


def penalty(plan, depth, version, floor=0):
    if version == 'g3':
        return through_push(plan, floor, depth=depth)
    if version not in ('r135', 'r2', 'r4'):
        raise ValueError(version)
    floor = max(floor, sum(depth))
    if version != 'r4' and sum(map(len, plan.temps)) + sum(depth) <= floor:
        return floor
    return Stacking(plan, depth).minimum(version, floor)


def board_bound(lanes, version, j_hint=0):
    """Find the first attainable budget; no distance or earlier board bound is an input."""
    if version not in ('g3', 'r135', 'r2', 'r4'):
        raise ValueError(version)
    roots, floor, options, fits = plan_search(lanes)
    roots = [(rem, homes, sum(1 << c for c in homes)) for rem, homes, _ in roots]
    budget = min(floor(rem, opened) for rem, _, opened in roots)
    if j_hint > budget and not any(fits(rem, opened, j_hint - 1) for rem, _, opened in roots):
        budget = j_hint
    steps = []

    def attainable(rem, opened, left):
        if rem:
            for step, rest, after, price in options(rem, opened):
                if fits(rest, after, left - price):
                    steps.append(step)
                    ok = attainable(rest, after, left - price)
                    steps.pop()
                    if ok:
                        return True
            return False
        _, depth = direct_depth(lanes, initial, steps)
        if sum(depth) > left:
            return False
        plan = Plan(lanes, initial, steps)
        if plan.stay() > left or dig_penalty(plan, dig_homes) > left:
            return False
        if version == 'g3':
            return through_push(plan, left, depth=depth) == left
        if version != 'r4' and sum(map(len, plan.temps)) + sum(depth) <= left:
            return True
        return Stacking(plan, depth).minimum(version, left, ceiling=left + 1) == left

    while True:
        for rem, initial, opened in roots:
            if fits(rem, opened, budget):
                dig_homes = applicable(lanes, initial)
                if attainable(rem, opened, budget):
                    return budget
        budget += 1
