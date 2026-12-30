"""The button, with a fake MT5: OFF keeps trades on paper, ON sends them to the (fake) account."""
import importlib.machinery
import importlib.util
import pathlib
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import test_live as t

spec = importlib.util.spec_from_loader("panel", importlib.machinery.SourceFileLoader("panel", str(HERE.parent / "panel.pyw")))
panel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(panel)


def worker(trade_mode=0, paper_only=False):
    m, _ = t.bot("signal", trade_mode=trade_mode)
    cfg = t.copy.deepcopy(t.CFG)
    cfg["paper_balance"], cfg["active_presets"] = 100000, ["trend_core"]
    cfg["presets"]["trend_core"]["symbols"] = [t.SYM]
    cfg["presets"]["trend_core"]["paper_only"] = paper_only
    cfg["test_trade"].update(symbol=t.SYM, max_risk_pct=100)
    panel.LOGS = pathlib.Path(tempfile.mkdtemp())
    panel.connect = lambda c: m
    w = panel.Worker(cfg)
    w.start_up()
    w.papers[0].mt5.clock = w.papers[0].clock = lambda: m.now
    make = w.make_live

    def live():
        if not (made := make()):
            return []
        b = made[0]
        b.clock, b.folder = (lambda: m.now), panel.LOGS
        return [b]
    w.make_live = live
    return m, w


def test_off_is_paper_only():
    m, w = worker()
    w.cycle()
    s = w.snapshot()
    assert m.sent == [] and [r["kind"] for r in s["open"]] == ["MAJARIBIO"] and not s["on"]
    # Switching on later in the same bar must not enter the old signal again.
    w.switch(True)
    w.cycle()
    assert m.sent == []


def test_on_trades_and_off_protects():
    m, w = worker()
    w.switch(True)
    w.cycle()
    assert len(m.sent) == 1 and [r["kind"] for r in w.snapshot()["open"]] == ["MT5"]
    w.switch(False)
    h1 = t.load(t.SYM, "H1")
    k0 = int(t.np.searchsorted(h1["t"], t.SIG["time"]))
    for k in range(k0 + 1, k0 + 60):
        m.now = int(h1["t"][k]) + 5
        w.cycle()
    kinds = {q["action"] for q in m.sent[1:]}
    assert kinds <= {m.TRADE_ACTION_SLTP} and len(m.pos) == 1, "off: only stop updates may reach MT5"
    assert kinds, "the stop should have moved in 60 hours"


def test_paper_only_never_reaches_mt5():
    m, w = worker(paper_only=True)
    w.switch(True)
    w.cycle()
    assert m.sent == [] and [r["kind"] for r in w.snapshot()["open"]] == ["MAJARIBIO"]


def test_real_account_refused():
    m, w = worker(trade_mode=2)
    try:
        w.switch(True)
    except t.Refused:
        assert not w.on and m.sent == []
        w.cycle()
        assert m.sent == []
        return
    raise AssertionError("real account accepted")


def test_test_trade():
    """One small protected trade, only once, outside the strategies' own results."""
    for d in (1, -1):
        m, w = worker(paper_only=True)
        w.test_trade(d)
        assert len(m.sent) == 1, w.out.get_nowait()
        r = m.sent[0]
        assert r["volume"] == m.symbol_info(t.SYM).volume_min
        assert (r["price"] - r["sl"]) * d > 0 and (r["tp"] - r["price"]) * d > 0
        assert r["magic"] not in w.papers[0].family
        w.test_trade(d)
        assert len(m.sent) == 1, "a second test trade while one is open"
        s = w.snapshot()
        assert [x["kind"] for x in s["open"]] == ["JARIBIO"] and not s["on"]
        w.cycle()
        assert len(m.sent) == 1, "the strategies must leave the test trade alone"


def test_test_trade_refused():
    m, w = worker(trade_mode=2)
    w.test_trade(1)
    assert m.sent == [] and "haikufunguliwa" in w.out.get_nowait()[1]
    m, w = worker()
    w.cfg["test_trade"]["max_risk_pct"] = 1e-9
    w.test_trade(1)
    assert m.sent == []


def test_no_connection_is_reported():
    m, w = worker()
    m.terminal_info = lambda: t.NS(trade_allowed=True, connected=False)
    try:
        w.cycle()
    except ConnectionError:
        assert m.sent == []
        return
    raise AssertionError("a lost connection went unnoticed")


def test_window():
    m, w = worker()
    w.switch(True)
    w.cycle()
    s = w.snapshot()
    root = panel.tk.Tk()
    p = panel.Panel(root, w)
    s["closed"] = [{"kind": "MT5", "symbol": t.SYM, "side": "BUY", "lot": 0.01, "opened": 1, "closed": 2, "usd": u} for u in (30.0, -10.0)]
    w.out.put(("state", s))
    w.out.put(("past", [{"symbol": t.SYM, "side": "BUY", "lot": 0.01, "opened": 1, "closed": 2, "usd": 5.0, "open": False, "tf": "H4"}]))
    end = time.time() + 1
    while time.time() < end:
        root.update()
    assert p.cards["win"]["text"] == 1 and p.cards["loss"]["text"] == 1 and p.cards["usd"]["text"] == "+$20.00"
    assert "SIMAMISHA" in p.button["text"] and len(p.tables["open"].get_children()) == 1 and len(p.tables["past"].get_children()) == 1
    p.show({**s, "closed": s["closed"] + [{**s["closed"][0], "closed": 3}]})
    assert "imefungwa" in root.title(), "a newly closed trade must be announced"
    p.show(s)
    w.out.put(("error", ("mtandao umekatika", True)))
    end = time.time() + 0.6
    while time.time() < end:
        root.update()
    assert "SIMAMISHA" in p.button["text"] and p.error["text"] == "mtandao umekatika"
    asked = []
    panel.messagebox.askyesno = lambda *a: asked.append(a) or False
    p.show({**s, "on": False})
    p.click()
    assert asked and w.commands.empty(), "a No must change nothing"
    panel.messagebox.askyesno = lambda *a: True
    p.click()
    assert w.commands.get_nowait() is True
    p.ask_test()
    p.choices["Ghairi"].invoke()
    assert w.commands.empty(), "cancel must send nothing"
    p.ask_test()
    p.choices["SELL"].invoke()
    assert w.commands.get_nowait() == ("test", -1)
    root.destroy()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
