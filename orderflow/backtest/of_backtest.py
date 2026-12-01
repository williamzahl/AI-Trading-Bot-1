"""Backtest av «Round Number Absorption» på eksport fra ATAS.

Samme regler som orderflow/atas/AbsorptionEngine.cs. Endrer du en regel ett sted, endre den begge steder.

Bruk:
    python of_backtest.py <eksportmappe> MNQ_1m [--cost-pts 0.5] [--out trades_MNQ_1m.csv]

Leser bars_<tag>.csv og levels_<tag>.csv.gz, finner signaler, simulerer handelen
(SL/TP fra close på trigger-baren, SL først hvis begge treffes i samme bar),
og sammenligner med signals_<tag>.csv fra ATAS hvis den finnes.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import os
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal


@dataclass
class Settings:
    level_step: Decimal = Decimal("250")
    touch_beyond: Decimal = Decimal("2")
    touch_short: Decimal = Decimal("3")
    approach_bars: int = 10
    approach_pts: Decimal = Decimal("10")
    vol_avg_bars: int = 20
    vol_mult: Decimal = Decimal("1.5")
    abs_delta_ratio: Decimal = Decimal("0.10")
    zone_pts: Decimal = Decimal("2")
    zone_share: Decimal = Decimal("0.25")
    trigger_bars: int = 5
    trig_delta_ratio: Decimal = Decimal("0.10")
    cancel_pts: Decimal = Decimal("2")
    sl_buffer_pts: Decimal = Decimal("2")
    sl_min_pts: Decimal = Decimal("8")
    sl_max_pts: Decimal = Decimal("40")
    rr: Decimal = Decimal("2")
    cooldown_bars: int = 10
    session_start_utc: int = 13
    session_end_utc: int = 20
    max_hold_bars: int = 240


@dataclass
class Bar:
    time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    delta: Decimal
    top_ask: Decimal = Decimal(0)
    bottom_bid: Decimal = Decimal(0)


def ratio(d: Decimal, v: Decimal) -> Decimal:
    return d / v if v > 0 else Decimal(0)


def round_level(p: Decimal, step: Decimal) -> Decimal:
    return (p / step).quantize(Decimal(1), rounding=ROUND_HALF_UP) * step


def find_signals(bars: list[Bar], s: Settings) -> list[dict]:
    sigs: list[dict] = []
    sell = buy = None  # dict(bar, level, extreme)
    cooldown_until = -1

    def in_session(t: datetime) -> bool:
        return s.session_start_utc <= t.hour < s.session_end_utc

    def make(side: str, st: dict, i: int) -> dict:
        b, a = bars[i], bars[st["bar"]]
        entry = b.close
        sl_pts = (st["extreme"] + s.sl_buffer_pts - entry) if side == "sell" else (entry - (st["extreme"] - s.sl_buffer_pts))
        sl_pts = min(max(sl_pts, s.sl_min_pts), s.sl_max_pts)
        tp_pts = sl_pts * s.rr
        d = Decimal(-1) if side == "sell" else Decimal(1)
        zone = ((a.top_ask if side == "sell" else a.bottom_bid) / a.volume) if a.volume > 0 else Decimal(0)
        return dict(bar=i, abs_bar=st["bar"], time=b.time, abs_time=a.time, side=side, level=st["level"],
                    entry=entry, sl=entry - d * sl_pts, tp=entry + d * tp_pts, sl_pts=sl_pts, tp_pts=tp_pts,
                    abs_vol=a.volume, abs_delta=a.delta, zone_share=round(zone, 4),
                    trig_vol=b.volume, trig_delta=b.delta)

    for i, b in enumerate(bars):
        sig = None
        if sell is not None:
            sell["extreme"] = max(sell["extreme"], b.high)
            if b.high > sell["level"] + s.cancel_pts or i - sell["bar"] > s.trigger_bars:
                sell = None
            elif (i > cooldown_until and in_session(b.time)
                  and ratio(b.delta, b.volume) <= -s.trig_delta_ratio
                  and b.close < bars[sell["bar"]].close):
                sig, sell = make("sell", sell, i), None
        if sig is None and buy is not None:
            buy["extreme"] = min(buy["extreme"], b.low)
            if b.low < buy["level"] - s.cancel_pts or i - buy["bar"] > s.trigger_bars:
                buy = None
            elif (i > cooldown_until and in_session(b.time)
                  and ratio(b.delta, b.volume) >= s.trig_delta_ratio
                  and b.close > bars[buy["bar"]].close):
                sig, buy = make("buy", buy, i), None
        if sig is not None:
            sigs.append(sig)
            cooldown_until = i + s.cooldown_bars
            sell = buy = None
            continue

        if i < max(s.vol_avg_bars, s.approach_bars) or not in_session(b.time) or b.volume <= 0:
            continue
        avg = sum(x.volume for x in bars[i - s.vol_avg_bars:i]) / s.vol_avg_bars
        if b.volume < s.vol_mult * avg:
            continue
        prev = bars[i - s.approach_bars:i]
        lowest_low = min(x.low for x in prev)
        highest_high = max(x.high for x in prev)
        r = ratio(b.delta, b.volume)

        lvl = round_level(b.high, s.level_step)
        if (lvl - s.touch_short <= b.high <= lvl + s.touch_beyond and lowest_low <= lvl - s.approach_pts
                and r >= s.abs_delta_ratio and b.top_ask >= s.zone_share * b.volume):
            sell = dict(bar=i, level=lvl, extreme=b.high)

        lvl = round_level(b.low, s.level_step)
        if (lvl - s.touch_beyond <= b.low <= lvl + s.touch_short and highest_high >= lvl + s.approach_pts
                and r <= -s.abs_delta_ratio and b.bottom_bid >= s.zone_share * b.volume):
            buy = dict(bar=i, level=lvl, extreme=b.low)
    return sigs


def simulate(bars: list[Bar], sigs: list[dict], s: Settings, cost_pts: Decimal) -> list[dict]:
    """SL/TP på pris. SL først hvis begge treffes i samme bar (konservativt). cost_pts trekkes per handel."""
    out = []
    for g in sigs:
        res, exit_px, exit_t = None, None, None
        last = min(len(bars) - 1, g["bar"] + s.max_hold_bars)
        for j in range(g["bar"] + 1, last + 1):
            b = bars[j]
            if g["side"] == "sell":
                hit_sl, hit_tp = b.high >= g["sl"], b.low <= g["tp"]
            else:
                hit_sl, hit_tp = b.low <= g["sl"], b.high >= g["tp"]
            if hit_sl:
                res, exit_px, exit_t = "sl", g["sl"], b.time
                break
            if hit_tp:
                res, exit_px, exit_t = "tp", g["tp"], b.time
                break
        if res is None:
            res, exit_px, exit_t = "time", bars[last].close, bars[last].time
        d = Decimal(-1) if g["side"] == "sell" else Decimal(1)
        pts = d * (exit_px - g["entry"]) - cost_pts
        out.append({**g, "exit_time": exit_t, "exit": exit_px, "result": res, "pts": pts,
                    "r": round(pts / g["sl_pts"], 4)})
    return out


def load(folder: str, tag: str, s: Settings) -> list[Bar]:
    bars: list[Bar] = []
    idx: dict[str, int] = {}
    with open(os.path.join(folder, f"bars_{tag}.csv"), newline="") as f:
        for row in csv.DictReader(f):
            idx[row["time"]] = len(bars)
            bars.append(Bar(datetime.strptime(row["time"], "%Y-%m-%d %H:%M:%S"),
                            *(Decimal(row[k]) for k in ("open", "high", "low", "close", "volume", "delta"))))
    lv = os.path.join(folder, f"levels_{tag}.csv.gz")
    if os.path.exists(lv):
        with gzip.open(lv, "rt", newline="") as f:
            for row in csv.DictReader(f):
                k = idx.get(row["time"])
                if k is None:
                    continue
                b, p = bars[k], Decimal(row["price"])
                if p >= b.high - s.zone_pts:
                    b.top_ask += Decimal(row["ask"])
                if p <= b.low + s.zone_pts:
                    b.bottom_bid += Decimal(row["bid"])
    return bars


def compare(folder: str, tag: str, sigs: list[dict]) -> None:
    p = os.path.join(folder, f"signals_{tag}.csv")
    if not os.path.exists(p):
        return
    with open(p, newline="") as f:
        atas = {(r["time"], r["side"]) for r in csv.DictReader(f)}
    mine = {(g["time"].strftime("%Y-%m-%d %H:%M:%S"), g["side"]) for g in sigs}
    both = atas & mine
    print(f"ATAS-signaler: {len(atas)}, Python: {len(mine)}, like: {len(both)}")
    for x in sorted(atas - mine)[:10]:
        print("  bare ATAS:", x)
    for x in sorted(mine - atas)[:10]:
        print("  bare Python:", x)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("tag")
    ap.add_argument("--cost-pts", default="0.5", help="kost per handel i poeng (MNQ tick = 0.25)")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    s = Settings()
    bars = load(a.folder, a.tag, s)
    sigs = find_signals(bars, s)
    compare(a.folder, a.tag, sigs)
    trades = simulate(bars, sigs, s, Decimal(a.cost_pts))
    n = len(trades)
    tot = sum(t["r"] for t in trades)
    wins = sum(1 for t in trades if t["r"] > 0)
    print(f"Barer: {len(bars)}  Handler: {n}  Treff: {wins / n:.0%}  Sum: {tot:.1f}R  Snitt: {tot / n:.3f}R" if n
          else f"Barer: {len(bars)}  Ingen handler")
    out = a.out or os.path.join(a.folder, f"trades_{a.tag}.csv")
    cols = ["time", "side", "level", "abs_time", "entry", "sl", "tp", "sl_pts", "tp_pts", "abs_vol", "abs_delta",
            "zone_share", "trig_vol", "trig_delta", "exit_time", "exit", "result", "pts", "r"]
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for t in trades:
            w.writerow([t[c].strftime("%Y-%m-%d %H:%M:%S") if isinstance(t[c], datetime) else t[c] for c in cols])
    print("Skrev", out)


if __name__ == "__main__":
    main()
