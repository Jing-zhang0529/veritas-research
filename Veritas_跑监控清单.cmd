@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
set PY=C:\Users\zhangjing\.workbuddy\binaries\python\envs\jp_course\Scripts\python.exe
cd /d "%~dp0"
"%PY%" run_watchlist.py %*
echo.
echo ------------------------------------------------------------
echo  Weekly report : reports\watchlist_DATE.md
echo  Alert file    : Alert_DATE.txt   (only when something failed)
echo  Full log      : logs\watchlist_DATE.log
echo ------------------------------------------------------------
pause
