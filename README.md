# SMT Bot: flere kontoer, flere strategier

TradingView → Render (FastAPI + PostgreSQL) → én EA per MT5-konto. Telegram for varsler og styring.

```
TradingView-varsel ("strategy": "SMT-X1R", "event": "entry")
        │
        ▼
Render: finner strategien i strategies.yaml → konto → sjekker risikovakter → kø
        │                                    │
        ▼                                    ▼
EA på FTMO-terminalen (EA_KEY_FTMO1)       Telegram [SMT-X1R · FTMO 50k]
  henter bare ordre for sin konto
  melder balanse / equity / posisjoner hvert 3. sek
```

## Alt styres fra `strategies.yaml`

| Hva | Hvor |
|---|---|
| Konto: navn, MT5-login, startbalanse, tidssone for "i dag" | `accounts.<id>` |
| Symbolkart (TradingView-navn → MT5-navn, f.eks. NAS100 → US100.cash) | `accounts.<id>.symbols` |
| Prop-firm-grenser og egne stoppgrenser | `accounts.<id>.guards` |
| Strategi: konto, navn fra TradingView, risiko, RR, SL-modus, magic, maks tap/dag | `strategies.<id>` |

**Ny strategi/konto** = kopier malen nederst i fila, gi nye id-er, nytt `magic`, ny `ea_key_env`.
Legg til miljøvariabelen med EA-nøkkelen i Render. Ingen kodeendring.
Fila sjekkes ved oppstart; er noe feil (ukjent konto, dobbelt magic, symbol som mangler i
symbolkartet …) stopper deployen med en tydelig feilmelding, og forrige versjon kjører videre.

### Risikovakter (per konto, i % av startbalansen)
- `stop_daily_pct`: ingen nye ordre resten av dagen (FTMO: dagen starter midnatt Praha-tid).
- `stop_max_pct`: ingen nye ordre før `/resume <konto>`.
- `flatten_daily_pct` / `flatten_max_pct`: EA-en lukker alle posisjoner.
- Før hver ordre: risikoen må få plass innenfor stoppgrensen, medregnet risiko i åpne handler.
- Per strategi: `max_losses_per_day`, `max_trades_per_day`, `max_open`.
- Per konto: `max_open_positions` (teller også manuelle posisjoner EA-en ser).

### Hvilke varsler blir ordre?
Bare varsler som (1) tilhører en strategi i fila, (2) er BUY/SELL, (3) har en `event` i
`entry_events` (X1R: bare `entry`) og (4) går mot trend bare hvis `require_trend` er av.
Exit-, flytt-SL- og ukjente varsler lagres som info og blir aldri nye ordre.

## Telegram
| Kommando | |
|---|---|
| `/status` | Alle kontoer: EA online, Algo, balanse/equity, dagstap mot grense, strategier |
| `/status <id>` | Én konto eller strategi |
| `/pnl` | Resultat per strategi i dag, 7 og 30 dager |
| `/strategier` | Oppsettet fra `strategies.yaml` |
| `/siste [strategi]` | Siste signaler |
| `/pause <strategi\|konto\|alle>` | Stopp nye ordre (`/stopp` = alle) |
| `/resume <strategi\|konto\|alle>` | Start igjen, opphever også kontostopp (`/handel_paa` = alle) |
| `/lukk <konto> ja` | Lukk alle posisjoner på kontoen |
| `/nyod [dager]` | NY-OD-monitor: åpningsrange, brudd og NY-OD-3-resultat før og etter 23/5-handelen (7.12.2026). Sendes også fredag 22:35 |

## Trade-journal (`/journal`)
`mt5/WZ_TradeJournal.mq5` på hver MT5-terminal melder hver åpnet/lukket posisjon (EA og manuell) til
`POST /mt5/journal`. Når en trade lukkes ber boten om journal med knapper: plan ja/nei, setup, følelse,
karakter 1–5, og valgfritt tekst/talemelding/skjermbilde. Påminnelse etter 15 min og 1 time, tapere
mases til de er journalført, liste over manglende kl. 22:00, ingen varsler i helgen, ukesrapport søndag 18:00.
`/journal` (i dag), `/journal uke`, `/journal mangler`, `/journal J12`.
Oppsett: `mt5/TRADE_JOURNAL_OPPSETT.md`. Plan og datamodell: `docs/TRADE_JOURNAL.md`.

Dagsrapport sendes kl. `DAILY_SUMMARY_TIME` (norsk tid, standard 23:00), bare mandag–fredag.

I helga (fredag 17:00 til søndag 18:00 NY-tid) kommer ingen EA/MT5-varsler (OFFLINE, MT5 lukket, Algo av, megler borte, «Startet på nytt»), med mindre det har vart i over `WEEKEND_ALERT_SECONDS` (standard 1 døgn). Er noe fortsatt galt når markedet åpner, kommer varselet da.

## Miljøvariabler i Render
| Variabel | |
|---|---|
| `WEBHOOK_SECRET` | Nøkkel i TradingView-URL-en (`?key=...`) |
| `EXECUTION_ENABLED` | `on` = ordre sendes. Nødstopp for alt |
| `EA_KEY_FTMO1` (osv.) | Én nøkkel per konto, samme som `InpKey` i EA-en på den kontoen |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Telegram |
| `DAILY_SUMMARY_TIME` | `HH:MM`, tom = ingen dagsrapport |
| `JOURNAL_KEY` | Nøkkel for `WZ_TradeJournal.mq5` (InpKey), samme for alle terminaler |
| `JOURNAL_SETUPS`, `JOURNAL_LIST_TIME`, `JOURNAL_WEEKLY_TIME`, `JOURNAL_QUIET`, `JOURNAL_LOSER_REPEAT_MIN` | Journal: setup-knapper, 22:00-liste, søndagsrapport, stilletid, mas for tapere |
| `WEEKEND_ALERT_SECONDS` | Helg: EA/MT5-varsel bare etter så lang stillhet (standard 86400 = 1 døgn) |

## Oppsett av en ny konto i MT5 (f.eks. FTMO)
1. Installer en **egen** MT5 for kontoen (egen mappe), f.eks. FTMOs MT5-installer, eller kopier
   MT5-mappen og start med `terminal64.exe /portable`. Én terminal kan bare være logget inn på én
   konto om gangen, så hver konto trenger sin egen terminal.
2. Logg inn på kontoen (FTMO: login 1515466555, server FTMO-Demo).
3. Tools → Options → Expert Advisors: huk av *Allow algorithmic trading* og
   *Allow WebRequest for listed URL*, legg til Render-adressen.
4. Kopier `mt5/SMT_Render_Bridge.mq5` (v2.00) til `MQL5/Experts`, kompiler, dra den på et
   US100.cash-chart. `InpKey` = verdien av `EA_KEY_FTMO1` fra Render.
5. Skriv `/status` i Telegram: kontoen skal vise `EA v2.00: 🟢` og riktig balanse.
   Kjører EA-en på feil konto (annet login enn i fila), får den ingen ordre og du får varsel.

## TradingView-varsel (SMT-X1R)
Alert på `SMT-X1R` med *Any alert() function call*. Webhook-URL:
`https://<render-adresse>/webhook/tradingview?key=<WEBHOOK_SECRET>`.
Indikatoren sender selv JSON med `"strategy":"SMT-X1R"`, `"event":"entry"` og `smt_level`
(SL-nivået inkludert buffer). Alternativt kan strategien velges i URL-en med `&strategy=x1r`.

## Endepunkter
- `POST /webhook/tradingview` – TradingView
- `GET /mt5/next`, `POST /mt5/result`, `POST /mt5/closed` – EA-ene
- `GET /accounts?key=<WEBHOOK_SECRET>` – kontoer, risikostatus og strategier som JSON
- `GET /signals?key=<WEBHOOK_SECRET>` – siste signaler
- `GET /health`, `POST /telegram/webhook`, `GET /telegram/status`, `GET /telegram/reset`

## Kode
- `strategies.yaml` – kontoer og strategier
- `app/registry.py` – leser og validerer `strategies.yaml`
- `app/signals.py` – lagrer varsler og knytter dem til strategi
- `app/guards.py` – risikovakter per konto og strategi
- `app/executor.py` – sjekker og legger ordre i kø for riktig konto
- `app/ea_bridge.py` + `mt5/SMT_Render_Bridge.mq5` – EA-ene
- `app/telegram_bot.py` – varsler, kommandoer, dagsrapport
- `tests/` – `pip install pytest && pytest`
