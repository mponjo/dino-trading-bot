"""Risk and discipline gates (step 14). Shared by the backtest and the live bot."""
import math

DAY = 86400


class Gate:
    def __init__(self, cfg):
        self.r, self.symbols = cfg["risk"], cfg["symbols"]
        self.open = []       # dicts: symbol, d
        self.closed = []     # (time, result in % of balance), in time order

    def room_for(self, risk_pct):
        """False when this trade would lift the risk of all open trades above the limit.
        Each trade counts with the risk it was opened with ("risk", in % of equity)."""
        limit = self.r.get("max_total_open_risk_pct", 0)
        return not limit or sum(o.get("risk", 0.0) for o in self.open) + risk_pct <= limit

    def check(self, now, symbol, d):
        """Returns the reason a new trade is not allowed, or None."""
        r, me = self.r, self.symbols[symbol]
        if len(self.open) >= r["max_open_trades"]:
            return "max open trades"
        for o in self.open:
            if o["symbol"] == symbol:
                return "already in this symbol"
            other = self.symbols[o["symbol"]]
            if other["group"] == me["group"] and other["sign"] * o["d"] == me["sign"] * d:
                return "correlated trade open"
        day = now // DAY * DAY
        week = ((now // DAY + 3) // 7 * 7 - 3) * DAY
        today = this_week = 0.0
        streak, last, counting = 0, 0, True
        for t, p in reversed(self.closed):
            if t >= day:
                today += p
            if t >= week:
                this_week += p
            if counting and p < 0:
                streak += 1
                last = max(last, t)
            else:
                counting = False
            if t < week and not counting:
                break
        if today <= -r["daily_loss_pct"]:
            return "daily loss limit"
        if this_week <= -r["weekly_loss_pct"]:
            return "weekly loss limit"
        if streak >= r["max_consecutive_losses"] and now < last + r["cooldown_hours"] * 3600:
            return "cooldown after losses"
        return None


def split_lots(risk_money, loss_per_lot, step, vmin, vmax):
    """Splits a position over TP1/2/3. Returns three lot sizes, or None if even the
    smallest allowed position would risk more than risk_money."""
    if loss_per_lot <= 0 or risk_money <= 0:
        return None
    steps = int(math.floor(risk_money / loss_per_lot / step + 1e-9))
    least = max(1, int(round(vmin / step)))
    if steps < least:
        return None
    steps = min(steps, 3 * int(vmax / step))
    part = steps // 3
    if part >= least:
        lots = [part, part, steps - 2 * part]
    elif steps >= 2 * least:
        lots = [steps // 2, steps - steps // 2, 0]
    else:
        lots = [0, steps, 0]
    return [round(x * step, 8) for x in lots]


def pick_lots(equity, pct, loss_per_lot, step, vmin, vmax, small_max_pct=0.0):
    """Lots for the normal risk. If that is below the broker's minimum, the minimum lot is
    allowed as long as it risks no more than small_max_pct of equity (0 turns this off)."""
    lots = split_lots(equity * pct / 100, loss_per_lot, step, vmin, vmax)
    if lots is None and small_max_pct and 0 < loss_per_lot * vmin <= equity * small_max_pct / 100:
        lots = [0, vmin, 0]
    return lots
