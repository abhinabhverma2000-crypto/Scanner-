#!/usr/bin/env python3
"""What if the target had been at least X% away?  Re-plays the trades of one signal-test book on the real 1-minute candles.
Usage: paper_whatif.py paper.json [test_key] [book] [min_pct]      (default: t5 t5_pro 0.7)
Same entry, same stop; target = max(the trade's own target distance, min_pct% of the entry price); whole trade closes there.
Fees and slippage are the test's own numbers.  Stop is assumed first when stop and target are touched in the same minute."""
import json
import sys
import time
from pathlib import Path


def main(path="paper.json", key="t5", book="t5_pro", min_pct="0.7"):
    import hyperliquid as hl
    st = json.loads(Path(path).read_text())[key]
    min_pct = float(min_pct)
    trades = [t for t in st["closed"] + st["open"] if t["book"] == book]
    trades.sort(key=lambda t: t["opened_ms"])
    now_ms = int(time.time() * 1000)
    end_ms = min(now_ms, st.get("end_ms", now_ms)) if "end_ms" in st else now_ms
    fee, slip = st["fee_pct"], st["slip_pct"]
    cache = {}
    res = []
    for t in trades:
        c = t["coin"]
        if c not in cache:
            first = min(x["opened_ms"] for x in trades if x["coin"] == c)
            try:
                raw = hl._post({"type": "candleSnapshot", "req": {"coin": c, "interval": "1m", "startTime": first - 60000, "endTime": end_ms}})
                cache[c] = sorted(raw, key=lambda r: int(r["t"]))
            except Exception as e:
                print(f"# {c}: no candles ({e})", file=sys.stderr)
                cache[c] = None
            time.sleep(1.1)
        cs = cache[c]
        if not cs:
            continue
        d = 1 if t["side"] == "LONG" else -1
        e = t["entry"]
        dist = max(abs(t["tps"][0] - e), e * min_pct / 100)
        tp, sl = e + d * dist, t["sl0"]
        outcome, level = "open", None
        for r in cs:
            ts = int(r["t"])
            if ts <= t["opened_ms"]:
                continue
            hi, lo = float(r["h"]), float(r["l"])
            hit_sl = lo <= sl if d == 1 else hi >= sl
            hit_tp = hi >= tp if d == 1 else lo <= tp
            if hit_sl:
                outcome, level = "SL", sl
                break
            if hit_tp:
                outcome, level = "TP", tp
                break
        qty = t["size"] / e
        if outcome == "open":
            mark = float(cs[-1]["c"])
            pnl = qty * (mark - e) * d - fee / 100 * (t["size"] + qty * mark)
        else:
            fill = level * (1 - d * slip / 100)
            pnl = qty * (fill - e) * d - fee / 100 * (t["size"] + qty * fill)
        actual = t.get("pnl") if t in st["closed"] else None
        res.append((t, outcome, pnl, actual, dist / e * 100))
    n = len(res)
    cl = [r for r in res if r[1] != "open"]
    wins = [r for r in cl if r[1] == "TP"]
    net_w = sum(r[2] for r in wins)
    pos = sum(1 for r in cl if r[2] > 0)
    print(f"WHAT-IF: {book} with the target at least {min_pct}% away (same entries, same stops), re-played on real 1-minute candles")
    print(f"trades re-played: {n} | decided: {len(cl)} | still running: {n - len(cl)}")
    print(f"  hit the {min_pct}% target (TP): {len(wins)} | stopped out (SL): {len(cl) - len(wins)} | net-positive trades: {pos}")
    print(f"  win rate of decided trades: {100 * len(wins) / max(len(cl), 1):.0f}%")
    print(f"  net P&L of decided trades: {sum(r[2] for r in cl):+.2f}$ | open trades marked to market: {sum(r[2] for r in res if r[1] == 'open'):+.2f}$")
    ca = [r for r in res if r[3] is not None]
    print(f"\nACTUAL (the running test, same {len(ca)} closed trades): wins {sum(1 for r in ca if r[3] > 0)} | net {sum(r[3] for r in ca):+.2f}$")
    same = [r for r in cl if r[3] is not None]
    print(f"WHAT-IF on exactly those closed trades: TP {sum(1 for r in same if r[1] == 'TP')} / SL {sum(1 for r in same if r[1] == 'SL')} | net {sum(r[2] for r in same):+.2f}$")
    for tf in ("3m", "5m"):
        g = [r for r in cl if r[0]["tf"] == tf]
        if g:
            print(f"  {tf}: decided {len(g)} | TP {sum(1 for r in g if r[1] == 'TP')} | net {sum(r[2] for r in g):+.2f}$")
    print("\nCaveat: with wider targets trades stay open longer, so in a live test the $1000 fund would fill up sooner and fewer trades "
          "would be taken - this is only a replay of the trades the running test took.")


if __name__ == "__main__":
    main(*sys.argv[1:5])
