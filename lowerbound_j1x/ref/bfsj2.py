"""証明探索（レーンの並べ替えで同一視）の状態数を、J1（今の定義）と J1max（家の空きを分け合う、k ≤ KMAX の最大）で比べる。
使い方: HCAP=1 OCC=1 python3 bfsj2.py N B KMAX"""
import sys, os
n, B, KMAX = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
here = os.path.dirname(os.path.abspath(__file__))
sys.argv = ["x", "/dev/null", str(n), str(KMAX)]
src = open(os.path.join(here, "jhcap.py")).read().split("if __name__")[0]
g = {"__file__": os.path.join(here, "jhcap.py")}
exec(src, g)
import multiprocessing as mp
def succ(s):
    for a in range(n + 1):
        if not s[a]: continue
        for b in range(n + 1):
            if a == b or len(s[b]) >= n: continue
            t = list(s); t[a] = s[a][:-1]; t[b] = s[b] + (s[a][-1],); yield tuple(sorted(t))
def lbv(k):
    L = [list(x) for x in k]
    hc = g["HCAP"]
    g["HCAP"] = False; g["OCC"] = False
    b0 = g["bounds"](L)[0]
    g["HCAP"] = True; g["OCC"] = True
    b1 = g["bounds"](L)[KMAX]
    g["HCAP"] = hc
    return b0, b1
init = tuple(sorted([()] + [tuple(range(1, n + 1))] * n))
for mode in (0, 1):
    seen = {init}; layer = [init]; tot = 1
    with mp.get_context("fork").Pool(int(os.environ.get("PROCS", "8"))) as pool:
        for gg in range(B):
            cand = []
            for s in layer:
                for t in succ(s):
                    if t not in seen: seen.add(t); cand.append(t)
            vals = pool.map(lbv, cand, chunksize=20)
            layer = [t for t, v in zip(cand, vals) if gg + 1 + v[mode] <= B - 1]
            tot += len(layer)
            if not layer: break
    print(f"N={n} B={B} {'J1max' if mode else 'J1'}: 状態 {tot}", flush=True)
