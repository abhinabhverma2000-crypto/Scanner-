"""
Read-only Variational (Omni) market stats.

Uses the public endpoint documented at docs.variational.io/technical-documentation/api:
    GET {BASE}/metadata/v2/stats
Rate limit (per docs): 10 requests / 10 s per IP -> we make ONE call per scan.

There are NO candles here (snapshot only) and the trading API is not available to
users yet, so this module cannot place orders. Trendlines still come from Bybit candles;
this layer adds "is it listed on Variational, and what do funding / spread look like".
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

BASE = "https://omni-client-api.prod.ap-northeast-1.variational.io"
STATS_PATH = "/metadata/v2/stats"


@dataclass
class VarListing:
    ticker: str
    base: str
    mark_price: float
    funding_apr: Optional[float]      # annualised, e.g. 0.1095 = 10.95 %
    funding_interval_s: Optional[int]
    long_oi: float
    short_oi: float
    volume_24h: float
    spread_bps_1k: Optional[float]    # bid/ask spread for a ~$1k trade


def _f(x, default=None):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def fetch_stats(timeout: int = 15, retries: int = 2) -> dict:
    import requests
    last = None
    for _ in range(retries + 1):
        r = requests.get(BASE + STATS_PATH, timeout=timeout)
        if r.status_code == 429:                      # documented: retry_after_seconds
            try:
                wait = float(r.json().get("retry_after_seconds", 5))
            except Exception:
                wait = 5.0
            time.sleep(min(wait, 30))
            last = r
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError(f"Variational rate-limited: {last.text if last is not None else ''}")


def parse_listings(stats: dict) -> dict[str, VarListing]:
    """Return {BASE: VarListing} for perpetual listings (e.g. 'BTC-PERP' -> 'BTC')."""
    out: dict[str, VarListing] = {}
    for item in stats.get("listings", []):
        if item.get("contract_type", "perpetual") != "perpetual":
            continue
        ticker = str(item.get("ticker", ""))
        if not ticker.endswith("-PERP"):
            continue
        base = ticker[: -len("-PERP")].upper()
        fund = item.get("funding") or {}
        cur = fund.get("next") or fund.get("last") or {}
        oi = item.get("open_interest") or {}
        q = (item.get("quotes") or {}).get("size_1k") or {}
        bid, ask = _f(q.get("bid")), _f(q.get("ask"))
        spread = None
        if bid and ask and bid > 0:
            spread = (ask - bid) / ((ask + bid) / 2) * 1e4
        else:
            spread = _f(item.get("base_spread_bps"))
        out[base] = VarListing(
            ticker=ticker, base=base,
            mark_price=_f(item.get("mark_price"), 0.0),
            funding_apr=_f(cur.get("annualized_rate")),
            funding_interval_s=fund.get("interval_seconds"),
            long_oi=_f(oi.get("long_open_interest"), 0.0),
            short_oi=_f(oi.get("short_open_interest"), 0.0),
            volume_24h=_f(item.get("volume_24h"), 0.0),
            spread_bps_1k=spread,
        )
    return out


def load_listings() -> dict[str, VarListing]:
    return parse_listings(fetch_stats())


def base_of(symbol: str) -> str:
    """'BTC/USDT' or 'BTC/USDT:USDT' -> 'BTC'"""
    return symbol.split("/")[0].upper()


def top_bases(listings: dict[str, VarListing], n: int) -> list[str]:
    """Most active Variational perps (by 24h volume, then open interest)."""
    ranked = sorted(listings.values(), key=lambda l: (l.volume_24h, l.long_oi + l.short_oi), reverse=True)
    return [l.base for l in ranked[:n]]
