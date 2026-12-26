# WZ Trade Journal: oppsett

En egen Telegram-bot som sier fra med en gang en trade lukkes (EA eller manuell, vinner eller taper)
og tar deg gjennom journalen med knapper. Når du er ferdig får du en PDF i samme stil som «WZ Trade Case».

**Helt adskilt fra SMT-boten.** Egen Render-tjeneste (`wz-journal`), egen database, egen Telegram-bot og egen EA.
Krasjer eller oppdateres journalen, merker ikke SMT-boten, kontovakta eller EA-ene noe til det.
Er journalen nede, handler alt som vanlig. Trade_Journal.mq5 prøver igjen hvert 3. sekund og legger aldri inn ordre.

```
MT5 (Trade_Journal.mq5, eget chart) ──POST /journal/mt5──▶ wz-journal (Render) ──▶ egen Postgres
ATAS / MNQ / MES: /trade i Telegram ────────────────────────▶        │
                                                                      ▼
                                      Journalbot i Telegram: varsel → knapper → steg 1–5 → PDF

SMT-boten (smt-webhook) og EA-ene: urørt.
```

## 1. Lag boten (2 min)
1. Åpne **@BotFather** i Telegram → `/newbot` → navn, f.eks. «WZ Journal».
2. Kopier tokenet. Bruk **aldri** tokenet til SMT-boten eller nyhetsboten her.

## 2. Lag tjenesten i Render (5 min)
1. Render → **New → Blueprint** → velg repoet `ai-trading-bot-1`.
2. **Blueprint Path**: `journal/render.yaml`. Render viser to ting som lages: web-tjenesten `wz-journal` og databasen `wz-journal-db`.
3. Lim inn `JOURNAL_TELEGRAM_BOT_TOKEN` når Render spør. `JOURNAL_KEY` lages automatisk.
4. **Apply**. Vent til `wz-journal` er «Live».
5. Kopier adressen øverst (f.eks. `https://wz-journal-xxxx.onrender.com`) og `JOURNAL_KEY` under **Environment**.
6. Send `/start` til den nye boten. Du skal få «Du er registrert som eier».

Feilsøking: `https://<wz-journal-adressen>/journal/reset?key=<JOURNAL_KEY>` viser om Telegram-webhooken er satt.

Den nye tjenesten og databasen koster i tillegg til SMT-boten (samme størrelse som den, se Render → Billing).
Ikke velg *free*: den sover etter 15 minutter uten trafikk, og da kommer ingen påminnelser.

## 3. MT5: test på én konto først (3 min)
1. **Tools → Options → Expert Advisors**: huk av *Allow WebRequest for listed URL* og legg til
   wz-journal-adressen (i tillegg til SMT-adressen som står der fra før).
2. Kopier `journal/mt5/Trade_Journal.mq5` til `MQL5/Experts`, åpne i MetaEditor og trykk **Compile**.
3. Åpne et **nytt, eget chart** (ikke det SMT/NY-OD kjører på) og dra **Trade_Journal** dit.
   - `InpBaseUrl` = wz-journal-adressen
   - `InpKey` = `JOURNAL_KEY`
   - `InpCatchUpHours` = 24: trades lukket det siste døgnet sendes ved oppstart (dubletter hoppes over).
4. Test: åpne og lukk 0.01 lot på demo. Innen noen sekunder kommer «📒 Trade lukket» i Telegram.
5. Virker det en uke på én konto, legg den på de andre kontoene (ett eget chart per terminal).

## Slik bruker du den
- **📝 Journal nå**: Fulgte planen? → Setup → Følelse → Karakter 1–5 → Sjekkliste (trykk det som var oppfylt) →
  «Full case?» Ja gir steg 1–5 (15 min, 5 min, 1 min MES/MNQ, heatmap, entry). For hvert steg: send skjermbilde
  (bildetekst blir teksten under bildet) og/eller tekst, én linje per punkt: `hva jeg så -> hva det betyr`.
  Det blir tabellen «What I saw / What it means» i PDF-en. Talemelding går også.
- **Tapere** får i tillegg: hva gikk galt, hvilket sjekkpunkt du brøt, hva du gjør annerledes. De kan ikke hoppes over.
- **🕒 Senere**: påminnelse etter 15 min og 1 time. Tapere: deretter hver 2. time (08–23) til de er ført.
  Kl. 22:00 (man–fre) kommer en liste over alt som mangler. Ingen påminnelser i helgen.
- **Søndag 18:00**: ukesrapport (vinn-rate med/uten plan, P/L per følelse og setup, verste trades med notatene dine).
- **Manuelle trades** (ATAS, MNQ/MES): `/trade MNQ short 21512 21480 +64 sl=21525 tp=21440 lot=2`.

## Nettsiden
`https://<wz-journal-adressen>/app`: dashboard (P/L, vinn-rate, profit factor, kurve, med/uten plan, per setup og følelse),
alle trades med filter, og én side per trade med skjermbilder, svarene dine og PDF.
Passord = `JOURNAL_KEY`. Vil du ha et eget passord, legg til `JOURNAL_WEB_PASSWORD` under Environment i Render.

## Fra PC-en

- **Bilder og tekst:** på hver trade-side, knappen «📷 Bilder og tekst». Last opp ATAS-skjermbilder per steg med
  tekst under hvert bilde. «Ferdig» lager PDF og AI-vurdering (også i Telegram).
- **Ny trade:** «+ Ny trade» i menyen for ATAS/MNQ/MES-trades som ikke går via MT5.
- **PDF-er:** «Last opp PDF», eller automatisk fra mappen `Dokumenter\Trading\Trading Journal` med skriptet i
  `journal/pc/` (se `pc/OPPSETT-SYNC.md`). Claude leser traden ut av PDF-en og legger den i statistikken.
- **Tanker i Telegram:** skriv en vanlig melding når som helst mellom knappene (f.eks. etter «rolig»). Den lagres
  med traden, vises på nettsiden og i PDF-en, og AI-en leser den.

## AI-vurdering

Legg inn `ANTHROPIC_API_KEY` i Render (wz-journal → Environment). Da vurderer Claude Opus 5.5 hver trade
når du trykker Ferdig: fakta, din forklaring og AI-ens vurdering holdes adskilt, og disiplin-scoren (1-10)
ser bort fra P/L. Vurderingen kommer i Telegram, på trade-siden og som egen side i PDF-en.

- `/ai NR` lager en ny vurdering. `/ai NR fable` bruker Claude Fable 5.2 (grundigere, dobbel pris).
- Knappen «Få Fable sin vurdering» på trade-siden gjør det samme.
- Valgfritt: `JOURNAL_AI_MODEL` bytter standardmodell, `JOURNAL_AI_EFFORT` (low/medium/high/xhigh/max, standard high).
- Kostnad: grovt 1 kr per trade med Opus, 2 kr med Fable.

## PDF-ene
Sendes i Telegram når journalen er ferdig, og lagres i databasen i én mappe per måned.
- `/pdfer 2026-12` sender alle for desember, `/pdf 12` sender én på nytt.
- Last ned alle som zip med mappe per måned: `https://<wz-journal-adressen>/journal/export.zip?key=<JOURNAL_KEY>`
  (eller `&month=2026-12`). På PC-en (PowerShell), lagrer til Dokumenter\Trading\Journal:
  ```powershell
  $u = "https://<wz-journal-adressen>"; $k = "<JOURNAL_KEY>"
  $d = "$HOME\Documents\Trading\Journal"; New-Item -ItemType Directory -Force $d | Out-Null
  Invoke-WebRequest "$u/journal/export.zip?key=$k" -OutFile "$d\journal.zip"
  Expand-Archive "$d\journal.zip" $d -Force; Remove-Item "$d\journal.zip"
  ```

## Utvikling
`cd journal && pip install -r requirements.txt pytest && pytest -q`. Koden importerer ingenting fra `app/` (SMT-boten).

## Meldinger i Telegram (21.12.2026)

- Bare to meldinger per trade, og bare for kontoene i `JOURNAL_ACCOUNTS` (standard `520367299`, FTMO 50k; `*` = alle):
  1. **Trade åpnet**: «Hvorfor tok du traden?» Svar med tekst, tale eller bilder.
  2. **Trade lukket – reflekter**: knappene, eller **⚡ Lag case automatisk** (send bilder + tekst først).
- Ingen påminnelser, 22:00-liste, søndagsrapport, importmeldinger eller feilmeldinger. Feil vises på nettsiden.
  Påminnelsene kan slås på igjen med `JOURNAL_REMINDERS=1`.
- Nettsiden: «📷 Bilder og tekst» på en trade har **⚡ Automatisk**: velg alle bildene, skriv idéen, AI lager casen.
- Ved første oppstart etter denne versjonen skjules alle trades lagt inn før 26.12.2026 kl. 06:47 (myk sletting, importerte PDF-er beholdes).
