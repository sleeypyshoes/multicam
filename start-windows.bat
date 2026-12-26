@echo off
rem Double-click to run the viewer in its own window. The first run sets it up.
rem A downloaded update (Cameras > Update) is swapped in here, before Python starts the app:
rem see multicam\selfupdate.py. Your settings in %USERPROFILE%\.multicam are never touched.
setlocal
set "HOME_DIR=%USERPROFILE%\.multicam"
set "PY=%HOME_DIR%\venv\Scripts\python.exe"
cd /d "%~dp0"
rem From v0.9 Multicam is a normal installed Windows app. Once it's installed, this opens that instead.
set "INSTALLED=%LOCALAPPDATA%\Programs\Multicam Viewer\Multicam Viewer.exe"
if not defined MULTICAM_UPDATING if not exist "%~dp0.git" if exist "%INSTALLED%" ( start "" "%INSTALLED%" %* & exit /b 0 )
if exist "%HOME_DIR%\venv\installed-0.4" goto run
echo Setting up (first run, or after an update)...
where py >nul 2>nul && (py -3 -m venv "%HOME_DIR%\venv") || (python -m venv "%HOME_DIR%\venv")
if errorlevel 1 goto nopython
"%PY%" -m pip install --quiet --disable-pip-version-check "aiohttp>=3.9" "Pillow>=10" "bleak>=1.0" "av>=14" "cryptography>=42"
if errorlevel 1 goto failed
echo ok> "%HOME_DIR%\venv\installed-0.4"
:run
rem Keep the next line in one piece: it hands over to the updater, which replaces this very file.
if exist "%HOME_DIR%\update\pending.json" if exist "%HOME_DIR%\update\apply_update.py" if not defined MULTICAM_UPDATING ( "%PY%" -I "%HOME_DIR%\update\apply_update.py" apply "%HOME_DIR%\update\pending.json" & exit /b 0 )
start "" "%HOME_DIR%\venv\Scripts\pythonw.exe" -m multicam --window --config "%HOME_DIR%\config.json" %*
exit /b 0
:nopython
echo Python 3.11 or newer is needed. Get it from https://www.python.org/downloads/
pause
exit /b 1
:failed
echo Setup failed. Check your internet connection and try again.
pause
exit /b 1
