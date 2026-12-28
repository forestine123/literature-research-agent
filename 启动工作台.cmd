@echo off
setlocal
chcp 65001 >nul
powershell.exe -NoLogo -NoProfile -File "%~dpn0.ps1" -NewWindow %*
if errorlevel 1 (
    pause
    exit /b 1
)
