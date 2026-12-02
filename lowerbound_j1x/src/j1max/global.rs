//! Fixed-plan G2/G3 assignment and the Dig condition on initial homes.
use super::*;
mod order;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, PartialOrd, Ord)]
pub(crate) enum OrderRules {
    #[default]
    Off,
    Ord,
    R2,
    R4,
}

#[derive(Clone, Copy, Default)]
pub(crate) struct GlobalMode {
    pub g2: bool,
    pub dig: bool,
    pub g3: bool,
    pub order: OrderRules,
}

pub(crate) fn mode() -> GlobalMode {
    static MODE: OnceLock<GlobalMode> = OnceLock::new();
    *MODE.get_or_init(|| {
        let flag = |key| enabled() && std::env::var(key).is_ok_and(|v| v == "1");
        let order = if flag("COLORLB_J1X_R4") {
            OrderRules::R4
        } else if flag("COLORLB_J1X_R2") {
            OrderRules::R2
        } else if flag("COLORLB_J1X_ORD") {
            OrderRules::Ord
        } else {
            OrderRules::Off
        };
        GlobalMode {
            g2: flag("COLORLB_J1X_G2"),
            dig: flag("COLORLB_J1X_DIG"),
            g3: flag("COLORLB_J1X_G3") || order != OrderRules::Off,
            order,
        }
    })
}

pub(super) struct GlobalBounds {
    pub through: bool,
    pub g3: bool,
    pub order: OrderRules,
    empty_need: [u8; MAXL],
    lane_need: [u8; MAXL],
}

impl GlobalBounds {
    pub const OFF: Self = Self {
        through: false,
        g3: false,
        order: OrderRules::Off,
        empty_need: [0; MAXL],
        lane_need: [0; MAXL],
    };

    pub fn new(p: &J1Problem, uniform: &[usize], empties: usize, mode: GlobalMode) -> Option<Self> {
        if !mode.dig && !mode.g2 && !mode.g3 {
            return None;
        }
        let mut bounds = Self {
            through: mode.g2 || mode.g3,
            g3: mode.g3,
            order: mode.order,
            ..Self::OFF
        };
        if mode.dig && (empties != 0 || !uniform.is_empty()) {
            // required = N - r - p* + 1 for 0 < p* < N - r.
            let heights = |skip: Option<usize>| {
                let mut top = [0; MAXL];
                for (i, l) in p.lanes.iter().enumerate() {
                    if Some(i) != skip {
                        for pos in 0..height(l.lane) {
                            let c = usize::from(ball(l.lane, pos) - 1);
                            top[c] = top[c].max(pos + 1);
                        }
                    }
                }
                top
            };
            let need = |cap, top| {
                if top > 0 && top < cap {
                    (cap - top + 1) as u8
                } else {
                    0
                }
            };
            if empties != 0 {
                bounds.empty_need = heights(None).map(|top| need(p.n, top));
            }
            for &i in uniform {
                let l = &p.lanes[i];
                let cap = p.n - l.run;
                if cap >= 2 {
                    bounds.lane_need[i] =
                        need(cap, heights(Some(i))[l.c0.trailing_zeros() as usize]);
                }
            }
        }
        (bounds.through || bounds.empty_need != [0; MAXL] || bounds.lane_need != [0; MAXL])
            .then_some(bounds)
    }

    pub fn dig_homes(&self, p: &J1Problem, mut kept: usize, mut empty_colors: u32) -> DigHomes {
        let mut homes = DigHomes::EMPTY;
        while kept != 0 {
            let i = kept.trailing_zeros() as usize;
            let lane = &p.lanes[i];
            homes.add(lane.c0, p.n - lane.run, self.lane_need[i]);
            kept &= kept - 1;
        }
        while empty_colors != 0 {
            let bit = empty_colors & empty_colors.wrapping_neg();
            homes.add(bit, p.n, self.empty_need[bit.trailing_zeros() as usize]);
            empty_colors ^= bit;
        }
        homes
    }
}

pub(super) struct DigHomes {
    pub colors: u32,
    cap: [u8; MAXL],
    need: [u8; MAXL],
}

impl DigHomes {
    pub const EMPTY: Self = Self {
        colors: 0,
        cap: [0; MAXL],
        need: [0; MAXL],
    };

    fn add(&mut self, bit: u32, cap: usize, need: u8) {
        if need != 0 {
            let c = bit.trailing_zeros() as usize;
            self.colors |= bit;
            self.cap[c] = cap as u8;
            self.need[c] = need;
        }
    }

    // Mark each home satisfied as soon as one cutoff mu fits. All N-r
    // outside balls of its own colour cost one, and need <= N-r. Thus the
    // sum of the cheapest 'need' prices is exactly max(0, need - zeros).
    // The zero-price balls are precisely temporaries whose colour has opened.
    pub fn at_cutoff(&self, p: &J1Problem, mask: usize, path: &mut PlanPath, allowed: u32) -> bool {
        let mut colors = path.pending;
        while colors != 0 {
            let c = colors.trailing_zeros() as usize;
            let bit = 1 << c;
            colors ^= bit;
            let direct = u32::from(self.cap[c] - p.remaining[mask].0[c]).max(1);
            if direct > allowed {
                return false; // all later cutoffs have at least as many directs
            }
            let first = u8::from(self.cap[c] as usize == p.n && path.released == 0);
            let small = self.need[c].saturating_sub(path.released);
            if direct + u32::from(small.min(1 + first)) <= allowed {
                path.pending ^= bit;
            }
        }
        true
    }

    // A witness from an earlier cutoff may have used a larger allowance.
    // At a candidate acceptance, replay just the Dig cutoffs at the final limit.
    pub(super) fn prefix_fits(
        &self,
        p: &J1Problem,
        steps: &[Step],
        mut mask: usize,
        open: u32,
        keeps: usize,
        limit: u32,
    ) -> bool {
        for step in steps {
            mask ^= 1 << step.lane;
        }
        let mut path = PlanPath::initial(self.colors);
        for (k, step) in steps.iter().enumerate() {
            if !self.at_cutoff(p, mask, &mut path, limit) {
                return false;
            }
            if path.pending == 0 {
                return true;
            }
            mask |= 1 << step.lane;
            let after = steps.get(k + 1).map_or(open, |s| s.open);
            path = path.after(
                p,
                step.lane,
                mask,
                after ^ step.open,
                keeps & (1 << step.lane) != 0,
            );
        }
        self.at_cutoff(p, mask, &mut path, limit) && path.pending == 0
    }
}

#[derive(Clone, Copy, Default)]
pub(super) struct PlanPath {
    pub keeps: usize, // lane IDs whose bottom run is retained at their clearing
    pub pending: u32, // initial Dig homes still needing a cutoff witness
    released: u8,
}

impl PlanPath {
    pub fn initial(pending: u32) -> Self {
        Self {
            pending,
            ..Self::default()
        }
    }

    pub fn after(mut self, p: &J1Problem, i: usize, next: usize, bit: u32, keep: bool) -> Self {
        if keep {
            self.keeps |= 1 << i;
        }
        if self.pending != 0 && bit != 0 {
            let retained = if keep { p.lanes[i].run } else { 0 };
            self.released +=
                (p.n - retained) as u8 - p.remaining[next].0[bit.trailing_zeros() as usize];
        }
        self
    }
}

#[derive(Clone, Copy, Default)]
struct Destination {
    rank: i8,          // -1 for an initial home or empty buffer
    home: Option<u8>,  // colour after clearing, or a buffer
    risk: [u16; MAXL], // original positions charged if displaced at mu
    safe: [u8; MAXL],  // simultaneous load before the first unit of cost
    lane: Lane,
}

// G2 needs only the endpoints. Its interval keeps the original four-byte layout.
// G3 also distinguishes the set of lower direct balls in the source lane.
trait DirectBelow: Copy + Default + Ord {
    const TRACK: bool;
    fn add(&mut self, pos: usize);
    fn mask(self) -> u16;
    fn retain(&mut self, mask: u16);
}

impl DirectBelow for () {
    const TRACK: bool = false;
    fn add(&mut self, _pos: usize) {}
    fn mask(self) -> u16 {
        0
    }
    fn retain(&mut self, _mask: u16) {}
}

impl DirectBelow for u16 {
    const TRACK: bool = true;
    fn add(&mut self, pos: usize) {
        *self |= 1 << pos;
    }
    fn mask(self) -> u16 {
        self
    }
    fn retain(&mut self, mask: u16) {
        *self &= mask;
    }
}

fn positions_of_color(mut positions: u16, lane: Lane, color: u8) -> u16 {
    let mut selected = 0;
    while positions != 0 {
        let pos = positions.trailing_zeros() as usize;
        positions &= positions - 1;
        if ball(lane, pos) == color + 1 {
            selected |= 1 << pos;
        }
    }
    selected
}

#[derive(Clone, Copy)]
struct Interval<B> {
    start: u8,
    end: u8,
    choices: u16,
    below: B,
}

struct Assignment<'a, B> {
    n: usize,
    dest: [Destination; MAXL],
    steps: &'a [Step],
    intervals: Vec<Interval<B>>,
    load: [[u8; MAXL]; MAXL],
    pushed: [u16; MAXL], // original ball positions, separately for each lane
    counts: [u8; MAXL],  // |Π_c| for G2, |Π_c ∪ B_c| for G3
    peaks: [u8; MAXL],   // largest home overflow, floored at H_c for G3
}

impl<B: DirectBelow> Assignment<'_, B> {
    fn place(&mut self, index: usize, first: usize, left: u32, meter: &impl SearchBudget) -> bool {
        if index == self.intervals.len() || meter.tick() {
            return true;
        }
        let interval = self.intervals[index];
        let (k, end) = (interval.start as usize, interval.end as usize);
        let same = self.intervals.get(index + 1).is_some_and(|x| {
            x.start == interval.start
                && x.end == interval.end
                && x.below == interval.below
                && (!B::TRACK || x.choices == interval.choices)
        });
        // These temporaries can exchange destinations, including "nowhere".
        let mut choices = interval.choices & (u16::MAX << first);
        while choices != 0 {
            let i = choices.trailing_zeros() as usize;
            choices &= choices - 1;
            let dest = &self.dest[i];
            let home = if dest.rank < k as i8 { dest.home } else { None };
            let mut extra = 0;
            let mut peak = 0;
            let mut pushed = 0;
            let mut valid = true;
            for mu in k..=end {
                let t = self.load[i][mu] + 1;
                if t <= dest.safe[mu] {
                    continue;
                }
                if home.is_some() {
                    peak = peak.max(t - dest.safe[mu]);
                } else if usize::from(t) > self.n {
                    valid = false;
                    break;
                } else {
                    pushed |= (1 << (self.n - usize::from(t))) & dest.risk[mu];
                }
            }
            if !valid {
                continue;
            }
            // A later lane contributes Π from that destination. An open home
            // contributes B from the *source*: only its own colour below this temp.
            let mut origin = i;
            if let Some(c) = home {
                let below = interval.below.mask();
                if below != 0 {
                    origin = self.steps[k].lane;
                    pushed = positions_of_color(below, self.dest[origin].lane, c);
                }
            }
            let new_balls = pushed & !self.pushed[origin];
            let mut bits = new_balls;
            while bits != 0 {
                let c =
                    usize::from(ball(self.dest[origin].lane, bits.trailing_zeros() as usize) - 1);
                bits &= bits - 1;
                extra += u32::from(self.counts[c] >= self.peaks[c]);
                self.counts[c] += 1;
            }
            let mut old_peak = 0;
            if let Some(c) = home.map(usize::from) {
                old_peak = self.peaks[c];
                extra += u32::from(peak.saturating_sub(old_peak.max(self.counts[c])));
                self.peaks[c] = old_peak.max(peak);
            }
            if extra <= left {
                self.pushed[origin] |= new_balls;
                for t in &mut self.load[i][k..=end] {
                    *t += 1;
                }
                if self.place(index + 1, if same { i } else { 0 }, left - extra, meter) {
                    return true;
                }
                for t in &mut self.load[i][k..=end] {
                    *t -= 1;
                }
                self.pushed[origin] ^= new_balls;
            }
            if let Some(c) = home.map(usize::from) {
                self.peaks[c] = old_peak;
            }
            bits = new_balls;
            while bits != 0 {
                let c =
                    usize::from(ball(self.dest[origin].lane, bits.trailing_zeros() as usize) - 1);
                bits &= bits - 1;
                self.counts[c] -= 1;
            }
        }
        left > 0
            && self.place(
                index + 1,
                if same { self.n + 1 } else { 0 },
                left - 1,
                meter,
            )
    }
}

pub(super) fn through_fits(
    p: &J1Problem,
    steps: &[Step],
    final_open: u32,
    keeps: usize,
    allowed: u32,
    depth: Option<(&DepthTable, u32)>,
    order: OrderRules,
    meter: &impl SearchBudget,
) -> bool {
    if let Some((table, h)) = depth {
        if order != OrderRules::Off {
            return assign::<u16, true>(
                p, steps, final_open, keeps, allowed, table, h, order, meter,
            );
        }
        assign::<u16, false>(p, steps, final_open, keeps, allowed, table, h, order, meter)
    } else {
        assign::<(), false>(
            p,
            steps,
            final_open,
            keeps,
            allowed,
            &DepthTable::EMPTY,
            0,
            order,
            meter,
        )
    }
}

// Never displace originals in an uncleared lane. At homes, pay for every
// blocked direct (R2) and every lower direct in the source (G3). Accept a
// placement only if these charges and the overflow are covered by that home's
// existing H. Repeated charges overestimate the cost, which is safe here.
fn greedy_fits(
    p: &J1Problem,
    steps: &[Step],
    dest: &[Destination],
    opening: &[Option<usize>; MAXL],
    keeps: usize,
    mut temps: usize,
    mut left: u32,
    depth: &[u8; MAXL],
    rules: OrderRules,
) -> bool {
    // At most one timed-depth target per clearing, even with all R4 marks.
    if rules == OrderRules::R4 {
        let Some(rest) = left.checked_sub(steps.len() as u32) else {
            return false;
        };
        left = rest;
    }
    if temps <= left as usize {
        return true;
    }
    let mut prefix = [[0u8; MAXL]; MAXL + 1];
    if rules >= OrderRules::R2 {
        for (k, s) in steps.iter().enumerate() {
            prefix[k + 1] = std::array::from_fn(|c| prefix[k][c] + p.lanes[s.lane].counts[c]);
        }
    }
    let mut charged = [0u8; MAXL];
    let mut load = [[0u8; MAXL]; MAXL];
    let mut lost = 0;
    for (k, s) in steps.iter().enumerate() {
        let l = &p.lanes[s.lane];
        let mut below = [0u8; MAXL];
        let mut lower_end = [k; MAXL];
        let retained = if keeps & (1 << s.lane) != 0 { l.run } else { 0 };
        for pos in retained..height(l.lane) {
            let c = usize::from(ball(l.lane, pos) - 1);
            if s.open & (1 << c) != 0 {
                below[c] += 1;
                continue;
            }
            let end = opening[c].unwrap_or(k);
            let placed = dest.iter().enumerate().any(|(z, d)| {
                let until = end.max(lower_end[z]);
                let stay = &mut load[z][k..=until];
                if let Some(c) = d.home.filter(|_| d.rank < k as i8) {
                    let home = usize::from(c);
                    let cost = below[home] + (prefix[until + 1][home] - prefix[k + 1][home]);
                    if charged[home] + cost > depth[home]
                        || stay
                            .iter()
                            .zip(&d.safe[k..=until])
                            .any(|(&t, &free)| t + 1 > free + depth[home])
                    {
                        return false;
                    }
                    charged[home] += cost;
                } else if d.rank > until as i8 || (d.rank < k as i8 && d.home.is_none()) {
                    let cap = if d.rank < k as i8 {
                        p.n
                    } else {
                        p.n - height(d.lane)
                    };
                    if stay.iter().any(|&t| usize::from(t) >= cap) {
                        return false;
                    }
                } else {
                    return false;
                }
                for t in stay {
                    *t += 1;
                }
                lower_end[z] = until;
                true
            });
            if placed {
                temps -= 1;
                if temps <= left as usize {
                    return true; // all other temporaries, including earlier losses, go nowhere
                }
            } else {
                lost += 1;
                if lost > left {
                    return false;
                }
            }
        }
    }
    false
}

fn assign<B: DirectBelow, const ORDER: bool>(
    p: &J1Problem,
    steps: &[Step],
    final_open: u32,
    keeps: usize,
    allowed: u32,
    depth: &DepthTable,
    h: u32,
    rules: OrderRules,
    meter: &impl SearchBudget,
) -> bool {
    let left = allowed - h; // the planner already checked the sum of H_c
    if steps.is_empty() {
        return true;
    }
    let mut dest = [Destination {
        rank: -1,
        ..Destination::default()
    }; MAXL];
    let mut opening = [None; MAXL];
    let mut mask = p.full;
    for (k, step) in steps.iter().enumerate() {
        let after = steps.get(k + 1).map_or(final_open, |s| s.open);
        let bit = after ^ step.open;
        let d = &mut dest[step.lane];
        d.rank = k as i8;
        if bit != 0 {
            let c = bit.trailing_zeros() as usize;
            d.home = Some(c as u8);
            opening[c] = Some(k);
        }
        mask ^= 1 << step.lane;
    }
    let mut empty_colors = steps[0].open;
    for (i, l) in p.lanes.iter().enumerate() {
        dest[i].lane = l.lane;
        if mask & (1 << i) != 0 {
            dest[i].home = Some(l.c0.trailing_zeros() as u8);
            empty_colors ^= l.c0;
        }
    }
    for d in &mut dest[p.lanes.len()..=p.n] {
        if empty_colors != 0 {
            d.home = Some(empty_colors.trailing_zeros() as u8);
            empty_colors &= empty_colors - 1;
        }
    }

    let mut intervals = Vec::new();
    let mut mandatory = 0usize;
    let mut active = [0u8; MAXL];
    let mut free = Rooms::default();
    let mut remaining = p.full ^ mask;
    let mut peaks = [0; MAXL];
    for d in &dest[..=p.n] {
        if let (Some(c), -1) = (d.home, d.rank) {
            let cap = p.n - height(d.lane);
            free.free[c as usize] = cap as i16;
            if h != 0 {
                peaks[c as usize] = depth.opening(remaining, 1 << c, cap) as u8;
            }
        }
    }
    for (k, s) in steps.iter().enumerate() {
        let l = &p.lanes[s.lane];
        let retained = if keeps & (1 << s.lane) != 0 { l.run } else { 0 };
        free.reserve(l, s.open);
        let mut below = B::default();
        for pos in retained..height(l.lane) {
            let c = usize::from(ball(l.lane, pos) - 1);
            if s.open & (1 << c) == 0 {
                let end = opening[c].unwrap_or(k);
                if ORDER {
                    mandatory += 1;
                } else {
                    intervals.push(Interval {
                        start: k as u8,
                        end: end as u8,
                        choices: 0,
                        below,
                    });
                }
                for t in &mut active[k..=end] {
                    *t += 1;
                }
            } else {
                below.add(pos);
            }
        }
        for d in &mut dest[..=p.n] {
            let j = d.rank;
            if j == k as i8 {
                continue; // this lane is being cleared
            }
            let mut cap = p.n as u8;
            if j < k as i8 {
                if let Some(c) = d.home {
                    cap = free.free[c as usize] as u8;
                }
            } else {
                let vulnerable = steps[j as usize].open & !s.open;
                for pos in 0..height(d.lane) {
                    if vulnerable & (1 << (ball(d.lane, pos) - 1)) != 0 {
                        d.risk[k] |= 1 << pos;
                        cap = (p.n - pos - 1) as u8;
                    }
                }
            }
            d.safe[k] = cap;
        }
        remaining ^= 1 << s.lane;
        if let Some(c) = dest[s.lane].home {
            free.free[c as usize] = (p.n - retained) as i16;
            if h != 0 {
                peaks[c as usize] = depth.opening(remaining, 1 << c, p.n - retained) as u8;
            }
        }
    }
    debug_assert_eq!(peaks.iter().copied().map(u32::from).sum::<u32>(), h);
    let count = if ORDER { mandatory } else { intervals.len() };
    if (!ORDER || rules != OrderRules::R4) && count <= left as usize {
        return true; // all nowhere
    }
    if allowed == 0
        && (0..steps.len()).any(|k| {
            dest[..=p.n]
                .iter()
                .map(|d| usize::from(d.safe[k]))
                .sum::<usize>()
                < usize::from(active[k])
        })
    {
        return false;
    }
    if !meter.limited()
        && speed().greedy
        && greedy_fits(
            p,
            steps,
            &dest[..=p.n],
            &opening,
            keeps,
            count,
            left,
            &peaks,
            rules,
        )
    {
        return true;
    }
    if ORDER {
        return order::fits(
            p.n,
            steps,
            &dest[..=p.n],
            &opening,
            keeps,
            peaks,
            allowed,
            rules,
            meter,
        );
    }
    let mut forced = 0;
    for x in &mut intervals {
        let mut relevant = 0;
        for (i, d) in dest[..=p.n].iter().enumerate() {
            if (d.rank < x.start as i8 || d.rank > x.end as i8)
                && (allowed != 0 || !d.safe[x.start as usize..=x.end as usize].contains(&0))
            {
                if B::TRACK && d.rank < x.start as i8 {
                    if let Some(c) = d.home {
                        let source = steps[x.start as usize].lane;
                        let balls = positions_of_color(x.below.mask(), dest[source].lane, c);
                        // Even this single choice forces all these balls into B_c.
                        if balls.count_ones() > left + u32::from(peaks[c as usize]) {
                            continue;
                        }
                        relevant |= balls;
                    }
                }
                x.choices |= 1 << i;
            }
        }
        // Only surviving homes can observe these lower direct balls. In a
        // zero-cost assignment this also restores symmetry for equal choices.
        x.below.retain(relevant);
        forced += u32::from(x.choices == 0);
    }
    if forced > left {
        return false;
    }
    intervals.retain(|x| x.choices != 0);
    intervals.sort_unstable_by_key(|x| {
        (
            x.choices.count_ones(),
            x.start,
            x.end,
            x.below,
            if B::TRACK { x.choices } else { 0 },
        )
    });
    let mut search = Assignment {
        n: p.n,
        dest,
        steps,
        intervals,
        load: [[0; MAXL]; MAXL],
        pushed: [0; MAXL],
        counts: [0; MAXL],
        peaks,
    };
    search.place(0, 0, left - forced, meter)
}
