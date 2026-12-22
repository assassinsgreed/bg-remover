@echo off
title bg-remover
cd /d "%~dp0"
where uv >nul 2>nul
if errorlevel 1 (
  echo This tool needs uv. Get it from https://docs.astral.sh/uv/ and run this file again.
  pause
  exit /b 1
)
uv run app.py
if errorlevel 1 pause
