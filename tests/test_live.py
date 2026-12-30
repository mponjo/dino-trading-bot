"""Order handling against a fake MT5. Nothing here reaches a broker."""
import copy
import pathlib
import sys
import tempfile
from types import SimpleNamespace as NS

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from dino.data import load, load_config
from dino.engine import evaluate
from dino.features import TF_SECONDS, build
from dino.live import Bot, Refused, replay_equal

CFG = load_config()
SYM = "XAUUSDm"
TREND = CFG["presets"]["trend_core"]


class Fake:
    ACCOUNT_TRADE_MODE_DEMO, ACCOUNT_MARGIN_MODE_RETAIL_HEDGING = 0, 2
    POSITION_TYPE_BUY, ORDER_TYPE_BUY, ORDER_TYPE_SELL, DEAL_ENTRY_IN = 0, 0, 1, 0
    TRADE_ACTION_DEAL, TRADE_ACTION_SLTP, TRADE_RETCODE_DONE = 1, 6, 10009
    ORDER_FILLING_FOK, ORDER_FILLING_IOC, ORDER_TIME_GTC = 0, 1, 0
    TIMEFRAME_M1, TIMEFRAME_M5, TIMEFRAME_M15, TIMEFRAME_H1, TIMEFRAME_H4, TIMEFRAME_D1 = "M1", "M5", "M15", "H1", "H4", "D1"

    def __init__(self, now, equity=100000.0, trade_mode=0):
        self.now, self.sent, self.pos, self.deals = now, [], [], []
        self.acc = NS(trade_mode=trade_mode, margin_mode=2, balance=equity, equity=equity)
        self.reject = False

    def account_info(self): return self.acc
    def terminal_info(self): return NS(trade_allowed=True, connected=True)
    def last_error(self): return (0, "fake")
    def symbol_select(self, s, on): return True
    def positions_get(self): return tuple(self.pos)
    def history_deals_get(self, a, b): return tuple(d for d in self.deals if a <= d.time <= b)

    def symbol_info(self, s):
        return NS(point=0.001, digits=3, volume_step=0.01, volume_min=0.01, volume_max=200.0, filling_mode=3, swap_mode=0)

    def price(self, s):
        b = load(s, "H1")
        return float(b["c"][np.searchsorted(b["t"] + 3600, self.now, side="right") - 1])

    def symbol_info_tick(self, s):
        return NS(bid=self.price(s), ask=self.price(s) + 0.2, time=int(self.now))

    def order_calc_profit(self, kind, s, lots, a, b):
        return (b - a) * 100 * lots * (1 if kind == 0 else -1)

    def copy_rates_from_pos(self, s, tf, start, n):
        b = load(s, tf)
        k = int(np.searchsorted(b["t"], self.now, side="right"))
        r = np.zeros(min(n, k), dtype=[("time", "i8")] + [(x, "f8") for x in ("open", "high", "low", "close", "spread")])
        for name, key in zip(r.dtype.names, ("t", "o", "h", "l", "c", "spread")):
            r[name] = b[key][k - len(r):k]
        r["spread"] /= 0.001
        return r

    def copy_rates_range(self, s, tf, a, b):
        # Finished H1 bars stand in for M1 bars.
        r = self.copy_rates_from_pos(s, "H1", 0, 3000)
        return r[(r["time"] >= a // 3600 * 3600) & (r["time"] <= b) & (r["time"] + 3600 <= self.now)]

    def order_send(self, q):
        self.sent.append(q)
        if self.reject:
            return NS(retcode=10018, comment="Market closed")
        if q["action"] == self.TRADE_ACTION_SLTP:
            next(p for p in self.pos if p.ticket == q["position"]).sl = q["sl"]
        elif "position" in q:
            self.pos = [p for p in self.pos if p.ticket != q["position"]]
        else:
            self.pos.append(NS(ticket=len(self.sent), symbol=q["symbol"], type=q["type"], magic=q["magic"], sl=q["sl"],
                               tp=q["tp"], price_open=q["price"], price_current=q["price"], volume=q["volume"],
                               time=int(self.now), profit=0.0, swap=0.0))
        return NS(retcode=self.TRADE_RETCODE_DONE, comment="ok")


def first_signal():
    f = build({tf: load(SYM, tf) for tf in ("H4", "D1", "H1")}, TREND["timeframes"], "week")
    for i in range(len(f["tc"]) - 900, len(f["tc"])):
        x = evaluate(f, i, "VOLATILE", TREND)
        if x["signal"] in ("BUY", "SELL"):
            return f, x


F, SIG = first_signal()


def bot(mode="demo", now=None, folder=None, cfg=CFG, **kw):
    cfg = copy.deepcopy(cfg)
    cfg["presets"]["trend_core"]["symbols"] = [SYM]
    m = Fake(now or SIG["time"] + 5, **kw)
    return m, Bot(m, cfg, "trend_core", mode, clock=lambda: m.now, folder=pathlib.Path(folder or tempfile.mkdtemp()))


def test_same_as_backtest():
    m, b = bot("signal")
    assert replay_equal(F, F, "VOLATILE", TREND, 50) == 1
    m.now = int(F["tc"][-1]) + 5
    assert replay_equal(F, b.features(SYM), "VOLATILE", TREND, 400) == 1


def test_signal_mode_sends_nothing():
    m, b = bot("signal")
    b.step()
    assert b.last[SYM]["signal"] == SIG["signal"] and "SIGNAL TU" in b.last[SYM]["action"] and m.sent == []


def test_demo_entry_and_risk():
    m, b = bot()
    b.step()
    q = m.sent[0]
    d = SIG["d"]
    risk = abs(q["price"] - q["sl"]) * 100 * q["volume"]
    assert len(m.sent) == 1 and (q["price"] - q["sl"]) * d > 0 and 0 < risk <= 500 + 1e-6
    assert abs(abs(q["price"] - q["sl"]) - SIG["trail"]) < 0.01
    b.step()
    b.done.clear()
    b.step()
    assert len(m.sent) == 1, "must not open twice"


def test_refusals():
    for mode, kw in (("demo", {"trade_mode": 2}), ("real", {"trade_mode": 2})):
        try:
            bot(mode, **kw)
        except Refused:
            continue
        raise AssertionError("order mode accepted on the wrong account")
    m, b = bot(equity=200.0)
    b.step()
    assert m.sent == [] and "akaunti ndogo" in b.last[SYM]["action"]
    folder = tempfile.mkdtemp()
    (pathlib.Path(folder) / "STOP").write_text("")
    m, b = bot(folder=folder)
    b.step()
    assert m.sent == [] and "STOP" in b.last[SYM]["action"]
    m, b = bot(now=SIG["time"] + 3000)
    b.step()
    assert m.sent == [], "late signal must be skipped"
    m, b = bot()
    m.reject = True
    b.step()
    b.step()
    assert len(m.sent) == 1 and m.pos == [], "rejected order must not be repeated"


def test_loss_limit_and_other_bots():
    m, b = bot()
    t = int(m.now // 86400 * 86400) + 1
    mk = lambda e, p, magic: NS(symbol=SYM, position_id=magic, entry=e, magic=magic, time=t, profit=p, swap=0.0, commission=0.0)
    m.deals = [mk(0, 0, 999), mk(1, -9000, 999)]          # another bot's loss is not ours
    assert b.gate().closed == []
    m.deals += [mk(0, 0, CFG["magic"]), mk(1, -4000, CFG["magic"])]
    b.step()
    assert m.sent == [] and "daily loss" in b.last[SYM]["action"]


def test_trailing_matches_backtest():
    from dino.backtest import simulate_trail
    m, b = bot()
    b.step()
    d, first_sl = SIG["d"], m.pos[0].sl
    h1 = load(SYM, "H1")
    k0 = int(np.searchsorted(h1["t"], SIG["time"]))
    t_exit, _ = simulate_trail(h1, k0, d, SIG["trail"], 0.0, (0, 0))
    stops = [first_sl]
    for k in range(k0 + 1, len(h1["t"])):
        if h1["t"][k] > t_exit:
            break
        m.now = int(h1["t"][k]) + 5
        b.manage()
        stops.append(m.pos[0].sl)
        if h1["t"][k] == t_exit:
            break
        hit = h1["l"][k] <= stops[-1] if d > 0 else h1["h"][k] + h1["spread"][k] >= stops[-1]
        assert not hit, "live stop would have been hit before the backtest exit"
    assert all((y - x) * d >= 0 for x, y in zip(stops, stops[1:])) and stops[-1] != first_sl
    # Restart: the remembered distance survives.
    m2 = Bot(m, b.cfg, "trend_core", "demo", clock=lambda: m.now, folder=b.folder)
    n = len(m.sent)
    m2.manage()
    assert len(m.sent) == n


def test_small_account():
    """The normal risk is below the minimum lot. Paper and demo use the minimum lot, real does not."""
    small = SIG["trail"] * 100 * 0.01 / 0.055
    m, b = bot(equity=small)
    b.step()
    assert [q["volume"] for q in m.sent] == [0.01]
    cfg = copy.deepcopy(CFG)
    cfg["allow_real"] = True
    m, b = bot("real", cfg=cfg, equity=small, trade_mode=2)
    b.step()
    assert m.sent == [] and "akaunti ndogo" in b.last[SYM]["action"]


def test_paper_trading():
    """A paper trade must never reach the broker and must end like the backtest."""
    from dino.backtest import simulate_trail
    from dino.paper import PaperMT5
    m, _ = bot("signal")
    folder = pathlib.Path(tempfile.mkdtemp())
    cfg = copy.deepcopy(CFG)
    cfg["presets"]["trend_core"]["symbols"] = [SYM]
    new = lambda: PaperMT5(m, folder / "account.json", 100000, clock=lambda: m.now)
    sim = new()
    b = Bot(sim, cfg, "trend_core", "paper", clock=lambda: m.now, folder=folder)
    b.step()
    assert len(b.positions()) == 1
    p = b.positions()[0]
    h1 = load(SYM, "H1")
    k0 = int(np.searchsorted(h1["t"], SIG["time"]))
    t_exit, r = simulate_trail(h1, k0, SIG["d"], SIG["trail"], 0.0, (0, 0))
    for k in range(k0, int(np.searchsorted(h1["t"], t_exit)) + 1):
        m.now = int(h1["t"][k]) + 3600 + 5
        if k == k0 + 5:
            sim = b.mt5 = new()             # restart in the middle of the trade
        sim.check_stops()
        b.manage()
    rows = b.history()
    assert m.sent == [] and b.positions() == [] and len(rows) == 1 and rows[0]["closed"] == t_exit
    got = rows[0]["usd"] / (SIG["trail"] * 100 * p.volume)
    assert abs(got - r) < 0.03, (got, r)
    assert abs(sim.account_info().balance - 100000 - rows[0]["usd"]) < 0.02
    print("    paper", round(got, 3), "R, backtest", round(r, 3), "R")


def test_two_strategies_stay_apart():
    """Each strategy trails only its own trade, and both count for the shared risk limits."""
    m, b = bot()
    g = Bot(m, b.cfg, "gold_m15", "demo", clock=lambda: m.now, folder=b.folder)
    assert g.magic != b.magic
    b.step()
    n = len(m.sent)
    assert len(m.pos) == 1 and m.pos[0].magic == b.magic and g.positions(own=True) == []
    g.manage()
    assert len(m.sent) == n
    assert g.gate().check(int(m.now), SYM, 1) == "already in this symbol"


def test_total_open_risk():
    m, b = bot(equity=SIG["trail"] * 100 * 0.01 / 0.055)      # one minimum lot risks 5.5%
    other = NS(ticket=77, symbol="BTCUSDm", type=0, magic=b.magic, sl=0.0, tp=0.0, price_open=100.0, volume=0.01, time=int(m.now), profit=0.0, swap=0.0)
    other.sl = 100.0 - 0.03 * m.acc.equity                    # and this one 3%
    m.pos = [other]
    b.manage = lambda: None
    b.step()
    assert m.sent == [] and "hatari ya jumla" in b.last[SYM]["action"], b.last[SYM]["action"]


def test_missing_stop_is_restored():
    m, b = bot()
    b.step()
    want = m.pos[0].sl
    m.pos[0].sl = 0.0
    b.manage()
    assert abs(m.pos[0].sl - want) < 0.05 * SIG["trail"], (m.pos[0].sl, want)
    m.pos[0].sl = 0.0                                         # also without any memory of the trade
    (b.folder / "logs" / "trail_trend_core.json").unlink()
    b.manage()
    assert (m.pos[0].price_open - m.pos[0].sl) * SIG["d"] > 0


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
