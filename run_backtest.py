"""Backtest report. Example: python run_backtest.py --preset swing_medium --from 2026-01-01"""
import argparse
import calendar
import csv
import time
from collections import Counter

from dino.backtest import line, run, stats
from dino.data import ROOT, load_config


def ts(s):
    return calendar.timegm(time.strptime(s, "%Y-%m-%d"))


def day(t):
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(t))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    cfg = load_config()
    p.add_argument("--preset", default="trend_core", choices=list(cfg["presets"]))
    p.add_argument("--from", dest="t0", default="2023-01-01")
    p.add_argument("--to", dest="t1", default="2099-01-01")
    p.add_argument("--symbols", nargs="*")
    p.add_argument("--detail", action="store_true", help="breakdowns and rejection reasons")
    p.add_argument("--csv", action="store_true", help="write reports/<preset>_trades.csv")
    a = p.parse_args()
    t = time.time()
    (trades, blocked), funnel, sigs = run(cfg, a.preset, ts(a.t0), ts(a.t1), a.symbols)
    print(f"== {a.preset}  {a.t0} to {a.t1}  ({time.time() - t:.0f}s, {len(sigs)} signals)")
    for s in funnel:
        print(line(s, stats([x for x in trades if x["symbol"] == s])))
    print(line("ALL", stats(trades)))
    if a.detail:
        cuts = {
            "year": lambda x: time.strftime("%Y", time.gmtime(x["time"])), "regime": lambda x: x["regime"],
            "session": lambda x: x["session"], "side": lambda x: x["signal"], "stop": lambda x: x["sl_kind"],
            "target": lambda x: f"tier {x['target_tier']}", "story": lambda x: x["narrative"].split(" -> target")[0],
            "score": lambda x: f"score {max(x['score_buy'], x['score_sell']) // 4 * 4}+",
            "confidence": lambda x: f"conf {int(x['confidence'] // 10 * 10)}+",
        }
        for name, fn in cuts.items():
            print("--", name)
            for g in sorted({fn(x) for x in trades}):
                print("  " + line(g[:14], stats([x for x in trades if fn(x) == g])))
        print("-- penalties", Counter(p for x in trades for p in x["penalties"]))
        total = Counter()
        for w in funnel.values():
            total.update(w)
        print("-- bars by outcome", dict(total.most_common()))
        print("-- signals stopped by risk gates", dict(blocked))
    if a.csv:
        out = ROOT / "reports"
        out.mkdir(exist_ok=True)
        with open(out / f"{a.preset}_trades.csv", "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["time_utc", "exit_utc", "symbol", "side", "regime", "session", "confidence", "entry", "sl",
                        "tp1", "tp2", "tp3", "result_R", "result_pct", "narrative"])
            for x in trades:
                w.writerow([day(x["time"]), day(x["exit"]), x["symbol"], x["signal"], x["regime"], x["session"],
                            x["confidence"], x["entry"], x["sl"], *(x["tps"] or ["", "", ""]), round(x["r"], 3), round(x["pct"], 3), x["narrative"]])
