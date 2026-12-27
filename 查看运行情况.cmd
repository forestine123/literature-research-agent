@echo off
setlocal
chcp 65001 >nul
title LitResearch - Status
powershell.exe -NoProfile -File "%~dp0启动工作台.ps1" -Follow
pause
