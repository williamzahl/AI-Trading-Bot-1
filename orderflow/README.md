# Orderflow (strategi 3): absorpsjon ved runde tall

| Fil | Hva |
|---|---|
| `atas/AbsorptionEngine.cs` | Reglene (ren C#, ingen ATAS). Samme som `backtest/of_backtest.py` |
| `atas/RoundAbsorption.cs` | ATAS-indikator: piler, eksport for backtest, valgfritt live-signal til MT5 |
| `atas/DomLogger.cs` | ATAS-indikator: logger ordreboken ±40 pt hvert sekund, én gzip-fil per time |
| `atas/OrderflowIndicators.csproj` | Bygger alt til `OrderflowIndicators.dll` |
| `backtest/of_backtest.py` | Leser eksporten, finner signaler, simulerer handler, sammenligner med ATAS |

## Bygg (Windows, maskinen der ATAS er installert)

1. Installer **.NET 8 SDK** (dotnet.microsoft.com/download, «SDK x64»).
2. Last ned repoet (Code → Download ZIP) og pakk ut.
3. Åpne `orderflow\atas`, skriv `cmd` i adressefeltet og trykk Enter.
4. Kjør `dotnet build -c Release`
   - ATAS et annet sted: `dotnet build -c Release -p:AtasDir="D:\ATAS Platform"`
5. Kopier `bin\Release\net8.0-windows\OrderflowIndicators.dll` til `Dokumenter\ATAS\Indicators`.
6. Start ATAS på nytt. Indikatorene heter «Round Number Absorption» og «DOM Heatmap Logger».

Feiler bygget: lim inn feilteksten (de første 10–20 linjene holder).

## Eksport for backtest

1. MNQ-chart, 1 min (og gjerne 30 sek). Last så mye historikk som mulig.
2. Legg til «Round Number Absorption», sett «Navn på eksport» til `MNQ_1m` / `MNQ_30s`.
3. Filene havner i `Dokumenter\ATAS\OrderflowExport`: `bars_*.csv`, `levels_*.csv.gz`, `signals_*.csv`.
4. Kjør `python of_backtest.py <mappe> MNQ_1m`.

Tider er `candle.Time` slik ATAS gir dem (forventet UTC). Sjekk mot et kjent tidspunkt første gang.

## Live-signal (av som standard)

«Live-signal til MT5» = på skriver `of_absorb_signal.json` til
`%APPDATA%\MetaQuotes\Terminal\Common\Files` for ferske barer (bro A). Krever at ATAS kjører live
med datafeed. Brukes ikke før strategien har bestått backtest.
