# Trade-journal: oppsett

En egen Telegram-bot som sier fra med en gang en trade lukkes (EA eller manuell, vinner eller taper)
og tar deg gjennom journalen med knapper. Når du er ferdig får du en PDF i samme stil som «WZ Trade Case».

```
MT5 (Trade_Journal.mq5, én per konto) ──POST /journal/mt5──▶ Render (samme tjeneste som SMT-boten)
ATAS / MNQ / MES: /trade i Telegram ─────────────────────────▶      │
                                                                     ▼
                                     Journalbot i Telegram: varsel → knapper → steg 1–5 → PDF
```

## 1. Lag boten (2 min)
1. Åpne **@BotFather** i Telegram → `/newbot` → gi den et navn, f.eks. «WZ Journal».
2. Kopier tokenet.

## 2. Render (2 min)
I tjenesten `smt-webhook` → **Environment**:

| Variabel | Verdi |
|---|---|
| `JOURNAL_TELEGRAM_BOT_TOKEN` | tokenet fra BotFather |
| `JOURNAL_KEY` | en lang tilfeldig tekst (lages av Render hvis blueprinten synkes). Samme verdi går inn i EA-en |
| `JOURNAL_AUTHOR` | navnet på PDF-forsiden (standard «William C. Zahl») |
| `JOURNAL_TELEGRAM_CHAT_ID` | valgfritt. Tom = den første som sender `/start` blir eier |

Lagre → Render starter på nytt. Send `/start` til den nye boten. Du skal få «Du er registrert som eier».

Feilsøking: åpne `https://smt-webhook-4dgq.onrender.com/journal/reset?key=JOURNAL_KEY` – viser om webhooken er satt.

## 3. MT5 (3 min per konto)
1. **Tools → Options → Expert Advisors**: huk av *Allow WebRequest for listed URL* og legg til
   `https://smt-webhook-4dgq.onrender.com` (står der allerede hvis SMT-broen kjører på terminalen).
2. Kopier `mt5/Trade_Journal.mq5` til `MQL5/Experts`, åpne i MetaEditor og trykk **Compile**.
3. Dra **Trade_Journal** på ett chart (hvilket symbol som helst) på hver konto.
   - `InpKey` = `JOURNAL_KEY` fra Render
   - `InpCatchUpHours` = 24: trades lukket det siste døgnet sendes ved oppstart (dubletter hoppes over).
     Første gang får du derfor varsel for gårsdagens trades også.
4. Den handler aldri selv og kan kjøre ved siden av SMT-broen, NY-OD og SMT-EMA på samme terminal.
   «Algo trading» trenger ikke være på for at den skal sende.

Test: åpne og lukk 0.01 lot på en demo. Innen noen sekunder kommer «📒 Trade lukket» i Telegram.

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

## PDF-ene
Sendes i Telegram når journalen er ferdig, og lagres i databasen i én mappe per måned.
- `/pdfer 2026-12` sender alle for desember, `/pdf 12` sender én på nytt.
- Last ned alle som zip med mappe per måned:
  `https://smt-webhook-4dgq.onrender.com/journal/export.zip?key=JOURNAL_KEY` (eller `&month=2026-12`).
  På PC-en (PowerShell), lagrer til Dokumenter\Trading\Journal:
  ```powershell
  $k = "JOURNAL_KEY"; $d = "$HOME\Documents\Trading\Journal"; New-Item -ItemType Directory -Force $d | Out-Null
  Invoke-WebRequest "https://smt-webhook-4dgq.onrender.com/journal/export.zip?key=$k" -OutFile "$d\journal.zip"
  Expand-Archive "$d\journal.zip" $d -Force; Remove-Item "$d\journal.zip"
  ```
