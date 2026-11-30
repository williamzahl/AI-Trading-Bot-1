# MT5-vakt: starter MT5-terminalene igjen hvis de ikke kjoerer.
# Bruker snarveiene paa skrivebordet, saa du slipper aa skrive inn stier.
# Legg til/fjern navn i listen under hvis du faar flere strategier.

$snarveier = @("Strategi 1 FTMO - SMT", "Strategi 2 NYSE-OD1")

$logg  = "C:\mt5\mt5_vakt.log"
$shell = New-Object -ComObject WScript.Shell
$skrivebord = @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("CommonDesktopDirectory"))
$kjorer = @(Get-Process terminal64, terminal -ErrorAction SilentlyContinue | ForEach-Object { $_.Path })

foreach ($navn in $snarveier) {
    $lnk = $skrivebord | ForEach-Object { Join-Path $_ "$navn.lnk" } | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $lnk) { Add-Content $logg "$(Get-Date -Format s)  Fant ikke snarveien '$navn' paa skrivebordet"; continue }
    $s = $shell.CreateShortcut($lnk)
    if (-not (Test-Path $s.TargetPath)) { Add-Content $logg "$(Get-Date -Format s)  FEIL: '$navn' peker paa $($s.TargetPath), som ikke finnes"; continue }
    if ($kjorer -notcontains $s.TargetPath) {
        $dir = if ($s.WorkingDirectory) { $s.WorkingDirectory } else { Split-Path $s.TargetPath }
        if ($s.Arguments) { Start-Process -FilePath $s.TargetPath -ArgumentList $s.Arguments -WorkingDirectory $dir }
        else { Start-Process -FilePath $s.TargetPath -WorkingDirectory $dir }
        Add-Content $logg "$(Get-Date -Format s)  Startet '$navn' ($($s.TargetPath))"
    }
}
