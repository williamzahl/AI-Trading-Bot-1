# SMT-X1R som frittstående EA: regler og kontroll

## Alle regler i SMT-X1R.pine, og om de er med i EA-en

| # | Regel i Pine | I EA-en |
|---|---|---|
| 1 | SMT på 1M-candles, NAS100 mot US500, pivot 3 (3 lys på hver side) | ✅ |
| 2 | Pivot: strengt høyest/lavest mot venstre, lik eller høyere mot høyre (som ta.pivothigh/low) | ✅ |
| 3 | Major swing: swingen må være laveste low / høyeste high av siste 24 lys | ✅ |
| 4 | Med-trend-swing (higher low i opptrend, lower high i nedtrend): pullback ≥ 1 ATR fra 12 lys før | ✅ |
| 5 | Ikke midt i range: swingen må ligge i ytterste 40 % av rangen for siste 144 lys | ✅ |
| 6 | Pivotene til NAS og US500 pares én-til-én (maks 1 lys forskjell, kø på maks 6) | ✅ |
| 7 | Paret blir en aktiv sweep-referanse hvis ikke begge allerede har tatt nivået | ✅ |
| 8 | Referanser eldre enn 100 lys slettes, maks 32 aktive | ✅ |
| 9 | SMT = ett marked tar nivået og det andre holder (begge varianter: NAS holder og NAS sweeper) | ✅ |
| 10 | Rett linje fra swing til sweep må ikke krysse noe lys i mellom, på begge markeder | ✅ |
| 11 | Sweep ≥ 2 ticks og ≥ 0,05 ATR forbi nivået | ✅ |
| 12 | Styrke ≥ 60 % (50 × (sweep/ATR + hold/ATR), maks 100) | ✅ |
| 13 | Major swing: prisen må ha gått ≥ 1 ATR bort fra nivået før sweepet | ✅ |
| 14 | Magnet: hopp over hvis et urørt nøkkelnivå ligger under 0,5 ATR bak SMT-en (PDH/PDL, Asia, London, NY, sesjon og dag på NY-klokka) | ✅ |
| 15 | Flere referanser samtidig: den mest ekstreme vinner, og alle som divergerte forbrukes | ✅ |
| 16 | Bare med trenden: NAS100 close over EMA200 (1M) gir kjøp, under gir salg | ✅ |
| 17 | Ingen signaler 16:55–18:15 New York-tid (daglig pause) | ✅ |
| 18 | Pause i feeden ≥ 15 min (pause, helg) nullstiller alle swinger og referanser | ✅ |
| 19 | Entry på close av 1M-candlen som bekrefter SMT-en | ✅ (markedsordre under ett sekund etter close) |
| 20 | SL = SMT-nivå ∓ 0,25 × ATR, minst 0,25 % av prisen | ✅ |
| 21 | TP = 2,5R, ingen break-even | ✅ (SL/TP ligger på ordren hos FTMO) |
| 22 | Maks 24 timer i handel | ✅ |
| 23 | Én handel om gangen | ✅ |
| 24 | Maks 3 tapende handler per dag (dag starter 23:00 norsk vintertid / 22:00 UTC) | ✅ |
| 25 | Risiko 0,5 % per handel | ✅ (0,5 % av balansen, som Render) |
| 26 | Spread 1,0 pt på long-entry (bare i Pine-simuleringen) | ➖ trengs ikke, EA-en bruker ekte ask/bid |

**Ekstra sikkerhet i EA-en (ikke i Pine):**
- Egen tapsgrense med samme tall som Render-vakten: ingen nye handler ved 4 % dagstap eller 9 % totaltap, og alt lukkes ved 4,5 % / 9,5 % (FTMO-dag, midnatt Praha-tid).
- Hopper over hvis SL er mer enn 1 % unna (som Render i dag) eller spreaden er over 8 pt.
- Handler bare signaler som er under 90 sekunder gamle, så en forsinket EA aldri går inn på gammel pris.
- Følger /pause, dagsstopp og «lukk alt» fra Render når Render svarer. Når Render ikke svarer, handler den videre på egne regler.

## Kontroll handel for handel

EA-logikken er også skrevet i Python, linje for linje lik MQL5-koden, og kjørt på Pepperstone 1M-data.

**1. Mot den uavhengige Pine-kopien i backtesten** (`backtest/smt4/engine.py`, samme innstillinger som Pine): **1004 av 1004 signaler er like** de siste ca. 5 månedene. Tidspunkt, retning og nivå er de samme.

**2. Mot kontrollhandlene** (`SMT-X1R_kontrollhandler_nov2026.csv`, 43 handler): **37 av 43 er identiske** (samme minutt, retning, entry, SL og resultat).

De 6 avvikene skyldes ikke EA-en. Kontrollfila ble laget av backtesten, ikke av TradingView. Backtesten fant SMT-er med **styrke 0** og filtrerte på 60 etterpå. Pine-indikatoren (og EA-en) krever 60 allerede i selve deteksjonen. En svak SMT under 60 «bruker opp» swingen i backtesten. I Pine blir swingen stående, og noen minutter senere kan den gi en ny SMT over 60. Når jeg kjører EA-logikken med backtestens variant (styrke 0 i deteksjonen), blir det **43 av 43 identiske handler**. EA-en har derfor en innstilling for begge: `InpMinStrength` = 60 (som Pine, standard) eller 0 (som backtesten).

**3. Hva betyr det for resultatet?** Begge variantene over 6 år (2021 til 27.11.2026, fast 1 pt spread):

| Variant | Handler | Treff | Totalt | Snitt | Maks DD | Siste 12 mnd |
|---|---|---|---|---|---|---|
| **Som Pine (standard i EA-en)** | 4 060 | 32,2 % | **+350R** | 0,086R | 47R | +90R |
| Som backtesten (styrke 0 i deteksjon) | 3 823 | 32,5 % | +340R | 0,089R | 51R | +105R |

Forskjellen er liten. EA-en følger Pine som standard, slik at den gjør det samme som indikatoren du ser i TradingView.

### Tabell: kontrollhandler mot EA (Pine-regler), Oslo-tid

| Entry | Kontroll | Entry | SL | Res. | EA | Status |
|---|---|---|---|---|---|---|
| 10.11 02:18 | SALG | 27911.9 | 27981.7 | TP | SALG 27911.9 TP | ✅ lik |
| 10.11 14:24 | SALG | 27812.5 | 27882.0 | TP | SALG 27812.5 TP | ✅ lik |
| 10.11 15:17 | – | | | | SALG 27639.4 SL | ➕ bare i EA |
| 10.11 15:31 | SALG | 27585.5 | 27680.4 | SL | – | ❌ ikke i EA |
| 10.11 18:11 | – | | | | SALG 27557.6 SL | ➕ bare i EA |
| 10.11 21:40 | KJØP | 27678.4 | 27609.2 | TP | KJØP 27678.4 TP | ✅ lik |
| 11.11 01:23 | – | | | | KJØP 27827.0 TP | ➕ bare i EA |
| 11.11 02:03 | KJØP | 27892.8 | 27823.1 | TP | – | ❌ ikke i EA |
| 11.11 03:07 | – | | | | KJØP 27972.8 TP | ➕ bare i EA |
| 11.11 06:20 | KJØP | 28099.5 | 28029.3 | TP | – | ❌ ikke i EA |
| 11.11 07:12 | – | | | | KJØP 28117.0 TP | ➕ bare i EA |
| 11.11 13:06 | KJØP | 28268.9 | 28198.2 | SL | – | ❌ ikke i EA |
| 11.11 19:02 | KJØP | 28509.4 | 28438.1 | SL | KJØP 28509.4 SL | ✅ lik |
| 11.11 22:51 | SALG | 28373.7 | 28444.6 | TP | SALG 28373.7 TP | ✅ lik |
| 12.11 05:03 | SALG | 28146.4 | 28216.8 | TP | SALG 28146.4 TP | ✅ lik |
| 12.11 19:02 | KJØP | 28379.4 | 28308.5 | SL | KJØP 28379.4 SL | ✅ lik |
| 12.11 21:59 | – | | | | SALG 28280.1 SL | ➕ bare i EA |
| 13.11 03:12 | KJØP | 28457.9 | 28386.8 | SL | KJØP 28457.9 SL | ✅ lik |
| 13.11 05:22 | SALG | 28276.7 | 28347.4 | SL | SALG 28276.7 SL | ✅ lik |
| 13.11 18:07 | SALG | 27818.1 | 27887.6 | SL | SALG 27818.1 SL | ✅ lik |
| 16.11 07:30 | – | | | | SALG 27611.1 SL | ➕ bare i EA |
| 16.11 19:51 | SALG | 27314.1 | 27382.4 | TP | SALG 27314.1 TP | ✅ lik |
| 17.11 03:57 | KJØP | 27283.8 | 27215.6 | SL | KJØP 27283.8 SL | ✅ lik |
| 17.11 08:02 | SALG | 27237.5 | 27305.6 | TP | SALG 27237.5 TP | ✅ lik |
| 17.11 15:56 | – | | | | SALG 27123.8 SL | ➕ bare i EA |
| 17.11 20:08 | SALG | 26900.9 | 26968.2 | SL | SALG 26900.9 SL | ✅ lik |
| 18.11 09:11 | KJØP | 27214.2 | 27146.2 | SL | KJØP 27214.2 SL | ✅ lik |
| 18.11 15:30 | SALG | 27171.1 | 27239.0 | TP | SALG 27171.1 TP | ✅ lik |
| 18.11 20:03 | – | | | | KJØP 27134.9 SL | ➕ bare i EA |
| 19.11 02:20 | KJØP | 27416.2 | 27347.7 | SL | KJØP 27416.2 SL | ✅ lik |
| 19.11 02:25 | KJØP | 27349.7 | 27281.3 | SL | KJØP 27349.7 SL | ✅ lik |
| 19.11 05:46 | KJØP | 27385.0 | 27316.5 | TP | KJØP 27385.0 TP | ✅ lik |
| 20.11 02:07 | SALG | 26400.8 | 26466.8 | SL | SALG 26400.8 SL | ✅ lik |
| 20.11 10:22 | SALG | 26223.3 | 26288.9 | SL | SALG 26223.3 SL | ✅ lik |
| 20.11 13:28 | SALG | 26090.3 | 26155.5 | TP | SALG 26090.3 TP | ✅ lik |
| 23.11 02:16 | – | | | | KJØP 25743.8 SL | ➕ bare i EA |
| 23.11 05:31 | KJØP | 25787.5 | 25723.0 | TP | KJØP 25787.5 TP | ✅ lik |
| 23.11 10:37 | KJØP | 25922.3 | 25857.5 | SL | KJØP 25922.3 SL | ✅ lik |
| 23.11 19:39 | KJØP | 26722.2 | 26655.4 | SL | KJØP 26722.2 SL | ✅ lik |
| 24.11 02:46 | – | | | | KJØP 26804.7 SL | ➕ bare i EA |
| 24.11 06:55 | KJØP | 26786.0 | 26719.0 | SL | KJØP 26786.0 SL | ✅ lik |
| 24.11 12:42 | SALG | 26293.3 | 26359.0 | SL | SALG 26293.3 SL | ✅ lik |
| 24.11 15:42 | SALG | 26229.2 | 26349.6 | SL | – | ❌ ikke i EA |
| 25.11 03:28 | SALG | 25970.9 | 26035.8 | TP | SALG 25970.9 TP | ✅ lik |
| 25.11 07:13 | SALG | 25872.2 | 25936.9 | TP | SALG 25872.2 TP | ✅ lik |
| 25.11 15:08 | SALG | 25378.9 | 25442.3 | TP | SALG 25378.9 TP | ✅ lik |
| 25.11 22:50 | KJØP | 25953.3 | 25888.4 | TP | KJØP 25953.3 TP | ✅ lik |
| 26.11 02:46 | KJØP | 26149.7 | 26084.3 | TP | KJØP 26149.7 TP | ✅ lik |
| 26.11 06:40 | KJØP | 26309.0 | 26243.2 | SL | KJØP 26309.0 SL | ✅ lik |
| 26.11 09:38 | – | | | | SALG 26162.0 SL | ➕ bare i EA |
| 26.11 09:40 | SALG | 26165.6 | 26231.0 | SL | – | ❌ ikke i EA |
| 26.11 14:01 | KJØP | 26188.2 | 26122.7 | TP | KJØP 26188.2 TP | ✅ lik |
| 27.11 03:41 | KJØP | 26569.6 | 26503.2 | TP | KJØP 26569.6 TP | ✅ lik |
| 27.11 08:36 | SALG | 26665.7 | 26732.4 | SL | SALG 26665.7 SL | ✅ lik |
| 27.11 13:52 | SALG | 26616.7 | 26683.2 | TP | SALG 26616.7 TP | ✅ lik |
| 27.11 16:16 | – | | | | SALG 26311.6 SL | ➕ bare i EA |

## Viktig å vite
- EA-en leser FTMO-prisene (US100.cash/US500.cash). Backtesten og TradingView bruker Pepperstone. Prisene ligger svært nær hverandre, men et signal kan av og til komme et minutt tidligere eller senere, eller utebli.
- Jeg har ikke kunnet kompilere MQL5 her. Trykk F7 i MetaEditor, og send meg eventuelle feil.
