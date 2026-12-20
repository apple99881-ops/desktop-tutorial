@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
title 공모주 토론 준비
cd /d "%~dp0"
python "%~dp0토론준비.py"
echo.
pause
