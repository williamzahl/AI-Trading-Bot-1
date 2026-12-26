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
