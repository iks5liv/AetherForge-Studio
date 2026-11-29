@echo off
setlocal
cd /d "%~dp0"

echo ============================================================
echo  AetherForge Mobile - Android universal APK build
echo ============================================================
echo.

rem ---- 1. Find Python 3.12+ --------------------------------------
set "PY="
py -3.12 --version >nul 2>nul && set "PY=py -3.12"
if not defined PY (
    py -3 --version >nul 2>nul && set "PY=py -3"
)
if not defined PY (
    python --version >nul 2>nul && set "PY=python"
)
if not defined PY (
    echo [ERROR] Python 3.12 was not found in PATH.
    echo         Install it from https://www.python.org/downloads/
    echo         and tick "Add python.exe to PATH".
    goto :fail
)
echo Using Python:
%PY% --version

rem ---- 2. Make sure the Flet CLI is installed --------------------
%PY% -c "import flet.cli" >nul 2>nul
if errorlevel 1 (
    echo.
    echo [1/2] Installing Flet CLI 1.1.4...
    %PY% -m pip install --upgrade "flet-cli==1.1.4"
    if errorlevel 1 goto :fail
)

rem ---- 3. Build (the Python driver handles Windows quirks) -------
rem  * non-ASCII project paths are staged to %%PUBLIC%%\AetherForgeBuild;
rem  * missing Windows symlink rights fall back to a direct flutter build.
echo.
echo [2/2] Building %CD%\dist\AetherForge-Android-Universal.apk
echo        ABIs: arm64-v8a + armeabi-v7a, minSdk 26, targetSdk 35
echo        First run downloads Flutter / JDK 17 / Android SDK (several GB).
echo.
%PY% build_android.py
if errorlevel 1 goto :fail

echo.
pause
exit /b 0

:fail
echo.
echo [BUILD FAILED] See the messages above.
echo   - Git for Windows must be installed and available in PATH.
echo   - Free cloud build: see README.md, "Build in the cloud".
echo.
pause
exit /b 1
