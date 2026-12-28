@echo off
setlocal
chcp 65001 >nul
title 知序工作台日志（仅查看）
powershell.exe -NoProfile -File "%~dp0启动工作台.ps1" -Follow
pause
