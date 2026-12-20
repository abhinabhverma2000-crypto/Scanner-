"""
PRO TESTING PHASE helpers: the "probability" that the THH Pro script shows on its probability candles (C1),
rebuilt from the formulas visible in your script.  IMPORTANT: this is the script's own scoring formula (a weighted vote of
13 indicators + momentum + volume + structure), NOT a measured win rate.  TradingView computes some parts over the whole
chart history, so our number can differ a little from what you see there.

   score n = (upProb-50)/50*0.35 + (momentum-50)/50*0.20 + volume(+-0.20 on a high-volume candle) + break-of-structure(+-0.16)
             + liquidity sweep(+-0.15) + higher-timeframe (1h close vs 1h EMA200, +-0.09) + active trade (+-0.15)
   C1 (first candle, shown as %) = max(15, |n|*50 + 50)      ->  90% needs |n| >= 0.80
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd


MIN_C1 = 70.0   # PRO TESTING PHASE trades only signals whose script-probability (C1) is at least this


def _ema(s, n): return s.ewm(span=n, adjust=False).mean()
def _rma(s, n): return s.ewm(alpha=1.0 / n, adjust=False).mean()


def _rsi(c, n):
    ch = c.diff()
    up = _rma(ch.clip(lower=0).fillna(0), n)
    dn = _rma((-ch.clip(upper=0)).fillna(0), n)
    return pd.Series(np.where(dn == 0, 100.0, np.where(up == 0, 0.0, 100 - 100 / (1 + up / dn.replace(0, np.nan)))), index=c.index)


def _atr(h, l, c, n):
    pc = c.shift(1)
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    tr.iloc[0] = h.iloc[0] - l.iloc[0]
    return _rma(tr, n)


def components(df: pd.DataFrame) -> pd.DataFrame:
    o, h, l, c, v = (df[k].astype(float) for k in ("open", "high", "low", "close", "volume"))
    f = pd.DataFrame(index=df.index)
    f["f1"] = np.where(_rsi(c, 14) > 55, 1, np.where(_rsi(c, 14) < 45, -1, 0))
    ema50, ema200 = _ema(c, 50), _ema(c, 200)
    f["f2"] = np.where(ema50 > ema200, 1, -1)
    macd = _ema(c, 12) - _ema(c, 26)
    sig = _ema(macd, 9)
    hist = macd - sig
    f["f3"] = np.where((macd > sig) & (hist > 0), 1, np.where((macd < sig) & (hist < 0), -1, 0))
    # super trend exactly as the script codes it (its bands only ever tighten)
    atr10 = _atr(h, l, c, 10).values
    hl2 = ((h + l) / 2).values
    cv = c.values
    n = len(cv)
    st_dir = np.ones(n)
    st_prev = 0.0
    up_b = dn_b = None
    prev_dir = 1.0
    for i in range(n):
        u, d = hl2[i] - 3.0 * atr10[i], hl2[i] + 3.0 * atr10[i]
        up_b = u if up_b is None else max(u, up_b)
        dn_b = d if dn_b is None else min(d, dn_b)
        if prev_dir == 1:
            st = dn_b if cv[i] < st_prev else up_b
            dirn = -1.0 if cv[i] < st_prev else 1.0
        else:
            st = up_b if cv[i] > st_prev else dn_b
            dirn = 1.0 if cv[i] > st_prev else -1.0
        st_prev, prev_dir, st_dir[i] = st, dirn, dirn
    f["f4"] = np.where(st_dir == 1, 1, -1)
    sma20 = c.rolling(20).mean()
    f["f5"] = np.where(c > sma20, 1, -1)
    vsma = v.rolling(20).mean()
    f["f6"] = np.where(v > vsma * 1.5, 1, np.where(v < vsma * 0.7, -1, 0))
    day = df["ts"].dt.floor("D")
    hlc3 = (h + l + c) / 3
    vwap = (hlc3 * v).groupby(day).cumsum() / v.groupby(day).cumsum().replace(0, np.nan)
    f["f8"] = np.where(c > vwap, 1, -1)
    mid, sd = sma20, c.rolling(20).std(ddof=0)
    bb_up, bb_lo = mid + 2 * sd, mid - 2 * sd
    near_lo, near_up = (c < mid) & (c > bb_lo), (c > mid) & (c < bb_up)
    f["f9"] = np.where(near_lo & (c > c.shift(1)), 1, np.where(near_up & (c < c.shift(1)), -1, 0))
    ll14, hh14 = l.rolling(14).min(), h.rolling(14).max()
    k_raw = (c - ll14) / (hh14 - ll14).replace(0, np.nan) * 100
    k = k_raw.rolling(3).mean()
    d_ = k.rolling(3).mean()
    f["f10"] = np.where((k > d_) & (k < 80), 1, np.where((k < d_) & (k > 20), -1, 0))
    body = (c - o).abs()
    big = body > body.rolling(20).mean() * 2
    bull_ob = bear_ob = np.nan
    f11 = np.zeros(n)
    for i in range(n):
        if big.iloc[i]:
            if c.iloc[i] > o.iloc[i]:
                bull_ob = l.iloc[i]
            else:
                bear_ob = h.iloc[i]
        if np.isnan(bull_ob) and np.isnan(bear_ob):
            f11[i] = 0
        elif not np.isnan(bull_ob) and c.iloc[i] > bull_ob:
            f11[i] = 1
        elif not np.isnan(bear_ob) and c.iloc[i] < bear_ob:
            f11[i] = -1
    f["f11"] = f11
    hh20p, ll20p = h.rolling(20).max().shift(1), l.rolling(20).min().shift(1)
    bos_bull, bos_bear = c > hh20p, c < ll20p
    f["f13"] = np.where(bos_bull, 2, np.where(bos_bear, -2, 0))
    swh, swl = h.rolling(50).max(), l.rolling(50).min()
    rng = swh - swl
    z1, z2 = swh - rng * 0.618, swh - rng * 0.65
    in_zone = (c >= np.minimum(z1, z2)) & (c <= np.maximum(z1, z2))
    f["f14"] = np.where(in_zone, np.where(c > o, 1, -1), 0)
    x_up = (c > ema200) & (c.shift(1) <= ema200.shift(1))
    x_dn = (c < ema200) & (c.shift(1) >= ema200.shift(1))
    brk_up = x_up | x_up.shift(1, fill_value=False) | x_up.shift(2, fill_value=False)
    brk_dn = x_dn | x_dn.shift(1, fill_value=False) | x_dn.shift(2, fill_value=False)
    f["f15"] = np.where(brk_up, 2, np.where(brk_dn, -2, 0))
    net = f[["f1", "f2", "f3", "f4", "f5", "f6", "f8", "f9", "f10", "f11", "f13", "f14", "f15"]].sum(axis=1)
    up_prob = (((net + 26.0) / 52.0) * 100).round().clip(0, 100)
    roc = (c / c.shift(14) - 1) * 100
    mom = (roc * 5).clip(-100, 100) * 0.6 + (k - 50) * 0.4
    mom100 = ((mom.clip(-100, 100) + 100) / 2).round()
    high_vol = v > vsma * 1.5
    vol_comp = np.where(high_vol, np.where(c > o, 0.20, -0.20), 0.0)
    sw_hi, sw_lo = h.rolling(20).max().shift(1), l.rolling(20).min().shift(1)
    bull_sw, bear_sw = (l < sw_lo) & (c > sw_lo), (h > sw_hi) & (c < sw_hi)
    liq = np.where(bull_sw, 0.15, np.where(bear_sw, -0.15, 0.0))
    bos = np.where(bos_bull, 0.16, np.where(bos_bear, -0.16, 0.0))
    f["base_n"] = (up_prob - 50) / 50 * 0.35 + (mom100 - 50) / 50 * 0.20 + vol_comp + bos + liq
    f["up_prob"], f["mom100"] = up_prob, mom100
    return f


def htf_bull(coin: str) -> Optional[bool]:
    """1h close above / below the 1h EMA200 (the script's HTF check). None = unknown."""
    import hyperliquid as hl
    try:
        d = hl.fetch_candles(coin, "1h", 300)
        c = d["close"].astype(float)
        e = _ema(c, 200)
        return bool(c.iloc[-1] > e.iloc[-1]) if c.iloc[-1] != e.iloc[-1] else None
    except Exception:
        return None


def c1_for_signal(df: pd.DataFrame, i: int, side: str, coin: str, tf: str) -> dict:
    """Probability (C1, %) in the signal's direction for the signal candle i. Needs the 1h trend only if it can matter."""
    f = components(df.iloc[: i + 1].reset_index(drop=True))
    base = float(f["base_n"].iloc[-1])
    d = 1 if side == "LONG" else -1
    n0 = base + 0.15 * d                                    # the fresh signal itself = "active trade" component
    best = abs(n0 + 0.09 * d)
    htf = None
    if best < 0.38:                                         # even with the 1h trend it cannot reach a high score: skip the extra request
        n = n0
    else:
        htf = htf_bull(coin)
        n = n0 + (0.09 if htf else -0.09 if htf is False else 0.0)
    n = 0.0 if abs(n) < 0.03 else max(-1.0, min(1.0, n))
    c1 = max(15.0, abs(n) * 50 + 50)
    agree = (n > 0) == (d > 0) and n != 0
    return {"n": n, "c1": c1 if agree else 0.0, "raw_c1": c1, "up_prob": float(f["up_prob"].iloc[-1]),
            "mom100": float(f["mom100"].iloc[-1]), "htf": htf}
