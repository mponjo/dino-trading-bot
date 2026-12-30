"""Run with: python tests/test_dino.py"""
import json
import pathlib
import sys

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from dino.backtest import simulate, simulate_trail
from dino.data import load, load_config
from dino.engine import evaluate, session
from dino.features import TF_SECONDS, build
from dino.risk import Gate, split_lots

CFG = load_config()


def cut(b, tf, now):
    n = np.searchsorted(b["t"] + TF_SECONDS[tf], now, side="right")
    return {k: v[:n] for k, v in b.items()}


def test_no_lookahead():
    """Decisions made with the future cut off must equal those made with it present."""
    for symbol, name in (("XAUUSDm", "swing_medium"), ("EURUSDm", "intraday_m15"), ("BTCUSDm", "trend_core"), ("XAUUSDm", "gold_m15")):
        p = CFG["presets"][name]
        tfs = p["timeframes"]
        end = int(load(symbol, "M5")["t"][-1])
        full = {tf: {k: v[load(symbol, tf)["t"] > end - (900 if name == "trend_core" else 200) * 86400] for k, v in load(symbol, tf).items()}
                if tf != "D1" else load(symbol, tf) for tf in tfs.values()}
        f = build(full, tfs, p["range_period"])
        n, checked, sig = len(f["tc"]), 0, 0
        hits = [i for i in range(n // 2, n) if evaluate(f, i, "VOLATILE", p)["signal"] in ("BUY", "SELL")]
        for i in hits[:12] + np.random.default_rng(3).integers(n // 2, n, 8).tolist():
            now = int(f["tc"][i])
            g = build({tf: cut(b, tf, now) for tf, b in full.items()}, tfs, p["range_period"])
            a, b = evaluate(f, i, "VOLATILE", p), evaluate(g, len(g["tc"]) - 1, "VOLATILE", p)
            assert json.dumps(a, default=float) == json.dumps(b, default=float), (symbol, i, a, b)
            checked, sig = checked + 1, sig + (a["signal"] in ("BUY", "SELL"))
        assert sig > 0
        print("   ", symbol, name, checked, "bars equal,", sig, "of them signals")


def bars(rows, spread=0.0):
    a = np.array(rows, float)
    return {"t": np.arange(len(a)) * 900, "o": a[:, 0], "h": a[:, 1], "l": a[:, 2], "c": a[:, 3],
            "spread": np.full(len(a), spread)}


def test_simulation():
    up = bars([[100, 101, 99.5, 101], [101, 104, 101, 104]])
    assert abs(simulate(up, 0, 1, 99, [101, 102, 103], 0, (0, 0), 1)[1] - 2) < 1e-9
    both = bars([[100, 103, 98, 100]])
    assert simulate(both, 0, 1, 99, [101, 102, 103], 0, (0, 0), 1)[1] == -1
    down = bars([[100, 100.5, 96, 96]])
    assert abs(simulate(down, 0, -1, 101, [99, 98, 97], 0, (0, 0), 1)[1] - 2) < 1e-9
    # A sell is stopped by the ask: the bid high of 100.5 plus 0.6 spread reaches 101.
    wide = bars([[100, 100.5, 96, 96]], 0.6)
    assert simulate(wide, 0, -1, 101, [99, 98, 97], 0, (0, 0), 1)[1] < 0
    gap = bars([[100, 100, 99.5, 99.5], [97, 97, 96, 96]])
    assert simulate(gap, 0, 1, 99, [101, 102, 103], 0, (0, 0), 1)[1] == -3
    be = bars([[100, 101, 100, 101], [101, 101, 98, 98]])
    assert abs(simulate(be, 0, 1, 99, [101, 102, 103], 0, (0, 0), 1, True)[1] - 1 / 3) < 1e-9


def test_trailing():
    # Long at 100, distance 2: best 105 puts the stop at 103, the next bar hits it.
    b = bars([[100, 103, 99, 103], [103, 105, 102, 105], [105, 105, 101, 101]])
    assert abs(simulate_trail(b, 0, 1, 2, 0, (0, 0))[1] - 1.5) < 1e-9
    s = bars([[100, 101, 97, 97], [97, 98, 95, 95], [95, 99, 95, 99]])
    assert abs(simulate_trail(s, 0, -1, 2, 0, (0, 0))[1] - 1.5) < 1e-9
    assert simulate_trail(bars([[100, 100, 97, 97]]), 0, 1, 2, 0, (0, 0))[1] == -1


def test_gates():
    now = 1_800_000_000 // 604800 * 604800 + 6 * 86400 + 40000    # a Wednesday
    g = Gate(CFG)
    assert g.check(now, "XAUUSDm", 1) is None
    g.open = [{"symbol": "EURUSDm", "d": 1}]
    assert g.check(now, "GBPUSDm", 1) == "correlated trade open"
    assert g.check(now, "GBPUSDm", -1) is None
    assert g.check(now, "USDJPYm", -1) == "correlated trade open"
    assert g.check(now, "EURUSDm", -1) == "already in this symbol"
    g.open = [{"symbol": s, "d": 1} for s in ("XAUUSDm", "BTCUSDm", "USTECm", "USOILm", "EURUSDm")]
    assert g.check(now, "USDJPYm", 1) == "max open trades"
    g.open, g.closed = [], [(now - 100, -3.1)]
    assert g.check(now, "XAUUSDm", 1) == "daily loss limit"
    g.closed = [(now - 2 * 86400, -6.1)]
    assert g.check(now, "XAUUSDm", 1) == "weekly loss limit"
    g.closed = [(now - 300, -0.4), (now - 200, -0.4), (now - 100, -0.4)]
    assert g.check(now, "XAUUSDm", 1) == "cooldown after losses"
    assert g.check(now + 13 * 3600, "XAUUSDm", 1) is None
    g.closed.append((now - 50, 0.5))
    assert g.check(now, "XAUUSDm", 1) is None


def test_lots():
    assert split_lots(30, 100, 0.01, 0.01, 200) == [0.1, 0.1, 0.1]
    assert split_lots(2, 100, 0.01, 0.01, 200) == [0.01, 0.01, 0.0]
    assert split_lots(1, 100, 0.01, 0.01, 200) == [0.0, 0.01, 0.0]
    assert split_lots(0.9, 100, 0.01, 0.01, 200) is None
    for money in (3, 7.7, 55, 1234):
        assert sum(split_lots(money, 100, 0.01, 0.01, 200)) * 100 <= money + 1e-6


def test_session():
    assert session(7 * 3600) == "LONDON" and session(12.5 * 3600) == "NEW YORK" and session(11 * 3600) == "OFF"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
