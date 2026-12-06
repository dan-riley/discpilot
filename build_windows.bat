@echo off
setlocal
set "PROJECT_ROOT=%~dp0"
set "VENV=%PROJECT_ROOT%.venv"
set "PYTHON=%VENV%\Scripts\python.exe"

py -c "import struct, sys; sys.exit(0 if struct.calcsize('P') == 8 and sys.version_info >= (3, 12) else 1)" >nul 2>&1
if errorlevel 1 (
    echo 64-bit Python 3.12 and the Python Launcher are required.
    echo Install them from https://www.python.org/downloads/windows/
    goto failed
)

if exist "%VENV%" goto check_venv
echo Creating the local build environment...
py -m venv "%VENV%"
if errorlevel 1 goto failed
goto install_build_tools

:check_venv
if exist "%PYTHON%" goto install_build_tools
echo The existing .venv is incomplete. Remove or rename it, then run this script again.
goto failed

:install_build_tools
echo Installing PyInstaller if needed...
"%PYTHON%" -m pip install "pyinstaller>=6.10"
if errorlevel 1 goto failed

powershell -NoProfile -ExecutionPolicy Bypass -File "%PROJECT_ROOT%scripts\build_windows.ps1" -PythonExecutable "%PYTHON%"
if errorlevel 1 goto failed
echo.
echo Portable package created in dist\DiscPilot-windows-x64.zip
pause
exit /b 0

:failed
echo.
echo DiscPilot portable build failed.
pause
exit /b 1
