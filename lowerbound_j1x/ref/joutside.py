"""First-move height test only for a full clearing with one possible two-move destination."""

import argparse
from pathlib import Path

from jdepth import bottom_run, direct_depth
from jnext import Plan, scan


def forced_cases(plan):
    """Yield (k, destination, upper bound on supporters paying only their J cost)."""
    cleared = [-1] * (plan.n + 1)
    color = [0] * (plan.n + 1)
    for c, i in plan.initial.items():
        color[i] = c
    for k, step in enumerate(plan.steps):
        cleared[step.lane] = k
        color[step.lane] = step.home

    for k, step in enumerate(plan.steps):
        c = plan.lanes[step.lane][0]
        if step.keep or step.opened & (1 << c) or c not in plan.open_at:
            continue
        end = plan.open_at[c]
        choices = [i for i, j in enumerate(cleared) if j < k or j > end]
        if len(choices) != 1:
            continue
        dest, = choices
        j = cleared[dest]
        # Count ALL originals of dest, including ones that may already have left.
        # For every other lane allow any ball that could arrive on a final move
        # or make dest its temporary stop, even if many of these cannot coexist.
        upper = len(plan.lanes[dest])
        for source, other in enumerate(plan.steps):
            if other.lane == dest:
                continue
            lane = plan.lanes[other.lane]
            r = bottom_run(lane) if other.keep else 0
            for p, y in enumerate(lane[r:], r + 1):
                if source == k and p == 1:
                    continue  # b itself
                if source > k and p <= 1 + int(other.keep):
                    continue  # the bottom (two bottom balls for a keep) is still locked
                if j < k and color[dest] == y:
                    upper += 1  # a possible final arrival in an already open home
                elif not other.opened & (1 << y):
                    # A two-move y can only be visiting on its first stop here.
                    if j < k and source > j:
                        upper += 1
                    elif j > end and (y not in plan.open_at or plan.open_at[y] < j):
                        upper += 1
        yield k, dest, upper


def outside_scores(lanes, initial, steps):
    jp, by_color = direct_depth(lanes, initial, steps)
    plan = Plan(lanes, initial, steps)
    charge = max(sum(by_color), plan.stay())
    enhanced = charge
    if charge == 0:
        enhanced = int(any(upper < plan.n - 1 for _, _, upper in forced_cases(plan)))
    return jp, jp + charge, jp + enhanced


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('n', type=int, choices=(4, 5))
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--sample', type=int, help='sample without replacement')
    parser.add_argument('--seed', type=int, default=20261127)
    args = parser.parse_args()
    scan(args.n, args.output, outside_scores, ('j', 'stay', 'outside'), args.sample, args.seed)
