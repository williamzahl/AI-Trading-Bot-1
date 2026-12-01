// Ren strategilogikk uten ATAS-avhengigheter. Samme regler som orderflow/backtest/of_backtest.py.
// Endrer du en regel her, endre den der også.
using System;
using System.Collections.Generic;

namespace OrderflowIndicators
{
    public sealed class AbsBar
    {
        public DateTime Time;      // UTC, bar-start
        public decimal Open, High, Low, Close;
        public decimal Volume, Delta;
        public decimal TopAsk;     // aggressive kjøp (ask) i de øverste ZonePts av baren
        public decimal BottomBid;  // aggressive salg (bid) i de nederste ZonePts av baren
    }

    public sealed class AbsSignal
    {
        public int Bar;            // trigger-bar (handel på close)
        public int AbsBar;         // absorpsjonsbar
        public DateTime Time, AbsTime;
        public string Side;        // "sell" / "buy"
        public decimal Level, Entry, Sl, Tp, SlPts, TpPts;
        public decimal AbsVol, AbsDelta, ZoneShare, TrigVol, TrigDelta;
    }

    public sealed class AbsorptionSettings
    {
        public decimal LevelStep = 250m;
        public decimal TouchBeyond = 2m;     // high kan være maks nivå + 2 (salg)
        public decimal TouchShort = 3m;      // high minst nivå - 3 (salg)
        public int ApproachBars = 10;
        public decimal ApproachPts = 10m;
        public int VolAvgBars = 20;
        public decimal VolMult = 1.5m;
        public decimal AbsDeltaRatio = 0.10m;
        public decimal ZonePts = 2m;
        public decimal ZoneShare = 0.25m;
        public int TriggerBars = 5;
        public decimal TrigDeltaRatio = 0.10m;
        public decimal CancelPts = 2m;
        public decimal SlBufferPts = 2m;
        public decimal SlMinPts = 8m;
        public decimal SlMaxPts = 40m;
        public decimal RR = 2m;
        public int CooldownBars = 10;
        public int SessionStartUtc = 13;     // inkludert
        public int SessionEndUtc = 20;       // ikke inkludert
    }

    /// Kalles én gang per LUKKET bar, i rekkefølge. Returnerer signal eller null.
    public sealed class AbsorptionEngine
    {
        private readonly AbsorptionSettings _s;
        private readonly List<AbsBar> _bars = new List<AbsBar>();

        private sealed class Setup { public int Bar; public decimal Level; public decimal Extreme; }
        private Setup _sell, _buy;
        private int _cooldownUntil = -1;

        public AbsorptionEngine(AbsorptionSettings s) { _s = s; }

        public int Count => _bars.Count;

        public void Reset()
        {
            _bars.Clear();
            _sell = _buy = null;
            _cooldownUntil = -1;
        }

        private bool InSession(DateTime t) => t.Hour >= _s.SessionStartUtc && t.Hour < _s.SessionEndUtc;

        private static decimal Ratio(decimal delta, decimal vol) => vol > 0 ? delta / vol : 0m;

        public AbsSignal OnBarClosed(AbsBar b)
        {
            _bars.Add(b);
            int i = _bars.Count - 1;
            AbsSignal sig = null;

            // 1) Ventende oppsett: avlys eller trigger
            if (_sell != null)
            {
                _sell.Extreme = Math.Max(_sell.Extreme, b.High);
                if (b.High > _sell.Level + _s.CancelPts || i - _sell.Bar > _s.TriggerBars) _sell = null;
                else if (i > _cooldownUntil && InSession(b.Time)
                         && Ratio(b.Delta, b.Volume) <= -_s.TrigDeltaRatio
                         && b.Close < _bars[_sell.Bar].Close)
                {
                    sig = MakeSignal("sell", _sell, i);
                    _sell = null;
                }
            }
            if (sig == null && _buy != null)
            {
                _buy.Extreme = Math.Min(_buy.Extreme, b.Low);
                if (b.Low < _buy.Level - _s.CancelPts || i - _buy.Bar > _s.TriggerBars) _buy = null;
                else if (i > _cooldownUntil && InSession(b.Time)
                         && Ratio(b.Delta, b.Volume) >= _s.TrigDeltaRatio
                         && b.Close > _bars[_buy.Bar].Close)
                {
                    sig = MakeSignal("buy", _buy, i);
                    _buy = null;
                }
            }
            if (sig != null)
            {
                _cooldownUntil = i + _s.CooldownBars;
                _sell = _buy = null;
                return sig;
            }

            // 2) Er denne baren en absorpsjonsbar?
            if (i < Math.Max(_s.VolAvgBars, _s.ApproachBars) || !InSession(b.Time) || b.Volume <= 0) return null;

            decimal avg = 0;
            for (int k = i - _s.VolAvgBars; k < i; k++) avg += _bars[k].Volume;
            avg /= _s.VolAvgBars;
            if (b.Volume < _s.VolMult * avg) return null;

            decimal lowestLow = decimal.MaxValue, highestHigh = decimal.MinValue;
            for (int k = i - _s.ApproachBars; k < i; k++)
            {
                lowestLow = Math.Min(lowestLow, _bars[k].Low);
                highestHigh = Math.Max(highestHigh, _bars[k].High);
            }
            decimal r = Ratio(b.Delta, b.Volume);

            // Salg: treffer nivå ovenfra-fra-under
            decimal lvlH = Math.Round(b.High / _s.LevelStep, MidpointRounding.AwayFromZero) * _s.LevelStep;
            if (b.High >= lvlH - _s.TouchShort && b.High <= lvlH + _s.TouchBeyond
                && lowestLow <= lvlH - _s.ApproachPts
                && r >= _s.AbsDeltaRatio
                && b.TopAsk >= _s.ZoneShare * b.Volume)
            {
                _sell = new Setup { Bar = i, Level = lvlH, Extreme = b.High };
            }

            // Kjøp: speilvendt
            decimal lvlL = Math.Round(b.Low / _s.LevelStep, MidpointRounding.AwayFromZero) * _s.LevelStep;
            if (b.Low <= lvlL + _s.TouchShort && b.Low >= lvlL - _s.TouchBeyond
                && highestHigh >= lvlL + _s.ApproachPts
                && r <= -_s.AbsDeltaRatio
                && b.BottomBid >= _s.ZoneShare * b.Volume)
            {
                _buy = new Setup { Bar = i, Level = lvlL, Extreme = b.Low };
            }
            return null;
        }

        private AbsSignal MakeSignal(string side, Setup st, int i)
        {
            var b = _bars[i];
            var a = _bars[st.Bar];
            decimal entry = b.Close;
            decimal slPts = side == "sell" ? st.Extreme + _s.SlBufferPts - entry : entry - (st.Extreme - _s.SlBufferPts);
            slPts = Math.Min(Math.Max(slPts, _s.SlMinPts), _s.SlMaxPts);
            decimal tpPts = slPts * _s.RR;
            decimal dir = side == "sell" ? -1m : 1m;
            decimal zone = a.Volume > 0 ? (side == "sell" ? a.TopAsk : a.BottomBid) / a.Volume : 0m;
            return new AbsSignal
            {
                Bar = i, AbsBar = st.Bar, Time = b.Time, AbsTime = a.Time, Side = side, Level = st.Level,
                Entry = entry, Sl = entry - dir * slPts, Tp = entry + dir * tpPts, SlPts = slPts, TpPts = tpPts,
                AbsVol = a.Volume, AbsDelta = a.Delta, ZoneShare = Math.Round(zone, 4),
                TrigVol = b.Volume, TrigDelta = b.Delta
            };
        }
    }
}
