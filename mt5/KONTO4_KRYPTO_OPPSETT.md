# Konto 4 (Pepperstone demo 62161682): krypto

To EA-er, begge skrevet på nytt med fast stopp hos megleren:

| Fil | Hva | Bruk |
|---|---|---|
| `WZ_TREND.mq5` | Følger trenden på BTCUSD og ETHUSD (D1-close mot EMA50, long og short) | **Anbefalt på konto 4** |
| `WZ_DCA.mq5` | Robins DCA-idé, ombygget: maks 3 påfyll, fast stopp, lot fra risiko i % | Bare for å teste DCA på demo |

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

## Innstillinger i WZ_DCA
| Innstilling | Standard | Betyr |
|---|---|---|
| InpRiskPercent | 1.0 | Tap i % når HELE trappen er fylt og stoppen tas |
| InpMaxDCAOrders | 3 | Maks påfyll etter første ordre |
| InpDCAStepPercent | 2.0 | Avstand mellom ordrene |
| InpSLPercent | 12.0 | Fast stopp under første ordre. Må ligge lenger unna enn siste påfyll |
| InpTPPercent | 2.0 | Take profit over snittprisen |
| InpTrendEMA | 200 | Starter bare runder når prisen er over EMA200 på D1 |
| InpDailyLossPct / InpMaxDDPct | 3 / 10 | Kontovakt for dagen / totalt |

Kontovaktene ser på hele kontoen. Kjører begge EA-ene samtidig, kan tap i den ene stoppe den andre.

## Hva testen viste
Se `backtest/krypto_grid/RAPPORT.md`.
