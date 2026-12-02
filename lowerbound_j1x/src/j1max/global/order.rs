//! A fixed plan with ordered temporary stacks. All positions are original
//! (lane, height) pairs, including balls from a conditionally displaced kept run.
use super::*;

type Times = [[u8; MAXL]; MAXL];
type BallSet = [u16; MAXL]; // one height mask per source lane

#[derive(Clone, Copy)]
struct Temp {
    lane: usize,
    pos: usize,
    end: u8,
    choices: u16,
}

struct Target {
    lane: usize,
    pos: usize,
    color: usize,
    need: u32,
    possible: [u16; MAXL], // same-colour suppliers at each deadline
}

struct Stacks<'a> {
    n: usize,
    steps: &'a [Step],
    dest: &'a [Destination],
    rules: OrderRules,
    allowed: u32,
    depth: [u8; MAXL],
    colors: [[u16; MAXL]; MAXL],   // [lane][colour] -> original heights
    color_id: [[u16; MAXL]; MAXL], // [lane][height] -> supplier bit within its colour
    temps: BallSet,
    targets: Vec<Target>,
    order: Vec<Temp>,
    placed: Vec<(Temp, usize)>,
    assigned: BallSet, // includes the "nowhere" choices
}

impl Stacks<'_> {
    fn add_targets(&mut self, keeps: usize) {
        let mut used = [0; MAXL];
        for (i, d) in self.dest.iter().enumerate() {
            for pos in 0..height(d.lane) {
                let c = usize::from(ball(d.lane, pos) - 1);
                self.color_id[i][pos] = 1 << used[c];
                used[c] += 1;
            }
        }
        for (k, step) in self.steps.iter().enumerate() {
            let i = step.lane;
            let direct = ((1 << height(self.dest[i].lane)) - 1) & !self.temps[i];
            if direct == 0 {
                continue;
            }
            let pos = direct.trailing_zeros() as usize;
            let need = (self.n - pos - 1) as u32;
            if need == 0 {
                continue;
            }
            let color = usize::from(ball(self.dest[i].lane, pos) - 1);
            let mut possible = [0; MAXL];
            for (z, d) in self.dest.iter().enumerate() {
                let mut suppliers = self.colors[z][color];
                if z == i {
                    suppliers &= u16::MAX << (pos + 1);
                }
                while suppliers != 0 {
                    let h = suppliers.trailing_zeros() as usize;
                    suppliers &= suppliers - 1;
                    // Before a future F the bottom is anchored; before K
                    // its second ball is anchored too. Its own home is exempt.
                    let anchored =
                        h <= usize::from(keeps & (1 << z) != 0) && d.home != Some(color as u8);
                    let first = if anchored { (d.rank + 1) as usize } else { 0 };
                    for bits in possible.iter_mut().take(k + 1).skip(first) {
                        *bits |= self.color_id[z][h];
                    }
                }
            }
            self.targets.push(Target {
                lane: i,
                pos,
                color,
                need,
                possible,
            });
        }
    }

    // Moving a suffix by this deadline both activates temporaries (R5) and
    // charges directs whose homes are still closed (R3 / the early arm of R2).
    fn force(
        &self,
        lane: usize,
        first: usize,
        deadline: u8,
        starts: &mut Times,
        charged: &mut BallSet,
    ) -> bool {
        let upper = u16::MAX << first;
        charged[lane] |= upper & self.dest[lane].risk[usize::from(deadline)];
        let mut positions = self.temps[lane] & upper;
        let mut changed = false;
        while positions != 0 {
            let pos = positions.trailing_zeros() as usize;
            positions &= positions - 1;
            if starts[lane][pos] > deadline {
                starts[lane][pos] = deadline;
                changed = true;
            }
        }
        if self.rules == OrderRules::R4 {
            let direct = ((1 << height(self.dest[lane].lane)) - 1) & !self.temps[lane];
            if direct != 0 {
                let lowest = direct.trailing_zeros() as usize;
                if lowest >= first {
                    starts[lane][lowest] = starts[lane][lowest].min(deadline);
                }
            }
        }
        changed
    }

    fn timed_depth(&self, starts: &Times, ends: &Times, blocked: &Times, charged: &mut BallSet) {
        let mut delayed = [[0u16; MAXL]; MAXL];
        for &(t, _) in &self.placed {
            let end = ends[t.lane][t.pos];
            let c = usize::from(ball(self.dest[t.lane].lane, t.pos) - 1);
            // A placed supplier cannot have arrived in its final home by tau_end,
            // even if its original first move is after the target's deadline.
            for bits in &mut delayed[c][..=usize::from(end)] {
                *bits |= self.color_id[t.lane][t.pos];
            }
        }
        for t in &self.targets {
            let deadline = usize::from(starts[t.lane][t.pos].min(blocked[t.lane][t.pos]));
            if (t.possible[deadline] & !delayed[t.color][deadline]).count_ones() < t.need {
                charged[t.lane] |= 1 << t.pos;
            }
        }
    }

    fn close(
        &self,
        starts: &mut Times,
        ends: &Times,
        early: &BallSet,
        charged: &mut BallSet,
        blocked: &mut Times,
        peaks: &mut [u8; MAXL],
        load: &mut Times,
    ) -> bool {
        loop {
            let current = *starts;
            *load = [[0u8; MAXL]; MAXL];
            for &(t, z) in &self.placed {
                let s = current[t.lane][t.pos];
                let e = ends[t.lane][t.pos];
                let d = &self.dest[z];
                if (s as i8..=e as i8).contains(&d.rank) {
                    return false;
                }
                for mu in usize::from(s)..=usize::from(e) {
                    load[z][mu] += 1;
                    if self.allowed == 0 && load[z][mu] > d.safe[mu] {
                        return false;
                    }
                }
            }
            let mut changed = false;
            for &(t, z) in &self.placed {
                let s = current[t.lane][t.pos];
                let e = ends[t.lane][t.pos];
                let range = usize::from(s)..=usize::from(e);
                let d = &self.dest[z];
                if let Some(c) = d.home.filter(|_| d.rank < s as i8) {
                    let c = usize::from(c);
                    charged[t.lane] |=
                        self.colors[t.lane][c] & !self.temps[t.lane] & ((1 << t.pos) - 1);
                    if self.allowed != 0 {
                        for mu in range {
                            peaks[c] = peaks[c].max(load[z][mu].saturating_sub(d.safe[mu]));
                        }
                    }
                    if self.rules >= OrderRules::R2 {
                        for j in usize::from(s) + 1..=usize::from(e) {
                            let lane = self.steps[j].lane;
                            let mut balls = self.colors[lane][c] & !self.temps[lane];
                            while balls != 0 {
                                let pos = balls.trailing_zeros() as usize;
                                balls &= balls - 1;
                                blocked[lane][pos] = blocked[lane][pos].min(s);
                                if self.allowed == 0 || early[lane] & (1 << pos) != 0 {
                                    changed |= self.force(lane, pos + 1, s, starts, charged);
                                }
                            }
                        }
                    }
                } else {
                    let peak = usize::from(*load[z][range].iter().max().unwrap());
                    if peak > self.n {
                        return false;
                    }
                    if d.rank > e as i8 {
                        changed |= self.force(z, self.n - peak, s, starts, charged);
                    }
                }
            }
            if self.allowed == 0 && *charged != [0; MAXL] {
                return false;
            }
            if !changed {
                return true;
            }
        }
    }

    fn pending(
        &self,
        starts: &Times,
        blocked: &Times,
        charged: &BallSet,
        early: &BallSet,
    ) -> Option<(usize, usize)> {
        for step in self.steps {
            let i = step.lane;
            let mut direct =
                ((1 << height(self.dest[i].lane)) - 1) & !(self.temps[i] | charged[i] | early[i]);
            while direct != 0 {
                let p = direct.trailing_zeros() as usize;
                direct &= direct - 1;
                let s = blocked[i][p];
                if usize::from(s) == self.steps.len() {
                    continue;
                }
                let upper = u16::MAX << (p + 1);
                if self.dest[i].risk[usize::from(s)] & upper & !charged[i] != 0 {
                    return Some((i, p));
                }
                let mut temps = self.temps[i] & upper;
                while temps != 0 {
                    let pos = temps.trailing_zeros() as usize;
                    temps &= temps - 1;
                    if starts[i][pos] > s {
                        return Some((i, p));
                    }
                }
            }
        }
        None
    }

    fn search(
        &mut self,
        mut starts: Times,
        ends: &Times,
        paid: BallSet,
        early: BallSet,
        lost: u32,
        meter: &impl SearchBudget,
    ) -> bool {
        if meter.tick() {
            return true;
        }
        let last = self.steps.len() as u8;
        let mut charged = paid;
        let mut blocked = [[last; MAXL]; MAXL];
        let mut peaks = self.depth;
        let mut load = [[0; MAXL]; MAXL];
        if !self.close(
            &mut starts,
            ends,
            &early,
            &mut charged,
            &mut blocked,
            &mut peaks,
            &mut load,
        ) {
            return false;
        }
        if self.rules == OrderRules::R4 {
            self.timed_depth(&starts, ends, &blocked, &mut charged);
        }
        let mut counts = [0u8; MAXL];
        for (d, &mask) in self.dest.iter().zip(&charged) {
            let mut bits = mask;
            while bits != 0 {
                let c = usize::from(ball(d.lane, bits.trailing_zeros() as usize) - 1);
                counts[c] += 1;
                bits &= bits - 1;
            }
        }
        let cost = lost
            + counts
                .iter()
                .zip(peaks)
                .map(|(&a, b)| u32::from(a.max(b)))
                .sum::<u32>();
        if cost > self.allowed {
            return false;
        }
        let slack = self.allowed - cost;
        if self.rules >= OrderRules::R2 && self.allowed != 0 {
            if let Some((i, p)) = self.pending(&starts, &blocked, &charged, &early) {
                let mut moved = early;
                moved[i] |= 1 << p;
                if self.search(starts, ends, paid, moved, lost, meter) {
                    return true;
                }
                let c = usize::from(ball(self.dest[i].lane, p) - 1);
                if slack == 0 && counts[c] >= peaks[c] {
                    return false;
                }
                let mut pay = paid;
                pay[i] |= 1 << p;
                return self.search(starts, ends, pay, early, lost, meter);
            }
        }
        // A newly activated kept ball can have no destination long before all
        // mandatory balls are assigned. Check the domains at the *current*
        // starts/loads and branch on the most constrained remaining ball.
        let mut available = [0u16; MAXL];
        for (z, d) in self.dest.iter().enumerate() {
            for (mu, bits) in available[..self.steps.len()].iter_mut().enumerate() {
                if d.rank == mu as i8 {
                    continue;
                }
                let cap = if self.allowed == 0 {
                    u32::from(d.safe[mu])
                } else if let Some(c) = d.home.filter(|_| d.rank < mu as i8) {
                    let c = usize::from(c);
                    u32::from(d.safe[mu]) + u32::from(peaks[c].max(counts[c])) + slack
                } else {
                    self.n as u32
                };
                if u32::from(load[z][mu]) < cap {
                    *bits |= 1 << z;
                }
            }
        }
        let mut remaining = 0;
        let mut forced = 0;
        let mut next = None;
        let mut smallest = u32::MAX;
        for &t in &self.order {
            let s = starts[t.lane][t.pos];
            if s == last || self.assigned[t.lane] & (1 << t.pos) != 0 {
                continue;
            }
            remaining += 1;
            let choices = available[usize::from(s)..=usize::from(t.end)]
                .iter()
                .fold(t.choices, |zs, slots| zs & slots);
            if choices == 0 {
                forced += 1;
                if forced > slack {
                    return false;
                }
            }
            if choices.count_ones() < smallest {
                smallest = choices.count_ones();
                next = Some((t, choices));
            }
        }
        if remaining <= slack {
            return true; // assign every remaining active ball to nowhere
        }
        if let Some((t, mut choices)) = next {
            let bit = 1 << t.pos;
            self.assigned[t.lane] |= bit;
            while choices != 0 {
                let z = choices.trailing_zeros() as usize;
                choices &= choices - 1;
                // R1: the higher original arrives first. Propagate the maximum
                // end of *lower* originals sharing its source and destination.
                let mut extended = *ends;
                let mut end = t.end;
                for &(other, d) in &self.placed {
                    if d == z && other.lane == t.lane {
                        if other.pos < t.pos {
                            end = end.max(ends[t.lane][other.pos]);
                        } else {
                            extended[t.lane][other.pos] = ends[t.lane][other.pos].max(t.end);
                        }
                    }
                }
                extended[t.lane][t.pos] = end;
                self.placed.push((t, z));
                if self.search(starts, &extended, paid, early, lost, meter) {
                    return true;
                }
                self.placed.pop();
            }
            let fits =
                cost < self.allowed && self.search(starts, ends, paid, early, lost + 1, meter);
            self.assigned[t.lane] ^= bit;
            return fits;
        }
        true
    }
}

pub(super) fn fits(
    n: usize,
    steps: &[Step],
    dest: &[Destination],
    opening: &[Option<usize>; MAXL],
    keeps: usize,
    depth: [u8; MAXL],
    allowed: u32,
    rules: OrderRules,
    meter: &impl SearchBudget,
) -> bool {
    let last = steps.len() as u8;
    let mut starts = [[last; MAXL]; MAXL];
    let mut model = Stacks {
        n,
        steps,
        dest,
        rules,
        allowed,
        depth,
        colors: [[0; MAXL]; MAXL],
        color_id: [[0; MAXL]; MAXL],
        temps: [0; MAXL],
        targets: Vec::new(),
        order: Vec::new(),
        placed: Vec::new(),
        assigned: [0; MAXL],
    };
    for (i, d) in dest.iter().enumerate() {
        for pos in 0..height(d.lane) {
            model.colors[i][usize::from(ball(d.lane, pos) - 1)] |= 1 << pos;
        }
    }
    let left = allowed - depth.iter().copied().map(u32::from).sum::<u32>();
    let mut lost = 0;
    for (k, step) in steps.iter().enumerate() {
        let i = step.lane;
        let lane = dest[i].lane;
        let mut kept = keeps & (1 << i) != 0;
        let mut direct = 0u16;
        for pos in 0..height(lane) {
            let c = ball(lane, pos) - 1;
            kept &= c == ball(lane, 0) - 1;
            if !kept {
                starts[i][pos] = k as u8;
            }
            if step.open & (1 << c) != 0 {
                direct |= 1 << pos;
                continue;
            }
            model.temps[i] |= 1 << pos;
            let end = opening[usize::from(c)].unwrap_or(k);
            let mut choices = 0;
            for (z, d) in dest.iter().enumerate() {
                if (k as i8..=end as i8).contains(&d.rank)
                    || (allowed == 0 && d.safe[k..=end].contains(&0))
                {
                    continue;
                }
                if let Some(home) = d.home.filter(|_| d.rank < k as i8) {
                    let c = usize::from(home);
                    if (model.colors[i][c] & direct).count_ones() > left + u32::from(depth[c]) {
                        continue;
                    }
                }
                choices |= 1 << z;
            }
            if !kept && choices == 0 {
                model.assigned[i] |= 1 << pos;
                lost += 1;
                if lost > left {
                    return false;
                }
            } else {
                model.order.push(Temp {
                    lane: i,
                    pos,
                    end: end as u8,
                    choices,
                });
            }
        }
    }
    if rules == OrderRules::R4 {
        model.add_targets(keeps);
    }
    model.order.sort_unstable_by_key(|t| {
        (
            starts[t.lane][t.pos] == last,
            t.choices.count_ones(),
            std::cmp::Reverse(t.pos),
        )
    });
    model.search(
        starts,
        &[[0; MAXL]; MAXL],
        [0; MAXL],
        [0; MAXL],
        lost,
        meter,
    )
}
