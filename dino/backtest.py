"""Backtest: same evaluate() as the live bot, then a portfolio pass with the risk gates.

Costs: recorded spread, slippage and overnight swap. Bars are bid prices, so buys open at the
ask and sells close at the ask. If a bar touches both stop and target, the stop is counted.
"""
import heapq
import json
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from .data import CACHE, load
from .engine import evaluate
from .features import TF_SECONDS, build
from .risk import Gate, pick_lots


def simulate(m, k0, d, sl, tps, slip, swap, plan_risk, breakeven=False):
    """Walks lower timeframe bars from k0. Returns (exit time, result in R)."""
    fill = m["o"][k0] + (m["spread"][k0] if d > 0 else 0.0) + d * slip
    n = len(m["c"])
    ask = (lambda x, a, b: x[a:b]) if d > 0 else (lambda x, a, b: x[a:b] + m["spread"][a:b])

    def first(level, start, is_stop):
        a = start
        while a < n:
            b = min(a + 512, n)
            if (d > 0) == is_stop:
                hit = ask(m["l"], a, b) <= level
            else:
                hit = ask(m["h"], a, b) >= level
            if hit.any():
                return a + int(hit.argmax())
            a = b
        return n

    stops = [(first(sl, k0, True), sl)] * 3
    hits = [first(tp, k0, False) for tp in tps]
    if breakeven and hits[0] < stops[0][0]:
        kb = first(fill, hits[0] + 1, True)
        if kb <= stops[0][0] and kb < n:
            stops = [stops[0], (kb, fill), (kb, fill)]
    total, t_out = 0.0, 0
    for (ks, level), kt, tp in zip(stops, hits, tps):
        if kt < ks:
            k, px = kt, tp
        elif ks < n:
            k = ks
            o = m["o"][k] + (0.0 if d > 0 else m["spread"][k])
            px = min(level, o) - slip if d > 0 else max(level, o) + slip
        else:
            k = n - 1
            px = m["c"][k] + (0.0 if d > 0 else m["spread"][k])
        nights = (int(m["t"][k]) - 75600) // 86400 - (int(m["t"][k0]) - 75600) // 86400
        total += ((px - fill) * d + nights * swap[0 if d > 0 else 1] * fill) / plan_risk / 3
        t_out = max(t_out, int(m["t"][k]))
    return t_out, total


def simulate_trail(m, k0, d, dist, slip, swap):
    """Trailing stop `dist` behind the best price of the bars finished so far."""
    sp = m["spread"]
    fill = m["o"][k0] + (sp[k0] if d > 0 else 0.0) + d * slip
    best, a, n = fill, k0, len(m["c"])
    while a < n:
        b = min(a + 512, n)
        add = 0.0 if d > 0 else sp[a:b]
        hi, lo, op = m["h"][a:b] + add, m["l"][a:b] + add, m["o"][a:b] + add
        run_best = np.maximum(best, np.maximum.accumulate(hi)) if d > 0 else np.minimum(best, np.minimum.accumulate(lo))
        stop = np.concatenate([[best], run_best[:-1]]) - d * dist
        hit = lo <= stop if d > 0 else hi >= stop
        if hit.any():
            j = int(hit.argmax())
            k, px = a + j, (min(stop[j], op[j]) - slip if d > 0 else max(stop[j], op[j]) + slip)
            break
        best, a = run_best[-1], b
    else:
        k = n - 1
        px = m["c"][k] + (0.0 if d > 0 else sp[k])
    nights = (int(m["t"][k]) - 75600) // 86400 - (int(m["t"][k0]) - 75600) // 86400
    return int(m["t"][k]), ((px - fill) * d + nights * swap[0 if d > 0 else 1] * fill) / dist


def scan_symbol(job):
    """All signals of one symbol, each with its outcome."""
    symbol, cfg, preset, t0, t1 = job
    tfs = preset["timeframes"]
    f = build({tf: load(symbol, tf) for tf in tfs.values()}, tfs, preset.get("range_period", "day"))
    meta = json.loads((CACHE / "meta.json").read_text())[symbol]
    m = load(symbol, tfs["micro"])
    # Today's swap as a share of price, so old and cheap prices are not charged today's amount.
    swap = [x / float(m["c"][-1]) for x in meta["swap"]]
    market, risk = cfg["symbols"][symbol]["market"], cfg["risk"]
    lo = max(t0, int(m["t"][0]) + 200 * TF_SECONDS[tfs["micro"]], int(f["tc"][300]))
    i0, i1 = np.searchsorted(f["tc"], [lo, t1])
    sigs, why = [], Counter()
    for i in range(i0, i1):
        x = evaluate(f, i, market, preset, risk["max_spread_atr"])
        if x["signal"] not in ("BUY", "SELL"):
            why[x["reason"]] += 1
            continue
        k = int(np.searchsorted(m["t"], x["time"]))
        if k >= len(m["t"]) or m["t"][k] - x["time"] > 2 * TF_SECONDS[tfs["micro"]]:
            why["market closed"] += 1
            continue
        if m["spread"][k] > risk["max_spread_atr"] * x["atr"] or (m["o"][k] - x["sl"]) * x["d"] <= 0.3 * x["atr"]:
            why["bad fill"] += 1
            continue
        why["signal"] += 1
        x["symbol"] = symbol
        plan = abs(x["entry"] - x["sl"])
        if x.get("trail"):
            slip = risk["slippage_atr"] * x["atr"]
            x["exit"], x["r"] = simulate_trail(m, k, x["d"], x["trail"], slip, swap)
            x["r_mirror"] = simulate_trail(m, k, -x["d"], x["trail"], slip, swap)[1]
            sigs.append(x)
            continue
        args = (risk["slippage_atr"] * x["atr"], swap, plan, preset.get("breakeven_after_tp1", False))
        x["exit"], x["r"] = simulate(m, k, x["d"], x["sl"], x["tps"], *args)
        # Mirror trade: same moment, same distances, other direction. Used as a control.
        px = float(m["o"][k])
        mir = [px - (tp - x["entry"]) for tp in x["tps"]]
        x["r_mirror"] = simulate(m, k, -x["d"], px + (x["entry"] - x["sl"]), mir, *args)[1]
        sigs.append(x)
    return symbol, sigs, dict(why), (int(f["tc"][i0]) if i0 < i1 else 0)


def run(cfg, preset_name, t0, t1, symbols=None, workers=4, overrides=None):
    preset = {**cfg["presets"][preset_name], **(overrides or {})}
    jobs = [(s, cfg, preset, t0, t1) for s in (symbols or preset.get("symbols") or cfg["symbols"])]
    with ProcessPoolExecutor(min(workers, len(jobs))) as ex:
        res = list(ex.map(scan_symbol, jobs))
    funnel = {s: w for s, _, w, _ in res}
    sigs = sorted((x for _, xs, _, _ in res for x in xs), key=lambda x: (x["time"], -x["confidence"]))
    return portfolio(cfg, sigs), funnel, sigs


def portfolio(cfg, sigs):
    gate, heap, trades, blocked = Gate(cfg), [], [], Counter()
    for n, x in enumerate(sigs):
        while heap and heap[0][0] <= x["time"]:
            t, _, pct, o = heapq.heappop(heap)
            gate.open.remove(o)
            gate.closed.append((t, pct))
        why = gate.check(x["time"], x["symbol"], x["d"])
        if why:
            blocked[why] += 1
            continue
        o = {"symbol": x["symbol"], "d": x["d"], "n": n}
        gate.open.append(o)
        pct = x["r"] * cfg["risk"]["risk_per_trade_pct"] * x["size"]
        heapq.heappush(heap, (x["exit"], n, pct, o))
        trades.append({**x, "pct": pct})
    return trades, blocked


def portfolio_money(cfg, sigs, start, spec):
    """Same gates, but with real lot sizes on a balance of `start` dollars. One lot size per trade."""
    risk, gate, heap, trades, blocked, bal = cfg["risk"], Gate(cfg), [], [], Counter(), float(start)
    for n, x in enumerate(sigs):
        while heap and heap[0][0] <= x["time"]:
            t, _, usd, o = heapq.heappop(heap)
            gate.open.remove(o)
            gate.closed.append((t, 100 * usd / max(bal, 1e-9)))
            bal += usd
        why = gate.check(x["time"], x["symbol"], x["d"])
        sp = spec[x["symbol"]]
        per_lot = abs(x["entry"] - x["sl"]) * sp["value"]
        lots = None
        if not why:
            lots = pick_lots(bal, risk["risk_per_trade_pct"] * x["size"], per_lot, sp["step"], sp["vmin"], sp["vmax"],
                             risk.get("small_account_max_pct", 0))
            why = None if lots else "account too small"
            if lots and not gate.room_for(100 * sum(lots) * per_lot / bal):
                why = "total open risk"
        if why:
            blocked[why] += 1
            continue
        lot, usd = sum(lots), sum(lots) * per_lot * x["r"]
        o = {"symbol": x["symbol"], "d": x["d"], "n": n, "risk": 100 * lot * per_lot / bal}
        gate.open.append(o)
        heapq.heappush(heap, (x["exit"], n, usd, o))
        trades.append({**x, "lot": lot, "usd": usd, "pct": 100 * usd / bal, "risk_pct": 100 * lot * per_lot / bal})
    return trades, blocked


def stats(trades, key="r"):
    if not trades:
        return {"n": 0}
    order = sorted(trades, key=lambda x: x["exit"])
    r = np.array([x[key] for x in order])
    pct = np.array([x["pct"] for x in order])
    eq = np.cumsum(pct)
    dd = float((np.maximum.accumulate(np.concatenate([[0], eq]))[1:] - eq).max())
    loss = -r[r < 0].sum()
    boot = np.random.default_rng(1).choice(r, (4000, len(r))).mean(1)
    return {"n": len(r), "win": 100 * float((r > 0).mean()), "pf": float(r[r > 0].sum() / loss) if loss else float("inf"),
            "avg": float(r.mean()), "total": float(r.sum()), "pct": float(pct.sum()), "dd": dd,
            "lo": float(np.quantile(boot, 0.05)), "hi": float(np.quantile(boot, 0.95)),
            "mirror": float(np.mean([x["r_mirror"] for x in order]))}


def line(name, s):
    if not s["n"]:
        return f"{name:<14}     0 trades"
    return (f"{name:<14} {s['n']:>5}  win {s['win']:5.1f}%  PF {s['pf']:5.2f}  avg {s['avg']:+.3f}R "
            f"[{s['lo']:+.3f}..{s['hi']:+.3f}]  total {s['total']:+7.1f}R  gain {s['pct']:+6.1f}%  maxDD {s['dd']:5.1f}%"
            f"  mirror {s['mirror']:+.3f}R")
