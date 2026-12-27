# Konto 4 (Pepperstone demo 62161682): krypto

To EA-er, begge skrevet på nytt med fast stopp hos megleren:

| Fil | Hva | Bruk |
|---|---|---|
| `WZ_TREND.mq5` | Følger trenden på BTCUSD og ETHUSD (D1-close mot EMA50, long og short) | **Anbefalt på konto 4** |
| `WZ_DCA.mq5` | DCA/grid etter Robins idé (v3.10): BTC, 5 min, maks 2 påfyll, fast stopp, bare trailing | For å teste svært høy risk på demo |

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

## WZ_DCA v3.10: BTC, DCA uten TP, høy risk
Laget for **BTCUSD** på konto 4 (ca. 50 000). Ikke legg den på flere charts: ett tap er 4,4 %.

1. Fjern andre EA-er fra konto 4 og sjekk at ingen gamle trades er åpne. Vakten regner på hele kontoen.
2. Legg `WZ_DCA.mq5` i Experts-mappen, åpne den i MetaEditor og trykk **F7** (*0 errors*).
3. Dra den inn på et **BTCUSD**-chart. La alt stå. Var en eldre versjon på charten, fjern den først så de nye standardene brukes.
4. Se på teksten på charten. Står det «Marginen er for liten», har kontoen for lav giring på krypto. Da blir risikoen lavere enn 4,4 %.

| Innstilling | Standard | Betyr |
|---|---|---|
| InpInitialBalance | 0 | 0 = bruker balansen når EA-en settes i gang. Midt i en FTMO-challenge: skriv inn startkapitalen |
| InpRiskPercent | 4.4 | Tap når hele trappen er fylt og stoppen tas. Ca. 2 200 på 50 000 |
| InpMaxDCAOrders | 2 | Maks påfyll, altså 3 ordre totalt |
| InpStepATR / InpMinStepPct | 3 / 0,3 | Avstand mellom ordrene: 3 x ATR(100) på 5 min, minst 0,3 % |
| InpSLSteps | 1 | Fast stopp ett steg bak siste påfyll, hos megleren |
| InpExitMode / InpTrailSteps | Bare trailing / 3 | Ingen TP. Trailing tre steg bak beste pris |
| InpTrendEMA | 50 på D1 | Long bare over, short bare under |
| InpTargetPct | 10 | Lukker alt og stopper på +10 % |
| InpDailyLossPct / InpMaxLossPct | 4,5 / 9,5 | Stopper for dagen / helt |

**Konto 4 har ca. 1:2 giring på krypto.** Marginen, ikke `InpRiskPercent`, setter da grensen. Bruk `InpMaxDCAOrders` = 1 og `InpSLSteps` = 2 der. Da blir hver ordre ca. 0,81 lot i stedet for 0,53, og full trapp taper ca. 870 USD i stedet for 680. Resten står.

**Nytt forsøk** etter mål eller full stopp: sett `InpResetHalt` til true, trykk OK, og sett den tilbake til false. Startkapitalen blir da balansen nå (når InpInitialBalance er 0).

Tall: `backtest/krypto_grid/RAPPORT_DCA.md`.

Kontovaktene ser på hele kontoen. Kjører begge EA-ene samtidig, kan tap i den ene stoppe den andre.

## Hva testen viste
Se `backtest/krypto_grid/RAPPORT.md`.
