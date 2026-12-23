"""
SMC 5-STEP MODEL (paper test only, NO real money, NO keys).

Rebuilt from the instructor's final "intraday bias model" (course video zrkfntcsorg, 3:51:21-4:18:40) plus his order-block
rules (2:08-2:17). The five rules:
  1. Directional bias on the 1h chart (course: 15m) from EXTERNAL swing structure (a candle CLOSE beyond the last swing point flips the
     trend; a wick is only a liquidity grab).
  2. Time windows (New York clock, DST aware): London 02:00-05:00 and New York 07:00-10:00. Nothing outside them.
  3. Liquidation first: for a SHORT the Asia-session high (20:00-24:00 NY, evening before) must have been taken out
     (for a LONG the Asia low). In the New York window the London high/low counts as well.
  4. Lower-time-frame confirmation: after that, the 15m chart (course: 1m) must shift (CHoCH) to the 1h direction.
  5. Entry on the 30m chart (course: 5m) from an order block, a fair value gap or an inverted fair value gap. Stop beyond the zone / the
     15m swing point, target = next 1h swing point.
Everything the course does not state exactly is MY ASSUMPTION and is marked "ASSUMPTION" below.

TIME FRAMES (user rule: nothing below 15 minutes): bias = 1h, 1m-shift -> 15m shift, 5m zones -> 30m zones.
(The course uses 15m / 1m / 5m; every frame was moved up so that no candle below 15 minutes is used.)
A LONG is computed by mirroring all prices (x -1), so one SHORT implementation serves both sides.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ET = ZoneInfo("America/New_York")
WINDOWS = {"london": (2, 5), "newyork": (7, 10)}          # hours, New York clock (course rule 2)
ASIA = (20, 24)                                            # Asia session 8pm-midnight NY (course: "from 8 till midnight EST")
LONDON_LEVEL = (2, 5)                                      # ASSUMPTION: London range is the liquidity for the New York window
BIAS_TF, ZONE_TF, CONF_TF = ("1h", 60), ("30m", 30), ("15m", 15)   # (interval, minutes) - nothing below 15 minutes
PIVOT_N_BIAS = 3                                           # ASSUMPTION: swing = 3 bars each side (course: pullback of >= 3 candles)
PIVOT_N_CONF = 2                                           # ASSUMPTION
ZONE_LOOKBACK_BARS = 8                                     # ASSUMPTION: zones from the last 4 hours of 30m candles
MAX_ZONE_DIST_PCT = 1.2                                    # ASSUMPTION: price may retrace at most 1.2% to reach the zone
ENTRY_WAIT_MIN = 45                                        # ASSUMPTION: a pending (limit) entry is cancelled after 45 minutes
STOP_BUFFER_PCT = 0.05                                     # ASSUMPTION: small buffer beyond the stop point
MIN_STOP_PCT = 0.30                                        # ASSUMPTION: skip tiny stops (fees of ~0.15% would eat them)
MIN_RR_SWING = 2.0                                         # ASSUMPTION: course says 1:5 on average; we need at least 1:2 to the swing target
SESSION_NAMES = {"smc_swing": "target = next 1h swing point (min 1:2)", "smc_rr3": "target = 1:3", "smc_rr5": "target = 1:5"}


def _ms(df: pd.DataFrame) -> np.ndarray:
    return ((df["ts"] - pd.Timestamp("1970-01-01", tz="UTC")) // pd.Timedelta(milliseconds=1)).to_numpy(dtype="int64")


def _et(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, ET)


def in_active_period(now_ms: int, extra_min: int = 45) -> bool:
    """True while a window is open or ended less than `extra_min` minutes ago (pending orders can still fill)."""
    t = _et(now_ms - extra_min * 60_000)
    cur = _et(now_ms)
    for d in (t, cur):
        h = d.hour + d.minute / 60
        if any(a <= h < b for a, b in WINDOWS.values()):
            return True
    return False


def window_of(ms: int) -> str | None:
    h = _et(ms).hour
    for name, (a, b) in WINDOWS.items():
        if a <= h < b:
            return name
    return None


def slot_of(ms: int) -> str:
    """PHASE 2 (24h crypto): no trading-window restriction; the day is cut into eight 3-hour New York slots (same length as the
    course windows) only so that one setup per coin/side per slot is taken, like one per window in phase 1."""
    return f"h{_et(ms).hour // 3 * 3:02d}"


def structure(high: np.ndarray, low: np.ndarray, close: np.ndarray, n: int):
    """External-structure state machine on CLOSES. trend[j] = +1 bullish / -1 bearish / 0 unknown.
    A pivot is confirmed n bars late. A close above the last unbroken pivot high -> bullish (BOS if already bullish, else
    CHoCH); a close below the last unbroken pivot low -> bearish. Returns trend, events [(bar, kind, dir)], pivot highs, lows
    as (index, price, confirmed_at_index)."""
    N = len(close)
    trend = np.zeros(N, dtype=int)
    cur = 0
    ph = pl = None
    ph_used = pl_used = True
    events, phs, pls = [], [], []
    for j in range(N):
        p = j - n
        if p >= n:
            wh = high[p - n:p + n + 1]
            wl = low[p - n:p + n + 1]
            if int(np.argmax(wh)) == n:
                ph, ph_used = (float(high[p]), p), False
                phs.append((p, float(high[p]), j))
            if int(np.argmin(wl)) == n:
                pl, pl_used = (float(low[p]), p), False
                pls.append((p, float(low[p]), j))
        c = close[j]
        if ph is not None and not ph_used and c > ph[0]:
            events.append((j, "BOS" if cur == 1 else "CHoCH", 1))
            cur, ph_used = 1, True
        elif pl is not None and not pl_used and c < pl[0]:
            events.append((j, "BOS" if cur == -1 else "CHoCH", -1))
            cur, pl_used = -1, True
        trend[j] = cur
    return trend, events, phs, pls


def _flip(df: pd.DataFrame) -> pd.DataFrame:
    """Mirror prices so a LONG becomes a SHORT."""
    out = df.copy()
    out["open"], out["close"] = -df["open"], -df["close"]
    out["high"], out["low"] = -df["low"], -df["high"]
    return out


def _zones_short(o, h, l, c, i5: int, price: float):
    """Zones on the 30m chart (SHORT space) from the last ZONE_LOOKBACK_5M closed bars: bearish order block, bearish FVG,
    inverted (formerly bullish) FVG. Each as (low, high, kind)."""
    zones = []
    a = max(2, i5 - ZONE_LOOKBACK_BARS)
    for i in range(a, i5 + 1):
        c1, c2, c3 = i - 2, i - 1, i
        if l[c1] > h[c3] and c[c2] < o[c2]:                       # bearish fair value gap: candle1 low above candle3 high
            zones.append((float(h[c3]), float(l[c1]), "FVG"))
            for k in range(c1, max(c1 - 3, 0) - 1, -1):          # order block = last UP candle before the sell-off leg
                if c[k] > o[k]:
                    zones.append((float(l[k]), float(h[k]), "OB"))
                    break
        if h[c1] < l[c3] and c[c2] > o[c2]:                       # bullish FVG ...
            for m in range(c3 + 1, i5 + 1):                       # ... later closed through = inverted FVG (now resistance)
                if c[m] < h[c1]:
                    zones.append((float(h[c1]), float(l[c3]), "IFVG"))
                    break
    return [z for z in zones if z[1] >= price]


def smc_signals(coin: str, df15: pd.DataFrame, df5: pd.DataFrame, df1: pd.DataFrame, stats: dict | None = None, mode: str = "windows") -> list[dict]:
    # NOTE: df15 = BIAS frame (1h), df5 = ZONE frame (30m), df1 = CONFIRMATION frame (15m); names kept from the first version.
    """All SMC 5-STEP setups visible in the data (past fills included; the caller de-duplicates). Each signal carries the
    FILL time/price so the paper engine can replay the trade from the fill."""
    # mode "windows" = phase 1 (course time windows). mode "24h" = phase 2: every other rule identical, but crypto trades around the
    # clock, so there is no time-window rule; the liquidity level is always the most recent completed Asia session (8pm-midnight NY).
    st = stats if stats is not None else {}
    wof = window_of if mode == "windows" else slot_of
    kp = "SMC15" if mode == "windows" else "SMC15B"
    out: list[dict] = []
    if len(df15) < 60 or len(df5) < 100 or len(df1) < 60:
        return out
    t15, t5, t1 = _ms(df15), _ms(df5), _ms(df1)
    for flipped in (False, True):                                  # False = SHORT space, True = LONG (mirrored)
        d15, d5, d1 = (_flip(df15), _flip(df5), _flip(df1)) if flipped else (df15, df5, df1)
        o5, h5, l5, c5 = (d5[k].to_numpy(float) for k in ("open", "high", "low", "close"))
        h1, l1, c1_ = (d1[k].to_numpy(float) for k in ("high", "low", "close"))
        tr15, _, _, pls15 = structure(d15["high"].to_numpy(float), d15["low"].to_numpy(float), d15["close"].to_numpy(float), PIVOT_N_BIAS)
        tr1, ev1, phs1, _ = structure(h1, l1, c1_, PIVOT_N_CONF)
        side = "LONG" if flipped else "SHORT"
        done: set = set()
        for (j, kind, dirn) in ev1:
            if dirn != -1 or kind != "CHoCH":                      # rule 4: the 15m must SHIFT bearish (in SHORT space)
                continue
            tc = int(t1[j]) + CONF_TF[1] * 60_000                      # decision time = close of the shift candle
            w = wof(int(t1[j]))
            if w is None:
                continue
            st["smc_shift_in_window"] = st.get("smc_shift_in_window", 0) + 1
            day = _et(int(t1[j])).date()
            if (day, w) in done:
                continue
            i15 = int(np.searchsorted(t15 + BIAS_TF[1] * 60_000, tc, side="right")) - 1
            if i15 < 10 or tr15[i15] != -1:                        # rule 1: 1h bias must be bearish (SHORT space)
                continue
            st["smc_bias_ok"] = st.get("smc_bias_ok", 0) + 1
            # rule 3: Asia high (and London high in the NY window) taken out before the shift
            d0 = datetime(day.year, day.month, day.day, tzinfo=ET)
            prev = day - timedelta(days=1)                                                      # previous evening's date
            asia_a = datetime(prev.year, prev.month, prev.day, ASIA[0], tzinfo=ET).timestamp() * 1000
            asia_b = d0.timestamp() * 1000                                                     # midnight
            levels = [(asia_a, asia_b)]
            if w == "newyork":
                levels.append((datetime(day.year, day.month, day.day, LONDON_LEVEL[0], tzinfo=ET).timestamp() * 1000,
                               datetime(day.year, day.month, day.day, LONDON_LEVEL[1], tzinfo=ET).timestamp() * 1000))
            liq_ms = None
            for a, b in levels:
                sel = (t5 >= a) & (t5 < b)
                if sel.sum() < 3:
                    continue
                lvl = float(h5[sel].max())
                after = (t5 >= b) & (t5 + ZONE_TF[1] * 60_000 <= tc) & (h5 > lvl)
                if after.any():
                    cand = int(t5[np.argmax(after)])
                    liq_ms = cand if liq_ms is None else min(liq_ms, cand)
            if liq_ms is None or liq_ms + ZONE_TF[1] * 60_000 > tc:
                continue
            st["smc_liquidated"] = st.get("smc_liquidated", 0) + 1
            # rule 5: zone on the 30m chart
            i5 = int(np.searchsorted(t5 + ZONE_TF[1] * 60_000, tc, side="right")) - 1
            price = float(c1_[j])
            zs = _zones_short(o5, h5, l5, c5, i5, price)
            zs = [z for z in zs if (z[0] - price) / abs(price) * 100 <= MAX_ZONE_DIST_PCT]
            if not zs:
                st["smc_no_zone"] = st.get("smc_no_zone", 0) + 1
                continue
            zl, zh, zk = min(zs, key=lambda z: max(z[0] - price, 0.0))
            ph1 = [p for (_, p, conf) in phs1 if conf <= j]
            stop_pt = max(zh, ph1[-1] if ph1 else zh)
            stop = stop_pt + abs(price) * STOP_BUFFER_PCT / 100
            # entry: inside / above the zone = at the shift close, otherwise a sell-limit at the zone's lower edge
            if price >= zl:
                entry, fill_k = price, j
            else:
                entry, fill_k = zl, None
                last = min(len(t1) - 1, j + max(1, ENTRY_WAIT_MIN // CONF_TF[1]))
                for m in range(j + 1, last + 1):
                    if wof(int(t1[m])) != w:
                        break
                    if h1[m] >= entry:
                        fill_k = m
                        break
            if fill_k is None:
                st["smc_not_filled"] = st.get("smc_not_filled", 0) + 1
                continue
            risk = stop - entry
            if risk <= 0 or risk / abs(entry) * 100 < MIN_STOP_PCT:
                st["smc_stop_too_small"] = st.get("smc_stop_too_small", 0) + 1
                continue
            # target: nearest confirmed 1h swing low below entry that gives >= 1:2; else the next lower one
            lows = sorted({p for (_, p, conf) in pls15 if conf <= i15 and p < entry}, reverse=True)
            tgt = next((p for p in lows if (entry - p) / risk >= MIN_RR_SWING), None)
            if tgt is None:
                st["smc_no_target"] = st.get("smc_no_target", 0) + 1
                continue
            done.add((day, w))
            st["smc_signals"] = st.get("smc_signals", 0) + 1
            sgn = -1.0 if flipped else 1.0
            out.append({"coin": coin, "tf": CONF_TF[0], "side": side, "bar_ts": int(t1[fill_k]), "fill_ms": int(t1[fill_k]),
                        "fill_price": sgn * entry, "close": sgn * entry, "sl": sgn * stop, "tps": [sgn * tgt],
                        "risk_pct": risk / abs(entry) * 100, "rr_swing": (entry - tgt) / risk, "zone": zk,
                        "window": w, "day": str(day), "key": f"{kp}|{coin}|{day}|{w}|{side}"})
    return out
