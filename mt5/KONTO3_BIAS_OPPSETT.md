# Konto 3: SMT-EMA-4 + NY-OD-3 med nyhets-BIAS

Konto 3 (Pepperstone 2, MT5 62161681) kjører de samme EA-ene som konto 1 og 2, men tar bare handler
i retningen til dagens nyhets-BIAS for NAS100. Konto 1 og 2 er uendret og er sammenligningen.

## Regel
| BIAS | SMT-EMA-4 (løpende BIAS) | NY-OD-3 (BIAS låst 09:00 NY) |
|---|---|---|
| LONG | bare kjøp | bare brudd opp |
| SHORT | bare salg | bare brudd ned |
| NEUTRAL | begge veier | begge veier |
| Utdatert (> 10 min) eller Render svarer ikke | begge veier | begge veier |

Åpne handler lukkes aldri fordi BIAS snur. Filteret gjelder bare konto 3 (`news_bias: filter` i
`strategies.yaml`), uansett `INTEL_BIAS_MODE`. Render sender retningen i heartbeat-svaret
(`NONE;bias=SHORT;only=short`). Gamle EA-versjoner ignorerer det og handler begge veier.

## Oppsett i MT5 (konto 3-terminalen)
1. Kopier `SMT_EMA.mq5` (v3.57) og `NY_OD.mq5` (v4.42) til `MQL5/Experts`, kompiler begge (F7).
2. Tools → Options → Expert Advisors: *Allow algorithmic trading* og *Allow WebRequest* med Render-adressen.
3. SMT-EMA på et NAS100 M1-chart:
   `InpKey` = `EA_KEY_KONTO3`, `InpStrategyId` = `smt3`, `InpNewsBias` = true,
   `InpABC` = true, `InpATRRisk` = true, `InpChallenge` = true, symboler `NAS100` / `US500`.
4. NY-OD på et annet NAS100 M1-chart:
   `InpKey` = `EA_KEY_KONTO3`, `InpStrategyId` = `nyod3`, `InpBias` = true, `InpNewsBias` = true,
   `InpChallenge` = true, `InpServerMinusNY` = 7, symboler `NAS100` / `US500`.
5. Telegram: `/nystart konto3` (ny periode fra nå), så `/status konto3`.
   Der skal det stå `🧭 Nyhets-BIAS: …` og ingen `⚠️ InpNewsBias er AV`.
