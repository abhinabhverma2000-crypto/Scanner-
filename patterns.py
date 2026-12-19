"""
Candlestick patterns (names/rules follow dhan.co/blog/technical-analysis/candlestick-patterns).

Context: the scanner only asks for patterns at a channel line, so the "after a downtrend / at the
top of an uptrend" part of the textbook rules is replaced by "price is at the lower / upper line".

    zone = "lower"  ->  bullish patterns only (a LONG idea at the channel support)
    zone = "upper"  ->  bearish patterns only (a SHORT idea at the channel resistance)

Bearish detection = bullish detection on mirrored candles, so both sides use identical rules.
Candles are (open, high, low, close) tuples, oldest -> newest; the LAST one is the candle judged.
"""
from __future__ import annotations

from typing import Sequence

Candle = tuple  # (o, h, l, c)

MIRROR_NAME = {
    # a long LOWER wick seen in mirrored space is a long UPPER wick in real prices:
    "Hammer": "Shooting Star",
    "Inverted Hammer": "Hanging Man",
    "Dragonfly Doji": "Gravestone Doji",
    "Bullish Engulfing": "Bearish Engulfing",
    "Piercing Line": "Dark Cloud Cover",
    "Bullish Harami": "Bearish Harami",
    "Bullish Harami Cross": "Bearish Harami Cross",
    "Tweezer Bottom": "Tweezer Top",
    "Morning Star": "Evening Star",
    "Three White Soldiers": "Three Black Crows",
}


def _mirror(c: Candle) -> Candle:
    o, h, l, cl = c
    return (-o, -l, -h, -cl)


def _parts(c: Candle):
    o, h, l, cl = c
    body = abs(cl - o)
    rng = h - l
    upper = h - max(o, cl)
    lower = min(o, cl) - l
    return body, rng, upper, lower


def _bull(c): return c[3] > c[0]
def _bear(c): return c[3] < c[0]


def _bullish(cs: Sequence[Candle], avg_body: float, tol: float) -> list[str]:
    out: list[str] = []
    c0 = cs[-1]
    c1 = cs[-2] if len(cs) >= 2 else None
    c2 = cs[-3] if len(cs) >= 3 else None
    b0, r0, up0, lo0 = _parts(c0)
    if r0 <= 0:
        return out
    strong = lambda b: b >= 0.8 * avg_body
    small = lambda b: b <= 0.5 * avg_body

    # ---- 1 candle ----
    if b0 <= 0.1 * r0 and lo0 >= 0.6 * r0 and up0 <= 0.1 * r0:
        out.append("Dragonfly Doji")
    elif b0 > 0.05 * r0 and lo0 >= 2 * b0 and lo0 >= 0.55 * r0 and up0 <= 0.2 * r0:
        out.append("Hammer")
    elif b0 > 0.05 * r0 and up0 >= 2 * b0 and up0 >= 0.55 * r0 and lo0 <= 0.2 * r0:
        out.append("Inverted Hammer")

    # ---- 2 candles ----
    if c1 is not None and _bear(c1):
        o1, _, l1, cl1 = c1
        b1 = abs(cl1 - o1)
        o0, cl0 = c0[0], c0[3]
        mid1 = (o1 + cl1) / 2
        if _bull(c0) and o0 <= cl1 and cl0 >= o1 and b0 > b1:
            out.append("Bullish Engulfing")
        elif _bull(c0) and strong(b1) and o0 <= cl1 and mid1 < cl0 < o1:
            out.append("Piercing Line")
        if strong(b1) and max(o0, cl0) <= o1 and min(o0, cl0) >= cl1:
            if _bull(c0) and b0 < b1 and b0 > 0.1 * r0:
                out.append("Bullish Harami")
            elif b0 <= 0.1 * r0:
                out.append("Bullish Harami Cross")
        if _bull(c0) and abs(c0[2] - l1) <= tol:
            out.append("Tweezer Bottom")

    # ---- 3 candles ----
    if c1 is not None and c2 is not None:
        o2, _, _, cl2 = c2
        b2 = abs(cl2 - o2)
        b1 = abs(c1[3] - c1[0])
        if _bear(c2) and strong(b2) and b1 <= 0.5 * b2 and small(b1) and _bull(c0) \
                and c0[3] > (o2 + cl2) / 2:
            out.append("Morning Star")
        if (_bull(c0) and _bull(c1) and _bull(c2)
                and c0[3] > c1[3] > cl2
                and c1[0] <= c0[0] <= c1[3] and c2[0] <= c1[0] <= cl2
                and b0 >= 0.5 * avg_body and b1 >= 0.5 * avg_body and b2 >= 0.5 * avg_body):
            out.append("Three White Soldiers")
    return out


def detect(candles: Sequence[Candle], zone: str, avg_body: float, tol: float) -> list[str]:
    """Pattern names that fit `zone` and end on the last candle in `candles`."""
    cs = list(candles)[-3:]
    if len(cs) < 1 or avg_body <= 0:
        return []
    if zone == "lower":
        return _bullish(cs, avg_body, tol)
    if zone == "upper":
        names = _bullish([_mirror(c) for c in cs], avg_body, tol)
        return [MIRROR_NAME.get(n, n) for n in names]
    return []

