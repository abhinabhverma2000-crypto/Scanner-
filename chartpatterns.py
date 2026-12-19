"""
Reversal chart patterns (names/rules follow dhan.co/blog/technical-analysis/reversal-chart-patterns):

    at the LOWER channel line -> bullish:  Double Bottom, Triple Bottom, Inverse Head and Shoulders
    at the UPPER channel line -> bearish:  Double Top,    Triple Top,    Head and Shoulders

Confirmation = close beyond the neckline (the support/resistance between the peaks/troughs).
    status "forming"   : pattern is complete at the line, neckline not broken yet  -> a WATCH alert
    status "confirmed" : neckline already broken by a close (within the last few bars)

Skipped on purpose: Rounding Top/Bottom and Diamond Top/Bottom (curved/fuzzy shapes, too many false matches).

Bearish detection = bullish detection on mirrored prices, so both sides use identical rules.
Everything works on CLOSED candles only.
"""
from __future__ import annotations

from typing import Optional

import numpy as np

BULL_NAMES = {"double": "Double Bottom", "triple": "Triple Bottom", "hs": "Inverse Head and Shoulders"}
BEAR_NAMES = {"double": "Double Top", "triple": "Triple Top", "hs": "Head and Shoulders"}


def _swing_lows(lo: np.ndarray, order: int) -> list[int]:
    out = []
    for i in range(order, len(lo) - order):
        w = lo[i - order:i + order + 1]
        if lo[i] == w.min() and lo[i] < lo[i - order:i].min():
            out.append(i)
    return out


def find(high, low, close, line, atr: float, zone: str, order: int = 4,
         confirm_age: int = 12, max_pattern_age: int = 40, loc_tol: Optional[float] = None) -> Optional[dict]:
    """
    high/low/close: arrays of CLOSED candles (oldest first, same length)
    line: value of the relevant channel line at every bar (lower line for zone 'lower', upper for 'upper')
    loc_tol: how far (price units) the LAST bottom/top may be from the line and still count as "at the line";
             default 1.5 ATR. The scanner passes max(1.5 ATR, near_pct x channel width) so it matches "near the line".
    Returns the best pattern ending at the line, or None.
    """
    high, low, close, line = (np.asarray(x, float) for x in (high, low, close, line))
    n = len(close)
    if n < 40 or atr <= 0:
        return None
    sign = 1.0
    if zone == "upper":                      # mirror: highs become lows
        high, low, close, line = -low, -high, -close, -line
        sign = -1.0
    names = BULL_NAMES if zone == "lower" else BEAR_NAMES
    tol = 1.0 * atr
    loc_tol = 1.5 * atr if loc_tol is None else max(loc_tol, 1.5 * atr)

    piv = _swing_lows(low, order)
    if len(piv) < 2:
        return None

    def res(kind, idxs, neck_fn, bottom_lo, extra_pts):
        # neckline value now and where it was when the pattern bottomed
        neck_now = neck_fn(n - 1)
        last = idxs[-1]
        if n - 1 - last > max_pattern_age:
            return None
        # location: the LAST bottom must sit at the channel line
        if abs(low[last] - line[last]) > loc_tol:
            return None
        # invalidated if price already closed well below the pattern bottom
        if close[-1] < bottom_lo - 1.5 * atr:
            return None
        # was the neckline already broken by a close after the last bottom?
        broke_at = None
        for j in range(last + 1, n):
            if close[j] > neck_fn(j):
                broke_at = j
                break
        if broke_at is not None:
            age = n - 1 - broke_at
            if age > confirm_age or close[-1] <= neck_now:
                return None                  # broke long ago, or fell back under the neckline (failed)
            status = "confirmed"
        else:
            status = "forming"
        head_x = idxs[1] if kind == "hs" else last
        height = neck_fn(head_x) - bottom_lo
        if height < 2 * atr:
            return None                      # too shallow to matter
        stop = bottom_lo - 0.5 * atr
        target = neck_now + height           # measured move
        price = close[-1]
        entry = price if status == "confirmed" else neck_now
        risk = entry - stop
        rr = (target - entry) / risk if risk > 0 else None
        return {"name": names[kind], "kind": kind, "status": status, "zone": zone,
                "neck": sign * neck_now, "stop": sign * stop, "target": sign * target,
                "entry": sign * entry, "price": sign * price, "rr": None if rr is None else round(rr, 2),
                "bars_since_break": None if broke_at is None else n - 1 - broke_at,
                "points": [(int(i), float(sign * low[i])) for i in idxs] + [(int(i), float(sign * p)) for i, p in extra_pts],
                "neck_pts": [(int(a), float(sign * neck_fn(a))) for a in (idxs[0], n - 1)]}

    found = []

    # ---- Triple Bottom: last three swing lows within tolerance ----
    if len(piv) >= 3:
        a, b, c = piv[-3:]
        lows3 = low[[a, b, c]]
        if lows3.max() - lows3.min() <= 1.3 * tol and min(b - a, c - b) >= 6 and c - a <= 140:
            neck = float(high[a:c + 1].max())
            r = res("triple", [a, b, c], lambda x, v=neck: v, float(lows3.min()), [])
            if r:
                found.append(r)

    # ---- Inverse Head and Shoulders: middle low clearly deeper, shoulders alike ----
    if len(piv) >= 3 and not found:
        a, b, c = piv[-3:]
        if (low[b] < low[a] - tol and low[b] < low[c] - tol and abs(low[a] - low[c]) <= 1.5 * tol
                and min(b - a, c - b) >= 6 and c - a <= 160):
            i1 = a + int(np.argmax(high[a:b + 1]))
            i2 = b + int(np.argmax(high[b:c + 1]))
            if i2 > i1:
                p1, p2 = float(high[i1]), float(high[i2])
                neck_fn = lambda x, i1=i1, i2=i2, p1=p1, p2=p2: p1 + (p2 - p1) * (x - i1) / (i2 - i1)
                r = res("hs", [a, b, c], neck_fn, float(low[b]), [(i1, high[i1]), (i2, high[i2])])
                if r:
                    found.append(r)

    # ---- Double Bottom: last two swing lows within tolerance ----
    if not found:
        b, c = piv[-2:]
        if abs(low[b] - low[c]) <= tol and 8 <= c - b <= 90:
            neck = float(high[b:c + 1].max())
            r = res("double", [b, c], lambda x, v=neck: v, float(min(low[b], low[c])), [])
            if r:
                found.append(r)

    return found[0] if found else None
