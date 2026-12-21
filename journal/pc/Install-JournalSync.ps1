# Kjør én gang (høyreklikk > Kjør med PowerShell). Lager en oppgave som synker PDF-er hvert 10. minutt.
$script = Join-Path $PSScriptRoot 'Sync-Journal.ps1'
$keyFile = Join-Path $PSScriptRoot 'journal-key.txt'
if (-not (Test-Path $keyFile)) {
    $k = Read-Host 'Lim inn JOURNAL_KEY fra Render (wz-journal > Environment)'
    Set-Content -Path $keyFile -Value $k.Trim() -NoNewline -Encoding ASCII
}
$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`""
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 10) -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries
Register-ScheduledTask -TaskName 'WZ Journal PDF-sync' -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Write-Host 'Ferdig. Nye PDF-er i Trading Journal-mappen lastes opp hvert 10. minutt.'
Write-Host 'Kjører første gang nå ...'
& $script
Write-Host "Se $PSScriptRoot\sync.log for resultat."
Read-Host 'Trykk Enter for å lukke'
