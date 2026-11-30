# Kjoer EN gang: hoeyreklikk > "Run with PowerShell" (eller i PowerShell som administrator).
# Lager oppgaven "MT5 vakt" som kjoerer mt5_vakt.ps1 ved paalogging og hvert 5. minutt.

New-Item -ItemType Directory -Force -Path C:\mt5 | Out-Null
Copy-Item -Force (Join-Path $PSScriptRoot "mt5_vakt.ps1") C:\mt5\mt5_vakt.ps1

$handling = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File C:\mt5\mt5_vakt.ps1"
$ved_login = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$hvert5    = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
$innst     = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 2)
$bruker    = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive

Register-ScheduledTask -TaskName "MT5 vakt" -Action $handling -Trigger $ved_login, $hvert5 -Settings $innst -Principal $bruker -Force | Out-Null
Write-Host "Ferdig. Oppgaven 'MT5 vakt' er laget. Test: lukk en MT5 og vent opptil 5 minutter." -ForegroundColor Green
Read-Host "Trykk Enter for aa lukke"
