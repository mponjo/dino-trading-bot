"""Live loop. Four modes:

signal  analyses and logs, never sends an order
paper   sends orders to the simulated account in paper.py
demo    sends orders, but only when MT5 is logged in to a DEMO account
real    sends orders on a real account, only when config.json also has "allow_real": true
"""
import csv
import json
import logging
import time

import numpy as np

from .data import ROOT, fetch
from .engine import evaluate
from .features import TF_SECONDS, atr, build
from .risk import Gate, pick_lots

LOGS = ROOT / "logs"
ENTRY_WINDOW = 600      # seconds after a bar close in which an entry is still allowed
BARS = 3000
log = logging.getLogger("dino")


class Refused(Exception):
    pass


class Bot:
    def __init__(self, mt5, cfg, preset_name, mode="signal", clock=time.time, folder=ROOT):
        self.mt5, self.cfg, self.mode, self.clock, self.folder = mt5, cfg, mode, clock, folder
        self.preset_name, self.preset = preset_name, cfg["presets"][preset_name]
        self.magic = cfg["magic"] + self.preset.get("magic_offset", 0)
        # Risk limits look at every Dino strategy together; each one manages only its own trades.
        self.family = {cfg["magic"] + p.get("magic_offset", 0) for p in cfg["presets"].values()}
        self.tfs = self.preset["timeframes"]
        self.base = TF_SECONDS[self.tfs["base"]]
        self.symbols = self.preset.get("symbols") or list(cfg["symbols"])
        self.stop_file = folder / "STOP"
        self.done = {}          # symbol -> close time of the last bar already handled
        self.last, self.quiet = {}, set()
        self.dist = {}          # ticket -> trailing distance the trade was opened with
        self.check_account()
        for s in self.symbols:
            if not mt5.symbol_select(s, True):
                raise Refused(f"{s}: haipo kwa broker huyu")

    # ---------- safety ----------
    def check_account(self):
        a = self.mt5.account_info()
        if a is None:
            raise Refused("MT5 haijaingia kwenye akaunti")
        if self.mode in ("signal", "paper"):
            return
        demo = a.trade_mode == self.mt5.ACCOUNT_TRADE_MODE_DEMO
        if self.mode == "demo" and not demo:
            raise Refused("Mode ni 'demo' lakini akaunti iliyo wazi si DEMO. Hakuna order itakayotumwa.")
        if self.mode == "real" and not self.cfg.get("allow_real"):
            raise Refused("Mode 'real' inahitaji \"allow_real\": true kwenye config.json")
        if a.margin_mode != self.mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING:
            raise Refused("Akaunti lazima iwe ya hedging ili bot isiguse trades za bots nyingine")
        t = self.mt5.terminal_info()
        if t is None or not t.trade_allowed:
            raise Refused("Washa kitufe cha 'Algo Trading' kwenye MT5")

    def stopped(self):
        return self.stop_file.exists()

    # ---------- account state ----------
    def positions(self, own=False):
        p = self.mt5.positions_get()
        if p is None:
            raise ConnectionError(f"positions_get: {self.mt5.last_error()}")
        return [x for x in p if (x.magic == self.magic if own else x.magic in self.family)]

    def direction(self, p):
        return 1 if p.type == self.mt5.POSITION_TYPE_BUY else -1

    def gate(self):
        """Rebuilds the risk state from the account itself, so a restart loses nothing."""
        g, mt5, now = Gate(self.cfg), self.mt5, self.clock()
        deals = mt5.history_deals_get(int(now - 90 * 86400), int(now + 86400))
        if deals is None:
            raise ConnectionError(f"history_deals_get: {mt5.last_error()}")
        deals = [d for d in deals if d.symbol]
        opened = {d.position_id: d for d in deals if d.entry == mt5.DEAL_ENTRY_IN and d.magic in self.family}
        trades, balance = {}, max(self.mt5.account_info().balance, 1e-9)
        for d in deals:
            o = opened.get(d.position_id)
            if o is None:
                continue
            # Legs of one trade open within the same minute and count as one result.
            t = trades.setdefault((o.symbol, o.time // 60), [0, 0.0, False])
            t[1] += d.profit + d.swap + d.commission
            if d.entry != mt5.DEAL_ENTRY_IN:
                t[0], t[2] = max(t[0], d.time), True
        g.closed = sorted((t, 100 * p / balance) for t, p, out in trades.values() if out)
        seen, floating = set(), 0.0
        for p in self.positions():
            floating += p.profit + p.swap
            gap = self.dist.get(str(p.ticket)) or (abs(p.price_open - p.sl) if p.sl else 0.0)
            loss = mt5.order_calc_profit(p.type, p.symbol, p.volume, p.price_open, p.price_open - self.direction(p) * gap)
            risk = 100 * abs(loss or 0.0) / balance
            if p.symbol not in seen:
                seen.add(p.symbol)
                g.open.append({"symbol": p.symbol, "d": self.direction(p), "risk": risk})
            else:
                next(o for o in g.open if o["symbol"] == p.symbol)["risk"] += risk
        g.floating = 100 * min(0.0, floating) / balance
        return g

    def history(self, days=365, family=None):
        """Closed trades of this bot (or of the given magic numbers), newest first."""
        mt5, now = self.mt5, self.clock()
        deals = [d for d in (mt5.history_deals_get(int(now - days * 86400), int(now + 86400)) or []) if d.symbol]
        opened = {d.position_id: d for d in deals if d.entry == mt5.DEAL_ENTRY_IN and d.magic in (family or self.family)}
        rows = []
        for d in deals:
            o = opened.get(d.position_id)
            if o is not None and d.entry != mt5.DEAL_ENTRY_IN:
                rows.append({"symbol": o.symbol, "side": "BUY" if o.type == mt5.ORDER_TYPE_BUY else "SELL", "lot": d.volume,
                             "opened": o.time, "closed": d.time, "entry": o.price, "exit": d.price,
                             "usd": d.profit + d.swap + d.commission + o.commission})
        return sorted(rows, key=lambda r: -r["closed"])

    # ---------- decisions ----------
    def features(self, symbol):
        now = self.clock()
        bars = {tf: fetch(self.mt5, symbol, tf, BARS, now) for tf in set(self.tfs.values())}
        return build(bars, self.tfs, self.preset.get("range_period", "day"))

    def handle_symbol(self, symbol):
        now = self.clock()
        due = int(now // self.base * self.base)
        if self.done.get(symbol) == due:
            return None
        fresh = now - due <= ENTRY_WINDOW
        if fresh:
            # Wait for the first tick of the new bar; only then is the old bar final.
            tick = self.mt5.symbol_info_tick(symbol)
            if tick is None or tick.time < due:
                return None
        f = self.features(symbol)
        i = len(f["tc"]) - 1
        if fresh and int(f["tc"][i]) != due:
            return None
        x = evaluate(f, i, self.cfg["symbols"][symbol]["market"], self.preset, self.cfg["risk"]["max_spread_atr"])
        x["symbol"], x["price"] = symbol, float(f["c"][i])
        self.done[symbol] = due
        self.last[symbol] = x
        if x["signal"] in ("BUY", "SELL"):
            x["action"] = self.enter(symbol, x) if fresh else "signal ya zamani, imeachwa"
            log.info("%s %s | %s | SL %.5f | %s | %s", x["signal"], symbol, x["regime"], x["sl"], x["narrative"], x["action"])
        elif self.base >= 14400 or symbol not in self.quiet:
            self.quiet.add(symbol)      # fast timeframes log their waiting state once, not every bar
            log.info("%s %s | %s | %s%s", x["signal"], symbol, x["regime"], x["reason"], self.watch_text(x))
        self.record(x)
        return x

    @staticmethod
    def watch_text(x):
        if x.get("watch_buy"):
            return f" | bei {x['price']:.5g}, inasubiri BUY juu ya {x['watch_buy']:.7g}"
        if x.get("watch_sell"):
            return f" | bei {x['price']:.5g}, inasubiri SELL chini ya {x['watch_sell']:.7g}"
        return ""

    def plan(self, symbol, x):
        """Order requests for a signal at the current price, or a reason text."""
        mt5, d = self.mt5, x["d"]
        info, tick = mt5.symbol_info(symbol), mt5.symbol_info_tick(symbol)
        if tick.ask - tick.bid > self.cfg["risk"]["max_spread_atr"] * x["atr"]:
            return "spread kubwa mno"
        price = tick.ask if d > 0 else tick.bid
        sl = price - d * x["trail"] if x.get("trail") else x["sl"]
        if (price - sl) * d <= 0.3 * x["atr"]:
            return "bei imeshakaribia stop"
        kind = mt5.ORDER_TYPE_BUY if d > 0 else mt5.ORDER_TYPE_SELL
        loss = mt5.order_calc_profit(kind, symbol, 1.0, price, sl)
        if loss is None or loss >= 0:
            return f"imeshindwa kupima risk {mt5.last_error()}"
        equity = mt5.account_info().equity
        pct = self.cfg["risk"]["risk_per_trade_pct"] * x["size"]
        small = 0 if self.mode == "real" else self.cfg["risk"].get("small_account_max_pct", 0)
        lots = pick_lots(equity, pct, -loss, info.volume_step, info.volume_min, info.volume_max, small)
        if lots is None:
            need = -loss * info.volume_min / (max(pct, small) / 100)
            return f"akaunti ndogo: lot {info.volume_min} inahitaji angalau {need:,.0f} kwa risk ya {max(pct, small):.2f}%"
        legs = [(min(round(sum(lots), 8), info.volume_max), 0.0)] if x.get("trail") else \
            [(v, tp) for v, tp in zip(lots, x["tps"]) if v > 0]
        fill = mt5.ORDER_FILLING_FOK if info.filling_mode & 1 else mt5.ORDER_FILLING_IOC
        return [{
            "action": mt5.TRADE_ACTION_DEAL, "symbol": symbol, "volume": float(v), "type": kind, "price": price,
            "sl": round(sl, info.digits), "tp": round(tp, info.digits) if tp else 0.0,
            "deviation": int(max(1, 0.05 * x["atr"] / info.point)), "magic": self.magic,
            "comment": f"dino {self.preset_name}"[:27], "type_time": mt5.ORDER_TIME_GTC, "type_filling": fill,
        } for v, tp in legs]

    def enter(self, symbol, x):
        g = self.gate()
        why = g.check(int(self.clock()), symbol, x["d"])
        if why is None:
            day = int(self.clock()) // 86400 * 86400
            if sum(p for t, p in g.closed if t >= day) + g.floating <= -self.cfg["risk"]["daily_loss_pct"]:
                why = "daily loss limit"
        if why:
            return f"imezuiwa: {why}"
        if self.stopped():
            return "imezuiwa: faili la STOP lipo"
        reqs = self.plan(symbol, x)
        if isinstance(reqs, str):
            return f"imezuiwa: {reqs}"
        eq = self.mt5.account_info().equity
        risk = sum(100 * abs(self.mt5.order_calc_profit(r["type"], symbol, r["volume"], r["price"], r["sl"]) or 0.0) / eq for r in reqs)
        if not g.room_for(risk):
            return f"imezuiwa: hatari ya jumla ingezidi {self.cfg['risk']['max_total_open_risk_pct']:g}%"
        lots = "+".join(f"{r['volume']:g}" for r in reqs)
        if self.mode == "signal":
            return f"SIGNAL TU, hakuna order (lot {lots})"
        self.check_account()
        ok = 0
        for r in reqs:
            res = self.mt5.order_send(r)
            if res is not None and res.retcode == self.mt5.TRADE_RETCODE_DONE:
                ok += 1
            else:
                # Not retried: an unclear answer could otherwise become a double position.
                log.error("order %s imekataliwa: %s", symbol, res.comment if res else self.mt5.last_error())
        return f"orders {ok}/{len(reqs)} zimefunguliwa (lot {lots})"

    # ---------- trailing stop ----------
    def manage(self):
        if self.preset.get("mode") != "trend" or self.mode == "signal":
            return
        tf = self.tfs["micro"]
        step = TF_SECONDS[tf]
        path = self.folder / "logs" / f"trail_{self.preset_name}.json"
        known = json.loads(path.read_text()) if path.exists() else {}
        dist = {}
        for p in self.positions(own=True):
            d, key = self.direction(p), str(p.ticket)
            # The first stop is one full trail distance away; remember it before moving anything.
            dist[key] = known.get(key) or (abs(p.price_open - p.sl) if p.sl else None)
            if not dist[key]:
                b = fetch(self.mt5, p.symbol, self.tfs["base"], BARS, self.clock())
                dist[key] = self.preset["trail_atr"] * float(atr(b)[-1])
            b = fetch(self.mt5, p.symbol, tf, BARS, self.clock())
            w = b["t"] >= p.time // step * step
            best = p.price_open
            if w.any():
                best = max(best, float(b["h"][w].max())) if d > 0 else min(best, float((b["l"] + b["spread"])[w].min()))
            info = self.mt5.symbol_info(p.symbol)
            sl = round(best - d * dist[key], info.digits)
            if not p.sl:
                log.warning("%s #%s haina stop loss, inawekwa", p.symbol, p.ticket)
            elif (sl - p.sl) * d < 0.02 * dist[key]:
                continue        # only ever tightens
            tick = self.mt5.symbol_info_tick(p.symbol)
            if ((tick.bid if d > 0 else tick.ask) - sl) * d <= 0:
                res = self.mt5.order_send({
                    "action": self.mt5.TRADE_ACTION_DEAL, "symbol": p.symbol, "volume": p.volume, "position": p.ticket,
                    "type": self.mt5.ORDER_TYPE_SELL if d > 0 else self.mt5.ORDER_TYPE_BUY,
                    "price": tick.bid if d > 0 else tick.ask, "deviation": 1000, "magic": self.magic,
                    "comment": "dino trail", "type_time": self.mt5.ORDER_TIME_GTC,
                    "type_filling": self.mt5.ORDER_FILLING_FOK if info.filling_mode & 1 else self.mt5.ORDER_FILLING_IOC})
                word = "imefungwa, bei ilipita stop"
            else:
                res = self.mt5.order_send({"action": self.mt5.TRADE_ACTION_SLTP, "symbol": p.symbol,
                                           "position": p.ticket, "sl": sl, "tp": p.tp, "magic": self.magic})
                word = f"stop {p.sl} -> {sl}"
            good = res is not None and res.retcode == self.mt5.TRADE_RETCODE_DONE
            (log.info if good else log.error)("%s #%s %s%s", p.symbol, p.ticket, word, "" if good else " IMESHINDWA")
        self.dist = dist
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dist))

    # ---------- records ----------
    def record(self, x):
        d = self.folder / "logs"
        d.mkdir(parents=True, exist_ok=True)
        f = d / "decisions.csv"
        new = not f.exists()
        with open(f, "a", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(["time_utc", "symbol", "signal", "regime", "session", "price", "sl", "reason", "action"])
            w.writerow([time.strftime("%Y-%m-%d %H:%M", time.gmtime(x["time"])), x["symbol"], x["signal"], x["regime"],
                        x["session"], x["price"], x.get("sl", ""), x["reason"], x.get("action", "")])

    def step(self):
        """One pass. Trailing comes first: protecting open trades matters more than new ones."""
        self.manage()
        for s in self.symbols:
            self.handle_symbol(s)


def replay_equal(f_full, f_live, market, preset, n):
    """Share of the last n bars where a short live history gives the same decision as a long one."""
    same = 0
    for k in range(1, n + 1):
        a = evaluate(f_full, len(f_full["tc"]) - k, market, preset)
        b = evaluate(f_live, len(f_live["tc"]) - k, market, preset)
        same += a["signal"] == b["signal"] and a["time"] == b["time"] and np.isclose(a.get("sl", 0), b.get("sl", 0), rtol=1e-6)
    return same / n
