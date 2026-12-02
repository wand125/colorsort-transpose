# G2（押しのけ入りの通しの割り当て）と Dig を Rust の J1X に入れる（SPEC）

場所: このディレクトリ。Rust は lowerbound/（現行 `COLORLB_J1X=1` `_DEPTH=1` `_STAY=1` で max(M1, H)）。
参照: RESULTS-next3.md と ref/ の G2・Dig の参照実装（4 色全局面・5 色 3,000 局面で max(M1, H, G2, Dig) の最短超過 0、4 色平均差 0.443→0.402、5 色 0.362→0.347）。

## やること
1. `COLORLB_J1X_G2=1`、`COLORLB_J1X_DIG=1` で、それぞれ max に加える。未指定時の値・速度は変えない。
2. 照合: Rust の正確値が参照実装と、4 色の無作為 4,096 件 ×2・5 色 3,000 件で完全一致。4 色全局面で最短超過 0。
3. 計測（RAYON_NUM_THREADS=2、交互に 3 回以上の中央値）: 6 色 B=52・53、7 色 B=71・72 で、STAY / +G2 / +DIG / +G2+DIG の状態数・時間。1 局面あたりの計算の重さが増える分も見る。
4. RESULTS-g2dig-rust.md にまとめ、7 色 B=78 に入れるべき組み合わせを推薦。

## 制約
このディレクトリの中だけ。rowscan_dfs* は開かない。git commit はしない。cargo -j 2。
