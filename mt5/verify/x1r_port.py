"""Streaming Python port of SMT-X1R.pine (engine + X1R trade engine).
Written to mirror the MQL5 EA structure bar by bar."""
import sys, math
import numpy as np, pandas as pd
from zoneinfo import ZoneInfo

NAN = float('nan')
P = 3; MAJOR = 24; MIN_SWING_ATR = 1.0; TOL = 1; MAXDIST = 100
MIN_STRENGTH = 60.0; MIN_TICKS = 2; MIN_SWEEP_ATR = 0.05
RANGE_BARS = 144; RANGE_EDGE = 40.0; MAGNET_ATR = 0.5
TREND_LB = 12; PULLBACK_ATR = 1.0; SLOW = 200; GAP_MIN = 15
BLOCK = (16 * 60 + 55, 18 * 60 + 15)
RR = 2.5; MIN_SL_PCT = 0.25; BUF_ATR = 0.25; MAX_LOSSES = 3; MAX_HOLD = 1440; SPREAD = 1.0
NY = ZoneInfo('America/New_York')
PIVOT_RIGHT_GE = True


def ema_pine(x, n):
    out = np.full(len(x), NAN)
    if len(x) < n: return out
    a = 2.0 / (n + 1); v = x[:n].mean(); out[n - 1] = v
    for i in range(n, len(x)):
        v = a * x[i] + (1 - a) * v; out[i] = v
    return out


def atr_pine(h, l, c, n=14):
    pc = np.r_[NAN, c[:-1]]
    tr = np.where(np.isnan(pc), h - l, np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc))))
    out = np.full(len(h), NAN); v = tr[:n].mean(); out[n - 1] = v
    for i in range(n, len(h)):
        v = (v * (n - 1) + tr[i]) / n; out[i] = v
    return out


def rmax(x, n): return pd.Series(x).rolling(n).max().values
def rmin(x, n): return pd.Series(x).rolling(n).min().values


def features(df):
    """Per-symbol bundle on the symbol's own 1M series (Pine f_sourceBundle)."""
    t = df.time.values.astype(np.int64); h = df.high.values; l = df.low.values; c = df.close.values
    n = len(t)
    ph = np.full(n, NAN); pl = np.full(n, NAN)
    for i in range(2 * P, n):
        k = i - P
        if h[k] > h[k - P:k].max() and (h[k] >= h[k + 1:i + 1].max() if PIVOT_RIGHT_GE else h[k] > h[k + 1:i + 1].max()):
            ph[i] = h[k]
        if l[k] < l[k - P:k].min() and (l[k] <= l[k + 1:i + 1].min() if PIVOT_RIGHT_GE else l[k] < l[k + 1:i + 1].min()):
            pl[i] = l[k]
    es = ema_pine(c, SLOW)
    tdir = np.where(np.isnan(es), 0, np.where(c > es, 1, np.where(c < es, -1, 0)))
    a14 = atr_pine(h, l, c)
    mL = rmin(l, P + MAJOR + 1); mH = rmax(h, P + MAJOR + 1)
    preL = np.r_[np.full(P + 1, NAN), rmin(l, TREND_LB)[:-(P + 1)]]
    preH = np.r_[np.full(P + 1, NAN), rmax(h, TREND_LB)[:-(P + 1)]]
    rT = rmax(h, RANGE_BARS); rB = rmin(l, RANGE_BARS)
    for i in range(n):
        lowWT = tdir[i] == 1; highWT = tdir[i] == -1
        if not math.isnan(pl[i]):
            if lowWT:
                if PULLBACK_ATR > 0 and (math.isnan(preH[i]) or math.isnan(a14[i]) or preH[i] - pl[i] < PULLBACK_ATR * a14[i]):
                    pl[i] = NAN
            elif pl[i] > mL[i]:
                pl[i] = NAN
        if not math.isnan(ph[i]):
            if highWT:
                if PULLBACK_ATR > 0 and (math.isnan(preL[i]) or math.isnan(a14[i]) or ph[i] - preL[i] < PULLBACK_ATR * a14[i]):
                    ph[i] = NAN
            elif ph[i] < mH[i]:
                ph[i] = NAN
        rs = rT[i] - rB[i]
        if not math.isnan(rs) and rs > 0:
            e = 1.0 - RANGE_EDGE / 100.0
            if not highWT and not math.isnan(ph[i]) and (ph[i] - rB[i]) / rs < e: ph[i] = NAN
            if not lowWT and not math.isnan(pl[i]) and (rT[i] - pl[i]) / rs < e: pl[i] = NAN
    # magnets
    nyt = pd.to_datetime(t, unit='s', utc=True).tz_convert(NY)
    nymin = (nyt.hour * 60 + nyt.minute).values
    A1 = np.full(n, NAN); A2 = np.full(n, NAN); B1 = np.full(n, NAN); B2 = np.full(n, NAN)
    sid = -1
    sH = sL = dH = dL = pdH = pdL = aH = aL = lH = lL = yH = yL = NAN
    isn = math.isnan
    for i in range(n):
        m = nymin[i]
        sn = 0 if (m >= 18 * 60 or m < 2 * 60) else (1 if m < 8 * 60 + 30 else 2)
        if sn != sid:
            if sid == 0: aH, aL = sH, sL
            elif sid == 1: lH, lL = sH, sL
            elif sid == 2: yH, yL = sH, sL
            if sn == 0:
                pdH, pdL = dH, dL; dH = dL = NAN
            sid = sn; sH = sL = NAN
        hi, lo = h[i], l[i]
        if not isn(pdH) and hi > pdH: pdH = NAN
        if not isn(pdL) and lo < pdL: pdL = NAN
        if not isn(aH) and hi > aH: aH = NAN
        if not isn(aL) and lo < aL: aL = NAN
        if not isn(lH) and hi > lH: lH = NAN
        if not isn(lL) and lo < lL: lL = NAN
        if not isn(yH) and hi > yH: yH = NAN
        if not isn(yL) and lo < yL: yL = NAN
        ab = sorted({x for x in (pdH, aH, lH, yH, sH, dH) if not isn(x) and x > hi})
        be = sorted({x for x in (pdL, aL, lL, yL, sL, dL) if not isn(x) and x < lo}, reverse=True)
        if ab: A1[i] = ab[0]
        if len(ab) > 1: A2[i] = ab[1]
        if be: B1[i] = be[0]
        if len(be) > 1: B2[i] = be[1]
        sH = hi if isn(sH) else max(sH, hi); sL = lo if isn(sL) else min(sL, lo)
        dH = hi if isn(dH) else max(dH, hi); dL = lo if isn(dL) else min(dL, lo)
    return pd.DataFrame(dict(time=t, h=h, l=l, c=c, ph=ph, pl=pl, atr=a14, tdir=tdir,
                             A1=A1, A2=A2, B1=B1, B2=B2)).set_index('time')


def nymin_of(ts):
    d = pd.Timestamp(ts, unit='s', tz='UTC').tz_convert(NY)
    return d.hour * 60 + d.minute


def in_block(ts):
    m = nymin_of(ts); s, e = BLOCK
    return (s <= m < e) if s <= e else (m >= s or m < e)


class Engine:
    CAP = MAXDIST + 2 * TOL + P + 3
    QCAP = min(32, TOL + P + 2)

    def __init__(self):
        self.lastClose = None; self.lastBreak = None
        self.q = {k: [] for k in ('NH', 'SH', 'NL', 'SL')}
        self.last = {k: None for k in self.q}
        self.refs = {True: [], False: []}
        self.nc = []; self.sc = []  # candles (t, tc, h, l)

    @staticmethod
    def ext_after(cs, after, high):
        bt = None; bp = None
        for (t, tc, h, l) in cs:
            if t > after:
                p = h if high else l
                if bp is None or (p > bp if high else p < bp): bp = p; bt = t
        return bt, bp

    @staticmethod
    def cprice(cs, at, high):
        for (t, tc, h, l) in reversed(cs):
            if t == at: return h if high else l
            if t < at: return None
        return None

    @staticmethod
    def seg_clear(cs, st, sp, et, ep, high):
        if not (et > st and cs): return False
        if cs[0][0] > st or cs[-1][0] < et: return False
        sf = ef = False
        for (t, tc, h, l) in cs:
            if t > et: break
            if t == st: sf = (h == sp) if high else (l == sp)
            if t == et: ef = (h == ep) if high else (l == ep)
            if st < t < et:
                if tc > et: return False
                fo = (t - st) / (et - st); fc = (tc - st) / (et - st)
                a = sp + (ep - sp) * fo; b = sp + (ep - sp) * fc
                if high and h >= min(a, b): return False
                if not high and l <= max(a, b): return False
        return sf and ef

    def match(self, nq, sq, now):
        tol = TOL * 60; age = (TOL + P + 1) * 60
        while True:
            if nq and sq:
                if abs(nq[0][0] - sq[0][0]) <= tol:
                    return nq.pop(0), sq.pop(0)
                elif nq[0][0] < sq[0][0]: nq.pop(0)
                else: sq.pop(0)
            else:
                rem = False
                if nq and now > nq[0][0] + age: nq.pop(0); rem = True
                if sq and now > sq[0][0] + age: sq.pop(0); rem = True
                if not rem: return None

    def evaluate(self, high, t, tc, nE_now, sE_now, nATR, sATR, nTick, sTick, m1, m2):
        refs = self.refs[high]
        found = None; best = None
        i = 0
        while i < len(refs):
            r = refs[i]; r['div'] = False; remove = False
            if t - max(r['nt'], r['st']) > MAXDIST * 60:
                remove = True
            else:
                cand = False; nasSw = False; sw = None
                if r['act'] == tc:
                    if r['nT'] and r['sT']: remove = True
                    elif r['nT'] or r['sT']:
                        nasSw = r['nT']
                        sw, _ = self.ext_after(self.nc if nasSw else self.sc, r['nt'] if nasSw else r['st'], high)
                        cand = sw is not None
                else:
                    nNow = (nE_now > r['np']) if high else (nE_now < r['np'])
                    sNow = (sE_now > r['sp']) if high else (sE_now < r['sp'])
                    r['nT'] = r['nT'] or nNow; r['sT'] = r['sT'] or sNow
                    if r['nT'] and r['sT']: remove = True
                    elif nNow or sNow:
                        nasSw = nNow; sw = t; cand = True
                if cand:
                    r['div'] = True
                    nEnd = self.cprice(self.nc, sw, high); sEnd = self.cprice(self.sc, sw, high)
                    known = nEnd is not None and sEnd is not None
                    ok = known
                    if ok:
                        sRef, sEnd_ = (r['np'], nEnd) if nasSw else (r['sp'], sEnd)
                        hRef, hEnd = (r['sp'], sEnd) if nasSw else (r['np'], nEnd)
                        sD = sEnd_ - sRef if high else sRef - sEnd_
                        hD = hRef - hEnd if high else hEnd - hRef
                        seg = self.seg_clear(self.nc, r['nt'], r['np'], sw, nEnd, high) and \
                            self.seg_clear(self.sc, r['st'], r['sp'], sw, sEnd, high)
                        swA = nATR if nasSw else sATR; hA = sATR if nasSw else nATR; tick = nTick if nasSw else sTick
                        strength = min(100.0, 50.0 * (sD / swA + hD / hA)) if swA > 0 and hA > 0 else NAN
                        tickP = sD / tick >= MIN_TICKS and (MIN_SWEEP_ATR <= 0 or (swA > 0 and sD >= MIN_SWEEP_ATR * swA))
                        strP = strength >= MIN_STRENGTH
                        swingP = True
                        if MIN_SWING_ATR > 0:
                            _, away = self.ext_after(self.nc if nasSw else self.sc, r['nt'] if nasSw else r['st'], not high)
                            awayD = None if away is None else (sRef - away if high else away - sRef)
                            swingP = awayD is not None and swA > 0 and awayD >= MIN_SWING_ATR * swA
                        magP = True
                        if MAGNET_ATR > 0 and nATR > 0:
                            bar = max(nEnd, r['np']) if high else min(nEnd, r['np'])
                            eps = 0.1 * nATR; mag = NAN
                            if not math.isnan(m1) and (m1 > bar + eps if high else m1 < bar - eps): mag = m1
                            elif not math.isnan(m2) and (m2 > bar + eps if high else m2 < bar - eps): mag = m2
                            if not math.isnan(mag): magP = abs(mag - bar) >= MAGNET_ATR * nATR
                        ok = seg and tickP and strP and swingP and magP
                        if ok:
                            rank = r['np']
                            if found is None or (rank > best if high else rank < best):
                                found = dict(r=dict(r), sw=sw, nEnd=nEnd, sEnd=sEnd, nasSw=nasSw, strength=strength); best = rank
            if remove: refs.pop(i)
            else: i += 1
        if found:
            self.refs[high] = [r for r in refs if not r['div']]
        return found

    def step(self, t, N, S):
        """Process one aligned closed 1M candle. N/S: feature rows. Returns list of signals."""
        tc = t + 60
        if self.lastClose is not None and t - self.lastClose >= GAP_MIN * 60:
            self.lastBreak = t
            self.refs = {True: [], False: []}
            for k in self.q: self.q[k] = []
            self.nc = []; self.sc = []
        self.lastClose = tc
        self.nc.append((t, tc, N.h, N.l)); self.sc.append((t, tc, S.h, S.l))
        if len(self.nc) > self.CAP: self.nc.pop(0)
        if len(self.sc) > self.CAP: self.sc.pop(0)
        pt = t - P * 60
        for key, v in (('NH', N.ph), ('SH', S.ph), ('NL', N.pl), ('SL', S.pl)):
            if not math.isnan(v) and self.last[key] != pt and (self.lastBreak is None or pt >= self.lastBreak):
                self.last[key] = pt
                qq = self.q[key]; qq.append((pt, v))
                while len(qq) > self.QCAP: qq.pop(0)
        out = []
        for high in (True, False):
            nq, sq = (self.q['NH'], self.q['SH']) if high else (self.q['NL'], self.q['SL'])
            m = self.match(nq, sq, t)
            if m:
                (nt, npv), (st, spv) = m
                _, ne = self.ext_after(self.nc, nt, high); _, se = self.ext_after(self.sc, st, high)
                nT = ne is not None and (ne > npv if high else ne < npv)
                sT = se is not None and (se > spv if high else se < spv)
                if not (nT and sT):
                    rr = self.refs[high]
                    rr.append(dict(nt=nt, np=npv, st=st, sp=spv, act=tc, nT=nT, sT=sT, div=False))
                    while len(rr) > 32: rr.pop(0)
            f = self.evaluate(high, t, tc, N.h if high else N.l, S.h if high else S.l, N.atr, S.atr, 0.1, 0.1,
                              N.A1 if high else N.B1, N.A2 if high else N.B2)
            if f:
                trend = N.tdir
                bull = not high
                if (trend == 1 and bull) or (trend == -1 and not bull):
                    if not in_block(t):
                        lvl = max(f['r']['np'], f['nEnd']) if high else min(f['r']['np'], f['nEnd'])
                        out.append(dict(bull=bull, t=t, entry_t=tc, price=N.c, level=lvl, atr=N.atr,
                                        strength=f['strength'], nasSw=f['nasSw']))
        return out


def daykey(ts): return math.floor((ts - 22 * 3600) / 86400)


def run(nas, spx, start_t):
    FN = features(nas); FS = features(spx)
    common = FN.index.intersection(FS.index)
    E = Engine(); trades = []; sigs_all = []
    tr = None; lossKey = None; lossCnt = 0
    for t in common:
        if t < start_t: continue
        N = FN.loc[t]; S = FS.loc[t]
        sigs = E.step(int(t), N, S)
        sigs_all += sigs
        # manage open trade with NAS bar t
        if tr and t >= tr['entry_t']:
            h, l, c = N.h, N.l, N.c; xR = None
            if t >= tr['entry_t'] + MAX_HOLD * 60:
                xR = ((c - tr['entry']) if tr['bull'] else (tr['entry'] - (c + SPREAD))) / tr['risk']; why = 'time'
            elif tr['bull']:
                if l <= tr['sl']: xR = -1.0; why = 'SL'
                elif h >= tr['tp']: xR = RR; why = 'TP'
            else:
                if h + SPREAD >= tr['sl']: xR = -1.0; why = 'SL'
                elif l + SPREAD <= tr['tp']: xR = RR; why = 'TP'
            if xR is not None:
                tr.update(R=xR, res=why, exit_t=int(t)); trades.append(tr)
                if xR < 0:
                    if tr['dk'] == lossKey: lossCnt += 1
                    else: lossKey = tr['dk']; lossCnt = 1
                tr = None
        for s in sigs:
            dk = daykey(s['entry_t'])
            if tr: continue
            if MAX_LOSSES > 0 and dk == lossKey and lossCnt >= MAX_LOSSES: continue
            b = s['bull']; e = s['price'] + SPREAD if b else s['price']
            stop = s['level'] - BUF_ATR * s['atr'] if b else s['level'] + BUF_ATR * s['atr']
            risk = max(e - stop if b else stop - e, s['price'] * MIN_SL_PCT / 100)
            tr = dict(bull=b, entry_t=s['entry_t'], entry=e, risk=risk, sl=e - risk if b else e + risk,
                      tp=e + RR * risk if b else e - RR * risk, dk=dk, strength=s['strength'])
    return trades, sigs_all


if __name__ == '__main__':
    nas = pd.read_pickle('NAS100.pkl'); spx = pd.read_pickle('US500.pkl')
    nbars = int(sys.argv[1]) if len(sys.argv) > 1 else 20000
    start = nas.time.values[-nbars]
    trades, sigs = run(nas, spx, start)
    df = pd.DataFrame(trades)
    osl = ZoneInfo('Europe/Oslo')
    df['entry_oslo'] = pd.to_datetime(df.entry_t, unit='s', utc=True).dt.tz_convert(osl).dt.strftime('%d.%m %H:%M')
    df['exit_oslo'] = pd.to_datetime(df.exit_t, unit='s', utc=True).dt.tz_convert(osl).dt.strftime('%d.%m %H:%M')
    df.to_csv('py_trades.csv', index=False)
    print(len(df), 'trades from', pd.Timestamp(start, unit='s'))
