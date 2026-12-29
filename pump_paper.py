#!/usr/bin/env python3
"""Pump.fun PAPER-trading test (fake money): three rule sets A / B / C, each its own $1000 fund, $10 per trade.

Data (all free, public, no key): the PumpPortal websocket tells us every NEW coin (name, creator, time) and every graduation;
DexScreener (batch lookup) gives the live price, market cap, 1-hour volume and 1-hour buys/sells of those coins; GeckoTerminal gives
the holder count of the few coins that pass everything else. No wallet, no keys, no real trade - paper only.

RULES that need data we cannot get for free are NOT used: dev share / dev sold, top-10 holders share, bundle/sniper share
(pump.fun's own live-trade feed needs a paid key). So these tests are LOOSER than the first rule list.

ASSUMPTIONS (mine - nothing here is proven to make money):
 * Age 30-60 min etc. is a starter set. Market-cap and volume limits are in SOL, not dollars, because SOL moved a lot since the rules
   were first written in dollars (the same SOL limits as the first dollar numbers at SOL ~ $170).
 * "30-minute volume" is the 1-hour volume from DexScreener (for a coin younger than 60 min that is its whole life).
 * Prices are polled (open trades every ~20-40 s), so a spike between two polls can be missed.
 * Costs: fee 1.25% + slippage 1.0% on every fill. SL -10% and TP +30% from the price at entry, assumed filled AT the level (a real
   pump coin can jump past the stop, so real losses can be bigger). Time exit: 60 minutes after the entry, at the last price seen.
 * One entry per coin per set. Fund $1000 and $10 per trade, so at most 100 open trades per set.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone, timedelta
from typing import Callable, Optional

SUPPLY = 1_000_000_000.0          # every pump.fun coin has 1B tokens
V0_SOL = 30.0                     # virtual SOL at the start of the curve
GRAD_REAL_SOL = 85.0              # real SOL in the curve when it graduates to PumpSwap
CURVE_K = 30.0 * 1.073e9          # x*y of the virtual reserves
MIN = 60_000
IST = timezone(timedelta(hours=5, minutes=30))

CAPITAL, SIZE = 1000.0, 10.0
FEE_PCT, SLIP_PCT = 1.25, 1.0
SL_PCT, TP_PCT, HOLD_MIN = 10.0, 40.0, 60
ROUND_HOURS = 24

# mcap limits in SOL, volume in SOL (see the note above)
RULES = {
    "A": {"name": "A fast", "age": (30, 60), "mcap": (88, 353), "prog": (0.30, 0.85), "graduated": False, "vol": 118,
          "buy_share": 0.55, "holders": 150},
    "B": {"name": "B strict", "age": (30, 60), "mcap": (118, 353), "prog": (0.40, 0.85), "graduated": False, "vol": 176,
          "buy_share": 0.60, "holders": 250},
    "H": {"name": "H A + top-3", "age": (30, 60), "mcap": (88, 353), "prog": (0.30, 0.85), "graduated": False, "vol": 118,
          "buy_share": 0.55, "holders": 150, "top3": 15.0},
    "C": {"name": "C graduated", "age": (60, 180), "mcap": (470, 1765), "prog": None, "graduated": True, "vol": 590,
          "buy_share": 0.55, "holders": 500},
    # SNIPE sets: buy a brand-new coin within seconds of its creation if the curve already holds this much liquidity
    "D": {"name": "D new coin $10k", "snipe": True, "liq_usd": 10_000},
    "E": {"name": "E new coin $5k", "snipe": True, "liq_usd": 5_000, "tp": 35.0},   # E has its own +35% target (user decision)
    "F": {"name": "F new coin $1k", "snipe": True, "liq_usd": 1_000},
    "G": {"name": "G every new coin", "snipe": True, "liq_usd": 0, "quiet": True},
    # like D, but +50% target, NO time exit (trades run on into the next round) and the stop is filled at the price really seen
    "J": {"name": "50% BOOKING", "label": "50% BOOKING", "snipe": True, "liq_usd": 10_000, "tp": 50.0, "no_time": True, "real_sl": True},
    # market-cap set: buys a coin that has just crossed $50,000 market cap (same entry slippage, SL and exit as E)
    "I": {"name": "I mcap $50k", "mcapcross": (50_000.0, 75_000.0), "tp": 35.0},
}
# pool-liquidity sets: buy the first time the PumpSwap pool of a tracked coin reaches this liquidity. (At launch no coin can have more than
# ~85 SOL x 2 = ~$10k, because the curve is full there, so these levels only exist after graduation.)
LIQ_LEVELS = (15_000, 20_000, 25_000, 30_000, 35_000, 40_000, 45_000, 50_000)
for _x in LIQ_LEVELS:
    RULES[f"L{_x // 1000}"] = {"name": f"LIQ {_x // 1000}K", "label": f"LIQ {_x // 1000}K", "liqcross": _x, "tp": 48.0, "no_time": True, "real_sl": True}
RULE_TEXT = {
    "A": "age 30-60 min | mcap 88-353 SOL | curve 30-85% | 1-h volume >=118 SOL | buys >=55% | holders >=150",
    "B": "age 30-60 min | mcap 118-353 SOL | curve 40-85% | 1-h volume >=176 SOL | buys >=60% | holders >=250",
    "D": "SNIPE: coin launched seconds ago | liquidity in the curve >= $10,000 (= 2 x real SOL in the curve x SOL price) | locked (pump.fun curve cannot be withdrawn by the dev)",
    "E": "SNIPE: coin launched seconds ago | liquidity in the curve >= $5,000 (same formula) | locked | TP +35% (the others +40%)",
    "F": "SNIPE: coin launched seconds ago | liquidity in the curve >= $1,000 (same formula) | locked",
    "H": "as A (age 30-60 min, mcap 88-353 SOL, curve 30-85%, 1-h volume >=118 SOL, buys >=55%, holders >=150) + the 3 biggest WALLETS (curve / pool excluded) hold <= 15% of supply; no top-10 rule",
    "J": "coin launched seconds ago | liquidity in the curve >= $10,000 like D | TP +50% | SL -10% trigger, filled at the price really seen (a rug costs ~90%) | NO time exit, open trades continue in the next round | coins whose first market price is already above the target are cancelled (nobody could buy them)",
    "I": "MARKET CAP: coin whose market cap has just crossed $50,000 (bought while it is between $50k and $75k; price seen by our poll, so up to 2-5 min late) | entry slippage 5%, SL -10%, TP +35%, exit after 60 min like E",
    "G": "SNIPE: EVERY newly launched coin, no liquidity filter | max 100 open at once ($1000 fund / $10) | no Telegram alert per trade (too many)",
    "C": "graduated to PumpSwap | age 1-3 h | mcap 470-1765 SOL | 1-h volume >=590 SOL | buys >=55% | holders >=500",
}
SNIPE_SLIP_PCT = 5.0              # entry slippage of the snipe sets (a real buy a few seconds after launch fills worse)
for _x in LIQ_LEVELS:
    RULE_TEXT[f"L{_x // 1000}"] = f"graduated coin (launched < ~3 h ago) whose pool liquidity reaches ${_x:,} | bought at market price | TP +48% | SL -10% filled at the price really seen | no time exit"
COMMON_TEXT = ("A/B/C/H: price not below its level 15 min ago and within 30% of its 30-min peak (from our own price polls); NOT used (no free data): "
               "dev share, top-10 share, bundle/sniper share (H alone uses a top-3 wallet share); "
               f"${SIZE:g} per trade from a ${CAPITAL:g} fund; SL -{SL_PCT:g}% / TP +{TP_PCT:g}% / time exit {HOLD_MIN} min; "
               f"fee {FEE_PCT}% + slippage {SLIP_PCT}% per side")


def _t(ms: int, fmt="%d %b %H:%M") -> str:
    return datetime.fromtimestamp(ms / 1000, IST).strftime(fmt)


def curve_progress(mcap_sol: float) -> float:
    """How full the bonding curve is, worked out from the market cap (constant-product curve)."""
    vsol = math.sqrt(max(mcap_sol, 0.0) * CURVE_K / SUPPLY)
    return max(0.0, (vsol - V0_SOL) / GRAD_REAL_SOL)


# ---------------------------------------------------------------- one coin
class Book:
    """What we know about one coin: who made it and when, plus the latest numbers from DexScreener."""

    def __init__(self, mint, name, symbol, creator, created_ms):
        self.mint, self.name, self.symbol, self.creator, self.created_ms = mint, name, symbol, creator, created_ms
        self.px = 0.0                 # price in USD
        self.mcap = 0.0               # market cap in SOL
        self.vol_sol = 0.0            # 1-hour volume in SOL
        self.buys = self.sells = 0    # 1-hour counts
        self.grad = False
        self.dex = ""
        self.hist: list = []          # (ts, mcap SOL) - one point per poll, last 60 min
        self.polled_ms = 0
        self.dead = False
        self.holders: Optional[int] = None
        self.holders_ms = 0
        self.top3: Optional[float] = None      # % of supply held by the 3 biggest wallets (curve / pool accounts excluded)
        self.top3_ms = 0
        self.top3_try_ms = 0
        self.liq_max = 0.0            # highest pool liquidity (USD) seen so far, for the LIQ sets
        self.lq_ms = 0
        self.miss = 0                 # polls where DexScreener did not know the coin yet

    def update(self, pair: dict, sol_usd: float, now: int) -> None:
        mc = pair.get("marketCap") or pair.get("fdv")
        px = pair.get("priceUsd")
        if mc is None or px is None or not sol_usd:
            return
        self.px, self.mcap = float(px), float(mc) / sol_usd
        vol = (pair.get("volume") or {}).get("h1") or 0.0
        tx = (pair.get("txns") or {}).get("h1") or {}
        self.vol_sol, self.buys, self.sells = float(vol) / sol_usd, int(tx.get("buys", 0)), int(tx.get("sells", 0))
        self.dex = pair.get("dexId", "")
        if self.dex == "pumpswap":
            self.grad = True
        self.polled_ms = now
        self.hist.append((now, self.mcap))
        while self.hist and self.hist[0][0] < now - 60 * MIN:
            self.hist.pop(0)

    def buy_share(self) -> float:
        n = self.buys + self.sells
        return self.buys / n if n else 0.0

    def mcap_ago(self, now: int, minutes: int) -> Optional[float]:
        old = [m for ts, m in self.hist if ts <= now - minutes * MIN]
        return old[-1] if old else None

    def peak(self, now: int, minutes: int) -> float:
        v = [m for ts, m in self.hist if ts >= now - minutes * MIN]
        return max(v + [self.mcap])

    def to_dict(self) -> dict:
        d = dict(self.__dict__)
        d["hist"] = [list(x) for x in self.hist]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Book":
        b = cls(d["mint"], d["name"], d["symbol"], d["creator"], d["created_ms"])
        b.__dict__.update(d)
        if "liq_max" not in d and b.grad:
            b.liq_max = 1e18          # saved before the LIQ sets existed: we do not know when it crossed, so never treat it as new
        b.hist = [tuple(x) for x in d.get("hist", [])]
        return b


def book_from_create(ev: dict, now: int) -> Book:
    return Book(ev["mint"], ev.get("name", "?"), ev.get("symbol", "?"), ev.get("traderPublicKey"), now)


# ---------------------------------------------------------------- rules
def check(book: Book, rule: dict, now: int, holders_fn: Optional[Callable[[Book], Optional[int]]] = None,
          top3_fn: Optional[Callable[[Book], Optional[float]]] = None) -> Optional[str]:
    """None = every rule passes, else the name of the FIRST rule that failed (for the funnel in the report)."""
    age = (now - book.created_ms) / MIN
    if not (rule["age"][0] <= age <= rule["age"][1]):
        return "age"
    if book.polled_ms == 0 or now - book.polled_ms > 6 * MIN:
        return "no fresh price"
    if rule["graduated"] != book.grad:
        return "graduation"
    if rule["prog"] and not (rule["prog"][0] <= curve_progress(book.mcap) <= rule["prog"][1]):
        return "curve progress"
    if not (rule["mcap"][0] <= book.mcap <= rule["mcap"][1]):
        return "market cap"
    if book.vol_sol < rule["vol"]:
        return "1-h volume"
    if book.buy_share() < rule["buy_share"]:
        return "buy share"
    ago = book.mcap_ago(now, 15)
    if ago is None:
        return "less than 15 min of prices"
    if book.mcap < ago:
        return "price vs 15 min ago"
    if book.mcap < 0.7 * book.peak(now, 30):
        return "far below 30-min peak"
    if rule["holders"]:                                   # last, because it costs one extra request per coin
        if book.holders is None or now - book.holders_ms > 10 * MIN:
            h = holders_fn(book) if holders_fn else None
            if h is None:
                return "holders unknown (rate limit)"
            book.holders, book.holders_ms = h, now
        if book.holders < rule["holders"]:
            return "holders"
    if rule.get("top3"):                                  # last of all: 3 RPC calls per coin, public RPCs rate-limit hard
        if book.top3 is None or now - book.top3_ms > 10 * MIN:
            if now - book.top3_try_ms < 90_000:
                return "top3 unknown (rpc)"
            book.top3_try_ms = now
            v = top3_fn(book) if top3_fn else None
            if v is None:
                return "top3 unknown (rpc)"
            book.top3, book.top3_ms = v, now
        if book.top3 > rule["top3"]:
            return "top-3 wallets hold too much"
    return None


# ---------------------------------------------------------------- paper engine
def new_state(now_ms: int, rnd: int = 1, rounds: Optional[list] = None) -> dict:
    return {"version": 2, "round": rnd, "start_ms": now_ms, "end_ms": now_ms + ROUND_HOURS * 3600_000, "next_id": 1,
            "rounds": rounds or [], "stats": {"created": 0, "graduated": 0, "polls": 0, "poll_errors": 0, "top3_ok": 0, "top3_fail": 0, "liq1": 0, "liq5": 0, "liq10": 0, "liq_max": 0.0},
            "sets": {k: {"open": [], "closed": [], "entered": [], "last": {}} for k in RULES}}


def _free(s: dict) -> float:
    return CAPITAL + sum(t["pnl"] for t in s["closed"]) - SIZE * len(s["open"])


def _exit(st: dict, key: str, tr: dict, level: float, reason: str, ms: int) -> dict:
    s = st["sets"][key]
    fill = level * (1 - SLIP_PCT / 100)
    qty = SIZE / tr["entry"]
    gross = qty * (fill - tr["entry"])
    fees = FEE_PCT / 100 * (SIZE + qty * fill)
    tr.update(exit=fill, exit_ms=ms, reason=reason, pnl=gross - fees, fees=fees)
    s["open"].remove(tr)
    s["closed"].append(tr)
    return tr


def _label(key: str) -> str:
    return RULES[key].get("label", key)


def _fmt_exit(key: str, tr: dict) -> str:
    return f"{tr['reason']:<9} {_label(key)} {tr['symbol']} {tr['pnl']:+.2f}$ (fill {(tr['exit'] / tr['entry'] - 1) * 100:+.0f}% vs entry)"


def on_price(st: dict, mint: str, px: float, now: int) -> list[str]:
    """A new price (USD) for a coin: check the stop / target of every open trade on it (stop first)."""
    ev = []
    for key, s in st["sets"].items():
        for tr in [t for t in s["open"] if t["mint"] == mint]:
            tr["last_px"] = px
            msg = None
            if RULES[key].get("real_sl") and "first_px" not in tr:
                tr["first_px"] = px                       # first price a real buyer could have seen
                if px >= tr["tp"]:
                    s["open"].remove(tr)
                    s["void"] = s.get("void", 0) + 1
                    ev.append(f"CANCEL    {_label(key)} {tr['symbol']}: first market price is already above the target, could not be bought")
                    continue
            if px <= tr["sl"]:
                msg = _fmt_exit(key, _exit(st, key, tr, px if RULES[key].get("real_sl") else tr["sl"], "SL", now))
            elif px >= tr["tp"]:
                msg = _fmt_exit(key, _exit(st, key, tr, tr["tp"], "TP", now))
            if msg and not RULES[key].get("quiet"):
                ev.append(msg)
    return ev


def _last_px(tr: dict, books: dict) -> float:
    b = books.get(tr["mint"])
    return (b.px if b and b.px else None) or tr.get("last_px") or tr["ref"]


def expire(st: dict, books: dict, now: int) -> list[str]:
    ev = []
    for key, s in st["sets"].items():
        if RULES[key].get("no_time"):
            continue
        for tr in list(s["open"]):
            if now - tr["opened_ms"] >= HOLD_MIN * MIN:
                msg = _fmt_exit(key, _exit(st, key, tr, _last_px(tr, books), "TIME", now))
                if not RULES[key].get("quiet"):
                    ev.append(msg)
    return ev


def scan(st: dict, books: dict, now: int, holders_fn: Optional[Callable[[Book], Optional[int]]] = None,
         top3_fn: Optional[Callable[[Book], Optional[float]]] = None) -> list[str]:
    """Check every coin that is in an age window against every rule set; open a paper trade when all rules pass."""
    ev = []
    for key, rule in RULES.items():
        if rule.get("snipe") or rule.get("mcapcross") or rule.get("liqcross"):
            continue
        s = st["sets"][key]
        for b in list(books.values()):
            age = (now - b.created_ms) / MIN
            if not (rule["age"][0] <= age <= rule["age"][1]) or b.mint in s["entered"] or b.dead:
                continue
            if rule["graduated"] != b.grad:
                continue
            why = check(b, rule, now, holders_fn, top3_fn)
            s["last"][b.mint] = why or "PASSED"           # the last result per coin, so the funnel counts COINS, not checks
            if why:
                continue
            if _free(s) < SIZE:
                s["last"][b.mint] = "no free fund"
                continue
            tr = {"id": st["next_id"], "set": key, "mint": b.mint, "name": b.name, "symbol": b.symbol, "ref": b.px,
                  "entry": b.px * (1 + SLIP_PCT / 100), "sl": b.px * (1 - SL_PCT / 100), "tp": b.px * (1 + rule.get("tp", TP_PCT) / 100),
                  "opened_ms": now, "age_min": round(age), "mcap_sol": round(b.mcap, 1), "holders": b.holders, "top3": b.top3, "vol_sol": round(b.vol_sol, 1),
                  "last_px": b.px}
            st["next_id"] += 1
            s["open"].append(tr)
            s["entered"].append(b.mint)
            ev.append(f"BUY  {key} {b.symbol} ({b.name[:18]}) mcap {b.mcap:.0f} SOL | age {age:.0f} min | holders {b.holders} | "
                      f"1-h vol {b.vol_sol:.0f} SOL" + (f" | top-3 wallets {b.top3:.1f}%" if b.top3 is not None else "") + f" | buys {b.buy_share() * 100:.0f}% | SL {tr['sl']:.3g} / TP {tr['tp']:.3g} USD | {b.mint}")
    return ev + scan_cross(st, books, now)


def ensure_sets(st: dict) -> None:
    """A state saved before a rule set existed gets an empty book for it (running sets are not touched)."""
    for k in RULES:
        st["sets"].setdefault(k, {"open": [], "closed": [], "entered": [], "last": {}})
    for k, v in (("top3_ok", 0), ("top3_fail", 0), ("liq1", 0), ("liq5", 0), ("liq10", 0), ("liq_max", 0.0)):
        st["stats"].setdefault(k, v)


def on_create(st: dict, book: Book, ev: dict, sol_usd: Optional[float], now: int) -> list[str]:
    """A coin was just created: if its curve already holds enough liquidity, a SNIPE set buys it at once."""
    vsol, vtok = ev.get("vSolInBondingCurve"), ev.get("vTokensInBondingCurve")
    if not sol_usd or not vsol or not vtok:
        return []
    real_sol = max(float(vsol) - V0_SOL, 0.0)
    liq = 2 * real_sol * sol_usd
    px = float(vsol) / float(vtok) * sol_usd
    book.px, book.mcap = px, float(vsol) / float(vtok) * SUPPLY
    stt = st["stats"]
    stt["liq_max"] = max(stt.get("liq_max", 0.0), liq)
    stt["liq1"] += liq >= 1000
    stt["liq5"] += liq >= 5000
    stt["liq10"] += liq >= 10000
    ev_out = []
    for key, rule in RULES.items():
        if not rule.get("snipe") or liq < rule["liq_usd"]:
            continue
        s = st["sets"][key]
        if book.mint in s["entered"] or _free(s) < SIZE:
            continue
        tr = {"id": st["next_id"], "set": key, "mint": book.mint, "name": book.name, "symbol": book.symbol, "ref": px,
              "entry": px * (1 + SNIPE_SLIP_PCT / 100), "sl": px * (1 - SL_PCT / 100), "tp": px * (1 + rule.get("tp", TP_PCT) / 100),
              "opened_ms": now, "age_min": 0, "mcap_sol": round(book.mcap, 1), "liq_usd": round(liq), "last_px": px, "snipe": True}
        st["next_id"] += 1
        s["open"].append(tr)
        s["entered"].append(book.mint)
        if rule.get("quiet"):
            continue
        ev_out.append(f"BUY  {_label(key)} {book.symbol} ({book.name[:18]}) NEW COIN liquidity ${liq:,.0f} | dev buy {ev.get('solAmount', 0)} SOL | "
                      f"mcap {book.mcap:.0f} SOL | SL {tr['sl']:.3g} / TP {tr['tp']:.3g} USD | {book.mint}")
    return ev_out


def scan_cross(st: dict, books: dict, now: int) -> list[str]:
    """Rule I: buy a coin whose market cap (USD) has just crossed the lower limit of its band."""
    ev = []
    for key, rule in RULES.items():
        if not rule.get("mcapcross"):
            continue
        lo, hi = rule["mcapcross"]
        s = st["sets"][key]
        for b in list(books.values()):
            if b.mint in s["entered"] or b.polled_ms == 0 or not b.px or b.dead:
                continue
            mc = b.px * SUPPLY
            if mc < lo:
                continue
            if now - b.polled_ms > 3 * MIN:
                s["last"][b.mint] = "price too old"
                continue
            if mc > hi:
                s["last"][b.mint] = "already above the band"
                continue
            if _free(s) < SIZE:
                s["last"][b.mint] = "no free fund"
                continue
            age = (now - b.created_ms) / MIN
            tr = {"id": st["next_id"], "set": key, "mint": b.mint, "name": b.name, "symbol": b.symbol, "ref": b.px,
                  "entry": b.px * (1 + SNIPE_SLIP_PCT / 100), "sl": b.px * (1 - SL_PCT / 100), "tp": b.px * (1 + rule.get("tp", TP_PCT) / 100),
                  "opened_ms": now, "age_min": round(age), "mcap_sol": round(b.mcap, 1), "mcap_usd": round(mc), "last_px": b.px}
            st["next_id"] += 1
            s["open"].append(tr)
            s["entered"].append(b.mint)
            s["last"][b.mint] = "PASSED"
            ev.append(f"BUY  {key} {b.symbol} ({b.name[:18]}) MCAP ${mc:,.0f} | age {age:.0f} min | "
                      f"SL {tr['sl']:.3g} / TP {tr['tp']:.3g} USD | {b.mint}")
    return ev


def on_liquidity(st: dict, book: Book, pair: dict, now: int) -> list[str]:
    """Rule LIQ: every set buys a coin once, the first time its PumpSwap pool is seen at or above the set's liquidity level."""
    liq, px = float((pair.get("liquidity") or {}).get("usd") or 0.0), float(pair.get("priceUsd") or 0.0)
    if pair.get("dexId") != "pumpswap" or liq <= 0 or px <= 0:
        return []
    before, book.liq_max, book.lq_ms = book.liq_max, max(book.liq_max, liq), now
    ev = []
    for key, rule in RULES.items():
        lvl = rule.get("liqcross")
        if not lvl or not before < lvl <= liq:
            continue
        s = st["sets"][key]
        if book.mint in s["entered"]:
            continue
        s["crossed"] = s.get("crossed", 0) + 1
        if _free(s) < SIZE:
            continue
        tr = {"id": st["next_id"], "set": key, "mint": book.mint, "name": book.name, "symbol": book.symbol, "ref": px,
              "entry": px * (1 + SLIP_PCT / 100), "sl": px * (1 - SL_PCT / 100), "tp": px * (1 + rule["tp"] / 100), "first_px": px,
              "opened_ms": now, "age_min": round((now - book.created_ms) / MIN), "liq_usd": round(liq), "last_px": px}
        st["next_id"] += 1
        s["open"].append(tr)
        s["entered"].append(book.mint)
        ev.append(f"BUY  {_label(key)} {book.symbol} ({book.name[:18]}) pool liquidity ${liq:,.0f} | age {tr['age_min']} min | "
                  f"SL {tr['sl']:.3g} / TP {tr['tp']:.3g} USD | {book.mint}")
    return ev


def carry_over(old: dict, new: dict) -> None:
    """Sets without a time exit keep their open trades when a new round starts."""
    for key, rule in RULES.items():
        if rule.get("no_time") and key in old["sets"]:
            new["sets"][key]["open"] = list(old["sets"][key]["open"])
            new["sets"][key]["entered"] = [t["mint"] for t in new["sets"][key]["open"]]
    new["next_id"] = max(new["next_id"], old["next_id"])


def finalize(st: dict, books: dict, now: int, stop: bool = False) -> dict:
    """Close what is still open at the last price seen and return a one-line summary of the round per set.
    Sets without a time exit stay open (see carry_over), unless the whole test is being stopped."""
    summ = {}
    for key, s in st["sets"].items():
        for tr in ([] if RULES[key].get("no_time") and not stop else list(s["open"])):
            _exit(st, key, tr, _last_px(tr, books), "ROUND END", now)
        cl = s["closed"]
        wins = sum(1 for t in cl if t["pnl"] > 0)
        summ[key] = {"trades": len(cl), "win": wins, "loss": len(cl) - wins, "net": round(sum(t["pnl"] for t in cl), 2)}
    return {"round": st["round"], "start_ms": st["start_ms"], "end_ms": now, "sets": summ}


# ---------------------------------------------------------------- report
def report(st: dict, books: dict, now: int, sol_usd: Optional[float] = None, final: bool = False) -> str:
    out = [f"📒 PUMP.FUN PAPER TEST (round {st['round']}) - {'FINAL RESULT' if final else 'SO FAR'}",
           f"Window: {_t(st['start_ms'])} → {_t(st['end_ms'])} IST | fund ${CAPITAL:g} per set, ${SIZE:g} per trade",
           COMMON_TEXT, ""]
    stt = st["stats"]
    out.append(f"new coins seen {stt['created']} | graduated {stt['graduated']} | coins in memory {len(books)} "
               f"(alive {sum(1 for b in books.values() if not b.dead)}) | price polls {stt.get('polls', 0)} (failed {stt.get('poll_errors', 0)})"
               + (f" | SOL ${sol_usd:.0f}" if sol_usd else ""))
    for key, rule in RULES.items():
        s = st["sets"][key]
        cl, op = s["closed"], s["open"]
        wins = [t for t in cl if t["pnl"] > 0]
        net = sum(t["pnl"] for t in cl)
        gw = sum(t["pnl"] for t in wins)
        gl = -sum(t["pnl"] for t in cl if t["pnl"] <= 0)
        pf = f"{gw / gl:.2f}" if gl > 0 else "-"
        unreal = 0.0
        for t in op:
            fill = _last_px(t, books) * (1 - SLIP_PCT / 100)
            qty = SIZE / t["entry"]
            unreal += qty * (fill - t["entry"]) - FEE_PCT / 100 * (SIZE + qty * fill)
        by = {}
        for t in cl:
            by[t["reason"]] = by.get(t["reason"], 0) + 1
        wr = f"{len(wins) / len(cl) * 100:.0f}%" if cl else "-"
        out += ["", f"set {key} ({rule['name']}): {RULE_TEXT[key]}",
                f"   trades {len(cl) + len(op)} | closed {len(cl)} (win {len(wins)} / loss {len(cl) - len(wins)}) | win rate {wr} | "
                f"net {net:+.2f}$ ({net / CAPITAL * 100:+.2f}% of fund) | profit factor {pf}"]
        if op:
            out.append(f"   open {len(op)}: unrealised {unreal:+.2f}$ (paper only)")
        if by:
            out.append("   closed by " + ", ".join(f"{k} {v}" for k, v in sorted(by.items())))
        if rule.get("liqcross"):
            out.append(f"   coins that reached this liquidity {s.get('crossed', 0)}")
            for t in (op + cl)[-3:]:
                out.append(f"   last: {t['symbol']} opened {_t(t['opened_ms'])} liq ${t.get('liq_usd', 0):,}" +
                           (f" -> {t['reason']} {t['pnl']:+.2f}$" if "pnl" in t else " (open)"))
            continue
        if rule.get("real_sl"):
            alt = 0.0
            for t in cl:
                e = t.get("first_px", t["ref"]) * (1 + SLIP_PCT / 100)
                q = SIZE / e
                alt += q * (t["exit"] - e) - FEE_PCT / 100 * (SIZE + q * t["exit"])
            out.append(f"   same trades bought at the first market price seen instead of launch price +{SNIPE_SLIP_PCT:g}%: net {alt:+.2f}$ | "
                       f"cancelled (could not be bought) {s.get('void', 0)}")
        if rule.get("snipe"):
            stt = st["stats"]
            out.append(f"   launches seen {stt['created']} | with liquidity >= $1k: {stt.get('liq1', 0)} | >= $5k: {stt.get('liq5', 0)} | >= $10k: {stt.get('liq10', 0)} | "
                       f"highest at launch ${stt.get('liq_max', 0):,.0f} | entered {len(s['entered'])} (entry slippage {SNIPE_SLIP_PCT:g}%)")
            for t in (op + cl)[-3:]:
                out.append(f"   last: {t['symbol']} opened {_t(t['opened_ms'])} liq ${t.get('liq_usd', 0):,}" +
                           (f" -> {t['reason']} {t['pnl']:+.2f}$" if "pnl" in t else " (open)"))
            continue
        why = {}
        for m, r in s["last"].items():
            if m not in s["entered"]:
                why[r] = why.get(r, 0) + 1
        fail = sorted(why.items(), key=lambda kv: -kv[1])[:7]
        if rule.get("top3"):
            out.append(f"   top-3 lookups via public Solana RPC: ok {st['stats'].get('top3_ok', 0)} / failed {st['stats'].get('top3_fail', 0)}")
        out.append(f"   funnel: coins checked {len(s['last'])} | entered {len(s['entered'])}"
                   + (" | the rest were last stopped by: " + ", ".join(f"{k} {v}" for k, v in fail) if fail else ""))
        for t in (op + cl)[-3:]:
            out.append(f"   last: {t['symbol']} opened {_t(t['opened_ms'], '%d %b %H:%M')} @ {t.get('mcap_sol', 0):.0f} SOL" +
                       (f" -> {t['reason']} {t['pnl']:+.2f}$" if "pnl" in t else " (open)"))
    if st.get("rounds"):
        out += ["", "earlier rounds (net $ per set):"]
        for r in st["rounds"][-5:]:
            out.append(f"   round {r['round']} {_t(r['start_ms'])}: " + " | ".join(f"{k} {v['net']:+.2f}$ ({v['win']}/{v['loss']})" for k, v in r["sets"].items()))
    out += ["", f"Assumptions: fee {FEE_PCT}% + slippage {SLIP_PCT}% every fill; SL/TP assumed filled at the level (real coins can gap past it); "
                "prices are polled every ~20-40 s, so a quick spike can be missed; a few trades prove nothing. Fake money.",
            "A pump.fun coin can lose most of its value in one minute (rug pull) - paper results look better than real ones."]
    return "\n".join(out)
