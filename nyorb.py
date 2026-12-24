"""
15 MINUTES CANDLE NEW YORK TESTING (paper test only, NO real money, NO keys).

Rules (from the user, based on the 9:30 opening-range short he shared):
  1. At 9:30 New York time (DST aware = 20:00 IST in winter, 19:00 IST in summer) the first 15-minute candle (9:30-9:45) gives the
     RANGE HIGH and RANGE LOW. (Built from the three 5-minute candles of that quarter hour = identical to the 15m candle.)
  2. On the 5-minute chart wait for a candle that CLOSES outside the range.
       close above the range high -> LONG,  stop loss = LOW of the 15-minute candle
       close below the range low  -> SHORT, stop loss = HIGH of the 15-minute candle
  3. The breakout candle is NOT the confirmation: let it close, do not enter. Entry comes on the RETEST: a LATER 5-minute candle that
     comes back and touches the broken range level (long: its low <= range high; short: its high >= range low). The trade is entered at
     the close of that retest candle (the signal is replayed from that candle's close, price and time).
Everything the user did not state is MY ASSUMPTION:
  - the retest candle must HOLD the level: long = it closes above the range high, short = it closes below the range low. If a candle
    comes back and closes back INSIDE the range the breakout failed and nothing is traded that day for that coin,
  - entry at the close of the retest candle,
  - only the FIRST breakout per coin per day is followed (one trade per coin per day),
  - breakout and retest must both be finished by 16:00 New York time,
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
# Non-crypto markets on Hyperliquid's "xyz" dex (HIP-3), picked by the user's wish: gold above all, silver and other metals/oil, EUR and JPY
# against the dollar, the S&P 500 / Nasdaq-100 indices and the biggest US stocks. Only those that exist at scan time are used.
XYZ_COINS = ["GOLD", "SILVER", "PLATINUM", "COPPER", "CL", "BRENTOIL", "NATGAS", "EUR", "JPY", "SP500", "XYZ100",
             "NVDA", "AAPL", "MSFT", "GOOGL", "AMZN", "META", "TSLA", "AMD", "AVGO", "PLTR", "COIN", "MSTR", "ORCL", "TSM", "BABA"]
LAST_H = 16                                              # ASSUMPTION: breakouts only until 16:00 New York time


def _et(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, ET)


def in_active_period(now_ms: int) -> bool:
    """Scan from the end of the first 15-minute candle (9:45) until 30 minutes after the last allowed breakout time."""
    d = _et(now_ms)
    h = d.hour + d.minute / 60
    return (OPEN_H + (OPEN_M + RANGE_MIN) / 60) <= h < (LAST_H + 0.5)


def orb_signals(coin: str, df5: pd.DataFrame, stats: dict | None = None, px: str | None = None) -> list[dict]:
    """All first-breakout + retest setups visible in the 5m data (closed candles only; the caller de-duplicates by key)."""
    st = stats if stats is not None else {}
    px = px or ("orbx" if ":" in coin else "orb")                    # separate counters for gold/stocks/FX (xyz:...) and crypto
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
        st[px + "_ranges"] = st.get(px + "_ranges", 0) + 1
        for i in np.where((t >= b) & (t + 5 * 60_000 <= end))[0]:       # 5m candles that close after 9:45 and by 16:00
            if c[i] > hi:
                side, sl = "LONG", lo
            elif c[i] < lo:
                side, sl = "SHORT", hi
            else:
                continue
            st[px + "_breakouts"] = st.get(px + "_breakouts", 0) + 1
            hit = None                                       # retest: first later candle that touches the broken level
            for m in np.where((t > t[i]) & (t + 5 * 60_000 <= end))[0]:
                touched = (l[m] <= hi) if side == "LONG" else (h[m] >= lo)
                if not touched:
                    continue
                held = (c[m] > hi) if side == "LONG" else (c[m] < lo)
                if held:
                    hit = int(m)
                else:
                    st[px + "_failed"] = st.get(px + "_failed", 0) + 1          # came back and closed inside the range = failed breakout
                break
            if hit is None:
                break
            entry = float(c[hit])
            risk = abs(entry - sl)
            if risk <= 0 or (side == "LONG" and entry <= sl) or (side == "SHORT" and entry >= sl):
                break
            st[px + "_retests"] = st.get(px + "_retests", 0) + 1
            fill = int(t[hit]) + 5 * 60_000                  # decision time = close of the retest candle
            out.append({"coin": coin, "tf": "5m", "side": side, "bar_ts": int(t[hit]), "fill_ms": fill, "fill_price": entry,
                        "close": entry, "sl": sl, "tps": [entry], "risk_pct": risk / entry * 100,
                        "range_high": hi, "range_low": lo, "breakout_ms": int(t[i]) + 5 * 60_000, "day": str(day),
                        "key": f"NYORB|{coin}|{day}"})
            break                                            # first breakout of the day only
    return out
