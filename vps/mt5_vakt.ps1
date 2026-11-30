# MT5-vakt: starter MT5-terminalene igjen hvis de ikke kjører.
# Kjøres av Oppgaveplanlegging hvert 2. minutt (se VPS_AUTOSTART.md).
# Sjekk at stiene under stemmer: høyreklikk MT5-snarveien > Åpne filplassering.

$terminaler = @(
    "C:\Program Files\FTMO Global Markets MT5 Terminal\terminal64.exe",
    "C:\Program Files\Pepperstone MetaTrader 5\terminal64.exe"
)

$logg = "$env:USERPROFILE\mt5_vakt.log"
$kjorer = Get-Process terminal64 -ErrorAction SilentlyContinue | ForEach-Object { $_.Path }

foreach ($exe in $terminaler) {
    if (-not (Test-Path $exe)) {
        Add-Content $logg "$(Get-Date -Format s)  FANT IKKE $exe (sjekk stien)"
        continue
    }
    if ($kjorer -notcontains $exe) {
        Start-Process -FilePath $exe -WorkingDirectory (Split-Path $exe)
        Add-Content $logg "$(Get-Date -Format s)  Startet $exe"
    }
}
