@echo off
setlocal EnableExtensions
rem AetherForge Studio - Windows 10/11 one-click installer.
rem This file is ASCII-only on purpose so the code page can be changed safely.
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "ROOT=%~dp0.."
pushd "%ROOT%"
title AetherForge Studio - Installer

set "PYEXE=py -3"
py -3 --version >nul 2>&1
if errorlevel 1 (
    python --version >nul 2>&1
    if errorlevel 1 goto :nopython
    set "PYEXE=python"
)

rem ---------------------------------------------------------------
rem Prefer the graphical tkinter wizard (no external packages needed).
rem ---------------------------------------------------------------
%PYEXE% -c "import tkinter" >nul 2>&1
if errorlevel 1 goto :cli

echo Launching the AetherForge Studio setup wizard...
%PYEXE% setup_wizard.py
if errorlevel 1 (
    echo.
    echo The wizard reported an error. See its log window for details.
    pause
)
goto :end

rem ---------------------------------------------------------------
rem Console fallback (also used when tkinter is missing).
rem ---------------------------------------------------------------
:cli
set "VENVDIR=%ROOT%\venv"
set "VENVPY=%VENVDIR%\Scripts\python.exe"
set "VENVPYW=%VENVDIR%\Scripts\pythonw.exe"

echo [1/6] Creating the virtual environment...
if not exist "%VENVPY%" (
    %PYEXE% -m venv "%VENVDIR%"
    if errorlevel 1 goto :venvfail
) else (
    echo       Virtual environment found.
)

echo [2/6] Updating pip...
"%VENVPY%" -m pip install --upgrade pip setuptools wheel
if errorlevel 1 goto :pipfail

echo [3/6] Installing dependencies...
"%VENVPY%" -m pip install --prefer-binary -r requirements.txt
if errorlevel 1 goto :pipfail

echo [4/6] Checking the project...
"%VENVPY%" -m compileall -q core ui main.py
if errorlevel 1 goto :compilefail

echo [5/6] Generating PNG / ICO / ICNS icons...
"%VENVPY%" -m core.branding --force

echo [6/6] Creating the desktop shortcut...
"%VENVPY%" -m core.desktop_shortcut --force

echo.
echo Starting AetherForge Studio...
start "" "%VENVPYW%" main.py
goto :end

:nopython
echo.
echo Python 3.10+ was not found.
echo Install it from https://www.python.org/downloads/ and enable
echo "Add python.exe to PATH" during installation.
pause
exit /b 1

:venvfail
echo.
echo Could not create the virtual environment. Check the Python installation.
pause
exit /b 1

:pipfail
echo.
echo Dependency installation failed. Check the network connection and try again.
pause
exit /b 1

:compilefail
echo.
echo Compilation failed. See the error output above.
pause
exit /b 1

:end
popd
exit /b 0
