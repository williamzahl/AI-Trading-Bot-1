# Kortsiktig BTC: range, entry-regler og FTMO 10k (26.12.2026)

**Konklusjon:** Å handle INNE i en range (kjøpe bunnen, selge toppen, grid) tapte i begge perioder. Å handle BRUDDET ut av
rangen var positivt i de fleste varianter på både BTC og ETH, men fordelen er liten og ikke robust for alle innstillinger.

## Range (`rng.cpp`, `anr.py`)
15m/1H/4H, range over 24/48/96 candler, 4 måter å finne range på + ingen filter, 2 stoppavstander. Bare lukkede candler brukes.
Andel varianter i pluss både 2020–23 og 2024–26, med kostnader:

| | BTC | ETH |
|---|---|---|
| Kjøp bunn / selg topp, mål midten eller andre kanten | 0 % | 0 % |
| Grid inne i rangen | 0 % | 0 % |
| Brudd, fast mål 2R | 6–33 % | 17–67 % |
| **Brudd med trailing** | **50–78 %** | **33–78 %** |

Fade og grid tapte på BTC også helt uten kostnader.

## Entry-regler, én om gangen (`rule.cpp`, `anq.py`)
- Fade med sweep + close inn, RSI, veke eller D1-trend: mindre tap, fortsatt negativt i median.
- Brudd: bare ukedager hjalp litt på begge mynter og er med. D1-trend (EMA50) hjalp mest i 2020–23 og er valgfri.
- Vente på close utenfor, stor candle, RSI over 60 og 12–21 UTC ga ikke bedre resultat.

## WZ_RANGE-koden på 1-minutt, 10 000 startkapital, 1 % fast risiko (`mt5/sim`)
Kostnader: 0,0325 % kommisjon per side (FTMO), spread 0,04 % BTC / 0,13 % ETH (antatt), swap −22,5 / +7,5 % per år (Pepperstones, antatt).

| | 2020 fra juli | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 t.o.m. nov. | Største fall |
|---|---|---|---|---|---|---|---|---|
| BTC | +2,7 % | +1,1 % | −0,4 % | +9,8 % | −1,1 % | +0,4 % | +13,2 % | 9,6 % |

BTC ender på +28 %, ETH på +65 % (største fall 8,4 %).
Naboinnstillinger på BTC: 36 timer +32 %, 72 timer **−3 %**, effektivitet 0,10 / 0,20 +33 / +30 %, trailing 1,5 / 3 +30 / +30 %.
Innstillingen er altså følsom for range-lengden.

## FTMO 10k (`mc.py`), start hver tredje dag 2020–2026
Regler (ftmo.com 26.12.2026): 2-Step mål 10 %, dagstap 5 %, totaltap 10 %, min. 4 handelsdager. Free trial: 14 dager, mål 5 %.

| Risiko per handel | Free trial bestått / brutt / ikke ferdig | Fase 1 bestått / brutt | Median tid fase 1 |
|---|---|---|---|
| BTC 1 % | 4 / 0 / 96 % | 96 / 1 % | 565 dager |
| BTC 2 % | 14 / 0 / 86 % | 73 / 25 % | 117 dager |
| BTC 3 % | 28 / 2 / 70 % | 53 / 47 % | 40 dager |
| BTC+ETH 1 % hver | 13 / 0 / 87 % | 94 / 3 % | 167 dager |
| **BTC+ETH 2 % hver** | **41 / 5 / 55 %** | **74 / 26 %** | **39 dager** |
| BTC+ETH 3 % hver | 52 / 26 / 22 % | 51 / 49 % | 13 dager |
| WZ_TREND BTC 2 % | 15 / 2 / 83 % | 91 / 6 % | 189 dager |

Startdatoene overlapper, så dette er grove anslag. Kravet om antall handelsdager og EA-ens egen vakt er ikke med. Innstillingene er
valgt på de samme dataene, så ekte resultat blir trolig svakere.
