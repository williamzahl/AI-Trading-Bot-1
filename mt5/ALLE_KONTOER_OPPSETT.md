# Alle kontoer: nyeste EA og innstillinger (06.12.2026)

## Filer

| Fil | Versjon | Brukes på |
|---|---|---|
| `mt5/SMT_EMA.mq5` | **v3.55** | konto 1, 3, 4 og 5 (SMT-EMA-1, SMT-EMA-1, SMT-EMA-2 og SMT-EMA-4) |
| `mt5/NY_OD.mq5` | **v4.40** | konto 1, 2 og 5 (NY-OD-2, NY-OD-1 og NY-OD-3) |

v3.55 og v4.40 endrer ingenting på kontoene som går nå: det nye (InpATRRisk og InpBias) er av som standard.
| `pine/SMT-EMA-1.pine` | | TradingView, konto 1 og 3 (bare visning) |
| `pine/SMT-EMA-2.pine` | | TradingView, konto 4 (bare visning, A/B/C på) |
| `pine/NY-OD.pine` | v4.31 | TradingView, NY-OD (bare visning) |

EA-ene handler selv. TradingView er bare for å se signalene, så du trenger ingen alerts eller webhooks.

## Nye navn (02.12.2026)
- `SMT_X1R.mq5` heter nå **`SMT_EMA.mq5`** (v3.53) og `NYSE_OpeningDrive.mq5` heter **`NY_OD.mq5`** (v4.31). Reglene er helt like, bare navn og meldinger er endret.
- **Slett de gamle filene** (`SMT_X1R.mq5/.ex5` og `NYSE_OpeningDrive.mq5/.ex5`) fra *MQL5 > Experts*, så du ikke drar inn feil EA.
- Strategi-id-ene (`x1r`, `x1r3`, `x1r4`, `nyod`, `nyod2`) og magic numbers er de samme. De er bare interne nøkler, og navnene du ser i Telegram er SMT-EMA-1 (konto 1 og 3), SMT-EMA-2 (konto 4), NY-OD-1 og NY-OD-2.
- Åpne handler blir funnet igjen som før.

## Før du starter (gjelder alle)
1. Lukk ingen åpne handler. EA-en finner sine egne handler igjen via magic number.
2. På hver konto: legg filene i *File > Open Data Folder > MQL5 > Experts*, åpne dem i MetaEditor (F4) og trykk **F7**. Det skal stå *0 errors*.
3. Fjern den gamle EA-en fra chartet (høyreklikk, *Expert list*, *Remove*) og dra den nye inn.
4. I *Inputs*: trykk **Reset** nederst først. MT5 husker ellers gamle verdier. Sett deretter verdiene i tabellen under.
5. Under *Common*: «Allow Algo Trading». Den grønne Algo Trading-knappen øverst skal være på.
6. *Tools > Options > Expert Advisors > Allow WebRequest*: `https://smt-webhook-4dgq.onrender.com` skal stå der.
7. Bare én kopi av hver EA per konto. To like EA-er på samme konto gir doble handler.

EA-nøklene (InpKey) finner du i Render under *Environment*. Navnene står i tabellen.

---

## Konto 1: FTMO 50k (1515466555)
To EA-er på samme konto, hver på sitt eget chart.

**A) SMT_EMA v3.53 (SMT-EMA-1) på et US100.cash-chart**

| Input | Verdi |
|---|---|
| InpSymNas / InpSymSpx | `US100.cash` / `US500.cash` (standard) |
| InpKey | verdien av `EA_KEY_FTMO1` |
| InpStrategyId | `x1r` (standard) |
| InpChallenge | `true` (0,5 %) |
| InpMgmt | 2) Trail 2R/1,5R (standard) |
| InpABC | `false` (standard) |
| InpInitialBalance | `50000` |

**B) NY_OD v4.31 (NY-OD-2) på et annet US100.cash-chart**

| Input | Verdi |
|---|---|
| InpSymNas / InpSymSpx | `US100.cash` / `US500.cash` (standard) |
| InpKey | verdien av `EA_KEY_FTMO1` (samme nøkkel som SMT) |
| InpStrategyId | **`nyod2`** |
| InpChallenge | `true` (1,0 %) |
| InpTP_R / InpTrailStartR / InpTrailDistR | 10 / 5 / 3 (standard) |
| InpInitialBalance | `50000` |

## Konto 2: Pepperstone 1 (62161676)
**NY_OD v4.31 (NY-OD-1) på et NAS100-chart**

| Input | Verdi |
|---|---|
| InpSymNas / InpSymSpx | **`NAS100` / `US500`** |
| InpKey | verdien av `EA_KEY_KONTO2` |
| InpStrategyId | `nyod` (standard) |
| InpChallenge | **`false`** (gir 0,6 %) |
| InpInitialBalance | startbalansen på kontoen |

## Konto 3: Pepperstone 2 (62161681)
**SMT_EMA v3.53 (SMT-EMA-1) på et NAS100-chart**

| Input | Verdi |
|---|---|
| InpSymNas / InpSymSpx | **`NAS100` / `US500`** |
| InpKey | verdien av `EA_KEY_KONTO3` |
| InpStrategyId | **`x1r3`** |
| InpChallenge | `true` (0,5 %) |
| InpABC | `false` (standard) |
| InpInitialBalance | startbalansen på kontoen |

## Konto 4: Pepperstone 3 (62161682)
**SMT_EMA v3.53 (SMT-EMA-2) på et NAS100-chart**

| Input | Verdi |
|---|---|
| InpSymNas / InpSymSpx | **`NAS100` / `US500`** |
| InpKey | verdien av `EA_KEY_KONTO4` (ny, lag den i Render først) |
| InpStrategyId | **`x1r4`** |
| InpChallenge | `true` (B = 0,5 %) |
| **InpABC** | **`true`** (A 0,75 %, B 0,5 %, C 0,25 %) |
| InpInitialBalance | startbalansen på kontoen |

## Konto 5: FTMO 50k (2), ny challenge (fra 07.12.2026)
To EA-er på samme konto, hver på sitt eget US100.cash-chart. Nøkkel: `EA_KEY_FTMO2` (lag den i Render under *Environment* først, en lang tilfeldig tekst).

**A) SMT_EMA v3.55 (SMT-EMA-4)**

| Input | Verdi |
|---|---|
| InpSymNas / InpSymSpx | `US100.cash` / `US500.cash` (standard) |
| InpKey | verdien av `EA_KEY_FTMO2` |
| InpStrategyId | **`x1r5`** |
| InpChallenge | `true` (grunnrisiko 0,5 %) |
| InpMgmt | 2) Trail 2R/1,5R (standard) |
| **InpABC** | **`true`** |
| **InpATRRisk** | **`true`** (resten av ATR-gruppen: standard 14 / 480 / 1.1 / 0.5 / 1.25 / 1500-1800) |
| InpInitialBalance | `50000` |

Risiko per handel blir 0,5 % × A/B/C (1,5 / 1 / 0,5) × ATR (0,5 eller 1,25), altså 0,125–0,94 %.

**B) NY_OD v4.40 (NY-OD-3)**

| Input | Verdi |
|---|---|
| InpSymNas / InpSymSpx | `US100.cash` / `US500.cash` (standard) |
| InpKey | verdien av `EA_KEY_FTMO2` (samme nøkkel) |
| InpStrategyId | **`nyod3`** |
| InpChallenge | `true` (1,0 %) |
| **InpBias** | **`true`** (InpSkipCPIFOMC `true`, InpExtraSkip tom) |
| InpInitialBalance | `50000` |

Ikke bruk /new for denne kontoen. /new bytter ut konto 1. Konto 5 er en egen konto i `strategies.yaml` (`ftmo2`, Challenge fase 1).
CPI- og FOMC-datoene ligger i koden til og med desember 2027. Datoer for 2028 legges i InpExtraSkip eller i koden.

---

## Sjekk etterpå
- Telegram får «… startet på konto …» for hver EA (5 meldinger totalt).
- `/status` viser alle 4 kontoene med 🟢 og riktig versjon: SMT-EMA v3.53 og NY-OD v4.31.
- `/strategier` viser SMT-EMA-1 (konto 1), NY-OD-2, NY-OD-1, SMT-EMA-1 (konto 3) og SMT-EMA-2 (konto 4).
- `/status` viser under SMT-EMA-2: «⚖️ A/B/C-risiko PÅ: A 0.75 % · B 0.5 % · C 0.25 %».
- Hvis en konto ikke dukker opp, er det nesten alltid feil InpKey eller InpStrategyId.
