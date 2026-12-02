# G3 を Rust の J1X に入れる（SPEC）

場所: このディレクトリ。Rust は lowerbound/（現行 `COLORLB_J1X=1 _DEPTH=1 _STAY=1 _G2=1 _DIG=1`）。
参照: RESULTS-next4.md と ref/ の G3 参照実装（max(M1, G3, Dig) = max(M1, H, G2, G3, Dig)。4 色全局面・5 色 3,000 局面で最短超過 0、4 色平均差 0.402→0.361、5 色 0.347→0.308）。証明は ref/G2_PROOF.md の「系」。

## やること
1. `COLORLB_J1X_G3=1` で G3 を max に加える（G2 の割り当て探索を共用し、色ごとに max(peak_c, |Π_c ∪ B_c|, H_c) を足す形）。未指定時の値・速度は変えない。
2. 照合: Rust の正確値が参照実装と 4 色無作為 4,096×2・5 色 3,000 件で完全一致。4 色全局面で最短超過 0。
3. 計測（RAYON_NUM_THREADS=2、交互に 3 回以上の中央値）: 6 色 B=52・53、7 色 B=71・72 で、G2+DIG と G2+DIG+G3 の状態数・時間・1 状態あたりの時間。
4. RESULTS-g3-rust.md にまとめる。

## 制約
このディレクトリの中だけ。rowscan_dfs* は開かない。git commit はしない。cargo -j 2。
