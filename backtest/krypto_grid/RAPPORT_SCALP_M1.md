# Rask BTC-bot på 1 min (27.12.2026)

Spørsmål: finnes det en raskere BTC-bot for konto 4 (50 000, ca. 1:2 giring på krypto), med DCA og bare trailing SL?

Data: Binance BTC 1 min, juli 2020 til nov. 2026. Signal på lukket candle, inngang på neste åpning. Swap ca. -22,5 % per år long og +7,5 % short. Handler for 1,6 x kontoen når alle ordre er fylt (ca. 1,6 BTC). Spread 1 bp = 0,01 % = ca. 5 USD ved BTC 49 300. Skjermbilder viste 5 til 12 USD. Ekte Pepperstone-spread over tid er ikke målt.

## Kort sagt
- Å kjøpe små dipper i dagstrenden (speilvendt for short) har en ekte, men svært liten fordel: ca. 1,2 bp per handel før kostnader.
- Ekte scalping (ca. 24 handler per dag, 16 minutter i snitt) går i pluss ved 5 USD spread, omtrent i null ved 7 og taper alt ved 12.
- Den når heller ikke +10 % på en uke. Dagens WZ_DCA er bedre til det.

## Scalping-DCA etter spread
Dipp under siste 60 min i dagstrenden (EMA50 D1), 2 ordre, steg 4 x ATR(60) M1, stopp 8, trailing 3. Sum per år i % av kontoen.

| Spread + slippage | 2020-23 | 2024-nov. 2025 | Siste 12 mnd | +10 % / full stopp på 7 dager |
|---|---|---|---|---|
| 0 | +164 | +180 | +178 | 5 / 0 |
| 1 bp + 0,5 (ca. 5 USD) | +51 | +37 | +42 | 3 / 0 |
| 1,5 bp + 0,5 (ca. 7 USD) | +20 | -3 | +3 | 3 / 1 |
| 2,5 bp + 1 (ca. 12 USD) | -100 | -157 | -142 | 1 / 1 |

Av 120 naboer var 100 % i pluss i alle tre perioder uten kostnad, 66 % ved 1 bp, 13 % ved 1,5 bp og 0 % ved 2 bp.

## +10 % på en uke
Bestått / full stopp i %, dagsstopp 4,5 %, full stopp 9,5 %. Spread 2,5 bp.

| Oppsett | Handler per dag | Alle | 2024-26 | Siste 12 mnd |
|---|---|---|---|---|
| **WZ_DCA M5, 1 påfyll, stopp 2 steg (dagens)** | ca. 1-2 | 26 / 9 | 27 / 6 | 20 / 7 |
| WZ_DCA M1, steg 3 / 6 / 10 ATR | flere | 23/21, 22/11, 17/6 | 18/17, 20/7, 18/5 | 13/11, 16/9, 13/2 |
| M1-dipp, DCA 2 ordre, stopp 9, trailing 30 ATR | 1,8 | 27 / 20 | 25 / 16 | 20 / 11 |
| M1-dipp, én full ordre, stopp 9, trailing 30 ATR | 1,8 | 31 / 26 | 29 / 21 | 24 / 17 |
| M1-scalping DCA (over) | 24 | 1 / 1 | 0 / 1 | 0 / 0 |

WZ_DCA er kjørt som ekte EA fra 290 startdatoer. M1-oppsettene er en enklere modell, så små forskjeller mellom dem betyr lite.

## Triks (5760 oppsett med én ordre, 8320 med DCA)
| Triks | Resultat |
|---|---|
| Handle med dagstrenden | Hjalp mest |
| Kjøpe dipper i trenden | Bedre enn brudd |
| Brudd på 1 min | Nær null før kostnader når alt teller |
| Tett stopp og tett trailing | Spises av kostnader |
| Bred trailing | Bedre, men færre handler |
| Bare travle timer | Ingen klar forskjell |
| Bare ved høy volatilitet | Litt bedre per handel, færre handler |
| Øke i vinnere | Ingen klar forskjell |

Ingen DCA-oppsett med minst 5 handler per dag var i pluss i begge perioder ved 2,5 bp spread. Mange tusen oppsett er prøvd på samme data, så de beste tallene er for pene.

Skript: `scalp_m1/` (kjørt fra en labmappe med Binance-data, som ikke ligger i repoet).
