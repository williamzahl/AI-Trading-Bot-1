// ATAS-indikator: logger ordreboken (DOM) ±N pt rundt beste pris hvert sekund.
// Én gzip-fil per time: Dokumenter\ATAS\DomLog\dom_<instr>_yyyyMMdd_HH.csv.gz (UTC)
// Kolonner: t_utc_ms,best_bid,best_ask,bid_sizes,ask_sizes
//   bid_sizes = størrelse per tick fra beste bid og nedover, skilt med |
//   ask_sizes = størrelse per tick fra beste ask og oppover, skilt med |
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.ComponentModel.DataAnnotations;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Text;
using System.Threading;

using ATAS.DataFeedsCore;
using ATAS.Indicators;
using ATAS.Indicators.Drawing;

using Utils.Common.Logging;

namespace OrderflowIndicators
{
    [DisplayName("DOM Heatmap Logger")]
    [Category("Order Flow")]
    public class DomLogger : Indicator
    {
        private static readonly CultureInfo Inv = CultureInfo.InvariantCulture;

        private Timer _timer;
        private readonly object _lock = new object();
        private StreamWriter _w;
        private string _currentFile = "";
        private int _busy;
        private int _lines;

        [Display(Name = "Pt hver side", GroupName = "DOM", Order = 10)]
        public decimal RangePts { get; set; } = 40m;

        [Display(Name = "Intervall (ms)", GroupName = "DOM", Order = 11)]
        public int IntervalMs { get; set; } = 1000;

        public DomLogger() : base(true)
        {
            DenyToChangePanel = true;
            DataSeries[0].IsHidden = true;
            ((ValueDataSeries)DataSeries[0]).VisualType = VisualMode.Hide;
        }

        protected override void OnCalculate(int bar, decimal value)
        {
            // Start loggingen når vi er på siste (live) bar
            if (bar == CurrentBar - 1 && _timer == null)
            {
                int ms = Math.Max(200, IntervalMs);
                _timer = new Timer(_ => Tick(), null, ms, ms);
            }
        }

        private void Tick()
        {
            if (Interlocked.Exchange(ref _busy, 1) == 1) return;
            try
            {
                var snap = MarketDepthInfo?.GetMarketDepthSnapshot();
                if (snap == null) return;

                var bids = new Dictionary<decimal, decimal>();
                var asks = new Dictionary<decimal, decimal>();
                decimal bestBid = 0, bestAsk = decimal.MaxValue;
                foreach (var m in snap)
                {
                    if (m.Volume <= 0) continue;
                    if (m.DataType == MarketDataType.Bid)
                    {
                        bids[m.Price] = m.Volume;
                        if (m.Price > bestBid) bestBid = m.Price;
                    }
                    else if (m.DataType == MarketDataType.Ask)
                    {
                        asks[m.Price] = m.Volume;
                        if (m.Price < bestAsk) bestAsk = m.Price;
                    }
                }
                if (bestBid <= 0 || bestAsk == decimal.MaxValue) return;

                decimal tick = InstrumentInfo.TickSize;
                if (tick <= 0) return;
                int n = (int)Math.Round(RangePts / tick);

                var sb = new StringBuilder(4096);
                var now = DateTime.UtcNow;
                long ms = new DateTimeOffset(now).ToUnixTimeMilliseconds();
                sb.Append(ms.ToString(Inv)).Append(',')
                  .Append(bestBid.ToString(Inv)).Append(',')
                  .Append(bestAsk.ToString(Inv)).Append(',');
                for (int k = 0; k <= n; k++)
                {
                    if (k > 0) sb.Append('|');
                    bids.TryGetValue(bestBid - k * tick, out var v);
                    sb.Append(v.ToString(Inv));
                }
                sb.Append(',');
                for (int k = 0; k <= n; k++)
                {
                    if (k > 0) sb.Append('|');
                    asks.TryGetValue(bestAsk + k * tick, out var v);
                    sb.Append(v.ToString(Inv));
                }

                lock (_lock)
                {
                    EnsureFile(now);
                    _w?.WriteLine(sb.ToString());
                    if (++_lines % 60 == 0) _w?.Flush();
                }
            }
            catch (Exception ex)
            {
                this.LogError("DomLogger: " + ex.Message);
            }
            finally
            {
                Interlocked.Exchange(ref _busy, 0);
            }
        }

        private void EnsureFile(DateTime nowUtc)
        {
            string dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments), "ATAS", "DomLog");
            string instr = string.Concat((InstrumentInfo.Instrument ?? "X").Split(Path.GetInvalidFileNameChars()));
            string file = Path.Combine(dir, $"dom_{instr}_{nowUtc:yyyyMMdd_HH}.csv.gz");
            if (file == _currentFile && _w != null) return;

            CloseFile();
            Directory.CreateDirectory(dir);
            bool exists = File.Exists(file);
            // Append: ny gzip-blokk på slutten av fila (gzip tåler flere blokker etter hverandre)
            var fs = new FileStream(file, FileMode.Append, FileAccess.Write, FileShare.Read);
            _w = new StreamWriter(new GZipStream(fs, CompressionLevel.Fastest), new UTF8Encoding(false));
            if (!exists) _w.WriteLine("t_utc_ms,best_bid,best_ask,bid_sizes,ask_sizes");
            _currentFile = file;
        }

        private void CloseFile()
        {
            try { _w?.Dispose(); } catch { }
            _w = null;
            _currentFile = "";
        }

        protected override void OnDispose()
        {
            _timer?.Dispose();
            _timer = null;
            lock (_lock) CloseFile();
        }
    }
}
