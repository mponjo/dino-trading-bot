@echo off
cd /d "%~dp0"
python fetch_data.py
python run_backtest.py --preset trend_core --from 2021-07-01 --csv
pause
