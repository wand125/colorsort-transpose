"""J1 を k 番目に片付けるレーンへ一般化し、J1max = min over plans (J の費用 + max_k pen_k) を調べる。
pen_k: レーン L_k の一時置き（色 ∉ O_k）の置き場所の費用。家は O_k の色（最初の家 + 先に片付けたレーン）、
空きは家でない空きレーン + 何も開かずに片付けたレーン、未片付けのレーン j>k は p_j を O_j∖O_k で数える。
使い方: python3 jsecond.py PLFILE N KMAX [件数]   PLFILE の行: d J J1 lane / lane / ...
出力: 違反数と、d − 下界 の分布（J、J1、J1max）"""
import sys, itertools, os
from collections import Counter
from functools import lru_cache
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from joint import J
HCAP = os.environ.get('HCAP') == '1'
OCC = os.environ.get('OCC') == '1'
n = int(sys.argv[2]); KMAX = int(sys.argv[3]); LIM = int(sys.argv[4]) if len(sys.argv) > 4 else 10**9

def pen(L, seq, k, O0, home0, e_idx_nonhome):
    if len(seq) <= k: return 0
    ix, act, c0, O = seq[k]; l = L[ix]
    if act == 'k':
        r = 1
        while r < len(l) and l[r] == l[0]: r += 1
        out = l[r:]
    else: out = l
    order = list(reversed(out))
    turn = {}; opened_at = {}
    for t, (jx, a, c, OO) in enumerate(seq):
        turn[jx] = t
        if c is not None: opened_at.setdefault(c, t)
    temps = [x for x in order if x not in O]
    if not temps and not HCAP: return 0
    below_cnt = [Counter(y for y in order[p + 1:] if y in O) for p, x in enumerate(order) if x not in O]
    homes = []; hcap = []
    for c, hx in home0.items():
        if HCAP or n - len(L[hx]) > 0: homes.append(c); hcap.append(n - len(L[hx]))
    buf = n * len(e_idx_nonhome)
    occ = Counter()  # 先に片付けたレーンから家へ直行する玉（最後の手でなければ +1）
    for m in range(k):
        jx, a, c, OO = seq[m]
        lm = L[jx]
        r = 1
        while r < len(lm) and lm[r] == lm[0]: r += 1
        for y in (lm[r:] if a == 'k' else lm):
            if y in OO: occ[y] += 1
        if a == 'k':
            if HCAP or n - r > 0: homes.append(c); hcap.append(n - r)
        elif c is not None: homes.append(c); hcap.append(n)
        else: buf += n
    ulanes = []
    for t in range(k + 1, len(seq)):
        jx, a, c, Oj = seq[t]
        if L[jx]: ulanes.append((jx, L[jx], Oj))
    def ucost(u, xs):
        jx, l, Oj = ulanes[u]
        cst = sum(1 for x in xs if not (opened_at.get(x, 10**9) < turn[jx]))
        need = len(xs) - (n - len(l))
        if need > len(l): return 10**9
        if need > 0: cst += sum(1 for y in l[len(l) - need:] if y in Oj and y not in O)
        return cst
    if HCAP:
        # 直行する c の玉の総数（このレーンから出る玉のうち色 ∈ O）
        dtot = Counter(y for y in order if y in O)
        @lru_cache(None)
        def go2(i, cnt, first, bc, us):
            if i == len(temps):
                tot = sum(ucost(u, us[u]) for u in range(len(ulanes)))
                for h, c in enumerate(homes):
                    t = cnt[h]
                    if t > 0:
                        ch = below_cnt[first[h]].get(c, 0); u_ = dtot[c] - ch
                    else:
                        ch = 0; u_ = dtot[c]
                    tot += ch + max(0, t + u_ + (occ[c] if OCC else 0) - hcap[h])
                return tot
            x = temps[i]
            b = 1 + go2(i + 1, cnt, first, bc, us)
            if bc > 0: b = min(b, go2(i + 1, cnt, first, bc - 1, us))
            for h, c in enumerate(homes):
                nc = list(cnt); nc[h] += 1
                nf = list(first)
                if cnt[h] == 0: nf[h] = i
                b = min(b, go2(i + 1, tuple(nc), tuple(nf), bc, us))
            for u in range(len(ulanes)):
                nu = list(us); nu[u] = tuple(sorted(us[u] + (x,)))
                b = min(b, go2(i + 1, cnt, first, bc, tuple(nu)))
            return b
        return go2(0, tuple(0 for _ in homes), tuple(-1 for _ in homes), buf, tuple(() for _ in ulanes))
    @lru_cache(None)
    def go(i, hc, used, bc, us):
        if i == len(temps):
            return sum(ucost(u, us[u]) for u in range(len(ulanes)))
        x = temps[i]
        b = 1 + go(i + 1, hc, used, bc, us)
        if bc > 0: b = min(b, go(i + 1, hc, used, bc - 1, us))
        for h, c in enumerate(homes):
            if hc[h] == 0: continue
            add = 0 if used >> h & 1 else below_cnt[i].get(c, 0)
            nh = list(hc); nh[h] -= 1
            b = min(b, add + go(i + 1, tuple(nh), used | 1 << h, bc, us))
        for u in range(len(ulanes)):
            nu = list(us); nu[u] = tuple(sorted(us[u] + (x,)))
            b = min(b, go(i + 1, hc, used, bc, tuple(nu)))
        return b
    return go(0, tuple(hcap), 0, buf, tuple(() for _ in ulanes))

def bounds(L, *, suffix_floor=None):
    """Optional admissible remaining J cost for faster reference comparisons."""
    e_idx = [i for i, l in enumerate(L) if not l]
    items = []; uni = []
    for idx, l in enumerate(L):
        if not l: continue
        r = 1
        while r < len(l) and l[r] == l[0]: r += 1
        if r == len(l): uni.append((l[0], len(l), idx))
        else: items.append((l[0], r, idx))
    allc = list(range(1, n + 1))
    best = [10**9] * (KMAX + 2)   # [0]: J1(k=0 only) ... ; 最後: max over k<KMAX
    choices = range(1 << len(uni))
    for K in (reversed(choices) if suffix_floor else choices):
        keptu = [(uni[i][0], uni[i][2]) for i in range(len(uni)) if K >> i & 1]
        if len(set(c for c, _ in keptu)) < len(keptu): continue
        its = [(c0, r, ix, True) for c0, r, ix in items] + [(u, r, ix, False) for i, (u, r, ix) in enumerate(uni) if not K >> i & 1]
        rest = [c for c in allc if c not in [c for c, _ in keptu]]
        sizes = range(0, min(len(e_idx), len(rest)) + 1)
        for kk in (reversed(sizes) if suffix_floor else sizes):
            for S in itertools.combinations(rest, kk):
                home0 = {c: ix for c, ix in keptu}
                for c, ix in zip(S, e_idx): home0[c] = ix
                nonhome = e_idx[kk:]
                O0 = frozenset(home0)
                def rec(rem, O, cost, seq):
                    if cost >= best[-1] and cost >= best[0] and cost >= best[KMAX]: return
                    if suffix_floor and cost + suffix_floor(its, rem, O) >= max(best): return
                    if not rem:
                        ps = [pen(L, seq, k, O0, home0, nonhome) for k in range(KMAX)]
                        for k in range(KMAX):
                            best[k] = min(best[k], cost + ps[k])
                        best[KMAX] = min(best[KMAX], cost + max(ps))
                        best[-1] = min(best[-1], cost + sum(ps))
                        return
                    for t in rem:
                        c0, r, ix, ckp = its[t]; l = L[ix]
                        nr = [u for u in rem if u != t]
                        if ckp and c0 not in O:
                            up = l[r:]; cst = len(up) + sum(1 for c in up if c not in O)
                            rec(nr, O | {c0}, cost + cst, seq + [(ix, 'k', c0, frozenset(O))])
                        cst = len(l) + sum(1 for c in l if c not in O)
                        for c in [None] + [c for c in allc if c not in O]:
                            rec(nr, O if c is None else O | {c}, cost + cst, seq + [(ix, 'f', c, frozenset(O))])
                rec(list(range(len(its))), set(O0), 0, [])
    return best

def work(line):
    p = line.split()
    if len(p) < 4: return None
    d, j = int(p[0]), int(p[1])
    words = [w for w in p[3:] if w != '/']
    L = [[int(c, 16) for c in w] if w != '.' else [] for w in words]
    while len(L) < n + 1: L.append([])
    b = bounds(L)
    return (d, j, b, line.strip())

if __name__ == "__main__":
    import multiprocessing as mp
    lines = [l for l in open(sys.argv[1]).readlines()[:LIM] if l.strip()]
    with mp.get_context("fork").Pool(int(os.environ.get('PROCS', '8'))) as pool:
        res = [r for r in pool.imap(work, lines, chunksize=50) if r]
    names = [f"pen{k+1}" for k in range(KMAX)] + ["max", "sum"]
    print(f"N={n} 件数 {len(res)}")
    print(f"J: 平均差 {sum(d - j for d, j, b, s in res) / len(res):.3f}")
    for i, nm in enumerate(names):
        v = [r for r in res if r[2][i] > r[0]]
        g = Counter(d - b[i] for d, j, b, s in res)
        print(f"{nm}: 違反 {len(v)} 平均差 {sum(d - b[i] for d, j, b, s in res) / len(res):.3f} 分布 {dict(sorted(g.items()))}")
        for x in v[:5]: print("   違反", x[0], x[2], x[3])
    out = os.environ.get('DUMP')
    if out:
        with open(out, 'w') as f:
            for d, j, b, s in res:
                f.write(f"{d - b[KMAX]}\t{d}\t{j}\t{b[0]}\t{b[KMAX]}\t{s}\n")
