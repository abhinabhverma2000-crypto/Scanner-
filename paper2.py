"""
Paper trading, second test: SCALE-OUT with a trailing remainder (NO real money, NO keys).

Runs next to the first paper test and does not touch it. State lives inside paper.json under the key "scale".
One book, "scale": same entries as every other book (each alert opens one $SIZE fake trade), stop = the channel stop.
    R = distance entry -> stop.   TP1 = 0.6R, TP2 = 1.1R, TP3 = 2.0R, TP4 = 2.75R (same side as the trade)
    TP1 hit : sell 30%
    TP2 hit : sell 30%, stop moves to the entry price
    TP3 hit : stop trails up to TP1
    TP4 hit : stop trails up to TP2
    the last 40% is closed only when the (trailing) stop is hit, or when the 24 h test ends.
Costs: taker fee on every buy/sell + slippage on every fill, no leverage.
If a stop and a target are both touched inside the same minute the STOP is assumed first (stops moved by a target
in a minute only count from the next minute).
"""
from __future__ import annotations

import time
from collections import defaultdict
from typing import Optional

import hyperliquid as hl
import paper as P

MULTS = [0.6, 1.1, 2.0, 2.75]
SELL = [0.30, 0.30, 0.0, 0.0]            # share of the position sold at TP1..TP4 (the last 40% is trailed)
TEXT = ("TP1 0.6R sell 30% | TP2 1.1R sell 30% + stop to entry | TP3 2.0R stop to TP1 | TP4 2.75R stop to TP2 | "
        "last 40% trails")


def new_state(capital: float, size: float, hours: float, fee_pct: float, slip_pct: float, now_ms: int) -> dict:
    return {"version": 1, "invert": P.invert_on(), "rr11": P.rr11_on(), "start_ms": now_ms, "end_ms": int(now_ms + hours * 3600_000),
            "capital": capital, "size": size, "fee_pct": fee_pct, "slip_pct": slip_pct,
            "open": [], "closed": [], "finalized": False, "next_id": 1}


def _leg(sc: dict, tr: dict, frac: float, level: float, reason: str, ms: int) -> dict:
    d = P._d(tr["side"])
    fill = level * (1 - d * sc["slip_pct"] / 100)
    qty = frac * tr["size"] / tr["entry"]
    gross = qty * (fill - tr["entry"]) * d
    fees = sc["fee_pct"] / 100 * (frac * tr["size"] + qty * fill)
    leg = {"reason": reason, "frac": frac, "level": level, "fill": fill, "ms": ms, "pnl": gross - fees, "fees": fees}
    tr["legs"].append(leg)
    tr["rem"] = round(tr["rem"] - frac, 10)
    return leg


def _finish(sc: dict, tr: dict, reason: str, ms: int) -> dict:
    tr["exit_ms"] = ms
    tr["reason"] = reason
    tr["pnl"] = sum(l["pnl"] for l in tr["legs"])
    tr["fees"] = sum(l["fees"] for l in tr["legs"])
    sc["open"].remove(tr)
    sc["closed"].append(tr)
    return tr


def _fmt(t: dict) -> str:
    return f"{t['reason']:<5} {t['side']} {t['coin']} {t['tf']} total {t['pnl']:+.2f}$ (hit TP{sum(t['hit'])})" if sum(t["hit"]) else \
           f"{t['reason']:<5} {t['side']} {t['coin']} {t['tf']} total {t['pnl']:+.2f}$"


def _free(sc: dict) -> float:
    banked = sum(t["pnl"] for t in sc["closed"]) + sum(l["pnl"] for t in sc["open"] for l in t["legs"])
    used = sum(t["size"] * t["rem"] for t in sc["open"])
    return sc["capital"] + banked - used


def open_trades(sc: dict, signals: list, hl_ctx: dict, now_ms: int) -> list[str]:
    lines = []
    for r in signals:
        if not r.side or not r.stop:
            continue
        coin = r.symbol.split("/")[0]
        c = hl_ctx.get(coin)
        price = c.mark_price if c is not None else r.price
        if any(t["coin"] == coin for t in sc["open"]):
            continue
        if _free(sc) < sc["size"]:
            continue
        side, stop = r.side, r.stop
        if sc.get("invert"):                                       # trade the opposite way, stop mirrored around the price
            side = "SHORT" if side == "LONG" else "LONG"
            stop = 2 * price - stop
        d = P._d(side)
        risk = abs(price - stop)
        ok = (stop < price) if side == "LONG" else (stop > price)
        if not ok or risk <= 0:
            continue
        fill = price * (1 + d * sc["slip_pct"] / 100)
        tps = [price + d * m * risk for m in MULTS]
        if sc.get("rr11"):
            tps = [price + d * risk]                                  # 1:1 target, whole trade closes there
        sc["open"].append({"id": sc["next_id"], "book": "scale", "coin": coin, "tf": r.timeframe, "side": side,
                           "entry": fill, "sl0": stop, "sl": stop, "tps": tps, "hit": [0] * len(tps), "rr11": bool(sc.get("rr11")), "rem": 1.0,
                           "legs": [], "size": sc["size"], "opened_ms": now_ms, "checked_ms": now_ms, "first": True,
                           "pattern": (r.patterns or "").split(" (")[0]})
        sc["next_id"] += 1
        lines.append(f"OPEN  {side} {coin} {r.timeframe} @ {price:g}  SL {stop:g} ({risk / price * 100:.2f}%) "
                     f"TP1 {tps[0]:g} TP4 {tps[-1]:g}")
    return lines


def _on_tp(sc: dict, tr: dict, k: int, ms: int, events: list) -> None:
    tr["hit"][k] = 1
    d = P._d(tr["side"])
    if tr.get("rr11"):
        _leg(sc, tr, tr["rem"], tr["tps"][0], "TP1", ms)
        events.append(f"TP1 {tr['side']} {tr['coin']} {tr['tf']} [1:1 target, whole trade closed]")
        return
    if SELL[k] > 0:
        _leg(sc, tr, min(SELL[k], tr["rem"]), tr["tps"][k], f"TP{k + 1}", ms)
    new_sl = {1: tr["entry"], 2: tr["tps"][0], 3: tr["tps"][1]}.get(k)
    if new_sl is not None and (new_sl - tr["sl"]) * d > 0:          # a stop only ever moves in our favour
        tr["sl"] = new_sl
    leg = tr["legs"][-1] if SELL[k] > 0 else None
    note = f"sold {SELL[k] * 100:.0f}% {leg['pnl']:+.2f}$" if leg else "stop trails"
    events.append(f"TP{k + 1} {tr['side']} {tr['coin']} {tr['tf']} [{note}]")


def update_open(sc: dict, now_ms: int, delay: float = 0.6) -> list[str]:
    by_coin: dict[str, list] = defaultdict(list)
    for t in sc["open"]:
        by_coin[t["coin"]].append(t)
    events: list[str] = []
    for coin, trs in by_coin.items():
        start = min(P._floor_min(t["checked_ms"]) for t in trs)
        try:
            raw = hl._post({"type": "candleSnapshot",
                            "req": {"coin": coin, "interval": "1m", "startTime": start, "endTime": now_ms}})
        except Exception as e:
            print(f"[scale] could not check {coin}: {e}")
            continue
        time.sleep(delay)
        candles = sorted(raw, key=lambda c: int(c["t"]))
        for tr in list(trs):
            since = P._floor_min(tr["checked_ms"])
            seen_any = False
            done = False
            for c in candles:
                t = int(c["t"])
                if tr["first"] and t <= tr["opened_ms"]:
                    continue
                if t < since:
                    continue
                seen_any = True
                hi, lo = float(c["h"]), float(c["l"])
                long_ = tr["side"] == "LONG"
                if (lo <= tr["sl"]) if long_ else (hi >= tr["sl"]):      # stop first
                    if tr["sl"] == tr["sl0"]:
                        why = "SL"
                    elif abs(tr["sl"] - tr["entry"]) < 1e-12 * max(1.0, abs(tr["entry"])):
                        why = "BE"
                    else:
                        why = "TRAIL"
                    _leg(sc, tr, tr["rem"], tr["sl"], why, t)
                    events.append(_fmt(_finish(sc, tr, why, t)))
                    done = True
                    break
                for k in range(len(tr["tps"])):
                    if tr["hit"][k]:
                        continue
                    reached = (hi >= tr["tps"][k]) if long_ else (lo <= tr["tps"][k])
                    if not reached:
                        break
                    _on_tp(sc, tr, k, t, events)
                    if tr.get("rr11"):
                        events.append(_fmt(_finish(sc, tr, "TP1", t)))
                        done = True
                        break
                if done:
                    break
            if not done:
                tr["checked_ms"] = now_ms
                if seen_any:
                    tr["first"] = False
    return events


def finalize(sc: dict, hl_ctx: dict, now_ms: int) -> list[str]:
    events = []
    for tr in list(sc["open"]):
        c = hl_ctx.get(tr["coin"])
        mark = c.mark_price if c is not None else tr["entry"]
        _leg(sc, tr, tr["rem"], mark, "TIME", now_ms)
        events.append(_fmt(_finish(sc, tr, "TIME", now_ms)))
    sc["finalized"] = True
    return events


def report(sc: dict, hl_ctx: Optional[dict] = None, final: bool = False) -> str:
    cl, op = sc["closed"], sc["open"]
    wins = [t for t in cl if t["pnl"] > 0]
    net_closed = sum(t["pnl"] for t in cl)
    banked_open = sum(l["pnl"] for t in op for l in t["legs"])
    unreal = 0.0
    if hl_ctx:
        for t in op:
            c = hl_ctx.get(t["coin"])
            if c is not None:
                d = P._d(t["side"])
                unreal += t["rem"] * t["size"] / t["entry"] * (c.mark_price - t["entry"]) * d
    allt = cl + op
    hits = [sum(1 for t in allt if len(t["hit"]) > k and t["hit"][k]) for k in range(4)]
    reasons = defaultdict(int)
    for t in cl:
        reasons[t["reason"]] += 1
    gw = sum(t["pnl"] for t in wins)
    gl = -sum(t["pnl"] for t in cl if t["pnl"] <= 0)
    pf = f"{gw / gl:.2f}" if gl > 0 else "-"
    head = "SCALE-OUT PAPER TEST - FINAL RESULT" if final else "SCALE-OUT PAPER TEST - SO FAR"
    if sc.get("invert"):
        head = head.replace("SCALE-OUT", "SCALE-OUT [INVERTED]", 1)
    if sc.get("rr11"):
        head = head.replace("SCALE-OUT", "SCALE-OUT [1:1]", 1)
    out = [f"📒 {head}",
           f"Window: {P._t(sc['start_ms'])} → {P._t(sc['end_ms'])} IST | fund ${sc['capital']:g}, ${sc['size']:g} per trade",
           TEXT, "",
           f"trades taken {len(allt)} | closed {len(cl)} (win {len(wins)} / loss {len(cl) - len(wins)}) | still open {len(op)}",
           f"net of closed trades {net_closed:+.2f}$ ({net_closed / sc['capital'] * 100:+.2f}% of fund) | profit factor {pf}"]
    if op:
        out.append(f"open trades: already banked from partial sells {banked_open:+.2f}$"
                   + (f", unrealised on the rest {unreal:+.2f}$" if hl_ctx else ""))
    out.append(f"reached TP1 {hits[0]} | TP2 {hits[1]} | TP3 {hits[2]} | TP4 {hits[3]} (out of {len(allt)})")
    if reasons:
        out.append("closed by: " + ", ".join(f"{k} {v}" for k, v in sorted(reasons.items())))
    out += ["", f"Assumptions: taker fee {sc['fee_pct']}% + slippage {sc['slip_pct']}% on every fill, no leverage, "
                "stop assumed first if stop and target touch in the same minute.",
            "A few trades in one day prove nothing - use this as a first look, not a verdict."]
    return "\n".join(out)
