#!/usr/bin/env python3
"""Which PRO INDICATOR trades reached TP1 (and what did they have in common)?  Usage: paper_pro_analysis.py paper.json [book] [test_key]

Reads the trades of one signal-test book (default: pro / pro_own), looks up the signal candle of every trade on Hyperliquid and
measures simple features there: timeframe, side, stop distance, RSI(4), trend vs EMA200, volume, script probability, hour.
'decided' = reached TP1, or already closed without it (still-open trades that have not reached TP1 yet are not counted as failures)."""
import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

IST = timezone(timedelta(hours=5, minutes=30))


def features(tr, cache):
    import hyperliquid as hl
    import proindicator as PI
    import protest as PT
    key = (tr["coin"], tr["tf"])
    if key not in cache:
        try:
            cache[key] = hl.fetch_candles(tr["coin"], tr["tf"], 500)
        except Exception as e:
            print(f"# could not load {key}: {e}", file=sys.stderr)
            cache[key] = None
    df = cache[key]
    f = {}
    if df is None or df.empty:
        return f
    ts = df["ts"].map(lambda t: int(t.value // 1_000_000))
    hit = np.where(ts.values == tr.get("signal_ms"))[0]
    if len(hit) == 0:
        return f
    i = int(hit[0])
    ind = PI.compute(df)
    c = df["close"].astype(float)
    ema200 = c.ewm(span=200, adjust=False).mean()
    vol = df["volume"].astype(float)
    d = 1 if tr["side"] == "LONG" else -1
    f["rsi4"] = float(ind.rsi.iloc[i])
    f["with_trend"] = bool((c.iloc[i] > ema200.iloc[i]) == (d == 1))
    f["vol_ratio"] = float(vol.iloc[i] / max(vol.iloc[max(0, i - 20):i].mean(), 1e-12)) if i > 5 else None
    f["atr_pct"] = float(ind.atr14.iloc[i] / c.iloc[i] * 100)
    try:
        f["prob"] = PT.c1_for_signal(df, i, tr["side"], tr["coin"], tr["tf"])["raw_c1"]
    except Exception:
        f["prob"] = None
    return f


def bucket(v, edges, labels):
    for e, lab in zip(edges, labels):
        if v < e:
            return lab
    return labels[-1]


def main(path="paper.json", book="pro_own", key="pro"):
    st = json.load(open(path))[key]
    cache = {}
    rows = []
    for status, lst in (("closed", st["closed"]), ("open", st["open"])):
        for tr in lst:
            if tr["book"] != book:
                continue
            reached = bool(tr["hit"][0])
            decided = reached or status == "closed"
            f = features(tr, cache)
            e = tr["entry"]
            rows.append(dict(tr=tr, status=status, reached=reached, decided=decided,
                             tf=tr["tf"], side=tr["side"], coin=tr["coin"],
                             stop_pct=abs(tr["sl0"] - e) / e * 100,
                             tp1_pct=abs(tr["tps"][0] - e) / e * 100,
                             hour=datetime.fromtimestamp(tr["opened_ms"] / 1000, IST).hour, **f))
    n = len(rows)
    r_all = sum(r["reached"] for r in rows)
    dec = [r for r in rows if r["decided"]]
    print(f"{book}: {n} trades | reached TP1: {r_all} | still open and not yet at TP1: {sum(not r['decided'] for r in rows)} "
          f"| decided {len(dec)} -> TP1 rate {100 * r_all / max(len(dec), 1):.0f}% of decided trades\n")

    def table(title, keyfn, order=None):
        g = defaultdict(lambda: [0, 0, 0])
        for r in rows:
            k = keyfn(r)
            if k is None:
                continue
            g[k][0] += 1
            g[k][1] += r["reached"]
            g[k][2] += r["decided"]
        print(f"-- {title}")
        for k in (order or sorted(g)):
            if k in g:
                t, hh, dd = g[k]
                print(f"   {str(k):18} trades {t:3} | reached TP1 {hh:3} | decided {dd:3} | TP1 rate {100 * hh / max(dd, 1):3.0f}%")
        print()

    table("timeframe", lambda r: r["tf"], ["5m", "15m", "30m", "1h", "2h", "4h", "1d"])
    table("side", lambda r: r["side"])
    table("stop distance (% of price)", lambda r: bucket(r["stop_pct"], [0.5, 1, 2, 4], ["<0.5%", "0.5-1%", "1-2%", "2-4%", ">4%"]),
          ["<0.5%", "0.5-1%", "1-2%", "2-4%", ">4%"])
    table("RSI(4) at signal", lambda r: None if r.get("rsi4") is None else bucket(r["rsi4"], [30, 50, 70], ["<30", "30-50", "50-70", ">70"]),
          ["<30", "30-50", "50-70", ">70"])
    table("with the EMA200 trend?", lambda r: None if r.get("with_trend") is None else ("with trend" if r["with_trend"] else "against trend"))
    table("volume vs last 20 candles", lambda r: None if r.get("vol_ratio") is None else bucket(r["vol_ratio"], [0.7, 1.3, 2.0], ["<0.7x", "0.7-1.3x", "1.3-2x", ">2x"]),
          ["<0.7x", "0.7-1.3x", "1.3-2x", ">2x"])
    table("script probability", lambda r: None if r.get("prob") is None else bucket(r["prob"], [55, 62, 70], ["<55%", "55-62%", "62-70%", ">=70%"]),
          ["<55%", "55-62%", "62-70%", ">=70%"])
    table("time of day IST", lambda r: bucket(r["hour"], [6, 12, 18], ["00-06", "06-12", "12-18", "18-24"]), ["00-06", "06-12", "12-18", "18-24"])
    print("-- the trades that reached TP1 (best first)")
    for r in sorted((r for r in rows if r["reached"]), key=lambda x: -sum(x["tr"]["hit"])):
        tr = r["tr"]
        print(f"   {tr['side']:5} {tr['coin']:8} {tr['tf']:4} reached TP{sum(tr['hit'])} | {r['status']} | stop {r['stop_pct']:.2f}% | "
              f"RSI4 {r.get('rsi4', float('nan')):.0f} | {'with' if r.get('with_trend') else 'against'} trend | prob {r.get('prob') or 0:.0f}%")
    print("\nNote: a small sample - differences of a few trades are noise, not a rule.")


if __name__ == "__main__":
    main(*sys.argv[1:4])
