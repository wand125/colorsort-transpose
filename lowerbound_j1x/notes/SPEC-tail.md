# 重い局面の見える化と、節点上限の改善（SPEC）

対象は `lowerbound/`（Rust、`colorlb prove N B`）。どの機能も環境変数で有効にし、既定の動作と速度は変えない。

## 1. 1 局面ごとの時間の度数と、遅い局面の書き出し（`COLORLB_STATE_HIST=1`）

- ディスク版の finish（`src/disk.rs` の filter_batch の par map）で、各候補状態の判定にかかった時間を測る。
  - 度数の区分: 1 ms 未満、〜10 ms、〜100 ms、〜1 s、〜10 s、10 s 超。
  - スレッドごとの度数を atomic に足す。
  - 既存の `COLORLB_PROGRESS_SECS` の progress 行の末尾に、`hist=a/b/c/d/e/f` として足す。
- `COLORLB_SLOW_SECS=x`（既定 10）: x 秒を超えた局面は、局面の文字列（既存の表示関数で、なければ key を 16 進）と秒数を stderr に 1 行で出す。形式は `slow g=.. secs=.. state=..`。
- メモリ版（ディスクを使わない経路）にも、同じ計測があればよい。必須ではない。
- 無効のときは、時刻の取得を一切しないこと（ホットパス）。

## 2. 見積もりの道具（`colorlb sample N B FILE K`）

- ディスク版の層ファイル（`COLORLB_DISK` の下の、ある層の状態列）から、無作為に K 個（種は固定で引数でも可）の状態を取り、本番と同じ判定を 1 スレッドで 1 つずつ行う。
  - 各状態について、秒数と通った／刈ったを出す。
  - 最後に、度数・平均・最大・合計を出す。
- 層ファイルの形式は `src/disk.rs` を読んで合わせる。

## 3. 節点上限で打ち切った結果を共有表に書く（`COLORLB_J1X_NODES` と `COLORLB_J1X_MEMO_EXHAUSTED=1`）

- いまは、`COLORLB_J1X_NODES` で打ち切った局面は「通った」（刈らない）とされる。しかし共有の表（memo）に書かれないので、同じ局面を別のスレッドが掘り直し、かえって遅くなる。
- 打ち切った局面を、通ったものとして表に書く。刈らない方向なので健全。
  - 表のキーと値の意味をよく読み、「打ち切りで通った」が後で「J1X が真に通った」と誤って使われ、別の判定を強めることがないようにする。
  - 必要なら別の表、または印つきの値にする。
- 健全性の議論を `SPEC-tail-notes.md` に短く書く。

## 試験（この Mac では 2 スレッドまで。`CARGO_BUILD_JOBS=2 nice -n 10`、`RAYON_NUM_THREADS=2`）

- 本番の環境変数は次のとおり。
  ```
  COLORLB_JOINT=1 COLORLB_J1=1 COLORLB_J1SHARE_MIN=7 COLORLB_J1X=1 COLORLB_J1X_DEPTH=1 COLORLB_J1X_STAY=1 COLORLB_J1X_G2=1 COLORLB_J1X_DIG=1 COLORLB_J1X_G3=1 COLORLB_J1X_ORD=1 COLORLB_J1X_R2=1 COLORLB_J1MIN=11
  ```
  zsh では `env $E` が分割されないので、`bash -c` を使う。
- 7/72（961 状態）と 7/73（6,994 状態）で、どの機能を有効にしても状態数が変わらないこと。
  - 3 は、`NODES` を小さく（例 2000）しても状態数が上限なしより多いか同じであること（刈らない方向）。
  - 時間は、`MEMO_EXHAUSTED` の有無で比べる。
- ディスク版（`COLORLB_DISK=dir`）で 7/73 を回し、hist が出ること。sample が層ファイルを読めること。
- 既定（何も有効にしない）で、7/73 の時間が前と ±1% 以内であること。3 回の中央値で比べる。
- 長い計算（数分以上）はこの Mac で走らせない。
- `src/j1max.rs` には、`COLORLB_J1X_PORDER=mixed` を入れたばかり。消さないこと。
- git commit はしない（ここは git ではない）。結果を `RESULTS-tail.md` に書く。
