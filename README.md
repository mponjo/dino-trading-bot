# Dino Trading Bot

A rule-based trend-following bot for MetaTrader 5, with a backtester, a paper account and a desktop control panel.

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D6)
![License](https://img.shields.io/badge/License-MIT-green)

> **Risk notice.** This is experimental research software, not financial advice. Trading can lose money. The bot is meant for signal, paper and demo use.

## Overview

Dino began as an implementation of a written trading model, the "Adaptive Institutional Model v2.0". The original presets were coded, tested on history and found to lose money. The bot therefore runs a simpler trend system called `trend_core`, and the original presets stay in the repository for comparison.

The backtest and the live bot call the same `evaluate()` function, so the rules that are tested are the rules that run.

## Project Purpose

- Turn a written trading model into testable code.
- Measure honestly whether its rules work, including on data that was kept aside.
- Run the surviving system safely, on paper or on a demo account.

## Key Features

- **Four modes:** `signal` (no orders), `paper` (simulated orders at live prices), `demo` (orders on a demo account only) and `real` (locked by default).
- **Desktop panel** built with tkinter: one on/off button, open trades, and wins and losses.
- **Risk gates:** risk per trade, daily and weekly loss limits, a cooldown after consecutive losses, and a limit on total open risk.
- **Trailing stop** based on ATR that never moves backwards. A missing stop loss is restored.
- **Backtester** that includes recorded spread, slippage and swap. If a stop and a target fall in the same bar, the loss is counted.
- **Decision log** that records why each trade was taken or refused.

## System Architecture

```
MetaTrader 5 ──> dino/data.py ──> dino/features.py ──> dino/engine.py ──> dino/risk.py
 (price bars)     (read only)      (indicators,          evaluate()        (risk gates)
                                    structure)                                 │
                         ┌────────────────────────────┬───────────────────────┤
                         ▼                            ▼                       ▼
                  dino/backtest.py             dino/paper.py            dino/live.py
                  (history)                    (simulated account)      (signal / demo)
                                                                              ▲
                                                                          panel.pyw
```

## Technologies Used

- Python 3.11 or newer
- [MetaTrader5](https://pypi.org/project/MetaTrader5/) Python package
- NumPy
- tkinter (included with Python for Windows)

## Project Structure

| Path | Purpose |
|---|---|
| `dino/engine.py` | Decision pipeline shared by the backtest and the live bot |
| `dino/features.py` | Indicators, market structure and liquidity |
| `dino/risk.py` | Risk and discipline gates |
| `dino/backtest.py` | Backtest and portfolio simulation |
| `dino/live.py` | Live loop for the four modes |
| `dino/paper.py` | Simulated account; its orders never reach the broker |
| `dino/data.py`, `fetch_data.py` | Read-only history download |
| `panel.pyw` | Desktop panel (Swahili interface) |
| `run_bot.py`, `run_backtest.py` | Command-line entry points |
| `config.json` | Symbols, risk limits and presets |
| `tests/` | Tests that use a fake MetaTrader 5 |
| `docs/README.sw.md` | Full research notes in Swahili |

## Installation Requirements

- Windows 10 or 11, 64-bit
- Python 3.11 or newer, 64-bit
- MetaTrader 5, installed and logged in (a demo account is recommended)

## Installation Instructions

```powershell
git clone https://github.com/mponjo/dino-trading-bot.git
cd dino-trading-bot
python -m pip install -r requirements.txt
```

## Configuration

Settings live in `config.json`.

| Key | Meaning |
|---|---|
| `terminal_path` | Full path to your `terminal64.exe` |
| `symbols` | Instruments. Names such as `XAUUSDm` depend on the broker, so match them to your Market Watch |
| `risk.risk_per_trade_pct` | Risk per trade (0.5 % by default) |
| `risk.daily_loss_pct`, `risk.weekly_loss_pct` | Loss limits (3 % and 6 %) |
| `active_presets` | Systems that run live |
| `paper_balance` | Starting balance of the simulated account |

No password is stored or requested. The bot uses the session already open in MetaTrader 5.

## How to Run

| Task | Launcher | Command |
|---|---|---|
| Desktop panel | `FUNGUA_DINO.bat` | `pythonw panel.pyw` |
| Download history and backtest | `1_BACKTEST.bat` | `python run_backtest.py --preset trend_core --from 2021-07-01 --csv` |
| Signals only | `2_SIGNAL.bat` | `python run_bot.py --mode signal` |
| Demo trading | `3_DEMO.bat` | `python run_bot.py --mode demo` |

To block new trades at any time, create an empty file named `STOP` in the project folder. Open trades stay protected.

Run the tests after downloading history with `fetch_data.py`, because some of them read real bars:

```powershell
python tests/test_dino.py
python tests/test_live.py
python tests/test_panel.py
```

## How It Works

`trend_core` trades gold, Bitcoin and the Nasdaq 100:

1. **Trend:** EMA 21 and EMA 50 on the daily chart decide the direction.
2. **Entry:** an H4 bar closes beyond the high or low of the last 55 bars, in the direction of the daily trend.
3. **Stop:** 5 × ATR (H4) from entry, trailing the best price.
4. **Exit:** there is no fixed target. The trade runs until the trailing stop is hit.

### Backtest results

| System | Period | Trades | Win rate | Profit factor | Return | Max drawdown |
|---|---|---:|---:|---:|---:|---:|
| `trend_core` | 2021-07 to 2025 (development) | 173 | 41.6 % | 1.50 | +14.7 % | 3.2 % |
| `trend_core` | 2026 (held out) | 38 | 44.7 % | 2.11 | +6.6 % | 1.5 % |
| `swing_medium` (original model) | 2023 to 2025 | 1,306 | 34.6 % | 0.85 | −33.1 % | 35.1 % |
| `swing_medium` (original model) | 2026 | 432 | 34.3 % | 0.80 | −18.1 % | 23.1 % |

These are simulated results. The held-out sample is small, and its average result is not clearly different from zero.

## Screenshots / Demonstrations

No screenshots are published, because the panel shows live account details. A demonstration on a paper account can be added later.

## Current Development Status

**Experimental.** The backtester, the paper account, the panel and demo mode work. `gold_m15` did not meet its acceptance threshold, so it is restricted to paper trading.

`tests/test_dino.py` and `tests/test_live.py` passed on 30 December 2026 with downloaded history. `tests/test_panel.py` opens a window and was not part of that run.

## Future Improvements

- A longer forward test on a demo account.
- An English option for the panel.
- An economic-news filter; the bot currently ignores news.

## Limitations

- Results depend on a few large winners. Without the best 5 of 211 trades, the profit factor falls from 1.60 to 1.25.
- Nearly all profit from 2021 to 2025 came from buy trades, in years when these markets rose strongly.
- The same rules lost money on 26 other markets (profit factor 0.71). This is a warning about overfitting.
- The wide stop needs a large account if the 0.5 % risk is to be respected.
- The computer and MetaTrader 5 must stay on.

## Security Considerations

- Credentials are never requested or stored.
- Real-account mode is refused unless `"allow_real": true` is added to `config.json` by hand.
- `logs/`, `data/` and `reports/` can contain account activity. They are excluded by `.gitignore`.

## License

Released under the [MIT License](LICENSE).
