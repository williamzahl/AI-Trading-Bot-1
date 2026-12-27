# Kjør en EA mot 1-minuttsdata uten MT5
`python build.py ../WZ_TREND.mq5 trend` oversetter .mq5-filen til C++ (g++) med en liten MT5-etterligning (`mql.hpp`, `main.hpp`).

    ./trend BTC.bin spread=0.025 swapL=-22.5 swapS=7.5 InpEMA=50 InpRiskPercent=1

- Datafil: float64-rader `tid,open,high,low,close` (UTC-sekunder), laget av `backtest/krypto_grid/prep.py`.
- Alle `input`-navn kan settes. Ekstra: `from`, `to`, `reject=0.3` (avviste ordre), `restart=777` (omstart hvert 777. minutt),
  `tester=0` (oppfører seg som live), `verbose=1`, `lotmin`, `margin`.
- `--timer` til build.py for EA-er som bare bruker OnTimer (Simple_DCA). Støtter bare D1 for iMA/iATR.
- Kontraktstørrelse er 1, servertid UTC+2. En ren bygging her er ikke det samme som at MetaEditor godtar filen.
- Nettkall (WebRequest) går aldri ut: `tester=0 InpKey=x httplog=fil` skriver dem til en fil, og `httpcmd=fil` med linjer `fra til svar`
  (servertid) styrer svaret på heartbeat, f.eks. `block=pauset`, `cmd=close_all` eller `FAIL` for nettbrudd.
