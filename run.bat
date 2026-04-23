@echo off
rem Launch Course Tutor from the conda `tutor` env.
rem Prepends tutor's Library\bin so ffmpeg is on PATH for whisper subprocesses.
setlocal
set "TUTOR=C:\Users\TY\anaconda3\envs\tutor"
if not exist "%TUTOR%\python.exe" (
  echo [!] Tutor env not found at %TUTOR%
  echo     Run: conda create -n tutor python=3.11 ffmpeg -c conda-forge
  exit /b 1
)
set "PATH=%TUTOR%;%TUTOR%\Library\mingw-w64\bin;%TUTOR%\Library\bin;%TUTOR%\Scripts;%PATH%"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"
cd /d "%~dp0"
"%TUTOR%\python.exe" server.py %*
endlocal
