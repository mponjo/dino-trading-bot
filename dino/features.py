"""Indicators, structure and liquidity (steps 1, 4, 5, 6, 7, 8 of the document).

Every value at index i uses only bars that were closed when bar i closed.
tests/test_dino.py proves this by cutting the data short and comparing.
"""
import numpy as np

TF_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400, "D1": 86400}
NONE = -10**9


def ema(x, n):
    out = np.empty(len(x))
    a, v = 2.0 / (n + 1), float(x[0])
    for i, p in enumerate(x.tolist()):
        v += a * (p - v)
        out[i] = v
    return out


def wilder(x, n):
    out = np.empty(len(x))
    v = float(x[0])
    for i, p in enumerate(x.tolist()):
        # Plain average while warming up, then Wilder smoothing.
        v += (p - v) / min(i + 1, n)
        out[i] = v
    return out


def rolling_mean(x, n):
    c = np.cumsum(np.insert(np.asarray(x, float), 0, 0.0))
    i = np.arange(1, len(x) + 1)
    s = np.maximum(i - n, 0)
    return (c[i] - c[s]) / (i - s)


def rolling_ext(x, n, fn):
    out = np.empty(len(x))
    for i in range(len(x)):
        out[i] = fn(x[max(0, i - n + 1):i + 1])
    return out


def atr(b, n=14):
    pc = np.concatenate([[b["c"][0]], b["c"][:-1]])
    tr = np.maximum(b["h"], pc) - np.minimum(b["l"], pc)
    return np.maximum(wilder(tr, n), 1e-12)


def adx(b, n=14):
    up = np.diff(b["h"], prepend=b["h"][0])
    dn = -np.diff(b["l"], prepend=b["l"][0])
    a = atr(b, n)
    pdi = 100 * wilder(np.where((up > dn) & (up > 0), up, 0.0), n) / a
    mdi = 100 * wilder(np.where((dn > up) & (dn > 0), dn, 0.0), n) / a
    dx = 100 * np.abs(pdi - mdi) / np.maximum(pdi + mdi, 1e-12)
    return wilder(dx, n)


def rsi(c, n=14):
    d = np.diff(c, prepend=c[0])
    g, s = wilder(np.maximum(d, 0), n), wilder(np.maximum(-d, 0), n)
    return 100 * g / np.maximum(g + s, 1e-12)


def stochastic(b, n=5, k=3, d=3):
    hi, lo = rolling_ext(b["h"], n, np.max), rolling_ext(b["l"], n, np.min)
    raw = 100 * (b["c"] - lo) / np.maximum(hi - lo, 1e-12)
    kk = rolling_mean(raw, k)
    return kk, rolling_mean(kk, d)


def structure(b, a, k):
    """Swings, HH/HL sequence, BOS / CHoCH, order blocks."""
    n = len(b["c"])
    o, h, l, c = (b[x].tolist() for x in "ohlc")
    s = {"trend": np.zeros(n, int), "seq": np.zeros(n, int), "piv_hi": [], "piv_lo": []}
    for side in ("up", "dn"):
        s["ev_" + side] = np.full(n, NONE)
        s["choch_" + side] = np.zeros(n, bool)
        for key in ("lvl_", "origin_", "ob_lo_", "ob_hi_"):
            s[key + side] = np.full(n, np.nan)
    trend, cur_hi, cur_lo = 0, None, None
    empty = (NONE, False, np.nan, np.nan, np.nan, np.nan)
    st = {"up": empty, "dn": empty}
    for i in range(n):
        p = i - k
        if p >= k:
            wh, wl = h[p - k:i + 1], l[p - k:i + 1]
            if h[p] == max(wh) and wh.index(h[p]) == k:
                s["piv_hi"].append((p, i, h[p]))
                cur_hi = (p, h[p])
            if l[p] == min(wl) and wl.index(l[p]) == k:
                s["piv_lo"].append((p, i, l[p]))
                cur_lo = (p, l[p])
        if cur_hi and c[i] > cur_hi[1]:
            q = cur_hi[0]
            ob = next((j for j in range(i, max(q - 1, i - 60), -1) if c[j] < o[j]), i)
            st["up"] = (i, trend < 0, cur_hi[1], min(l[q:i + 1]), l[ob], h[ob])
            trend, cur_hi = 1, None
        elif cur_lo and c[i] < cur_lo[1]:
            q = cur_lo[0]
            ob = next((j for j in range(i, max(q - 1, i - 60), -1) if c[j] > o[j]), i)
            st["dn"] = (i, trend > 0, cur_lo[1], max(h[q:i + 1]), l[ob], h[ob])
            trend, cur_lo = -1, None
        s["trend"][i] = trend
        ph, pl = s["piv_hi"], s["piv_lo"]
        if len(ph) > 1 and len(pl) > 1:
            if ph[-1][2] > ph[-2][2] and pl[-1][2] > pl[-2][2]:
                s["seq"][i] = 1
            elif ph[-1][2] < ph[-2][2] and pl[-1][2] < pl[-2][2]:
                s["seq"][i] = -1
        for side in ("up", "dn"):
            e = st[side]
            s["ev_" + side][i], s["choch_" + side][i] = e[0], e[1]
            s["lvl_" + side][i], s["origin_" + side][i] = e[2], e[3]
            s["ob_lo_" + side][i], s["ob_hi_" + side][i] = e[4], e[5]
    return s


def last_true(mask):
    """Index of the most recent True at or before each bar."""
    return np.maximum.accumulate(np.where(mask, np.arange(len(mask)), NONE))


def imbalance(b, a, body_atr):
    """Fair value gaps and displacement. A gap around bar i-1 is known at bar i."""
    o, h, l, c = b["o"], b["h"], b["l"], b["c"]
    n = len(c)
    gap_up, gap_dn = np.zeros(n, bool), np.zeros(n, bool)
    gap_up[2:] = l[2:] - h[:-2] > 0.05 * a[2:]
    gap_dn[2:] = l[:-2] - h[2:] > 0.05 * a[2:]
    body, rng = c - o, np.maximum(h - l, 1e-12)
    strong_up = (body > body_atr * a) & (body / rng > 0.55)
    strong_dn = (-body > body_atr * a) & (-body / rng > 0.55)

    def prev(m):
        return np.concatenate([[False], m[:-1]])

    return {
        "fvg_up": last_true(gap_up), "fvg_dn": last_true(gap_dn),
        "disp_up": last_true(gap_up & prev(strong_up)), "disp_dn": last_true(gap_dn & prev(strong_dn)),
    }


def _align(close_other, close_base):
    """Last bar of another timeframe already closed at each base close."""
    return np.searchsorted(close_other, close_base, side="right") - 1


def liquidity(b, tc, a, base_s, htf1, htf2, period):
    """Tracks liquidity pools until price takes them.

    Tier 1 external (htf2 swings, previous day/week), tier 2 internal (htf1 swings),
    tier 3 equal highs/lows, tier 4 single base swings (count as sweeps, never as targets).
    """
    n = len(tc)
    new = {"hi": {}, "lo": {}}

    def add(side, i, price, tier):
        if i < n:
            new[side].setdefault(int(i), []).append((float(price), tier))

    for (s, close), tier in ((htf2, 1), (htf1, 2)):
        for side, key in (("hi", "piv_hi"), ("lo", "piv_lo")):
            for _, conf, price in s[key]:
                add(side, np.searchsorted(tc, close[conf], side="left"), price, tier)
    for side, key in (("hi", "piv_hi"), ("lo", "piv_lo")):
        pv = base_s[key]
        for j, (_, conf, price) in enumerate(pv):
            add(side, conf, price, 4)
            for _, _, other in pv[max(0, j - 3):j]:
                if abs(other - price) < 0.1 * a[conf]:
                    add(side, conf, max(other, price) if side == "hi" else min(other, price), 3)
                    break
    # Epoch day 0 was a Thursday, so +3 makes weeks start on Monday.
    day = b["t"] // 86400
    grp = day if period == "day" else (day + 3) // 7
    cut = (np.flatnonzero(np.diff(grp)) + 1).tolist()
    for s0, s1 in zip([0] + cut[:-1], cut):
        add("hi", s1, b["h"][s0:s1].max(), 1)
        add("lo", s1, b["l"][s0:s1].min(), 1)

    out = {f"{side}{t}": np.full(n, np.nan) for side in ("hi", "lo") for t in (1, 2, 3)}
    for side in ("up", "dn"):
        out["sweep_" + side] = np.full(n, NONE)
        out["sweep_tier_" + side] = np.full(n, 9)
        out["sweep_ext_" + side] = np.full(n, np.nan)
    act = {"hi": [], "lo": []}
    last = {"up": (NONE, 9, np.nan), "dn": (NONE, 9, np.nan)}
    H, L, C = b["h"].tolist(), b["l"].tolist(), b["c"].tolist()
    for i in range(n):
        for side, arrow in (("hi", "dn"), ("lo", "up")):
            up = side == "hi"
            # A level that becomes known on this bar joins before the check, so a bar that
            # already trades through it takes it out.
            act[side] += new[side].get(i, [])
            taken = [x for x in act[side] if (H[i] > x[0] if up else L[i] < x[0])]
            if taken:
                act[side] = [x for x in act[side] if x not in taken]
                back = [x[1] for x in taken if (C[i] < x[0] if up else C[i] > x[0])]
                if back:
                    last[arrow] = (i, min(back), H[i] if up else L[i])
            if len(act[side]) > 80:
                act[side] = act[side][-80:]
            for t in (1, 2, 3):
                v = [x[0] for x in act[side] if x[1] == t]
                if v:
                    out[f"{side}{t}"][i] = min(v) if up else max(v)
        for arrow in ("up", "dn"):
            out["sweep_" + arrow][i], out["sweep_tier_" + arrow][i], out["sweep_ext_" + arrow][i] = last[arrow]
    return out


def build(bars, tfs, period="day"):
    """bars: {timeframe: dict of numpy arrays t,o,h,l,c,spread} with closed bars only."""
    b, m = bars[tfs["base"]], bars[tfs["micro"]]
    tc = b["t"] + TF_SECONDS[tfs["base"]]
    a, c = atr(b), b["c"]
    f = {"t": b["t"], "tc": tc, "o": b["o"], "h": b["h"], "l": b["l"], "c": c, "spread": b["spread"], "atr": a}
    f["atr_pct"] = 100 * a / c
    f["atr_exp"] = a / rolling_mean(a, 50)
    f["adx"], f["rsi"] = adx(b), rsi(c)
    f["ema9"], f["ema21"], f["ema50"] = ema(c, 9), ema(c, 21), ema(c, 50)
    f["ema84"], f["ema200"] = ema(c, 84), ema(c, 200)     # on M15: about H1 EMA 21/50
    macd = ema(c, 12) - ema(c, 26)
    f["macd_hist"] = macd - ema(macd, 9)
    x = c - c[0]
    mid = rolling_mean(x, 20)
    sd = np.sqrt(np.maximum(rolling_mean(x ** 2, 20) - mid ** 2, 0))
    f["bb_width"] = 100 * 4 * sd / (mid + c[0])
    f["stoch_k"], f["stoch_d"] = stochastic(b)
    f["body"] = rolling_mean(np.abs(c - b["o"]) / np.maximum(b["h"] - b["l"], 1e-12), 10)
    f["s"] = structure(b, a, 3)
    f.update(imbalance(b, a, 0.9))

    htf = {}
    for name in ("htf1", "htf2"):
        x = bars[tfs[name]]
        xc = x["t"] + TF_SECONDS[tfs[name]]
        s = structure(x, atr(x), 2)
        j = _align(xc, tc)
        e21, e50 = ema(x["c"], 21), ema(x["c"], 50)
        bias = np.sign(e21 - e50).astype(int)
        agree = np.where(np.sign(x["c"] - e50) == bias, bias, 0)
        ok = j >= 60
        f[name + "_bias"] = np.where(ok, agree[np.maximum(j, 0)], 0)
        f[name + "_ema"] = np.where(ok, bias[np.maximum(j, 0)], 0)
        f[name + "_trend"] = np.where(ok, s["trend"][np.maximum(j, 0)], 0)
        htf[name] = (s, xc, j)
    # Dealing range for premium/discount: outer edges of the last two htf1 swings each way.
    s1, _, j1 = htf["htf1"]
    conf_h, conf_l = [p[1] for p in s1["piv_hi"]], [p[1] for p in s1["piv_lo"]]
    ph, pl = [p[2] for p in s1["piv_hi"]], [p[2] for p in s1["piv_lo"]]
    nh, nl = np.searchsorted(conf_h, j1, side="right"), np.searchsorted(conf_l, j1, side="right")
    f["pd"] = np.full(len(c), np.nan)
    for i in range(len(c)):
        if nh[i] > 1 and nl[i] > 1:
            hi = max(ph[nh[i] - 1], ph[nh[i] - 2])
            lo = min(pl[nl[i] - 1], pl[nl[i] - 2])
            if hi > lo:
                f["pd"][i] = (c[i] - lo) / (hi - lo)
    f["liq"] = liquidity(b, tc, a, f["s"], htf["htf1"][:2], htf["htf2"][:2], period)

    mc = m["t"] + TF_SECONDS[tfs["micro"]]
    ma = atr(m)
    f["micro"] = {"t": m["t"], "o": m["o"], "h": m["h"], "l": m["l"], "c": m["c"], "atr": ma,
                  "s": structure(m, ma, 2)}
    f["micro"].update(imbalance(m, ma, 0.6))
    f["mj"] = _align(mc, tc)
    f["mj_age"] = np.where(f["mj"] >= 0, tc - mc[np.maximum(f["mj"], 0)], 10**9)
    return f
