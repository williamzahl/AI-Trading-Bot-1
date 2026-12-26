# WZ_RANGE på FTMO Free Trial (10k)

1. Lag en Free Trial på ftmo.com: **2-Step**, **MT5**, **10 000**. Den varer i 14 dager. Mål 5 %, dagstap 5 %, totaltap 10 %.
2. Legg `WZ_RANGE.mq5` i *File > Open Data Folder > MQL5 > Experts*, åpne den i MetaEditor (F4) og trykk **F7** (*0 errors*).
3. Høyreklikk *Expert Advisors* i Navigator og velg *Refresh*.
4. Dra **WZ_RANGE** inn på ett **BTCUSD**-chart og ett **ETHUSD**-chart. Tidsrammen spiller ingen rolle.
5. Huk av «Allow Algo Trading». La alt annet stå. Er kontoen ikke på 10 000, endrer du **InpInitialBalance**.
6. Charten viser rangen den venter på, dagens resultat og hvorfor den eventuelt ikke handler. Det kan gå flere dager mellom handlene.

| Innstilling | Standard | Betyr |
|---|---|---|
| InpRiskPercent | 2.0 | Tap i % av 10 000 når stoppen tas. 1 = roligere, 3 = omtrent mynt og kron |
| InpBars | 48 | Rangen er de siste 48 timene |
| InpWeekdaysOnly | true | Ingen nye handler lørdag og søndag |
| InpTrendFilter | false | Ekstra regel: bare i retning av EMA50 på D1 |
| InpDailyLossPct / InpMaxLossPct | 4 / 9 | Lukker og stopper før FTMOs 5 / 10 |
| InpTargetPct | 0 | Sett 5 for å lukke og stoppe når målet på free trial er nådd |

Kjører du den på konto 4 (50 000), sett InpInitialBalance til 50000.
Swing-konto: FTMO oppgir 3 % dagstap på noen Swing-kontoer kjøpt fra 17.12.2026. Da må InpDailyLossPct ned til 2.5.

Testresultater: `backtest/krypto_grid/RAPPORT_RANGE.md`.
