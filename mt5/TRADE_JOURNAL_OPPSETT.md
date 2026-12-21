# WZ Trade Journal: oppsett i MT5 (5 min per terminal)

EA-en handler aldri. Den melder bare hver åpnet og lukket posisjon på kontoen til Render, og
boten ber deg journalføre i Telegram. Én kopi per MT5-terminal (per konto) holder, på et hvilket
som helst chart. Den ser alle posisjoner på kontoen: andre EA-er og manuelle.

## 1. Render (én gang)
1. Render → tjenesten `smt-webhook` → **Environment**. `JOURNAL_KEY` lages automatisk fra
   render.yaml. Finnes den ikke: legg den til med en lang tilfeldig verdi. Kopier verdien.
2. Valgfritt: `JOURNAL_SETUPS` (knappene for setup, f.eks. `SMT,NY-OD,Manuell,Annet`).

## 2. Tillat WebRequest i MT5 (må gjøres, ellers sendes ingenting)
1. MT5 → **Tools → Options → Expert Advisors**.
2. Huk av **Allow WebRequest for listed URL**.
3. Klikk på `+`-linja og skriv Render-adressen, f.eks. `https://smt-webhook-4dgq.onrender.com`
   (samme adresse som allerede står der for SMT-EA-ene, da er dette allerede gjort).
4. OK.

## 3. Installer EA-en
1. MT5 → **File → Open Data Folder** → `MQL5\Experts`. Kopier `WZ_TradeJournal.mq5` hit.
2. Åpne den i MetaEditor (F4) og trykk **Compile** (F7). 0 errors.
3. I MT5: Navigator → Expert Advisors → høyreklikk → Refresh. Dra **WZ_TradeJournal** på et chart
   (f.eks. US100.cash, hvilken som helst tidsramme).
4. Inputs:
   - `InpBaseUrl` = Render-adressen, uten `/` til slutt
   - `InpKey` = `JOURNAL_KEY` fra Render
   - `InpBackfillHours` = 24 (ved start meldes trades lukket siste 24 t; dubletter hoppes over)
5. Huk av **Allow Algo Trading** i fanen Common (trengs ikke for å handle, men for at EA-en skal kjøre).

## 4. Test
- **Experts**-fanen skal vise `WZ Journal v1.00 startet på konto ...`.
- Åpne og lukk 0,01 lot på en demo. Telegram skal få et varsel med knapper innen sekunder.
- Feil i Experts-fanen:
  - `WebRequest er ikke tillatt` → steg 2 mangler eller adressen er skrevet feil.
  - `feil nøkkel` → InpKey er ikke lik `JOURNAL_KEY`.
  - `Render svarte 502/503` → Render starter opp. EA-en prøver igjen selv.

## Flere kontoer
Gjenta steg 2–3 i hver terminal. Samme `JOURNAL_KEY` kan brukes overalt (kontoen kjennes på
login). Står login-en i `strategies.yaml`, vises kontonavnet derfra, ellers megler-serveren.
