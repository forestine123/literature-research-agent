@echo off
setlocal
chcp 65001 >nul
title LitResearch Workbench
powershell.exe -NoProfile -File "%~dpn0.ps1" %*
if errorlevel 1 (
    pause
    exit /b 1
)
