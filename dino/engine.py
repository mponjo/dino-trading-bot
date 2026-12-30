"""Decision pipeline (steps 0-13). The backtest and the live bot both call evaluate()."""
import math

TP_R = {"TRENDING": (1.2, 2.2, 3.2), "BREAKOUT": (1.0, 2.0, 3.5), "RANGING": (1.0, 1.5, 2.0),
        "VOLATILE": (1.0, 2.0, 3.5), "CHOPPY": (1.0, 1.5, 2.0)}
MIN_SCORE = {"TRENDING": 18, "BREAKOUT": 20, "RANGING": 20, "VOLATILE": 24, "CHOPPY": 26}
SIZE = {"TRENDING": 1.0, "BREAKOUT": 1.0, "RANGING": 0.75, "VOLATILE": 0.5, "CHOPPY": 0.35}
CATEGORY_MAX = {"A": 6, "B": 10, "C": 5, "D": 7, "E": 12}
MIN_RR = 1.6
RECENT = 24          # bars a sweep or a structure break stays relevant
DISPLACEMENT_BARS = 10
MICRO_BARS = 8


def regime(f, i):
    adx, ap, ex = f["adx"][i], f["atr_pct"][i], f["atr_exp"][i]
    body, bb = f["body"][i], f["bb_width"][i]
    if adx < 15 and ap < 0.03:
        return "DEAD"
    if ap > 2 or ex > 2:
        return "VOLATILE"
    if ex > 1.4 and adx > 22:
        return "BREAKOUT"
    if adx > 27 and body > 0.45:
        return "TRENDING"
    # CHOPPY goes before RANGING: its rule is narrower and would never be reached otherwise.
    if adx < 22 and body < 0.35:
        return "CHOPPY"
    if adx < 25 and bb < 2:
        return "RANGING"
    return "CHOPPY"     # not covered by the document: smallest size, highest score needed


def session(tc):
    """Killzones in EAT (UTC+3). Bar times are expected in UTC."""
    m = ((int(tc) + 3 * 3600) % 86400) // 60
    if 600 <= m <= 780:
        return "LONDON"
    if 930 <= m <= 1110:
        return "NEW YORK"
    return "OFF"


def micro_confirm(f, i, d):
    """Step 10. Returns (break, rejection or displacement, pullback, is_choch)."""
    no = (False, False, False, False)
    j = int(f["mj"][i])
    m = f["micro"]
    if j < 60 or f["mj_age"][i] > 0:
        return no
    side = "up" if d > 0 else "dn"
    e = int(m["s"]["ev_" + side][j])
    if j - e > MICRO_BARS or m["s"]["trend"][j] != d:
        return no
    disp = j - int(m["disp_" + side][j]) <= MICRO_BARS
    rej = False
    for k in range(max(e - 2, j - 4), j + 1):
        o, h, l, c = m["o"][k], m["h"][k], m["l"][k], m["c"][k]
        wick = (min(o, c) - l) if d > 0 else (h - max(o, c))
        if h - l > 0.5 * m["atr"][k] and wick > 0.5 * (h - l):
            rej = True
    origin = m["s"]["origin_" + side][j]
    hs, ls = m["h"][e:j + 1], m["l"][e:j + 1]
    if d > 0:
        k = int(hs.argmax())
        depth = (hs[k] - ls[k:].min()) / max(hs[k] - origin, 1e-12)
    else:
        k = int(ls.argmin())
        depth = (hs[k:].max() - ls[k]) / max(origin - ls[k], 1e-12)
    return True, bool(disp or rej), bool(0.15 <= depth <= 0.79), bool(m["s"]["choch_" + side][j])


def side_view(f, i, d, micro):
    """Scores one direction (steps 1, 5-11)."""
    side, other = ("up", "dn") if d > 0 else ("dn", "up")
    liq, s = f["liq"], f["s"]
    c, a = f["c"][i], f["atr"][i]
    v = {"d": d}
    tg = [(t, float(liq[("hi" if d > 0 else "lo") + str(t)][i])) for t in (1, 2, 3)]
    tg = [(t, p) for t, p in tg if not math.isnan(p) and (p - c) * d > 0.5 * a]
    v["tier"], v["target"] = tg[0] if tg else (0, float("nan"))
    sw, opp = i - int(liq["sweep_" + side][i]), i - int(liq["sweep_" + other][i])
    v["sweep"] = int(liq["sweep_tier_" + side][i]) if sw <= RECENT and sw < opp else 0
    v["sweep_ext"] = float(liq["sweep_ext_" + side][i])
    brk = i - int(s["ev_" + side][i]) <= RECENT and s["trend"][i] == d
    v["break"] = "" if not brk else ("CHoCH" if s["choch_" + side][i] else "BOS")
    v["disp"] = i - int(f["disp_" + side][i]) <= DISPLACEMENT_BARS
    v["narrative"] = bool(v["tier"]) and bool(v["sweep"] or v["break"])
    pd = float(f["pd"][i])
    v["pd_ok"] = True if math.isnan(pd) else (pd < 0.5 if d > 0 else pd > 0.5)
    b1, b2 = int(f["htf1_bias"][i]) * d, int(f["htf2_bias"][i]) * d
    v["htf"] = "conflict" if min(b1, b2) < 0 else ("aligned" if b1 + b2 == 2 else "neutral")

    e9, e21, e50 = f["ema9"][i], f["ema21"][i], f["ema50"][i]
    ob_lo, ob_hi = s["ob_lo_" + side][i], s["ob_hi_" + side][i]
    in_zone = bool(ob_lo - 0.5 * a <= c <= ob_hi + 0.5 * a) or i - int(f["fvg_" + side][i]) <= 6
    A = 2 * int(s["trend"][i] == d) + 2 * int(s["seq"][i] == d) + 2 * bool(v["break"])
    B = {1: 4, 2: 3, 3: 1, 0: 0}[v["tier"]] + {0: 0, 1: 4, 2: 3, 3: 3, 4: 2}[v["sweep"]] + 2 * in_zone
    C = 2 * (b1 > 0) + (b2 > 0) + int((e9 - e21) * d > 0 and (e21 - e50) * d > 0)
    C += int(f["macd_hist"][i] * d > 0 and (f["rsi"][i] - 50) * d > 0)
    D = 3 * micro[0] + micro[1] + micro[2] + 2 * v["disp"]
    E = 0
    if v["narrative"]:
        E = {1: 5, 2: 4, 3: 2}[v["tier"]] + {0: 0, 1: 4, 2: 3, 3: 3, 4: 2}[v["sweep"]]
        E += bool(v["break"]) + 2 * int(f["htf1_trend"][i] == d)
    v["parts"] = {"A": int(A), "B": int(B), "C": int(C), "D": int(D), "E": int(E)}
    v["score"] = sum(v["parts"].values())
    v["cats"] = sum(v["parts"][k] >= 0.4 * CATEGORY_MAX[k] for k in CATEGORY_MAX)
    return v


def stop_loss(f, i, v):
    """Step 13. First level in the hierarchy at a sensible distance wins."""
    d, s, a, c = v["d"], f["s"], f["atr"][i], f["c"][i]
    side = "up" if d > 0 else "dn"
    cands = []
    if v["sweep"]:
        cands.append(("sweep swing", v["sweep_ext"]))
    if v["break"]:
        cands.append(("invalidation swing", s["origin_" + side][i]))
    cands.append(("order block", s["ob_lo_up"][i] if d > 0 else s["ob_hi_dn"][i]))
    k = int(f["fvg_" + side][i])
    if k >= 2:
        cands.append(("demand/supply", f["l"][k - 1] if d > 0 else f["h"][k - 1]))
    w = slice(max(0, i - 19), i + 1)
    cands.append(("support/resistance", f["l"][w].min() if d > 0 else f["h"][w].max()))
    for name, p in cands:
        if math.isnan(p):
            continue
        sl = float(p - d * 0.15 * a)
        if 0.8 * a <= (c - sl) * d <= 3.0 * a:
            return sl, name
    return float(c - d * 1.5 * a), "1.5 ATR"


def evaluate_trend(f, i, market, preset, max_spread_atr=0.30):
    """Trend continuation for VOLATILE markets (step 0): price takes external liquidity, meaning the
    high or low of the last `lookback` base bars, in the direction of the higher timeframe EMA 21/50.
    One position with a trailing stop, no fixed targets."""
    n, k = preset["lookback"], preset["trail_atr"]
    a, c, sp = float(f["atr"][i]), float(f["c"][i]), float(f["spread"][i])
    out = {"signal": "WAIT", "reason": "", "time": int(f["tc"][i]), "market": market, "confidence": 0.0,
           "regime": regime(f, i), "session": session(f["tc"][i])}
    hi, lo = float(f["h"][max(0, i - n):i].max()), float(f["l"][max(0, i - n):i].min())
    bias = int(f["htf1_ema"][i])
    if preset.get("ema_filter") and (f["ema84"][i] - f["ema200"][i]) * bias <= 0:
        bias = 0
    out.update(watch_buy=hi if bias > 0 else None, watch_sell=lo if bias < 0 else None)
    if sp > max_spread_atr * a:
        out.update(signal="BLOCKED", reason="spread")
        return out
    d = 1 if c > hi else (-1 if c < lo else 0)
    if d == 0:
        out["reason"] = "no liquidity break"
        return out
    if d != bias:
        out["reason"] = "against higher timeframe" if bias else "trend unclear"
        return out
    entry = c + (sp if d > 0 else 0.0)
    out.update(signal="BUY" if d > 0 else "SELL", reason="ok", d=d, entry=entry, sl=entry - d * k * a,
               sl_kind=f"trail {k} ATR", tps=[], trail=k * a, rr=0.0, atr=a, size=1.0, target_tier=1, penalties=[],
               score_buy=0, score_sell=0, narrative=f"broke external liquidity ({n} bars) -> trend continuation")
    return out


def evaluate(f, i, market, preset, max_spread_atr=0.30):
    """Returns a decision for the close of bar i."""
    if preset.get("mode") == "trend":
        return evaluate_trend(f, i, market, preset, max_spread_atr)
    out = {"signal": "WAIT", "reason": "", "time": int(f["tc"][i]), "market": market, "confidence": 0.0}
    free = preset.get("no_filters", False)
    a, c, sp = float(f["atr"][i]), float(f["c"][i]), float(f["spread"][i])
    reg, ses = regime(f, i), session(f["tc"][i])
    out.update(regime=reg, session=ses)

    def stop(sig, why):
        out.update(signal=sig, reason=why)
        return out

    if not free:
        if reg == "DEAD":
            return stop("BLOCKED", "dead market")
        if sp > max_spread_atr * a:
            return stop("BLOCKED", "spread")
        if reg == "BREAKOUT" and ses == "OFF":
            return stop("BLOCKED", "breakout outside killzone")
    micro = {d: micro_confirm(f, i, d) for d in (1, -1)}
    up, dn = side_view(f, i, 1, micro[1]), side_view(f, i, -1, micro[-1])
    v, w = (up, dn) if up["score"] >= dn["score"] else (dn, up)
    d = v["d"]
    out.update(score_buy=up["score"], score_sell=dn["score"], parts=v["parts"])
    rkey = reg if reg != "DEAD" else "CHOPPY"
    need = MIN_SCORE[rkey] + preset.get("min_score_add", 0)
    if free:
        # Baseline: structure break plus micro break, nothing else.
        if not (v["break"] and micro[d][0]):
            return stop("WAIT", "no structure break")
    else:
        if not v["narrative"]:
            return stop("WAIT", "no liquidity narrative")
        if market == "VOLATILE" and not v["disp"]:
            return stop("BLOCKED", "no displacement")
        if not all(micro[d][:3]):
            return stop("WAIT", "no micro confirmation")
        if v["score"] < need:
            return stop("WAIT", "score too low")
        if v["score"] - w["score"] < 5:
            return stop("WAIT", "sides too close")
        if v["cats"] < 3:
            return stop("WAIT", "fewer than 3 categories")

    sl, sl_kind = stop_loss(f, i, v)
    entry = c + (sp if d > 0 else 0.0)
    r = abs(entry - sl)
    mult = TP_R[rkey]
    # The document's 1.6 minimum is measured at TP2, or at TP3 where TP2 is below it by design.
    rr = mult[1] if mult[1] >= MIN_RR else mult[2]
    base = preset.get("base_threshold", 60)
    conf = base + max(0, v["score"] - need) / (40 - need) * (95 - base)
    pen = []
    if ses == "OFF":
        pen.append(("off session", 5))
    if v["tier"] not in (1, 2):
        pen.append(("no tier 1/2 target", 15))
    if not v["pd_ok"]:
        pen.append(("premium/discount", 15))
    if v["htf"] != "aligned":
        pen.append(("HTF " + v["htf"], 10 if v["htf"] == "conflict" else 5))
    if market == "FOREX" and not v["disp"]:
        pen.append(("weak displacement", 10))
    if abs(c - f["ema21"][i]) > 2.5 * a:
        pen.append(("overextended", 10))
    if v["tier"] and (v["target"] - entry) * d < MIN_RR * r:
        pen.append(("late entry", 10))
    conf -= sum(p for _, p in pen)
    out.update(confidence=round(conf, 1), penalties=[p for p, _ in pen])
    if not free and conf < preset.get("min_confidence", 55):
        return stop("WAIT", "confidence too low")
    story = [f"swept tier {v['sweep']} liquidity"] if v["sweep"] else []
    story += [v["break"]] if v["break"] else []
    size = SIZE.get(reg, 0.35) * min(1.0, max(0.5, conf / 80))
    out.update(signal="BUY" if d > 0 else "SELL", reason="ok", d=d, entry=entry, sl=sl, sl_kind=sl_kind,
               tps=[entry + d * x * r for x in mult], rr=rr, atr=a, size=round(size, 3), target_tier=v["tier"],
               narrative=" -> ".join(story + [f"target tier {v['tier']}"]))
    return out
