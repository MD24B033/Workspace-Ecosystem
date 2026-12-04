# Starts the always-on engine (mic + speaker + API on http://127.0.0.1:8765).
$Repo = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $env:USERPROFILE ".room-voice-engine\venv\Scripts\python.exe"
Set-Location $Repo
& $Py -m voice_engine run @args
