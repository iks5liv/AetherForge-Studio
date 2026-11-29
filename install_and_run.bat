@echo off
rem Backwards-compatible entry point. The real installer lives in installers\.
setlocal EnableExtensions
cd /d "%~dp0"
call "%~dp0installers\install_windows.bat"
exit /b %errorlevel%
