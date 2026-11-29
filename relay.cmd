@echo off
setlocal
where py.exe >nul 2>nul
if errorlevel 1 (
    python.exe "%~dp0relay.py" %*
) else (
    py.exe -3 "%~dp0relay.py" %*
)
exit /b %errorlevel%
