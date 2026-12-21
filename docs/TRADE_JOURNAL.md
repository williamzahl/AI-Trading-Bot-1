# Trade-journal: plan og datamodell

Mål: hver trade på MT5 (EA og manuell, også de dårlige) blir journalført i Telegram med en gang
den lukkes, på under 30 sekunder.

```
MT5 (WZ_TradeJournal.mq5, OnTradeTransaction)
   │  POST /mt5/journal  (JSON, header X-Journal-Key)
   ▼
Render (samme app og Postgres som SMT-boten)  ──►  Telegram (samme bot)
   journal_trade + journal_entry                  varsel med knapper, påminnelser,
                                                  22:00-liste, /journal, ukesrapport
```

Bygd inn i den eksisterende boten (samme Render-tjeneste, database og Telegram-bot), fordi den
allerede har eier-chat, webhook, kontooppsett (strategies.yaml: login → kontonavn, magic → EA-navn)
og bakgrunnsjobber. Ingen ny tjeneste å betale for eller passe på.

## Datamodell

**journal_trade** – én rad per MT5-posisjon, unik på `(login, position_id)`
| Felt | |
|---|---|
| login, server, account_id, account_name | konto (navn fra strategies.yaml hvis login finnes der) |
| position_id | MT5 sin posisjons-ID = trade-ID-en alt kobles til |
| symbol, side (BUY/SELL), volume | |
| entry_price, exit_price, sl, tp | entry/exit er volumvektet ved delvis inn/ut |
| profit, commission, swap | profit = netto (profit + provisjon + swap) |
| magic, source (EA/MANUAL), strategy_name | magic 0 = manuell; EA-navn fra strategies.yaml |
| close_reason | SL / TP / MANUAL / SO / EA |
| opened_at, closed_at | UTC i databasen, vist i Europe/Oslo |
| status | open / closed |
| journal_status | none (åpen) / pending / done / skipped |
| alert_message_id, reminders_sent, last_reminder_at | påminnelser |

**journal_entry** – journalen, 1:1 med traden (`trade_id`)
| Felt | |
|---|---|
| followed_plan | Ja / Nei |
| setup | fra `JOURNAL_SETUPS` (+ EA-navnet for EA-trades) |
| emotion | calm / fomo / revenge / fear / greed |
| grade | 1–5, utførelse |
| note | fritekst |
| voice_file_ids, photo_file_ids | Telegram file_id for talemeldinger og skjermbilder |
| completed_at | |

## Regler
- Varsel når traden lukkes: data + knapper. Plan → Setup → Følelse → Karakter (4 trykk). Så valgfritt
  tekst / talemelding / bilde (send rett etter, eller svar på journalmeldingen senere).
- Påminnelse 15 min og 1 time etter varselet. Tapere: videre hvert `JOURNAL_LOSER_REPEAT_MIN` (120)
  til de er journalført. Tapere har ingen «Hopp over»-knapp.
- Kl. 22:00 man–fre: liste over alt som mangler journal (bare hvis noe mangler).
- Ingen varsler lørdag/søndag eller i stilletiden 23:00–07:00. Trades som lukkes da, varsles mandag/morgen.
  Unntak: ukesrapporten søndag 18:00.
- `/journal` = dagens trades. `/journal uke`, `/journal mangler`, `/journal J12`.
- Ukesrapport: vinn-rate når planen ble fulgt vs ikke, P/L per følelse og setup, EA vs manuell,
  snittkarakter, de 3 verste tradene med notatene.

## Faser (alle testet i `tests/test_journal.py`)
1. Mottak + lagring: `/mt5/journal`, nøkkel, dubletter, netto P/L, EA vs manuell.
2. MQL5: `mt5/WZ_TradeJournal.mq5` (OnTradeTransaction, kø med nye forsøk, historikk ved start).
3. Telegram: varsel, knappeflyt, notat/tale/bilde, tapere kan ikke hoppes over.
4. Påminnelser: 15 min / 1 t, tapere videre, helg og stilletid, 22:00-liste.
5. `/journal` og ukesrapport.
