@echo off
rem Builds dist\mouseshare-<version>-windows-setup.exe
rem Needs: Python 3 from python.org (with "Add to PATH"). Inno Setup is installed automatically via winget.
setlocal EnableDelayedExpansion
cd /d "%~dp0"

for /f "tokens=3 delims= " %%v in ('findstr /b /c:"VERSION = " app.py') do set VERSION=%%~v
echo ==^> mouseshare %VERSION% bouwen

rem MS_PYTHON: a fixed Python (the build server sets it, so tests and build use the same one)
set "PY=%MS_PYTHON%"
if not defined PY where py >nul 2>nul && set PY=py -3
if not defined PY where python >nul 2>nul && set PY=python
if not defined PY (
  echo Python niet gevonden. Installeer Python 3 van https://www.python.org en vink "Add to PATH" aan.
  goto :fail
)

set VENV=build\venv-win
if not exist %VENV%\Scripts\python.exe (
  %PY% -m venv %VENV% || goto :fail
)
%VENV%\Scripts\python -m pip install -q --upgrade pip pyinstaller || goto :fail
%VENV%\Scripts\python -m pip install -q -r requirements.txt || goto :fail

echo ==^> Tests
%VENV%\Scripts\python selftest.py || goto :fail

echo ==^> App bouwen
if exist dist\mouseshare rmdir /s /q dist\mouseshare
rem cryptography uses the stable ABI: its _rust.pyd needs python3.dll next to python313.dll
for /f "delims=" %%i in ('%VENV%\Scripts\python -c "import sys,os;print(os.path.join(sys.base_prefix,'python3.dll'))"') do set PY3DLL=%%i
%VENV%\Scripts\pyinstaller --noconfirm --clean --windowed ^
  --name mouseshare ^
  --icon "%CD%\assets\icon.ico" ^
  --add-data "%CD%\assets\icon.ico;assets" ^
  --add-data "%CD%\assets\icon.png;assets" ^
  --hidden-import pystray._win32 ^
  --collect-data sv_ttk ^
  --add-binary "%PY3DLL%;." ^
  --hidden-import cryptography.hazmat.bindings._rust ^
  --exclude-module plat_mac --exclude-module plat_linux --exclude-module Quartz ^
  --workpath build\pyinstaller --specpath build --distpath dist ^
  app.py || goto :fail

echo ==^> Controle: start de gebouwde app
rem A temporary folder: the check must never touch your real settings and devices
set "MOUSESHARE_DATA_DIR=%TEMP%\mouseshare-smoke-%RANDOM%"
dist\mouseshare\mouseshare.exe --smoke-test --screenshot "%CD%\dist\screenshot-windows.png"
type "%MOUSESHARE_DATA_DIR%\mouseshare.log"
findstr /c:"smoke test ok" "%MOUSESHARE_DATA_DIR%\mouseshare.log" >nul || (
  echo De gebouwde app start niet goed. Zie %MOUSESHARE_DATA_DIR%\mouseshare.log
  goto :fail
)
set "MOUSESHARE_DATA_DIR="

echo ==^> Installer maken
set ISCC=
for %%p in ("%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe" "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe") do (
  if exist %%p set ISCC=%%p
)
if not defined ISCC (
  echo Inno Setup installeren via winget...
  winget install --id JRSoftware.InnoSetup -e --silent --accept-source-agreements --accept-package-agreements
  for %%p in ("%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe" "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe") do (
    if exist %%p set ISCC=%%p
  )
)
if not defined ISCC (
  echo Inno Setup niet gevonden. Installeer het van https://jrsoftware.org/isdl.php en start dit script opnieuw.
  goto :fail
)
!ISCC! /Q /DAppVersion=%VERSION% installer.iss || goto :fail

echo.
echo ==^> Klaar: dist\mouseshare-%VERSION%-windows-setup.exe
if not defined CI pause
exit /b 0

:fail
echo.
echo BOUWEN MISLUKT.
if not defined CI pause
exit /b 1
