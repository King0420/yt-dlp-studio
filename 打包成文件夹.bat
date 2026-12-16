@echo off
setlocal
cd /d "%~dp0"
title 打包 yt-dlp Studio（绿色文件夹）

rem 选一个带 tkinter 的 Python（PyInstaller 必须能打包 tkinter）
set "PY="
call :try "python.exe"
for %%D in ("C:\Python315" "C:\Python314" "C:\Python313" "C:\Python312" "C:\Python311" "C:\Python310" "C:\Python39") do call :try "%%~D\python.exe"
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do call :try "%%~D\python.exe"
for /d %%D in ("C:\Program Files\Python3*") do call :try "%%~D\python.exe"

if not defined PY goto :nopython

echo 使用 Python： %PY%
echo.

echo [1/4] 准备 yt-dlp / ffmpeg（bin 里已有则跳过）...
%PY% ytdlp_gui.py --prepare
if errorlevel 1 echo       有依赖没下载成功，程序首次启动时会自动补齐。

echo [2/4] 检查 PyInstaller ...
%PY% -m PyInstaller --version >nul 2>nul
if errorlevel 1 (
    echo       正在安装 PyInstaller ...
    %PY% -m pip install --upgrade pyinstaller
    if errorlevel 1 goto :failed
)

echo [3/4] 打包成文件夹（onedir，不是单文件）...
%PY% -m PyInstaller --noconfirm --clean --onedir --windowed ^
    --name "yt-dlp Studio" ^
    --icon "assets\icon.ico" ^
    --add-data "assets;assets" ^
    ytdlp_gui.py
if errorlevel 1 goto :failed

echo [4/4] 把 bin 依赖和说明一起放进输出目录 ...
set "OUT=dist\yt-dlp Studio"
if exist "bin" (
    xcopy "bin\*" "%OUT%\bin\" /E /I /Y >nul
)
copy /Y "README.md" "%OUT%\" >nul 2>nul
copy /Y "assets\icon.ico" "%OUT%\" >nul 2>nul

echo.
echo 完成： %OUT%\
echo 整个文件夹可直接拷到其它电脑，bin 里有 yt-dlp / ffmpeg，配置也存在文件夹里。
start "" "%OUT%"
pause
exit /b 0

:try
if defined PY exit /b
if /i "%~1"=="python.exe" (
    where python.exe >nul 2>nul || exit /b
    python.exe -c "import tkinter" >nul 2>nul || exit /b
    set "PY=python.exe"
    exit /b
)
if not exist "%~1" exit /b
"%~1" -c "import tkinter" >nul 2>nul || exit /b
set "PY=%~1"
exit /b

:nopython
echo.
echo [错误] 没有找到带 tkinter 的 Python 3。
echo 请安装 Python 3.9+（安装界面勾选 tcl/tk and IDLE），再运行本脚本。
echo.
pause
exit /b 1

:failed
echo.
echo [失败] 打包出错，请查看上方日志。
pause
exit /b 1
