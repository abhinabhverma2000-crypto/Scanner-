"""
Backtest (paper maths only, no orders) of the "15 MINUTES CANDLE NEW YORK" rules on GOLD (Hyperliquid xyz:GOLD) for the last ~30 days.
Same rules and the same 5 books as the live paper test:
  9:30 New York 15m range -> first 5m close outside = signal (NOT the entry) -> entry at the close of the first later 5m candle that retests
  the range level and closes beyond it again -> stop = the 15m candle's opposite end -> books: 1:1, 1:2, 1:3, and 50% at 1:1 + stop to entry
  with the rest at 1:2 / 1:3. Costs like the live test: taker fee 0.045% and slippage 0.03% on every fill; $50 per trade, no leverage.
  Outcomes walk the 5-minute candles (Hyperliquid keeps only the newest 5000 candles per interval, so 1-minute data only reaches back 3.5 days); stop first if stop and target are touched in the same candle.
Hold limit: a trade still open 24 h after entry (the live test's round length) is closed at market. A second variant closes at 16:00 New York.
"""
import sys, time
from datetime import datetime, timedelta, timezone
import numpy as np
import pandas as pd
import hyperliquid as H
import subprocess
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


def yahoo_df5(days: int) -> pd.DataFrame:
    """COMEX gold futures (GC=F) 5-minute candles from Yahoo, up to the last 60 days: a second, longer source for the same idea."""
    try:
        import yfinance as yf
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "yfinance"], check=True)
        import yfinance as yf
    raw = yf.download("GC=F", interval="5m", period=f"{min(days, 59)}d", progress=False, auto_adjust=False)
    if hasattr(raw.columns, "levels"):
        raw.columns = [c[0] for c in raw.columns]
    raw = raw.dropna()
    idx = raw.index.tz_localize("UTC") if raw.index.tz is None else raw.index.tz_convert("UTC")
    return pd.DataFrame({"ts": idx, "open": raw["Open"].to_numpy(float), "high": raw["High"].to_numpy(float),
                         "low": raw["Low"].to_numpy(float), "close": raw["Close"].to_numpy(float)}).reset_index(drop=True)


def arrays(df):
    t = ((df["ts"] - pd.Timestamp("1970-01-01", tz="UTC")) // pd.Timedelta(milliseconds=1)).to_numpy("int64")
    return t, df["high"].to_numpy(float), df["low"].to_numpy(float), df["close"].to_numpy(float)


def run(label, df5, coin):
    print(f"\n################ {label}")
    t5, h5, l5, c5 = arrays(df5)
    print(f"data: {len(df5)} five-minute candles {df5.ts.iloc[0]} -> {df5.ts.iloc[-1]}")
    st = {}
    sigs = N.orb_signals(coin, df5, st)
    now_day = datetime.now(N.ET).date()
    cutoff = now_day - timedelta(days=30)
    sigs = [s for s in sigs if cutoff <= datetime.strptime(s["day"], "%Y-%m-%d").date() < now_day]
    days_30 = sorted({d for d in (datetime.fromtimestamp(x / 1000, N.ET).date() for x in t5) if cutoff <= d < now_day})
    print(f"period {days_30[0]} .. {days_30[-1]} (New York dates) | days with data {len(days_30)} | days with a retest entry (= trades per book) {len(sigs)} | funnel {st}")
    for variant in ("hold up to 24 h (same as the live test round)", "close at 16:00 New York if still open"):
        print(f"\n=== {variant}")
        for bname, ks in BOOKS.items():
            tr = []
            for s in sorted(sigs, key=lambda x: x["fill_ms"]):
                dend = None
                if variant.startswith("close"):
                    dd = datetime.strptime(s["day"], "%Y-%m-%d")
                    dend = int(datetime(dd.year, dd.month, dd.day, 16, 0, tzinfo=N.ET).timestamp() * 1000)
                tr.append(simulate(s, ks, t5, h5, l5, c5, 24 * 3_600_000, dend) + (s,))
            print(summarize(bname, [(x[0], x[1]) for x in tr]))
            if bname == "1:1" and variant.startswith("hold"):
                rows = tr
    print("\n=== every trade of the 1:1 book (hold 24h)")
    for pnl, rs, s in rows:
        tt = datetime.fromtimestamp(s["fill_ms"] / 1000, N.ET).strftime("%a %d %b %H:%M")
        print(f"{tt} NY | {s['side']:<5} entry {s['fill_price']:.2f} stop {s['sl']:.2f} (risk {s['risk_pct']:.2f}%) -> {rs:<4} {pnl:+.2f}$")
    print("\n=== reference: entry at the breakout candle close (no retest), hold 24h")
    sg2 = []
    for day in days_30:
        a = int(datetime(day.year, day.month, day.day, 9, 30, tzinfo=N.ET).timestamp() * 1000); b = a + 900_000
        end = int(datetime(day.year, day.month, day.day, 16, 0, tzinfo=N.ET).timestamp() * 1000)
        sel = (t5 >= a) & (t5 < b)
        if sel.sum() != 3:
            continue
        hi, lo = h5[sel].max(), l5[sel].min()
        for i in np.where((t5 >= b) & (t5 + 300_000 <= end))[0]:
            if c5[i] > hi or c5[i] < lo:
                side = "LONG" if c5[i] > hi else "SHORT"
                sg2.append({"side": side, "fill_price": float(c5[i]), "sl": float(lo if side == "LONG" else hi), "fill_ms": int(t5[i]) + 300_000})
                break
    for bname, ks in BOOKS.items():
        print(summarize(bname, [simulate(s, ks, t5, h5, l5, c5, 24 * 3_600_000) for s in sg2]))
    print(f"(no-retest entries: {len(sg2)})")


def main():
    try:
        run("A) Hyperliquid xyz:GOLD (the market the live test uses) - only the newest 5000 five-minute candles exist", fetch("5m", DAYS), COIN)
    except Exception as e:
        print("Hyperliquid part failed:", repr(e))
    try:
        run("B) COMEX gold futures GC=F from Yahoo, last ~30 days", yahoo_df5(45), "GC=F")
    except Exception as e:
        print("Yahoo part failed:", repr(e))


main()
