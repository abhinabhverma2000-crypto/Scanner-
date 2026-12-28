#!/usr/bin/env python3
"""Pump.fun PAPER-trading test (fake money): three rule sets A / B / C, each its own $1000 fund, $10 per trade.

Data: the free PumpPortal websocket (new coins, every trade of the coins we subscribe to, migrations). Everything below is a
pure function of those events, so it can be tested offline. No wallet, no keys, no real trade - paper only.

Per coin we keep: who holds how much (from every trade's new balance), the trades of the last 30 minutes, the market cap path.
From that:  age | market cap (in SOL) | bonding-curve progress | 30-min volume (SOL) | buy share | holders | top-10 share |
dev share + dev sold | bundle/sniper share (wallets that bought in the first 60 s) | price trend.

ASSUMPTIONS (mine - nothing here is proven to make money):
 * The rules (age 30-60 min etc.) are a starter set. Market-cap and volume limits are in SOL, not dollars, because SOL moved a lot
   since the rules were first written in dollars (the same SOL limits as the first dollar numbers at SOL ~ $170).
 * Holders are counted from the trades we saw since the coin was created (we subscribe to every new coin at birth). A gap while
   the listener restarts (about a minute every 6 h) can make a count a little low.
 * Costs: fee 1.25% + slippage 1.0% on every fill. SL -10% and TP +30% from the price at entry. SL / TP are assumed filled AT the
   level (a real pump coin can jump past the stop, so real losses can be bigger). Time exit: 60 minutes after the entry, at the
   last price seen.
 * One entry per coin per set. Fund $1000 and $10 per trade, so at most 100 open trades per set.
"""
from __future__ import annotations

import json
import time
from collections import deque
from datetime import datetime, timezone, timedelta
from typing import Optional

SUPPLY = 1_000_000_000.0          # every pump.fun coin has 1B tokens
V0_SOL = 30.0                     # virtual SOL at the start of the curve
GRAD_REAL_SOL = 85.0              # real SOL in the curve when it graduates to PumpSwap
MIN = 60_000
IST = timezone(timedelta(hours=5, minutes=30))

CAPITAL, SIZE = 1000.0, 10.0
FEE_PCT, SLIP_PCT = 1.25, 1.0
SL_PCT, TP_PCT, HOLD_MIN = 10.0, 30.0, 60
ROUND_HOURS = 24

# mcap limits in SOL, volume in SOL (see the note above)
RULES = {
    "A": {"name": "A fast", "age": (30, 60), "mcap": (88, 353), "prog": (0.30, 0.85), "graduated": False, "vol": 118,
          "buy_share": 0.55, "holders": 150, "top10": 25.0, "dev": 5.0, "bundle": 15.0},
    "B": {"name": "B strict", "age": (30, 60), "mcap": (118, 353), "prog": (0.40, 0.85), "graduated": False, "vol": 176,
          "buy_share": 0.60, "holders": 250, "top10": 20.0, "dev": 3.0, "bundle": 10.0},
    "C": {"name": "C graduated", "age": (60, 180), "mcap": (470, 1765), "prog": None, "graduated": True, "vol": 590,
          "buy_share": 0.55, "holders": 500, "top10": 25.0, "dev": 5.0, "bundle": 15.0},
}
RULE_TEXT = {
    "A": "age 30-60 min | mcap 88-353 SOL | curve 30-85% | 30-min volume >=118 SOL | buys >=55% | holders >=150 | top10 <25% | dev <5% | bundle <15%",
    "B": "age 30-60 min | mcap 118-353 SOL | curve 40-85% | 30-min volume >=176 SOL | buys >=60% | holders >=250 | top10 <20% | dev <3% | bundle <10%",
    "C": "graduated to PumpSwap | age 1-3 h | mcap 470-1765 SOL | 30-min volume >=590 SOL | buys >=55% | holders >=500 | top10 <25% | dev <5% | bundle <15%",
}
COMMON_TEXT = ("all sets: dev must not have sold, price not below its level 15 min ago and within 30% of its 30-min peak; "
               f"${SIZE:g} per trade from a ${CAPITAL:g} fund; SL -{SL_PCT:g}% / TP +{TP_PCT:g}% / time exit {HOLD_MIN} min; "
               f"fee {FEE_PCT}% + slippage {SLIP_PCT}% per side")


def _t(ms: int, fmt="%d %b %H:%M") -> str:
    return datetime.fromtimestamp(ms / 1000, IST).strftime(fmt)


# ---------------------------------------------------------------- one coin
class Book:
    """Everything we know about one coin."""

    def __init__(self, mint, name, symbol, creator, created_ms, mcap, vsol, initial_buy=0.0):
        self.mint, self.name, self.symbol, self.creator = mint, name, symbol, creator
        self.created_ms = created_ms
        self.bal: dict[str, float] = {}
        if creator and initial_buy > 0:
            self.bal[creator] = initial_buy
        self.dev_max = initial_buy
        self.first_buyers: set[str] = set()
        self.trades: deque = deque()          # (ts, is_buy, sol)
        self.hist: list = [(created_ms, mcap)]  # (ts, mcap in SOL), one sample every ~15 s
        self.mcap, self.vsol = mcap, vsol
        self.grad = False
        self.n_trades = 0
        self.last_ts = created_ms

    # ---- events
    def on_trade(self, ev: dict, now: int) -> None:
        w, buy = ev.get("traderPublicKey"), ev.get("txType") == "buy"
        self.n_trades += 1
        self.last_ts = now
        if w is not None and ev.get("newTokenBalance") is not None:
            b = float(ev["newTokenBalance"])
            if b > 0.5:
                self.bal[w] = b
            else:
                self.bal.pop(w, None)
            if w == self.creator:
                self.dev_max = max(self.dev_max, b)
        if buy and w and w != self.creator and now - self.created_ms <= MIN:
            self.first_buyers.add(w)
        self.trades.append((now, buy, float(ev.get("solAmount") or 0.0)))
        while self.trades and self.trades[0][0] < now - 30 * MIN:
            self.trades.popleft()
        self.set_price(ev, now)

    def set_price(self, ev: dict, now: int) -> Optional[float]:
        mc = ev.get("marketCapSol")
        if mc is None and ev.get("vSolInBondingCurve") and ev.get("vTokensInBondingCurve"):
            mc = float(ev["vSolInBondingCurve"]) / float(ev["vTokensInBondingCurve"]) * SUPPLY
        if mc is None:
            return None
        self.mcap = float(mc)
        if ev.get("vSolInBondingCurve") and ev.get("pool", "pump") == "pump":
            self.vsol = float(ev["vSolInBondingCurve"])
        if not self.hist or now - self.hist[-1][0] >= 15_000:
            self.hist.append((now, self.mcap))
            while self.hist and self.hist[0][0] < now - 45 * MIN:
                self.hist.pop(0)
        return self.mcap

    # ---- numbers used by the rules
    def progress(self) -> float:
        return max(0.0, (self.vsol - V0_SOL) / GRAD_REAL_SOL)

    def vol30(self, now: int) -> float:
        return sum(s for ts, _, s in self.trades if ts >= now - 30 * MIN)

    def buy_share(self, now: int) -> float:
        tr = [b for ts, b, _ in self.trades if ts >= now - 30 * MIN]
        return sum(1 for b in tr if b) / len(tr) if tr else 0.0

    def holders(self) -> int:
        return len(self.bal)

    def top10(self) -> float:
        return sum(sorted(self.bal.values(), reverse=True)[:10]) / SUPPLY * 100

    def dev_pct(self) -> float:
        return self.bal.get(self.creator, 0.0) / SUPPLY * 100

    def dev_sold(self) -> bool:
        return self.dev_max > 0 and self.bal.get(self.creator, 0.0) < 0.5 * self.dev_max

    def bundle(self) -> float:
        return sum(self.bal.get(w, 0.0) for w in self.first_buyers) / SUPPLY * 100

    def mcap_ago(self, now: int, minutes: int) -> Optional[float]:
        old = [m for ts, m in self.hist if ts <= now - minutes * MIN]
        return old[-1] if old else None

    def peak(self, now: int, minutes: int) -> float:
        v = [m for ts, m in self.hist if ts >= now - minutes * MIN]
        return max(v + [self.mcap])

    # ---- save / load
    def to_dict(self) -> dict:
        return {"mint": self.mint, "name": self.name, "symbol": self.symbol, "creator": self.creator, "created_ms": self.created_ms,
                "bal": self.bal, "dev_max": self.dev_max, "first_buyers": sorted(self.first_buyers), "trades": list(self.trades),
                "hist": self.hist, "mcap": self.mcap, "vsol": self.vsol, "grad": self.grad, "n_trades": self.n_trades, "last_ts": self.last_ts}

    @classmethod
    def from_dict(cls, d: dict) -> "Book":
        b = cls(d["mint"], d["name"], d["symbol"], d["creator"], d["created_ms"], d["mcap"], d["vsol"])
        b.bal, b.dev_max = d["bal"], d["dev_max"]
        b.first_buyers = set(d["first_buyers"])
        b.trades = deque(tuple(x) for x in d["trades"])
        b.hist, b.grad, b.n_trades, b.last_ts = [tuple(x) for x in d["hist"]], d["grad"], d["n_trades"], d["last_ts"]
        return b


def book_from_create(ev: dict, now: int) -> Book:
    mc = ev.get("marketCapSol")
    if mc is None and ev.get("vSolInBondingCurve") and ev.get("vTokensInBondingCurve"):
        mc = float(ev["vSolInBondingCurve"]) / float(ev["vTokensInBondingCurve"]) * SUPPLY
    return Book(ev["mint"], ev.get("name", "?"), ev.get("symbol", "?"), ev.get("traderPublicKey"), now, float(mc or 28.0),
                float(ev.get("vSolInBondingCurve") or 30.0), float(ev.get("initialBuy") or 0.0))


# ---------------------------------------------------------------- rules
def check(book: Book, rule: dict, now: int) -> Optional[str]:
    """None = every rule passes, else the name of the FIRST rule that failed (for the funnel in the report)."""
    age = (now - book.created_ms) / MIN
    if not (rule["age"][0] <= age <= rule["age"][1]):
        return "age"
    if rule["graduated"] != book.grad:
        return "graduation"
    if rule["prog"] and not (rule["prog"][0] <= book.progress() <= rule["prog"][1]):
        return "curve progress"
    if not (rule["mcap"][0] <= book.mcap <= rule["mcap"][1]):
        return "market cap"
    if book.vol30(now) < rule["vol"]:
        return "30-min volume"
    if book.buy_share(now) < rule["buy_share"]:
        return "buy share"
    if book.holders() < rule["holders"]:
        return "holders"
    if book.top10() >= rule["top10"]:
        return "top-10 share"
    if book.dev_pct() >= rule["dev"]:
        return "dev share"
    if book.dev_sold():
        return "dev sold"
    if book.bundle() >= rule["bundle"]:
        return "bundle/sniper"
    ago = book.mcap_ago(now, 15)
    if ago is None or book.mcap < ago:
        return "price vs 15 min ago"
    if book.mcap < 0.7 * book.peak(now, 30):
        return "far below 30-min peak"
    return None


# ---------------------------------------------------------------- paper engine
def new_state(now_ms: int, rnd: int = 1, rounds: Optional[list] = None) -> dict:
    return {"version": 1, "round": rnd, "start_ms": now_ms, "end_ms": now_ms + ROUND_HOURS * 3600_000, "next_id": 1,
            "rounds": rounds or [], "stats": {"created": 0, "graduated": 0, "events": 0},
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


def _fmt_exit(key: str, tr: dict) -> str:
    return f"{tr['reason']:<9} {key} {tr['symbol']} {tr['pnl']:+.2f}$ (fill {(tr['exit'] / tr['entry'] - 1) * 100:+.0f}% vs entry)"


def on_price(st: dict, mint: str, price_mcap: float, now: int) -> list[str]:
    """A new market cap for a coin: check the stop / target of every open trade on it (stop first)."""
    ev = []
    for key, s in st["sets"].items():
        for tr in [t for t in s["open"] if t["mint"] == mint]:
            tr["last_mcap"] = price_mcap
            if price_mcap <= tr["sl"]:
                ev.append(_fmt_exit(key, _exit(st, key, tr, tr["sl"], "SL", now)))
            elif price_mcap >= tr["tp"]:
                ev.append(_fmt_exit(key, _exit(st, key, tr, tr["tp"], "TP", now)))
    return ev


def expire(st: dict, books: dict, now: int) -> list[str]:
    ev = []
    for key, s in st["sets"].items():
        for tr in list(s["open"]):
            if now - tr["opened_ms"] >= HOLD_MIN * MIN:
                b = books.get(tr["mint"])
                last = (b.mcap if b else None) or tr.get("last_mcap") or tr["ref"]
                ev.append(_fmt_exit(key, _exit(st, key, tr, last, "TIME", now)))
    return ev


def scan(st: dict, books: dict, now: int) -> list[str]:
    """Check every coin that is in an age window against every rule set; open a paper trade when all rules pass."""
    ev = []
    for key, rule in RULES.items():
        s = st["sets"][key]
        for b in books.values():
            age = (now - b.created_ms) / MIN
            if not (rule["age"][0] <= age <= rule["age"][1]) or b.mint in s["entered"]:
                continue
            if rule["graduated"] != b.grad:
                continue
            why = check(b, rule, now)
            s["last"][b.mint] = why or "PASSED"           # the last result per coin, so the funnel counts COINS, not checks
            if why:
                continue
            if _free(s) < SIZE:
                s["last"][b.mint] = "no free fund"
                continue
            ref = b.mcap
            tr = {"id": st["next_id"], "set": key, "mint": b.mint, "name": b.name, "symbol": b.symbol, "ref": ref,
                  "entry": ref * (1 + SLIP_PCT / 100), "sl": ref * (1 - SL_PCT / 100), "tp": ref * (1 + TP_PCT / 100),
                  "opened_ms": now, "age_min": round(age), "holders": b.holders(), "vol30": round(b.vol30(now), 1),
                  "last_mcap": ref}
            st["next_id"] += 1
            s["open"].append(tr)
            s["entered"].append(b.mint)
            ev.append(f"BUY  {key} {b.symbol} ({b.name[:18]}) mcap {ref:.0f} SOL | age {age:.0f} min | holders {b.holders()} | "
                      f"vol {b.vol30(now):.0f} SOL | SL {tr['sl']:.0f} / TP {tr['tp']:.0f} SOL | {b.mint}")
    return ev


def finalize(st: dict, books: dict, now: int) -> dict:
    """Close what is still open at the last price seen and return a one-line summary of the round per set."""
    summ = {}
    for key, s in st["sets"].items():
        for tr in list(s["open"]):
            b = books.get(tr["mint"])
            last = (b.mcap if b else None) or tr.get("last_mcap") or tr["ref"]
            _exit(st, key, tr, last, "ROUND END", now)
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
    out.append(f"coins seen being created {stt['created']} | graduated {stt['graduated']} | coins in memory {len(books)}"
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
            b = books.get(t["mint"])
            m = (b.mcap if b else None) or t.get("last_mcap") or t["ref"]
            fill = m * (1 - SLIP_PCT / 100)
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
        why = {}
        for m, r in s["last"].items():
            if m not in s["entered"]:
                why[r] = why.get(r, 0) + 1
        fail = sorted(why.items(), key=lambda kv: -kv[1])[:7]
        out.append(f"   funnel: coins checked {len(s['last'])} | entered {len(s['entered'])}"
                   + (" | the rest were last stopped by: " + ", ".join(f"{k} {v}" for k, v in fail) if fail else ""))
        for t in (op + cl)[-3:]:
            out.append(f"   last: {t['symbol']} opened {_t(t['opened_ms'], '%d %b %H:%M')} @ {t['ref']:.0f} SOL" +
                       (f" -> {t['reason']} {t['pnl']:+.2f}$" if "pnl" in t else " (open)"))
    if st.get("rounds"):
        out += ["", "earlier rounds (net $ per set):"]
        for r in st["rounds"][-5:]:
            out.append(f"   round {r['round']} {_t(r['start_ms'])}: " + " | ".join(f"{k} {v['net']:+.2f}$ ({v['win']}/{v['loss']})" for k, v in r["sets"].items()))
    out += ["", f"Assumptions: fee {FEE_PCT}% + slippage {SLIP_PCT}% every fill; SL/TP assumed filled at the level (real coins can gap past it); "
                "a few trades prove nothing. Fake money.",
            "A pump.fun coin can lose most of its value in one minute (rug pull) - paper results look better than real ones."]
    return "\n".join(out)
