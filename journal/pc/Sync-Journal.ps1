# Laster opp nye trade-case-PDF-er fra Trading Journal-mappen til wz-journal.
# Kjøres av Windows Oppgaveplanlegging hvert 10. minutt (se Install-JournalSync.ps1).
# Nøkkelen (JOURNAL_KEY fra Render) ligger i journal-key.txt ved siden av dette skriptet. Aldri i chat.
param(
    [string]$Folder = (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'Trading\Trading Journal'),
    [string]$Url = 'https://wz-journal.onrender.com/journal/pdf'
)
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$keyFile = Join-Path $here 'journal-key.txt'
$state = Join-Path $here 'uploaded.txt'
$log = Join-Path $here 'sync.log'
function Log($m) { Add-Content -Path $log -Value ("{0:yyyy-MM-dd HH:mm:ss}  {1}" -f (Get-Date), $m) -Encoding UTF8 }

if (-not (Test-Path $keyFile)) { Log "Mangler journal-key.txt"; exit 1 }
$key = (Get-Content $keyFile -Raw).Trim()
$done = @{}
if (Test-Path $state) { Get-Content $state | ForEach-Object { if ($_) { $done[$_.Trim()] = $true } } }

Get-ChildItem -Path $Folder -Filter *.pdf -File -Recurse | Sort-Object LastWriteTime | ForEach-Object {
    $file = $_
    # Vent til filen er ferdig skrevet (ikke endret siste 30 sekunder)
    if ((Get-Date) - $file.LastWriteTime -lt [TimeSpan]::FromSeconds(30)) { return }
    $hash = (Get-FileHash -Path $file.FullName -Algorithm SHA256).Hash.ToLower()
    if ($done.ContainsKey($hash)) { return }
    try {
        $r = Invoke-WebRequest -Uri $Url -Method Post -InFile $file.FullName -ContentType 'application/pdf' `
            -Headers @{ 'X-Journal-Key' = $key; 'X-Filename' = [uri]::EscapeDataString($file.Name) } `
            -TimeoutSec 600 -UseBasicParsing
        Add-Content -Path $state -Value $hash
        $done[$hash] = $true
        Log ("OK   {0}  {1}" -f $file.Name, $r.Content)
    } catch {
        $code = $_.Exception.Response.StatusCode.value__
        if ($code -eq 400) { Add-Content -Path $state -Value $hash; $done[$hash] = $true }  # ikke en PDF: hopp over for godt
        $detail = if ($_.ErrorDetails -and $_.ErrorDetails.Message) { $_.ErrorDetails.Message } else { $_.Exception.Message }
        Log ("FEIL {0}  HTTP {1}  {2}" -f $file.Name, $code, $detail)
    }
}
