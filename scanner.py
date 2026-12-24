#!/usr/bin/env python3
"""
Trendline / channel scanner.

Scans many symbols and timeframes, finds a price channel (descending, ascending
or flat) from swing highs/lows, and tells you where price is relative to it:

    BREAKOUT_UP    closed above the upper line   (like your BTC chart)
    BREAKDOWN      closed below the lower line
    NEAR_UPPER     inside, close to the upper line
    NEAR_LOWER     inside, close to the lower line
    INSIDE         inside the channel, nothing special

Usage examples
--------------
    python scanner.py                                  # uses config.json
    python scanner.py --symbols BTC/USDT ETH/USDT --timeframes 15m 1h
    python scanner.py --watch 300                      # re-scan every 5 min
    python scanner.py --csv btc_15m.csv                # offline test on a CSV
    python scanner.py --only-signals --plot            # only breakouts + PNG charts

Not financial advice: this only describes geometry on a chart.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass, asdict, replace
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
DEFAULTS = {
    "exchange": "bybit",
    "market": "spot",                   # spot | swap
    "symbols": ["BTC/USDT", "ETH/USDT", "SOL/USDT"],
    "timeframes": ["15m", "1h", "4h"],
    "lookback": 400,                    # candles used for the channel
    "pivot_order": 5,                   # bars each side to call a swing point
    "ignore_last": 8,                   # newest bars NOT used to build the line,
                                        # so a fresh breakout can't bend the line
    "tolerance_atr": 1.0,               # touch tolerance, in ATRs
    "min_touches": 3,                   # touches needed on the upper line
    "min_lower_touches": 2,
    "min_span_bars": 60,                # line must span at least this many bars
    "breakout_buffer_atr": 0.15,        # close must clear the line by this much
    "near_pct": 0.12,                   # "near" = within 12% of channel width from a line
    "mode": "bounce",                   # bounce = near-line trades | breakout | all
    "stop_atr": 0.5,                    # stop sits this many ATRs beyond the channel line
    "min_rr": 1.0,
    "cp_timeframes": ["1h", "2h", "4h", "1d"],   # chart patterns only on these (nothing below 1h)
    "coin_cooldown_hours": 24,                     # a coin that got a chart is not charted again for this long (0 = off)
    "cp_min_gap": 30,        # bars between the tops / bottoms of a chart pattern (big, clear swings only)
    "cp_order": 6,           # swing size used to find the tops / bottoms
    "cp_max_stop_pct": 2.0,  # skip pattern alerts whose stop is further than this % from the entry
    "cp_min_rr": 1.0,        # reward to the neckline vs risk
                  # chart patterns: a measured move is ~1:1 by design, so a lower floor
    "pattern_min_elapsed": 0.5,         # a still-forming candle only counts once this fraction is done                      # bounce alert needs reward(to middle) / risk >= this
    "dedupe_hours": {"5m": 2, "15m": 4, "30m": 8, "1h": 12, "2h": 24, "4h": 48, "1d": 96},
    "min_channel_atr": 3.0,             # ignore channels thinner than this
    "slope_flat_pct_per_100": 1.0,      # |slope| below this (%/100 bars) = flat
    "max_signal_age_bars": 12,          # breakout counts as "fresh" up to this
    "max_age_by_tf": {},                # per-timeframe override of max_signal_age_bars
    "min_quality": 5.0,                 # ignore weak channels when alerting
    "volume_confirm": False,            # True = alert only if breakout volume is high
    "volume_mult": 1.5,                 # ...at least this x the 20-bar average
}


def max_age(cfg: dict, tf: str) -> int:
    return int(cfg.get("max_age_by_tf", {}).get(tf, cfg["max_signal_age_bars"]))


def load_config(path: Optional[str]) -> dict:
    cfg = dict(DEFAULTS)
    p = Path(path) if path else HERE / "config.json"
    if p.exists():
        cfg.update(json.loads(p.read_text()))
    return cfg


# --------------------------------------------------------------------------- #
# Data
# --------------------------------------------------------------------------- #
def make_exchange(cfg: dict):
    import ccxt  # imported lazily so --csv works without it
    cls = getattr(ccxt, cfg["exchange"])
    opts = {"enableRateLimit": True}
    if cfg["market"] == "swap":
        opts["options"] = {"defaultType": "swap"}
    return cls(opts)


def fetch_ohlcv(ex, symbol: str, timeframe: str, limit: int) -> pd.DataFrame:
    raw = ex.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit + 1)
    df = pd.DataFrame(raw, columns=["ts", "open", "high", "low", "close", "volume"])
    df["ts"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
    # last candle is still forming -> keep it aside (df.attrs["forming"]); analysis uses closed candles only
    live = df.iloc[-1]
    closed = df.iloc[:-1].reset_index(drop=True)
    span = ex.parse_timeframe(timeframe) * 1000
    elapsed = (time.time() * 1000 - raw[-1][0]) / span
    if 0 <= elapsed < 1:
        closed.attrs["forming"] = {"o": float(live.open), "h": float(live.high), "l": float(live.low),
                                   "c": float(live.close), "elapsed": float(elapsed)}
    return closed


def load_csv(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    df.columns = [c.strip().lower() for c in df.columns]
    if "ts" not in df.columns:
        for alt in ("time", "timestamp", "date", "datetime"):
            if alt in df.columns:
                df = df.rename(columns={alt: "ts"})
                break
    need = {"open", "high", "low", "close"}
    if not need.issubset(df.columns):
        sys.exit(f"CSV needs columns {sorted(need)} (+ optional ts/volume)")
    if "ts" not in df.columns:
        df["ts"] = pd.RangeIndex(len(df))
    return df.reset_index(drop=True)


# --------------------------------------------------------------------------- #
# Maths
# --------------------------------------------------------------------------- #
def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"],
                    (df["high"] - pc).abs(),
                    (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.rolling(n, min_periods=1).mean()


def swing_points(series: np.ndarray, order: int, kind: str) -> np.ndarray:
    """Indices of confirmed swing highs ('high') or lows ('low')."""
    idx = []
    n = len(series)
    for i in range(order, n - order):
        w = series[i - order:i + order + 1]
        # ties allowed: the first bar of an equal-high plateau is the pivot
        left = w[:order]
        if kind == "high" and series[i] == w.max() and series[i] > left.max():
            idx.append(i)
        elif kind == "low" and series[i] == w.min() and series[i] < left.min():
            idx.append(i)
    return np.array(idx, dtype=int)


@dataclass
class Line:
    slope: float        # in log-price per bar
    intercept: float    # log-price at bar 0
    touches: int
    violations: int
    first: int
    last: int

    def at(self, x):
        return np.exp(self.intercept + self.slope * np.asarray(x, dtype=float))


def best_upper_line(highs_log, piv, build_end, tol, min_span, min_touches):
    """
    Try every pair of swing highs as a candidate resistance line. Score =
    touches - 2*violations (bars that poke above the line). Longest / most
    touched line wins.
    """
    best, best_score = None, -1e9
    xs = np.arange(build_end)
    h = highs_log[:build_end]
    for a in range(len(piv)):
        for b in range(a + 1, len(piv)):
            i, j = piv[a], piv[b]
            if j - i < min_span // 2:
                continue
            slope = (highs_log[j] - highs_log[i]) / (j - i)
            icpt = highs_log[i] - slope * i
            line = icpt + slope * xs
            # only look at bars from the first anchor onward
            seg = slice(i, build_end)
            over = (h[seg] - line[seg]) > tol
            viol = int(over.sum())
            touches = int((np.abs(highs_log[piv] - (icpt + slope * piv)) <= tol).sum())
            touches_in = sum(1 for p in piv if p >= i and abs(highs_log[p] - (icpt + slope * p)) <= tol)
            span = piv[piv >= i].max() - i if len(piv) else 0
            last_touch = max([p for p in piv if p >= i and abs(highs_log[p] - (icpt + slope * p)) <= tol], default=j)
            if touches_in < min_touches or last_touch - i < min_span:
                continue
            score = touches_in * 3 - viol * 2 + (last_touch - i) / 20.0
            if score > best_score:
                best_score = score
                best = Line(slope, icpt, touches_in, viol, i, last_touch)
    return best


def lower_parallel(lows_log, upper: Line, build_end, tol, order):
    """
    Lower channel line: same slope as the upper line, shifted down so it sits
    under (almost) all lows since the upper line's first anchor.
    """
    start = upper.first
    xs = np.arange(start, build_end)
    resid = lows_log[start:build_end] - (upper.intercept + upper.slope * xs)
    # robust: use the 2nd-lowest swing low residual so one wick doesn't define it
    piv = swing_points(lows_log[:build_end], order, "low")
    piv = piv[piv >= start]
    if len(piv) == 0:
        return None
    res_piv = lows_log[piv] - (upper.intercept + upper.slope * piv)
    offset = np.sort(res_piv)[0]
    touches = int((np.abs(res_piv - offset) <= tol).sum())
    viol = int((resid < offset - tol).sum())
    return Line(upper.slope, upper.intercept + offset, touches, viol, start, int(piv[np.argmin(res_piv)]))


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #
@dataclass
class Result:
    symbol: str
    timeframe: str
    status: str
    direction: str
    price: float
    upper: float
    lower: float
    pos_in_channel: float      # 0 = lower line, 1 = upper line
    upper_touches: int
    lower_touches: int
    slope_pct_per_100: float
    bars_since_break: int
    width_atr: float
    quality: float             # 0..10 rough confidence
    vol_ratio: float = 1.0     # latest closed-candle volume / 20-bar average
    note: str = ""
    # --- trade idea levels (only for NEAR_LOWER / NEAR_UPPER) ---
    side: str = ""                    # LONG near lower line, SHORT near upper line
    stop: Optional[float] = None
    tp_mid: Optional[float] = None    # middle of the channel
    tp_far: Optional[float] = None    # opposite channel line
    rr_mid: Optional[float] = None    # reward to middle / risk to stop
    trend: str = ""                   # with trend / counter-trend / range
    touching: bool = False            # last candle's wick touched the line
    patterns: str = ""                # candle pattern(s) at the line, e.g. "Hammer (closed candle)"
    cp: Optional[dict] = None         # reversal chart pattern (Double Bottom, Head and Shoulders, ...) if this is a chart-pattern alert
    # --- filled only with --variational ---
    var_listed: Optional[bool] = None
    var_price: Optional[float] = None
    var_basis_pct: Optional[float] = None      # (variational mark - this price) / price
    var_funding_apr: Optional[float] = None    # annualised funding, 0.1095 = 10.95 %
    var_spread_bps: Optional[float] = None
    var_oi_skew: Optional[float] = None        # long OI / (long+short OI)
    # --- filled only with --hyperliquid ---
    hl_funding_apr: Optional[float] = None
    hl_oi_usd: Optional[float] = None
    hl_vol24h_usd: Optional[float] = None


def analyse(df: pd.DataFrame, symbol: str, tf: str, cfg: dict) -> Optional[Result]:
    lb = cfg["lookback"]
    df = df.tail(lb).reset_index(drop=True)
    n = len(df)
    if n < 120:
        return None

    a = float(atr(df).iloc[-1])
    last_close = float(df["close"].iloc[-1])
    tol = cfg["tolerance_atr"] * a / last_close           # ~ in log units
    buf = cfg["breakout_buffer_atr"] * a / last_close

    hi = np.log(df["high"].to_numpy(float))
    lo = np.log(df["low"].to_numpy(float))
    cl = np.log(df["close"].to_numpy(float))

    build_end = n - cfg["ignore_last"]
    piv_h = swing_points(hi[:build_end], cfg["pivot_order"], "high")
    if len(piv_h) < cfg["min_touches"]:
        return None

    up = best_upper_line(hi, piv_h, build_end, tol, cfg["min_span_bars"], cfg["min_touches"])
    if up is None:
        return None
    lw = lower_parallel(lo, up, build_end, tol, cfg["pivot_order"])
    if lw is None or lw.touches < cfg["min_lower_touches"]:
        return None

    x_last = n - 1
    u_now = up.intercept + up.slope * x_last
    l_now = lw.intercept + lw.slope * x_last
    width = u_now - l_now
    width_atr = (np.exp(u_now) - np.exp(l_now)) / a
    if width_atr < cfg["min_channel_atr"] or width <= 0:
        return None

    pos = (cl[-1] - l_now) / width

    # how long has close been outside the line? (walk back from the newest bar)
    xs = np.arange(n)
    u_line = up.intercept + up.slope * xs
    l_line = lw.intercept + lw.slope * xs
    above = cl > u_line + buf
    below = cl < l_line - buf
    if above[-1]:
        status = "BREAKOUT_UP"
        since = int(np.argmin(above[::-1])) if not above.all() else n
    elif below[-1]:
        status = "BREAKDOWN"
        since = int(np.argmin(below[::-1])) if not below.all() else n
    elif pos >= 1 - cfg["near_pct"]:
        status, since = "NEAR_UPPER", 0
    elif pos <= cfg["near_pct"]:
        status, since = "NEAR_LOWER", 0
    else:
        status, since = "INSIDE", 0

    slope_pct = (np.exp(up.slope * 100) - 1) * 100
    flat = cfg["slope_flat_pct_per_100"]
    direction = "FLAT" if abs(slope_pct) < flat else ("DESCENDING" if slope_pct < 0 else "ASCENDING")

    # rough quality score 0..10
    q = min(up.touches, 5) * 1.0 + min(lw.touches, 4) * 0.75
    q -= min(up.violations, 5) * 0.4 + min(lw.violations, 5) * 0.3
    q += min((up.last - up.first) / 100, 2.0)
    q = float(np.clip(q, 0, 10))

    note = ""
    if status in ("BREAKOUT_UP", "BREAKDOWN"):
        if since <= max_age(cfg, tf):
            note = f"fresh: {since + 0} bars ago"
        else:
            note = "older break"
        # break confirmation hint: has price already come back inside?
    side, stop, tp_mid, tp_far, rr, trend, touching = "", None, None, None, None, "", False
    if status in ("NEAR_LOWER", "NEAR_UPPER"):
        U, L, p = float(np.exp(u_now)), float(np.exp(l_now)), float(np.exp(cl[-1]))
        M = (U + L) / 2
        sa = cfg["stop_atr"] * a
        if status == "NEAR_LOWER":
            side, stop, tp_mid, tp_far = "LONG", L - sa, M, U
            risk = p - stop
            rr = (M - p) / risk if risk > 0 else None
            touching = bool(lo[-1] <= l_now + tol)
            trend = {"ASCENDING": "with trend", "DESCENDING": "counter-trend"}.get(direction, "range")
        else:
            side, stop, tp_mid, tp_far = "SHORT", U + sa, M, L
            risk = stop - p
            rr = (p - M) / risk if risk > 0 else None
            touching = bool(hi[-1] >= u_now - tol)
            trend = {"DESCENDING": "with trend", "ASCENDING": "counter-trend"}.get(direction, "range")
        note = ("touching " if touching else "approaching ") + ("lower" if side == "LONG" else "upper") + " line"
    sig = lambda x: None if x is None else float(f"{x:.6g}")
    vol_ratio = 1.0
    if "volume" in df.columns and n > 21:
        base = float(df["volume"].iloc[-21:-1].mean())
        if base > 0:
            vol_ratio = float(df["volume"].iloc[-1:].max()) / base
            if status in ("BREAKOUT_UP", "BREAKDOWN") and since > 0:   # best candle since the break
                vol_ratio = float(df["volume"].iloc[-(since + 1):].max()) / base
    return Result(
        symbol=symbol, timeframe=tf, status=status, direction=direction,
        price=round(float(np.exp(cl[-1])), 6),
        upper=round(float(np.exp(u_now)), 6), lower=round(float(np.exp(l_now)), 6),
        pos_in_channel=round(float(pos), 3),
        upper_touches=up.touches, lower_touches=lw.touches,
        slope_pct_per_100=round(float(slope_pct), 2),
        bars_since_break=since, width_atr=round(float(width_atr), 1),
        quality=round(q, 1), vol_ratio=round(vol_ratio, 2), note=note,
        side=side, stop=sig(stop), tp_mid=sig(tp_mid), tp_far=sig(tp_far),
        rr_mid=None if rr is None else round(float(rr), 2), trend=trend, touching=touching,
    ), (up, lw)


# --------------------------------------------------------------------------- #
# Output helpers
# --------------------------------------------------------------------------- #
def plot_result(df: pd.DataFrame, res: Result, lines, cfg: dict, outdir: Path) -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    up, lw = lines
    d = df.tail(cfg["lookback"]).reset_index(drop=True)
    x = np.arange(len(d))
    fig, ax = plt.subplots(figsize=(12, 6), facecolor="#0b0b0b")
    ax.set_facecolor("#0b0b0b")
    ax.plot(x, d["close"], color="#9aa0a6", lw=0.9)
    ax.vlines(x, d["low"], d["high"], color="#555", lw=0.5)
    xs = np.arange(up.first, len(d))
    ax.plot(xs, up.at(xs), color="#3b6dff", lw=1.8)
    xs2 = np.arange(lw.first, len(d))
    ax.plot(xs2, lw.at(xs2), color="#3b6dff", lw=1.8)
    ax.axvline(len(d) - 1 - cfg["ignore_last"], color="#444", ls=":", lw=0.8)
    ax.set_title(f"{res.symbol} {res.timeframe}  {res.direction} channel  ->  {res.status}",
                 color="white")
    ax.tick_params(colors="#aaa")
    for s in ax.spines.values():
        s.set_color("#333")
    outdir.mkdir(parents=True, exist_ok=True)
    path = outdir / f"{res.symbol.replace('/', '')}_{res.timeframe}_{res.status}.png"
    fig.savefig(path, dpi=110, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    return path


def telegram(text: str, photo: Optional[Path] = None) -> None:
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return
    import requests
    base = f"https://api.telegram.org/bot{token}"
    try:
        if photo:
            with open(photo, "rb") as f:
                requests.post(f"{base}/sendPhoto", data={"chat_id": chat, "caption": text},
                              files={"photo": f}, timeout=20)
        else:
            requests.post(f"{base}/sendMessage", data={"chat_id": chat, "text": text}, timeout=20)
    except Exception as e:  # never let an alert failure kill the scan
        print(f"[telegram error] {e}", file=sys.stderr)


def chart_pattern_alerts(df: pd.DataFrame, res: Result, lines, cfg: dict) -> list[Result]:
    """Perfect Double/Triple Top & Bottom and (Inverse) Head and Shoulders: big gaps between the touches, last touch ON
    the channel line, a candle pattern confirming there, small stop just beyond the last touch."""
    import chartpatterns as CP
    if res.quality < cfg["min_quality"] or res.status not in ("NEAR_LOWER", "NEAR_UPPER"):
        return []
    up, lw = lines
    d = df.tail(cfg["lookback"]).reset_index(drop=True)
    n = len(d)
    xs = np.arange(n)
    a = float(atr(d).iloc[-1])
    zone = "lower" if res.status == "NEAR_LOWER" else "upper"           # the zone the price is in right now
    ln = lw.at(xs) if zone == "lower" else up.at(xs)
    width_now = float(up.at(n - 1) - lw.at(n - 1))
    pats = res.patterns or find_patterns(df, res, cfg)                  # candle confirmation at the line
    if not pats:
        return []
    info = CP.find(d["high"].to_numpy(float), d["low"].to_numpy(float), d["close"].to_numpy(float), ln, a, zone,
                   order=cfg["cp_order"], min_gap=cfg["cp_min_gap"], loc_tol=cfg["near_pct"] * width_now)
    if (not info or info["status"] != "forming" or info["rr"] is None or info["rr"] < cfg["cp_min_rr"]
            or info["risk_pct"] > cfg["cp_max_stop_pct"]):
        return []
    side = "LONG" if zone == "lower" else "SHORT"
    trend = {"ASCENDING": "with trend" if side == "LONG" else "counter-trend",
             "DESCENDING": "with trend" if side == "SHORT" else "counter-trend"}.get(res.direction, "range")
    sg = lambda x: float(f"{x:.6g}")
    return [replace(res, side=side, stop=sg(info["stop"]), tp_mid=sg(info["target"]), tp_far=sg(info["target2"]),
                    rr_mid=info["rr"], trend=trend, touching=False, patterns=pats, cp=info,
                    note=f"{info['name']} + {pats.split(' (')[0]}")]


PATTERN_RANK = ["Morning Star", "Evening Star", "Three White Soldiers", "Three Black Crows",
                "Bullish Engulfing", "Bearish Engulfing", "Piercing Line", "Dark Cloud Cover",
                "Hammer", "Shooting Star", "Hanging Man", "Inverted Hammer", "Dragonfly Doji", "Gravestone Doji",
                "Bullish Harami Cross", "Bearish Harami Cross", "Bullish Harami", "Bearish Harami",
                "Tweezer Bottom", "Tweezer Top"]


def find_patterns(df: pd.DataFrame, res: Result, cfg: dict) -> str:
    """Candle patterns matching the zone (lower line -> bullish, upper line -> bearish).
    Looks at the last CLOSED candle(s) and, if far enough along, the candle forming right now."""
    import patterns as P
    zone = "lower" if res.status == "NEAR_LOWER" else "upper" if res.status == "NEAR_UPPER" else None
    if zone is None or len(df) < 20:
        return ""
    a = float(atr(df).iloc[-1])
    avg_body = float((df["close"] - df["open"]).abs().tail(14).mean())
    tol = 0.15 * a
    closed = [(r.open, r.high, r.low, r.close) for r in df.tail(3).itertuples()]
    found: list[tuple[str, str]] = [(n, "closed candle") for n in P.detect(closed, zone, avg_body, tol)]
    f = df.attrs.get("forming")
    if f and f["elapsed"] >= cfg["pattern_min_elapsed"]:
        live = closed[-2:] + [(f["o"], f["h"], f["l"], f["c"])]
        for n in P.detect(live, zone, avg_body, tol):
            if n not in [x for x, _ in found]:
                found.append((n, f"forming now, {f['elapsed'] * 100:.0f}% done - may still change"))
    rank = lambda n: PATTERN_RANK.index(n) if n in PATTERN_RANK else 99
    found.sort(key=lambda x: rank(x[0]))
    return "; ".join(f"{n} ({w})" for n, w in found[:2])


def plot_setup(df: pd.DataFrame, res: Result, lines, cfg: dict, outdir: Path, bars: int = 140) -> Path:
    """TradingView-style picture: candles, channel lines, entry / stop / target boxes."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    up, lw = lines
    d = df.tail(cfg["lookback"]).reset_index(drop=True)
    n = len(d)
    f = df.attrs.get("forming")
    first = max(0, n - bars)
    if res.cp:                                         # make sure the whole pattern is visible
        first = max(0, min(first, min(p[0] for p in res.cp["points"]) - 12))
    ext = 16                                          # empty room on the right for the R/R boxes
    x_end = n + ext
    fig, ax = plt.subplots(figsize=(11, 6.2), facecolor="#0b0b0b")
    ax.set_facecolor("#0b0b0b")
    up_c, dn_c = "#26a69a", "#ef5350"
    for i in range(first, n):
        o, h, l, c = d.open[i], d.high[i], d.low[i], d.close[i]
        col = up_c if c >= o else dn_c
        ax.vlines(i, l, h, color=col, lw=0.9)
        ax.add_patch(Rectangle((i - 0.32, min(o, c)), 0.64, max(abs(c - o), (h - l) * 0.01), color=col))
    if f:                                              # forming candle: outlined only
        col = up_c if f["c"] >= f["o"] else dn_c
        ax.vlines(n, f["l"], f["h"], color=col, lw=0.9)
        ax.add_patch(Rectangle((n - 0.32, min(f["o"], f["c"])), 0.64, max(abs(f["c"] - f["o"]), (f["h"] - f["l"]) * 0.01),
                               fill=False, edgecolor=col, lw=1.2, ls="--"))
    xs = np.arange(max(up.first, first), x_end)
    ax.plot(xs, up.at(xs), color="#3b6dff", lw=1.8)
    xs2 = np.arange(max(lw.first, first), x_end)
    ax.plot(xs2, lw.at(xs2), color="#3b6dff", lw=1.8)

    entry = res.cp["entry"] if res.cp else (f["c"] if f else float(d.close[n - 1]))
    x0 = n + 1
    if res.cp:                                         # pattern points, neckline, target
        pts = res.cp["points"]
        ax.scatter([p[0] for p in pts], [p[1] for p in pts], s=38, facecolors="none", edgecolors="#ffd54f", zorder=5)
        (xa, ya), (xb, yb) = res.cp["neck_pts"]
        ax.plot([xa, x_end - 4], [ya, ya + (yb - ya) * (x_end - 4 - xa) / max(xb - xa, 1)],
                color="#ffd54f", lw=1.2, ls="--")
        ax.text(xa, ya, " neckline", color="#ffd54f", fontsize=8, va="bottom")
    if res.side and res.stop and res.tp_mid:
        ax.axhline(entry, color="#ef5350", ls=":", lw=0.9)
        risk_lo, risk_hi = sorted((entry, res.stop))
        rew_lo, rew_hi = sorted((entry, res.tp_mid))
        ax.add_patch(Rectangle((x0, risk_lo), ext - 3, risk_hi - risk_lo, color="#ef5350", alpha=0.22))
        ax.add_patch(Rectangle((x0, rew_lo), ext - 3, rew_hi - rew_lo, color="#26a69a", alpha=0.22))
        ax.text(x0 + 0.3, res.stop, f"SL {res.stop:g}", color="#ef9a9a", fontsize=8,
                va="bottom" if res.side == "SHORT" else "top")
        ax.text(x0 + 0.3, res.tp_mid, f"TP1 {res.tp_mid:g}  (RR {res.rr_mid:g})", color="#80cbc4", fontsize=8,
                va="top" if res.side == "SHORT" else "bottom")
    if res.patterns:
        on_live = bool(f) and "forming" in res.patterns.split("; ")[0]
        xi = n if on_live else n - 1
        if on_live:
            y = f["h"] if res.side == "SHORT" else f["l"]
        else:
            y = float(d.high[n - 1]) if res.side == "SHORT" else float(d.low[n - 1])
        ax.annotate(res.patterns.split(" (")[0], xy=(xi, y), xytext=(n - 22, y),
                    color="white", fontsize=9, ha="right", va="center",
                    arrowprops=dict(arrowstyle="->", color="white", lw=1.0))
    lo_v = min(float(d.low[first:].min()), res.stop or 1e18)
    hi_v = max(float(d.high[first:].max()), res.stop or 0)
    pad = (hi_v - lo_v) * 0.05
    ax.set_xlim(first - 1, x_end)
    ax.set_ylim(lo_v - pad, hi_v + pad)
    icon = "LONG" if res.side == "LONG" else "SHORT"
    label = f"{res.cp['name']} + {res.patterns.split(' (')[0]}" if res.cp else (res.patterns or res.note)
    ax.set_title(f"{res.symbol.split('/')[0]}  {res.timeframe}  {icon} idea  |  {label}",
                 color="white", fontsize=11, loc="left")
    ax.tick_params(colors="#aaa", labelsize=8)
    ax.yaxis.tick_right()
    for s_ in ax.spines.values():
        s_.set_color("#333")
    outdir.mkdir(parents=True, exist_ok=True)
    tag = (res.cp["name"].replace(" ", "") + "_" + res.patterns.split(" (")[0].replace(" ", "")) if res.cp else (res.side or res.status)
    path = outdir / f"{res.symbol.split('/')[0]}_{res.timeframe}_{tag}.png"
    fig.savefig(path, dpi=100, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    return path


def fmt_short(r: Result) -> str:
    if r.cp:
        coin = r.symbol.split("/")[0]
        return (f"{'🟢 LONG ' if r.side == 'LONG' else '🔴 SHORT'} {coin} {r.timeframe} | {r.cp['name']} "
                f"+ {r.patterns.split(' (')[0]} | SL {r.stop:g} | TP1 {r.tp_mid:g} | RR {r.rr_mid:g}")
    if r.side:
        coin = r.symbol.split("/")[0]
        s = (f"{'🟢 LONG ' if r.side == 'LONG' else '🔴 SHORT'} {coin} {r.timeframe} | px {r.price:g} | "
             f"SL {r.stop:g} | TP1 {r.tp_mid:g} | TP2 {r.tp_far:g} | RR {r.rr_mid:g} | "
             f"{r.trend}{', touching' if r.touching else ''} | q{r.quality:g}")
        if r.hl_funding_apr is not None:
            s += f" | fund {r.hl_funding_apr * 100:.0f}%/yr"
        return s
    arrow = {"BREAKOUT_UP": "🟢 UP  ", "BREAKDOWN": "🔴 DOWN"}.get(r.status, "🟡")
    d = {"DESCENDING": "desc", "ASCENDING": "asc", "FLAT": "flat"}.get(r.direction, "")
    s = f"{arrow} {r.symbol.split('/')[0]} {r.timeframe} {d} | px {r.price:g} | q{r.quality:g}"
    if r.vol_ratio and r.vol_ratio >= 1.5:
        s += f" | vol x{r.vol_ratio:g}"
    if r.hl_funding_apr is not None:
        s += f" | fund {r.hl_funding_apr * 100:.0f}%/yr"
    return s


def send_digest(lines: list[str]) -> None:
    """One message (split only if longer than Telegram's 4096-char limit)."""
    if not lines:
        return
    head = f"Trendline scan: {len(lines)} new signal(s)\n"
    chunk = head
    for ln in lines:
        if len(chunk) + len(ln) + 1 > 3800:
            telegram(chunk.rstrip())
            chunk = ""
        chunk += ln + "\n"
    telegram(chunk.rstrip())


def enrich_variational(res: Result, listings: dict) -> None:
    import variational as v
    L = listings.get(v.base_of(res.symbol))
    res.var_listed = L is not None
    if L is None:
        return
    res.var_price = round(L.mark_price, 6)
    if res.price:
        res.var_basis_pct = round((L.mark_price - res.price) / res.price * 100, 3)
    res.var_funding_apr = None if L.funding_apr is None else round(L.funding_apr, 4)
    res.var_spread_bps = None if L.spread_bps_1k is None else round(L.spread_bps_1k, 1)
    tot = L.long_oi + L.short_oi
    res.var_oi_skew = round(L.long_oi / tot, 2) if tot > 0 else None


def telegram_test() -> int:
    """Send one test message and say plainly what happened (never prints the token)."""
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token:
        print("TEST FAILED: secret TELEGRAM_BOT_TOKEN is missing or empty in GitHub.")
        return 1
    if not chat:
        print("TEST FAILED: secret TELEGRAM_CHAT_ID is missing or empty in GitHub.")
        return 1
    import requests
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          data={"chat_id": chat, "text": "Scanner connected. Test message OK."}, timeout=20)
    except Exception as e:
        print(f"TEST FAILED: could not reach Telegram ({type(e).__name__}).")
        return 1
    try:
        desc = r.json().get("description", "")
    except Exception:
        desc = r.text[:200]
    if r.ok:
        print("TEST OK: message sent. Check Telegram.")
        return 0
    print(f"TEST FAILED: Telegram said HTTP {r.status_code}: {desc}")
    if r.status_code == 401:
        print("-> token is wrong or was revoked. Copy the newest token from @BotFather.")
    elif r.status_code == 400:
        print("-> chat id is wrong, or you have not pressed Start on your bot yet.")
    return 1


def fmt_alert(r: Result) -> str:
    arrow = {"BREAKOUT_UP": "🟢", "BREAKDOWN": "🔴"}.get(r.status, "🟡")
    if r.cp:
        c = r.cp
        long_ = r.side == "LONG"
        head = f"{'🟢 LONG' if long_ else '🔴 SHORT'} idea (chart pattern + candle): {r.symbol} {r.timeframe}"
        where = "lower" if long_ else "upper"
        gaps = " and ".join(str(g) for g in c["gaps"])
        msg = (f"{head}\n{c['name']} ending at the {where} channel line - touches {gaps} bars apart (span {c['span']} bars)\n"
               f"Candle confirmation: {r.patterns}\n"
               f"entry ~{r.price} | stop {r.stop} ({c['risk_pct']}% away) | TP1 neckline {r.tp_mid} | TP2 measured move {r.tp_far} | "
               f"R:R to TP1 {r.rr_mid}\n"
               f"{r.direction} channel, {r.trend} | touches {r.upper_touches}/{r.lower_touches} | quality {r.quality}/10")
    elif r.side:
        msg = (f"{'🟢 LONG' if r.side == 'LONG' else '🔴 SHORT'} idea: {r.symbol} {r.timeframe} "
               f"({r.direction} channel, {r.trend})\n"
               f"{r.note} | price {r.price} | lower {r.lower} | upper {r.upper}\n"
               f"stop {r.stop} | target1 (middle) {r.tp_mid} | target2 {r.tp_far} | R:R {r.rr_mid}\n"
               f"touches {r.upper_touches}/{r.lower_touches} | quality {r.quality}/10")
        if r.patterns:
            msg += f"\nCandle: {r.patterns}"
    else:
        msg = (f"{arrow} {r.symbol} {r.timeframe}: {r.status} of {r.direction} channel\n"
               f"price {r.price} | upper {r.upper} | lower {r.lower}\n"
               f"touches {r.upper_touches}/{r.lower_touches} | quality {r.quality}/10 | vol x{r.vol_ratio} | {r.note}")
    if r.hl_vol24h_usd is not None:
        f = "n/a" if r.hl_funding_apr is None else f"{r.hl_funding_apr * 100:.1f}%/yr"
        msg += (f"\nHyperliquid: funding {f} | OI ${(r.hl_oi_usd or 0) / 1e6:.1f}M | "
                f"24h vol ${(r.hl_vol24h_usd or 0) / 1e6:.1f}M")
    if r.var_listed is True:
        f = "n/a" if r.var_funding_apr is None else f"{r.var_funding_apr * 100:.1f}%/yr"
        msg += (f"\nVariational: listed | mark {r.var_price} | funding {f} | "
                f"spread {r.var_spread_bps}bps | long OI {r.var_oi_skew}")
    elif r.var_listed is False:
        msg += "\nVariational: NOT listed"
    return msg


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
_BTC_STATS = None


def btc_history_line(r: Result) -> str:
    """How this kind of setup worked on BTC in the past (from btc_study/stats.json, made by btc_study.py)."""
    global _BTC_STATS
    if _BTC_STATS is None:
        try:
            _BTC_STATS = json.loads((HERE / "btc_study" / "stats.json").read_text())
        except Exception:
            _BTC_STATS = {}
    st = (_BTC_STATS.get("stats") or {}).get(r.timeframe)
    if not st or not r.side:
        return ""
    # a chart-pattern alert is a candle confirmation at the line, so its history is the candle pattern's history
    kind, names = "candle", [x.split(" (")[0] for x in r.patterns.split("; ")] if r.patterns else []
    entry, label = None, ""
    for nm in names + ["ANY"]:
        e = st.get(f"{kind}|{nm}|{r.side}")
        if e and e.get("channel", {}).get("all", {}).get("n", 0) >= 30:
            entry, label = e, nm
            break
    if entry is None:
        return f"\n📚 BTC history ({r.timeframe}): too few past cases of this setup to say anything."
    a = entry["channel"]["all"]
    b = entry.get("pct2", {}).get("all", {})
    rec = entry["channel"].get("recent", {})
    line = (f"\n📚 BTC history ({r.timeframe}, {label if label != 'ANY' else 'any pattern'} {r.side}, "
            f"{_BTC_STATS.get('info', {}).get(r.timeframe, {}).get('from', '?')[:4]}-now): "
            f"{a['n']} past trades. To channel middle: win {a['win']:.0f}%, avg {a['avg']:+.2f}% per trade after costs")
    if b.get("n"):
        line += f" | +2%/-0.5%: win {b['win']:.0f}%, avg {b['avg']:+.2f}%"
    if rec.get("n", 0) >= 10:
        line += f" | last 3y (channel): avg {rec['avg']:+.2f}% ({rec['n']} trades)"
    return line + "\n(history is not a promise; negative avg = it lost money on average)"


def is_btc(r: Result) -> bool:
    return r.symbol.split("/")[0] in ("BTC", "XBT")


def btc_text(r: Result) -> str:
    return "₿ BTC SIGNAL (separate)\n" + fmt_alert(r) + btc_history_line(r)


TF_PERIOD_MIN = {"3m": 15, "5m": 15, "15m": 15, "30m": 30, "1h": 60, "2h": 120, "4h": 240, "1d": 240}


def due_timeframes(cfg: dict, seen: dict, now: float) -> list:
    """Timeframes whose turn has come: 5m/15m every ~15 min, 30m every 30, 1h hourly, 2h every 2h, 4h and 1d every 4h."""
    return [tf for tf in cfg["timeframes"] if now - seen.get("LAST|" + tf, 0) >= TF_PERIOD_MIN.get(tf, 60) * 60 * 0.85]


BTC_SNAPSHOT_TFS = ["5m", "15m", "30m", "1h", "2h", "4h", "1d"]


def btc_snapshot(cfg: dict, args) -> None:
    """One separate message: where BTC stands in the channel on EVERY timeframe + any live setup with its history."""
    import hyperliquid as hl
    lines, setups = [], []
    for tf in BTC_SNAPSHOT_TFS:
        try:
            df = hl.fetch_candles("BTC", tf, cfg["lookback"])
        except Exception as e:
            lines.append(f"{tf}: no data ({e})")
            continue
        time.sleep(float(getattr(args, "hl_delay", 1.0)))
        out = analyse(df, "BTC/USDC", tf, cfg)
        if out is None:
            lines.append(f"{tf}: no clear channel")
            continue
        res, lines_ = out
        pos = f"{res.pos_in_channel * 100:.0f}% up the channel"
        if res.side:
            res.patterns = find_patterns(df, res, cfg)
            tag = f"{res.status} -> {res.side} zone"
            if res.patterns:
                tag += f", candle: {res.patterns.split(' (')[0]}"
            lines.append(f"{tf}: {res.direction} | {pos} | {tag} | stop {res.stop} / mid {res.tp_mid} (R:R {res.rr_mid})")
            if res.patterns and res.quality >= cfg["min_quality"]:
                setups.append(res)
        else:
            lines.append(f"{tf}: {res.direction} | {pos} | {res.status}")
        if tf in cfg["cp_timeframes"]:
            for c_ in chart_pattern_alerts(df, res, lines_, cfg):
                lines.append(f"   chart pattern: {c_.cp['name']} + {c_.patterns.split(' (')[0]} {c_.side}, neckline {c_.cp['neck']:.6g}")
                setups.append(c_)
    price = None
    try:
        price = hl.load_universe().get("BTC").mark_price
    except Exception:
        pass
    msg = "₿ BTC snapshot - every timeframe" + (f" | price {price:,.1f}" if price else "") + "\n" + "\n".join(lines)
    if setups:
        msg += "\n\nSetups on the line right now:"
        for r in setups:
            what = r.cp["name"] if r.cp else r.patterns.split(" (")[0]
            msg += f"\n• {r.timeframe} {r.side} - {what}" + btc_history_line(r).replace("\n", " ")
    else:
        msg += "\n\nNo candle/chart-pattern setup at a channel line on BTC right now."
    print(msg)
    telegram(msg[:4000])


def scan_once(cfg, ex, args, seen: dict) -> list[Result]:
    results = []
    jobs = []
    listings = None
    if getattr(args, "variational", False) or getattr(args, "var_only", False) or getattr(args, "var_top", 0):
        import variational as v
        try:
            listings = v.load_listings()          # one call per scan (API limit: 10 / 10 s)
        except Exception as e:
            print(f"[variational] stats unavailable, continuing without: {e}", file=sys.stderr)
    if listings and getattr(args, "var_top", 0):
        wanted = set(v.top_bases(listings, args.var_top))
        syms = [s for s in cfg["symbols"] if v.base_of(s) in wanted]
        # extend with top Variational markets that Bybit also lists
        try:
            ex.load_markets()
            for b in v.top_bases(listings, args.var_top):
                s = f"{b}/USDT"
                if s in ex.markets and s not in syms:
                    syms.append(s)
        except Exception as e:
            print(f"[variational] could not extend universe: {e}", file=sys.stderr)
        cfg = dict(cfg, symbols=syms)
    if listings and getattr(args, "var_only", False):
        import variational as v
        cfg = dict(cfg, symbols=[s for s in cfg["symbols"] if v.base_of(s) in listings])
    hl_ctx = {}
    if args.csv:
        jobs.append((args.csv_symbol, args.csv_tf, load_csv(args.csv)))
    elif getattr(args, "hyperliquid", 0) or getattr(args, "hl_coins", None):
        import hyperliquid as hl
        try:
            hl_ctx = hl.load_universe()
        except Exception as e:
            print(f"[hyperliquid] universe unavailable: {e}", file=sys.stderr)
        coins = args.hl_coins or hl.top_coins(hl_ctx, args.hyperliquid, args.hl_min_volume)
        delay = float(getattr(args, "hl_delay", 1.0))
        print(f"[hyperliquid] scanning {len(coins)} coins x {len(cfg['timeframes'])} timeframes: {' '.join(coins)}")
        for coin in coins:
            for tf in cfg["timeframes"]:
                try:
                    df = hl.fetch_candles(coin, tf, cfg["lookback"])
                    jobs.append((f"{coin}/USDC", tf, df))
                except Exception as e:
                    print(f"[skip] {coin} {tf}: {e}", file=sys.stderr)
                time.sleep(delay)
    else:
        for sym in cfg["symbols"]:
            for tf in cfg["timeframes"]:
                try:
                    jobs.append((sym, tf, fetch_ohlcv(ex, sym, tf, cfg["lookback"])))
                except Exception as e:
                    print(f"[skip] {sym} {tf}: {e}", file=sys.stderr)

    if not jobs and not args.csv:
        print("ERROR: no candle data could be downloaded (exchange blocked or down?)", file=sys.stderr)
        args.failed = True
    digest: list = []
    queue: list = []
    fresh: list = []
    pro_sigs: list = []
    ema_sigs: list = []
    ptp_sigs: list = []
    ptp2_sigs: list = []
    ptp3_sigs: list = []
    ptp_stats = {"checked": 0, "rsi_pass": 0, "ge70": 0, "ge80": 0, "ge90": 0, "max_c1": 0.0}
    t5_sigs: list = []                                      # 5 MIN TEST PHASE: THH Pro signals on 3m (extra scan, no alerts) and 5m
    if getattr(args, "paper", False) and hl_ctx and getattr(args, "hyperliquid", 0):
        try:
            import hyperliquid as _hl3
            import proindicator as _PI3
            t0_ = time.time()
            for coin3 in _hl3.top_coins(hl_ctx, 80, 0.0):
                try:
                    df3 = _hl3.fetch_candles(coin3, "3m", 300)
                    sg_ = _PI3.latest_signal(df3, "3m")
                    if sg_:
                        k_ = f"PRO|{coin3}/USDC|3m|{sg_['bar_ts']}"
                        if k_ not in seen:
                            seen[k_] = time.time()
                            sg_["coin"] = coin3
                            t5_sigs.append(sg_)
                except Exception as e:
                    print(f"[3m] skip {coin3}: {e}", file=sys.stderr)
                time.sleep(float(getattr(args, "hl_delay", 1.0)))
            print(f"[3m] scanned in {time.time() - t0_:.0f}s, {len(t5_sigs)} new THH Pro signal(s)")
        except Exception as e:
            print(f"[3m] extra scan failed: {e}", file=sys.stderr)
    smc_sigs: list = []                                     # SMC 5-STEP MODEL test (phase 1): only scanned while a New York time window is open
    smc_stats: dict = {}
    smcb_sigs: list = []                                    # SMC PHASE 2 (24h crypto): same rules, scanned around the clock
    smcb_stats: dict = {}
    if getattr(args, "paper", False) and hl_ctx and getattr(args, "hyperliquid", 0):
        try:
            import hyperliquid as _hlS
            import smcmodel as _SMC
            act_ = _SMC.in_active_period(int(time.time() * 1000))
            t0_ = time.time()
            for coinS in _hlS.top_coins(hl_ctx, 40, 0.0):
                try:
                    d15_ = _hlS.fetch_candles(coinS, _SMC.BIAS_TF[0], 300)      # bias (1h)
                    time.sleep(float(getattr(args, "hl_delay", 1.0)))
                    d5_ = _hlS.fetch_candles(coinS, _SMC.ZONE_TF[0], 300)       # zones (30m)
                    time.sleep(float(getattr(args, "hl_delay", 1.0)))
                    d1_ = _hlS.fetch_candles(coinS, _SMC.CONF_TF[0], 300)       # confirmation (15m)
                    if act_:
                        smc_stats["smc_coins"] = smc_stats.get("smc_coins", 0) + 1
                        for sg_ in _SMC.smc_signals(coinS, d15_, d5_, d1_, smc_stats):
                            if sg_["key"] in seen:
                                continue
                            seen[sg_["key"]] = time.time()
                            smc_sigs.append(sg_)
                    try:                                                         # phase 2 must never disturb phase 1
                        smcb_stats["smc_coins"] = smcb_stats.get("smc_coins", 0) + 1
                        for sg_ in _SMC.smc_signals(coinS, d15_, d5_, d1_, smcb_stats, mode="24h"):
                            if sg_["key"] in seen:
                                continue
                            seen[sg_["key"]] = time.time()
                            smcb_sigs.append(sg_)
                    except Exception as e:
                        print(f"[smc2] skip {coinS}: {e}", file=sys.stderr)
                except Exception as e:
                    print(f"[smc] skip {coinS}: {e}", file=sys.stderr)
                time.sleep(float(getattr(args, "hl_delay", 1.0)))
            print(f"[smc] scanned in {time.time() - t0_:.0f}s, {len(smc_sigs)} new setup(s)" + ("" if act_ else " (phase 1 outside its time windows, not evaluated)"))
            print(f"[smc2] phase 2 (24h): {len(smcb_sigs)} new setup(s)")
        except Exception as e:
            print(f"[smc] scan failed: {e}", file=sys.stderr)
    orb_sigs: list = []                                     # 15 MINUTES CANDLE NEW YORK TESTING: scanned only after 9:45 New York time
    orb_stats: dict = {}
    orbg_sigs: list = []                                    # NEW YORK CANDLE GOLD ONLY: same rules, only xyz:GOLD, own de-duplication keys
    orbg_stats: dict = {}
    if getattr(args, "paper", False) and hl_ctx and getattr(args, "hyperliquid", 0):
        try:
            import hyperliquid as _hlO
            import nyorb as _ORB
            try:                                                 # gold / silver / FX / indices / stocks (Hyperliquid "xyz" dex); prices for the paper engine
                args._xyz_ctx = _hlO.load_dex_universe("xyz")
            except Exception as e:
                args._xyz_ctx = {}
                print(f"[orb] xyz markets unavailable: {e}", file=sys.stderr)
            if _ORB.in_active_period(int(time.time() * 1000)):
                t0_ = time.time()
                orb_coins_ = list(_hlO.top_coins(hl_ctx, 40, 0.0)) + [f"xyz:{c_}" for c_ in _ORB.XYZ_COINS if f"xyz:{c_}" in args._xyz_ctx]
                for coinO in orb_coins_:
                    try:
                        d5o_ = _hlO.fetch_candles(coinO, "5m", 300)
                        pxo_ = "orbx" if ":" in coinO else "orb"
                        orb_stats[pxo_ + "_coins"] = orb_stats.get(pxo_ + "_coins", 0) + 1
                        for sg_ in _ORB.orb_signals(coinO, d5o_, orb_stats):
                            if sg_["key"] in seen:
                                continue
                            seen[sg_["key"]] = time.time()
                            orb_sigs.append(sg_)
                        if coinO == "xyz:GOLD":
                            orbg_stats["orbg_coins"] = orbg_stats.get("orbg_coins", 0) + 1
                            for sg_ in _ORB.orb_signals(coinO, d5o_, orbg_stats, px="orbg"):
                                kg_ = sg_["key"].replace("NYORB|", "NYORBG|", 1)
                                if kg_ in seen:
                                    continue
                                seen[kg_] = time.time()
                                orbg_sigs.append(dict(sg_, key=kg_))
                    except Exception as e:
                        print(f"[orb] skip {coinO}: {e}", file=sys.stderr)
                    time.sleep(float(getattr(args, "hl_delay", 1.0)))
                print(f"[orb] scanned {len(orb_coins_)} markets in {time.time() - t0_:.0f}s, {len(orb_sigs)} new retest entry(ies)")
            else:
                print("[orb] outside 9:45-16:30 New York time - not scanned")
        except Exception as e:
            print(f"[orb] scan failed: {e}", file=sys.stderr)
    for sym, tf, df in jobs:
        if getattr(args, "paper", False) and hl_ctx:       # PRO INDICATOR paper test (separate from alerts)
            try:
                import proindicator as PI
                sg = PI.latest_signal(df, tf)
                if sg:
                    pkey = f"PRO|{sym}|{tf}|{sg['bar_ts']}"
                    if pkey not in seen:
                        seen[pkey] = time.time()
                        sg["coin"] = sym.split("/")[0]
                        pro_sigs.append(sg)
                        import ema21pro as _EMR
                        import protest as PT
                        ptp_stats["checked"] += 1
                        if _EMR.rsi_ok(sg):
                            ptp_stats["rsi_pass"] += 1
                            try:
                                c1_ = PT.c1_for_signal(df, sg["i"], sg["side"], sg["coin"], tf)["c1"]
                            except Exception:
                                c1_ = 0.0
                            ptp2_sigs.append(dict(sg))
                            ptp_stats["max_c1"] = max(ptp_stats["max_c1"], c1_)
                            for th_ in (70, 80, 90):
                                if c1_ >= th_:
                                    ptp_stats[f"ge{th_}"] += 1
                            if c1_ >= PT.MIN_C1:
                                ptp_sigs.append(dict(sg, c1=c1_))
            except Exception as e:
                print(f"[pro] signal check failed for {sym} {tf}: {e}", file=sys.stderr)
            try:                                              # PRO TESTING PHASE 3: TC lines == main Entry/TP/SL lines
                import proindicator as PI3
                sg3 = PI3.latest_signal(df, tf, matched=True)
                if sg3:
                    k3 = f"PRO3|{sym}|{tf}|{sg3['bar_ts']}"
                    if k3 not in seen:
                        seen[k3] = time.time()
                        sg3["coin"] = sym.split("/")[0]
                        ptp3_sigs.append(sg3)
            except Exception as e:
                print(f"[pro3] signal check failed for {sym} {tf}: {e}", file=sys.stderr)
            try:
                import ema21pro as EM
                sg = EM.latest_signal(df, tf)
                if sg:
                    ekey = f"EMA|{sym}|{tf}|{sg['bar_ts']}"
                    if ekey not in seen:
                        seen[ekey] = time.time()
                        sg["coin"] = sym.split("/")[0]
                        try:                                   # ATR14 of the signal candle, for the TP1 ONLY test
                            import proindicator as _PIa
                            sg["atr"] = float(_PIa.compute(df).atr14.iloc[len(df) - 1 - sg["age"]])
                        except Exception:
                            sg["atr"] = None
                        ema_sigs.append(sg)
            except Exception as e:
                print(f"[ema] signal check failed for {sym} {tf}: {e}", file=sys.stderr)
        out = analyse(df, sym, tf, cfg)
        if out is None:
            continue
        res, lines = out
        if listings is not None:
            enrich_variational(res, listings)
        if hl_ctx:
            c = hl_ctx.get(sym.split("/")[0])
            if c is not None:
                res.hl_funding_apr = None if c.funding_apr is None else round(c.funding_apr, 4)
                res.hl_oi_usd, res.hl_vol24h_usd = round(c.open_interest_usd), round(c.day_volume_usd)
        if res.side:
            res.patterns = find_patterns(df, res, cfg)
        results.append(res)
        mode = getattr(args, "mode", None) or cfg.get("mode", "bounce")
        brk_ok = (res.status in ("BREAKOUT_UP", "BREAKDOWN")
                  and res.bars_since_break <= max_age(cfg, res.timeframe)
                  and res.quality >= cfg["min_quality"]
                  and (not cfg["volume_confirm"] or res.vol_ratio >= cfg["volume_mult"]))
        bnc_ok = (res.status in ("NEAR_LOWER", "NEAR_UPPER")
                  and res.quality >= cfg["min_quality"]
                  and res.rr_mid is not None and res.rr_mid >= cfg["min_rr"]
                  and (not getattr(args, "patterns", False) or bool(res.patterns)))
        is_signal = (brk_ok and mode in ("breakout", "all")) or (bnc_ok and mode in ("bounce", "all"))
        photo = None
        if args.plot and (is_signal or not args.only_signals):
            photo = plot_result(df, res, lines, cfg, HERE / "charts")
        pnames = ",".join(sorted(x.split(" (")[0] for x in res.patterns.split("; "))) if res.patterns else ""
        key = f"{sym}|{tf}|{res.status}|{pnames}"
        if getattr(args, "chart_patterns", False) and tf in cfg["cp_timeframes"]:
            for cres in chart_pattern_alerts(df, res, lines, cfg):
                ckey = f"CP|{sym}|{tf}|{cres.cp['name']}"
                if time.time() - seen.get(ckey, 0) > cfg["dedupe_hours"].get(tf, 24) * 3600:
                    seen[ckey] = time.time()
                    queue.append((cres.quality, cres, df, lines))
        ttl = cfg["dedupe_hours"].get(res.timeframe, 24) * 3600 if res.side else 86400
        if is_signal and time.time() - seen.get(key, 0) > ttl:   # alert once per ttl window
            seen[key] = time.time()
            fresh.append(res)
            if getattr(args, "digest", False):
                digest.append((res.quality, fmt_short(res)))
            elif getattr(args, "patterns", False):
                queue.append((res.quality, res, df, lines))      # sent below: one message + chart each
            else:
                telegram(fmt_alert(res), photo)
    if queue:
        queue.sort(key=lambda x: (not is_btc(x[1]), -x[0]))   # BTC first (outside the cap), then best channels first
        # one chart per coin per cooldown window (default 24h): once a coin's chart was sent, no more charts for that coin
        cool = float(cfg.get("coin_cooldown_hours", 24)) * 3600
        if cool > 0:
            picked, taken, skipped = [], set(), 0
            for item in queue:
                coin = item[1].symbol.split("/")[0]
                if coin in taken or time.time() - seen.get("COIN|" + coin, 0) < cool:
                    skipped += 1
                    continue
                taken.add(coin)
                picked.append(item)
            if skipped:
                print(f"[cooldown] {skipped} alert(s) not sent: that coin already got a chart in the last {cool / 3600:g}h")
            queue = picked
        cap = int(getattr(args, "max_alerts", 20))
        n_btc = sum(1 for x in queue if is_btc(x[1]))
        cap += n_btc
        for q, r, d_, ln in queue[:cap]:
            pic = None
            try:
                pic = plot_setup(d_, r, ln, cfg, HERE / "charts")
            except Exception as e:                           # a chart problem must never block the alert
                print(f"[chart error] {r.symbol} {r.timeframe}: {e}", file=sys.stderr)
            telegram(btc_text(r) if is_btc(r) else fmt_alert(r), pic)
            seen["COIN|" + r.symbol.split("/")[0]] = time.time()
            time.sleep(1.2)                                   # Telegram allows ~1 message / second / chat
        rest = queue[cap:]
        if rest:
            telegram(f"{len(rest)} more setup(s) not sent as separate messages:\n" +
                     "\n".join(fmt_short(r) for _, r, _, _ in rest[:25]))
    if digest:
        digest.sort(reverse=True)               # best-quality channels first
        send_digest([ln for _, ln in digest])
    args._signals, args._hl_ctx = fresh, hl_ctx     # used by the paper-trading step
    args._pro_signals, args._ema_signals = pro_sigs, ema_sigs
    args._ptp_signals, args._ptp_signals_stats = ptp_sigs, ptp_stats
    args._ptp2_signals = ptp2_sigs
    args._ptp3_signals = ptp3_sigs
    args._t5_signals = [dict(x, only=["t5_pro"], tps=[x["tps"][0]]) for x in (t5_sigs + [y for y in pro_sigs if y["tf"] == "5m"])]
    def _t5b_tp(x):
        d_ = 1 if x["side"] == "LONG" else -1
        dist_ = max(abs(x["tps"][0] - x["close"]), x["close"] * PR3.T5B_MIN_PCT / 100)
        return x["close"] + d_ * dist_
    import paper3 as PR3
    def _pb(x, book):
        tp_, sl_ = PR3.PB_BOOKS_DEF[book]
        d_ = 1 if x["side"] == "LONG" else -1
        return dict(x, only=[book], tps=[x["close"] * (1 + d_ * tp_ / 100)],
                    sl=(x["close"] * (1 - d_ * sl_ / 100) if sl_ else x["sl"]))
    args._pb_signals = [_pb(x, b_) for x in pro_sigs for b_ in PR3.PB_BOOKS]       # PRO INDICATOR BIG TARGET test
    def _smc(x, book):
        d_ = 1 if x["side"] == "LONG" else -1
        risk_ = abs(x["fill_price"] - x["sl"])
        tp_ = x["tps"][0] if book == "smc_swing" else x["fill_price"] + d_ * risk_ * (3 if book == "smc_rr3" else 5)
        return dict(x, only=[book], tps=[tp_])
    args._smc15_signals = [_smc(x, b_) for x in smc_sigs for b_ in PR3.SMC_BOOKS]
    args._smc15_signals_stats = smc_stats
    def _orb(x, book):
        d_ = 1 if x["side"] == "LONG" else -1
        return dict(x, only=[book], tps=[x["fill_price"] + d_ * abs(x["fill_price"] - x["sl"]) * k_ for k_ in PR3.NYORB_RR[book]])
    args._nyorb_signals = [_orb(x, b_) for x in orb_sigs for b_ in PR3.NYORB_BOOKS]
    args._nyorb_signals_stats = orb_stats
    args._nyorbg_signals = [_orb(x, b_) for x in orbg_sigs for b_ in PR3.NYORB_BOOKS]
    args._nyorbg_signals_stats = orbg_stats
    args._smc15b_signals = [_smc(x, b_) for x in smcb_sigs for b_ in PR3.SMC_BOOKS]
    args._smc15b_signals_stats = smcb_stats
    args._t5b_signals = [dict(x, only=["t5b_pro"], tps=[_t5b_tp(x)]) for x in (t5_sigs + [y for y in pro_sigs if y["tf"] == "5m"])]
    try:                                                   # TP1 ONLY test: same signals, whole trade closed at the small THH Pro TP1
        import ema21pro as _EM1
        import proindicator as _PI1
        def _t1(lst, book):
            return [dict(x, only=[book], tps=[x["tps"][0]]) for x in lst]
        def _t1_ema(lst, book):
            out_ = []
            for x in lst:
                a_ = x.get("atr")
                if not a_ or a_ <= 0:
                    continue
                d_ = 1 if x["side"] == "LONG" else -1
                out_.append(dict(x, only=[book], tps=[x["close"] + d_ * _PI1.TP_MULTS[0] * a_]))
            return out_
        args._t1_signals = (_t1(pro_sigs, "t1_pro") + _t1(ptp_sigs, "t1_ptp") + _t1(ptp2_sigs, "t1_ptp2") + _t1(ptp3_sigs, "t1_ptp3")
                            + _t1_ema(ema_sigs, "t1_ema") + _t1_ema([x for x in ema_sigs if _EM1.rsi_ok(x)], "t1_emarsi"))
    except Exception as e:
        print(f"[t1] could not build TP1 ONLY signals: {e}", file=sys.stderr)
        args._t1_signals = []
    if ptp_sigs:
        print(f"[ptp] {len(ptp_sigs)} PRO TESTING PHASE signal(s) with probability >= 70%")
    import ema21pro as _EM
    args._emarsi_signals = [x for x in ema_sigs if _EM.rsi_ok(x)]
    if ema_sigs:
        print(f"[ema] {len(ema_sigs)} new EMA21 PRO signal(s) this scan")
    if pro_sigs:
        print(f"[pro] {len(pro_sigs)} new PRO INDICATOR signal(s) this scan")
    return results


def _rolling_on() -> bool:
    """Tests keep rolling into a new 24 h round after each final report, until a file named paper_stop.txt exists in the repo."""
    import os
    return not os.path.exists("paper_stop.txt")


def _round_info(old: dict) -> tuple:
    """(new round number, history list incl. the finished round's per-book result) for a finished test state."""
    nets: dict = {}
    for t in old.get("closed", []):
        nets[t["book"]] = nets.get(t["book"], 0.0) + t.get("pnl", 0.0)
    hist = list(old.get("history", [])) + [{"round": old.get("round", 1), "start_ms": old.get("start_ms"), "end_ms": old.get("end_ms"),
                                             "trades": len(old.get("closed", [])), "net": {b: round(v, 2) for b, v in nets.items()}}]
    return old.get("round", 1) + 1, hist


def _round_text(hist: list) -> str:
    tot: dict = {}
    for h in hist:
        for b, v in h["net"].items():
            tot[b] = tot.get(b, 0.0) + v
    return "All finished rounds so far (net of closed trades): " + ", ".join(f"{b} {v:+.2f}$" for b, v in sorted(tot.items()))


def scale_step(st: dict, args, hl_ctx: dict, now: int) -> None:
    """Second paper test (scale-out + trailing). Lives inside the paper state under "scale"; never breaks the first test."""
    import copy
    import paper2 as S
    try:
        sc = copy.deepcopy(st.get("scale"))
        roll = None
        if sc is not None and sc.get("finalized") and _rolling_on():
            roll, sc = sc, None
        if sc is None:
            sc = S.new_state(args.paper_capital, args.paper_size, args.paper_hours, args.paper_fee, args.paper_slip, now)
            extra = ""
            if roll:
                sc["round"], sc["history"] = _round_info(roll)
                extra = f"\nRound {sc['round']} (the test keeps running until you say stop). " + _round_text(sc["history"])
            msg = (f"📒 NEW paper test started (fake money): SCALE-OUT, ${args.paper_capital:g} fund, "
                   f"${args.paper_size:g} per trade.\nEnds {S.P._t(sc['end_ms'])} IST.\n{S.TEXT}{extra}\n"
                   "Runs next to the other tests, which are unchanged.")
            print(msg)
            telegram(msg)
        if not sc["finalized"]:
            events = S.update_open(sc, now)
            if now >= sc["end_ms"]:
                events += S.finalize(sc, hl_ctx, now)
                rep_ = S.report(sc, None, final=True)
                print(rep_)
                telegram(rep_)
            else:
                events += S.open_trades(sc, getattr(args, "_signals", []), hl_ctx, now)
            if events:
                telegram("📒 Scale-out paper update\n" + "\n".join(events[:30]))
            print(f"[scale] {len(sc['closed'])} closed, {len(sc['open'])} open | events this run: {len(events)}")
        st["scale"] = sc
    except Exception as e:                                  # the first test must never suffer from the second
        print(f"[scale] step failed, skipped: {e}", file=sys.stderr)


def _signal_test_step(st: dict, key: str, args, hl_ctx: dict, now: int, name: str, books: list, sig_text: str, sig_attr: str) -> None:
    """A signal-based paper test living inside the paper state under `key`; never breaks the other tests."""
    import copy
    import paper3 as PR
    try:
        pr = copy.deepcopy(st.get(key))
        roll = None
        if pr is not None and pr.get("finalized") and _rolling_on():
            roll, pr = pr, None
        if pr is not None and key in ("smc15", "smc15b") and not str(pr.get("name", "")).startswith(name):
            sfx = pr["name"][pr["name"].index(" (round"):] if " (round" in pr.get("name", "") else ""
            pr["name"] = name + sfx                         # user-chosen display names (rename only, nothing else changes)
        if pr is None:
            rn, hist = (_round_info(roll) if roll else (1, []))
            pr = PR.new_state(args.paper_capital, args.paper_size, args.paper_hours, args.paper_fee, args.paper_slip, now,
                              books=books, name=(f"{name} (round {rn})" if roll else name), signal_text=sig_text)
            if roll:
                pr["round"], pr["history"] = rn, hist
            extra = (f"Round {rn} (the test keeps running until you say stop). " + _round_text(hist) + "\n") if roll else ""
            msg = (f"📒 NEW paper test started (fake money): {pr['name']}, ${args.paper_capital:g} fund per book, "
                   f"${args.paper_size:g} per trade.\nEnds {PR.P._t(pr['end_ms'])} IST.\n{extra}Signal: {sig_text}\n"
                   + "\n".join(f"  {b}: {PR.CONF[b]['text']}" for b in books) + "\nRuns next to the other tests, which are unchanged.")
            print(msg)
            telegram(msg)
        if not pr["finalized"]:
            events = PR.update_open(pr, now)
            if now >= pr["end_ms"]:
                events += PR.finalize(pr, hl_ctx, now)
                rep_ = PR.report(pr, None, final=True)
                print(rep_)
                telegram(rep_)
            else:
                sigs = sorted(getattr(args, sig_attr, []) or [], key=lambda x: -TF_PERIOD_MIN.get(x["tf"], 0))
                events += PR.open_trades(pr, sigs, hl_ctx, now)      # bigger timeframes get the free fund first
                stt = getattr(args, sig_attr + "_stats", None)
                if stt:
                    cur = pr.setdefault("stats", {})
                    for k_, v_ in stt.items():
                        cur[k_] = max(cur.get(k_, 0), v_) if k_ == "max_c1" else cur.get(k_, 0) + v_
            if events:
                more = f"\n... and {len(events) - 25} more" if len(events) > 25 else ""
                telegram(f"📒 {name} paper update\n" + "\n".join(events[:25]) + more)
            print(f"[{key}] {len(pr['closed'])} closed, {len(pr['open'])} open | events this run: {len(events)}")
        st[key] = pr
    except Exception as e:
        print(f"[{key}] step failed, skipped: {e}", file=sys.stderr)


def pro_step(st: dict, args, hl_ctx: dict, now: int) -> None:
    import paper3 as PR
    _signal_test_step(st, "pro", args, hl_ctx, now, PR.NAME, PR.BOOKS, PR.SIGNAL_TEXT, "_pro_signals")
    _signal_test_step(st, "ema", args, hl_ctx, now, PR.EMA_NAME, PR.EMA_BOOKS, PR.EMA_SIGNAL_TEXT, "_ema_signals")
    _signal_test_step(st, "ptp", args, hl_ctx, now, PR.PTP_NAME, PR.PTP_BOOKS, PR.PTP_SIGNAL_TEXT, "_ptp_signals")
    _signal_test_step(st, "ptp2", args, hl_ctx, now, PR.PTP2_NAME, PR.PTP2_BOOKS, PR.PTP2_SIGNAL_TEXT, "_ptp2_signals")
    _signal_test_step(st, "ptp3", args, hl_ctx, now, PR.PTP3_NAME, PR.PTP3_BOOKS, PR.PTP3_SIGNAL_TEXT, "_ptp3_signals")
    _signal_test_step(st, "proctc", args, hl_ctx, now, PR.PROCTC_NAME, PR.PROCTC_BOOKS, PR.PROCTC_SIGNAL_TEXT, "_pro_signals")
    _signal_test_step(st, "t1", args, hl_ctx, now, PR.T1_NAME, PR.T1_BOOKS, PR.T1_SIGNAL_TEXT, "_t1_signals")
    _signal_test_step(st, "smc15", args, hl_ctx, now, PR.SMC_NAME, PR.SMC_BOOKS, PR.SMC_SIGNAL_TEXT, "_smc15_signals")
    _signal_test_step(st, "smc15b", args, hl_ctx, now, PR.SMC2_NAME, PR.SMC_BOOKS, PR.SMC2_SIGNAL_TEXT, "_smc15b_signals")
    _signal_test_step(st, "nyorb", args, {**hl_ctx, **(getattr(args, "_xyz_ctx", None) or {})}, now, PR.NYORB_NAME, PR.NYORB_BOOKS, PR.NYORB_SIGNAL_TEXT, "_nyorb_signals")
    _signal_test_step(st, "nyorbg", args, {**hl_ctx, **(getattr(args, "_xyz_ctx", None) or {})}, now, PR.NYORBG_NAME, PR.NYORB_BOOKS, PR.NYORBG_SIGNAL_TEXT, "_nyorbg_signals")
    _signal_test_step(st, "pb", args, hl_ctx, now, PR.PB_NAME, PR.PB_BOOKS, PR.PB_SIGNAL_TEXT, "_pb_signals")
    _signal_test_step(st, "t5b", args, hl_ctx, now, PR.T5B_NAME, PR.T5B_BOOKS, PR.T5B_SIGNAL_TEXT, "_t5b_signals")
    _signal_test_step(st, "t5", args, hl_ctx, now, PR.T5_NAME, PR.T5_BOOKS, PR.T5_SIGNAL_TEXT, "_t5_signals")
    _signal_test_step(st, "protp1", args, hl_ctx, now, PR.PROTP1_NAME, PR.PROTP1_BOOKS, PR.PROTP1_SIGNAL_TEXT, "_pro_signals")
    _signal_test_step(st, "emarsi", args, hl_ctx, now, PR.EMARSI_NAME, PR.EMARSI_BOOKS, PR.EMARSI_SIGNAL_TEXT, "_emarsi_signals")


def paper_step(args) -> None:
    """Fake-money trading that follows the alerts. Never touches a real account."""
    import paper as P
    hl_ctx = getattr(args, "_hl_ctx", None)
    if not hl_ctx:
        print("[paper] no Hyperliquid prices this run - paper step skipped")
        return
    now = int(time.time() * 1000)
    st = None if args.paper_reset else P.load(args.paper_state)
    if st is not None and st.get("books") != P.BOOKS:           # strategies changed -> fresh test with the new ones
        print("[paper] strategy list changed - starting a new test")
        st = None
    if st is None:
        st = P.new_state(args.paper_capital, args.paper_size, args.paper_hours,
                         args.paper_fee, args.paper_slip, now)
        msg = (f"📒 Paper trading started (fake money): ${args.paper_capital:g} per strategy, "
               f"${args.paper_size:g} per trade.\nEnds {P._t(st['end_ms'])} IST. "
               f"Strategies:\n" + "\n".join(f"  {b}: {P.BOOK_TEXT[b]}" for b in P.BOOKS))
        print(msg)
        telegram(msg)
    if st["finalized"] and _rolling_on():                        # keep going: a new 24 h round, the other tests stay untouched
        rn, hist = _round_info(st)
        fresh = P.new_state(args.paper_capital, args.paper_size, args.paper_hours, args.paper_fee, args.paper_slip, now)
        for k_, v_ in st.items():
            if k_ not in fresh:
                fresh[k_] = v_                                   # scale / pro / ... test states live next to the main one
        fresh["round"], fresh["history"] = rn, hist
        st = fresh
        msg = (f"📒 Paper trading round {rn} started (fake money, keeps running until you say stop): ${args.paper_capital:g} per strategy, "
               f"${args.paper_size:g} per trade.\nEnds {P._t(st['end_ms'])} IST.\n" + _round_text(hist))
        print(msg)
        telegram(msg)
    if st["finalized"]:
        print("[paper] test already finished - run the workflow with paper_reset=true to start a new one")
        scale_step(st, args, hl_ctx, now)
        pro_step(st, args, hl_ctx, now)
        P.save(args.paper_state, st)
        return
    events = P.update_open(st, now)                              # 1) did open trades hit stop/target?
    if now >= st["end_ms"]:                                      # 2a) time is up: close the rest, report
        events += P.finalize(st, hl_ctx, now)
        rep_ = P.report(st, None, final=True)
        print(rep_)
        telegram(rep_)
    else:                                                        # 2b) open trades for this run's alerts
        events += P.open_trades(st, getattr(args, "_signals", []), hl_ctx, now)
        if events:
            telegram("📒 Paper update\n" + "\n".join(events[:30]))
    scale_step(st, args, hl_ctx, now)
    pro_step(st, args, hl_ctx, now)
    P.save(args.paper_state, st)
    n_open = len(st["open"])
    print(f"[paper] {len(st['closed'])} closed, {n_open} open | events this run: {len(events)}")


def print_table(results: list[Result], only_signals: bool, cfg: dict, mode: str = "all"):
    rows = [asdict(r) for r in results]
    if only_signals:
        keep = {"bounce": ("NEAR_LOWER", "NEAR_UPPER"), "breakout": ("BREAKOUT_UP", "BREAKDOWN"),
                "all": ("NEAR_LOWER", "NEAR_UPPER", "BREAKOUT_UP", "BREAKDOWN")}[mode]
        rows = [r for r in rows if r["status"] in keep]
    if not rows:
        print("No channels / signals found.")
        return
    df = pd.DataFrame(rows)
    order = {"BREAKOUT_UP": 0, "BREAKDOWN": 1, "NEAR_UPPER": 2, "NEAR_LOWER": 3, "INSIDE": 4}
    df["_o"] = df["status"].map(order)
    df = df.sort_values(["_o", "quality"], ascending=[True, False]).drop(columns="_o")
    cols = ["symbol", "timeframe", "status", "direction", "price", "upper", "lower",
            "pos_in_channel", "upper_touches", "lower_touches", "bars_since_break", "quality", "vol_ratio", "note"]
    if df["side"].astype(bool).any():
        cols += ["side", "stop", "tp_mid", "tp_far", "rr_mid", "trend", "touching", "patterns"]
    if df["hl_vol24h_usd"].notna().any():
        cols += ["hl_funding_apr", "hl_oi_usd", "hl_vol24h_usd"]
    if df["var_listed"].notna().any():
        cols += ["var_listed", "var_basis_pct", "var_funding_apr", "var_spread_bps", "var_oi_skew"]
    with pd.option_context("display.width", 200, "display.max_columns", None):
        print(df[cols].to_string(index=False))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    ap.add_argument("--symbols", nargs="+")
    ap.add_argument("--timeframes", nargs="+")
    ap.add_argument("--exchange")
    ap.add_argument("--watch", type=int, metavar="SECONDS", help="re-scan forever every N seconds")
    ap.add_argument("--only-signals", action="store_true", help="show only breakouts/breakdowns")
    ap.add_argument("--plot", action="store_true", help="save PNG charts to ./charts")
    ap.add_argument("--csv", help="analyse a local OHLC csv instead of fetching")
    ap.add_argument("--csv-symbol", default="CSV")
    ap.add_argument("--csv-tf", default="?")
    ap.add_argument("--json", help="also write results to this json file")
    ap.add_argument("--test-telegram", action="store_true", help="send one test message and exit")
    ap.add_argument("--state", help="json file that remembers alerts already sent (for scheduled runs)")
    ap.add_argument("--hyperliquid", type=lambda v: 100000 if v.lower() == "all" else int(v), default=0,
                    metavar="N|all",
                    help="scan the N most active Hyperliquid perps, or 'all' (public data, no key); ignores config symbols")
    ap.add_argument("--mode", choices=["bounce", "breakout", "all"],
                    help="bounce = coins near a channel line (long near lower / short near upper); "
                         "breakout = lines just broken; all = both. Default: bounce")
    ap.add_argument("--patterns", action="store_true",
                    help="alert only when a bullish/bearish candle pattern formed at the line; "
                         "one message + chart image per coin")
    ap.add_argument("--chart-patterns", action="store_true",
                    help="also send separate alerts for Double/Triple Top & Bottom and (Inverse) Head and Shoulders "
                         "that end at a channel line")
    ap.add_argument("--max-alerts", type=int, default=20,
                    help="max separate messages per run (rest are listed in one extra message)")
    ap.add_argument("--auto-timeframes", action="store_true",
                    help="scan only the timeframes that are due (needs --state); used by the self-running workflow")
    ap.add_argument("--btc-snapshot", action="store_true",
                    help="send one separate message with BTC on every timeframe (needs --hyperliquid)")
    ap.add_argument("--paper", action="store_true",
                    help="paper-trade the alerts with FAKE money (needs --hyperliquid); results sent to Telegram")
    ap.add_argument("--paper-report", action="store_true", help="send the current paper-trading standings and exit")
    ap.add_argument("--paper-reset", action="store_true", help="throw away the old paper test and start a new one")
    ap.add_argument("--paper-state", default="paper.json")
    ap.add_argument("--paper-capital", type=float, default=1000.0, help="fake fund per strategy, $")
    ap.add_argument("--paper-size", type=float, default=50.0, help="fake $ per trade")
    ap.add_argument("--paper-hours", type=float, default=24.0, help="length of the test")
    ap.add_argument("--paper-fee", type=float, default=0.045, help="taker fee %% per side (Hyperliquid base rate)")
    ap.add_argument("--paper-slip", type=float, default=0.03, help="assumed slippage %% per side")
    ap.add_argument("--digest", action="store_true",
                    help="send ONE Telegram message listing every new signal of the run (no per-coin messages)")
    ap.add_argument("--hl-coins", nargs="+", metavar="COIN", help="scan these Hyperliquid coins, e.g. BTC ETH SOL")
    ap.add_argument("--hl-min-volume", type=float, default=2_000_000,
                    help="skip coins with 24h volume below this many USD (default 2,000,000)")
    ap.add_argument("--hl-delay", type=float, default=1.0,
                    help="seconds to wait between Hyperliquid requests (rate-limit safety)")
    ap.add_argument("--variational", action="store_true",
                    help="add Variational listing/funding/spread info to every result")
    ap.add_argument("--var-only", action="store_true",
                    help="scan only symbols that are listed on Variational (implies --variational)")
    ap.add_argument("--var-top", type=int, default=0, metavar="N",
                    help="also scan the N most active Variational perps that Bybit lists")
    args = ap.parse_args()

    if args.test_telegram:
        sys.exit(telegram_test())
    if args.paper_report:
        import paper as P
        import hyperliquid as hl
        st = P.load(args.paper_state)
        if st is None:
            msg = "No paper-trading test has been started yet."
        else:
            try:
                ctx = hl.load_universe()
            except Exception:
                ctx = None
            msg = P.report(st, ctx, final=st["finalized"])
            if st.get("scale"):
                import paper2 as S
                msg += "\n\n" + S.report(st["scale"], ctx, final=st["scale"]["finalized"])
            import paper3 as PR
            for k_ in ("pro", "proctc", "protp1", "t1", "t5", "t5b", "pb", "smc15", "smc15b", "nyorb", "nyorbg", "ptp", "ptp2", "ptp3", "ema", "emarsi"):
                if st.get(k_):
                    ctx_k = ctx
                    if k_ in ("nyorb", "nyorbg") and ctx:
                        try:
                            ctx_k = {**ctx, **hl.load_dex_universe("xyz")}
                        except Exception:
                            pass
                    msg += "\n\n" + PR.report(st[k_], ctx_k, final=st[k_]["finalized"])
        print(msg)
        telegram(msg)
        sys.exit(0)
    if args.var_only or args.var_top:
        args.variational = True
    cfg = load_config(args.config)
    if args.symbols:
        cfg["symbols"] = args.symbols
    if args.timeframes:
        cfg["timeframes"] = args.timeframes
    if args.exchange:
        cfg["exchange"] = args.exchange

    use_hl = bool(args.hyperliquid or args.hl_coins)
    ex = None if (args.csv or use_hl) else make_exchange(cfg)
    seen: dict = {}
    if args.state and Path(args.state).exists():
        try:
            seen = json.loads(Path(args.state).read_text())
        except Exception:
            seen = {}
    while True:
        t0 = time.strftime("%Y-%m-%d %H:%M:%S")
        print(f"\n=== scan {t0} ===")
        due = None
        if getattr(args, "auto_timeframes", False):
            due = due_timeframes(cfg, seen, time.time())
            print(f"[auto] timeframes due this run: {' '.join(due) or 'none'}")
            cfg["timeframes"] = due
        scan_started = time.time()
        results = scan_once(cfg, ex, args, seen) if cfg["timeframes"] else []
        if due is not None and not getattr(args, "failed", False):
            for tf_ in due:
                seen["LAST|" + tf_] = scan_started
        want_snap = getattr(args, "btc_snapshot", False) or (due is not None and "4h" in due)
        if want_snap and use_hl:
            try:
                btc_snapshot(cfg, args)
            except Exception as e:                       # never let the snapshot break the scan / paper step
                print(f"[btc snapshot] failed: {e}", file=sys.stderr)
        if args.paper:
            if use_hl:
                paper_step(args)
            else:
                print("[paper] --paper needs --hyperliquid (it uses Hyperliquid prices) - skipped")
        if args.state:                                   # forget alerts older than 24h, then save
            now = time.time()
            seen = {k: v for k, v in seen.items() if now - v < 4 * 86400}
            Path(args.state).write_text(json.dumps(seen))
        print_table(results, args.only_signals, cfg, args.mode or cfg.get("mode", "bounce"))
        if args.json:
            Path(args.json).write_text(json.dumps([asdict(r) for r in results], indent=2))
        if not args.watch:
            if getattr(args, "failed", False):
                sys.exit(1)          # red cross in GitHub instead of a silent green tick
            break
        time.sleep(args.watch)


if __name__ == "__main__":
    main()
