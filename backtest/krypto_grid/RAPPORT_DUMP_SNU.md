# WZ_DCA: snu fra short til long etter et fall (28.12.2026)

Williams idé: når BTC har dumpet litt, slå av short, gå long og kjøp mer for hver 3 % ned.

Testet i en kopi av WZ_DCA v3.20 (laget av `dump_snu/mk.py`), på konto 4 sine verdier: 1 påfyll, stopp 2 steg, 1:2 giring, spread 0,025 %, swap. Et fall måles fra høyeste pris siste 48 timer. Long etter fall: 3 ordre, 3 % mellom, stopp 3 % under siste, trailing 2 %. Nye shorts venter til long-runden er ferdig.

## Konklusjon
Ingen klar forbedring, så regelen er ikke bygget inn. Long etter et fall vant 85 % av rundene, men tapene spiste hele gevinsten.

| Variant | +10 % / full stopp på 7 dager | 2024-26 | Siste 12 mnd |
|---|---|---|---|
| **Dagens regler** | **24 / 11** | 21 / 9 | 20 / 8 |
| Bare stopp nye shorts etter 5 % fall | 24 / 12 | 20 / 9 | 22 / 8 |
| Snu etter 3 %, short går ut på trailing | 18 / 6 | 14 / 1 | 10 / 0 |
| Snu etter 5 %, short går ut på trailing | 22 / 9 | 19 / 6 | 18 / 8 |
| Snu etter 8 %, short går ut på trailing | 22 / 12 | 20 / 7 | 22 / 8 |
| Snu etter 5 %, short lukkes når ny long er klar | 19 / 9 | 14 / 6 | 8 / 8 |
| Snu etter 5 %, 3 % under snittet | 22 / 10 | 18 / 6 | 18 / 8 |
| Snu etter 5 %, bare over EMA50 D1 | 24 / 10 | 21 / 7 | 20 / 8 |

387 startdatoer siden juli 2020.

## Resultat uten mål og full stopp
Sum i % av 50 000, 2020-23 / 2024-nov. 2025 / siste 12 mnd.

| Variant | Long etter fall | Treff | Short | Alt samlet |
|---|---|---|---|---|
| Dagens regler | - | - | +8 / +68 / +98 | +280 / +75 / +115 |
| Bare stopp nye shorts, 5 % | - | - | +31 / +2 / +105 | +305 / +17 / +122 |
| Snu etter 3 % | +17 / -21 / -3 | 85 % | +11 / -65 / +71 | +191 / +34 / +59 |
| Snu etter 5 % | -2 / -21 / -6 | 85 % | +15 / -12 / +28 | +211 / +16 / +14 |
| Snu etter 8 % | -36 / +10 / -4 | 85 % | -86 / +75 / +147 | +142 / +99 / +154 |

12 naboer med 0-4 påfyll, trailing 1-4 % og stopp 1,5-3 % endret ikke bildet. Snu etter 8 % var bedre i 2024-26, men dårligere i 2020-23, og snudde ikke uketallene.

Med 3 % mellom ordrene og 1:2 giring rekker risikoen til 3 ordre på bare ca. 0,2-0,3 lot hver.
