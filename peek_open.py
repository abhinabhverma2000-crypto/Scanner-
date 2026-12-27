#!/usr/bin/env python3
"""Read-only: prints the open trades of one test state (default smc15 / smc15b) with the latest 1m candle, to sanity-check unrealised P&L."""
import json, sys, time
from pathlib import Path
import hyperliquid as hl

def main(path="paper.json", *keys):
    st = json.loads(Path(path).read_text())
    for key in (keys or ("smc15", "smc15b")):
        s = st.get(key)
        if not s:
            print(key, "missing"); continue
        for t in s.get("open", []) + s.get("closed", []):
            slim = {k: t[k] for k in ("book", "coin", "side", "tf", "entry", "sl0", "sl", "tps", "opened_ms", "signal_ms", "exit_ms", "reason", "pnl", "rem", "size", "legs") if k in t}
            print(key, json.dumps(slim))
            if "exit_ms" not in t and t["book"].endswith("swing"):
                try:
                    raw = hl._post({"type": "candleSnapshot", "req": {"coin": t["coin"], "interval": "5m", "startTime": int(time.time() * 1000) - 3600_000 * 6, "endTime": int(time.time() * 1000)}})
                    print("   last 5m candles:", [(int(r["t"]), r["o"], r["h"], r["l"], r["c"]) for r in raw[-4:]])
                except Exception as e:
                    print("   no candles", e)

if __name__ == "__main__" and (len(sys.argv) < 2 or sys.argv[1] != "bigtime"):
    main(*sys.argv[1:])


def bigtime(path="paper.json"):
    """Where did BIGTIME's 1m candles cross the SMC TP, and is the saved trade checked up to now?"""
    st = json.loads(Path(path).read_text())
    t = next(x for x in st["smc15"]["open"] if x["coin"] == "BIGTIME" and x["book"] == "smc_swing")
    print("trade checked_ms", t.get("checked_ms"), "first", t.get("first"), "opened", t["opened_ms"], "now", int(time.time() * 1000))
    raw = hl._post({"type": "candleSnapshot", "req": {"coin": "BIGTIME", "interval": "1m", "startTime": t["opened_ms"] - 60000, "endTime": int(time.time() * 1000)}})
    cs = sorted(raw, key=lambda r: int(r["t"]))
    print("1m candles since open:", len(cs), "first t", cs[0]["t"] if cs else None, "last t", cs[-1]["t"] if cs else None)
    tp = t["tps"][0]
    hit = [(int(r["t"]), r["o"], r["h"], r["l"], r["c"]) for r in cs if float(r["h"]) >= tp][:3]
    print("TP", tp, "SL", t["sl"], "first candles at/above TP:", hit)
    lows = [(int(r["t"]), r["l"]) for r in cs if float(r["l"]) <= t["sl"]][:3]
    print("candles at/below SL:", lows)
    print("first 3 candles:", [(int(r['t']), r['o'], r['h'], r['l'], r['c']) for r in cs[:3]])
    big = max(range(1, len(cs)), key=lambda i: abs(float(cs[i]["o"]) / float(cs[i - 1]["c"]) - 1)) if len(cs) > 1 else None
    if big:
        print("largest candle-to-candle jump:", cs[big - 1], cs[big])


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "bigtime":
    bigtime(*sys.argv[2:3])
