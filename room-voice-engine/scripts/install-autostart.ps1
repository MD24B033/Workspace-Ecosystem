# Registers a Windows scheduled task that starts the engine hidden at logon and
# restarts it if it crashes. Remove with: Unregister-ScheduledTask RoomVoiceEngine
$Repo = Split-Path -Parent $PSScriptRoot
$Pyw = Join-Path $env:USERPROFILE ".room-voice-engine\venv\Scripts\pythonw.exe"
$Log = Join-Path $env:USERPROFILE ".room-voice-engine\engine.log"
$Action = New-ScheduledTaskAction -Execute "cmd.exe" `
  -Argument "/c `"`"$Pyw`" -m voice_engine run >> `"$Log`" 2>&1`"" -WorkingDirectory $Repo
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
  -RestartCount 99 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit (New-TimeSpan -Days 3650)
Register-ScheduledTask -TaskName "RoomVoiceEngine" -Action $Action -Trigger $Trigger -Settings $Settings -Force
Write-Host "Autostart installed. Log: $Log"
