# 案 1（延長滞在）を Rust の J1X に入れる（SPEC）

場所: このディレクトリ。Rust は lowerbound/（src/j1max.rs ほか）。現行: `COLORLB_J1X=1`（K=3 既定）＋`COLORLB_J1X_DEPTH=1` で版 (ii) max(M, H)。
参照: RESULTS-next.md の「案1」の節と ref/jnext.py（max(M1, H)。4 色全局面・5 色 3,000 局面で最短超過 0、平均差 4 色 0.505→0.443、5 色 0.429→0.362）。

## やること
1. `COLORLB_J1X_STAY=1` で M を M1 に差し替える（家の費用 = β + max_{μ=k..各 m_x} (T(μ) + D_c(μ) − β − cap_c)⁺、家が開かない色は m_x = k）。K は罰の出発段 k の本数だけを制限し、μ は K を越えて各 m_x まで見る。未指定時の値・速度は変えない。
2. 照合: Rust の正確値（j1max-file、STAY と DEPTH 有効）が ref/jnext.py と、4 色の無作為 4,096 件 ×2・5 色 3,000 件で完全一致（K=3 と全レーン）。4 色全局面で最短超過 0。
3. 計測（RAYON_NUM_THREADS=2 まで、同じ時間帯で交互に 3 回以上の中央値）: 5 色 B=36・37、6 色 B=52・53、7 色 B=71・72 で、DEPTH と DEPTH+STAY の状態数・時間。
4. RESULTS-extstay-rust.md にまとめる。

## 制約
このディレクトリの中だけ。../colorsort_transpose は読むだけ。rowscan_dfs* は開かない。git commit はしない。cargo -j 2。
