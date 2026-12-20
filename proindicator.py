"""
PRO INDICATOR signal (own implementation of the rules you described from your TradingView script, from standard
public indicators - no part of that script's code or licence check is used here).

BUY  when all three turn bullish together (and were not all bullish on the bar before):
        RSI(4) > its 13-EMA   AND   MACD(5,12,6) line > signal line   AND   close > UT-Bot trailing stop (ATR7, key 1.0)
SELL is the mirror image. Signals are read on CLOSED candles only.
Levels (Beginner mode, ATR(14) multiples from the signal candle close):
        SL = 1.0 ATR ; TP1..TP6 = 0.61, 1.12, 1.96, 2.75, 3.80, 5.00 ATR
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd

TP_MULTS = [0.61, 1.12, 1.96, 2.75, 3.80, 5.00]
SL_MULT = 1.0
MAX_AGE = {"3m": 6, "5m": 6, "15m": 2, "30m": 1, "1h": 1, "2h": 1, "4h": 1, "1d": 1}   # how many bars old a signal may be


def _ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def _rma(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(alpha=1.0 / n, adjust=False).mean()


def _atr(h: pd.Series, l: pd.Series, c: pd.Series, n: int) -> pd.Series:
    pc = c.shift(1)
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    tr.iloc[0] = h.iloc[0] - l.iloc[0]
    return _rma(tr, n)


def compute(df: pd.DataFrame) -> pd.DataFrame:
    c, h, l = df["close"], df["high"], df["low"]
    ch = c.diff()
    xu = _rma(ch.clip(lower=0).fillna(0), 4)
    xd = _rma((-ch.clip(upper=0)).fillna(0), 4)
    rsi = pd.Series(np.where(xd == 0, 100.0, np.where(xu == 0, 0.0, 100 - 100 / (1 + xu / xd.replace(0, np.nan)))), index=df.index)
    rsi_ma = _ema(rsi, 13)
    macd = _ema(c, 5) - _ema(c, 12)
    macd_sig = _ema(macd, 6)
    atr7 = _atr(h, l, c, 7).values
    cv = c.values
    ts = np.zeros(len(cv))
    prev = 0.0
    for i in range(len(cv)):                       # UT-Bot trailing stop (key 1.0)
        a = atr7[i]
        prev = max(prev, cv[i] - a) if cv[i] > prev else min(prev, cv[i] + a)
        ts[i] = prev
    out = pd.DataFrame({"close": cv, "rsi": rsi, "rsi_ma": rsi_ma, "macd": macd, "sig": macd_sig, "ts": ts,
                        "atr14": _atr(h, l, c, 14)})
    out["bull"] = (out.rsi > out.rsi_ma) & (out.macd > out.sig) & (out.close > out.ts)
    out["bear"] = (out.rsi < out.rsi_ma) & (out.macd < out.sig) & (out.close < out.ts)
    out["buy"] = out.bull & ~out.bull.shift(1, fill_value=False)
    out["sell"] = out.bear & ~out.bear.shift(1, fill_value=False)
    return out


E2_MULT = 0.485          # Beginner mode entry-2 distance (not needed for signals, kept for the lock simulation)
COOLDOWN_BARS = 2        # script default: bars to wait after a trade closes


def main_engine_fires(ind: pd.DataFrame, df: pd.DataFrame) -> np.ndarray:
    """Which raw signals the script's MAIN engine (the Entry1/Entry2/SL/TP lines on the right of the chart) accepts.

    The same triple confluence also draws the separate 'TC-' lines every time, but the main engine ignores a new signal while its
    previous trade is still running (trade lock) and for 2 bars after a trade closes.  When the main engine takes the same signal,
    both line sets sit on exactly the same prices ('TC lines = TP/SL lines'); when it is still busy with an older trade they differ.
    This is a line-by-line copy of the script's level / hit / exit logic (Beginner mode, Balanced TSL, all edge filters off).
    """
    n = len(ind)
    hi, lo = df["high"].astype(float).values, df["low"].astype(float).values
    cl = ind.close.values
    atr = ind.atr14.values
    buy, sell = ind.buy.values, ind.sell.values
    fired = np.zeros(n, dtype=bool)
    locked = False; trc = False; lsig = 0; trc_bar = None
    f = {}
    for i in range(n):
        allow = ((not locked) or trc) and (trc_bar is None or i - trc_bar >= COOLDOWN_BARS)
        fb = bool(buy[i]) and allow and (lsig != 1 or trc) and atr[i] > 0
        fs = (not fb) and bool(sell[i]) and allow and (lsig != -1 or trc) and atr[i] > 0
        if fb or fs:
            d = 1 if fb else -1
            lsig = d; fired[i] = True
            trc, locked = False, True
            a, px = float(atr[i]), float(cl[i])
            f = dict(d=d, e1=px, sl=px - d * SL_MULT * a, t=[px + d * m * a for m in TP_MULTS],
                     th=[False] * 6, slh=False, tc56=False, dsl=px - d * SL_MULT * a)
        if lsig == 0 or not f:
            continue
        d = f["d"]; H, L = (hi[i], lo[i])
        fav = (lambda lvl: H >= lvl) if d == 1 else (lambda lvl: L <= lvl)       # price reached a target
        adv = (lambda lvl: L <= lvl) if d == 1 else (lambda lvl: H >= lvl)       # price reached a stop-type level

        def close_trade():
            nonlocal trc, locked, trc_bar
            f["slh"] = True; trc = True; trc_bar = i; locked = False
        if not trc:
            th, t = f["th"], f["t"]
            for k in range(4):
                if not th[k] and fav(t[k]):
                    th[k] = True
                    if k == 2: f["dsl"] = f["e1"]
                    if k == 3: f["dsl"] = (t[0] + t[1]) / 2
            if th[3] and f["tc56"] and not f["slh"] and not trc and adv(f["e1"]):
                close_trade()
            if th[3] and not f["tc56"] and not f["slh"] and not trc and adv(f["dsl"]):
                close_trade()
            if th[2] and not th[3] and not f["slh"] and adv(f["dsl"]):
                close_trade()
            if not th[2] and not f["slh"] and adv(f["sl"]):
                close_trade()
        if (not trc) and th_ok(f) and not f["tc56"]:
            f["tc56"] = True
        if (not trc) and f["tc56"]:
            th, t = f["th"], f["t"]
            if not th[4] and fav(t[4]):
                th[4] = True; f["dsl"] = (t[1] + t[2]) / 2
            if not th[5] and fav(t[5]):
                th[5] = True; trc = True; trc_bar = i; locked = False
            if th[4] and not th[5] and not f["slh"] and not trc and adv(f["dsl"]):
                close_trade()
    return fired


def th_ok(f) -> bool:
    return bool(f["th"][3])


def latest_signal(df: pd.DataFrame, tf: str, matched: bool = False) -> Optional[dict]:
    """The newest signal within MAX_AGE bars of the last closed candle (or None)."""
    if len(df) < 60:
        return None
    ind = compute(df)
    n = len(ind)
    fired = main_engine_fires(ind, df) if matched else None
    for age in range(0, MAX_AGE.get(tf, 1) + 1):
        i = n - 1 - age
        if i < 30:
            break
        if matched and not fired[i]:
            continue
        if ind.buy.iloc[i] or ind.sell.iloc[i]:
            side = "LONG" if ind.buy.iloc[i] else "SHORT"
            d = 1 if side == "LONG" else -1
            px, atr = float(ind.close.iloc[i]), float(ind.atr14.iloc[i])
            if not atr > 0:
                return None
            return {"i": i, "rsi4": float(ind.rsi.iloc[i]), "side": side, "tf": tf, "age": age, "bar_ts": int(df["ts"].iloc[i].value // 1_000_000),
                    "close": px, "atr": atr, "sl": px - d * SL_MULT * atr,
                    "tps": [px + d * m * atr for m in TP_MULTS]}
    return None
