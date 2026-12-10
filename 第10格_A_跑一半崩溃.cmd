@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
set PY=C:\Users\zhangjing\.workbuddy\binaries\python\envs\jp_course\Scripts\python.exe
cd /d "%~dp0"
"%PY%" step10_save_and_resume.py --crash
pause
