# lowerbound_j1x: T(7) = 78 の証明に使った強化版の下界

*English summary.* This crate is the exact source of `colorlb` that proved T(7) ≥ 78
(`prove 7 78`: no solution within 77 moves, 146,442,364 states, 313,234.5 s on 22 threads, disk version).
Together with the 78-move solution in `solutions/best.tsv` this gives **T(7) = 78**.
It extends the bound J/J1 of `../lowerbound` with the strengthened per-lane penalty J1X and its parts
DEPTH, STAY, G2, DIG, G3, ORD and R2. The proofs (Japanese) are in `proofs/`, the run in `runs/`, the log in
`../results/logs/prove7J1X_78.log`.

## 何が入っているか

| 場所 | 中身 |
|---|---|
| `src/` | 証明に使ったソースそのもの（`find src -name '*.rs' \| sort \| xargs shasum \| shasum` = `6278c0a1bb2bdf340a9c11750c0c4e96078a7b1d`） |
| `proofs/` | 各罰の健全さの証明。J1MAX（レーンごとの罰 pen_k）、DEPTH（深さの罰 H）、EXTSTAY（延長滞在 M1 = STAY）、G2（押しのけ入りの通しの割り当て、系 G3）、DIG（掘り出し）、ORDER（積む順の規則 ORD・R2）、ORDER_SEARCH（打ち切りと単調性） |
| `ref/` | Python の参照実装と照合の道具（`jnext*.py`、`jdepth.py`、`check_next*.py` など） |
| `verification/` | Rust 版と 4 色の全局面の最短距離との照合（`all4.rs`、K=3・5、ORD＋R2 で超過 0） |
| `runs/` | 実行の設定（`run78.sh`）、前半の層のやり直し（`recheck78.sh`）、実行の記録（`RUN_HISTORY.md`） |
| `notes/` | 開発中の計測と仕様のメモ |

証明の文書に出てくる `colorsort_j1max/ref/…` は作業用の写しでの名前で、ここでは `lowerbound_j1x/ref/…`・`lowerbound_j1x/proofs/…`、
`colorsort_j1max/lowerbound/src/…` は `lowerbound_j1x/src/…`、`colorsort_j1max/RESULTS-*.md` は `notes/` に当たる。

## 確かめたこと

- 各罰の証明（`proofs/`）。打ち切りの単調性は別の読み手が読み直し、反例はなかった（`ORDER_SEARCH_PROOF.md`）。
- Rust 版の打ち切り・罰の合成（max と和）・閾値・重複除去・ディスクの再開を証明と突き合わせて読み直した。誤って刈る箇所はなかった。
  指摘された証明文の 1 文（「全部出す」の場合の抜け、結論は同じ）は訂正済み（EXTSTAY・G2・DIG）。
- 4 色の全 1,561,821 代表で、下界が最短距離を超えた例は 0（`verification/`）。
- 7〜9 色の既知の最良解の上で、各局面の下界が残り手数を超えないこと（7 色 78・8 色 107・9 色 139 局面、失敗 0）。
- 実行は 4 回止めて再開した（`runs/RUN_HISTORY.md`）。古い実行ファイルで計算した g ≤ 12 の層は、このソースでやり直して層ごとの数が一致した（`../results/logs/recheck7J1X_78.log`）。

## 動かし方

```bash
cargo build --release --locked
bash runs/run78.sh        # ~/j1x で動かす前提のスクリプト。ディレクトリは書き換えて使う
```

`COLORLB_J1MIN=11` は子の深さ 10（g+1 ≥ 11）から J1・J1X を使う。`COLORLB_J1X_NODES` を超えた局面は刈らずに通す。
