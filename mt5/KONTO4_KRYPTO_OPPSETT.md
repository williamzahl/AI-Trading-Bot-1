# Konto 4 (Pepperstone demo 62161682): krypto

To EA-er, begge skrevet på nytt med fast stopp hos megleren:

| Fil | Hva | Bruk |
|---|---|---|
| `WZ_TREND.mq5` | Følger trenden på BTCUSD og ETHUSD (D1-close mot EMA50, long og short) | **Anbefalt på konto 4** |
| `WZ_DCA.mq5` | DCA/grid etter Robins idé (v3.00): 5 min, maks 5 påfyll, fast stopp, bare trailing | For å teste DCA med høy risk på demo eller free trial |

## Sett opp WZ_TREND
1. **Fjern Simple_DCA fra BTCUSD-charten.** «Close all positions at end of test» står på `true`, så den lukker sine egne trades når du fjerner den. Sjekk i *Trade*-fanen at alle er borte.
2. *File > Open Data Folder > MQL5 > Experts*: legg `WZ_TREND.mq5` der.
3. Åpne filen i MetaEditor (F4) og trykk **F7**. Det skal stå *0 errors*.
4. I MT5: høyreklikk *Expert Advisors* i Navigator og velg *Refresh*.
5. Dra **WZ_TREND** inn på et **BTCUSD**-chart, og så på et **ETHUSD**-chart. Tidsrammen spiller ingen rolle.
6. La alle innstillinger stå. Huk av «Allow Algo Trading». La «Allow DLL imports» være av.
7. Sjekk teksten øverst på charten. Den viser signal, risiko og eventuelt hvorfor den ikke handler.

Den åpner en handel med en gang, i retningen trenden har nå. Deretter ser den på signalet én gang per dag.

## Innstillinger i WZ_TREND
| Innstilling | Standard | Betyr |
|---|---|---|
| InpEMA | 50 | Snittet prisen måles mot. Close over = long, under = short |
| InpAllowShort | true | Sett false for bare long |
| InpRiskPercent | 1.0 | Tap i % av balansen når stoppen tas |
| InpStopATR | 3.0 | Stopp = 3 x gjennomsnittlig dagsbevegelse |
| InpMaxDDPct | 20 | Lukker og stopper EA-en ved 20 % fall fra høyeste balanse |

## WZ_DCA v3.00: oppsett
Installeres som WZ_TREND over (Experts-mappen, F7, dra inn på chart), på **BTCUSD** og **ETHUSD**. Chartets tidsramme spiller ingen rolle, EA-en regner på 5 min selv.

**Eneste innstilling du må endre:** `InpInitialBalance` = startkapitalen på kontoen. 10000 på FTMO 10k, 50000 på Pepperstone-demoen. Stemmer den ikke, nekter EA-en å starte.

| Innstilling | Standard | Betyr |
|---|---|---|
| InpInitialBalance | 10000 | Startkapital. Risiko og FTMO-vakt regnes av denne |
| InpRiskPercent | 3.0 | Tap i % når HELE trappen er fylt og stoppen tas. Per chart |
| InpSignalTF | M5 | Tidsrammen for ATR, altså hvor lange stegene er |
| InpMaxDCAOrders | 5 | Maks påfyll etter første ordre. Liten konto bruker færre av seg selv |
| InpStepATR | 8 | Avstand mellom ordrene: 8 x ATR(100) på 5 min (minst 0,3 %) |
| InpSLSteps | 1 | Stoppen ligger ett steg bak siste påfyll, hos megleren |
| InpExitMode | Bare trailing | Ingen TP |
| InpTrailSteps | 2 | Trailing ligger to steg bak beste pris, og aldri under snittpris + 0,15 % |
| InpTrendEMA | 50 på D1 | Long bare over, short bare under |
| InpDailyLossPct / InpMaxLossPct | 4 / 9 | FTMO-vakt: lukker og stopper før grensene på 5 og 10 % |
| InpTargetPct | 0 | Sett 5 i free trial hvis den skal lukke og stoppe når målet er nådd |

Med 3 % på både BTC og ETH kan begge tape samtidig, altså 6 %. Vakten på 4 % stopper normalt dette før FTMO sin dagsgrense på 5 %, men et hopp i prisen kan gå forbi.

Tall og begrunnelse: `backtest/krypto_grid/RAPPORT_DCA.md`.

Kontovaktene ser på hele kontoen. Kjører begge EA-ene samtidig, kan tap i den ene stoppe den andre.

## Hva testen viste
Se `backtest/krypto_grid/RAPPORT.md`.
