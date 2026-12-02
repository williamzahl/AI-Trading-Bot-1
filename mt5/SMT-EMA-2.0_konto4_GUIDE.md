# SMT-EMA-2.0 på konto 4 (Pepperstone 3 · 62161682): steg for steg

Filer:
- EA: `mt5/SMT_X1R.mq5` (v3.51)
- TradingView: `pine/SMT-X1R.pine` (viser A/B/C på chartet, handler ikke)

EA-en handler selv i MT5. TradingView er bare for å se signalene. Ikke lag noe alert eller webhook for konto 4.

## 1. Render: lag nøkkelen (2 min)
1. Gå til Render, åpne tjenesten **smt-webhook** og velg **Environment**.
2. Trykk **Add Environment Variable**.
   - Key: `EA_KEY_KONTO4`
   - Value: en ny tilfeldig tekst på cirka 32 tegn (bokstaver og tall, for eksempel fra en passordgenerator).
3. Trykk **Save Changes**. Render starter på nytt av seg selv (cirka 1–2 min).
4. Kopier verdien. Du trenger den i steg 3.

## 2. MT5 på VPS-en: logg inn og legg inn EA-en
1. Åpne MT5-terminalen for **Strategi 4** og logg inn på **62161682** (PepperstoneUK-Demo).
2. *File > Open Data Folder > MQL5 > Experts*. Legg den nye `SMT_X1R.mq5` der (erstatt den gamle hvis den finnes).
3. Trykk **F4** (MetaEditor), åpne filen og trykk **F7**. Det skal stå *0 errors* og versjon 3.51.
4. Tilbake i MT5: høyreklikk i *Navigator* og velg *Refresh*.
5. Sjekk at **NAS100** og **US500** står i Market Watch (Ctrl+M). Mangler de, høyreklikk og velg *Show All*.
6. *Tools > Options > Expert Advisors*:
   - «Allow algorithmic trading» skal være på.
   - Under «Allow WebRequest for listed URL» skal `https://smt-webhook-4dgq.onrender.com` stå.

## 3. Start EA-en med riktige innstillinger
1. Åpne et **NAS100**-chart. Tidsrammen spiller ingen rolle.
2. Dra **SMT_X1R** inn på chartet.
3. Under *Common*: huk av «Allow Algo Trading».
4. Under *Inputs*, endre bare disse:

| Innstilling | Verdi |
|---|---|
| InpSymNas | `NAS100` |
| InpSymSpx | `US500` |
| InpKey | verdien av `EA_KEY_KONTO4` fra steg 1 |
| InpStrategyId | `x1r4` |
| **InpABC** | **true** |
| InpInitialBalance | startbalansen på kontoen (for eksempel 50000) |

5. La resten stå som standard:
   - InpChallenge = true (0,5 % = B)
   - InpMgmt = 2) Trail 2R/1,5R
   - InpMultA = 1.5, InpMultB = 1.0, InpMultC = 0.5
   - InpBiasHours = 4, InpZoneDays = 5, InpLondonC = 0200-0800
6. Trykk OK og sjekk at den grønne **Algo Trading**-knappen øverst er på.

Risikoen på en 50k-konto blir da A = 375 $, B = 250 $ og C = 125 $.

## 4. Sjekk at alt virker
- *Toolbox > Experts* viser «X1R v3.51 startet. NAS100 mot US500 …».
- Telegram får «X1R v3.51 startet på konto 62161682».
- `/status` viser **4️⃣ Pepperstone 3** med **SMT-EMA-2.0** og EA v3.51 🟢.
- Ved hver handel står det for eksempel «Oppsett: A (SMT-bias)» og «Risiko: 0.75 % av balansen» i TRADE TATT-meldingen.

## 5. TradingView (valgfritt, for å se A/B/C)
1. Åpne Pine Editor, lim inn hele `pine/SMT-X1R.pine` og trykk **Save** og **Add to chart** på et **PEPPERSTONE:NAS100 1m**-chart.
2. I *Settings*, under **SMT-EMA-2.0: A/B/C risk (account 4)**: huk av «Size risk by setup A/B/C».
3. Indikatoren heter nå **SMT-EMA**. Labelene viser «SMT-EMA-2.0 BUY A …», og tabellen viser sum R per gruppe. Du trenger ikke lage noe alert.

## Konto 1 og 3
Ikke endre dem. De kan fortsette på sin versjon. Oppdaterer du dem til v3.51 senere, står InpABC = false som standard, og de handler da helt likt som før.

## Hva du følger med på
Etter cirka 100 handler sammenligner vi live med backtesten (2025–26): A cirka 0,29R, B 0,19R og C 0,04R i snitt per handel. Hvis A ikke er bedre enn C live, går vi tilbake til lik risiko.
