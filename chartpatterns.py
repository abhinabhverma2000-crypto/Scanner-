"""
Reversal chart patterns (names/rules follow dhan.co/blog/technical-analysis/reversal-chart-patterns):

    at the LOWER channel line -> bullish:  Double Bottom, Triple Bottom, Inverse Head and Shoulders
    at the UPPER channel line -> bearish:  Double Top,    Triple Top,    Head and Shoulders

A "perfect" pattern needs BIG gaps between its tops/bottoms (min_gap bars) and a last touch exactly at the channel line.
The scanner only alerts when a candle pattern confirms at that last touch, with a small stop just beyond it.
    status "forming"   : neckline not broken yet - the trade is taken at the trendline (alerted)
    status "confirmed" : neckline already broken - price has left the line, NOT alerted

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


def find(high, low, close, line, atr: float, zone: str, order: int = 6, max_pattern_age: int = 40,
         loc_tol: Optional[float] = None, min_gap: int = 30, max_span: int = 260, min_height_atr: float = 2.5,
         confirm_age: int = 12) -> Optional[dict]:
    """
    high/low/close: arrays of CLOSED candles (oldest first, same length)
    line: value of the relevant channel line at every bar (lower line for zone 'lower', upper line for 'upper')
    loc_tol: how far (price units) the LAST touch may be from the line and still count as "at the line";
             default 1.5 ATR. The scanner passes max(1.5 ATR, near_pct x channel width).
    min_gap: the touches (the tops / bottoms) must be at least this many bars apart - a "perfect" pattern has
             big, clear swings between its peaks, not a few wiggles next to each other.
    Returns the pattern whose LAST touch is at the line, or None.

    Trade idea (made for entering ON the trendline once a candle confirms there, with a small stop):
        entry  = price now (it is still at the line)          stop = just beyond the last touch (0.5 ATR)
        target = neckline (TP1)                               target2 = neckline + pattern height (measured move)
    """
    high, low, close, line = (np.asarray(x, float) for x in (high, low, close, line))
    n = len(close)
    if n < 60 or atr <= 0:
        return None
    sign = 1.0
    if zone == "upper":                      # mirror: highs become lows
        high, low, close, line = -low, -high, -close, -line
        sign = -1.0
    names = BULL_NAMES if zone == "lower" else BEAR_NAMES
    tol = 1.0 * atr
    loc_tol = 1.5 * atr if loc_tol is None else max(loc_tol, 1.5 * atr)

    piv = _swing_lows(low, order)                             # confirmed swing lows (need `order` bars after them)
    if len(piv) < 1:
        return None
    # the LAST touch is the lowest low of the last few bars - it cannot be a confirmed swing yet (the candle that
    # confirms it is the one that just closed) - and it must sit on the channel line
    c = n - 1 - order + int(np.argmin(low[n - 1 - order:]))
    if abs(low[c] - line[c]) > loc_tol:
        return None

    def clean(a, b):
        """a..b is a real bottom pair: no clearly deeper low in between."""
        return low[a:b + 1].min() >= min(low[a], low[b]) - 0.5 * tol

    def build(kind, idxs, neck_fn, extra_pts):
        last = idxs[-1]
        bottom = float(min(low[i] for i in idxs))
        # invalidated if price already closed well below the pattern
        if close[-1] < bottom - 1.5 * atr:
            return None
        neck_now = neck_fn(n - 1)
        broke_at = None
        for j in range(last + 1, n):
            if close[j] > neck_fn(j):
                broke_at = j
                break
        if broke_at is not None:
            age = n - 1 - broke_at
            if age > confirm_age or close[-1] <= neck_now:
                return None
            status = "confirmed"
        else:
            status = "forming"
        head_x = idxs[1] if kind == "hs" else last
        height = neck_fn(head_x) - bottom
        if height < min_height_atr * atr:
            return None                                       # too shallow to matter
        price = float(close[-1])
        stop = float(min(low[last:].min(), low[last])) - 0.5 * atr      # just beyond the last touch
        risk = price - stop
        if risk <= 0:
            return None
        tp1 = neck_now
        tp2 = neck_now + height
        rr = (tp1 - price) / risk
        gaps = [int(b - a_) for a_, b in zip(idxs[:-1], idxs[1:])]
        return {"name": names[kind], "kind": kind, "status": status, "zone": zone,
                "neck": sign * neck_now, "stop": sign * stop, "target": sign * tp1, "target2": sign * tp2,
                "entry": sign * price, "price": sign * price, "rr": round(rr, 2),
                "risk_pct": round(100 * risk / abs(price), 2), "gaps": gaps, "span": int(idxs[-1] - idxs[0]),
                "bars_since_break": None if broke_at is None else n - 1 - broke_at,
                "points": [(int(i), float(sign * low[i])) for i in idxs] + [(int(i), float(sign * p)) for i, p in extra_pts],
                "neck_pts": [(int(a_), float(sign * neck_fn(a_))) for a_ in (idxs[0], n - 1)]}

    def earlier(anchor, other_low, tol_mult=1.3):
        """latest swing low >= min_gap bars before `anchor` that is level with `other_low` and cleanly separated"""
        for p_ in reversed(piv):
            if p_ > anchor - min_gap:
                continue
            if anchor - p_ > max_span:
                break
            if abs(low[p_] - other_low) <= tol_mult * tol and clean(p_, anchor):
                return p_
        return None

    # ---- Triple Bottom: three level lows, each >= min_gap bars apart ----
    b = earlier(c, low[c])
    if b is not None:
        a_ = earlier(b, low[c])
        if a_ is not None and c - a_ <= max_span and abs(low[a_] - low[b]) <= 1.3 * tol and clean(a_, b):
            neck = float(high[a_:c + 1].max())
            r = build("triple", [a_, b, c], lambda x, v=neck: v, [])
            if r:
                return r

    # ---- Inverse Head and Shoulders: head clearly deeper, shoulders level, all >= min_gap apart ----
    for h_ in reversed(piv):
        if h_ > c - min_gap:
            continue
        if c - h_ > max_span:
            break
        if low[h_] < low[c] - tol:
            s1 = None
            for p_ in reversed(piv):
                if p_ > h_ - min_gap:
                    continue
                if c - p_ > max_span:
                    break
                if abs(low[p_] - low[c]) <= 1.5 * tol and low[p_] > low[h_] + tol:
                    s1 = p_
                    break
            if s1 is not None:
                i1 = s1 + int(np.argmax(high[s1:h_ + 1]))
                i2 = h_ + int(np.argmax(high[h_:c + 1]))
                if i2 > i1:
                    p1, p2 = float(high[i1]), float(high[i2])
                    neck_fn = lambda x, i1=i1, i2=i2, p1=p1, p2=p2: p1 + (p2 - p1) * (x - i1) / (i2 - i1)
                    r = build("hs", [s1, h_, c], neck_fn, [(i1, high[i1]), (i2, high[i2])])
                    if r:
                        return r
            break

    # ---- Double Bottom: two level lows >= min_gap bars apart ----
    if b is not None and clean(b, c):
        neck = float(high[b:c + 1].max())
        r = build("double", [b, c], lambda x, v=neck: v, [])
        if r:
            return r
    return None
