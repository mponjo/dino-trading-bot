"""Simulated account. Prices come from MetaTrader 5; orders stay in a JSON file and never reach the broker.

It answers the same calls as the MetaTrader5 module, so the bot runs the same code in both cases.
"""
import json
import time
from types import SimpleNamespace as NS


class PaperMT5:
    def __init__(self, mt5, path, balance=1000.0, clock=time.time):
        self.mt5, self.path, self.clock = mt5, path, clock
        if path.exists():
            self.s = json.loads(path.read_text())
        else:
            self.s = {"balance": float(balance), "next": 1, "positions": [], "deals": []}

    def __getattr__(self, name):
        return getattr(self.mt5, name)      # prices, symbol data and constants

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.s, indent=1))
        tmp.replace(self.path)

    def _profit(self, p, price):
        v = self.mt5.order_calc_profit(p["type"], p["symbol"], p["volume"], p["price_open"], price)
        if v is None:
            raise ConnectionError(f"order_calc_profit: {self.mt5.last_error()}")
        return v

    def _swap(self, p, until):
        i = self.mt5.symbol_info(p["symbol"])
        if i.swap_mode != 1:
            return 0.0
        nights = (int(until) - 75600) // 86400 - (p["time"] - 75600) // 86400
        points = i.swap_long if p["type"] == self.mt5.ORDER_TYPE_BUY else i.swap_short
        return nights * points * i.point * i.trade_tick_value / i.trade_tick_size * p["volume"]

    def _exit_price(self, p):
        t = self.mt5.symbol_info_tick(p["symbol"])
        return t.bid if p["type"] == self.mt5.ORDER_TYPE_BUY else t.ask

    # ---------- the calls the bot makes ----------
    def positions_get(self):
        return tuple(NS(**{k: v for k, v in p.items() if k != "checked"}, profit=self._profit(p, self._exit_price(p)),
                        swap=self._swap(p, self.clock()), price_current=self._exit_price(p)) for p in self.s["positions"])

    def account_info(self):
        eq = self.s["balance"] + sum(p.profit + p.swap for p in self.positions_get())
        return NS(balance=self.s["balance"], equity=eq, trade_mode=self.mt5.ACCOUNT_TRADE_MODE_DEMO,
                  margin_mode=self.mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING)

    def history_deals_get(self, a, b):
        return tuple(NS(**d) for d in self.s["deals"] if a <= d["time"] <= b)

    def _deal(self, p, entry, price, when, profit=0.0, swap=0.0):
        self.s["deals"].append({"symbol": p["symbol"], "position_id": p["ticket"], "entry": entry, "type": p["type"],
                                "magic": p["magic"], "time": int(when), "price": price, "volume": p["volume"],
                                "profit": round(profit, 2), "swap": round(swap, 2), "commission": 0.0})

    def _close(self, p, price, when):
        profit, swap = self._profit(p, price), self._swap(p, when)
        self._deal(p, 1, price, when, profit, swap)
        self.s["balance"] = round(self.s["balance"] + profit + swap, 2)
        self.s["positions"].remove(p)

    def order_send(self, q):
        now = int(self.clock())
        pos = next((p for p in self.s["positions"] if p["ticket"] == q.get("position")), None)
        if "position" in q and pos is None:
            return NS(retcode=10036, comment="Position not found")
        if q["action"] == self.mt5.TRADE_ACTION_SLTP:
            pos["sl"], pos["tp"] = q["sl"], q["tp"]
        elif pos is not None:
            self._close(pos, self._exit_price(pos), now)
        else:
            p = {"ticket": self.s["next"], "symbol": q["symbol"], "type": q["type"], "magic": q["magic"], "volume": q["volume"],
                 "price_open": q["price"], "sl": q["sl"], "tp": q["tp"], "time": now, "checked": now // 60 * 60 + 60}
            self.s["next"] += 1
            self.s["positions"].append(p)
            self._deal(p, self.mt5.DEAL_ENTRY_IN, q["price"], now)
        self.save()
        return NS(retcode=self.mt5.TRADE_RETCODE_DONE, comment="paper")

    def check_stops(self):
        """Closes positions whose stop or target was touched, including while the program was off."""
        now, changed = int(self.clock()), False
        for p in list(self.s["positions"]):
            buy, info = p["type"] == self.mt5.ORDER_TYPE_BUY, self.mt5.symbol_info(p["symbol"])
            end = now // 60 * 60
            if end > p["checked"]:
                r = self.mt5.copy_rates_range(p["symbol"], self.mt5.TIMEFRAME_M1, p["checked"], end - 1)
                if r is None:
                    continue
                for b in r:
                    add = 0.0 if buy else float(b["spread"]) * info.point
                    o, h, l = float(b["open"]) + add, float(b["high"]) + add, float(b["low"]) + add
                    # Stop first: the worse outcome is assumed when one bar touches both.
                    if p["sl"] and (l <= p["sl"] if buy else h >= p["sl"]):
                        self._close(p, min(p["sl"], o) if buy else max(p["sl"], o), int(b["time"]))
                        break
                    if p["tp"] and (h >= p["tp"] if buy else l <= p["tp"]):
                        self._close(p, p["tp"], int(b["time"]))
                        break
                p["checked"], changed = end, True
            if p in self.s["positions"]:
                px = self._exit_price(p)
                if (p["sl"] and (px <= p["sl"] if buy else px >= p["sl"])) or (p["tp"] and (px >= p["tp"] if buy else px <= p["tp"])):
                    self._close(p, px, now)
                    changed = True
        if changed:
            self.save()
