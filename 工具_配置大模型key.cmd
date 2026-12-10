@echo off
chcp 65001 >nul
title Veritas - save DashScope API key
cd /d "%~dp0"
echo.
echo  ============================================================
echo   Veritas : save your Alibaba Cloud Bailian (DashScope) key
echo  ============================================================
echo.
echo   Paste your key below, then press Enter.
echo   It is written straight into your Windows user environment
echo   variable. It is never printed anywhere and never enters chat.
echo.
set /p AK=  Your key (starts with sk-) :
if "%AK%"=="" (
  echo.
  echo   Empty input. Nothing changed.
  pause
  exit /b 1
)
setx DASHSCOPE_API_KEY "%AK%" >nul
echo.
echo   Saved to user environment variable: DASHSCOPE_API_KEY
echo.
echo   IMPORTANT: close THIS window, then double-click check_llm.cmd
echo   in a NEW window. Old windows cannot see a new variable.
echo.
pause
