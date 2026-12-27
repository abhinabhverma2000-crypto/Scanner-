"""
Paper trading (NO real money, NO keys): follows the bot's alerts with fake money and reports the result.

Every alert opens one $SIZE paper trade in seven independent "books" (each book has its own fake fund):
    channel : target = middle of the channel,  stop = just beyond the channel line (the bot's levels)
    rr1     : same stop, target as far from entry as the stop (1:1)
    pct1..pct5 : target +1% / +2% / +3% / +4% / +5%, all with the same SMALL stop of -0.5% (mirrored for shorts)

Open trades are checked against real 1-minute Hyperliquid candles on every run.
If a stop and a target are both touched inside the same minute the STOP is assumed to hit first (pessimistic).
Costs: taker fee on both sides + slippage on both sides. No leverage (notional = SIZE).
"""
from __future__ import annotations

import json
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import hyperliquid as hl

PCT_STOP = 0.5                       # the small fixed stop (%) used by the pct books
PCT_TARGETS = [1, 2, 3, 4, 5]        # target % of the pct books
BOOKS = ["channel", "rr1"] + [f"pct{n}" for n in PCT_TARGETS]
BOOK_TEXT = {
    "channel": "TP = channel middle, SL = beyond the line",
    "rr1": "1:1 (TP as far as the stop)",
    **{f"pct{n}": f"TP +{n}% / SL -{PCT_STOP:g}%" for n in PCT_TARGETS},
}


# --------------------------------------------------------------------------- #
# state
# --------------------------------------------------------------------------- #
def invert_on() -> bool:
    """A file named invert_signals.txt in the repo = every test round that STARTS from now on trades each signal the opposite way
    (LONG signal -> SHORT trade and the other way round; stop and targets mirrored around the entry). Rounds already running are not touched."""
    import os
    return os.path.exists("invert_signals.txt")


def rr11_on() -> bool:
    """A file named one_to_one.txt in the repo = every test round that STARTS from now on closes the whole trade at a 1:1 target
    (target as far from the entry as the stop). Rounds already running are not touched."""
    import os
    return os.path.exists("one_to_one.txt")


RR11_NOTE = "1:1 TARGET: every book closes the whole trade at a target as far from the entry as its stop (books that only differed by target are now the same)"
INVERT_NOTE = "INVERTED TEST: every signal is traded the opposite way (LONG signal -> SHORT trade, SHORT signal -> LONG trade; stop and targets mirrored around the entry)"


def new_state(capital: float, size: float, hours: float, fee_pct: float, slip_pct: float, now_ms: int) -> dict:
    return {"version": 2, "invert": invert_on(), "rr11": rr11_on(), "books": list(BOOKS), "start_ms": now_ms, "end_ms": int(now_ms + hours * 3600_000),
            "capital": capital, "size": size, "fee_pct": fee_pct, "slip_pct": slip_pct,
            "open": [], "closed": [], "finalized": False, "next_id": 1}


def load(path: str) -> Optional[dict]:
    p = Path(path)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text())
    except Exception:
        return None


def save(path: str, st: dict) -> None:
    Path(path).write_text(json.dumps(st))


def _floor_min(ms: int) -> int:
    return ms - ms % 60_000


def _d(side: str) -> int:
    return 1 if side == "LONG" else -1


# --------------------------------------------------------------------------- #
# opening trades
# --------------------------------------------------------------------------- #
def levels(book: str, side: str, price: float, ch_stop: float, ch_tp: float) -> tuple[float, float]:
    d = _d(side)
    if book == "channel":
        return ch_stop, ch_tp
    if book == "rr1":
        return ch_stop, price + d * abs(price - ch_stop)
    if book.startswith("pct"):
        n = float(book[3:])
        return price * (1 - d * PCT_STOP / 100), price * (1 + d * n / 100)
    raise ValueError(book)


def _book_free(st: dict, book: str) -> float:
    realized = sum(t["pnl"] for t in st["closed"] if t["book"] == book)
    used = sum(t["size"] for t in st["open"] if t["book"] == book)
    return st["capital"] + realized - used


def open_trades(st: dict, signals: list, hl_ctx: dict, now_ms: int) -> list[str]:
    """signals = scanner Result objects (side/stop/tp_mid set). Returns text lines for the update message."""
    lines = []
    for r in signals:
        if not r.side or not r.stop or not r.tp_mid:
            continue
        coin = r.symbol.split("/")[0]
        c = hl_ctx.get(coin)
        price = c.mark_price if c is not None else r.price      # current price, not the old candle close
        side, r_stop, r_tp = r.side, r.stop, r.tp_mid
        if st.get("invert"):                                      # trade the opposite way, levels mirrored around the price
            side = "SHORT" if side == "LONG" else "LONG"
            r_stop, r_tp = 2 * price - r_stop, 2 * price - r_tp
        opened = []
        for book in BOOKS:
            if any(t["book"] == book and t["coin"] == coin for t in st["open"]):
                continue                                          # one open trade per coin per book
            if _book_free(st, book) < st["size"]:
                continue                                          # this book's fake fund is fully used
            sl, tp = levels(book, side, price, r_stop, r_tp)
            if st.get("rr11"):
                tp = price + _d(side) * abs(price - sl)               # 1:1 target
            ok = (sl < price < tp) if side == "LONG" else (tp < price < sl)
            if not ok:                                            # price already moved past a level
                continue
            d = _d(side)
            fill = price * (1 + d * st["slip_pct"] / 100)
            st["open"].append({"id": st["next_id"], "book": book, "coin": coin, "tf": r.timeframe,
                               "side": side, "entry": fill, "sl": sl, "tp": tp, "size": st["size"],
                               "opened_ms": now_ms, "checked_ms": now_ms, "first": True,
                               "pattern": (r.patterns or "").split(" (")[0]})
            st["next_id"] += 1
            opened.append(book)
        if opened:
            lines.append(f"OPEN  {side} {coin} {r.timeframe} @ {price:g}  [{', '.join(opened)}]" + ("  (inverted signal)" if st.get("invert") else ""))
    return lines


# --------------------------------------------------------------------------- #
# closing trades
# --------------------------------------------------------------------------- #
def _close(st: dict, tr: dict, level: float, reason: str, exit_ms: int) -> dict:
    d = _d(tr["side"])
    exit_fill = level * (1 - d * st["slip_pct"] / 100)
    qty = tr["size"] / tr["entry"]
    gross = qty * (exit_fill - tr["entry"]) * d
    fees = st["fee_pct"] / 100 * (tr["size"] + qty * exit_fill)
    done = dict(tr, exit=exit_fill, exit_ms=exit_ms, reason=reason, gross=gross, fees=fees, pnl=gross - fees)
    st["open"].remove(tr)
    st["closed"].append(done)
    return done


def _fmt_close(t: dict) -> str:
    return f"{t['reason']:<4} {t['side']} {t['coin']} {t['tf']} [{t['book']}] {t['pnl']:+.2f}$"


def update_open(st: dict, now_ms: int, delay: float = 0.6) -> list[str]:
    by_coin: dict[str, list] = defaultdict(list)
    for t in st["open"]:
        by_coin[t["coin"]].append(t)
    events: list[str] = []
    for coin, trs in by_coin.items():
        start = min(_floor_min(t["checked_ms"]) for t in trs)
        try:
            raw = hl._post({"type": "candleSnapshot",
                            "req": {"coin": coin, "interval": "1m", "startTime": start, "endTime": now_ms}})
        except Exception as e:
            print(f"[paper] could not check {coin}: {e}")
            continue
        time.sleep(delay)
        candles = sorted(raw, key=lambda c: int(c["t"]))
        for tr in list(trs):
            since = _floor_min(tr["checked_ms"])
            seen_any = False
            closed_now = False
            for c in candles:
                t = int(c["t"])
                if tr["first"] and t <= tr["opened_ms"]:
                    continue                                   # the candle we entered in: skip pre-entry prices
                if t < since:
                    continue
                seen_any = True
                hi, lo = float(c["h"]), float(c["l"])
                if tr["side"] == "LONG":
                    hit_sl, hit_tp = lo <= tr["sl"], hi >= tr["tp"]
                else:
                    hit_sl, hit_tp = hi >= tr["sl"], lo <= tr["tp"]
                if hit_sl:                                     # stop wins if both touched in one minute
                    events.append(_fmt_close(_close(st, tr, tr["sl"], "SL", t)))
                    closed_now = True
                    break
                if hit_tp:
                    events.append(_fmt_close(_close(st, tr, tr["tp"], "TP", t)))
                    closed_now = True
                    break
            if not closed_now:
                tr["checked_ms"] = now_ms
                if seen_any:
                    tr["first"] = False
    return events


def finalize(st: dict, hl_ctx: dict, now_ms: int) -> list[str]:
    events = []
    for tr in list(st["open"]):
        c = hl_ctx.get(tr["coin"])
        mark = c.mark_price if c is not None else tr["entry"]
        events.append(_fmt_close(_close(st, tr, mark, "TIME", now_ms)))
    st["finalized"] = True
    return events


# --------------------------------------------------------------------------- #
# reporting
# --------------------------------------------------------------------------- #
IST = timezone(timedelta(hours=5, minutes=30))


def _t(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, IST).strftime("%d %b %H:%M")


def book_stats(st: dict, book: str, hl_ctx: Optional[dict] = None) -> dict:
    cl = [t for t in st["closed"] if t["book"] == book]
    wins = [t for t in cl if t["pnl"] > 0]
    losses = [t for t in cl if t["pnl"] <= 0]
    op = [t for t in st["open"] if t["book"] == book]
    unreal = 0.0
    if hl_ctx:
        for t in op:
            c = hl_ctx.get(t["coin"])
            if c is not None:
                d = _d(t["side"])
                qty = t["size"] / t["entry"]
                unreal += qty * (c.mark_price - t["entry"]) * d
    return {"n": len(cl), "wins": len(wins), "losses": len(losses), "open": len(op),
            "net": sum(t["pnl"] for t in cl), "fees": sum(t["fees"] for t in cl), "unreal": unreal,
            "gross_win": sum(t["pnl"] for t in wins), "gross_loss": -sum(t["pnl"] for t in losses)}


def report(st: dict, hl_ctx: Optional[dict] = None, final: bool = False) -> str:
    head = "PAPER TRADING - FINAL RESULT" if final else "PAPER TRADING - SO FAR"
    if st.get("invert"):
        head = head.replace("PAPER TRADING", "PAPER TRADING [INVERTED]", 1)
    if st.get("rr11"):
        head = head.replace("PAPER TRADING", "PAPER TRADING [1:1]", 1)
    out = [f"📒 {head}",
           f"Window: {_t(st['start_ms'])} → {_t(st['end_ms'])} IST | fund ${st['capital']:g} per book, ${st['size']:g} per trade",
           INVERT_NOTE if st.get("invert") else ""]
    if st.get("rr11"):
        out.append(RR11_NOTE)
    out.append("")
    for b in BOOKS:
        s = book_stats(st, b, hl_ctx)
        wr = f"{s['wins'] / s['n'] * 100:.0f}%" if s["n"] else "-"
        pf = f"{s['gross_win'] / s['gross_loss']:.2f}" if s["gross_loss"] > 0 else "-"
        line = (f"{b:<8} {BOOK_TEXT[b]}\n"
                f"   closed {s['n']} (win {s['wins']} / loss {s['losses']}) | win rate {wr} | "
                f"net {s['net']:+.2f}$ ({s['net'] / st['capital'] * 100:+.2f}% of fund) | profit factor {pf}")
        if s["open"]:
            line += f"\n   still open: {s['open']}" + (f" (unrealised {s['unreal']:+.2f}$)" if hl_ctx else "")
        out.append(line)
    out += ["",
            f"Assumptions: taker fee {st['fee_pct']}% + slippage {st['slip_pct']}% on each side, no leverage, "
            "stop assumed first if stop and target touch in the same minute.",
            "A few trades in one day prove nothing - use this as a first look, not a verdict."]
    return "\n".join(out)
