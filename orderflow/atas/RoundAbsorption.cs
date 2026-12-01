// ATAS-indikator: absorpsjon ved runde tall (000/250/500/750) på MNQ/NQ.
// - Tegner pil på trigger-baren (salg = pil ned, kjøp = pil opp)
// - Eksporterer bars/footprint/signaler for backtest (Dokumenter\ATAS\OrderflowExport)
// - Kan skrive live-signal til MT5 Common\Files\of_absorb_signal.json (av som standard)
// Skrevet mot ATAS 7/8 (.NET 8). Bare lukkede barer brukes.
using System;
using System.ComponentModel;
using System.ComponentModel.DataAnnotations;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Text;

using ATAS.Indicators;
using ATAS.Indicators.Drawing;

using Utils.Common.Logging;

namespace OrderflowIndicators
{
    [DisplayName("Round Number Absorption")]
    [Category("Order Flow")]
    public class RoundAbsorption : Indicator
    {
        private static readonly CultureInfo Inv = CultureInfo.InvariantCulture;

        private readonly ValueDataSeries _sellArrows = new ValueDataSeries("RA_Sell", "Salg") { VisualType = VisualMode.DownArrow };
        private readonly ValueDataSeries _buyArrows = new ValueDataSeries("RA_Buy", "Kjøp") { VisualType = VisualMode.UpArrow };

        private readonly AbsorptionSettings _set = new AbsorptionSettings();
        private AbsorptionEngine _engine;
        private int _lastClosed = -1;

        private StreamWriter _barsW, _levelsW, _sigW;
        private string _lastLiveId = "";

        #region Innstillinger

        [Display(Name = "Nivåsteg (pt)", GroupName = "Nivå", Order = 10)]
        public decimal LevelStep { get => _set.LevelStep; set { _set.LevelStep = value; RecalculateValues(); } }

        [Display(Name = "Volum x snitt", GroupName = "Absorpsjon", Order = 20)]
        public decimal VolMult { get => _set.VolMult; set { _set.VolMult = value; RecalculateValues(); } }

        [Display(Name = "Snitt over barer", GroupName = "Absorpsjon", Order = 21)]
        public int VolAvgBars { get => _set.VolAvgBars; set { _set.VolAvgBars = Math.Max(1, value); RecalculateValues(); } }

        [Display(Name = "Delta/volum absorpsjon", GroupName = "Absorpsjon", Order = 22)]
        public decimal AbsDeltaRatio { get => _set.AbsDeltaRatio; set { _set.AbsDeltaRatio = value; RecalculateValues(); } }

        [Display(Name = "Andel i topp/bunn-sone", GroupName = "Absorpsjon", Order = 23)]
        public decimal ZoneShare { get => _set.ZoneShare; set { _set.ZoneShare = value; RecalculateValues(); } }

        [Display(Name = "Sone (pt)", GroupName = "Absorpsjon", Order = 24)]
        public decimal ZonePts { get => _set.ZonePts; set { _set.ZonePts = value; RecalculateValues(); } }

        [Display(Name = "Trigger innen barer", GroupName = "Trigger", Order = 30)]
        public int TriggerBars { get => _set.TriggerBars; set { _set.TriggerBars = Math.Max(1, value); RecalculateValues(); } }

        [Display(Name = "Delta/volum trigger", GroupName = "Trigger", Order = 31)]
        public decimal TrigDeltaRatio { get => _set.TrigDeltaRatio; set { _set.TrigDeltaRatio = value; RecalculateValues(); } }

        [Display(Name = "RR", GroupName = "Handel", Order = 40)]
        public decimal RR { get => _set.RR; set { _set.RR = value; RecalculateValues(); } }

        [Display(Name = "Økt start (UTC-time)", GroupName = "Handel", Order = 41)]
        public int SessionStartUtc { get => _set.SessionStartUtc; set { _set.SessionStartUtc = value; RecalculateValues(); } }

        [Display(Name = "Økt slutt (UTC-time)", GroupName = "Handel", Order = 42)]
        public int SessionEndUtc { get => _set.SessionEndUtc; set { _set.SessionEndUtc = value; RecalculateValues(); } }

        [Display(Name = "Eksporter til fil", GroupName = "Eksport", Order = 50)]
        public bool ExportEnabled { get => _export; set { _export = value; RecalculateValues(); } }
        private bool _export = true;

        [Display(Name = "Navn på eksport", GroupName = "Eksport", Order = 51)]
        public string ExportName { get => _exportName; set { _exportName = value; RecalculateValues(); } }
        private string _exportName = "MNQ_1m";

        [Display(Name = "Live-signal til MT5", GroupName = "Live", Order = 60)]
        public bool LiveSignal { get; set; } = false;

        #endregion

        public RoundAbsorption() : base(true)
        {
            DenyToChangePanel = true;
            DataSeries[0].IsHidden = true;
            ((ValueDataSeries)DataSeries[0]).VisualType = VisualMode.Hide;
            DataSeries.Add(_sellArrows);
            DataSeries.Add(_buyArrows);
        }

        protected override void OnRecalculate()
        {
            CloseFiles();
            _engine = null;
            _lastClosed = -1;
        }

        protected override void OnCalculate(int bar, decimal value)
        {
            if (_engine == null)
            {
                _engine = new AbsorptionEngine(_set);
                _lastClosed = -1;
                OpenFiles();
            }

            // Behandle alle barer som nå er lukket (alle unntatt siste)
            int lastClosedNow = Math.Min(bar, CurrentBar - 2);
            while (_lastClosed < lastClosedNow)
            {
                _lastClosed++;
                ProcessClosedBar(_lastClosed);
            }
        }

        private void ProcessClosedBar(int bar)
        {
            var c = GetCandle(bar);
            decimal topAsk = 0, bottomBid = 0;
            var levels = c.GetAllPriceLevels();
            if (levels != null)
            {
                foreach (var lv in levels)
                {
                    if (lv.Price >= c.High - _set.ZonePts) topAsk += lv.Ask;
                    if (lv.Price <= c.Low + _set.ZonePts) bottomBid += lv.Bid;
                    _levelsW?.WriteLine(string.Join(",", Ts(c.Time), D(lv.Price), D(lv.Ask), D(lv.Bid)));
                }
            }

            _barsW?.WriteLine(string.Join(",", Ts(c.Time), D(c.Open), D(c.High), D(c.Low), D(c.Close), D(c.Volume),
                D(c.Ask), D(c.Bid), D(c.Delta), D(c.MaxDelta), D(c.MinDelta), D(c.Ticks)));

            var sig = _engine.OnBarClosed(new AbsBar
            {
                Time = c.Time, Open = c.Open, High = c.High, Low = c.Low, Close = c.Close,
                Volume = c.Volume, Delta = c.Delta, TopAsk = topAsk, BottomBid = bottomBid
            });
            if (sig == null) return;

            decimal off = InstrumentInfo.TickSize * 4;
            if (sig.Side == "sell") _sellArrows[bar] = c.High + off;
            else _buyArrows[bar] = c.Low - off;

            _sigW?.WriteLine(string.Join(",", Ts(sig.Time), sig.Side, D(sig.Level), Ts(sig.AbsTime), D(sig.Entry),
                D(sig.Sl), D(sig.Tp), D(sig.SlPts), D(sig.TpPts), D(sig.AbsVol), D(sig.AbsDelta), D(sig.ZoneShare),
                D(sig.TrigVol), D(sig.TrigDelta)));
            _sigW?.Flush();

            if (LiveSignal) TryWriteLive(sig, c.Time);
        }

        // --- Live-signal til MT5 (bro A: fil i MetaQuotes Common\Files) ---
        private void TryWriteLive(AbsSignal sig, DateTime barTime)
        {
            try
            {
                // Bare ferske barer, ikke historikk (barTime er bar-start, UTC)
                if ((DateTime.UtcNow - barTime).TotalMinutes > 10) return;
                string id = sig.Time.ToString("yyyyMMddHHmmss", Inv);
                if (id == _lastLiveId) return;
                _lastLiveId = id;

                string dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
                    "MetaQuotes", "Terminal", "Common", "Files");
                Directory.CreateDirectory(dir);
                string json = "{" +
                    $"\"id\":\"{id}\",\"time_utc\":\"{sig.Time.ToString("yyyy-MM-dd HH:mm:ss", Inv)}\"," +
                    $"\"source\":\"{InstrumentInfo.Instrument}\",\"side\":\"{sig.Side}\",\"level\":{D(sig.Level)}," +
                    $"\"entry_ref\":{D(sig.Entry)},\"sl_pts\":{D(sig.SlPts)},\"tp_pts\":{D(sig.TpPts)}" + "}";
                string tmp = Path.Combine(dir, "of_absorb_signal.json.tmp");
                string dst = Path.Combine(dir, "of_absorb_signal.json");
                File.WriteAllText(tmp, json, new UTF8Encoding(false));
                File.Move(tmp, dst, true);
            }
            catch (Exception ex)
            {
                this.LogError("RoundAbsorption live-signal: " + ex.Message);
            }
        }

        // --- Eksport ---
        private void OpenFiles()
        {
            CloseFiles();
            if (!ExportEnabled) return;
            try
            {
                string dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments), "ATAS", "OrderflowExport");
                Directory.CreateDirectory(dir);
                string name = string.Concat((ExportName ?? "MNQ").Split(Path.GetInvalidFileNameChars()));

                _barsW = new StreamWriter(Path.Combine(dir, $"bars_{name}.csv"), false, new UTF8Encoding(false));
                _barsW.WriteLine("time,open,high,low,close,volume,ask,bid,delta,max_delta,min_delta,ticks");

                var gz = new GZipStream(File.Create(Path.Combine(dir, $"levels_{name}.csv.gz")), CompressionLevel.Fastest);
                _levelsW = new StreamWriter(gz, new UTF8Encoding(false));
                _levelsW.WriteLine("time,price,ask,bid");

                _sigW = new StreamWriter(Path.Combine(dir, $"signals_{name}.csv"), false, new UTF8Encoding(false));
                _sigW.WriteLine("time,side,level,abs_time,entry,sl,tp,sl_pts,tp_pts,abs_vol,abs_delta,zone_share,trig_vol,trig_delta");
            }
            catch (Exception ex)
            {
                this.LogError("RoundAbsorption eksport: " + ex.Message);
                CloseFiles();
            }
        }

        private void CloseFiles()
        {
            try { _barsW?.Dispose(); } catch { }
            try { _levelsW?.Dispose(); } catch { }
            try { _sigW?.Dispose(); } catch { }
            _barsW = _levelsW = _sigW = null;
        }

        protected override void OnDispose()
        {
            CloseFiles();
        }

        private static string Ts(DateTime t) => t.ToString("yyyy-MM-dd HH:mm:ss", Inv);
        private static string D(decimal v) => v.ToString(Inv);
        private static string D(int v) => v.ToString(Inv);
        private static string D(long v) => v.ToString(Inv);
    }
}
