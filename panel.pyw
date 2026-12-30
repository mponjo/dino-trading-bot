"""Dirisha la Dino: button moja, trades wazi, ushindi na hasara.

Button OFF: trades za majaribio tu (paper). Button ON: orders kwenye MT5, akaunti ya DEMO tu.
Every MT5 call happens in the worker thread; the window only shows what the worker hands over.
"""
import ctypes
import json
import logging
import logging.handlers
import msvcrt
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from dino.backtest import portfolio_money, scan_symbol
from dino.data import CACHE, connect, drop_fake_intraday, fetch, load_config, save
from dino.features import atr
from dino.live import LOGS, Bot, Refused
from dino.paper import PaperMT5

HISTORY_FROM = 1767225600       # 2026-01-01
log = logging.getLogger("dino")


def when(t):
    return time.strftime("%d/%m/%Y %H:%M", time.localtime(t))


def money(x):
    return f"{'-' if x < 0 else '+'}${abs(x):,.2f}"


class Worker(threading.Thread):
    def __init__(self, cfg):
        super().__init__(daemon=True)
        self.cfg, self.on, self.lives, self.mt5 = cfg, False, None, None
        self.commands, self.out = queue.Queue(), queue.Queue()
        self.quit = threading.Event()

    def make_live(self):
        """The bots for the MT5 account. Refused (with a reason) on anything but a demo account."""
        out = []
        for paper in self.papers:
            if paper.preset.get("paper_only"):
                continue
            bot = Bot(self.mt5, self.cfg, paper.preset_name, "demo")
            bot.done, bot.last = paper.done, paper.last     # one bar is handled once, whoever is active
            out.append(bot)
        return out

    def start_up(self):
        self.mt5 = connect(self.cfg)
        folder = LOGS / "paper"
        # One simulated account per strategy, so an unproven one cannot distort the other.
        self.papers = []
        for n in self.cfg["active_presets"]:
            sim = PaperMT5(self.mt5, folder / f"account_{n}.json", self.cfg.get("paper_balance", 1000))
            bot = Bot(sim, self.cfg, n, "paper", folder=folder)
            bot.stop_file = LOGS.parent / "STOP"
            self.papers.append(bot)

    def past(self):
        """What the rules would have done this year with the paper balance, on fresh history."""
        spec, rows, last = {}, [], {}
        jobs = [(b.preset, s) for b in self.papers for s in b.symbols]
        need = {s: {tf for p, x in jobs if x == s for tf in p["timeframes"].values()} for _, s in jobs}
        for s in need:
            i = self.mt5.symbol_info(s)
            sw = [i.swap_long * i.point, i.swap_short * i.point] if i.swap_mode == 1 else [0.0, 0.0]
            spec[s] = {"swap": sw, "point": i.point, "value": i.trade_tick_value / i.trade_tick_size,
                       "vmin": i.volume_min, "step": i.volume_step, "vmax": i.volume_max}
            for tf in need[s]:
                b = drop_fake_intraday(fetch(self.mt5, s, tf, 99000), tf)
                save(s, tf, b)
                last[s, tf] = int(b["t"][-1])
        path = CACHE / "meta.json"
        path.write_text(json.dumps({**(json.loads(path.read_text()) if path.exists() else {}), **spec}, indent=1))
        for b in self.papers:
            p, tfs = b.preset, b.preset["timeframes"]
            sigs = [{**x, "end": last[s, tfs["micro"]], "tf": tfs["base"]} for s in b.symbols
                    for x in scan_symbol((s, self.cfg, p, HISTORY_FROM, int(time.time())))[1]]
            sigs.sort(key=lambda x: x["time"])
            rows += portfolio_money(self.cfg, sigs, self.cfg.get("paper_balance", 1000), spec)[0]
        rows.sort(key=lambda x: x["time"])
        return [{"symbol": x["symbol"], "side": x["signal"], "lot": x["lot"], "opened": x["time"], "closed": x["exit"], "tf": x["tf"],
                 "usd": x["usd"], "open": x["exit"] >= x["end"]} for x in reversed(rows)]

    def switch(self, want):
        if want:
            self.lives = self.make_live()
        self.on = want
        log.info("BUTTON %s", "IMEWASHWA: trades mpya zinakwenda MT5 (demo)" if want else "IMEZIMWA: trades mpya ni za majaribio tu")

    def test_magic(self):
        return self.cfg["magic"] + self.cfg["test_trade"]["magic_offset"]

    def test_request(self, d):
        """The smallest possible trade with a stop loss and a take profit at the same distance.
        It has its own magic number, so it never counts in the results or limits of the strategies."""
        m, c = self.mt5, self.cfg["test_trade"]
        s = c["symbol"]
        Bot(m, self.cfg, "trend_core", "demo")       # refuses anything but a demo account with algo trading on
        if (LOGS.parent / "STOP").exists():
            raise Refused("Faili la STOP lipo")
        if any(p.magic == self.test_magic() for p in m.positions_get() or []):
            raise Refused("Trade ya jaribio tayari iko wazi")
        if not m.symbol_select(s, True):
            raise Refused(f"{s}: haipo kwa broker huyu")
        info, tick = m.symbol_info(s), m.symbol_info_tick(s)
        price = tick.ask if d > 0 else tick.bid
        gap = c["stop_atr_h1"] * float(atr(fetch(m, s, "H1", 300))[-1])
        kind = m.ORDER_TYPE_BUY if d > 0 else m.ORDER_TYPE_SELL
        loss = m.order_calc_profit(kind, s, info.volume_min, price, price - d * gap)
        if loss is None or 100 * -loss > c["max_risk_pct"] * m.account_info().equity:
            raise Refused(f"Hatari ya trade ya jaribio ingezidi {c['max_risk_pct']:g}% ya akaunti")
        return {"action": m.TRADE_ACTION_DEAL, "symbol": s, "volume": float(info.volume_min), "type": kind, "price": price,
                "sl": round(price - d * gap, info.digits), "tp": round(price + d * gap, info.digits),
                "deviation": int(max(1, 0.05 * gap / info.point)), "magic": self.test_magic(), "comment": "dino jaribio",
                "type_time": m.ORDER_TIME_GTC, "type_filling": m.ORDER_FILLING_FOK if info.filling_mode & 1 else m.ORDER_FILLING_IOC}, -loss

    def test_trade(self, d):
        """Runs only after the user picked BUY or SELL in the window."""
        try:
            r, loss = self.test_request(d)
        except Refused as e:
            self.out.put(("note", f"Trade ya jaribio haikufunguliwa.\n\n{e}"))
            return
        res = self.mt5.order_send(r)
        if res is not None and res.retcode == self.mt5.TRADE_RETCODE_DONE:
            text = (f"Trade ya jaribio imefunguliwa: {'BUY' if d > 0 else 'SELL'} {r['symbol']} lot {r['volume']:g}\n"
                    f"Stop loss {r['sl']}, take profit {r['tp']}\nHasara ya juu ni takriban ${loss:,.2f}.")
        else:
            text = f"MT5 imekataa trade ya jaribio: {res.comment if res else self.mt5.last_error()}"
        log.info("%s", text.replace("\n", " | "))
        self.out.put(("note", text))

    def keep_awake(self, on):
        """Stops Windows from going to sleep while real MT5 trades depend on this window.
        Applies to this thread only and ends with it; the screen may still turn off."""
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (0x00000001 if on else 0))

    def cycle(self):
        t = self.mt5.terminal_info()
        if t is None or not t.connected:
            raise ConnectionError("MT5 haijaunganishwa na broker. Angalia internet.")
        for bot in self.papers:
            bot.mt5.check_stops()
            bot.manage()
        if self.lives is None:
            # Trades opened in an earlier run still need their trailing stop, even with the button off.
            mine = [p for p in (self.mt5.positions_get() or []) if p.magic in self.papers[0].family]
            if mine:
                self.lives = self.make_live()
        for bot in self.lives or []:
            bot.check_account()
            bot.manage()
        live = {b.preset_name: b for b in self.lives or []} if self.on else {}
        for paper in self.papers:
            bot = live.get(paper.preset_name, paper)
            for s in bot.symbols:
                bot.handle_symbol(s)

    def snapshot(self):
        acc, rows, closed = self.mt5.account_info(), [], []
        if acc is None:
            raise ConnectionError("MT5 haijaingia kwenye akaunti")
        for kind, bot in [("MAJARIBIO", b) for b in self.papers] + [("MT5", b) for b in self.lives or []]:
            tf = bot.tfs["base"]
            for p in bot.positions():
                rows.append({"kind": kind, "tf": tf, "symbol": p.symbol, "side": "BUY" if bot.direction(p) > 0 else "SELL", "lot": p.volume,
                             "opened": p.time, "entry": p.price_open, "now": p.price_current, "sl": p.sl, "usd": p.profit + p.swap})
            closed += [{**r, "kind": kind, "tf": tf} for r in bot.history()]
        for p in self.mt5.positions_get() or []:
            if p.magic == self.test_magic():
                rows.append({"kind": "JARIBIO", "tf": "-", "symbol": p.symbol, "side": "BUY" if p.type == self.mt5.POSITION_TYPE_BUY else "SELL",
                             "lot": p.volume, "opened": p.time, "entry": p.price_open, "now": p.price_current, "sl": p.sl, "usd": p.profit + p.swap})
        closed += [{**r, "kind": "JARIBIO", "tf": "-"} for r in Bot(self.mt5, self.cfg, "trend_core").history(family={self.test_magic()})]
        return {"demo": acc.trade_mode == self.mt5.ACCOUNT_TRADE_MODE_DEMO, "balance": acc.balance, "equity": acc.equity,
                "paper": [(b.tfs["base"], b.mt5.account_info().equity) for b in self.papers], "on": self.on, "open": rows, "closed": sorted(closed, key=lambda r: -r["closed"]),
                "last": [{**x, "tf": b.tfs["base"]} for b in self.papers for x in b.last.values()]}

    def run(self):
        ready, fails, past_due = False, 0, 0.0
        while not self.quit.is_set():
            wait = 5
            try:
                if not ready:
                    self.start_up()
                    ready = True
                try:
                    while True:
                        c = self.commands.get_nowait()
                        self.switch(c) if isinstance(c, bool) else self.test_trade(c[1])
                except queue.Empty:
                    pass
                self.cycle()
                snap = self.snapshot()
                self.keep_awake(self.on or any(r["kind"] == "MT5" for r in snap["open"]))
                self.out.put(("state", snap))
                if time.time() > past_due:
                    past_due = time.time() + 6 * 3600
                    self.out.put(("past", self.past()))
                fails = 0
            except (Refused, SystemExit) as e:
                # Wrong account, algo trading off or MT5 closed: back to paper, tell the user why.
                self.on, self.lives = False, None
                log.error("%s", e)
                self.out.put(("error", (str(e), self.on)))
                wait = 15
            except Exception as e:
                fails += 1
                log.exception("hitilafu ya %d mfululizo", fails)
                self.out.put(("error", (f"{type(e).__name__}: {e}", self.on)))
                wait = min(120, 10 * fails)
                if self.mt5 is not None:
                    self.mt5.shutdown()
                    self.mt5.initialize(self.cfg["terminal_path"])
            end = time.time() + wait
            while time.time() < end and self.commands.empty() and not self.quit.is_set():
                time.sleep(0.2)
        if self.mt5 is not None:
            self.mt5.shutdown()


BG, CARD, TEXT, DIM, GREEN, RED, BLUE = "#12161f", "#1c2230", "#e8ecf4", "#93a0b8", "#2fbf71", "#e5534b", "#3d7bfd"


class Panel:
    COLS = {
        "open": [("kind", "Aina", 95), ("symbol", "Soko", 85), ("tf", "Bar", 50), ("side", "Upande", 65), ("lot", "Lot", 55), ("opened", "Ilifunguliwa", 130),
                 ("entry", "Bei ya kuingia", 105), ("now", "Bei sasa", 95), ("sl", "Stop loss", 95), ("usd", "Faida/Hasara $", 110)],
        "closed": [("kind", "Aina", 95), ("symbol", "Soko", 85), ("tf", "Bar", 50), ("side", "Upande", 65), ("lot", "Lot", 55), ("opened", "Ilifunguliwa", 130),
                   ("closed", "Ilifungwa", 130), ("result", "Matokeo", 90), ("usd", "Faida/Hasara $", 110)],
        "market": [("symbol", "Soko", 85), ("tf", "Bar", 55), ("price", "Bei ya kufunga", 120), ("wait", "Inasubiri nini", 430), ("time", "Ilikaguliwa", 130)],
        "past": [("symbol", "Soko", 85), ("tf", "Bar", 50), ("side", "Upande", 65), ("lot", "Lot", 55), ("opened", "Ilifunguliwa", 130), ("closed", "Ilifungwa", 130),
                 ("result", "Matokeo", 100), ("usd", "Faida/Hasara $", 110)],
    }

    def __init__(self, root, worker):
        self.root, self.w, self.state, self.pending, self.seen_past, self.known = root, worker, None, False, False, None
        root.title("Dino Trading Bot")
        root.geometry("980x640")
        root.minsize(860, 520)
        root.configure(bg=BG)
        st = ttk.Style()
        st.theme_use("clam")
        st.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=TEXT, rowheight=26, borderwidth=0, font=("Segoe UI", 10))
        st.configure("Treeview.Heading", background="#273046", foreground=TEXT, font=("Segoe UI Semibold", 9), relief="flat")
        st.map("Treeview", background=[("selected", "#33415f")])
        st.configure("TNotebook", background=BG, borderwidth=0)
        st.configure("TNotebook.Tab", background=CARD, foreground=DIM, padding=(14, 7), font=("Segoe UI", 10))
        flat = {"bordercolor": CARD, "lightcolor": CARD, "darkcolor": CARD}
        for name in ("Treeview", "TNotebook", "TNotebook.Tab"):
            st.configure(name, **flat)
        st.configure("Treeview.Heading", bordercolor="#273046", lightcolor="#273046", darkcolor="#273046")
        st.map("Treeview.Heading", background=[("active", "#33415f")])
        st.configure("Vertical.TScrollbar", background="#33415f", troughcolor=CARD, arrowcolor=TEXT, **flat)
        st.map("Vertical.TScrollbar", background=[("disabled", CARD), ("active", "#46587f")])
        st.map("TNotebook.Tab", background=[("selected", "#273046")], foreground=[("selected", TEXT)])

        top = tk.Frame(root, bg=BG)
        top.pack(fill="x", padx=16, pady=(14, 6))
        left = tk.Frame(top, bg=BG)
        left.pack(side="left", fill="x", expand=True)
        self.mode = tk.Label(left, text="Inaunganisha na MT5...", bg=BG, fg=TEXT, font=("Segoe UI Semibold", 15), anchor="w")
        self.mode.pack(fill="x")
        self.account = tk.Label(left, text="", bg=BG, fg=DIM, font=("Segoe UI", 10), anchor="w")
        self.account.pack(fill="x")
        self.button = tk.Button(top, text="ANZA KUTRADE KWENYE MT5", command=self.click, state="disabled", bg=GREEN, fg="white",
                                activebackground="#279e5e", activeforeground="white", disabledforeground="#d5dbe8", relief="flat", bd=0,
                                font=("Segoe UI Semibold", 12), padx=22, pady=12, cursor="hand2")
        self.button.pack(side="right")
        self.tester = tk.Button(top, text="Trade ya jaribio", command=self.ask_test, state="disabled", bg="#273046", fg=TEXT, activebackground="#33415f",
                                activeforeground=TEXT, disabledforeground=DIM, relief="flat", bd=0, font=("Segoe UI", 10), padx=14, pady=14, cursor="hand2")
        self.tester.pack(side="right", padx=10)
        self.error = tk.Label(root, text="", bg=BG, fg=RED, font=("Segoe UI", 10), anchor="w", justify="left", wraplength=930)
        self.error.pack(fill="x", padx=16)

        cards = tk.Frame(root, bg=BG)
        cards.pack(fill="x", padx=12, pady=6)
        self.cards = {}
        for k, name in (("open", "Trades wazi"), ("win", "Zilizoshinda"), ("loss", "Zilizopoteza"), ("rate", "Win rate"), ("usd", "Faida iliyofungwa")):
            c = tk.Frame(cards, bg=CARD, padx=14, pady=8)
            c.pack(side="left", fill="x", expand=True, padx=4)
            tk.Label(c, text=name, bg=CARD, fg=DIM, font=("Segoe UI", 9)).pack(anchor="w")
            self.cards[k] = tk.Label(c, text="-", bg=CARD, fg=TEXT, font=("Segoe UI Semibold", 17))
            self.cards[k].pack(anchor="w")

        self.book = ttk.Notebook(root)
        self.book.pack(fill="both", expand=True, padx=16, pady=(6, 14))
        self.tables, self.notes = {}, {}
        for key, name in (("open", "Trades wazi"), ("closed", "Zilizofungwa"), ("market", "Soko sasa"), ("past", "Historia ya backtest 2026")):
            f = tk.Frame(self.book, bg=CARD)
            self.book.add(f, text=name)
            self.notes[key] = tk.Label(f, text="Inapakia...", bg=CARD, fg=DIM, font=("Segoe UI", 10), anchor="w", justify="left", wraplength=920)
            self.notes[key].pack(fill="x", padx=10, pady=8)
            body = tk.Frame(f, bg=CARD)
            body.pack(fill="both", expand=True)
            t = ttk.Treeview(body, columns=[c[0] for c in self.COLS[key]], show="headings", selectmode="browse")
            for c, label, width in self.COLS[key]:
                t.heading(c, text=label, anchor="w")
                t.column(c, width=width, anchor="w", stretch=c in ("usd", "wait"))
            t.tag_configure("win", foreground="#5fdc9a")
            t.tag_configure("loss", foreground="#ff8a80")
            bar = ttk.Scrollbar(body, command=t.yview)
            t.configure(yscrollcommand=bar.set)
            bar.pack(side="right", fill="y")
            t.pack(side="left", fill="both", expand=True)
            self.tables[key] = t
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(200, self.poll)

    def click(self):
        s = self.state
        if s is None or self.pending:
            return
        if not s["on"]:
            if not s["demo"]:
                messagebox.showerror("Dino", "Akaunti iliyo wazi kwenye MT5 si DEMO. Button hii inafanya kazi kwenye demo tu.")
                return
            r = self.w.cfg["risk"]
            if not messagebox.askyesno("Dino", "Bot itafungua trades yenyewe kwenye MT5 yako.\n\n"
                                       f"Akaunti: DEMO, balance ${s['balance']:,.2f}\n"
                                       "Zinazokwenda MT5: mfumo wa H4 tu. Dhahabu M15 inabaki majaribio.\n"
                                       f"Risk kwa trade: {r['risk_per_trade_pct']}%, au lot ndogo kabisa ikiwa haizidi {r['small_account_max_pct']:g}% ya akaunti.\n"
                                       f"Hatari ya trades zote kwa pamoja: isizidi {r['max_total_open_risk_pct']:g}%.\n\nWasha?"):
                return
        self.pending = True
        self.button.config(state="disabled", text="Subiri...")
        self.w.commands.put(not s["on"])

    def ask_test(self):
        """BUY, SELL or nothing: the direction is the user's choice, the bot has no opinion here."""
        if not self.state or not self.state["demo"]:
            messagebox.showerror("Dino", "Trade ya jaribio inafanya kazi kwenye akaunti ya DEMO tu.")
            return
        c = self.w.cfg["test_trade"]
        w = self.dialog = tk.Toplevel(self.root, bg=BG, padx=22, pady=18)
        w.title("Trade ya jaribio")
        w.transient(self.root)
        w.resizable(False, False)
        tk.Label(w, bg=BG, fg=TEXT, font=("Segoe UI", 10), justify="left", wraplength=400, text=(
            f"Inafungua trade moja ya {c['symbol']} kwenye MT5 (DEMO), kwa lot ndogo kabisa, yenye stop loss na take profit.\n\n"
            f"Hasara haizidi takriban {c['max_risk_pct']:g}% ya akaunti. Hii SI signal ya bot. Ni ya kuona kama bot inaweza kufungua trade kwenye MT5.\n\n"
            "Chagua upande:")).pack(anchor="w")
        row = tk.Frame(w, bg=BG)
        row.pack(fill="x", pady=(16, 0))

        def pick(d):
            w.destroy()
            if d:
                self.w.commands.put(("test", d))
        self.choices = {}
        for name, d, color in (("BUY", 1, GREEN), ("SELL", -1, RED), ("Ghairi", 0, "#273046")):
            self.choices[name] = tk.Button(row, text=name, command=lambda d=d: pick(d), bg=color, fg="white", relief="flat", bd=0,
                                           font=("Segoe UI Semibold", 11), padx=20, pady=8, cursor="hand2")
            self.choices[name].pack(side="left", padx=(0, 10))
        w.geometry(f"+{self.root.winfo_rootx() + 260}+{self.root.winfo_rooty() + 120}")
        w.grab_set()

    def close(self):
        s = self.state
        mine = s and any(r["kind"] == "MT5" for r in s["open"])
        if (s and s["on"]) or mine:
            if not messagebox.askyesno("Dino", "Ukifunga dirisha, bot inazima.\n\nTrades zilizo wazi kwenye MT5 zinabaki na stop loss yao, "
                                       "lakini haitasogezwa mpaka ufungue tena.\n\nFunga?"):
                return
        self.w.quit.set()
        self.root.after(300, self.root.destroy)

    def fill(self, key, rows):
        t = self.tables[key]
        t.delete(*t.get_children())
        for r in rows:
            v = []
            for c, _, _ in self.COLS[key]:
                x = r.get(c, "")
                if c in ("opened", "closed", "time") and x:
                    x = when(x)
                elif c == "usd":
                    x = f"{x:+,.2f}"
                elif isinstance(x, float):
                    x = f"{x:.10g}"
                v.append(x)
            t.insert("", "end", values=v, tags=(() if "usd" not in r else ("win",) if r["usd"] > 0 else ("loss",)))

    def notify(self, s):
        """Sound and a flashing taskbar button when a trade opens or closes."""
        now = {("wazi", r["kind"], r["symbol"], r["opened"]) for r in s["open"]} | {("imefungwa", r["kind"], r["symbol"], r["closed"]) for r in s["closed"]}
        if self.known is not None and now - self.known:
            self.root.bell()
            self.root.title("Dino: " + ", ".join(f"{k[2]} {k[0]} ({k[1]})" for k in sorted(now - self.known, key=str)))
            ctypes.windll.user32.FlashWindow(ctypes.windll.user32.GetParent(self.root.winfo_id()), True)
        self.known = now

    def show(self, s):
        self.notify(s)
        self.state, self.pending = s, False
        kind = "MT5" if s["on"] else "MAJARIBIO"
        self.error.config(text="")
        self.mode.config(text="INATRADE KWENYE MT5 (DEMO)" if s["on"] else "MAJARIBIO: hakuna order inayotumwa MT5", fg=GREEN if s["on"] else TEXT)
        self.account.config(text=f"MT5 {'DEMO' if s['demo'] else 'AKAUNTI HALISI'}: balance ${s['balance']:,.2f}, equity ${s['equity']:,.2f}"
                                 "     |     Majaribio: " + ", ".join(f"{tf} ${e:,.2f}" for tf, e in s["paper"]))
        self.button.config(state="normal", text="SIMAMISHA TRADES MPYA" if s["on"] else "ANZA KUTRADE KWENYE MT5", bg=RED if s["on"] else GREEN,
                           activebackground="#c2423b" if s["on"] else "#279e5e")
        busy = any(r["kind"] == "JARIBIO" for r in s["open"])
        self.tester.config(state="disabled" if busy else "normal", text="Jaribio liko wazi" if busy else "Trade ya jaribio")
        done = [r for r in s["closed"] if r["kind"] == kind]
        win, loss = sum(r["usd"] > 0 for r in done), sum(r["usd"] <= 0 for r in done)
        usd = sum(r["usd"] for r in done)
        for k, v in (("open", sum(r["kind"] == kind for r in s["open"])), ("win", win), ("loss", loss),
                     ("rate", f"{100 * win / len(done):.0f}%" if done else "-"), ("usd", money(usd))):
            self.cards[k].config(text=v, fg=TEXT if k != "usd" or not done else (GREEN if usd > 0 else RED))
        self.fill("open", s["open"])
        self.fill("closed", [{**r, "result": "USHINDI" if r["usd"] > 0 else "HASARA"} for r in s["closed"]])
        rows = []
        for x in s["last"]:
            wait = (f"BUY ikifunga juu ya {x['watch_buy']:.7g}" if x.get("watch_buy") else
                    f"SELL ikifunga chini ya {x['watch_sell']:.7g}" if x.get("watch_sell") else "Trend haijaeleweka, inasubiri")
            if x["signal"] in ("BUY", "SELL"):
                wait = f"{x['signal']}: {x.get('action', '')}"
            elif x["signal"] == "BLOCKED":
                wait = f"Imezuiwa: {x['reason']}"
            rows.append({"symbol": x["symbol"], "tf": x["tf"], "price": x["price"], "wait": wait, "time": x["time"]})
        self.fill("market", rows)
        self.notes["open"].config(text="Hakuna trade iliyo wazi. Bot hufungua takriban trades 3 kwa wiki, kwa hiyo siku nyingine hapa patakuwa patupu."
                                  if not s["open"] else "MAJARIBIO = trade ya karatasi. MT5 = trade ya bot kwenye akaunti yako. JARIBIO = trade ya jaribio uliyofungua wewe. Dhahabu ya M15 ni ya majaribio tu, hata button ikiwashwa.")
        self.notes["closed"].config(text="Hakuna trade iliyofungwa bado tangu bot ianze." if not s["closed"] else "Mpya ziko juu. Namba za juu zinahesabu aina iliyowashwa sasa tu.")
        self.notes["market"].config(text="Bot inakagua kila bar inapofunga: M15 kila dakika 15, H4 kila saa 4.")

    def show_past(self, rows):
        self.fill("past", [{**r, "result": "BADO WAZI" if r["open"] else "USHINDI" if r["usd"] > 0 else "HASARA"} for r in rows])
        start = self.w.cfg.get("paper_balance", 1000)
        parts = []
        for tf in dict.fromkeys(r["tf"] for r in rows):
            x = [r for r in rows if r["tf"] == tf]
            win = sum(r["usd"] > 0 for r in x)
            parts.append(f"{tf}: trades {len(x)}, ushindi {win}, hasara {len(x) - win}, jumla {money(sum(r['usd'] for r in x))}")
        self.notes["past"].config(text=f"Hizi si trades halisi. Ni backtest: kanuni hizi hizi zingefanya nini mwaka 2026 kwa kuanza na ${start:,.0f} kila moja.\n" + "   |   ".join(parts))
        if self.state and not self.state["open"] and not self.state["closed"] and not self.seen_past:
            self.book.select(3)
        self.seen_past = True

    def poll(self):
        try:
            while True:
                kind, data = self.w.out.get_nowait()
                if kind == "state":
                    self.show(data)
                elif kind == "past":
                    self.show_past(data)
                elif kind == "note":
                    self.book.select(0)
                    self.root.after(50, lambda t=data: messagebox.showinfo("Dino", t))
                else:
                    if self.state:
                        self.show({**self.state, "on": data[1]})
                    self.error.config(text=data[0])
        except queue.Empty:
            pass
        self.root.after(250, self.poll)


def main():
    LOGS.mkdir(exist_ok=True)
    h = logging.handlers.RotatingFileHandler(LOGS / "bot.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    log.addHandler(h)
    log.setLevel(logging.INFO)
    root = tk.Tk()
    lock = open(LOGS / "bot.lock", "a+")
    try:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        root.withdraw()
        messagebox.showerror("Dino", "Bot nyingine ya Dino tayari inafanya kazi. Ifunge kwanza.")
        return
    w = Worker(load_config())
    Panel(root, w)
    w.start()
    root.mainloop()
    w.quit.set()
    w.join(10)


if __name__ == "__main__":
    main()
