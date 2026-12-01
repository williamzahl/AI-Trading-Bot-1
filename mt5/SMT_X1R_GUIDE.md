# SMT-X1R som frittstående EA: installasjon

EA-en `SMT_X1R.mq5` finner SMT-signalene selv i MT5 og handler med en gang. Den trenger verken TradingView eller Render for å handle. Render brukes bare til Telegram, `/status` og risikovaktene.

## Før du starter
- Render må ha den nye versjonen (den kommer automatisk når pull requesten er merget).
- Du trenger EA-nøkkelen til FTMO-kontoen. Det er den samme som du limte inn i bridge-EA-en (`EA_KEY_FTMO1` i Render).

## 1. Slå av det gamle oppsettet (viktig, ellers kan du få doble handler)
1. **TradingView:** åpne Alerts, finn SMT-X1R-varselet og slå det av (pause eller slett).
2. **MT5 «Strategi 1» på VPS-en:** høyreklikk på chartet der `SMT_Render_Bridge` kjører, velg *Expert list*, marker den og trykk *Remove*.
3. Sjekk at det ikke ligger en åpen X1R-handel du ikke vet om. En åpen handel med magic 26113001 blir behandlet som «handel pågår», så EA-en venter til den er lukket.

## 2. Legg inn EA-en
1. I MT5: *File > Open Data Folder > MQL5 > Experts*. Legg `SMT_X1R.mq5` der.
2. Trykk **F4** (MetaEditor), åpne filen og trykk **F7 (Compile)**. Det skal stå *0 errors*. Får du feil, send meg teksten.
3. I MT5: høyreklikk i Navigator og velg *Refresh*.
4. Sjekk at **US100.cash** og **US500.cash** står i Market Watch (Ctrl+M). Mangler en av dem, høyreklikk og velg *Show All*.
5. *Tools > Options > Expert Advisors*: «Allow algorithmic trading» skal være på, og under «Allow WebRequest for listed URL» skal `https://smt-webhook-4dgq.onrender.com` stå. Den står der allerede fra bridge-EA-en.

## 3. Start den
1. Åpne et **US100.cash**-chart (tidsrammen spiller ingen rolle, EA-en leser 1M selv).
2. Dra **SMT_X1R** inn på chartet.
3. Under *Common*: huk av «Allow Algo Trading».
4. Under *Inputs*: lim EA-nøkkelen inn i **InpKey**. Resten skal stå som det er.
5. Trykk OK og sjekk at den grønne **Algo Trading**-knappen øverst er på.

## 4. Sjekk at alt virker
- *Toolbox > Experts* skal vise «X1R v3.01 startet. US100.cash mot US500.cash …», og så «Leste … 1M-bars».
- Telegram skal få meldingen «X1R v3.01 startet på konto 1515466555».
- `/status` i Telegram skal vise **EA v3.01 🟢 VPS Algo PÅ**.
- Når en handel tas, kommer «✅ TRADE TATT … (EA)» i Telegram, og «TRADE LUKKET» når den lukkes, akkurat som før.

## Hvis Render er nede
EA-en handler som normalt. Meldingene legges i kø og sendes når Render svarer igjen. Egen tapsgrense gjelder alltid: ingen nye handler ved 4 % dagstap eller 9 % totaltap, og alt lukkes ved 4,5 % / 9,5 %. Dagen følger FTMO (midnatt Praha-tid).

## NYSE Opening Drive (Strategi 2, konto 62161676)
1. I Render: *Environment*, legg til `EA_KEY_KONTO2` med en ny tilfeldig nøkkel (for eksempel 32 tegn). Lagre.
2. I MT5 for NYSE-OD: bytt ut `NYSE_OpeningDrive.mq5` i *MQL5 > Experts* med den nye filen (v4.12) og trykk F7.
3. Legg `https://smt-webhook-4dgq.onrender.com` til under *Tools > Options > Expert Advisors > Allow WebRequest*.
4. Fjern EA-en fra chartet og dra den inn igjen. Lim nøkkelen inn i **InpKey** og trykk OK.
5. `/status` viser nå «NYSE-OD1» med EA-status, og handlene kommer i Telegram.

## Oppdatering v3.20: TP 3R og trailing SL
- Nytt i v3.20: TP er 3R (før 2,5R). Når handelen har nådd +2R, flytter EA-en SL til 1,5R bak beste pris (først til +0,5R, så videre etter hvert som prisen går). SL flyttes bare i handelens favør. Beste pris måles på lukkede 1M-barer, som i backtesten.
- Nye innstillinger: **InpTrailStartR** = 2.0 (0 slår av trailing) og **InpTrailDistR** = 1.5.
- Backtest des. 2021–nov. 2026 (alle signaler, én handel om gangen): +434R og maks DD 29R, mot +310R og 47R med det gamle oppsettet. Siste 12 mnd var omtrent likt (+80R mot +87R). Fordelen er lavere drawdown. Se `backtest/x1r_mgmt/RAPPORT.md` i prosjektmappen.
- Oppdatering: bytt ut `SMT_X1R.mq5` i *MQL5 > Experts*, trykk F7 og legg EA-en på chartet igjen. **Sjekk at InpRR står på 3.0 under Inputs.** MT5 beholder gamle verdier når du laster EA-en på nytt.
- En handel som var åpen før oppdateringen, får også trailing. Risikoen regnes da ut fra TP-avstanden, så den blir riktig bare hvis TP-en ble satt med samme RR.

## Oppdatering v3.30: velg risikokontroll (InpMgmt)
Under *Inputs > Handel* velger du **InpMgmt** fra en liste. InpRR, InpTrailStartR og InpTrailDistR er fjernet, fordi valget bestemmer TP, BE og trailing.

| Valg | Hva | 5 år: sum R / maks DD | Siste 12 mnd: sum R / maks DD |
|---|---|---|---|
| 1) Av | Fast SL og TP 3R | +361R / 48R | +94R / 26R |
| 2) Trail 2R/1,5R (standard) | TP 3R, SL følger 1,5R bak beste pris fra +2R | +434R / **29R** | +80R / 22R |
| 3) Trail 3R/1R | Ingen TP, SL følger 1R bak fra +3R | **+465R** / 43R | +94R / 22R |
| 4) Trail 2,5R/1R | Ingen TP, SL følger 1R bak fra +2,5R | +430R / 40R | +98R / 22R |
| 5) BE 2R, TP 5R | SL til entry ved +2R, TP 5R | +439R / 42R | **+100R** / 27R |

- Uten TP lukkes handelen av SL-en eller etter maks tid i handel (24 t).
- EA-en melder valget til Render. `/strategier` i Telegram viser det, og du får en melding når det endres.
- Oppdatering: bytt ut `SMT_X1R.mq5`, trykk F7, legg EA-en på chartet igjen og velg InpMgmt.
- Pine-indikatoren har de samme fem valgene under *Trade management*.

## NYSE-OD v4.30: TP 10R og trailing SL fra +5R
- Nytt: TP er 10R (før 8R). Påfyll ½ ved +2R med SL på alt til entry er som før. Fra +5R følger SL på alle NYSE-OD-posisjoner 3R bak beste pris (lukkede M1-barer). Lukkes fortsatt 16:00 NY.
- Nye innstillinger: **InpTrailStartR** = 5.0 (0 slår av) og **InpTrailDistR** = 3.0. **Sjekk at InpTP_R = 10** etter oppdatering, siden MT5 kan beholde den gamle verdien (8).
- Backtest des. 2021–nov. 2026: +296R / maks DD 15R mot +273R / 15R. Siste 12 mnd: +92R mot +82R. Se `backtest/nyse_mgmt/RAPPORT.md`.
- Oppdatering: bytt ut `NYSE_OpeningDrive.mq5`, trykk F7. Gjør det på begge kontoene (FTMO: `nyod2`, Pepperstone 1: `nyod`).
- Pine: `pine/NYSE_OpeningDrive.pine` har de samme reglene.

## Manuell flytting av SL/TP (SMT-X1R v3.40 og NYSE-OD v4.30)
- Du kan flytte SL og TP selv i MT5 (PC eller mobil). EA-en ser forskjellen fra det den selv satte, og Telegram får «✋ SL/TP FLYTTET MANUELT» som svar på TRADE TATT-meldingen.
- Trailing i EA-en flytter bare SL i handelens favør. Har du strammet SL mer enn trailingen ville gjort, lar den SL-en din stå.
- Lukker du selv, står det «✋ TRADE LUKKET» og «Lukket manuelt».
- `/stats` i Telegram viser alle handler per strategi, og hvordan handlene der du grep inn gikk.
