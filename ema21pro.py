"""
EMA21 PRO signal (own implementation of the rules you described from your second TradingView script; none of its code is used).

LONG setup  : close crosses ABOVE the EMA21 (breakout candle; its LOW becomes the stop).
              Within the next 3 candles the price must (a) retest the EMA: low <= EMA21 but close > EMA21, and
              (b) print a counter candle (a red candle).  After both happened, the next GREEN candle (strictly after the
              counter candle) is the entry, at its close.
              The setup dies if a candle closes below the EMA21, or if after 3 candles retest + counter candle are not both there.
SHORT setup : the mirror image (cross below, stop = breakout candle high, retest from below, green counter candle, then a red candle).
Levels      : risk R = entry - stop;  TP1..TP4 = entry +/- 1R, 2R, 3R, 4R.
Signals are read on CLOSED candles only.
"""
from __future__ import annotations

from typing import Optional

import pandas as pd

MAX_AGE = {"5m": 6, "15m": 2, "30m": 1, "1h": 1, "2h": 1, "4h": 1, "1d": 1}


def entries(df: pd.DataFrame) -> list[dict]:
    o, h, l, c = (df[k].values for k in ("open", "high", "low", "close"))
    ema = df["close"].ewm(span=21, adjust=False).mean().values
    ch = df["close"].diff()
    up = ch.clip(lower=0).fillna(0).ewm(alpha=1 / 4, adjust=False).mean()
    dn = (-ch.clip(upper=0)).fillna(0).ewm(alpha=1 / 4, adjust=False).mean()
    rsi4 = (100 - 100 / (1 + up / dn.replace(0, float("nan")))).fillna(100.0).where(up > 0, 0.0).values   # RSI(4), as in the script's RSI panel
    n = len(c)
    out = []
    setup, brk_bar, brk_stop = 0, None, None
    retest = counter = False
    counter_bar = None
    for i in range(1, n):
        cross_up = c[i] > ema[i] and c[i - 1] <= ema[i - 1]
        cross_dn = c[i] < ema[i] and c[i - 1] >= ema[i - 1]
        if cross_up:
            setup, brk_bar, brk_stop, retest, counter, counter_bar = 1, i, l[i], False, False, None
        elif cross_dn:
            setup, brk_bar, brk_stop, retest, counter, counter_bar = -1, i, h[i], False, False, None
        long_e = short_e = False
        if setup != 0 and brk_bar is not None and i > brk_bar:
            after = i - brk_bar
            invalid = (setup == 1 and c[i] < ema[i]) or (setup == -1 and c[i] > ema[i])
            if invalid:
                setup, brk_bar, brk_stop, retest, counter, counter_bar = 0, None, None, False, False, None
            else:
                green, red = c[i] > o[i], c[i] < o[i]
                if after <= 3:
                    if setup == 1 and l[i] <= ema[i] and c[i] > ema[i]:
                        retest = True
                    if setup == -1 and h[i] >= ema[i] and c[i] < ema[i]:
                        retest = True
                    if setup == 1 and red:
                        counter, counter_bar = True, i
                    if setup == -1 and green:
                        counter, counter_bar = True, i
                if retest and counter and counter_bar is not None and i > counter_bar:
                    if setup == 1 and green:
                        long_e = True
                    if setup == -1 and red:
                        short_e = True
                if after >= 3 and (not retest or not counter):
                    setup, brk_bar, brk_stop, retest, counter, counter_bar = 0, None, None, False, False, None
        if (long_e or short_e) and brk_stop is not None:
            d = 1 if long_e else -1
            risk = (c[i] - brk_stop) if long_e else (brk_stop - c[i])
            if risk > 0:
                out.append({"i": i, "side": "LONG" if long_e else "SHORT", "close": float(c[i]), "sl": float(brk_stop), "rsi4": float(rsi4[i]),
                            "tps": [float(c[i] + d * risk * k) for k in (1, 2, 3, 4)]})
            setup, brk_bar, brk_stop, retest, counter, counter_bar = 0, None, None, False, False, None
    return out


def latest_signal(df: pd.DataFrame, tf: str) -> Optional[dict]:
    if len(df) < 60:
        return None
    ent = entries(df)
    n = len(df)
    for e in reversed(ent):
        age = n - 1 - e["i"]
        if age > MAX_AGE.get(tf, 1):
            break
        return {"side": e["side"], "tf": tf, "age": age, "bar_ts": int(df["ts"].iloc[e["i"]].value // 1_000_000),
                "close": e["close"], "sl": e["sl"], "tps": e["tps"], "rsi4": e["rsi4"]}
    return None


RSI_OVERBOUGHT, RSI_OVERSOLD = 70.0, 30.0       # the script's own RSI(4) panel: > 70 OVERBOUGHT, < 30 OVERSOLD


def rsi_ok(sig: dict) -> bool:
    """RSI filter: no LONG while RSI(4) is overbought (> 70), no SHORT while it is oversold (< 30)."""
    r = sig.get("rsi4")
    if r is None:
        return False
    return r <= RSI_OVERBOUGHT if sig["side"] == "LONG" else r >= RSI_OVERSOLD
