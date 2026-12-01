# MT5-vakt: starter MT5-terminalene igjen hvis de ikke kjoerer.
# Finner selv ALLE snarveier paa skrivebordet som peker paa en MT5-terminal (terminal64.exe),
# saa nye kontoer blir med automatisk. Vil du at en terminal IKKE skal startes igjen,
# legg navnet paa snarveien i $hoppOver.

$hoppOver = @()

$logg  = "C:\mt5\mt5_vakt.log"
New-Item -ItemType Directory -Force -Path C:\mt5 | Out-Null
$shell = New-Object -ComObject WScript.Shell
$skrivebord = @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("CommonDesktopDirectory")) |
    Where-Object { $_ -and (Test-Path $_) }
$kjorer = @(Get-Process terminal64, terminal -ErrorAction SilentlyContinue | ForEach-Object { $_.Path })

$sett = @{}
foreach ($lnk in ($skrivebord | ForEach-Object { Get-ChildItem -Path $_ -Filter *.lnk -ErrorAction SilentlyContinue })) {
    $navn = $lnk.BaseName
    if ($hoppOver -contains $navn) { continue }
    $s = $shell.CreateShortcut($lnk.FullName)
    if ($s.TargetPath -notmatch '\\terminal(64)?\.exe$') { continue }      # ikke en MT5-snarvei
    if ($sett.ContainsKey($s.TargetPath)) { continue }                     # samme terminal to ganger
    $sett[$s.TargetPath] = $true
    if (-not (Test-Path $s.TargetPath)) { Add-Content $logg "$(Get-Date -Format s)  FEIL: '$navn' peker paa $($s.TargetPath), som ikke finnes"; continue }
    if ($kjorer -notcontains $s.TargetPath) {
        $dir = if ($s.WorkingDirectory) { $s.WorkingDirectory } else { Split-Path $s.TargetPath }
        if ($s.Arguments) { Start-Process -FilePath $s.TargetPath -ArgumentList $s.Arguments -WorkingDirectory $dir }
        else { Start-Process -FilePath $s.TargetPath -WorkingDirectory $dir }
        Add-Content $logg "$(Get-Date -Format s)  Startet '$navn' ($($s.TargetPath))"
    }
}
if ($sett.Count -eq 0) { Add-Content $logg "$(Get-Date -Format s)  Fant ingen MT5-snarveier paa skrivebordet" }
