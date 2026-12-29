# Liten konto (€200, 1:200 eller mer): SMT-EMA-4 + NY-OD-3

Tallene bak står i `/mnt/project-files/backtest/hoyrisiko_200/RAPPORT.md`. Kjør i en egen MT5-terminal, ikke sammen med FTMO.

## 1. Sjekk megleren (NAS100 → Specification)
| Hva | Skal være |
|---|---|
| Margin per lot på NAS100 | kontraktverdi delt på minst 200. Gearingen på kontoen gjelder ofte bare valuta |
| Minste lot | 0,01 |
| Spread rundt 15:30 norsk tid | under 2 punkter |
| Servertid | NY + 7 timer (UTC+2 om vinteren, UTC+3 om sommeren). Er den en annen, si fra før EA-ene startes |
| Symboler | noter navnene på NAS100 og US500 |

## 2. Innstillinger
Begge EA-ene, i tillegg til symbolnavnene:

| Input | Verdi |
|---|---|
| `InpInitialBalance` | 200 |
| `InpChallenge` | true |
| `InpStopDailyPct`, `InpStopMaxPct`, `InpFlattenDailyPct`, `InpFlattenMaxPct` | 0 (ellers stopper EA-ene etter 9 % tap) |
| `InpKey` | tom til kontoen er lagt inn i `strategies.yaml` |

SMT_EMA (v3.59): `InpRiskChallenge` se under, `InpABC` = true, `InpATRRisk` = true.
NY_OD (**v4.44**): `InpRiskChallenge` se under, `InpBias` = true, `InpDDHalvePct` = 0, `InpMaxMarginPct` = 90.

## 3. Velg risiko
Sjanse etter ca. 6 måneder på 1:200, forsiktig anslag (en tredjedel av fordelen fra backtesten). Backtest i parentes. «Tapt» = 90 % borte.

| SMT / NY-OD | Doblet til €400 | €1 000 | Tapt |
|---|---|---|---|
| 1 / 2 % | 22 % (64) | 0 % (6) | 0 % |
| **2,5 / 5 % (start her)** | **53 % (89)** | **16 % (59)** | **1 %** |
| 5 / 10 % | 61 % (91) | 29 % (75) | 34 % |

«€1 000» forutsetter at pengene blir stående til da. EA-ene stopper ikke selv på et mål: ta ut pengene og slå av Algo Trading for hånd.

## 4. Start
1. Kompiler NY_OD.mq5 og SMT_EMA.mq5 (F7), 0 errors.
2. Kjør på demo hos samme megler først, med €200 og samme gearing.
3. Sjekk i Experts at loten blir riktig. «Lot kuttet … pga. margin» betyr at marginen setter taket.
