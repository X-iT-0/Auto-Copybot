@echo off
rem Double-click to start every service (tracker, live engine + paper bots, model job) in this window. Ctrl+C stops them all.
title Wallet Tracker
cd /d "%~dp0"
python -X utf8 -u -m wallet_tracker start %*
pause
