# Verifisering av SMT_X1R.mq5 mot SMT-X1R.pine

`x1r_port.py` er EA-logikken skrevet som Python, linje for linje lik `SMT_X1R.mq5`
(som igjen er portert fra `pine/SMT-X1R.pine`). Data: Pepperstone M1 (`backtest/data/PEPPER_*_1m.csv.gz`).

- `compare_engine.py 60 150000`: signalene mot den uavhengige Pine-replikaen `backtest/smt4/engine.py`
  med Pine-innstillingene. Resultat: 1004 av 1004 signaler like (siste ~5 mnd).
- `compare_control.py`: handel for handel mot `pine/SMT-X1R_kontrollhandler_nov2026.csv` (43 handler, 10.-27. nov 2026).
  Med Pine-reglene: 37 av 43 identiske. Kontrollfila ble laget av backtesten med styrke 0 i selve
  SMT-deteksjonen og 60 som filter etterpå. Med den varianten gir porten 43 av 43 identiske handler.
