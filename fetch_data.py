"""Downloads history from MetaTrader 5 into data/ for the backtest. Reads only."""
import json
import time

from dino.data import CACHE, connect, drop_fake_intraday, fetch, load_config, save

cfg = load_config()
mt5 = connect(cfg)
now, meta = time.time(), {}
for s in cfg["symbols"]:
    i = mt5.symbol_info(s)
    if i is None:
        print(s, "not offered by this broker, skipped")
        continue
    if i.swap_mode not in (0, 1):
        print(s, f"swap mode {i.swap_mode} is not in points, swap counted as 0")
    sw = [i.swap_long * i.point, i.swap_short * i.point] if i.swap_mode == 1 else [0.0, 0.0]
    meta[s] = {"swap": sw, "point": i.point, "value": i.trade_tick_value / i.trade_tick_size,
               "vmin": i.volume_min, "step": i.volume_step, "vmax": i.volume_max}
    parts = []
    for tf in ("M5", "M15", "H1", "H4", "D1"):
        b = drop_fake_intraday(fetch(mt5, s, tf, 99000, now), tf)
        save(s, tf, b)
        parts.append(f"{tf} {len(b['t'])} from {time.strftime('%Y-%m-%d', time.gmtime(int(b['t'][0])))}")
    print(s, " | ".join(parts))
(CACHE / "meta.json").write_text(json.dumps(meta, indent=1))
mt5.shutdown()
