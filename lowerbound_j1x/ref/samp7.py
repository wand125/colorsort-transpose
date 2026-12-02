"""N 色で、B を固定した証明探索の層を標本で追い、J1 を通った状態のうち J1max（k ≤ KMAX）で落ちる割合を層ごとに測る。
使い方: python3 samp7.py N B KMAX 標本数 [seed]"""
import sys, os, random, time
n, B, KMAX, M = map(int, sys.argv[1:5]); seed = int(sys.argv[5]) if len(sys.argv) > 5 else 1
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
    g["HCAP"] = False; g["OCC"] = False
    b0 = g["bounds"](L)[0]
    g["HCAP"] = True; g["OCC"] = True
    b1 = g["bounds"](L)[KMAX]
    return b0, b1
if __name__ == "__main__":
    random.seed(seed)
    init = tuple(sorted([()] + [tuple(range(1, n + 1))] * n))
    layer = [init]; prev = set(); cur = {init}
    with mp.get_context("fork").Pool(int(os.environ.get("PROCS", "6"))) as pool:
        for gg in range(B):
            t0 = time.time()
            cand = {t for s in layer for t in succ(s)} - cur - prev
            cand = list(cand)
            vals = pool.map(lbv, cand, chunksize=4)
            ok1 = [t for t, v in zip(cand, vals) if gg + 1 + v[0] <= B - 1]
            okm = sum(1 for t, v in zip(cand, vals) if gg + 1 + v[0] <= B - 1 and gg + 1 + v[1] > B - 1)
            print(f"g={gg+1} 候補 {len(cand)} J1通過 {len(ok1)} うちJ1maxで落ちる {okm} ({okm/max(1,len(ok1)):.3f}) {time.time()-t0:.0f}s", flush=True)
            if not ok1: break
            prev = cur; cur = set(ok1)
            layer = random.sample(ok1, min(M, len(ok1)))
