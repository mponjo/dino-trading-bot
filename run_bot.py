"""Starts the bot. python run_bot.py --mode signal | demo | real     (--once: one pass, then exit)"""
import argparse
import logging
import logging.handlers
import msvcrt
import sys
import time

from dino.data import connect, load_config
from dino.live import LOGS, Bot, Refused


def main():
    cfg = load_config()
    p = argparse.ArgumentParser()
    p.add_argument("--mode", default="signal", choices=["signal", "demo", "real"])
    p.add_argument("--preset", default="trend_core", choices=list(cfg["presets"]))
    p.add_argument("--once", action="store_true")
    a = p.parse_args()

    LOGS.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    for h in (logging.StreamHandler(sys.stdout),
              logging.handlers.RotatingFileHandler(LOGS / "bot.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")):
        h.setFormatter(fmt)
        logging.getLogger("dino").addHandler(h)
    log = logging.getLogger("dino")
    log.setLevel(logging.INFO)

    lock = open(LOGS / "bot.lock", "a+")
    try:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        raise SystemExit("Bot nyingine ya Dino tayari inafanya kazi.")

    mt5 = connect(cfg)
    try:
        bot = Bot(mt5, cfg, a.preset, a.mode)
    except Refused as e:
        mt5.shutdown()
        raise SystemExit(str(e))
    log.info("BOT IMEANZA | mode %s | preset %s | %s", a.mode, a.preset, ", ".join(bot.symbols))
    fails, beat = 0, time.time()
    try:
        while True:
            try:
                bot.step()
                fails = 0
            except Refused as e:
                log.error("%s", e)
                break
            except Exception:
                # Logged in full and tried again; open trades keep their stop at the broker meanwhile.
                fails += 1
                log.exception("hitilafu ya %d mfululizo", fails)
                time.sleep(min(300, 15 * fails))
                mt5.shutdown()
                if not mt5.initialize(cfg["terminal_path"]):
                    log.error("MT5 haijajibu: %s", mt5.last_error())
                    continue
                bot.check_account()
            if a.once:
                break
            if time.time() - beat > 3600:
                beat = time.time()
                log.info("bot iko hai | trades wazi %d%s", len(bot.positions()), " | STOP ipo" if bot.stopped() else "")
            time.sleep(10)
    except KeyboardInterrupt:
        log.info("BOT IMEZIMWA na mtumiaji")
    except Refused as e:
        log.error("%s", e)
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main()
