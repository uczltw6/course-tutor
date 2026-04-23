# Launch Course Tutor from the conda `tutor` env.
# Prepends tutor's Library\bin so ffmpeg is on PATH for whisper subprocesses.
$tutor = 'C:\Users\TY\anaconda3\envs\tutor'
if (-not (Test-Path "$tutor\python.exe")) {
  Write-Host "[!] Tutor env not found at $tutor" -ForegroundColor Red
  Write-Host "    Run: conda create -n tutor python=3.11 ffmpeg -c conda-forge"
  exit 1
}
$env:PATH = "$tutor;$tutor\Library\mingw-w64\bin;$tutor\Library\bin;$tutor\Scripts;" + $env:PATH
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUTF8 = '1'
Set-Location $PSScriptRoot
& "$tutor\python.exe" server.py @args
