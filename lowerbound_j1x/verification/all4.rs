// Independent reverse BFS of all four-colour boards, quotient by lane and
// colour permutations. A lane is a sentinel 1 followed by two bits per ball.
use super::*;
use std::collections::HashSet;

struct Symmetry {
    perm: [[u16; 24]; 512],
    least: [u16; 512],
    minimizers: [u32; 512],
}

impl Symmetry {
    fn new() -> Self {
        let mut perm = [[0; 24]; 512];
        let mut index = 0;
        for a in 0..4 {
            for b in 0..4 {
                for c in 0..4 {
                    for d in 0..4 {
                        let rename = [a, b, c, d];
                        if rename.iter().fold(0u8, |m, v| m | (1 << v)) != 15 {
                            continue;
                        }
                        perm[1][index] = 1;
                        for x in 4..512 {
                            perm[x][index] = (perm[x / 4][index] << 2) | rename[x % 4];
                        }
                        index += 1;
                    }
                }
            }
        }
        assert_eq!(index, 24);
        let least = std::array::from_fn(|x| *perm[x].iter().min().unwrap());
        let minimizers = std::array::from_fn(|x| {
            (0..24)
                .filter(|&p| perm[x][p] == least[x])
                .fold(0, |m, p| m | (1 << p))
        });
        Self {
            perm,
            least,
            minimizers,
        }
    }

    fn candidates(&self, board: &[u16; 5]) -> u32 {
        let smallest = board
            .iter()
            .filter(|&&x| x != 1)
            .map(|&x| self.least[x as usize])
            .min()
            .unwrap();
        board
            .iter()
            .filter(|&&x| self.least[x as usize] == smallest)
            .fold(0, |m, &x| m | self.minimizers[x as usize])
    }

    fn renamed(&self, board: &[u16; 5], p: usize) -> u64 {
        let mut lanes = board.map(|x| self.perm[x as usize][p]);
        lanes.sort_unstable();
        lanes.into_iter().fold(0, |key, x| key << 9 | u64::from(x))
    }

    fn key(&self, board: &[u16; 5]) -> u64 {
        let mut candidates = self.candidates(board);
        let mut best = u64::MAX;
        while candidates != 0 {
            best = best.min(self.renamed(board, candidates.trailing_zeros() as usize));
            candidates &= candidates - 1;
        }
        best
    }

    fn multiplicities(&self, board: &[u16; 5], key: u64) -> (u64, u64) {
        let mut candidates = self.candidates(board);
        let mut stabilizer = 0;
        while candidates != 0 {
            stabilizer +=
                u64::from(self.renamed(board, candidates.trailing_zeros() as usize) == key);
            candidates &= candidates - 1;
        }
        let colors = 24 / stabilizer;
        let mut lanes = 120;
        let mut run = 1;
        for pair in board.windows(2) {
            if pair[0] == pair[1] {
                run += 1;
                lanes /= run;
            } else {
                run = 1;
            }
        }
        (colors, colors * lanes)
    }
}

fn unpack4(key: u64) -> [u16; 5] {
    std::array::from_fn(|i| ((key >> ((4 - i) * 9)) & 511) as u16)
}

fn puzzle(board: &[u16; 5]) -> State {
    let mut s = [0; MAXL];
    for (lane, &code) in s.iter_mut().zip(board) {
        let h = code.ilog2() / 2;
        for p in (0..h).rev() {
            *lane = push(*lane, (((code >> (2 * p)) & 3) + 1) as u8);
        }
    }
    s
}

#[test]
#[ignore = "exhaustive four-colour distance verification; see RESULTS-j1max.md"]
fn every_distance() {
    let k = kmax();
    eprintln!("J1X K={k} DEPTH={} STAY={} G2={} DIG={} G3={} order={:?}", depth_enabled(), stay_enabled(),
              global_mode().g2, global_mode().dig, global_mode().g3, global_mode().order);
    let sym = Symmetry::new();
    let goal = sym.key(&[1, 256, 341, 426, 511]);
    let mut seen = HashSet::<u64, std::hash::BuildHasherDefault<J1Hasher>>::default();
    seen.insert(goal);
    let mut layer = vec![goal];
    let (mut g, mut canonical, mut labelled, mut gap, mut tight) = (0, 0, 0, 0, 0);
    while !layer.is_empty() {
        let totals = layer
            .par_iter()
            .map(|&key| {
                let board = unpack4(key);
                let (colors, label) = sym.multiplicities(&board, key);
                let value = j1max_exact(&puzzle(&board), 4, k);
                assert!(value <= g, "J1max={value} d={g} board={board:?}");
                (
                    colors,
                    label,
                    colors * u64::from(g - value),
                    colors * u64::from(g == value),
                )
            })
            .reduce(
                || (0, 0, 0, 0),
                |a, b| (a.0 + b.0, a.1 + b.1, a.2 + b.2, a.3 + b.3),
            );
        canonical += totals.0;
        labelled += totals.1;
        gap += totals.2;
        tight += totals.3;
        eprintln!(
            "d={g} representatives={} total={} lane_sorted={canonical}",
            layer.len(),
            seen.len()
        );
        let mut next = vec![];
        for &key in &layer {
            let board = unpack4(key);
            for a in 0..5 {
                if board[a] == 1 || (a > 0 && board[a] == board[a - 1]) {
                    continue;
                }
                for b in 0..5 {
                    if a == b
                        || board[b] >= 256
                        || (b > 0 && b - 1 != a && board[b] == board[b - 1])
                    {
                        continue;
                    }
                    let mut child = board;
                    child[b] = (child[b] << 2) | (child[a] & 3);
                    child[a] >>= 2;
                    let k = sym.key(&child);
                    if seen.insert(k) {
                        next.push(k);
                    }
                }
            }
        }
        layer = next;
        g += 1;
    }
    // 70 labelled height vectors and 16!/(4!)^4 strings of balls.
    assert_eq!(labelled, 70 * 63_063_000);
    println!("representatives={} lane_sorted={canonical} labelled={labelled} violations=0 tight={tight} gap_sum={gap} max_goal_distance={}", seen.len(), g - 1);
}
