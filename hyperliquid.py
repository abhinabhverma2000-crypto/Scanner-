"""
Hyperliquid public market data (no API key, no login, read-only).

    POST https://api.hyperliquid.xyz/info
      {"type": "metaAndAssetCtxs"}                                -> every perp + funding / OI / volume
      {"type": "candleSnapshot", "req": {coin, interval, startTime, endTime}}  -> candles (max 5000)

Formats taken from docs: hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint
This module can NOT trade. It only reads prices so the scanner can look for trendline channels.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

import pandas as pd

URL = "https://api.hyperliquid.xyz/info"

INTERVAL_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000,
    "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000, "8h": 28_800_000,
    "12h": 43_200_000, "1d": 86_400_000, "3d": 259_200_000, "1w": 604_800_000,
}


@dataclass
class Coin:
    name: str
    mark_price: float
    funding_apr: Optional[float]   # Hyperliquid pays funding hourly: apr = hourly_rate * 24 * 365
    open_interest_usd: float
    day_volume_usd: float


def _f(x, default=None):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _post(body: dict, timeout: int = 20, retries: int = 4):
    """POST with back-off on HTTP 429 (rate limit)."""
    import requests
    wait = 2.0
    for _ in range(retries + 1):
        r = requests.post(URL, json=body, timeout=timeout)
        if r.status_code == 429:
            time.sleep(wait)
            wait = min(wait * 2, 30)
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError("Hyperliquid rate limit (429) - try fewer coins or a longer delay")


def parse_universe(payload) -> dict[str, Coin]:
    meta, ctxs = payload[0], payload[1]
    out: dict[str, Coin] = {}
    for u, c in zip(meta.get("universe", []), ctxs):
        if u.get("isDelisted"):
            continue
        name = str(u.get("name", ""))
        mark = _f(c.get("markPx"), 0.0)
        if not name or not mark:
            continue
        fund = _f(c.get("funding"))
        out[name] = Coin(
            name=name,
            mark_price=mark,
            funding_apr=None if fund is None else fund * 24 * 365,
            open_interest_usd=(_f(c.get("openInterest"), 0.0) or 0.0) * mark,
            day_volume_usd=_f(c.get("dayNtlVlm"), 0.0) or 0.0,
        )
    return out


def load_universe() -> dict[str, Coin]:
    return parse_universe(_post({"type": "metaAndAssetCtxs"}))


def load_dex_universe(dex: str) -> dict[str, Coin]:
    """Non-crypto HIP-3 markets (gold, silver, FX, indices, stocks) of one builder dex, e.g. "xyz"; names carry the prefix "xyz:"."""
    return parse_universe(_post({"type": "metaAndAssetCtxs", "dex": dex}))


def top_coins(universe: dict[str, Coin], n: int, min_volume_usd: float = 0.0) -> list[str]:
    ranked = sorted(universe.values(), key=lambda c: c.day_volume_usd, reverse=True)
    return [c.name for c in ranked if c.day_volume_usd >= min_volume_usd][:n]


def candles_to_df(raw: list, now_ms: Optional[int] = None) -> pd.DataFrame:
    """Hyperliquid candles -> DataFrame of CLOSED candles.
    The candle still being formed is kept in df.attrs["forming"] (o,h,l,c,elapsed 0..1)."""
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    rows = [r for r in raw if int(r["T"]) <= now_ms]          # T = close time
    live = [r for r in raw if int(r["T"]) > now_ms]            # still forming
    df = pd.DataFrame({
        "ts": pd.to_datetime([int(r["t"]) for r in rows], unit="ms", utc=True),
        "open": [float(r["o"]) for r in rows],
        "high": [float(r["h"]) for r in rows],
        "low": [float(r["l"]) for r in rows],
        "close": [float(r["c"]) for r in rows],
        "volume": [float(r["v"]) for r in rows],
    })
    df = df.sort_values("ts").reset_index(drop=True)
    if live:
        r = max(live, key=lambda x: int(x["t"]))
        span = max(int(r["T"]) - int(r["t"]) + 1, 1)
        df.attrs["forming"] = {"o": float(r["o"]), "h": float(r["h"]), "l": float(r["l"]),
                               "c": float(r["c"]), "elapsed": min(max((now_ms - int(r["t"])) / span, 0.0), 1.0)}
    return df


def fetch_candles(coin: str, interval: str, limit: int) -> pd.DataFrame:
    if interval not in INTERVAL_MS:
        raise ValueError(f"unsupported interval {interval}")
    end = int(time.time() * 1000)
    start = end - (limit + 5) * INTERVAL_MS[interval]
    raw = _post({"type": "candleSnapshot",
                 "req": {"coin": coin, "interval": interval, "startTime": start, "endTime": end}})
    return candles_to_df(raw, end)
