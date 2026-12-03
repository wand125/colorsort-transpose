# Ball-sort transposition: shortest solutions for N colours in N+1 tubes

日本語: [README.ja.md](README.ja.md)

Website: <https://wand125.github.io/colorsort-transpose/> — overview, paper ([English](https://wand125.github.io/colorsort-transpose/paper.html), [日本語](https://wand125.github.io/colorsort-transpose/paper.ja.html)), [data](https://wand125.github.io/colorsort-transpose/data.html) and an [animated replay](https://wand125.github.io/colorsort-transpose/play.html) of the solutions.

Computer-assisted results on a ball-sort ("colour sort") puzzle from one fixed starting position:
exact optimal move counts for up to 7 colours, a general lower bound, verified upper bounds for up to 24 colours,
and the code that produced them.

## The problem

- N colours, N balls of each colour, N+1 tubes ("lanes") of capacity N.
- Start: lane 0 is empty; each of lanes 1..N holds the colours 1, 2, …, N from bottom to top.
- A move takes the top ball of one lane and puts it on any other lane that is not full. There is no colour restriction.
- Goal: every lane is empty or holds N balls of one colour. T(N) is the minimum number of moves.

Every row of the starting position is monochrome and the goal makes every column monochrome,
so this is a "transposition" of N stacks using one spare stack.

## Results

<!-- bounds:start -->
| N | lower bound | upper bound | status | (2N−1)(N−1) |
|---|---|---|---|---|
| 2 | 3 | 3 | **exact** | 3 |
| 3 | 10 | 10 | **exact** | 10 |
| 4 | 21 | 21 | **exact** | 21 |
| 5 | 36 | 36 | **exact** | 36 |
| 6 | 55 | 55 | **exact** | 55 |
| 7 | 78 | 78 | **exact** | 78 |
| 8 | 95 | 106 | open | 105 |
| 9 | 119 | 139 | open | 136 |
| 10 | 145 | 177 | open | 171 |
| 11 | 175 | 222 | open | 210 |
| 12 | 208 | 267 | open | 253 |
| 13 | 245 | 329 | open | 300 |
| 14 | 285 | 387 | open | 351 |
| 15 | 328 | 456 | open | 406 |
| 16 | 374 | 525 | open | 465 |
| 17 | 423 | 611 | open | 528 |
| 18 | 475 | 694 | open | 595 |
| 19 | 530 | 790 | open | 666 |
| 20 | 588 | 911 | open | 741 |
| 21 | 649 | 1019 | open | 820 |
| 22 | 713 | 1113 | open | 903 |
| 23 | 780 | 1265 | open | 990 |
| 24 | 850 | 1413 | open | 1081 |
<!-- bounds:end -->

The source of this table is [bounds.tsv](bounds.tsv). The last column is the quadratic that fits the exact values; it is a guide, not a claim.

- **Exact values.** T(2..6) = 3, 10, 21, 36, 55. The values for N ≤ 5 were known from exhaustive search (see Prior work).
  T(6) = 55 is established here: a 55-move solution exists, and a pruned breadth-first search with an admissible
  lower bound shows that no solution of 54 moves or fewer exists (4.7 million states).
- **Seven colours.** T(7) = 78: the 78-move solution is optimal. A pruned search with the strengthened bound J1X
  ([lowerbound_j1x/](lowerbound_j1x/), each part proved in `lowerbound_j1x/proofs/`) shows that no solution of 77 moves or fewer exists
  (146 million states). T(N) = (2N − 1)(N − 1) holds for every N ≤ 7.
- **Eight to ten colours.** 95 ≤ T(8) ≤ 106, 119 ≤ T(9) ≤ 139 and 145 ≤ T(10) ≤ 177; the lower bounds come from the same pruned search, and the upper bounds are explicit solutions.
- **General lower bound.** T(N) ≥ (3N² − N − 4)/2 for all N.
- **Upper bounds.** Every upper bound in the table comes with an explicit move sequence in [solutions/](solutions/).
  For N = 9, 10, 11 they come from beam search followed by re-optimisation of solution tails. The 8-colour solution (106) comes from the pour-based beam search (pour.rs, width 10^6, seed 2);
  it matches, but does not improve, an earlier unpublished computation by the author. The earlier 12-colour record (272) was found by a search over macro-moves;
  the parallel reimplementation of the pour-based beam with width 10^6 gives 270, 269 with another seed, and 268 after re-solving its 60-move windows with a beam. Both replay correctly. The 13- and 14-colour bounds (329, 387) come from the same pour-based beam search that found the 12-colour solution (widths 10^4 and 3·10^4; different random seeds for tie-breaking). For N = 15…24 the bounds come from a construction (complete the upper half of the colours
  greedily, pouring two half-emptied lanes together to free a lane), then either a beam search on the remaining half or a replay of a known
  solution for half as many colours on its top layer followed by beam search. For N = 16 re-solving the tail with a beam of 10^6 states per layer shortened the constructed 646-move solution to 643, and joining this with SAT window re-solves (646 → 635) at the common position that minimises the total gives 632 (and long-window beam re-solves 613; the pour-based beam with width 10^4 gives 613 directly and 611 after window re-solves, and with width 3·10^4 it gives 562 (560 after 48-move window re-solves); the parallel reimplementation with width 10^5 gives 541 (538 after 48-move window re-solves), and 525 with re-tuned evaluation weights; for N = 17 the pour-based beam with width 2000 gives 715 and with width 3·10^4 gives 677 (the parallel reimplementation gives 657 with width 10^5 and 650 with width 2·10^5, and 625 with width 10^5 and re-tuned evaluation weights), shorter than the construction's 743, for N = 18 the parallel reimplementation with width 10^5 gives 757, and 719 with re-tuned evaluation weights, against the construction's 863, for N = 19 it gives 998 (the parallel reimplementation gives 900 with width 10^5, 883 with width 2·10^5, and 853 with width 10^5 and re-tuned evaluation weights) against 1004, for N = 20 the parallel reimplementation with width 10^5 gives 1027 (992 with re-tuned evaluation weights) against the construction's 1157, and for N = 21 1302 (1129 with the parallel reimplementation) against 1336; for N = 22, 23 and 24 the parallel reimplementation gives 1355, 1568 and 1672 against the construction's 1477, 1632 and 1873), and for N = 15 checking every 12-move window with a SAT solver for a shorter equivalent sequence shortened 547 to 536; joined with a beam re-solve of the tail (547 → 543) this gives 532, and a further tail re-solve gives 531; the pour-based beam search (width 3·10^4) then gave 483 directly, re-solving its tail gave 482, and a parallel reimplementation with width 10^5 gave 468, and 457 with re-tuned evaluation weights. The values for N ≥ 13 are rough.
- **Growth.** T(N) = Θ(N²) follows from Szegedy and Yu (see Prior work). The constant is open:
  the lower bound gives 1.5, and the fitted quadratic would give 2.

## Lower bounds

[LOWER_BOUND_PROOF.md](LOWER_BOUND_PROOF.md) (in Japanese) defines three bounds and proves that each never exceeds the true distance from any state.

- **h + D.** h counts balls that must move at least once. D bounds the number of balls that must move at least twice:
  a ball moves exactly once only if it goes straight to the final lane of its colour, and a lane cannot serve as a final lane
  until the balls that have to leave it have left.
- **h + D′.** Same argument, but the final lane of each colour is fixed once for the whole solution.
- **J.** Minimises (balls that move) + (balls that move at least twice) jointly over one consistent choice of final lanes,
  and stops treating finished lanes as free.

Checked against exact distances: no violation on all 37.45 million states for N = 4. The mean gap between J and the true distance there is 0.92.
With J, the search that proves T(6) ≥ 55 visits 4.7 million states; with h + D the search for T(6) ≥ 52 alone visited 325 million.
The logs of the deciding runs are `results/logs/prove6J_55_final.log` (T(6) ≥ 55) `results/logs/prove7J_77.log` (T(7) ≥ 77, with the bound J1), `results/logs/prove7J1X_78.log` (T(7) ≥ 78, with the bound J1X; run history in `lowerbound_j1x/runs/RUN_HISTORY.md`), `results/logs/prove8J_95.log` (T(8) ≥ 95) , `results/logs/prove9J_119.log` (T(9) ≥ 119) `results/logs/prove10J_145.log` (T(10) ≥ 145) and `results/logs/prove11J_175.log` (T(11) ≥ 175).

## Verify

```
python3 tools/verify_all.py
```

replays every stored solution from the starting position, checks that it reaches the goal with the stated number of moves,
and checks the upper bounds in `bounds.tsv` against them. Solutions are strings in base 36, two characters (from, to) per move.

The lower-bound searches are in `lowerbound/` (Rust):

```
cd lowerbound && cargo build --release
./target/release/colorlb check 4                      # compare the bound with exact distances on all states, N = 4
COLORLB_JOINT=1 ./target/release/colorlb prove 6 55   # no solution with at most 54 moves, so T(6) ≥ 55
```

## Layout

| Path | Contents |
|---|---|
| `bounds.tsv` | Lower and upper bounds for N = 2…24 with their sources |
| `solutions/` | Best known move sequences |
| `LOWER_BOUND_PROOF.md` | Proofs for h + D, D′ and J |
| `lowerbound/` | Lower bounds, pruned breadth-first proof search, A* from arbitrary states |
| `beam/` | Beam search for upper bounds (Rust, rayon); `big` handles up to 24 colours |
| `tools/` | Verification, the construction for large N, re-optimisation of solution tails, Python prototypes of D′ and J |
| `learn/` | Exact distances for N = 4 and a band of states for N = 5, used to test bounds and evaluation functions |
| `results/` | Search results and proof logs |
| `docs/` | The website (GitHub Pages). `python3 tools/build_site.py` regenerates its tables and data from `bounds.tsv` and `solutions/` |
| `archive/` | Earlier versions of the beam search |

## Prior work

- An anonymous page, <https://piles-five.vercel.app/>, treats the same problem as "matrix transposition", gives 3, 10, 21, 36 for N ≤ 5
  by exhaustive search, and conjectures (2N−1)(N−1) from a quadratic fit.
- M. Szegedy and J. Yu, "Rubik Tables and Object Rearrangement", arXiv:2002.04979: n stacks of depth d with one empty stack can be
  rearranged in O(nd) moves (for d ≤ n^(m/2), m constant), which gives T(N) = Θ(N²). No explicit small constant, and the lower bound there is Ω(nd).
- T. Ito et al., "Sorting Balls and Water: Equivalence and Computational Complexity", FUN 2022 (arXiv:2202.09495), and related work
  study versions where a ball may only be placed on a ball of the same colour.

- The same move rule appears in NOIP 2020 problem 移球游戏 (Luogu P7115: n+1 stacks of capacity m, at most 820,000 moves, no minimisation)
  and in a 2020 Mathematics Stack Exchange question (question 3592393) asking for the minimum in general; ICPC 2026 Asia Japan online first round,
  problem H, asks for the exact minimum with an unbounded side area. Althaus et al. (SoCS 2025) show NP-hardness of minimising moves for a variant
  with coloured tubes; Geft (ESA 2026, arXiv:2606.06686) shows stack rearrangement NP-hard; the container pre-marshalling literature
  (e.g. van Brink and van der Zwaan, arXiv:1406.7107) treats rearrangement into a fixed target layout. (2N−1)(N−1) is OEIS A014105(N−1).

We did not find the general lower bound, T(6), or bounds for N ≥ 7 in the literature. Corrections are welcome.

## License

MIT. See [LICENSE](LICENSE).
