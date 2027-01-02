@echo off
cd /d "%~dp0"
wsl.exe -d Ubuntu -- bash stop-local.sh
