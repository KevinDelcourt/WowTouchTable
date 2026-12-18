@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
if not exist touch_table.py (
    echo Extract the entire TouchPlanet folder before running the launcher.
    goto failed
)
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
set "MSYSTEM=UCRT64"
if not defined MSYS2_ROOT set "MSYS2_ROOT=C:\msys64"
set "BASH_EXE=%MSYS2_ROOT%\usr\bin\bash.exe"
set "PYTHON_EXE=%MSYS2_ROOT%\ucrt64\bin\python.exe"
set "PATH=%MSYS2_ROOT%\ucrt64\bin;%PATH%"

if /i "%~1"=="--check" goto check
if not exist "%PYTHON_EXE%" goto setup
"%PYTHON_EXE%" touch_table.py --check >nul 2>&1
if not errorlevel 1 goto ready

:setup
if exist "%BASH_EXE%" goto packages
if /i not "%MSYS2_ROOT%"=="C:\msys64" goto missing
where winget.exe >nul 2>&1 || goto missing
choice /m "TouchPlanet needs MSYS2. Install it with WinGet"
if errorlevel 2 goto failed
winget install --exact --id MSYS2.MSYS2 --source winget --silent
if not exist "%BASH_EXE%" goto missing

:packages
echo Updating MSYS2 and installing the Python, GTK and USB packages.
echo Review the package prompts. If a core update closes MSYS2, reopen Start.cmd.
"%BASH_EXE%" -lc "pacman -Syu --needed mingw-w64-ucrt-x86_64-python mingw-w64-ucrt-x86_64-gtk4 mingw-w64-ucrt-x86_64-python-gobject mingw-w64-ucrt-x86_64-python-pyusb mingw-w64-ucrt-x86_64-libusb"
if errorlevel 1 goto retry
if not exist "%PYTHON_EXE%" goto retry
"%PYTHON_EXE%" touch_table.py --check
if errorlevel 1 goto retry

:ready
if /i "%~1"=="--setup" (
    echo TouchPlanet setup complete. See README.md for the one-time USB setup.
    goto success
)
"%PYTHON_EXE%" touch_table.py %*
if not errorlevel 1 goto success
echo For USB problems check the WinUSB instructions in README.md.
goto failed

:check
if not exist "%PYTHON_EXE%" (
    echo Run Start.cmd --setup first.
    goto failed
)
"%PYTHON_EXE%" touch_table.py --check
if errorlevel 1 goto failed
goto success

:missing
echo Install MSYS2 from https://www.msys2.org/ in "%MSYS2_ROOT%" and reopen Start.cmd.
echo For another installation folder set MSYS2_ROOT before running Start.cmd.
goto failed

:retry
echo Setup did not finish. Check the messages above, then reopen Start.cmd to resume.

:failed
if "%~1"=="" pause
popd
exit /b 1

:success
popd
exit /b 0
