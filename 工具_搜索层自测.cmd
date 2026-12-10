@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
set PY=C:\Users\zhangjing\.workbuddy\binaries\python\envs\jp_course\Scripts\python.exe
cd /d "%~dp0"
"%PY%" search_hub.py --test
pause
