# Automatisk PDF-sync fra PC-en

Lagre trade-case-PDF-er i `Dokumenter\Trading\Trading Journal`. Hvert 10. minutt lastes nye PDF-er opp til
wz-journal. Claude leser marked, retning, entry, exit, P/L, setup og stegene, kobler PDF-en til MT5-traden
(samme retning, lukket innen 30 min) eller lager en ny trade, og legger den i statistikken med AI-vurdering.
Du får en melding i Telegram for hver.

## Oppsett (2 min)

1. Lag mappen `Dokumenter\Trading\Trading Journal\sync` og legg `Sync-Journal.ps1` og
   `Install-JournalSync.ps1` der.
2. Høyreklikk `Install-JournalSync.ps1` > **Kjør med PowerShell**.
3. Lim inn **JOURNAL_KEY** når den spør (Render > wz-journal > Environment). Den lagres i
   `journal-key.txt` på PC-en din. Ikke lim den inn i chat.

Ferdig. Se `sync.log` for hva som er lastet opp. `uploaded.txt` husker hvilke PDF-er som er sendt
(samme PDF sendes aldri to ganger, og serveren ignorerer duplikater uansett).

PDF-er som boten selv har laget, blir gjenkjent og ikke importert på nytt.

Fjerne: Oppgaveplanlegging > «WZ Journal PDF-sync» > Slett.
