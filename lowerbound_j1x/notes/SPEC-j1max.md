# J1max を Rust の証明探索に入れる（SPEC）

場所: このディレクトリ `colorsort_j1max/`（作業用の写し）。`lowerbound/` は本体 `colorlb` の写し、`ref/` は Python の参照実装と証明。
本体のディレクトリ（../colorsort_transpose 以下）には触らない。`rowscan_dfs*` などほかのディレクトリも開かない。

## 背景

- `colorlb prove N B` は層ごとの幅優先探索で、局面 s を g + h(s) ≤ B−1 のときだけ残す。h は下界。
  いまの最強は `COLORLB_JOINT=1`（J）＋ `COLORLB_J1=1`（J1、`lowerbound/src/main.rs` の `j1_le` / `j1_le_inner` / `j1_exact` / `j1_ok` 周辺。共有キャッシュ `COLORLB_J1SHARE_MIN`）。
- J1max は J1 を強めた下界。定義と証明は `ref/J1MAX_PROOF.md`、参照実装は `ref/jhcap.py`（`HCAP=1 OCC=1`、`KMAX` は k の上限、`joint.py` の J を使う）。
  J1max = min over J の段取り P（J の費用(P) + max_{k ≤ KMAX} pen_k(P)）。k=1 のとき J1（に家の容量の分け合いを足したもの）。
- Python では N=7 で 1 局面に数分かかり、効果が測れない。N=5 では証明探索の状態数が J1 比 13% 減。目標は 7 色 B=78 の状態数と時間を減らすこと。

## やること

1. `COLORLB_J1MAX=1`（と `COLORLB_J1MAX_K=3` などで KMAX）で有効になる下界 `j1max_le(s, n, thr) -> bool`（「下界 ≤ thr か」を判定、枝刈りできる場面で早く打ち切る）を Rust で実装し、`j1_ok` の後段（J1 が通した局面だけに課す）として証明探索に入れる。メモリ版 prove とディスク版（`src/disk.rs` の finish_layer の J1 判定と同じ場所）の両方。
   - J1 の既存の探索（段取りの列挙、上界での打ち切り、キャッシュ）をできるだけ再利用し、pen_k の計算を足す形にする。k ごとの pen_k は家ごとの割り当て最小化（小さな DP か貪欲＋証明つき）で。
   - 予算超過時は「通す」（枝刈りしない）側に倒す。健全性を最優先。
2. 正しさの照合（必須）:
   - `ref/jhcap.py` と同じ値を返すか: N=4 の全局面（または大きな無作為標本）と N=5 の無作為 3,000 局面で、Rust の J1max 正確値（`j1max_exact`）と Python の値が完全一致すること。Python 側は N=4〜5 なら速い。照合用の局面列とスクリプトを `verification/` に。
   - 最短手数を超えないこと: N=4 全局面（既存の最短手数データがあれば使う。なければ BFS で作る）で違反 0。
   - prove の結果（T ≥ B か解あり）が J1 のみの場合と変わらないこと（4〜6 色の既知の値で）。
3. 計測（この Mac で RAYON_NUM_THREADS=4 まで、小さい問題だけ）:
   - 5 色 B=36〜37、6 色 B=52〜53、7 色 B=70〜72 で、J+J1 と J+J1+J1max（KMAX=2,3）の状態数・時間。
   - 7 色の局面標本（7 色 B=72 の各層から無作為に）で、J1 を通ったのに J1max で落ちる割合と、1 局面あたりの J1max の時間。
4. 既定（J1MAX 未指定）の動作と速度を変えない（±1%、前後計測）。値も変えない。

## 成果物

- 変更したソースと追加テスト（`cargo test --release` が通る）。
- `RESULTS-j1max.md`: 実装の説明、照合結果、計測表、7 色 B=78 への効果の見積もり（状態数が何割減り、時間がどう変わるか）、限界と次の案（例: Σ_k pen_k を健全にする条件、need の改善）。
- git の commit はしない。
