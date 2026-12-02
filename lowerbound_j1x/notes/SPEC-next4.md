# G3（色ごとに H・β もまとめる）と、残る段取りの診断（SPEC）

場所: このディレクトリ。案は ref/G2_PROOF.md の「系」と ref/REVIEW-strengthen.md の「6 回目の案」。土台は ref/jnext3.py（max(M1, H, G2, Dig)）。

## やること
1. G3(P) = min_割り当て [置かない数 + Σ_c max(peak_c, |Π_c ∪ B_c|, H_c)] を jnext3.py の through_push に足す。B_c は段 k から家 c に割り当てた一時置きの最も高いものより下にある Y_k の c の玉を全段で集めた組（Π_c と元の位置で合わせる）。H_c は深さの罰の色 c の分。
   まず B1（RESULTS-next2.md の例）の同点の段取りで G3 が 2 になるかを確認。
2. 照合: max(M1, G3, Dig)、max(M1, H, G2, G3, Dig) を 4 色全代表（正規化 128,331 でよい）と 5 色 3,000 局面で。最短超過（1 件でも出たら反例と P・手順を載せ使わない）、平均差、上がった局面数。check_next3.py 型の独立列挙で小さい局面の一致も。
3. 診断: 最強版で d − LB ≥ 3 の 4 色局面について、LB を取る段取り（同点全部）と、各段取りの d − LB(P)（d(P) − LB(P) ではなく、局面の d との差）で並べる。罰の内訳（J、M1、H、G2、G3、Dig、どの色で出たか）つきの例を 8 個、d(P) の手順つきで RESULTS に。
4. RESULTS-next4.md にまとめ、Rust に入れる価値を推薦。

## 制約
この Mac では 2 プロセスまで。このディレクトリの中だけ（../colorsort_transpose は読むだけ）。rowscan_dfs* は開かない。git commit はしない。
