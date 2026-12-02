"""Joint interval assignment for all temporary balls, with zero future-lane displacement."""

import argparse
from pathlib import Path

from jdepth import direct_depth
from jnext import Plan, scan


def through_penalty(plan):
    """Minimize unassigned balls plus the peak overflow of each open home.

    A physical lane cleared at j may be used before j only when the complete
    interval ends before j, or after j if it is already a home or a buffer.
    Future lanes and buffers have N hard places. In a home, raising its capacity
    by one costs one, shared over all stages at which that extra place is used.
    """
    n = plan.n
    stages = len(plan.steps)
    cleared = [-1] * (n + 1)
    color = [0] * (n + 1)
    for c, i in plan.initial.items():
        color[i] = c
    for k, step in enumerate(plan.steps):
        cleared[step.lane] = k
        color[step.lane] = step.home

    # Order the most constrained intervals first. Within equal [k,m] all
    # balls have identical destinations and costs when displacement is zero.
    jobs = []
    for k, pos in enumerate(plan.temps):
        for p in pos:
            end = plan.end(k, p)
            choices = []
            free_choices = 0
            for i, j in enumerate(cleared):
                if k <= j <= end:
                    continue
                home = color[i] if j < k else 0
                choices.append((i, home))
                if not home or plan.free[home][end] >= 1:
                    free_choices += 1
            jobs.append((free_choices, len(choices), k - end, k, end, choices))
    jobs.sort()
    used = [[0] * stages for _ in cleared]
    peak = [0] * len(cleared)
    best = len(jobs)  # every ball may be sent nowhere
    nowhere = n + 1

    def place(index, minimum_dest, cost):
        nonlocal best
        if cost >= best:
            return
        if index == len(jobs):
            best = cost
            return
        _, _, _, k, end, choices = jobs[index]
        same_next = index + 1 < len(jobs) and jobs[index + 1][3:5] == (k, end)
        times = range(k, end + 1)
        options = []
        for i, home in choices:
            if i < minimum_dest:
                continue
            if home:
                deficit = max(used[i][mu] + 1 - plan.free[home][mu] for mu in times)
                extra = max(0, deficit - peak[i])
            else:
                if any(used[i][mu] == n for mu in times):
                    continue
                extra = 0
            options.append((extra, i))
        for extra, i in sorted(options):
            if cost + extra >= best:
                break
            for mu in times:
                used[i][mu] += 1
            peak[i] += extra
            place(index + 1, i if same_next else 0, cost + extra)
            peak[i] -= extra
            for mu in times:
                used[i][mu] -= 1
        place(index + 1, nowhere if same_next else 0, cost + 1)

    place(0, 0, 0)
    return best


def through_scores(lanes, initial, steps):
    jp, by_color = direct_depth(lanes, initial, steps)
    plan = Plan(lanes, initial, steps)
    h = sum(by_color)
    m1, g = plan.stay(), through_penalty(plan)
    return jp, jp + max(m1, h), jp + max(g, h), jp + max(m1, g, h)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('n', type=int, choices=(4, 5))
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--sample', type=int, help='sample without replacement')
    parser.add_argument('--seed', type=int, default=20261127)
    args = parser.parse_args()
    scan(args.n, args.output, through_scores, ('j', 'stay', 'through', 'combined'), args.sample, args.seed)
