# Long-snitting: 3 % ned, 0,01 lot, 1 time mellom (28.12.2026)

Reglene William fikk: long på BTC, 0,01 lot per ordre, kjøp mer når prisen er 3 % under snittet, minst 1 time mellom.
Utgang og stopp var ikke oppgitt. Hovedvalg her: trailing som starter 2 % over snittet, 1 % bak toppen. Ny runde starter med en gang (varianter med å vente på 5 % fall er også kjørt).

Egen forenklet test (`avg3/`, ikke EA-koden): Binance 1 min, juli 2020 til nov. 2026, 50 000 USD, giring 1:2, stop-out ved 50 % margin, spread 0,025 %, swap 22,5 % i året. Kjør fra mappen med `bin/BTC.bin`: `PYTHONPATH=avg3 python3 avg3/b.py`.

## Konklusjon
Ikke bygget. Uten stopp vinner nesten alle rundene, men ett langt fall kan ta over 30 000 USD, også med 0,01 lot. "3 % under snittet" kjøper hver time så lenge prisen ligger der, så 0,01 lot blir til over 100 ordre. Siste 12 måneder endte med stop-out i juni 2026.

## 0,01 lot (USD, lukket + åpent)
| Variant | Hele perioden | Verste åpne tap | Flest ordre | Siste 12 mnd | Swap, hele perioden |
|---|---|---|---|---|---|
| 3 % under snittet, trailing, uten stopp | +33 434 - 14 141 | -36 134 | 513 | -30 818 - 6 127, stop-out | 20 513 |
| Samme, fast TP 3 % | +62 451 - 15 312 | -39 363 | 538 | -31 330 - 6 207, stop-out | 24 888 |
| Samme, trailing, stopp 10 % under snittet | -8 051 | -7 840 | 302 | -13 875 | 4 531 |
| 3 % under siste ordre, trailing, uten stopp | +2 870 - 10 989 | -12 060 | 46 | -44 - 1 693 | 9 986 |
| Samme, stopp 10 % under snittet | +705 | -683 | 6 | -904 | 1 883 |

## I de store fallene (0,01 lot, start ved toppen, trailing uten stopp)
| Fall | Under snittet: ordre / verste åpne | Under siste: ordre / verste åpne |
|---|---|---|
| Apr-jul 2021 | 224 / -33 883 | 22 / -3 199 |
| Nov 2021-nov 2022 | 511 / -10 686 | 46 / -10 968 |
| Okt 2025-nov 2026 | 125 / -34 091, stop-out | 26 / -12 209 |

## Start hver 14. dag, 12 måneder frem (140 startdatoer)
| Variant | Lot | Median | Dårligste | I pluss | Stop-out |
|---|---|---|---|---|---|
| Under snittet, uten stopp | 0,01 | +4 735 | -34 068 | 84 % | 9 % |
| Under snittet, uten stopp | 0,03 | +5 495 | -46 144 | 53 % | 41 % |
| Under snittet, uten stopp | 0,1 | -1 371 | -48 143 | 48 % | 51 % |
| Under snittet, stopp 10 % | 0,01 | +1 603 | -16 731 | 62 % | 0 % |
| Under siste ordre, uten stopp | 0,1 | +4 905 | -44 805 | 56 % | 31 % |
| Under siste ordre, stopp 10 % | 0,01 | +206 | -1 279 | 61 % | 0 % |
| Under siste ordre, stopp 10 % | 0,1 | +2 060 | -12 792 | 61 % | 0 % |
| Under siste ordre, stopp 10 % | 0,5 | -1 944 | -44 903 | 45 % | 0 % |

Tolket som H1 (bare sjekk ved timeslutt) blir bildet det samme: +30 684 - 12 475 og verste åpne tap -33 252.
Startdatoene overlapper, og hele perioden er mest et oppgangsmarked for BTC. Det hjelper en bot som bare kjøper.

# Del 2: hele oppskriften, long og short uten trailing (28.12.2026)
Bildet William sendte ga resten: long og short, sjekk sjelden, og ta profitt bare når runden er over 1 % i pluss ved sjekk. Ingen trailing.
Begge sider kjører samtidig med egne runder. Kjøp og lukking skjer bare ved sjekk. Marginen regnes av den største siden. Stopp og stop-out følges hvert minutt i `ls.py` og `best.py`, hver time i `grid.py`.

## Oppskriften slik den står (sjekk hver time, 0,01 lot, uten stopp)
- 99 % av rundene vant, men kontoen gikk fra 50 000 til rundt 2 000 USD. Første stop-out kom i november 2020, da BTC steg og short-siden kom opp i hundrevis av ordre.
- 140 startdatoer, 12 måneder frem: 31 % i pluss, 66 % fikk stop-out. Siste 12 måneder: -2 726 USD, verste fall 18 132.

## 45 360 varianter rundt (`grid.py`)
Avstand 1,5-7 %, sjekk hver 1-48 time, profitt 0,5-5 %, stopp 0-30 %, maks 5/10/uendelig ordre, begge sider / bare long / bare short / med trend / mot trend.
- 30 % var i pluss i 2020-23, 25 % i 2024-26 og 8 % i begge. Det er omtrent det rene flaksen gir (0,30 x 0,25 = 7,6 %).
- Nær oppskriften (3 456 varianter, begge sider): 2 % i pluss i begge perioder, 1 % også siste 12 måneder.
- De 200 beste fra 2020-23 (uten stop-out): bare 13 % var i pluss i 2024-26.

## Beste nær oppskriften (`best.py`)
3 % under/over snittet, sjekk hver 12. time, lukk over 1 %, stopp 10 % fra snittet, 0,01 lot. Valgt fordi den er i pluss i alle periodene, så tallene er for pene.

| Periode | Resultat | Verste fall | Samme regler, sjekk på 12 ulike klokkeslett |
|---|---|---|---|
| Hele | +8 252 | 2 635 | median +466, fra -5 214 til +8 252, 9 av 12 i pluss |
| 2020-23 | +763 | 1 400 | median -1 682, 3 av 12 i pluss |
| 2024-nov. 2026 | +7 470 | 2 635 | median +2 893, 11 av 12 i pluss |
| Siste 12 mnd | +1 056 | 2 535 | median +1 130, 12 av 12 i pluss |

| Lot | Median 12 mnd | Dårligste | I pluss | Hele perioden | Verste fall |
|---|---|---|---|---|---|
| 0,01 | +738 | -580 | 87 % | +8 252 | 2 635 |
| 0,05 | +3 025 | -10 647 | 76 % | +44 535 | 13 074 |
| 0,1 | +1 379 | -22 080 | 57 % | -22 066 | 39 467 |
| 0,3 | -8 124 | -28 185 | 39 % | -30 762 | 70 027 |

Konklusjon: ingen robust fordel, ingen EA bygget. Stoppen er det som redder kontoen, ikke snittingen.
