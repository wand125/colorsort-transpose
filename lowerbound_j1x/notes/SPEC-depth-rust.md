# 深さの罰を Rust の J1max に入れる（SPEC）

場所: このディレクトリ（colorsort_j1max/）。Rust は lowerbound/（src/j1max.rs・main.rs・disk.rs）。J1max の環境変数は `COLORLB_J1X=1`（`_K`・`_NODES`）に改名済み（`COLORLB_J1MAX` は旧来の J1 の深さ上限なので触らない）。
参照: RESULTS-depth.md と ref/jdepth.py の版 (ii)「J(P) + max(M, H)」（M = max_k pen_k(P)、H = pen_depth(P) = Σ_c max_h (D_c(h) − h)⁺、h は 1..N−r_c−1）。4 色全局面・5 色 3,000 局面で最短超過 0、J1max より差の平均が 4 色 0.557→0.505、5 色 0.522→0.429。

## やること
1. `COLORLB_J1X_DEPTH=1`（J1X=1 と併用）で、J1max の段取りごとの値を J(P) + max(M, H) にする。既定（未指定）の値・速度は変えない。
2. 照合: Rust の正確値（j1max-file）が ref/jdepth.py の (ii) と、4 色の無作為 4,096 件 ×2 と 5 色 3,000 件で完全一致。4 色の全局面で最短超過 0。
3. 計測（この Mac で RAYON_NUM_THREADS=2 まで。別の codex 作業が並走している可能性があるので、計時は同じ時間帯で交互に、3 回以上の中央値）: 5 色 B=36・37、6 色 B=52・53、7 色 B=71・72 で J+J1、+J1X、+J1X+DEPTH の状態数・時間。
4. RESULTS-depth-rust.md にまとめる（実装、照合、計測表、7 色 B=78 への見積もり）。

## 制約
- このディレクトリの中だけ。../colorsort_transpose は読むだけ。rowscan_dfs* などは開かない。git commit はしない。
