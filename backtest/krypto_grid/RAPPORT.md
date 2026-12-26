# DCA, grid og trend på krypto, NAS100 og US500 (26.12.2026)

**Konklusjon:** DCA og grid vinner ca. 9 av 10 runder, men taper penger over tid. Bare 2 % av variantene var positive
både i 2020–23 og 2024–26. Å kjøpe myntene som har falt mest tapte også. Trendfølging på BTC og ETH var positiv i begge
periodene, men beskjedent i 2024–26.

## Data og kostnader
- 12 mynter, 1-minutt, jan. 2020 – nov. 2026 (Binance spot). NAS100/US500: Pepperstone M1 des. 2020 – nov. 2026.
- Resultatene starter 200 dager etter første bar, slik at varianter med og uten EMA200 dekker samme periode.
- Swap krypto: long −22,5 % og short +7,5 % per år (eksempelet i Pepperstones kostnadsdokument, juni 2026). Den kan endre seg.
- Spread: BTC 0,025 % og ETH 0,13 % (lest av skjermbilde fra konto 4). **0,3 % for de andre myntene er en antakelse.**
  Ikke sjekket hvilke av dem Pepperstone-kontoen faktisk har.
- Kryptoprisene er Binance, ikke Pepperstone. 1R = tapet når hele trappen er fylt og stoppen tas.

## 1. DCA og grid (`lab.cpp`, `runall.sh`, `lab.csv.gz`)
384 varianter per symbol: 4 steg, 3/5/10 påfyll, 2 stoppavstander, felles TP (3 nivåer) eller ekte grid med egen TP per
ordre, med/uten EMA200, long/short. 10 368 kjøringer totalt, 5 376 av dem med Pepperstone-kostnader.

| Symbol | Median 2024–26, DCA | Median 2024–26, grid | Positiv i begge perioder, DCA / grid |
|---|---|---|---|
| US500 | −3R | −5R | 4 % / 2 % |
| BTC | −4R | −6R | 10 % / 6 % |
| NAS100 | −5R | −6R | 5 % / 2 % |
| ETH | −10R | −10R | 1 % / 0 % |
| BNB | −14R | −14R | 3 % / 4 % |
| BCH, LTC, XRP | −19 til −21R | −19 til −22R | 0–2 % |
| ADA, SOL, LINK, DOT, DOGE, AVAX | −24 til −29R | −24 til −32R | 0–4 % |

Den beste varianten i 2020–23 for hvert symbol tapte i 2024–26 på 13 av 14 symboler (BCH +0,4R).
Uten swap og med 0,2 % kostnad per runde (som på en kryptobørs) er bildet det samme. BNB kom best ut der.

## 2. Mynter som har falt mest (`dld.py`, `xs.py`)
733 USDT-par på dagsdata, også slike som senere er tatt av børsen. Hver dag: de 60 med størst omsetning siste 30 dager,
kjøp de 5 som har falt mest siste 1/3/7/14/30 dager, hold 1/3/7 dager. 0,3 % kostnad, ingen swap.
Alle 15 varianter tapte i 2024–26, også mer enn å eie alle 60 likt. Å kjøpe dem som hadde steget mest tapte også.
Robins egen skanner kan ha andre regler. De er ikke kjent og ikke testet.

## 3. Trend (`tf.py`, så selve EA-en i `mt5/sim`)
Dagsclose mot EMA. Alle 36 varianter av `WZ_TREND` (BTC/ETH, EMA 20/50/100, stopp 2/3/5 ATR, med/uten short) endte i
pluss for hele perioden. EMA50, 3 ATR og 1 % risiko er valgt fordi de ligger i midten, ikke fordi de var best.

## 4. Selve EA-koden på 1-minutt, startkonto 50 000 (`mt5/sim`)
| | 2020 (fra juli) | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 (t.o.m. nov.) | Største fall |
|---|---|---|---|---|---|---|---|---|
| Simple_DCA, Williams innstillinger, uten maks runder | −1,5 % | +3,3 % | −6,3 % | −3,2 % | −10,1 % | −4,4 % | −3,9 % | 28 % |
| WZ_DCA BTC | +7,6 % | +5,0 % | −0,7 % | +3,7 % | +1,4 % | −2,5 % | −0,8 % | 4 % |
| WZ_TREND BTC | +19,2 % | +21,8 % | −1,0 % | +11,7 % | +4,0 % | −0,9 % | +5,4 % | 12 % |
| WZ_TREND ETH | +7,9 % | +12,2 % | +0,2 % | +2,9 % | −1,5 % | +3,1 % | +1,7 % | 10 % |

WZ_DCA på ETH stoppet seg selv ved 10 % fall. WZ_TREND vinner bare ca. 1 av 5 handler, og lever av få store.

## Forbehold
- Simuleringen etterligner MT5 (`mt5/sim/mql.hpp`), den er ikke MT5 sin egen tester. EA-ene er ikke kompilert i MetaEditor herfra.
- Slippage er bare 0,02 % på stopp. Raske fall kan bli dyrere.
- BTC steg mye i 2020–21. Resultatene derfra bør ikke ventes igjen.
