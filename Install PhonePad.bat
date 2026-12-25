@echo off
setlocal
title Install PhonePad
set "SRC=%~dp0"
set "DEST=%LOCALAPPDATA%\PhonePad\app"
set "QUIET="
if /i "%~1"=="/quiet" set "QUIET=1"

if not exist "%SRC%app\app.py" (
  echo Extract the whole zip first, then run this again.
  if not defined QUIET pause
  exit /b 1
)

set "PY=%PHONEPAD_PYTHON%"
for %%V in (3.13 3.12 3.11) do (
  if not defined PY (
    py -%%V -c "import sys" >nul 2>&1 && set "PY=py -%%V"
  )
)
if not defined PY (
  echo PhonePad needs Python 3.11, 3.12 or 3.13 from python.org.
  if not defined QUIET pause
  exit /b 1
)

echo Installing with %PY%. This downloads about 150 MB and takes a few minutes.
if not exist "%DEST%" mkdir "%DEST%"
copy /y "%SRC%app\*.*" "%DEST%\" >nul || goto failed
if not exist "%DEST%\venv\Scripts\python.exe" %PY% -m venv "%DEST%\venv" || goto failed
"%DEST%\venv\Scripts\python.exe" -m pip install --disable-pip-version-check --only-binary=:all: -r "%DEST%\requirements.txt" || goto failed

powershell -NoProfile -Command "$s=New-Object -ComObject WScript.Shell; foreach($d in @([Environment]::GetFolderPath('Desktop'),[Environment]::GetFolderPath('Programs'))){$l=$s.CreateShortcut((Join-Path $d 'PhonePad.lnk')); $l.TargetPath=$env:DEST+'\venv\Scripts\pythonw.exe'; $l.Arguments='app.py'; $l.WorkingDirectory=$env:DEST; $l.IconLocation=$env:DEST+'\phonepad.ico'; $l.Save()}" || goto failed

echo.
echo Done. PhonePad is on your desktop and in the Start menu.
if defined QUIET exit /b 0
start "" /d "%DEST%" "%DEST%\venv\Scripts\pythonw.exe" app.py
timeout /t 4 >nul
exit /b 0

:failed
echo.
echo Installation stopped. The text above says why.
if not defined QUIET pause
exit /b 1
