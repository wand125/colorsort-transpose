//! Minimum over plans of J plus the strongest enabled penalty on that plan.
use super::*;
use std::cell::Cell;
use std::io::{self, BufRead};
use std::sync::{Mutex, OnceLock};
mod global;
pub(super) use global::{mode as global_mode, OrderRules};
use global::{DigHomes, GlobalBounds, PlanPath};

pub(super) fn enabled() -> bool {
    static FLAG: OnceLock<bool> = OnceLock::new();
    *FLAG.get_or_init(|| std::env::var("COLORLB_J1X").is_ok_and(|v| v == "1"))
}

pub(super) fn depth_enabled() -> bool {
    static FLAG: OnceLock<bool> = OnceLock::new();
    *FLAG.get_or_init(|| enabled() && std::env::var("COLORLB_J1X_DEPTH").is_ok_and(|v| v == "1"))
}

pub(super) fn stay_enabled() -> bool {
    static FLAG: OnceLock<bool> = OnceLock::new();
    *FLAG.get_or_init(|| enabled() && std::env::var("COLORLB_J1X_STAY").is_ok_and(|v| v == "1"))
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Traversal {
    Ascending,
    Descending,
    OneWalk,
    // Try the two largest p first (fewest J plans), then ascend skipping them.
    Mixed,
}

struct Speed {
    traversal: Traversal,
    greedy: bool,
    delta: Option<u32>,
}

fn speed() -> &'static Speed {
    static OPTIONS: OnceLock<Speed> = OnceLock::new();
    OPTIONS.get_or_init(|| {
        let flag = |name| std::env::var(name).is_ok_and(|v| v == "1");
        let traversal = if flag("COLORLB_J1X_ONEWALK") {
            Traversal::OneWalk
        } else if std::env::var("COLORLB_J1X_PORDER").is_ok_and(|v| v == "desc") {
            Traversal::Descending
        } else if std::env::var("COLORLB_J1X_PORDER").is_ok_and(|v| v == "mixed") {
            Traversal::Mixed
        } else {
            Traversal::Ascending
        };
        Speed {
            traversal,
            greedy: flag("COLORLB_J1X_GREEDY"),
            delta: std::env::var("COLORLB_J1X_DELTA").ok().map(|v| {
                v.parse()
                    .expect("COLORLB_J1X_DELTA must be a nonnegative integer")
            }),
        }
    })
}

pub(super) fn delta() -> Option<u32> {
    speed().delta
}

pub(super) fn kmax() -> usize {
    static K: OnceLock<usize> = OnceLock::new();
    *K.get_or_init(|| {
        std::env::var("COLORLB_J1X_K").map_or(3, |s| {
            s.parse::<usize>()
                .expect("COLORLB_J1X_K must be a nonnegative integer")
        })
    })
}

pub(super) fn node_limit() -> u64 {
    static CAP: OnceLock<u64> = OnceLock::new();
    *CAP.get_or_init(|| {
        std::env::var("COLORLB_J1X_NODES").map_or_else(
            |_| j1_cap(),
            |s| {
                s.parse::<u64>()
                    .expect("COLORLB_J1X_NODES must be a nonnegative integer")
            },
        )
    })
}

struct Unlimited;
impl SearchBudget for Unlimited {
    fn tick(&self) -> bool {
        false
    }
    fn exhausted(&self) -> bool {
        false
    }
}

struct Limited {
    count: Cell<u64>,
    limit: u64,
}
impl SearchBudget for Limited {
    fn limited(&self) -> bool {
        true
    }
    fn tick(&self) -> bool {
        self.count.set(self.count.get().saturating_add(1));
        self.exhausted()
    }
    fn exhausted(&self) -> bool {
        self.count.get() > self.limit
    }
}

pub(super) fn memo_exhausted() -> bool {
    static FLAG: OnceLock<bool> = OnceLock::new();
    *FLAG.get_or_init(|| std::env::var("COLORLB_J1X_MEMO_EXHAUSTED").is_ok_and(|v| v == "1"))
}

// A cutoff permits only this whole-board threshold query to pass the filter.
// The J suffix bounds in J1Memo deliberately never see these entries.
#[derive(Default)]
struct ExhaustedMemo(Mutex<HashSet<(usize, State, u32)>>);

impl ExhaustedMemo {
    fn check(
        &self,
        s: &State,
        n: usize,
        thr: u32,
        meter: &Limited,
        search: impl FnOnce(&Limited) -> bool,
    ) -> bool {
        let key = (n, *s, thr);
        if self.0.lock().unwrap().contains(&key) {
            return true;
        }
        let pass = search(meter);
        if meter.exhausted() {
            let mut entries = self.0.lock().unwrap();
            if entries.len() >= J1_SHARED_LIMIT {
                entries.clear();
            }
            entries.insert(key);
            return true;
        }
        pass
    }
}

fn limited_filter(
    s: &State,
    n: usize,
    thr: u32,
    limit: u64,
    search: impl FnOnce(&Limited) -> bool,
) -> bool {
    let meter = Limited { count: Cell::new(0), limit };
    if memo_exhausted() {
        static MEMO: OnceLock<ExhaustedMemo> = OnceLock::new();
        MEMO.get_or_init(ExhaustedMemo::default).check(s, n, thr, &meter, search)
    } else {
        search(&meter)
    }
}

#[derive(Clone, Copy, Default)]
struct Rooms {
    // Capacity after reserving earlier direct balls q. Indexed by colour.
    free: [i16; MAXL],
    buffer: usize,
}
impl Rooms {
    fn initial(h: &J1Homes) -> Self {
        let mut rooms = Self {
            buffer: h.buffer,
            ..Self::default()
        };
        for &(c, cap) in &h.slots {
            rooms.free[c as usize] = cap as i16;
        }
        rooms
    }
    fn reserve(&mut self, lane: &J1Lane, mut open: u32) {
        // A retained bottom run has a closed colour, so counts[c] is exactly
        // the number moved for every c in the pre-action open set.
        while open != 0 {
            let c = open.trailing_zeros() as usize;
            self.free[c] -= i16::from(lane.counts[c]);
            open &= open - 1;
        }
    }
    fn opened(mut self, bit: u32, capacity: usize, n: usize) -> Self {
        if bit == 0 {
            self.buffer += n;
        } else {
            self.free[bit.trailing_zeros() as usize] = capacity as i16;
        }
        self
    }
}

#[derive(Clone, Copy)]
struct Step {
    lane: usize,
    open: u32, // before this lane is cleared
}

struct StayWindows {
    source_mask: usize, // cleared lanes just after the source step k
    // (temporary balls still present, cleared lanes just after their endpoint)
    ends: [(usize, usize); MAXL],
    len: usize,
}

impl StayWindows {
    const EMPTY: Self = Self {
        source_mask: 0,
        ends: [(0, 0); MAXL],
        len: 0,
    };

    fn new(p: &Penalty, later: &[Step], mut mask: usize, mut open: u32, full: usize) -> Self {
        let mut windows = Self::EMPTY;
        let mut active = 0;
        if mask != full {
            // For a prefix witness, unresolved colours might stay to the end.
            // Reserve all remaining direct balls there. If this fails the
            // planner can extend the prefix and evaluate the actual openings.
            active = ((1 << p.temps.len) - 1) ^ p.eligible(open);
            if active != 0 {
                windows.push(active, full);
            }
        }
        for step in later.iter().rev() {
            let bit = open & !step.open;
            if bit != 0 {
                let ending = p.temps.positions[bit.trailing_zeros() as usize];
                if ending != 0 {
                    active |= ending;
                    windows.push(active, mask);
                }
            }
            open = step.open;
            mask ^= 1 << step.lane;
        }
        // The existing source charge counts every temp at k, including those
        // whose home never opens. They have no later endpoint on a full plan.
        windows.source_mask = mask;
        windows
    }

    fn push(&mut self, active: usize, mask: usize) {
        self.ends[self.len] = (active, mask);
        self.len += 1;
    }

    fn for_home<'a>(
        &'a self,
        problem: &'a J1Problem,
        c: usize,
        source_free: i16,
    ) -> impl Iterator<Item = (usize, i16)> + 'a {
        // c was open at k, so every remaining c goes directly to this home.
        let final_free = source_free - i16::from(problem.remaining[self.source_mask].0[c]);
        debug_assert!(final_free >= 0);
        self.ends[..self.len]
            .iter()
            .filter_map(move |&(active, mask)| {
                let free = final_free + i16::from(problem.remaining[mask].0[c]);
                (active.count_ones() as i16 > free).then_some((active, free))
            })
    }
}

// At the opening of a home, precisely the balls of that colour in the
// uncleared lanes will be direct. A retained bottom run is already excluded.
struct DepthTable {
    lanes_at_height: [[usize; MAXL]; MAXL], // [colour][original height - 1]
    possible: u32,
    max_sum: u32,
}

impl DepthTable {
    const EMPTY: Self = Self {
        lanes_at_height: [[0; MAXL]; MAXL],
        possible: 0,
        max_sum: 0,
    };

    fn new(problem: &J1Problem) -> Self {
        let mut table = Self::EMPTY;
        for (i, lane) in problem.lanes.iter().enumerate() {
            for h in 0..height(lane.lane) {
                let c = (ball(lane.lane, h) - 1) as usize;
                table.lanes_at_height[c][h] |= 1 << i;
            }
        }
        for c in 0..problem.n {
            let score = table.score(problem.full, c, problem.n);
            if score > 0 {
                table.possible |= 1 << c;
                table.max_sum += score;
            }
        }
        table
    }

    fn configured(problem: &J1Problem) -> Option<Self> {
        (depth_enabled() || global_mode().g3).then(|| Self::new(problem))
    }

    fn score(&self, remaining: usize, c: usize, capacity: usize) -> u32 {
        let mut count = 0;
        let mut best = 0;
        // capacity = N - r_c. At height h, count is D_c(h).
        for (i, &lanes) in self.lanes_at_height[c][..capacity.saturating_sub(1)]
            .iter()
            .enumerate()
        {
            count += (lanes & remaining).count_ones();
            best = best.max(count.saturating_sub(i as u32 + 1));
        }
        best
    }

    fn opening(&self, remaining: usize, bit: u32, capacity: usize) -> u32 {
        if self.possible & bit == 0 || remaining.count_ones() <= 1 {
            return 0;
        }
        self.score(remaining, bit.trailing_zeros() as usize, capacity)
    }

    // Any future opening sees a subset of these lanes and at most n free
    // slots. This upper bound permits the pure-J suffix witness to be reused.
    fn suffix_fits(&self, remaining: usize, open: u32, n: usize, mut allowance: u32) -> bool {
        if remaining.count_ones() <= 1 {
            return true;
        }
        let mut colors = self.possible & !open;
        while colors != 0 {
            let score = self.score(remaining, colors.trailing_zeros() as usize, n);
            let Some(left) = allowance.checked_sub(score) else {
                return false;
            };
            allowance = left;
            colors &= colors - 1;
        }
        true
    }
}

struct Penalty {
    temps: J1Temps,
    open: u32,
    rooms: Rooms, // free = cap - q - all direct balls from this source
    zero_slots: [usize; MAXL],
    overflow: u32,
}
impl Penalty {
    fn new(lane: &J1Lane, keep: bool, open: u32, rooms: Rooms) -> Self {
        let temps = J1Temps::new(lane, open, keep);
        let mut zero_slots = [rooms.buffer; MAXL];
        let mut overflow = 0;
        let mut colors = open;
        while colors != 0 {
            let c = colors.trailing_zeros() as usize;
            colors &= colors - 1;
            let free = rooms.free[c];
            overflow += (-free).max(0) as u32;
            for (i, slots) in zero_slots[..temps.len].iter_mut().enumerate() {
                if temps.below[i][c] == 0 {
                    *slots += free.max(0) as usize;
                }
            }
        }
        Self {
            temps,
            open,
            rooms,
            zero_slots,
            overflow,
        }
    }

    fn eligible(&self, mut colors: u32) -> usize {
        let mut bits = 0;
        colors &= !self.open;
        while colors != 0 {
            bits |= self.temps.positions[colors.trailing_zeros() as usize];
            colors &= colors - 1;
        }
        bits
    }

    // Open sets only grow. Moving the highest eligible temp into a free slot
    // leaves a lower one eligible at all later lanes and no dearer at a home.
    // Therefore taking the largest zero-cost prefix at each future lane is exact
    // at penalty zero. For positive budgets it is still a feasible witness.
    fn fits_zero(&self, problem: &J1Problem, later: &[Step], slots: &[usize; MAXL]) -> bool {
        if self.overflow > 0 {
            return false;
        }
        let mut rest = (1 << self.temps.len) - 1;
        for step in later {
            if j1_fits_zero(rest, slots) {
                return true;
            }
            let lane = problem.lanes[step.lane].lane;
            let height = height(lane);
            let new = step.open & !self.open;
            let mut eligible = rest & self.eligible(new);
            for _ in height..problem.n {
                if eligible == 0 {
                    break;
                }
                let bit = eligible & eligible.wrapping_neg();
                rest ^= bit;
                eligible ^= bit;
            }
            for p in (0..height).rev() {
                if eligible == 0 || new & (1 << (ball(lane, p) - 1)) != 0 {
                    break;
                }
                let bit = eligible & eligible.wrapping_neg();
                rest ^= bit;
                eligible ^= bit;
            }
        }
        j1_fits_zero(rest, slots)
    }

    // dp[r] is the least cost of placing the subset r using destinations seen
    // so far. Each destination takes a disjoint subset; beta is determined by
    // its highest bit-position in top-to-bottom order (the least set bit).
    fn fits(
        &self,
        problem: &J1Problem,
        later: &[Step],
        allowed: u32,
        meter: &impl SearchBudget,
    ) -> bool {
        if self.fits_zero(problem, later, &self.zero_slots) {
            return true;
        }
        if allowed == 0 || self.overflow > allowed {
            return false;
        }
        self.fits_dp::<false>(problem, later, allowed, meter, &StayWindows::EMPTY)
    }

    fn fits_stay(
        &self,
        problem: &J1Problem,
        later: &[Step],
        mask: usize,
        open: u32,
        allowed: u32,
        meter: &impl SearchBudget,
    ) -> bool {
        if self.temps.len.saturating_sub(self.rooms.buffer) as u32 <= allowed {
            return true;
        }
        if self.open == 0 {
            return self.fits(problem, later, allowed, meter);
        }
        let windows = StayWindows::new(self, later, mask, open, problem.full);
        if windows.len == 0 {
            return self.fits(problem, later, allowed, meter);
        }
        // With this many slots, any choice of temps fits all the time windows.
        // A failed greedy placement can still fit with a different assignment.
        let mut slots = self.zero_slots;
        let mut colors = self.open;
        let mut tightened = false;
        while colors != 0 {
            let c = colors.trailing_zeros() as usize;
            colors &= colors - 1;
            let free = self.rooms.free[c];
            let safe = windows
                .for_home(problem, c, free)
                .fold(free, |v, (_, f)| v.min(f));
            if safe < free {
                tightened = true;
                for (i, slots) in slots[..self.temps.len].iter_mut().enumerate() {
                    if self.temps.below[i][c] == 0 {
                        *slots -= (free - safe) as usize;
                    }
                }
            }
        }
        if !tightened {
            return self.fits(problem, later, allowed, meter);
        }
        if self.fits_zero(problem, later, &slots) {
            return true;
        }
        if allowed == 0 && !self.fits_zero(problem, later, &self.zero_slots) {
            return false;
        }
        self.fits_dp::<true>(problem, later, allowed, meter, &windows)
    }

    fn fits_dp<const STAY: bool>(
        &self,
        problem: &J1Problem,
        later: &[Step],
        allowed: u32,
        meter: &impl SearchBudget,
        windows: &StayWindows,
    ) -> bool {
        let full = (1usize << self.temps.len) - 1;
        let mut dp: Vec<u32> = (0..=full)
            .map(|r| {
                self.overflow + (r.count_ones() as usize).saturating_sub(self.rooms.buffer) as u32
            })
            .collect();
        if dp[full] <= allowed {
            return true;
        }

        // In-place descending masks: dp[r ^ sub] still belongs to the previous
        // destination. Empty assignment costs zero after charging base overflow.
        let mut add = |eligible: usize, cost: &dyn Fn(usize) -> u32| -> bool {
            for r in (1..=full).rev() {
                if meter.tick() {
                    return true;
                }
                if dp[r] == self.overflow {
                    continue;
                }
                let avail = r & eligible;
                let mut sub = avail;
                while sub != 0 {
                    dp[r] = dp[r].min(dp[r ^ sub] + cost(sub));
                    if dp[r] == self.overflow {
                        break;
                    }
                    sub = (sub - 1) & avail;
                }
            }
            dp[full] <= allowed
        };

        let mut colors = self.open;
        while colors != 0 {
            let c = colors.trailing_zeros() as usize;
            colors &= colors - 1;
            let free = self.rooms.free[c];
            // beta + max(0,t+D-beta+q-cap) = max(beta,t-free).
            let source_cost = |sub: usize| {
                let beta = i16::from(self.temps.below[sub.trailing_zeros() as usize][c]);
                (beta.max(sub.count_ones() as i16 - free) - (-free).max(0)) as u32
            };
            if STAY {
                // max(beta, max_mu(T(mu) - free(mu))). The source cost
                // includes mu=k. Empty assignments always cost zero.
                let mut costs = Vec::with_capacity(full + 1);
                costs.push(0);
                costs.extend((1..=full).map(source_cost));
                for (active, at_end) in windows.for_home(problem, c, free) {
                    for (sub, cost) in costs.iter_mut().enumerate().skip(1) {
                        let t = (sub & active).count_ones();
                        *cost = (*cost).max(t.saturating_sub(at_end as u32));
                    }
                }
                if costs[full] <= allowed || add(full, &|sub| costs[sub]) {
                    return true;
                }
            } else if add(full, &source_cost) {
                return true;
            }
        }
        for step in later {
            let lane = problem.lanes[step.lane].lane;
            let h = height(lane);
            let new = step.open & !self.open;
            let mut displacement = [0; MAXL + 1];
            for t in (problem.n - h + 1)..=self.temps.len {
                let y = ball(lane, problem.n - t);
                displacement[t] = displacement[t - 1] + u32::from(new & (1 << (y - 1)) != 0);
            }
            // A temp still closed here costs one; assigning it to nowhere
            // costs one and can only reduce this lane's displacement.
            if add(self.eligible(new), &|sub| {
                displacement[sub.count_ones() as usize]
            }) {
                return true;
            }
        }
        false
    }
}

struct Planner<'a, M> {
    problem: &'a J1Problem,
    base: &'a mut J1Memo,
    meter: &'a M,
    k: usize,
    steps: Vec<Step>,
    penalties: Vec<Penalty>,
    depth: &'a DepthTable,
    global: &'a GlobalBounds,
}
impl<M: SearchBudget> Planner<'_, M> {
    // Find max(floor, V(mask, open)) using only pure-J bounds. A passing
    // go_with publishes its witnessed cost, often much smaller than the probe.
    fn least_suffix(&mut self, mask: usize, open: u32, floor: u32, budget: u32) -> Option<u32> {
        let p = self.problem;
        if mask == p.full {
            return Some(floor);
        }
        if !p.go_with(mask, open, budget, self.base, self.meter) {
            return None;
        }
        let key = p.suffix_key(mask, open);
        let (lo, hi) = self.base.bounds(key);
        let mut low = floor.max(lo);
        let mut high = budget.min(hi);
        while low < high {
            let mid = low + (high - low) / 2;
            if p.go_with(mask, open, mid, self.base, self.meter) {
                high = mid.min(self.base.bounds(key).1);
            } else {
                low = (mid + 1).max(self.base.bounds(key).0);
            }
        }
        Some(low)
    }

    // Both M and the sum H must fit the same allowance; J must fit thr-p.
    // depth_left is p minus the contributions of homes already opened.
    fn walk<const DEPTH: bool, const STAY: bool, const GLOBAL: bool, const ONE: bool>(
        &mut self,
        mask: usize,
        open: u32,
        budget: u32,
        rooms: Rooms,
        allowed: u32,
        depth_left: u32,
        digs: &DigHomes,
        mut path: PlanPath,
    ) -> bool {
        if self.meter.tick() {
            return true;
        }
        let problem = self.problem;
        // In a single walk, 'allowed' reserves precisely the H already paid.
        // budget = thr - prefix J - H. Spending the minimum suffix J leaves
        // the largest allowance of any completion, attained by a J witness.
        let (limit, h_left) = if ONE {
            let Some(suffix) = self.least_suffix(mask, open, 0, budget) else {
                return false;
            };
            let spare = budget - suffix;
            (allowed + spare, spare)
        } else {
            (allowed, depth_left)
        };
        if GLOBAL && path.pending != 0 && !digs.at_cutoff(problem, mask, &mut path, limit) {
            return false;
        }
        if !ONE && !problem.go_with(mask, open, budget, self.base, self.meter) {
            return false;
        }
        if self.meter.exhausted() {
            return true;
        }
        let complete = mask == problem.full;
        if complete
            || (self.penalties.len() == self.k
                && (!GLOBAL || (!self.global.through && path.pending == 0)))
        {
            // An assignment using only this prefix works for every completion.
            // If it fails on a partial plan, later lanes can still help.
            if (!GLOBAL || path.pending == 0)
                && (!ONE
                    || !GLOBAL
                    || digs.colors == 0
                    || digs.prefix_fits(problem, &self.steps, mask, open, path.keeps, limit))
                && (!DEPTH
                    || self
                        .depth
                        .suffix_fits(problem.full ^ mask, open, problem.n, h_left))
                && self.penalties.iter().enumerate().all(|(i, p)| {
                    let later = &self.steps[i + 1..];
                    if STAY {
                        p.fits_stay(problem, later, mask, open, limit, self.meter)
                    } else {
                        p.fits(problem, later, limit, self.meter)
                    }
                })
                && (!GLOBAL
                    || !self.global.through
                    || global::through_fits(
                        problem,
                        &self.steps,
                        open,
                        path.keeps,
                        limit,
                        self.global.g3.then_some((self.depth, limit - h_left)),
                        self.global.order,
                        self.meter,
                    ))
            {
                return true;
            }
            if complete {
                return false;
            }
        }

        for (i, l) in problem.distinct_lanes(mask) {
            let next = mask | 1 << i;
            let mut reserved = rooms;
            reserved.reserve(l, open);
            for keep in [true, false] {
                if keep && (!l.dirty || open & l.c0 != 0) {
                    continue;
                }
                let cost = l.costs[open as usize][keep as usize] as u32;
                let Some(left) = budget.checked_sub(cost) else {
                    continue;
                };
                let track = self.steps.len() < self.k;
                let closed = ((1 << problem.n) - 1) & !open;
                let mut openings = l.openings(keep, closed);
                // Delay penalty setup until there is a feasible J suffix.
                let Some(first) = openings
                    .find(|&bit| problem.go_with(next, open | bit, left, self.base, self.meter))
                else {
                    continue;
                };
                if self.meter.exhausted() {
                    return true;
                }
                if track {
                    self.penalties.push(Penalty::new(l, keep, open, reserved));
                }
                self.steps.push(Step { lane: i, open });
                let cap = if keep { problem.n - l.run } else { problem.n };
                for bit in std::iter::once(first).chain(openings) {
                    let extra = if DEPTH {
                        self.depth.opening(problem.full ^ next, bit, cap)
                    } else {
                        0
                    };
                    if let Some(rest) = h_left.checked_sub(extra) {
                        let child = if GLOBAL {
                            path.after(problem, i, next, bit, keep)
                        } else {
                            path
                        };
                        let (j_budget, reserved_h) = if ONE {
                            let Some(j_budget) = left.checked_sub(extra) else {
                                continue;
                            };
                            (j_budget, allowed + extra)
                        } else {
                            (left, allowed)
                        };
                        if self.walk::<DEPTH, STAY, GLOBAL, ONE>(
                            next,
                            open | bit,
                            j_budget,
                            reserved.opened(bit, cap, problem.n),
                            reserved_h,
                            rest,
                            digs,
                            child,
                        ) {
                            return true;
                        }
                    }
                    // The last opening can change an earlier temp's endpoint.
                    if !STAY
                        && (!GLOBAL || (!self.global.through && path.pending == 0))
                        && (!ONE || !GLOBAL || digs.colors == 0)
                        && next == problem.full
                    {
                        break;
                    }
                }
                self.steps.pop();
                if track {
                    self.penalties.pop();
                }
            }
        }
        false
    }

    fn accepts<const DEPTH: bool, const STAY: bool, const GLOBAL: bool>(
        &mut self,
        uni: &[usize],
        empties: usize,
        thr: u32,
    ) -> bool {
        let problem = self.problem;
        let meter = self.meter;
        // A finite node cap makes the traversal order observable on timeout.
        let traversal = if meter.limited() {
            Traversal::Ascending
        } else {
            speed().traversal
        };
        // All-nowhere costs at most N for one source, N² over the full plan:
        // the G3 term H counts only direct balls, disjoint from the temporaries.
        // Dig is at most 3 at cutoff zero; H is at most the all-lanes sum.
        let max_global = if GLOBAL && self.global.through {
            (problem.n * problem.n) as u32
        } else if GLOBAL {
            3
        } else {
            0
        };
        let max_p = (problem.n as u32)
            .max(if DEPTH { self.depth.max_sum } else { 0 })
            .max(max_global);
        let pass = problem.visit_homes::<true>(uni, empties, |mask, open, slots, sub, buffer| {
            if !problem.go_with(mask, open, thr, self.base, meter) {
                return meter.exhausted();
            }
            let homes = J1Homes::new(mask, open, slots, sub, buffer, problem.n);
            let digs = if GLOBAL {
                self.global.dig_homes(problem, mask, sub)
            } else {
                DigHomes::EMPTY
            };
            let initial = if DEPTH {
                homes
                    .slots
                    .iter()
                    .map(|&(c, cap)| self.depth.opening(problem.full ^ mask, 1 << c, cap))
                    .sum()
            } else {
                0
            };
            if matches!(traversal, Traversal::Descending | Traversal::OneWalk) {
                let Some(budget) = thr.checked_sub(initial) else {
                    return false;
                };
                if traversal == Traversal::OneWalk {
                    return self.walk::<DEPTH, STAY, GLOBAL, true>(
                        mask,
                        open,
                        budget,
                        Rooms::initial(&homes),
                        initial,
                        0,
                        &digs,
                        PlanPath::initial(digs.colors),
                    );
                }
                let Some(suffix) = self.least_suffix(mask, open, thr.saturating_sub(max_p), budget)
                else {
                    return false;
                };
                return (initial..=thr - suffix).rev().any(|p| {
                    self.walk::<DEPTH, STAY, GLOBAL, false>(
                        mask,
                        open,
                        thr - p,
                        Rooms::initial(&homes),
                        p,
                        p - initial,
                        &digs,
                        PlanPath::initial(digs.colors),
                    )
                });
            }
            let mut tried = [u32::MAX; 2];
            if traversal == Traversal::Mixed {
                let Some(budget) = thr.checked_sub(initial) else {
                    return false;
                };
                let Some(suffix) = self.least_suffix(mask, open, thr.saturating_sub(max_p), budget)
                else {
                    return false;
                };
                // Every feasible p satisfies p <= thr - suffix; the top has the fewest J plans.
                let top = thr - suffix;
                for (k, p) in [Some(top), top.checked_sub(1)].into_iter().enumerate() {
                    let Some(p) = p.filter(|&p| p >= initial) else {
                        continue;
                    };
                    tried[k] = p;
                    if self.walk::<DEPTH, STAY, GLOBAL, false>(
                        mask,
                        open,
                        thr - p,
                        Rooms::initial(&homes),
                        p,
                        p - initial,
                        &digs,
                        PlanPath::initial(digs.colors),
                    ) {
                        return true;
                    }
                }
            }
            for p in initial..=thr.min(max_p) {
                if p > 0 && !problem.go_with(mask, open, thr - p, self.base, meter) {
                    break;
                }
                if tried.contains(&p) {
                    continue;
                }
                let path = PlanPath::initial(digs.colors);
                if self.walk::<DEPTH, STAY, GLOBAL, false>(
                    mask,
                    open,
                    thr - p,
                    Rooms::initial(&homes),
                    p,
                    p - initial,
                    &digs,
                    path,
                ) {
                    return true;
                }
            }
            meter.exhausted()
        });
        pass || meter.exhausted()
    }

    fn dispatch<const GLOBAL: bool>(
        &mut self,
        uni: &[usize],
        empties: usize,
        thr: u32,
        depth: bool,
        stay: bool,
    ) -> bool {
        match (depth, stay) {
            (false, false) => self.accepts::<false, false, GLOBAL>(uni, empties, thr),
            (true, false) => self.accepts::<true, false, GLOBAL>(uni, empties, thr),
            (false, true) => self.accepts::<false, true, GLOBAL>(uni, empties, thr),
            (true, true) => self.accepts::<true, true, GLOBAL>(uni, empties, thr),
        }
    }
}

fn decide_with(
    problem: &J1Problem,
    uni: &[usize],
    empties: usize,
    thr: u32,
    k: usize,
    base: &mut J1Memo,
    meter: &impl SearchBudget,
    depth: Option<&DepthTable>,
    stay: bool,
    global: Option<&GlobalBounds>,
) -> bool {
    let mut search = Planner {
        problem,
        base,
        meter,
        k: k.min(problem.lanes.len()),
        steps: Vec::with_capacity(problem.n + 1),
        penalties: Vec::with_capacity(k.min(problem.lanes.len())),
        depth: depth.unwrap_or(&DepthTable::EMPTY),
        global: global.unwrap_or(&GlobalBounds::OFF),
    };
    if global.is_some() {
        search.dispatch::<true>(uni, empties, thr, depth.is_some(), stay)
    } else {
        search.dispatch::<false>(uni, empties, thr, depth.is_some(), stay)
    }
}

fn configured_plan(
    problem: &J1Problem,
    uni: &[usize],
    empties: usize,
    thr: u32,
    k: usize,
    base: &mut J1Memo,
    meter: &impl SearchBudget,
) -> bool {
    let depth = DepthTable::configured(problem);
    let global = GlobalBounds::new(problem, uni, empties, global_mode());
    decide_with(problem, uni, empties, thr, k, base, meter, depth.as_ref(),
                stay_enabled(), global.as_ref())
}

fn solve(s: &State, n: usize, thr: u32, k: usize, meter: &impl SearchBudget) -> bool {
    if thr >= (2 * n * (n + 1) + n) as u32 {
        return true;
    }
    let (problem, uni, empties) = J1Problem::from_state(s, n);
    J1BUF.with_borrow_mut(|(base, _)| {
        base.reset(problem.size);
        configured_plan(&problem, &uni, empties, thr, k, base, meter)
    })
}

pub(super) fn j1max_le(s: &State, n: usize, thr: u32) -> bool {
    let limit = node_limit();
    if limit == 0 {
        solve(s, n, thr, kmax(), &Unlimited)
    } else {
        limited_filter(s, n, thr, limit, |meter| solve(s, n, thr, kmax(), meter))
    }
}

// The proof filter can reuse the lane tables and the *same epoch* of pure-J
// suffix bounds from the preceding J1 decision. Limited or instrumented J1
// runs keep their original independent accounting.
pub(super) fn filter(s: &State, n: usize, thr: u32) -> (bool, bool) {
    if j1_cap() != 0 || j1_stat() || thr >= (2 * n * (n + 1) + n) as u32 {
        let j1 = j1_le(s, n, thr);
        if j1 && delta_witness(s, n, thr) {
            return (true, true);
        }
        return (j1, j1 && j1max_le(s, n, thr));
    }
    let (problem, uni, empties) = J1Problem::from_state(s, n);
    J1BUF.with_borrow_mut(|(base, subset)| {
        base.reset(problem.size);
        if !j1_stages(&problem, &uni, empties, thr, base, subset) {
            return (false, false);
        }
        let pass = after_j1(s, &problem, &uni, empties, thr, base, subset);
        (true, pass)
    })
}

fn delta_witness(s: &State, n: usize, thr: u32) -> bool {
    delta()
        .and_then(|d| thr.checked_sub(d))
        .is_some_and(|tight| j1_le(s, n, tight) && !J1Budget.exhausted())
}

fn after_j1(
    s: &State,
    problem: &J1Problem,
    uni: &[usize],
    empties: usize,
    thr: u32,
    base: &mut J1Memo,
    subset: &mut J1SubsetMemo,
) -> bool {
    if let Some(tight) = delta().and_then(|d| thr.checked_sub(d)) {
        // A J1 witness is also a J witness. Keep the pure-J memo in this epoch.
        if (tight == thr || j1_stages(problem, uni, empties, tight, base, subset))
            && !J1Budget.exhausted()
        {
            return true;
        }
    }
    let limit = node_limit();
    if limit == 0 {
        configured_plan(problem, uni, empties, thr, kmax(), base, &Unlimited)
    } else {
        limited_filter(s, problem.n, thr, limit, |meter| {
            configured_plan(problem, uni, empties, thr, kmax(), base, meter)
        })
    }
}

// Exact mode ignores both node budgets, and reuses V across successive thresholds.
pub(super) fn j1max_exact(s: &State, n: usize, k: usize) -> u32 {
    let (problem, uni, empties) = J1Problem::from_state(s, n);
    let depth = DepthTable::configured(&problem);
    let stay = stay_enabled();
    let global = GlobalBounds::new(&problem, &uni, empties, global_mode());
    J1BUF.with_borrow_mut(|(base, _)| {
        base.reset(problem.size);
        let mut value = jlb(s, n);
        while !decide_with(
            &problem,
            &uni,
            empties,
            value,
            k,
            base,
            &Unlimited,
            depth.as_ref(),
            stay,
            global.as_ref(),
        ) {
            value += 1;
        }
        value
    })
}

// Input: distance (or '-') / threshold, followed by bottom-to-top lanes.
pub(super) fn file(n: usize, path: &str, command: &str) -> io::Result<()> {
    assert!((1..MAXL).contains(&n));
    if command == "j1max-gap" {
        assert_eq!(j1_cap(), 0, "j1max-gap requires unlimited J1");
    }
    for (i, line) in io::BufReader::new(std::fs::File::open(path)?)
        .lines()
        .enumerate()
    {
        let line = line?;
        let mut words = line.split_whitespace();
        let Some(first) = words.next() else {
            continue;
        };
        let mut lanes: Vec<String> = words.filter(|s| *s != "/").map(str::to_owned).collect();
        let invalid = || {
            io::Error::new(
                io::ErrorKind::InvalidData,
                format!("invalid position on line {}", i + 1),
            )
        };
        if lanes.len() > n + 1 {
            return Err(invalid());
        }
        let mut counts = [0; MAXL];
        for lane in &lanes {
            if lane == "." {
                continue;
            }
            if lane.len() > n {
                return Err(invalid());
            }
            for c in lane.chars() {
                let c = c
                    .to_digit(16)
                    .filter(|&c| c > 0 && c <= n as u32)
                    .ok_or_else(invalid)?;
                counts[c as usize - 1] += 1;
            }
        }
        if counts[..n].iter().any(|&v| v != n) {
            return Err(invalid());
        }
        lanes.resize(n + 1, ".".to_owned());
        let s = parse_state(n, &lanes);
        if command == "j1max-bench" {
            let thr = first.parse().map_err(|_| invalid())?;
            // Measure both the extra proof-filter time after J1 and the public
            // stand-alone threshold call (which also prepares its lane tables).
            let (problem, uni, empties) = J1Problem::from_state(&s, n);
            let (pass, warm_ns) = J1BUF.with_borrow_mut(|(base, subset)| {
                base.reset(problem.size);
                J1CNT.with(|count| count.set(0));
                assert!(
                    j1_stages(&problem, &uni, empties, thr, base, subset) || J1Budget.exhausted(),
                    "sample must pass J1"
                );
                let start = std::time::Instant::now();
                let pass = after_j1(&s, &problem, &uni, empties, thr, base, subset);
                (pass, start.elapsed().as_nanos())
            });
            let start = std::time::Instant::now();
            let cold = delta_witness(&s, n, thr) || j1max_le(&s, n, thr);
            let cold_ns = start.elapsed().as_nanos();
            // With a capped J1, a warm or cold DELTA probe can independently
            // time out. Only compare decisions when both probes are exact.
            if node_limit() == 0 && (delta().is_none() || j1_cap() == 0) {
                assert_eq!(pass, cold);
            }
            println!("{thr} {} {warm_ns} {cold_ns}", u8::from(pass));
        } else if command == "j1max-gap" {
            println!("{} {}", j1_exact(&s, n), j1max_exact(&s, n, kmax()));
        } else {
            println!("{}", j1max_exact(&s, n, kmax()));
        }
    }
    Ok(())
}

#[cfg(test)]
#[path = "../../verification/all4.rs"]
mod exhaustive;

#[cfg(test)]
mod tests {
    use super::*;
    fn decide(
        p: &J1Problem,
        uni: &[usize],
        empties: usize,
        thr: u32,
        k: usize,
        base: &mut J1Memo,
        meter: &impl SearchBudget,
        depth: Option<&DepthTable>,
        stay: bool,
    ) -> bool {
        decide_with(p, uni, empties, thr, k, base, meter, depth, stay, None)
    }
    fn board(n: usize, text: &str) -> State {
        parse_state(
            n,
            &text
                .split_whitespace()
                .map(str::to_owned)
                .collect::<Vec<_>>(),
        )
    }

    #[test]
    fn capacity_and_thresholds() {
        let s = board(4, "11 123 333 1222 4444");
        let mode = global_mode();
        assert_eq!(j1_exact(&s, 4), 8);
        for k in [1, 2, 3, 12] {
            let value = j1max_exact(&s, 4, k);
            assert_eq!(value, if mode.dig { 10 } else { 9 });
            for thr in 0..=10 {
                assert_eq!(solve(&s, 4, thr, k, &Unlimited), thr >= value);
            }
        }
        // K=0 removes the local placement penalty. Global penalties still apply.
        let zero = match (mode.dig, depth_enabled() || mode.g3, mode.g2 || mode.g3) {
            (true, true, _) | (true, _, true) => 10,
            (true, _, _) | (_, true, _) => 9,
            _ => 8,
        };
        assert_eq!(j1max_exact(&s, 4, 0), zero);
        assert_eq!(j1max_exact(&goal(4), 4, 3), 0);
    }

    #[test]
    fn later_lanes_strengthen_the_common_plan_bound() {
        // Reference values for K=1, 2, 3. On these boards either extension
        // alone already reaches the value with both flags enabled.
        for (text, placement, extended) in [
            ("421 342 243 124 3113", [15, 16, 16], [15, 16, 16]),
            ("3 214 1213 2433 2144", [16, 16, 17], [17, 17, 17]),
        ] {
            let s = board(4, text);
            let expected = if global_mode().g2 || global_mode().g3 {
                [extended[2]; 3]
            } else if depth_enabled() || stay_enabled() {
                extended
            } else {
                placement
            };
            for (k, value) in (1..=3).zip(expected) {
                assert_eq!(j1max_exact(&s, 4, k), value);
                assert!(!solve(&s, 4, value - 1, k, &Unlimited));
                assert!(solve(&s, 4, value, k, &Unlimited));
            }
        }
    }

    #[test]
    fn dig_witness_must_fit_the_final_allowance() {
        let (p, uni, empties) = J1Problem::from_state(&board(4, ". 1234 1234 1234 1234"), 4);
        let global = GlobalBounds::new(
            &p,
            &uni,
            empties,
            global::GlobalMode {
                dig: true,
                ..Default::default()
            },
        )
        .unwrap();
        let digs = global.dig_homes(&p, 0, 1);
        let mut steps = [Step { lane: 0, open: 1 }, Step { lane: 1, open: 1 }];
        assert!(digs.prefix_fits(&p, &steps, 3, 1, 0, 3));
        assert!(!digs.prefix_fits(&p, &steps, 3, 1, 0, 2));
        // Opening colour 2 at the first clearing gives a witness of cost 2
        // there, even though the second cutoff itself costs more than 2.
        steps[1].open = 3;
        assert!(digs.prefix_fits(&p, &steps, 3, 3, 0, 2));
    }

    #[test]
    fn global_penalties_must_fit_the_same_plan() {
        // next3-4.tsv row 16836: the two single-penalty minima both equal 17.
        let (p, uni, empties) = J1Problem::from_state(&board(4, "2 213 3241 3113 2444"), 4);
        let depth = DepthTable::new(&p);
        let mut base = J1Memo::default();
        base.reset(p.size);
        for (g2, dig, exact) in [(true, false, 17), (false, true, 17), (true, true, 18)] {
            let global = GlobalBounds::new(
                &p,
                &uni,
                empties,
                global::GlobalMode {
                    g2,
                    dig,
                    ..Default::default()
                },
            );
            for thr in [exact - 1, exact] {
                assert_eq!(
                    decide_with(
                        &p,
                        &uni,
                        empties,
                        thr,
                        3,
                        &mut base,
                        &Unlimited,
                        Some(&depth),
                        true,
                        global.as_ref()
                    ),
                    thr == exact
                );
            }
            let limit = Limited {
                count: Cell::new(0),
                limit: 1,
            };
            assert!(decide_with(
                &p,
                &uni,
                empties,
                exact - 1,
                3,
                &mut base,
                &limit,
                Some(&depth),
                true,
                global.as_ref()
            ));
            assert!(limit.exhausted());
        }
    }

    #[test]
    fn stacking_penalties_on_fixed_plans() {
        // Lane indices refer to the given order of the nonempty lanes. Colours are 1-based.
        use OrderRules::*;
        fn check(
            board: &str,
            mut open: u32,
            actions: &[(usize, bool, u8)],
            h: u32,
            expected: &[(OrderRules, u32)],
        ) {
            let n = board.split_whitespace().count() - 1;
            let lanes = board
                .split_whitespace()
                .filter(|&w| w != ".")
                .map(|word| {
                    let lane = word.bytes().fold(0, |lane, c| push(lane, c - b'0'));
                    J1Lane::new(lane, n)
                })
                .collect();
            let p = J1Problem::new(n, lanes);
            let mut steps = Vec::new();
            let mut keeps = 0;
            for &(lane, keep, home) in actions {
                steps.push(Step { lane, open });
                if keep {
                    keeps |= 1 << lane;
                }
                if home != 0 {
                    open |= 1 << (home - 1);
                }
            }
            let depth = DepthTable::new(&p);
            for &(rules, exact) in expected {
                for allowed in h..=exact + 1 {
                    assert_eq!(
                        global::through_fits(
                            &p,
                            &steps,
                            open,
                            keeps,
                            allowed,
                            Some((&depth, h)),
                            rules,
                            &Unlimited
                        ),
                        allowed >= exact,
                        "{board} {rules:?} budget {allowed}"
                    );
                }
            }
        }

        // Only one assignment is free. Exchanging two destination labels must preserve it.
        check(
            "1 212 233 13",
            1,
            &[(1, false, 3), (2, true, 2), (3, false, 0)],
            0,
            &[(Off, 0)],
        );
        check(
            "13 212 233 1",
            1,
            &[(1, false, 3), (2, true, 2), (0, false, 0)],
            0,
            &[(Off, 0)],
        );
        // One original ball belongs to both Π and B, for a total charge of one.
        check(
            "2211 332 2 3314 4441",
            0,
            &[
                (0, true, 2),
                (1, true, 3),
                (2, false, 1),
                (3, false, 0),
                (4, true, 4),
            ],
            0,
            &[(Off, 1)],
        );
        // B1: each destination, including nowhere, costs two; H_2 is one.
        check(
            "1221 1223 3414 3443 .",
            2,
            &[(1, true, 1), (0, false, 4), (2, true, 3), (3, false, 0)],
            1,
            &[(Off, 2)],
        );
        // ref/check_next5.py independently enumerates each destination and R2 arm.
        check(
            "1 123 3412 1243 3424",
            0,
            &[
                (0, false, 2),
                (2, false, 4),
                (4, true, 3),
                (3, true, 1),
                (1, false, 0),
            ],
            0,
            &[(Off, 0), (Ord, 1), (R2, 2), (R4, 2)],
        );
        check(
            "41 14 2132 2432 4313",
            0,
            &[
                (1, true, 1),
                (0, false, 3),
                (4, true, 4),
                (2, true, 2),
                (3, false, 0),
            ],
            0,
            &[(Off, 0), (Ord, 1), (R2, 2), (R4, 2)],
        );
        check(
            "1 114 4122 3322 3434",
            0,
            &[
                (1, true, 1),
                (0, false, 2),
                (2, true, 4),
                (3, true, 3),
                (4, false, 0),
            ],
            0,
            &[(R2, 1), (R4, 2)],
        );
    }

    #[test]
    fn stay_includes_the_last_opening_and_shortens_an_unopened_colour() {
        // The empty lane is the home for 1. Clear 222, 333, 111 in order.
        // Three temporary 2s fit in home 1 at k. Its free slots fall to zero
        // exactly at the last step, when home 2 may open or be omitted.
        let lanes = [2, 3, 1].map(|c| J1Lane::new((0..3).fold(0, |lane, _| push(lane, c)), 3));
        let problem = J1Problem::new(3, Vec::from(lanes));
        let mut rooms = Rooms::default();
        rooms.free[0] = 3;
        let p = Penalty::new(&problem.lanes[0], false, 1, rooms);
        let later = [Step { lane: 1, open: 5 }, Step { lane: 2, open: 5 }];
        assert!(p.fits(&problem, &later, 0, &Unlimited));
        assert!(!p.fits_stay(&problem, &[], 1, 5, 0, &Unlimited));
        assert!(p.fits_stay(&problem, &later, problem.full, 5, 0, &Unlimited));
        assert!(!p.fits_stay(&problem, &later, problem.full, 7, 2, &Unlimited));
        assert!(p.fits_stay(&problem, &later, problem.full, 7, 3, &Unlimited));
    }

    #[test]
    fn stay_and_depth_must_fit_the_same_plan() {
        // ref/jnext.py gives 15 with either penalty alone, and 16 together.
        let (p, uni, empties) = J1Problem::from_state(&board(4, "33 124 124 2331 2441"), 4);
        let depth = DepthTable::new(&p);
        let mut base = J1Memo::default();
        base.reset(p.size);
        for k in [1, 3, 5] {
            assert!(decide(
                &p, &uni, empties, 15, k, &mut base, &Unlimited, None, true
            ));
            assert!(decide(
                &p,
                &uni,
                empties,
                15,
                k,
                &mut base,
                &Unlimited,
                Some(&depth),
                false
            ));
            assert!(!decide(
                &p,
                &uni,
                empties,
                15,
                k,
                &mut base,
                &Unlimited,
                Some(&depth),
                true
            ));
            assert!(decide(
                &p,
                &uni,
                empties,
                16,
                k,
                &mut base,
                &Unlimited,
                Some(&depth),
                true
            ));
        }
    }

    #[test]
    fn depth_and_placement_must_fit_on_the_same_plan() {
        // Reference (ii). K=0 isolates H, including openings after step K.
        for (text, k, value) in [
            ("14 123 333 4421 1242", 0, 12),
            ("14 123 333 4421 1242", 3, 13),
            ("41 44 2331 1212 4332", 0, 17),
            ("41 44 2331 1212 4332", 3, 17),
            ("23 14 4121 1423 4233", 3, 16),
            ("23 14 4121 1423 4233", 5, 17),
            ("11 122 122 3333 4444", 3, 9),
        ] {
            let (p, uni, empties) = J1Problem::from_state(&board(4, text), 4);
            let depth = DepthTable::new(&p);
            let mut base = J1Memo::default();
            base.reset(p.size);
            assert!(!decide(
                &p,
                &uni,
                empties,
                value - 1,
                k,
                &mut base,
                &Unlimited,
                Some(&depth),
                false,
            ));
            assert!(decide(
                &p,
                &uni,
                empties,
                value,
                k,
                &mut base,
                &Unlimited,
                Some(&depth),
                false,
            ));
            let meter = Limited {
                count: Cell::new(0),
                limit: 1,
            };
            assert!(decide(
                &p,
                &uni,
                empties,
                value - 1,
                k,
                &mut base,
                &meter,
                Some(&depth),
                false,
            ));
            assert!(meter.exhausted());
        }
    }

    #[test]
    fn depth_allowance_can_exceed_the_lane_capacity() {
        let s = board(5, ". 12345 12345 12345 12345 12345");
        let (p, _, _) = J1Problem::from_state(&s, 5);
        let depth = DepthTable::new(&p);
        // Open 1 in the empty lane, then 2 after the first full clear.
        assert_eq!(depth.opening(p.full, 1, 5), 4);
        assert_eq!(depth.opening(p.full ^ 1, 2, 5), 2);
        assert!(depth.max_sum >= 6);
    }

    #[test]
    fn budget_exhaustion_accepts_and_does_not_poison_witnesses() {
        let s = board(4, "11 123 333 1222 4444");
        let (mut p, uni, empties) = J1Problem::from_state(&s, 4);
        p.share_enabled = true;
        p.share_min = 0;
        let mut base = J1Memo::default();
        let mut aborted = 0;
        for limit in [1, 4, 12, 1000] {
            let meter = Limited {
                count: Cell::new(0),
                limit,
            };
            base.reset(p.size);
            let pass = decide(&p, &uni, empties, 8, 3, &mut base, &meter, None, false);
            assert_eq!(pass, meter.exhausted());
            aborted += usize::from(meter.exhausted());
            base.reset(p.size);
            assert!(!decide(
                &p, &uni, empties, 8, 3, &mut base, &Unlimited, None, false
            ));
            assert!(decide(
                &p, &uni, empties, 9, 3, &mut base, &Unlimited, None, false
            ));
        }
        assert!(aborted > 0 && aborted < 4);
    }

    #[test]
    fn cutoff_is_shared_only_for_the_same_full_board_and_threshold() {
        let s = board(4, "11 123 333 1222 4444");
        let other = board(4, "11 132 333 1222 4444");
        assert_eq!(jkey(&s, 4), jkey(&other, 4));
        let exact = j1max_exact(&s, 4, 3);
        assert!(exact > 8);
        let memo = ExhaustedMemo::default();
        let meter = || Limited { count: Cell::new(0), limit: 1 };
        let first = meter();
        assert!(memo.check(&s, 4, 8, &first, |m| solve(&s, 4, 8, 3, m)));
        assert!(first.exhausted());
        std::thread::scope(|scope| {
            scope.spawn(|| assert!(memo.check(&s, 4, 8, &meter(), |_| panic!("searched twice"))))
                .join().unwrap();
        });
        assert!(!memo.check(&other, 4, 8, &meter(), |_| false));
        assert!(memo.check(&s, 4, 9, &meter(), |_| true));
        assert!(!memo.check(&s, 4, 9, &meter(), |_| false)); // A completed pass was not stored.
        assert!(!solve(&s, 4, 8, 3, &Unlimited));
        assert_eq!(j1max_exact(&s, 4, 3), exact);
    }
}
