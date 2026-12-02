# 積む順の規則 R1・R3・R5・R2（と R4）を Rust の J1X に入れる（SPEC）

場所: このディレクトリ。Rust は lowerbound/（現行 `COLORLB_J1X=1 _DEPTH=1 _STAY=1 _G2=1 _DIG=1 _G3=1`）。
参照: RESULTS-next5.md と ref/jnext5.py（累積版。4 色全局面・5 色 3,000 局面で最短超過 0。5 色平均差 G3 0.308 → R1R3R5 0.243 → +R2 0.171 → +R4 0.171）。

## やること
1. `COLORLB_J1X_ORD=1`（R1・R3・R5）、`COLORLB_J1X_R2=1`、`COLORLB_J1X_R4=1` をそれぞれ G3 の割り当て探索に入れる。未指定時の値・速度は変えない。
2. 照合: Rust の正確値が jnext5.py と 4 色無作為 4,096×2・5 色 3,000 件で完全一致（各累積版）。4 色全局面で最短超過 0。
3. 計測（RAYON_NUM_THREADS=2、交互に 3 回以上の中央値）: 6 色 B=52・53、7 色 B=71・72 で、G3 / +ORD / +ORD+R2 / +ORD+R2+R4 の状態数・時間・1 状態あたりの時間。
4. RESULTS-order-rust.md にまとめ、7 色 B=78 の本番に入れる組み合わせを推薦。

## 制約
このディレクトリの中だけ。rowscan_dfs* は開かない。git commit はしない。cargo -j 2。
