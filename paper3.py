"""
PRO INDICATOR paper test (NO real money, NO keys). Runs next to the other paper tests; state lives in paper.json under "pro".

Entries: every PRO INDICATOR signal (see proindicator.py) on every scanned coin/timeframe opens a $SIZE fake trade at the
current price, if the price is still between the stop and TP1. Two books (own fake fund each):
  pro_own   : the indicator's own management: sell 25/25/20/10/10/10 % at TP1..TP6, stop fixed until TP3,
              then stop -> entry (TP3, TP4), -> middle of TP2/TP3 (TP5), TP6 closes the rest.
  pro_rules : the same signals and levels with YOUR rules: sell 30% at TP1, 30% at TP2 + stop to entry, last 40% trails
              (TP3 -> stop at TP1, TP4 -> stop at TP2), closed only by the trailing stop or at the end of the test.
Costs: taker fee on every fill + slippage, no leverage. Stop assumed first if stop and target are touched in the same minute.
"""
from __future__ import annotations

import time
from collections import defaultdict
from typing import Optional

import hyperliquid as hl
import paper as P

CONF = {
    "pro_own": {"text": "indicator's own: sell 25/25/20/10/10/10% at TP1-TP6, stop fixed until TP3, then entry, TP6 closes",
                "sells": [0.25, 0.25, 0.20, 0.10, 0.10, 0.10],
                "stops": {2: ("entry",), 3: ("entry",), 4: ("mid", 1, 2)}},
    "pro_rules": {"text": "your rules: 30% at TP1, 30% at TP2 + stop to entry, 40% trails (TP3 stop=TP1, TP4 stop=TP2)",
                  "sells": [0.30, 0.30, 0.0, 0.0],
                  "stops": {1: ("entry",), 2: ("tp", 0), 3: ("tp", 1)}},
}
CONF["ema_own"] = {"text": "script's own levels: sell 25% at each of TP1-TP4 (1R,2R,3R,4R), stop fixed",
                   "sells": [0.25, 0.25, 0.25, 0.25], "stops": {}}
CONF["ema_rules"] = {"text": "your rules: 30% at TP1 (1R), 30% at TP2 (2R) + stop to entry, 40% trails (TP3 stop=TP1, TP4 stop=TP2)",
                     "sells": [0.30, 0.30, 0.0, 0.0], "stops": {1: ("entry",), 2: ("tp", 0), 3: ("tp", 1)}}
BOOKS = ["pro_own", "pro_rules"]
CONF["emarsi_own"] = dict(CONF["ema_own"], text="script's own levels (25% at each TP1-TP4), only RSI-filtered signals")
CONF["emarsi_rules"] = dict(CONF["ema_rules"], text="your rules (30/30 + stop to entry, 40% trails), only RSI-filtered signals")
CONF["ptp_own"] = dict(CONF["pro_own"], text="indicator's own booking/stop, only trades with RSI ok and probability >= 70%")
CONF["ptp_rules"] = dict(CONF["pro_rules"], text="your rules (30/30 + stop to entry, 40% trails), only trades with RSI ok and probability >= 70%")
PTP_BOOKS = ["ptp_own", "ptp_rules"]
CONF["ptp2_own"] = dict(CONF["pro_own"], text="indicator's own booking/stop, only trades with RSI ok (no probability filter)")
CONF["ptp2_rules"] = dict(CONF["pro_rules"], text="your rules (30/30 + stop to entry, 40% trails), only trades with RSI ok (no probability filter)")
PTP2_BOOKS = ["ptp2_own", "ptp2_rules"]
CONF["ptp3_own"] = dict(CONF["pro_own"], text="indicator's own booking/stop, only when the TC lines and the Entry/TP/SL lines coincide")
CONF["ptp3_rules"] = dict(CONF["pro_rules"], text="your rules (30/30 + stop to entry, 40% trails), only when the TC lines and the Entry/TP/SL lines coincide")
PTP3_BOOKS = ["ptp3_own", "ptp3_rules"]
CONF["proctc_own"] = {"text": "indicator's own booking 25/25/20/10/10/10% at TP1-TP6, but stop goes to ENTRY (cost to cost) as soon as TP2 is hit",
                      "sells": [0.25, 0.25, 0.20, 0.10, 0.10, 0.10],
                      "stops": {1: ("entry",), 2: ("entry",), 3: ("entry",), 4: ("mid", 1, 2)}}
PROCTC_BOOKS = ["proctc_own"]
CONF["protp1_own"] = {"text": "indicator's own booking 25/25/20/10/10/10% at TP1-TP6, stop moves to a little BELOW TP1 (25% of the way back toward entry) as soon as TP2 is hit",
                      "sells": [0.25, 0.25, 0.20, 0.10, 0.10, 0.10],
                      "stops": {1: ("tpb", 0, 0.25), 2: ("tpb", 0, 0.25), 3: ("tpb", 0, 0.25), 4: ("mid", 1, 2)}}
PROTP1_BOOKS = ["protp1_own"]
T1_SETUPS = {"t1_pro": "PRO INDICATOR signals", "t1_ptp": "PRO TESTING PHASE 1 signals (RSI ok + probability >= 70%)",
             "t1_ptp2": "PRO TESTING PHASE 2 signals (RSI ok)", "t1_ptp3": "PRO TESTING PHASE 3 signals (TC lines = Entry/TP/SL lines)",
             "t1_ema": "EMA21 PRO signals", "t1_emarsi": "EMA21 + RSI FILTER signals"}
for _b, _txt in T1_SETUPS.items():
    CONF[_b] = {"text": f"{_txt}: sell 100% at the small THH Pro TP1 (0.61 ATR), stop = that setup's own stop", "sells": [1.0], "stops": {}}
T1_BOOKS = list(T1_SETUPS)
CONF["t5_pro"] = {"text": "THH Pro signals on 3m and 5m only, whole trade closed at the small THH Pro TP1 (0.61 ATR); stop = 1 ATR (the script's stop)",
                  "sells": [1.0], "stops": {}}
T5_BOOKS = ["t5_pro"]
PB_BOOKS_DEF = {   # book: (target %, stop %) - stop % None = the indicator's own 1 ATR stop
    "pb3": (3.0, 0.5), "pb4": (4.0, 0.5), "pb3a": (3.0, None), "pb4a": (4.0, None)}
for _b, (_tp, _sl) in PB_BOOKS_DEF.items():
    CONF[_b] = {"text": f"THH Pro signals, whole trade closed at +{_tp:g}% from the signal close; stop = " +
                        (f"{_sl:g}% from the signal close" if _sl else "the indicator's own stop (1 ATR)"),
                "sells": [1.0], "stops": {}}
PB_BOOKS = list(PB_BOOKS_DEF)
PB_NAME = "PRO INDICATOR BIG TARGET"
PB_SIGNAL_TEXT = ("same THH Pro signals as PRO INDICATOR (no filter, all timeframes); the whole trade closes at a big fixed target "
                  "(+3% or +4% from the signal close) like the best trendline books; stop is either 0.5% (like those books) or the indicator's own 1 ATR stop")
SMC_BOOKS = ["smc_swing", "smc_rr3", "smc_rr5"]
SMC_NAME = "STOCK SMC TEST"
SMC_TARGET_TEXT = {"smc_swing": "target = next 1h swing point (needs at least 1:2)", "smc_rr3": "target = 1:3 risk-reward", "smc_rr5": "target = 1:5 risk-reward"}
for _b, _t in SMC_TARGET_TEXT.items():
    CONF[_b] = {"text": f"SMC 5-step setups; whole trade closed at the target ({_t}); stop beyond the entry zone / 15m swing point", "sells": [1.0], "stops": {}}
SMC_SIGNAL_TEXT = ("course model with NO candle below 15 minutes: 1h bias from swing structure + only 02:00-05:00 / 07:00-10:00 New York time + Asia high/low "
                   "(London in the NY window) taken out first + 15m shift to the 1h direction + 30m order block / FVG / inverted FVG entry; top-40 volume coins")
SMC2_NAME = "CRYPTO SMC TEST"
SMC2_SIGNAL_TEXT = ("same SMC 5-step rules and the same 15m+ time frames as phase 1 (1h bias, 15m shift, 30m order block / FVG / inverted FVG, last Asia "
                    "high/low taken out first), but NO trading-time window because crypto runs 24 hours; one setup per coin and side per 3-hour slot; top-40 volume coins")
NYORB_RR = {"orb_rr1": [1], "orb_rr2": [2], "orb_rr3": [3], "orb_ctc2": [1, 2], "orb_ctc3": [1, 3]}   # book: targets as multiples of the stop distance
NYORB_BOOKS = list(NYORB_RR)
NYORB_NAME = "15 MINUTES CANDLE NEW YORK TESTING"
for _b, _ks in NYORB_RR.items():
    if len(_ks) == 2:
        CONF[_b] = {"text": f"same entry (retest) and stop; at TP1 = {_ks[0]}x the stop distance sell 50% and move the stop to ENTRY (cost to cost); the other 50% closes at {_ks[1]}x the stop distance",
                    "sells": [0.5, 0.5], "stops": {0: ("entry",)}}
        continue
    _k = _ks[0]
    CONF[_b] = {"text": f"first 5m close outside the 9:30 New York 15m candle, entry on the retest of the range; stop = the 15m candle's opposite end; whole trade closed at {_k}x the stop distance",
                "sells": [1.0], "stops": {}}
NYORB_SIGNAL_TEXT = ("at 9:30 New York time (20:00 IST in winter) the first 15-minute candle gives the range high/low; the first 5-minute candle that closes "
                     "is NOT the entry; the trade is entered on the RETEST, a later 5-minute candle that comes back to the range level and closes beyond it again (LONG above, SHORT below); stop = the 15m candle's low (long) or high (short); "
                     "target 1:1, 1:2 or 1:3 (target is my assumption); plus two books that sell 50% at 1:1, move the stop to entry (cost to cost) and let the rest run to 1:2 or 1:3; one trade per coin per day, until 16:00 New York time; top-40 volume crypto coins PLUS gold, silver, platinum, copper, oil, natural gas, EUR, JPY, S&P 500, Nasdaq-100 and big US stocks (Hyperliquid xyz markets)")
NYORBG_NAME = "NEW YORK CANDLE GOLD ONLY"
NYORBG_SIGNAL_TEXT = ("exactly the same rules and books as 15 MINUTES CANDLE NEW YORK TESTING (9:30 New York 15m range, 5m breakout close is not the entry, "
                      "entry on the retest, stop = the 15m candle's opposite end, targets 1:1 / 1:2 / 1:3 and the two 50%-at-1:1-then-stop-to-entry books) "
                      "but ONLY gold (Hyperliquid xyz:GOLD), at most one trade per day")
T5B_MIN_PCT = 0.7
CONF["t5b_pro"] = {"text": f"THH Pro signals on 3m and 5m only, whole trade closed at the target = max(THH Pro TP1, {T5B_MIN_PCT}% from the signal close); stop = 1 ATR",
                   "sells": [1.0], "stops": {}}
T5B_BOOKS = ["t5b_pro"]
T5B_NAME = "5 MIN TEST PHASE 0.7%"
T5B_SIGNAL_TEXT = (f"same 3m/5m THH Pro signals as the 5 MIN TEST PHASE, but the target is at least {T5B_MIN_PCT}% away from the signal close "
                   "(the small THH Pro TP1 is used only when it is already further away); the whole trade closes there; stop 1 ATR")
T5_NAME = "5 MIN TEST PHASE"
T5_SIGNAL_TEXT = ("THH Pro signal (RSI4/MACD/UT-Bot, no other filter) on the 3m and 5m charts only; the whole trade is closed at the small "
                  "THH Pro TP1 (0.61 ATR); stop 1 ATR. 3m is scanned for the 80 biggest-volume coins, 5m for all coins")
T1_NAME = "TP1 ONLY"
T1_SIGNAL_TEXT = ("every setup's own signals, but the whole trade is closed at the small THH Pro TP1 (0.61 ATR from the signal candle close); "
                  "stop is the setup's own stop. One fund of $1000 per setup")
PROTP1_NAME = "PRO INDICATOR TP1-STOP"
PROTP1_SIGNAL_TEXT = ("same THH Pro signals and levels as PRO INDICATOR (no filter), but after TP2 the stop moves to a little below TP1 "
                      "(for a SHORT: a little above TP1)")
PROCTC_NAME = "PRO INDICATOR CTC"
PROCTC_SIGNAL_TEXT = ("same THH Pro signals and levels as PRO INDICATOR (no filter), but the stop moves to entry (cost to cost) "
                      "right after TP2")
PTP3_NAME = "PRO TESTING PHASE 3"
PTP3_SIGNAL_TEXT = ("THH Pro signal, but only when the script's TC lines and its normal Entry/SL/TP lines sit on the same prices "
                    "(= the main engine takes the same signal; no RSI or probability filter)")
PTP2_NAME = "PRO TESTING PHASE 2"
PTP2_SIGNAL_TEXT = ("THH Pro signal (RSI4/MACD/UT-Bot) AND RSI(4) agrees (no LONG when > 70, no SHORT when < 30). "
                    "No probability filter (that is Phase 1)")
PTP_NAME = "PRO TESTING PHASE"
PTP_SIGNAL_TEXT = ("THH Pro signal (RSI4/MACD/UT-Bot) AND RSI(4) agrees (no LONG when > 70, no SHORT when < 30) AND the script's "
                   "probability C1 >= 70% in the signal's direction")
EMA_BOOKS = ["ema_own", "ema_rules"]
EMARSI_BOOKS = ["emarsi_own", "emarsi_rules"]
EMARSI_NAME = "EMA21 + RSI FILTER"
EMARSI_SIGNAL_TEXT = ("same EMA21 PRO signals, but only if RSI(4) agrees: no LONG when RSI(4) > 70 (overbought), "
                      "no SHORT when RSI(4) < 30 (oversold); no trendline/channel logic")
NAME = "PRO INDICATOR"
EMA_NAME = "EMA21 PRO"
EMA_SIGNAL_TEXT = "EMA21 cross + retest + counter candle + confirmation candle; SL = breakout candle extreme, TP1-4 = 1R/2R/3R/4R"
SIGNAL_TEXT = "RSI(4)>EMA13 + MACD(5,12,6) + UT-Bot(ATR7); SL 1 ATR, TP1-6 = 0.61/1.12/1.96/2.75/3.8/5.0 ATR"


def new_state(capital, size, hours, fee_pct, slip_pct, now_ms, books=None, name=None, signal_text=None) -> dict:
    return {"version": 2, "invert": P.invert_on(), "rr11": P.rr11_on(), "books": list(books or BOOKS), "name": name or NAME, "signal_text": signal_text or SIGNAL_TEXT, "start_ms": now_ms, "end_ms": int(now_ms + hours * 3600_000),
            "capital": capital, "size": size, "fee_pct": fee_pct, "slip_pct": slip_pct,
            "open": [], "closed": [], "finalized": False, "next_id": 1}


def _leg(st, tr, frac, level, reason, ms):
    d = P._d(tr["side"])
    fill = level * (1 - d * st["slip_pct"] / 100)
    qty = frac * tr["size"] / tr["entry"]
    gross = qty * (fill - tr["entry"]) * d
    fees = st["fee_pct"] / 100 * (frac * tr["size"] + qty * fill)
    tr["legs"].append({"reason": reason, "frac": frac, "level": level, "fill": fill, "ms": ms, "pnl": gross - fees, "fees": fees})
    tr["rem"] = round(tr["rem"] - frac, 10)


def _finish(st, tr, reason, ms):
    tr["exit_ms"], tr["reason"] = ms, reason
    tr["pnl"] = sum(l["pnl"] for l in tr["legs"])
    tr["fees"] = sum(l["fees"] for l in tr["legs"])
    st["open"].remove(tr)
    st["closed"].append(tr)
    return tr


def _fmt(t):
    return f"{t['reason']:<5} {t['side']} {t['coin']} {t['tf']} [{t['book']}] {t['pnl']:+.2f}$ (TP hit {sum(t['hit'])})"


def _free(st, book):
    banked = sum(t["pnl"] for t in st["closed"] if t["book"] == book) + \
        sum(l["pnl"] for t in st["open"] if t["book"] == book for l in t["legs"])
    used = sum(t["size"] * t["rem"] for t in st["open"] if t["book"] == book)
    return st["capital"] + banked - used


def open_trades(st, signals: list, hl_ctx: dict, now_ms: int) -> list[str]:
    lines = []
    for s in signals:                                    # signals: dicts from proindicator.latest_signal (+ "coin")
        coin = s["coin"]
        c = hl_ctx.get(coin)
        if c is None:
            continue
        price = c.mark_price
        open_ms = now_ms
        if s.get("fill_price") is not None:              # replayed setup: the trade starts at its own fill time/price
            if s["fill_ms"] < st["start_ms"]:
                continue
            price, open_ms = s["fill_price"], s["fill_ms"]
        if st.get("invert"):                             # trade the opposite way, stop and targets mirrored around the entry price
            s = dict(s, side=("SHORT" if s["side"] == "LONG" else "LONG"), sl=2 * price - s["sl"], tps=[2 * price - x for x in s["tps"]])
        d = P._d(s["side"])
        if st.get("rr11"):                               # 1:1 target: as far from the entry price as the stop; whole trade closes there
            s = dict(s, tps=[price + d * abs(price - s["sl"])])
        if not ((s["sl"] < price < s["tps"][0]) if d == 1 else (s["tps"][0] < price < s["sl"])):
            continue                                     # price already past the stop or TP1
        opened = []
        for book in st.get("books", BOOKS):
            if s.get("only") and book not in s["only"]:  # signal belongs to one particular book only
                continue
            if any(t["book"] == book and t["coin"] == coin for t in st["open"]):
                continue
            if _free(st, book) < st["size"]:
                continue
            n = 1 if st.get("rr11") else len(CONF[book]["sells"])
            st["open"].append({"rr11": bool(st.get("rr11")), "id": st["next_id"], "book": book, "coin": coin, "tf": s["tf"], "side": s["side"],
                               "entry": price * (1 + d * st["slip_pct"] / 100), "sl0": s["sl"], "sl": s["sl"],
                               "tps": s["tps"][:n], "hit": [0] * n, "rem": 1.0, "legs": [], "size": st["size"],
                               "opened_ms": open_ms, "checked_ms": open_ms, "first": True, "signal_ms": s["bar_ts"]})
            st["next_id"] += 1
            opened.append(book)
        if opened:
            lines.append(f"OPEN  {s['side']} {coin} {s['tf']} @ {price:g}  SL {s['sl']:g} TP1 {s['tps'][0]:g}  [{', '.join(opened)}]")
    return lines


def _new_stop(tr, rule):
    if rule[0] == "entry":
        return tr["entry"]
    if rule[0] == "tp":
        return tr["tps"][rule[1]]
    if rule[0] == "tpb":                                  # a little on the entry side of a TP: tp - frac * (tp - entry)
        return tr["tps"][rule[1]] - rule[2] * (tr["tps"][rule[1]] - tr["entry"])
    return (tr["tps"][rule[1]] + tr["tps"][rule[2]]) / 2


def _on_tp(st, tr, k, ms, events):
    conf = CONF[tr["book"]]
    tr["hit"][k] = 1
    d = P._d(tr["side"])
    frac = tr["rem"] if tr.get("rr11") else min(conf["sells"][k], tr["rem"])
    note = "stop trails"
    if frac > 0:
        _leg(st, tr, frac, tr["tps"][k], f"TP{k + 1}", ms)
        note = f"sold {frac * 100:.0f}% {tr['legs'][-1]['pnl']:+.2f}$"
    rule = None if tr.get("rr11") else conf["stops"].get(k)
    if rule:
        new = _new_stop(tr, rule)
        if (new - tr["sl"]) * d > 0:
            tr["sl"] = new
    events.append(f"TP{k + 1} {tr['side']} {tr['coin']} {tr['tf']} [{tr['book']}: {note}]")
    if tr["rem"] <= 1e-9:
        events.append(_fmt(_finish(st, tr, f"TP{k + 1}", ms)))


def update_open(st, now_ms, delay=0.6) -> list[str]:
    by_coin = defaultdict(list)
    for t in st["open"]:
        by_coin[t["coin"]].append(t)
    events: list[str] = []
    for coin, trs in by_coin.items():
        start = min(P._floor_min(t["checked_ms"]) for t in trs)
        try:
            raw = hl._post({"type": "candleSnapshot",
                            "req": {"coin": coin, "interval": "1m", "startTime": start, "endTime": now_ms}})
        except Exception as e:
            print(f"[pro] could not check {coin}: {e}")
            continue
        time.sleep(delay)
        candles = sorted(raw, key=lambda c: int(c["t"]))
        for tr in list(trs):
            since = P._floor_min(tr["checked_ms"])
            seen_any, done = False, False
            for c in candles:
                t = int(c["t"])
                if (tr["first"] and t <= tr["opened_ms"]) or t < since:
                    continue
                seen_any = True
                hi, lo = float(c["h"]), float(c["l"])
                long_ = tr["side"] == "LONG"
                if (lo <= tr["sl"]) if long_ else (hi >= tr["sl"]):
                    if tr["sl"] == tr["sl0"]:
                        why = "SL"
                    elif abs(tr["sl"] - tr["entry"]) < 1e-12 * max(1.0, abs(tr["entry"])):
                        why = "BE"
                    else:
                        why = "TRAIL"
                    _leg(st, tr, tr["rem"], tr["sl"], why, t)
                    events.append(_fmt(_finish(st, tr, why, t)))
                    done = True
                    break
                for k in range(len(tr["tps"])):
                    if tr["hit"][k]:
                        continue
                    if not ((hi >= tr["tps"][k]) if long_ else (lo <= tr["tps"][k])):
                        break
                    _on_tp(st, tr, k, t, events)
                    if tr not in st["open"]:
                        done = True
                        break
                if done:
                    break
            if not done:
                tr["checked_ms"] = now_ms
                if seen_any:
                    tr["first"] = False
    return events


def finalize(st, hl_ctx, now_ms) -> list[str]:
    events = []
    for tr in list(st["open"]):
        c = hl_ctx.get(tr["coin"])
        mark = c.mark_price if c is not None else tr["entry"]
        _leg(st, tr, tr["rem"], mark, "TIME", now_ms)
        events.append(_fmt(_finish(st, tr, "TIME", now_ms)))
    st["finalized"] = True
    return events


def report(st, hl_ctx: Optional[dict] = None, final=False) -> str:
    nm = st.get("name", NAME)
    head = f"{nm} PAPER TEST - FINAL RESULT" if final else f"{nm} PAPER TEST - SO FAR"
    if st.get("invert"):
        head = head.replace(" PAPER TEST", " [INVERTED] PAPER TEST", 1)
    if st.get("rr11"):
        head = head.replace(" PAPER TEST", " [1:1] PAPER TEST", 1)
    out = [f"📒 {head}", f"Window: {P._t(st['start_ms'])} → {P._t(st['end_ms'])} IST | fund ${st['capital']:g} per book, ${st['size']:g} per trade",
           f"Signal: {st.get('signal_text', SIGNAL_TEXT)}", ""]
    if st.get("invert"):
        out.insert(3, P.INVERT_NOTE)
    if st.get("rr11"):
        out.insert(3, P.RR11_NOTE)
    for b in st.get("books", BOOKS):
        cl = [t for t in st["closed"] if t["book"] == b]
        op = [t for t in st["open"] if t["book"] == b]
        wins = [t for t in cl if t["pnl"] > 0]
        net = sum(t["pnl"] for t in cl)
        gw = sum(t["pnl"] for t in wins)
        gl = -sum(t["pnl"] for t in cl if t["pnl"] <= 0)
        pf = f"{gw / gl:.2f}" if gl > 0 else "-"
        banked = sum(l["pnl"] for t in op for l in t["legs"])
        unreal = 0.0
        if hl_ctx:
            for t in op:
                c = hl_ctx.get(t["coin"])
                if c is not None:
                    unreal += t["rem"] * t["size"] / t["entry"] * (c.mark_price - t["entry"]) * P._d(t["side"])
        allt = cl + op
        n = 1 if st.get("rr11") else len(CONF[b]["sells"])
        hits = [sum(1 for t in allt if len(t["hit"]) > k and t["hit"][k]) for k in range(n)]
        reasons = defaultdict(int)
        for t in cl:
            reasons[t["reason"]] += 1
        wr = f"{len(wins) / len(cl) * 100:.0f}%" if cl else "-"
        line = (f"{b}: {CONF[b]['text']}\n   trades {len(allt)} | closed {len(cl)} (win {len(wins)} / loss {len(cl) - len(wins)}) | win rate {wr} | "
                f"net {net:+.2f}$ ({net / st['capital'] * 100:+.2f}% of fund) | profit factor {pf}")
        if op:
            line += f"\n   open {len(op)}: banked from partial sells {banked:+.2f}$" + (f", unrealised {unreal:+.2f}$" if hl_ctx else "")
        line += "\n   reached " + " ".join(f"TP{k + 1}:{h}" for k, h in enumerate(hits))
        if reasons:
            line += " | closed by " + ", ".join(f"{k} {v}" for k, v in sorted(reasons.items()))
        out.append(line)
    stt = st.get("stats")
    if stt and "smc_coins" in stt:
        out += ["", f"SMC funnel so far: coins checked {stt.get('smc_coins', 0)} | 15m shifts (phase 1: inside a window) {stt.get('smc_shift_in_window', 0)} | "
                    f"15m bias agrees {stt.get('smc_bias_ok', 0)} | Asia/London level taken first {stt.get('smc_liquidated', 0)} | "
                    f"no 5m zone {stt.get('smc_no_zone', 0)} | entry not filled {stt.get('smc_not_filled', 0)} | stop under {0.30}% {stt.get('smc_stop_too_small', 0)} | "
                    f"no 1:2 target {stt.get('smc_no_target', 0)} | setups found {stt.get('smc_signals', 0)} (a setup can be counted again on the next run)"]
    elif stt and ("orb_coins" in stt or "orbx_coins" in stt or "orbg_coins" in stt):
        for px_, lab_ in (("orb", "crypto"), ("orbx", "gold / silver / FX / indices / stocks"), ("orbg", "gold only")):
            if f"{px_}_coins" in stt:
                out += ["", f"New York 15m-candle funnel so far ({lab_}): markets checked {stt.get(px_ + '_coins', 0)} | 9:30 ranges found {stt.get(px_ + '_ranges', 0)} | "
                            f"breakouts (first close outside the range) {stt.get(px_ + '_breakouts', 0)} | retest entries {stt.get(px_ + '_retests', 0)} | "
                            f"failed (closed back inside) {stt.get(px_ + '_failed', 0)} (counted again on every run that replays the same day)"]
    elif stt:
        out += ["", f"Signals checked so far: {stt.get('checked', 0)} THH Pro signals | RSI ok: {stt.get('rsi_pass', 0)} | "
                    f"probability reached 70%+: {stt.get('ge70', 0)}, 80%+: {stt.get('ge80', 0)}, 90%+: {stt.get('ge90', 0)} | "
                    f"best probability seen: {stt.get('max_c1', 0):.0f}%"]
    out += ["", f"Assumptions: taker fee {st['fee_pct']}% + slippage {st['slip_pct']}% on every fill, no leverage, stop assumed first if stop and target touch in the same minute.",
            "A few trades in one day prove nothing - use this as a first look, not a verdict."]
    return "\n".join(out)
