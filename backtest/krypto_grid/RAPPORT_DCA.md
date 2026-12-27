# WZ_DCA v3.10: BTC, +10 % på en uke (27.12.2026)

Mål: nå +10 % innen 7 dager på 50 000, bare trailing, ingen TP. Pepperstone-kostnader (spread 0,025 %, ingen kommisjon, swap ca. -22,5 % per år long). Selve EA-en er kjørt fra 1 159 startdatoer (annenhver dag, juli 2020 til nov. 2026) i `mt5/sim`. Ikke kompilert i MetaEditor.

Oppsett: steg 3 x ATR(100) på M5 (minst 0,3 %), 2 påfyll, stopp ett steg bak, trailing 3 steg, EMA50 D1, 4,4 % risiko per full trapp. Dagsstopp 4,5 %, full stopp 9,5 %.

| | Nådde +10 % | Full stopp først | Verken eller |
|---|---|---|---|
| Innen 7 dager | 42 % | 34 % | 24 % |
| Innen 7 dager, 2020-23 | 41 % | 32 % | 27 % |
| Innen 7 dager, 2024-26 | 44 % | 37 % | 19 % |
| Innen 7 dager, siste 12 mnd | 46 % | 36 % | 18 % |
| Innen 14 dager | 49 % | 45 % | 6 % |
| Til den er ferdig | 51 % | 49 % | 0 % |

Full stopp teller også når det er mindre enn en kvart runde igjen til -9,5 %, altså fra ca. -8,4 %. Mediantid til målet er 3 dager. FTMO krever minst 4 handelsdager per fase, så der må den fortsette litt etter målet. Verste enkeltrunde var -2 725 (5,5 %), på grunn av hopp i prisen. Det hadde brutt FTMO sin dagsgrense på 5 %.

| Endring (387 startdatoer) | +10 % på 7 dager | Full stopp |
|---|---|---|
| Valgt | 43 % | 35 % |
| Risiko 3,5 % / 2,5 % | 33 / 19 % | 24 / 14 % |
| Trailing 2 / 4 steg | 35 / 42 % | 36 / 35 % |
| Steg 4 / 2 ATR | 30 / 46 % | 25 / 46 % |
| 3 påfyll | 27 % | 24 % |
| Dobbel spread (0,05 %) | 42 % | 36 % |
| Krypto-giring 1:5 / 1:2 | 37 / 18 % | 28 / 7 % |
| FTMO 10k: kommisjon, giring 1:3,3 | 29 % | 21 % |

Oppsettet er valgt blant ca. 100 varianter på de samme dataene. Regn med litt dårligere tall live.

## Konto 4 med 1:2 giring på krypto
Marginen begrenser lot, så færre påfyll gir større ordrer. 1 159 startdatoer, v3.10, 7 dager: nådde +10 % / full stopp først.

| Oppsett | Alle | 2020-23 | 2024-26 | Siste 12 mnd |
|---|---|---|---|---|
| Standard (2 påfyll, stopp 1 steg) | 18 / 8 | 21 / 9 | 15 / 6 | 13 / 3 |
| 1 påfyll, stopp 1 steg | 25 / 14 | 31 / 17 | 19 / 10 | 21 / 4 |
| **1 påfyll, stopp 2 steg (valgt)** | **25 / 11** | 26 / 13 | 23 / 9 | 22 / 6 |
| 0 påfyll, steg 5 (ikke DCA) | 32 / 23 | 36 / 25 | 27 / 20 | 25 / 14 |

Videre steg med 2 påfyll ble dårligere (290 startdatoer, 95 % av marginen): steg 3 / 5 / 6 / 8 ga 23 / 12 / 10 / 4 % på en uke. Å bruke 95 % i stedet for 80 % av marginen ga noen prosentpoeng mer, men krever ny kode.

## Utgang, siste 12 måneder mot hele perioden
Sum i % ved 1 % risiko per runde, BTC, dagstrend på (28.11.2025-27.11.2026 / juli 2020-nov. 2026).

| Utgang | Nytt oppsett: siste år | Hele | v3.00-oppsett: siste år | Hele |
|---|---|---|---|---|
| Fast TP 1 steg | 0 | -100 | +3,6 | +3,7 |
| Fast TP 2 steg | -21 | -51 | +3,0 | +8,7 |
| Fast TP 3 steg | -3 | +8 | 0,0 | +1,0 |
| TP 2 + trailing 1 | +3 | +41 | +2,9 | +3,3 |
| Bare trailing 1 | -10 | +5 | +3,0 | +3,1 |
| Bare trailing 2 | -15 | +51 | +7,8 | +18,2 |
| **Bare trailing 3** | **+19** | **+93** | +3,3 | +13,5 |
| Bare trailing 4 | -1 | +80 | +2,0 | +14,7 |

Ett år er lite å velge etter. Tallene hopper mye mellom nabovalg.

## Tester v3.10
Omstart ga samme resultat, bortsett fra noen sekunders forskjell i enkelte innganger over 6 år. 30 % avviste ordre ga 43 / 35 %. Mål, dagsstopp og full stopp virket. Feil risiko og feil startkapital blir avvist. For lite margin gir mindre lot og beskjed på charten.

Skript: `dca_uke/`.

---

# WZ_DCA v3.00: DCA/grid med høy risiko på 5 min

EA-koden er kjørt som C++ i `mt5/sim` på 1-minutts Binance-priser, 20.07.2020 til nov. 2026. Kostnader: FTMO-kommisjon 0,0325 % per side, spread 0,04 % BTC og 0,13 % ETH, swap ca. -22,5 % per år long. FTMO sin spread, swap og minste lot (0,01) er antatt. Koden er ikke kompilert i MetaEditor.

## Kort sagt
DCA har en liten og skjør fordel her. Oppsettet under er det beste vi fant, men naboinnstillinger svinger mellom litt pluss og litt minus. Det er valgt på de samme dataene som tallene kommer fra, så forvent dårligere i virkeligheten.

## Valgt oppsett
Begge retninger, bare med trenden (EMA50 D1). Steg 8 x ATR(100) på M5, maks 5 påfyll, stopp ett steg bak siste, bare trailing to steg bak beste pris, 3 % risiko per full trapp.

| 10k konto, 3 % risiko, vakt på | Slutt | Største fall | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|---|---|
| BTC | 12 625 | 17,0 % | +3,5 | -0,9 | +0,9 | +22,4 | +8,1 | -14,3 | +7,6 |
| ETH | 16 255 | 9,9 % | +15,5 | +1,1 | +2,2 | +14,8 | +0,6 | +14,2 | +3,3 |

BTC tjente bare i 2020-23. For 2024-26 samlet er BTC omtrent i null, ETH i pluss. Startet på BTC 01.01.2025 gikk kontoen til -9 % og EA-en stoppet seg selv.

## Sjanse på FTMO (består / bryter, %)
Mange tilfeldige startdatoer på dagsdata fra kjøringene, uten EA-ens egen vakt. Resten rekker ikke målet innen fristen.

| Oppsett, BTC + ETH | Free trial (5 % på 14 dager) | Fase 1 (10 %) | Dager til mål |
|---|---|---|---|
| WZ_DCA 2 % | 3 / 0 | 91 / 1 | ca. 335 |
| **WZ_DCA 3 %** | **10 / 1** | **75 / 22** | **ca. 149** |
| WZ_DCA 3,9 % | 16 / 12 | 33 / 65 | ca. 51 |
| WZ_RANGE 1 % | 13 / 0 | 94 / 3 | ca. 167 |
| WZ_RANGE 2 % | 41 / 5 | 74 / 26 | ca. 39 |
| WZ_RANGE 3 % | 52 / 26 | 51 / 49 | ca. 13 |

Risikoen i WZ_DCA gjelder full trapp. De fleste rundene får bare noen få ordre, derfor går det tregere enn samme prosent i WZ_RANGE.

## Utgang (median sluttresultat BTC, 0,5 % risiko, 6 oppsett uten trendfilter)
| Utgang | Resultat |
|---|---|
| Fast TP 0,5 / 1 / 2 steg | -18,6 / -10,3 / -6,9 % |
| TP 1 steg + trailing 0,2 / 0,5 / 1 | -8,4 / -10,7 / -9,3 % |
| Bare trailing 0,3 / 0,6 / 1 / 2 / 3 steg | -15,2 / -11,8 / -6,2 / -4,6 / -3,8 % |

Bare trailing med god avstand var minst dårlig.

## Triks, ett og ett (utgangspunkt -4,4 %)
| Triks | Resultat | Med? |
|---|---|---|
| Bare med trenden (EMA50 D1) | -1,2 % | Ja |
| EMA200 D1 | -1,0 % | Nei, omtrent likt, tregere |
| Stopp 1 steg bak siste i stedet for 2 | -3,3 % | Ja |
| Ut i null når trappen er full | -3,4 % | Nei, hjalp ikke sammen med trendfilteret |
| Vente på sprett før påfyll | -4,2 % | Nei, hjalp ikke sammen med trendfilteret |
| Bare når det ranger (ER < 0,04 / 0,08) | -5,6 / -4,3 % | Nei |
| Større lot per påfyll (x1,4) | -4,3 % | Nei, mer risiko uten gevinst |
| Lukke etter 24 / 72 timer | -13,8 / -12,5 % | Nei |
| Pause 24 t etter tap | -4,4 % | Nei, bruker 1 time |

## Naboer (sluttresultat BTC / ETH, 0,5 % risiko; 4 påfyll, stopp 2 steg)
| Endring | BTC | ETH |
|---|---|---|
| Utgangspunkt (M5, steg 8, trailing 2) | +4,9 | +9,4 |
| Steg 6 / 10 | -5,5 / 0,0 | -0,6 / +2,9 |
| Trailing 1,5 / 2,5 / 3 | -0,5 / -3,2 / +4,1 | -3,2 / +6,2 / +2,6 |
| 3 / 5 / 6 påfyll | +3,4 / +8,2 / +5,8 | +9,1 / +2,5 / +1,2 |
| Stopp 1 / 3 steg | +4,0 / +7,5 | +9,8 / +3,0 |
| EMA 30 / 80 | -1,9 / +0,6 | +0,6 / +4,4 |
| M15 / M30, samme antall ATR | +2,3 / +1,0 | +2,0 / +0,9 |
| M15 / M30, like lange steg | +0,8 / -0,8 | +4,5 / +7,2 |

M5 var minst like bra som M15 og M30. Steg på 0,3-0,5 % som i Robins oppsett ble spist av kostnader: bare 2 av 96 slike varianter endte i pluss.

## Tekniske tester
- Omstart midt i runder ga samme sluttsaldo som uten omstart. Med 30 % avviste ordre kjørte den videre uten feil (BTC 11 160).
- Ingen posisjon sto uten stopp i noen av kjøringene.
- Totalvakt (5 og 9 %), dagsvakt og mål på 5 % stoppet der de skulle. Feil startkapital, risiko over dagsgrensen og stopp på 0 steg blir avvist ved start.

Skript: `dca_sweep/` (kjørt fra en labmappe med Binance-data, ikke lagt i repoet).
