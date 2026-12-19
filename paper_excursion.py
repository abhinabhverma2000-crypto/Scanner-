#!/usr/bin/env python3
"""For closed paper trades: how far did price go IN PROFIT (and against us) between entry and exit?
Re-reads the real 1-minute Hyperliquid candles. Usage: python paper_excursion.py paper.json [book] [SL|TP|ALL]"""
import json, sys, time, statistics as st
from datetime import datetime, timezone, timedelta
from pathlib import Path
import hyperliquid as hl

IST = timezone(timedelta(hours=5, minutes=30))


def main(path="paper.json", book="rr1", which="SL"):
    s = json.loads(Path(path).read_text())
    rows = [r for r in s["closed"] if r["book"] == book and (which == "ALL" or r["reason"] == which)]
    rows.sort(key=lambda r: r["opened_ms"])
    out = []
    print(f"book {book}, {which} trades: {len(rows)}   (MFE = best profit % reached before exit; TP% = target distance)")
    print("coin side tf | opened IST | held | TP dist | MFE (best profit before exit) | % of way to TP | stop dist | exit")
    for r in rows:
        d = 1 if r["side"] == "LONG" else -1
        try:
            raw = hl._post({"type": "candleSnapshot", "req": {"coin": r["coin"], "interval": "1m",
                            "startTime": r["opened_ms"] - 60000, "endTime": r["exit_ms"] + 60000}})
        except Exception as e:
            print(f"{r['coin']}: no data ({e})"); continue
        time.sleep(1.1)
        e = r["entry"]
        best = 0.0; worst = 0.0
        for c in sorted(raw, key=lambda c: int(c["t"])):
            t = int(c["t"])
            if t <= r["opened_ms"] or t >= r["exit_ms"]:      # skip entry candle and the exit candle itself
                continue
            hi, lo = float(c["h"]), float(c["l"])
            fav = (hi / e - 1) * 100 if d == 1 else (1 - lo / e) * 100
            adv = (lo / e - 1) * 100 if d == 1 else (1 - hi / e) * 100
            best = max(best, fav); worst = min(worst, adv)
        tp_d = abs(r["tp"] - e) / e * 100
        sl_d = abs(r["sl"] - e) / e * 100
        held = (r["exit_ms"] - r["opened_ms"]) / 60000
        tm = datetime.fromtimestamp(r["opened_ms"] / 1000, IST).strftime("%d %b %H:%M")
        out.append((best, tp_d, best / tp_d * 100 if tp_d else 0))
        print(f"{r['coin']:8} {r['side']:5} {r['tf']:4}| {tm} | {held:4.0f}m | TP {tp_d:.2f}% | MFE +{best:.2f}% | {best / tp_d * 100 if tp_d else 0:4.0f}% | SL {sl_d:.2f}% | {r['reason']}")
    if out:
        print(f"\nMedian best-profit before exit: +{st.median(o[0] for o in out):.2f}%   median share of way to TP: {st.median(o[2] for o in out):.0f}%")
        print(f"Trades that never went into profit (MFE < 0.05%): {sum(1 for o in out if o[0] < 0.05)} of {len(out)}")
        print(f"Trades that got more than half way to TP before the stop: {sum(1 for o in out if o[2] >= 50)} of {len(out)}")


if __name__ == "__main__":
    a = sys.argv[1:]
    main(*(a + [None] * 0)[:3]) if len(a) else main()
