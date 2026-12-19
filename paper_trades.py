#!/usr/bin/env python3
"""Lists every paper trade (closed and open) of one or all books, with how far the stop/target were from the entry."""
import json, sys, time
from pathlib import Path
from datetime import datetime, timezone, timedelta

IST = timezone(timedelta(hours=5, minutes=30))


def main(path="paper.json", book=None):
    st = json.loads(Path(path).read_text())
    t = lambda ms: datetime.fromtimestamp(ms / 1000, IST).strftime("%d %b %H:%M")
    now = time.time() * 1000
    for title, rows in (("CLOSED", st["closed"]), ("OPEN", st["open"])):
        print(f"\n===== {title} trades{' - book ' + book if book else ''} (times in IST) =====")
        print("book  | side  coin tf | opened | held | entry -> SL (dist%) / TP (dist%) | exit | result | pnl$ | candle")
        for r in sorted(rows, key=lambda x: x["opened_ms"]):
            if book and r["book"] != book:
                continue
            e = r["entry"]
            sl_d = abs(r["sl"] - e) / e * 100
            tp_d = abs(r["tp"] - e) / e * 100
            end = r.get("exit_ms", now)
            held = (end - r["opened_ms"]) / 60000
            exit_s = f"{r['exit']:.6g} {r['reason']}" if "exit" in r else "open"
            loss_pct = f"{(r['exit'] / e - 1) * 100 * (1 if r['side'] == 'LONG' else -1):+.2f}%" if "exit" in r else "-"
            pnl = f"{r['pnl']:+.2f}" if "pnl" in r else "-"
            print(f"{r['book']:7}| {r['side']:5} {r['coin']:8} {r['tf']:4}| {t(r['opened_ms'])} | {held:5.0f}m | "
                  f"{e:.6g} -> SL {r['sl']:.6g} ({sl_d:.2f}%) / TP {r['tp']:.6g} ({tp_d:.2f}%) | {exit_s} | {loss_pct} | {pnl} | {r.get('pattern', '')}")


if __name__ == "__main__":
    main(*(sys.argv[1:3]))
