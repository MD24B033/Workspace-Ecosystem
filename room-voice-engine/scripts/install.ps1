# Creates a Python virtual environment OUTSIDE OneDrive and installs the engine.
#   powershell -ExecutionPolicy Bypass -File scripts\install.ps1            # runtime only
#   powershell -ExecutionPolicy Bypass -File scripts\install.ps1 -Train     # + fine-tuning tools
param([switch]$Train, [switch]$Clone)
$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
$Data = Join-Path $env:USERPROFILE ".room-voice-engine"
$Venv = Join-Path $Data "venv"
New-Item -ItemType Directory -Force $Data | Out-Null
if (-not (Test-Path $Venv)) { python -m venv $Venv }
$Py = Join-Path $Venv "Scripts\python.exe"
& $Py -m pip install --upgrade pip
& $Py -m pip install -r (Join-Path $Repo "requirements.txt")
if ($Train) {
  & $Py -m pip install torch --index-url https://download.pytorch.org/whl/cpu
  & $Py -m pip install -r (Join-Path $Repo "requirements-train.txt")
}
if ($Clone) { & $Py -m pip install -r (Join-Path $Repo "requirements-clone.txt") }
Write-Host "`nInstalled. Python: $Py"
Write-Host "Next: & '$Py' scripts\download_models.py"
