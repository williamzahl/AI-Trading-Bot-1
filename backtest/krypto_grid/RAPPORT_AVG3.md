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
