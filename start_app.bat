@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto python
py -3 -I -B kit\app\__main__.py
goto done
:python
python -I -B kit\app\__main__.py
:done
if errorlevel 1 (
  echo Install Python 3.9 or newer, then try again. See docs\APP.md.
  pause
)
