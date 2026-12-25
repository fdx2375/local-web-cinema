@echo off
chcp 65001 >nul
title Local Cinema Player
cd /d "%~dp0"
if not exist "config.json" copy /y "config.example.json" "config.json" >nul
where py >nul 2>nul && (py -3 server.py) || (python server.py)
pause