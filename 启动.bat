@echo off
setlocal
cd /d "%~dp0"
title yt-dlp Studio

set "PY="

rem 依次尝试候选 Python，只接受自带 tkinter 的那个
call :try python.exe
for %%D in ("C:\Python315" "C:\Python314" "C:\Python313" "C:\Python312" "C:\Python311" "C:\Python310" "C:\Python39") do call :try "%%~D\python.exe"
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do call :try "%%~D\python.exe"
for /d %%D in ("C:\Python3*") do call :try "%%~D\python.exe"
for /d %%D in ("C:\Program Files\Python3*") do call :try "%%~D\python.exe"

if not defined PY goto :nopython

rem 优先用 pythonw 静默启动，避免多一个黑色控制台窗口
set "PYW="
for %%F in ("%PY%") do (
    if /i "%%~nxF"=="python.exe" if exist "%%~dpFpythonw.exe" set "PYW=%%~dpFpythonw.exe"
)
if not defined PYW (
    where pythonw.exe >nul 2>nul
    if not errorlevel 1 set "PYW=pythonw.exe"
)
if not defined PYW (
    start "" "%PY%" "%~dp0ytdlp_gui.py"
    exit /b 0
)

start "" "%PYW%" "%~dp0ytdlp_gui.py"
exit /b 0

:try
if defined PY exit /b
if exist "%~1" (
    "%~1" -c "import tkinter" >nul 2>nul || exit /b
) else (
    where "%~nx1" >nul 2>nul || exit /b
    "%~1" -c "import tkinter" >nul 2>nul || exit /b
)
set "PY=%~1"
exit /b 0

:nopython
echo.
echo [错误] 没有找到可用的 Python 3 环境（需要自带 tkinter）。
echo.
echo 请到 https://www.python.org/downloads/windows/ 安装 Python 3.9 或更高版本，
echo 安装界面务必勾选 "tcl/tk and IDLE"，否则本程序的界面无法显示。
echo.
pause
exit /b 1
