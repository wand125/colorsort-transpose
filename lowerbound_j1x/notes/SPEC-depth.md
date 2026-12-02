# 深さの補題 pen_depth の参照実装と照合（SPEC）

場所: このディレクトリ（colorsort_j1max/）。Python 参照は ref/（joint.py の J、jhcap.py の J1max、jhgap.py は jhcap に差の書き出しを足したもの）。
案の内容は ref/REVIEW-strengthen.md の「追加案（2 回目）」。J・J1・J1max の定義と証明は ref/J1MAX_PROOF.md と ../colorsort_transpose/LOWER_BOUND_PROOF.md（読むだけ）。
データ: lowerbound/j1ref/pl4.txt（4 色の全 128,331 局面、行は「d J J1 レーン / レーン / …」、下から上）、pl5.txt（5 色 3,000 局面）。ref/gap4.tsv・gap5.tsv（差、d、J、J1、J1max、元の行）。

## やること
1. ref/jdepth.py: J の段取り P を列挙する既存の仕組み（joint.py / jhcap.py の bounds）に、pen_depth(P) = Σ_c max_h (D_c(h) − h)⁺ を足した下界を作る。
   - D_c(h): 段取り P で「直行」（色 ∈ O_j、J の数え 1）とされた色 c の玉のうち、元の高さ（底=1）≤ h のものの数。h の範囲は 1..N−r_c−1（r_c は P で色 c の家として残した底の連続の長さ、空レーンを家にするなら 0。安全側の読み）。
   - 出力する下界: (i) J+depth = min_P (J(P) + pen_depth(P))、(ii) J1max+depth = min_P (J(P) + max(max_k pen_k(P), pen_depth(P)))、(iii) 和の版 = min_P (J(P) + max_k pen_k(P) + pen_depth(P))（健全性は未証明。超過が出るかを見るため）、(iv) 一時置きの罰だけとの和（レビューの「足してよい見込み」の版）が切り出せるなら。
2. 照合: N=4 全局面と N=5 の 3,000 局面で、各版の「最短手数 d を超えた件数」と平均差・分布。超過が出たら局面を列挙。
   - この Mac では 2 プロセスまで。N=4 全局面が重ければ無作為 20,000 件で止め、全件用のコマンドを RESULTS に書く（全件はこちらで別機で回す）。
3. 診断: 差（d − J1max）≥ 3 の N=4 局面について、pl4.txt の d を使って最短手順を 1 本たどり（各手で d が 1 減る隣へ）、その手順から段取り P*（片付けた順、残したレーン、家の色）を読み取って、差を「J(P*) − J」と「d − J(P*)」に分ける。pen_depth が後者をどれだけ説明するかを表に。レーンの並べ替えでの同一視に注意（pl4 の局面はレーン順を正規化しているはずなので、隣の局面も同じ正規化をして引く）。
4. RESULTS-depth.md に、実装の説明、照合表、診断表、次の案（Rust に入れる価値があるか、どの版か）をまとめる。

## 制約
- 作業はこのディレクトリの中だけ。../colorsort_transpose は読むだけ（書かない）。rowscan_dfs* などは開かない。
- 計算は 2 プロセスまで、小さく。git commit はしない。
