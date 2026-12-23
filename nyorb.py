"""
15 MINUTES CANDLE NEW YORK TESTING (paper test only, NO real money, NO keys).

Rules (from the user, based on the 9:30 opening-range short he shared):
  1. At 9:30 New York time (DST aware = 20:00 IST in winter, 19:00 IST in summer) the first 15-minute candle (9:30-9:45) gives the
     RANGE HIGH and RANGE LOW. (Built from the three 5-minute candles of that quarter hour = identical to the 15m candle.)
  2. On the 5-minute chart wait for a candle that CLOSES outside the range.
       close above the range high -> LONG,  stop loss = LOW of the 15-minute candle
       close below the range low  -> SHORT, stop loss = HIGH of the 15-minute candle
  3. Entry = close of that 5-minute breakout candle (the signal is replayed from that candle's close, price and time).
Everything the user did not state is MY ASSUMPTION:
  - only the FIRST breakout per coin per day is traded (one trade per coin per day),
  - a breakout counts only until 16:00 New York time,
  - entry at the breakout candle's close (the video enters on a pullback to support; not coded because it is not exactly defined),
  - take profit was not given: three books test 1:1, 1:2 and 1:3 (profit target = that multiple of the stop distance).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ET = ZoneInfo("America/New_York")
OPEN_H, OPEN_M = 9, 30
RANGE_MIN = 15
LAST_H = 16                                              # ASSUMPTION: breakouts only until 16:00 New York time


def _et(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, ET)


def in_active_period(now_ms: int) -> bool:
    """Scan from the end of the first 15-minute candle (9:45) until 30 minutes after the last allowed breakout time."""
    d = _et(now_ms)
    h = d.hour + d.minute / 60
    return (OPEN_H + (OPEN_M + RANGE_MIN) / 60) <= h < (LAST_H + 0.5)


def orb_signals(coin: str, df5: pd.DataFrame, stats: dict | None = None) -> list[dict]:
    """All first-breakout setups visible in the 5m data (closed candles only; the caller de-duplicates by key)."""
    st = stats if stats is not None else {}
    out: list[dict] = []
    if len(df5) < 12:
        return out
    t = ((df5["ts"] - pd.Timestamp("1970-01-01", tz="UTC")) // pd.Timedelta(milliseconds=1)).to_numpy(dtype="int64")
    h = df5["high"].to_numpy(float)
    l = df5["low"].to_numpy(float)
    c = df5["close"].to_numpy(float)
    days = sorted({_et(int(x)).date() for x in t})
    for day in days:
        a = int(datetime(day.year, day.month, day.day, OPEN_H, OPEN_M, tzinfo=ET).timestamp() * 1000)
        b = a + RANGE_MIN * 60_000
        end = int(datetime(day.year, day.month, day.day, LAST_H, 0, tzinfo=ET).timestamp() * 1000)
        sel = (t >= a) & (t < b)
        if sel.sum() != 3:                                   # the whole 9:30-9:45 candle must be present (3 x 5m)
            continue
        hi, lo = float(h[sel].max()), float(l[sel].min())
        st["orb_ranges"] = st.get("orb_ranges", 0) + 1
        for i in np.where((t >= b) & (t + 5 * 60_000 <= end))[0]:       # 5m candles that close after 9:45 and by 16:00
            if c[i] > hi:
                side, entry, sl = "LONG", float(c[i]), lo
            elif c[i] < lo:
                side, entry, sl = "SHORT", float(c[i]), hi
            else:
                continue
            risk = abs(entry - sl)
            if risk <= 0:
                break
            st["orb_breakouts"] = st.get("orb_breakouts", 0) + 1
            fill = int(t[i]) + 5 * 60_000                    # decision time = close of the breakout candle
            out.append({"coin": coin, "tf": "5m", "side": side, "bar_ts": int(t[i]), "fill_ms": fill, "fill_price": entry,
                        "close": entry, "sl": sl, "tps": [entry], "risk_pct": risk / entry * 100,
                        "range_high": hi, "range_low": lo, "day": str(day), "key": f"NYORB|{coin}|{day}"})
            break                                            # first breakout of the day only
    return out
