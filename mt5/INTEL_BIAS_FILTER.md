# Fundamental Intelligence som filter i EA-ene

Nettside: `https://<render-url>/intel` (mobilvennlig, oppdateres hvert 2. minutt).
Telegram: egen nyhetsbot (NEWS_TELEGRAM_BOT_TOKEN) med `/bias` og `/nyheter`. Trading-boten får aldri nyheter.

## Endepunkt for EA

`GET /intel/bias.txt?symbol=NAS100&horizon=intraday` (symbol `NAS100` eller `US500`,
horizon `intraday`, `swing` eller `long`). Legg til `&key=...` hvis `INTEL_PAGE_KEY` er satt.

Svar, én linje:

```
LONG;0.420;LOCKED;2026-12-03;0
```

| Felt | Betydning |
|---|---|
| 1 | `LONG`, `SHORT` eller `NEUTRAL` (terskel ±0.20) |
| 2 | score −1 … +1 |
| 3 | `LOCKED` = låst kl. 15:00 (bruk denne for NY-åpning), `LIVE` = før 15:00 |
| 4 | handelsdag |
| 5 | `1` = vi er nå ±15 min rundt en høy-impact nyhet (CPI, NFP, FOMC …) |

Dagen nullstilles 22:15 norsk tid. Full data: `/intel/bias.json`.

## MQL5-skisse (ikke lagt inn i EA-ene ennå)

Legg Render-URL-en inn under Verktøy → Alternativer → Expert Advisors → «Tillat WebRequest».

```mql5
input bool   InpUseBias   = false;      // bruk bias-filter
input string InpBiasUrl   = "https://<render-url>/intel/bias.txt?symbol=NAS100&horizon=intraday";

// 1 = long tillatt, -1 = short tillatt, 0 = begge, 99 = stå over (nyhetsvindu)
int BiasFilter()
{
   if(!InpUseBias) return 0;
   char post[], res[]; string hdr;
   int code = WebRequest("GET", InpBiasUrl, "", 5000, post, res, hdr);
   if(code != 200) return 0;                // ingen data: ikke blokker
   string parts[];
   if(StringSplit(CharArrayToString(res), ';', parts) < 5) return 0;
   if(parts[4] == "1") return 99;
   if(parts[0] == "LONG")  return 1;
   if(parts[0] == "SHORT") return -1;
   return 0;
}
```

Hent én gang per minutt (ikke per tick), og test filteret i backtest/forward før det slås på.

## AI-vurdering (valgfritt)

Sett `ANTHROPIC_API_KEY` i Render (lag nøkkel på console.anthropic.com, sett et månedstak der).
Da vurderer Claude Haiku 5.5 hver ny overskrift (retning NQ/ES, breaking, kort begrunnelse på norsk).
Forventet kostnad: noen få dollar i måneden. Tak: `INTEL_AI_MAX_PER_DAY` (standard 1500 nyheter).
Uten nøkkel brukes ord-reglene. Status vises under «Kilder» på /intel.
