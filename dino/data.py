"""Reads bars from MetaTrader 5. Nothing in this file can place an order."""
import json
import pathlib
import time

import numpy as np

from .features import TF_SECONDS

ROOT = pathlib.Path(__file__).resolve().parent.parent
CACHE = ROOT / "data"


def load_config(path=None):
    return json.loads(pathlib.Path(path or ROOT / "config.json").read_text(encoding="utf-8"))


def connect(cfg):
    import MetaTrader5 as mt5
    if not mt5.initialize(cfg["terminal_path"]):
        raise SystemExit(f"MT5 connection failed: {mt5.last_error()}. Open MetaTrader 5 and log in first.")
    return mt5


def to_bars(rates, point):
    return {"t": rates["time"].astype(np.int64), "o": rates["open"].astype(float), "h": rates["high"].astype(float),
            "l": rates["low"].astype(float), "c": rates["close"].astype(float),
            "spread": rates["spread"].astype(float) * point}


def closed_only(b, tf, now):
    """Drops the bar that is still forming."""
    n = int(np.searchsorted(b["t"] + TF_SECONDS[tf], now, side="right"))
    return {k: v[:n] for k, v in b.items()}


def drop_fake_intraday(b, tf):
    """Old MT5 history can hold one bar per day under an intraday name. Keeps only the part
    after the last week that has under 40% of a normal week's bars (the current week aside)."""
    if TF_SECONDS[tf] >= 86400:
        return b
    week, count = np.unique(b["t"] // 604800, return_counts=True)
    thin = np.flatnonzero(count[:-1] < 0.4 * np.median(count[-60:]))
    if not len(thin):
        return b
    keep = b["t"] >= (week[thin[-1]] + 1) * 604800
    return {k: v[keep] for k, v in b.items()}


def fetch(mt5, symbol, tf, count, now=None):
    info = mt5.symbol_info(symbol)
    if info is None:
        raise ValueError(f"{symbol}: unknown symbol")
    code = getattr(mt5, "TIMEFRAME_" + tf)
    for n in (count, 50000, 20000, 5000, 1000):
        if n > count:
            continue
        r = mt5.copy_rates_from_pos(symbol, code, 0, n)
        if r is not None and len(r):
            return closed_only(to_bars(r, info.point), tf, now or time.time())
    raise ValueError(f"{symbol} {tf}: no bars {mt5.last_error()}")


def save(symbol, tf, b):
    CACHE.mkdir(exist_ok=True)
    np.savez_compressed(CACHE / f"{symbol}_{tf}.npz", **b)


def load(symbol, tf):
    with np.load(CACHE / f"{symbol}_{tf}.npz") as z:
        return {k: z[k] for k in z.files}
