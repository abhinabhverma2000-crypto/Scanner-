"""
Backtest (paper maths only, no orders) of the "15 MINUTES CANDLE NEW YORK" rules on GOLD (Hyperliquid xyz:GOLD) for the last ~30 days.
Same rules and the same 5 books as the live paper test:
  9:30 New York 15m range -> first 5m close outside = signal (NOT the entry) -> entry at the close of the first later 5m candle that retests
  the range level and closes beyond it again -> stop = the 15m candle's opposite end -> books: 1:1, 1:2, 1:3, and 50% at 1:1 + stop to entry
  with the rest at 1:2 / 1:3. Costs like the live test: taker fee 0.045% and slippage 0.03% on every fill; $50 per trade, no leverage.
  Outcomes walk the 1-minute candles, stop first if stop and target are touched in the same minute.
Hold limit: a trade still open 24 h after entry (the live test's round length) is closed at market. A second variant closes at 16:00 New York.
"""
import sys, time
from datetime import datetime, timedelta, timezone
import numpy as np
import pandas as pd
import hyperliquid as H
import nyorb as N

COIN = "xyz:GOLD"
DAYS = 40
FEE, SLIP, SIZE = 0.00045, 0.0003, 50.0
BOOKS = {"1:1": [1], "1:2": [2], "1:3": [3], "50% at 1:1 + stop to entry, rest 1:2": [1, 2], "50% at 1:1 + stop to entry, rest 1:3": [1, 3]}


def fetch(interval: str, days: int) -> pd.DataFrame:
    """Page the public candle endpoint backwards (about 5000 candles per request)."""
    ms = H.INTERVAL_MS[interval]
    end = int(time.time() * 1000)
    start_all = end - days * 86_400_000
    rows = []
    cur_end = end
    while cur_end > start_all:
        cur_start = max(start_all, cur_end - 4800 * ms)
        raw = H._post({"type": "candleSnapshot", "req": {"coin": COIN, "interval": interval, "startTime": cur_start, "endTime": cur_end}})
        rows += raw
        if not raw:
            break
        cur_end = cur_start - 1
        time.sleep(0.8)
    df = H.candles_to_df(rows, end)
    return df.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)


def leg_pnl(side, entry_px, exit_px, frac):
    d = 1 if side == "LONG" else -1
    qty = SIZE * frac / entry_px
    return qty * (exit_px - entry_px) * d - FEE * qty * entry_px - FEE * qty * exit_px


def simulate(sig, ks, m1t, m1h, m1l, m1c, hold_ms, day_end_ms=None):
    d = 1 if sig["side"] == "LONG" else -1
    entry = sig["fill_price"] * (1 + d * SLIP)                       # slippage against us on the entry
    R = abs(sig["fill_price"] - sig["sl"])
    tps = [sig["fill_price"] + d * R * k for k in ks]
    fr = [1.0] if len(ks) == 1 else [0.5, 0.5]
    sl = sig["sl"]
    i0 = int(np.searchsorted(m1t, sig["fill_ms"]))
    limit_ms = sig["fill_ms"] + hold_ms if day_end_ms is None else min(day_end_ms, sig["fill_ms"] + hold_ms)
    pnl, nxt, legs, reason = 0.0, 0, 0, "TIME"
    out_px = None
    for i in range(i0, len(m1t)):
        if m1t[i] >= limit_ms:
            break
        hi, lo = m1h[i], m1l[i]
        hit_sl = lo <= sl if d == 1 else hi >= sl
        if hit_sl:                                                        # stop first
            px = sl * (1 - d * SLIP)
            pnl += leg_pnl(sig["side"], entry, px, sum(fr[nxt:]))
            reason = "BE" if (nxt > 0 and abs(sl - entry) < 1e-9) else "SL"
            nxt = len(fr); break
        if nxt < len(fr) and ((hi >= tps[nxt]) if d == 1 else (lo <= tps[nxt])):
            px = tps[nxt] * (1 - d * SLIP)
            pnl += leg_pnl(sig["side"], entry, px, fr[nxt]); nxt += 1
            if nxt == 1 and len(fr) == 2:
                sl = entry                                                # stop moved to entry (cost to cost)
            if nxt == len(fr):
                reason = "TP"; break
    if nxt < len(fr) and reason in ("TIME",):
        j = max(min(int(np.searchsorted(m1t, limit_ms)) - 1, len(m1t) - 1), i0)
        px = m1c[j] * (1 - d * SLIP)
        pnl += leg_pnl(sig["side"], entry, px, sum(fr[nxt:]))
    return pnl, reason


def summarize(name, trades):
    n = len(trades)
    if not n:
        return f"{name:<42} no trades"
    p = np.array([t[0] for t in trades])
    w, l = p[p > 0].sum(), -p[p < 0].sum()
    eq = np.cumsum(p); dd = float((np.maximum.accumulate(eq) - eq).max())
    return (f"{name:<42} trades {n:>2} | win {int((p > 0).sum())}/loss {int((p <= 0).sum())} ({(p > 0).mean() * 100:.0f}%) | net {p.sum():+7.2f}$ "
            f"| PF {w / l if l > 0 else float('inf'):.2f} | max drawdown {dd:.2f}$")


def main():
    t0 = time.time()
    df5, df1 = fetch("5m", DAYS), fetch("1m", DAYS)
    print(f"GOLD data: 5m {len(df5)} candles {df5.ts.iloc[0]} -> {df5.ts.iloc[-1]} | 1m {len(df1)} candles {df1.ts.iloc[0]} -> {df1.ts.iloc[-1]} ({time.time() - t0:.0f}s)")
    st = {}
    sigs = [s for s in N.orb_signals(COIN, df5, st)]
    now_day = datetime.now(N.ET).date()
    cutoff = now_day - timedelta(days=30)
    sigs = [s for s in sigs if cutoff <= datetime.strptime(s["day"], "%Y-%m-%d").date() < now_day]
    days_all = sorted({datetime.fromtimestamp(t / 1000, N.ET).date() for t in ((df5["ts"] - pd.Timestamp("1970-01-01", tz="UTC")) // pd.Timedelta(milliseconds=1))})
    days_30 = [d for d in days_all if cutoff <= d < now_day]
    print(f"period {cutoff} .. {now_day - timedelta(days=1)} (New York dates) | days with data {len(days_30)} | funnel (all fetched days): {st}")
    print(f"days with a retest entry: {len(sigs)}")
    m1t = ((df1["ts"] - pd.Timestamp('1970-01-01', tz='UTC')) // pd.Timedelta(milliseconds=1)).to_numpy("int64")
    m1h, m1l, m1c = df1["high"].to_numpy(float), df1["low"].to_numpy(float), df1["close"].to_numpy(float)
    for variant, hold in (("hold up to 24 h (same as the live test round)", 24 * 3_600_000), ("close at 16:00 New York if still open", 24 * 3_600_000)):
        print(f"\n=== {variant}")
        for bname, ks in BOOKS.items():
            tr = []
            for s in sorted(sigs, key=lambda x: x["fill_ms"]):
                dend = None
                if variant.startswith("close"):
                    dd = datetime.strptime(s["day"], "%Y-%m-%d")
                    dend = int(datetime(dd.year, dd.month, dd.day, 16, 0, tzinfo=N.ET).timestamp() * 1000)
                tr.append(simulate(s, ks, m1t, m1h, m1l, m1c, hold, dend) + (s,))
            print(summarize(bname, [(x[0], x[1]) for x in tr]))
            if bname == "1:1" and variant.startswith("hold"):
                rows = tr
    print("\n=== every trade of the 1:1 book (hold 24h)")
    for pnl, rs, s in rows:
        t = datetime.fromtimestamp(s["fill_ms"] / 1000, N.ET).strftime("%a %d %b %H:%M")
        print(f"{t} NY | {s['side']:<5} entry {s['fill_price']:.2f} stop {s['sl']:.2f} (risk {s['risk_pct']:.2f}%) -> {rs:<4} {pnl:+.2f}$")
    # reference: what if the breakout candle itself had been the entry (no retest)?
    print("\n=== reference: entry at the breakout candle close (no retest), hold 24h")
    sg2 = []
    df5c = df5
    t5 = ((df5c["ts"] - pd.Timestamp("1970-01-01", tz="UTC")) // pd.Timedelta(milliseconds=1)).to_numpy("int64")
    h5, l5, c5 = df5c["high"].to_numpy(float), df5c["low"].to_numpy(float), df5c["close"].to_numpy(float)
    for day in days_30:
        a = int(datetime(day.year, day.month, day.day, 9, 30, tzinfo=N.ET).timestamp() * 1000); b = a + 900_000
        end = int(datetime(day.year, day.month, day.day, 16, 0, tzinfo=N.ET).timestamp() * 1000)
        sel = (t5 >= a) & (t5 < b)
        if sel.sum() != 3: continue
        hi, lo = h5[sel].max(), l5[sel].min()
        for i in np.where((t5 >= b) & (t5 + 300_000 <= end))[0]:
            if c5[i] > hi or c5[i] < lo:
                side = "LONG" if c5[i] > hi else "SHORT"
                sg2.append({"side": side, "fill_price": float(c5[i]), "sl": float(lo if side == "LONG" else hi), "fill_ms": int(t5[i]) + 300_000})
                break
    for bname, ks in BOOKS.items():
        print(summarize(bname, [simulate(s, ks, m1t, m1h, m1l, m1c, 24 * 3_600_000) for s in sg2]))
    print(f"(no-retest entries: {len(sg2)})")


main()
