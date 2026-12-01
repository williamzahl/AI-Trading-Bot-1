# X1R + NYSE-OD på samme FTMO Swing-konto

Filer: `SMT_X1R.mq5` (v3.10) og `NYSE_OpeningDrive.mq5` (v4.20). Gamle versjoner ligger i `mt5/arkiv/`.

## Hva er nytt
- **Challenge-bryter** (`InpChallenge`) i begge EA-ene:
  - `true` (fase 1 og 2): X1R 0,5 %, NYSE-OD 1,0 %.
  - `false` (funded): X1R 0,3 %, NYSE-OD 0,6 %.
- **Felles kontovakt** i begge, regnet på kontoens equity (alle handler teller, også den andre EA-ens):
  - Ingen nye handler ved 4 % dagstap eller 9 % totaltap (av 50 000).
  - Alt på kontoen lukkes ved 4,5 % dagstap eller 9,5 % totaltap.
  - Dagen følger FTMO (midnatt Praha-tid).
  - Stoppflaggene deles (`FTMO_GUARD_*` under Tools > Global Variables), så når én EA stopper, stopper begge.
- NYSE-OD halverer fortsatt risikoen når balansen er mer enn 5 % under toppen.
- NYSE-OD tar ikke påfyll ved +2R hvis dagsstopp/kontostopp er aktivt (SL flyttes fortsatt til entry).
- NYSE-OD sin gamle «hard-stopp 8 %» er erstattet av den felles vakten.
- NYSE-OD bruker nå FTMO-symbolene `US100.cash` / `US500.cash` som standard.

## Installer (én gang)
1. Logg inn på FTMO Swing-kontoen i MT5.
2. *File > Open Data Folder > MQL5 > Experts*: legg inn begge filene (erstatt de gamle).
3. F4 (MetaEditor), åpne hver fil og trykk **F7**. Det skal stå *0 errors*. Får du feil, send meg teksten.
4. Market Watch (Ctrl+M): sjekk at **US100.cash** og **US500.cash** står der.
5. *Tools > Options > Expert Advisors*: «Allow algorithmic trading» på, og `https://smt-webhook-4dgq.onrender.com` under «Allow WebRequest».
6. Åpne **to** US100.cash-charts (M1). Dra `SMT_X1R` på det ene og `NYSE_OpeningDrive` på det andre.
7. Inputs på begge: `InpChallenge = true`, `InpInitialBalance = 50000`, lim inn EA-nøkkelen i `InpKey`. Resten står som det er.
8. Sjekk *Toolbox > Experts*: begge skal skrive «Modus CHALLENGE» og riktig risiko (0,50 % og 1,00 %).

Magic-numrene er forskjellige (X1R 26113001, NYSE-OD 260930), så EA-ene forstyrrer ikke hverandres handler.

## Samme dag kontoen blir funded
FTMO gir deg en ny konto (nytt login) når du blir funded.
1. Logg inn på den nye kontoen.
2. Legg begge EA-ene på igjen (som over), men sett **`InpChallenge = false`** på begge.
3. Sjekk loggen: «Modus FUNDED», risiko 0,30 % og 0,60 %.

Fase 2 er også en ny konto, men der skal `InpChallenge` fortsatt være `true`.

## Hvis kontostoppen (9 %) har slått inn
Begge EA-ene står stille til du opphever den. Sett `InpClearMaxHalt = true` på én av dem, trykk OK, og sett den tilbake til `false`. Dagsstoppen opphever seg selv ved midnatt Praha-tid.
