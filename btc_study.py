#!/usr/bin/env python3
"""
BTC history study: how did the bot's own signals work on Bitcoin, in every timeframe, since the data starts?

What it does
------------
1. Downloads BTC/USD candles (Bitstamp for 5m..4h, CryptoCompare for the daily chart from 2010; Bitstamp daily as fallback).
2. Replays the bot, bar by bar, on that history - exactly the same code as the live scanner:
       candle   = a candle pattern (Hammer, Engulfing, ...) at a channel line   (the bot's normal alert)
       baseline = ANY near-line setup without needing a candle pattern          (to see if the candle adds anything)
       chart    = reversal chart pattern (Double/Triple Top-Bottom, Head & Shoulders), 1h and above
3. Trades every signal with fake money in the same 7 "books" as the paper test (channel, rr1, pct1..pct5),
   entry at the NEXT bar's open, taker fee + slippage on both sides, stop first if both touched in one bar.
4. Writes btc_study/stats.json (used by the live scanner to print history next to BTC alerts) and btc_study/REPORT.md.

NO real money, NO keys. This is history, not a promise about the future.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import random
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
OUT = HERE / "btc_study"

TFS = ["5m", "15m", "30m", "1h", "2h", "4h", "1d"]
TF_SEC = {"5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "2h": 7200, "4h": 14400, "1d": 86400}
RULE = {"15m": "15min", "30m": "30min", "2h": "2h", "4h": "4h"}
# how long a trade may stay open (bars) - roughly 1 day for the small frames, longer for the big ones
HORIZON = {"5m": 288, "15m": 96, "30m": 48, "1h": 48, "2h": 36, "4h": 30, "1d": 20}
CP_TFS = ["1h", "2h", "4h", "1d"]
FEE, SLIP = 0.045, 0.03          # % per side, same as the paper test
SIZE_UNUSED = 1.0
UA = {"User-Agent": "trendline-scanner-study/1.0"}


# --------------------------------------------------------------------------- #
# data download
# --------------------------------------------------------------------------- #
def _get(url, params, tries=6):
    import requests
    for k in range(tries):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=30)
            if r.status_code == 429:
                time.sleep(10 + 5 * k)
                continue
            if r.status_code >= 500:
                time.sleep(3 + 3 * k)
                continue
            r.raise_for_status()
            return r.json()
        except Exception as e:
            if k == tries - 1:
                raise
            time.sleep(2 + 2 * k)
    raise RuntimeError("unreachable")


def dl_bitstamp(step: int, start_ts: int, csv: Path, max_seconds: float) -> pd.DataFrame:
    """Candles of `step` seconds from start_ts to now. Resumes from an existing csv."""
    url = "https://www.bitstamp.net/api/v2/ohlc/btcusd/"
    old = pd.DataFrame()
    if csv.exists():
        old = pd.read_csv(csv)
        if len(old):
            start_ts = max(start_ts, int(old["ts"].iloc[-1]) + step)
    rows, t0, now = [], time.time(), time.time()
    ts, per = start_ts, 1000
    calls = fails = 0
    while ts < now and time.time() - t0 < max_seconds:
        end = ts + per * step - 1
        try:
            js = _get(url, {"step": step, "limit": per, "start": ts, "end": end})
        except Exception as e:
            fails += 1
            print(f"[download] bitstamp step {step}s window {pd.to_datetime(ts, unit='s')} failed: {e}", flush=True)
            if fails > 12:
                print("[download] too many failures - stopping this series with what we have", flush=True)
                break
            ts = end + 1
            continue
        ohlc = (js.get("data") or {}).get("ohlc") or []
        calls += 1
        if calls == 1:
            print(f"[download] first reply step {step}s: {len(ohlc)} candles, keys {list(js.keys())}", flush=True)
        for c in ohlc:
            t = int(c["timestamp"])
            if ts <= t <= end:
                rows.append((t, float(c["open"]), float(c["high"]), float(c["low"]), float(c["close"]), float(c["volume"])))
        ts = end + 1
        time.sleep(0.12)
        if calls % 200 == 0:
            print(f"[download] step {step}s: {calls} calls, {len(rows)} new candles, at {pd.to_datetime(ts, unit='s')}", flush=True)
    new = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    df = pd.concat([old, new], ignore_index=True).drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
    csv.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(csv, index=False)
    print(f"[download] bitstamp step {step}s: {len(df)} candles "
          f"({pd.to_datetime(df.ts.iloc[0], unit='s') if len(df) else '-'} -> {pd.to_datetime(df.ts.iloc[-1], unit='s') if len(df) else '-'})", flush=True)
    return df


def dl_cc_daily(csv: Path) -> pd.DataFrame:
    """Daily BTC/USD since July 2010 from CryptoCompare (free, no key)."""
    url = "https://min-api.cryptocompare.com/data/v2/histoday"
    rows, to = [], int(time.time())
    for _ in range(12):
        js = _get(url, {"fsym": "BTC", "tsym": "USD", "limit": 2000, "toTs": to})
        data = (js.get("Data") or {}).get("Data") or []
        if not data:
            break
        for c in data:
            if c["close"] > 0 and c["low"] > 0 and c["high"] >= c["low"]:
                rows.append((int(c["time"]), c["open"] or c["close"], c["high"], c["low"], c["close"], c.get("volumefrom", 0.0)))
        first = int(data[0]["time"])
        if first <= 0 or all(c["close"] <= 0 for c in data[:50]):
            break
        to = first - 86400
        time.sleep(0.5)
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    df = df.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
    csv.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(csv, index=False)
    print(f"[download] cryptocompare daily: {len(df)} candles "
          f"({pd.to_datetime(df.ts.iloc[0], unit='s') if len(df) else '-'} -> {pd.to_datetime(df.ts.iloc[-1], unit='s') if len(df) else '-'})", flush=True)
    return df


def to_frame(raw: pd.DataFrame) -> pd.DataFrame:
    df = raw.copy()
    df["time"] = pd.to_datetime(df["ts"], unit="s", utc=True)
    df = df.set_index("time")[["open", "high", "low", "close", "volume"]]
    df = df[(df.low > 0) & (df.high >= df.low) & (df.open > 0) & (df.close > 0)]
    return df


def resample(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    g = df.resample(rule, origin="epoch", label="left", closed="left")
    out = pd.DataFrame({"open": g.open.first(), "high": g.high.max(), "low": g.low.min(),
                        "close": g.close.last(), "volume": g.volume.sum()}).dropna()
    return out


def load_all(data_dir: Path, download: bool, intraday_start: str, budget_min: float) -> dict[str, pd.DataFrame]:
    s5, s1h, s1d = data_dir / "btc_5m.csv", data_dir / "btc_1h.csv", data_dir / "btc_1d.csv"
    t_start = time.time()
    raw = {}
    if download:
        t_intra = int(pd.Timestamp(intraday_start, tz="UTC").timestamp())
        t_1h = int(pd.Timestamp("2011-08-01", tz="UTC").timestamp())
        for name, fn in (("1d", lambda: dl_cc_daily(s1d)),
                         ("1h", lambda: dl_bitstamp(3600, t_1h, s1h, budget_min * 60 * 0.2)),
                         ("5m", lambda: dl_bitstamp(300, t_intra, s5, budget_min * 60 * 0.5))):
            try:
                raw[name] = fn()
            except Exception as e:
                print(f"[download] {name} FAILED: {e}", file=sys.stderr, flush=True)
    for name, p in (("5m", s5), ("1h", s1h), ("1d", s1d)):
        if name not in raw or not len(raw.get(name, [])):
            if p.exists():
                raw[name] = pd.read_csv(p)
    frames: dict[str, pd.DataFrame] = {}
    if "5m" in raw and len(raw["5m"]):
        b = to_frame(raw["5m"])
        frames["5m"] = b
        frames["15m"] = resample(b, RULE["15m"])
        frames["30m"] = resample(b, RULE["30m"])
    if "1h" in raw and len(raw["1h"]):
        b = to_frame(raw["1h"])
        frames["1h"] = b
        frames["2h"] = resample(b, RULE["2h"])
        frames["4h"] = resample(b, RULE["4h"])
    if "1d" in raw and len(raw["1d"]):
        frames["1d"] = to_frame(raw["1d"])
    elif "1h" in frames:
        frames["1d"] = resample(frames["1h"], "1D")
    for tf in TFS:
        if tf in frames:
            f = frames[tf]
            print(f"[data] {tf}: {len(f)} candles {f.index[0].date()} -> {f.index[-1].date()}", flush=True)
        else:
            print(f"[data] {tf}: NOT AVAILABLE", flush=True)
    return frames


# --------------------------------------------------------------------------- #
# replay (runs in worker processes)
# --------------------------------------------------------------------------- #
_G: dict = {}


def _worker(job):
    """Replay bars [a, b) of one timeframe. Returns (signals, analysed, bars)."""
    import scanner as S
    import patterns as PT
    a, b, deadline = job
    if time.time() > deadline:
        return None
    tf, D, cfg = _G["tf"], _G["D"], _G["cfg"]
    o, h, l, c = _G["o"], _G["h"], _G["l"], _G["c"]
    atr_v, body_v = _G["atr"], _G["body"]
    stride, cp_stride = _G["stride"], _G["cp_stride"]
    lb = cfg["lookback"]
    sigs, analysed = [], 0
    do_cp = tf in CP_TFS
    for i in range(max(a, lb), b):
        if not (atr_v[i] > 0):
            continue
        base_pt = (i % stride == 0)
        tol = 0.15 * atr_v[i]
        closed = [(o[k], h[k], l[k], c[k]) for k in (i - 2, i - 1, i)]
        cand = bool(PT.detect(closed, "lower", body_v[i], tol)) or bool(PT.detect(closed, "upper", body_v[i], tol))
        cp_pt = do_cp and cand                      # a chart-pattern alert needs a candle pattern at the line
        if not (cand or base_pt):
            continue
        win = D.iloc[i - lb + 1:i + 1]
        out = S.analyse(win, "BTC/USD", tf, cfg)
        analysed += 1
        if out is None:
            continue
        res, lines = out
        common = dict(i=i, tf=tf)
        if res.side and res.quality >= cfg["min_quality"] and res.rr_mid is not None and res.rr_mid >= cfg["min_rr"]:
            names = []
            if cand:
                txt = S.find_patterns(win, res, cfg)
                names = [x.split(" (")[0] for x in txt.split("; ")] if txt else []
            if names:
                sigs.append(dict(common, kind="candle", name=",".join(sorted(names)), names=names, side=res.side,
                                 status=res.status, trend=res.trend, q=res.quality, ch_stop=res.stop, ch_tp=res.tp_mid))
            if base_pt:
                sigs.append(dict(common, kind="baseline", name="near line (no candle needed)", names=[], side=res.side,
                                 status=res.status, trend=res.trend, q=res.quality, ch_stop=res.stop, ch_tp=res.tp_mid,
                                 has_pat=bool(names)))
        if cp_pt:
            for cres in S.chart_pattern_alerts(win, res, lines, cfg):
                cp = cres.cp
                sigs.append(dict(common, kind="chart", name=f"{cp['name']} ({cp['status']})", names=[cp["name"]],
                                 side=cres.side, status=cp["status"], trend=cres.trend, q=cres.quality,
                                 ch_stop=cres.stop, ch_tp=cres.tp_mid, neck=round(float(cp["neck"]), 2)))
    return sigs, analysed, b - max(a, lb)


def replay_tf(tf: str, df: pd.DataFrame, cfg: dict, args, deadline: float) -> tuple[list, dict]:
    import scanner as S
    D = df.reset_index(drop=True)
    n = len(D)
    atr_v = S.atr(D).to_numpy(float)
    body_v = (D["close"] - D["open"]).abs().rolling(14, min_periods=1).mean().to_numpy(float)
    _G.update(tf=tf, D=D, cfg=cfg, o=D.open.to_numpy(float), h=D.high.to_numpy(float), l=D.low.to_numpy(float),
              c=D.close.to_numpy(float), atr=atr_v, body=body_v, stride=args.stride.get(tf, 4),
              cp_stride=args.cp_stride.get(tf, 2))
    chunk = 4000
    jobs = [(a, min(a + chunk, n), deadline) for a in range(0, n, chunk)]
    random.Random(7).shuffle(jobs)                       # if time runs out, the skipped part is random, not "the recent years"
    sigs, analysed, bars, done = [], 0, 0, 0
    ctx = mp.get_context("fork")
    with ctx.Pool(args.procs) as pool:
        for r in pool.imap_unordered(_worker, jobs):
            if r is None:
                continue
            s_, an, nb = r
            sigs += s_
            analysed += an
            bars += nb
            done += 1
    total_bars = max(1, n - cfg["lookback"])
    info = {"bars": n, "analysed": analysed, "coverage_pct": round(100 * bars / total_bars, 1),
            "first": str(D.index[0]) if False else None}
    return sigs, info


# --------------------------------------------------------------------------- #
# simulation + statistics
# --------------------------------------------------------------------------- #
def dedupe(sigs: list, tf: str, cfg: dict) -> list:
    """Same rule as the live bot: the same alert (timeframe + status + pattern names) is not repeated within its TTL."""
    ttl_bars = max(1, int(cfg["dedupe_hours"].get(tf, 24) * 3600 / TF_SEC[tf]))
    last: dict = {}
    out = []
    for s in sorted(sigs, key=lambda x: x["i"]):
        key = (s["kind"], s["name"], s["side"], s["status"], s.get("neck"))
        if key in last and s["i"] - last[key] < ttl_bars:
            continue
        last[key] = s["i"]
        out.append(s)
    return out


def simulate(sig: dict, op, hi, lo, cl, H: int, books: list, levels) -> dict:
    j = sig["i"] + 1
    if j >= len(op):
        return {}
    price = float(op[j])
    res = {}
    for book in books:
        sl, tp = levels(book, sig["side"], price, sig["ch_stop"], sig["ch_tp"])
        d = 1 if sig["side"] == "LONG" else -1
        ok = (sl < price < tp) if d == 1 else (tp < price < sl)
        if not ok:
            continue
        entry = price * (1 + d * SLIP / 100)
        h, l = hi[j:j + H], lo[j:j + H]
        if len(h) == 0:
            continue
        if d == 1:
            hs, ht = l <= sl, h >= tp
        else:
            hs, ht = h >= sl, l <= tp
        ks = int(np.argmax(hs)) if hs.any() else 10 ** 9
        kt = int(np.argmax(ht)) if ht.any() else 10 ** 9
        if ks <= kt and ks < 10 ** 9:
            lvl, why = sl, "SL"
        elif kt < 10 ** 9:
            lvl, why = tp, "TP"
        else:
            lvl, why = float(cl[min(j + H, len(cl)) - 1]), "TIME"
        exit_fill = lvl * (1 - d * SLIP / 100)
        gross = d * (exit_fill / entry - 1) * 100
        fees = FEE * (1 + exit_fill / entry)
        res[book] = (gross - fees, why)
    return res


def stats(vals: list[float]) -> dict:
    if not vals:
        return {"n": 0}
    a = np.array(vals)
    w, lo_ = a[a > 0], a[a <= 0]
    sd = float(a.std(ddof=1)) if len(a) > 1 else 0.0
    tstat = float(a.mean() / (sd / np.sqrt(len(a)))) if sd > 0 else 0.0
    return {"n": int(len(a)), "win": round(float(len(w) / len(a) * 100), 1), "avg": round(float(a.mean()), 4),
            "t": round(tstat, 2),
            "pf": round(float(w.sum() / -lo_.sum()), 2) if lo_.sum() < 0 else None, "sum": round(float(a.sum()), 2)}


def build_stats(tf: str, sigs: list, df: pd.DataFrame, cfg: dict, books: list, levels) -> dict:
    op, hi, lo, cl = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    times = df.index
    recent_cut = times[-1] - pd.Timedelta(days=365 * 3)
    mid = times[len(times) // 2]
    H = HORIZON[tf]
    groups: dict = {}
    for s in dedupe(sigs, tf, cfg):
        r = simulate(s, op, hi, lo, cl, H, books, levels)
        if not r:
            continue
        t = times[min(s["i"] + 1, len(times) - 1)]
        names = s["names"] if s["kind"] == "candle" else []
        keys = [(s["kind"], "ANY", s["side"]), (s["kind"], "ANY", "BOTH")]
        if s["kind"] == "chart":
            keys += [(s["kind"], s["name"], s["side"])]
        elif s["kind"] == "candle":
            for nm in names:
                keys += [(s["kind"], nm, s["side"])]
        else:
            keys += [(s["kind"], "pattern present" if s.get("has_pat") else "no pattern", s["side"])]
        if s["kind"] == "candle":
            keys += [(s["kind"], "with-trend" if s["trend"] == "with trend" else "counter/range", "BOTH")]
        for k in keys:
            g = groups.setdefault(k, {b: {"all": [], "recent": [], "h1": [], "h2": []} for b in books})
            for b, (pnl, _) in r.items():
                g[b]["all"].append(pnl)
                if t >= recent_cut:
                    g[b]["recent"].append(pnl)
                (g[b]["h1"] if t < mid else g[b]["h2"]).append(pnl)
    out = {}
    for (kind, name, side), g in groups.items():
        out[f"{kind}|{name}|{side}"] = {b: {p: stats(v) for p, v in per.items()} for b, per in g.items()}
    return out


# --------------------------------------------------------------------------- #
# report
# --------------------------------------------------------------------------- #
def fmt_book(st: dict) -> str:
    if not st or st.get("n", 0) == 0:
        return "-"
    pf = "-" if st.get("pf") is None else f"{st['pf']:.2f}"
    return f"n={st['n']} win {st['win']:.0f}% avg {st['avg']:+.3f}% PF {pf}"


def consistent(entry: dict, book: str, min_n: int = 100) -> bool:
    """positive average in the full history, the last 3 years AND both halves, and a t-stat of at least 3
    (trades overlap, so even that is generous) - the only kind of edge worth a second look."""
    e = entry.get(book, {})
    ok = e.get("all", {}).get("t", 0) >= 3.0
    for p in ("all", "recent", "h1", "h2"):
        s = e.get(p, {})
        if s.get("n", 0) < (min_n if p == "all" else min_n // 4) or s.get("avg", -1) <= 0:
            ok = False
    return ok


def write_report(allstats: dict, info: dict, books: list, path: Path) -> str:
    L = ["# BTC history study", "",
         "Fake-money replay of the bot's own signals on BTC/USD history. Entry = next bar's open, fee 0.045% + slippage 0.03% per side,",
         "stop first if stop and target are touched in the same bar, no leverage. **History, not a promise.**", "",
         "Stops: `channel` = beyond the channel line (target = channel middle), `rr1` = 1:1, `pct1..pct5` = +1%..+5% target with a fixed 0.5% stop.", ""]
    L.append("## Data coverage")
    for tf in TFS:
        i = info.get(tf)
        L.append(f"- {tf}: " + (f"{i['from']} -> {i['to']}, {i['bars']} candles, {i['coverage_pct']}% of bars replayed" if i else "not available"))
    L.append("")
    summary = []
    for tf in TFS:
        st = allstats.get(tf)
        if not st:
            continue
        L += [f"## {tf}", ""]
        for kind, title in (("baseline", "Plain near-line setups (no candle needed) - the yardstick"),
                            ("candle", "Candle pattern at a channel line - the normal alert"),
                            ("chart", "Reversal chart patterns")):
            rows = [(k, v) for k, v in st.items() if k.startswith(kind + "|") and k.endswith("|BOTH")]
            if not rows:
                continue
            L.append(f"**{title}**")
            for k, v in rows:
                parts = [f"{b}: {fmt_book(v[b]['all'])}" for b in ("channel", "pct2", "pct5") if b in v]
                L.append(f"- all trades ({k.split('|')[1]}): " + " | ".join(parts))
            L.append("")
        # per pattern table (n >= 60 trades)
        det = [(k, v) for k, v in st.items() if k.split("|")[0] in ("candle", "chart") and k.split("|")[1] != "ANY"
               and not k.endswith("|BOTH") and v.get("channel", {}).get("all", {}).get("n", 0) >= 60]
        det.sort(key=lambda kv: -kv[1]["channel"]["all"]["avg"])
        if det:
            L.append("Per pattern / side (target = channel middle), best first - needs n>=60:")
            for k, v in det[:14]:
                kind, nm, side = k.split("|")
                L.append(f"- {nm} {side}: {fmt_book(v['channel']['all'])} | last 3y: {fmt_book(v['channel']['recent'])}")
            L.append("")
        for k, v in st.items():
            for b in books:
                if k.split("|")[1] != "ANY" and consistent(v, b):
                    summary.append((tf, k, b, v[b]["all"]))
    L += ["## Anything that held up everywhere?",
          "(positive average in the whole history, the last 3 years and both halves, with enough trades)", ""]
    if summary:
        for tf, k, b, s in sorted(summary, key=lambda x: -x[3]["avg"])[:25]:
            kind, nm, side = k.split("|")
            L.append(f"- {tf} {kind} {nm} {side} [{b}]: {fmt_book(s)}")
    else:
        L.append("- Nothing. No pattern/timeframe/target combination was profitable in every period after costs.")
    L.append("")
    tested = sum(len(v) for st in allstats.values() for v in st.values())
    L.append(f"{tested} timeframe/pattern/target combinations were tested, so a few look good by luck alone even with the t-stat filter - "
             "treat the list above as candidates, not proof.")
    txt = "\n".join(L)
    path.write_text(txt)
    return txt


# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=str(HERE / "btc_data"))
    ap.add_argument("--no-download", action="store_true")
    ap.add_argument("--intraday-start", default="2015-01-01", help="5m/15m/30m start (earlier trading is too thin to make real candles)")
    ap.add_argument("--timeframes", nargs="+", default=TFS)
    ap.add_argument("--budget-min", type=float, default=150.0, help="total time budget; download + replay share it")
    ap.add_argument("--procs", type=int, default=os.cpu_count() or 2)
    ap.add_argument("--max-bars", type=int, default=0, help="only the newest N bars per timeframe (quick tests)")
    ap.add_argument("--telegram", action="store_true", help="send a short summary to Telegram")
    a = ap.parse_args()
    a.stride = {"5m": 12, "15m": 8, "30m": 6, "1h": 4, "2h": 3, "4h": 2, "1d": 1}
    a.cp_stride = {"1h": 3, "2h": 2, "4h": 1, "1d": 1}
    import scanner as S
    import paper as PP
    cfg = S.load_config(str(HERE / "config.json"))
    books = PP.BOOKS
    t0 = time.time()
    OUT.mkdir(exist_ok=True)
    frames = load_all(Path(a.data_dir), not a.no_download, a.intraday_start, a.budget_min * 0.35)
    left = a.budget_min * 60 - (time.time() - t0)
    order = [tf for tf in a.timeframes if tf in frames]
    order.sort(key=lambda t: len(frames[t]))                       # small timeframes (many bars) last
    allstats, info = {}, {}
    for idx, tf in enumerate(order):
        df = frames[tf]
        if a.max_bars:
            df = df.tail(a.max_bars)
        share = len(df) / sum(len(frames[t].tail(a.max_bars) if a.max_bars else frames[t]) for t in order[idx:])
        deadline = time.time() + max(60.0, (a.budget_min * 60 - (time.time() - t0)) * share * 0.95)
        t1 = time.time()
        sigs, inf = replay_tf(tf, df, cfg, a, deadline)
        allstats[tf] = build_stats(tf, sigs, df, cfg, books, PP.levels)
        info[tf] = dict(inf, bars=len(df), **{"from": str(df.index[0].date()), "to": str(df.index[-1].date())})
        print(f"[replay] {tf}: {len(df)} bars, analysed {inf['analysed']}, signals {len(sigs)}, "
              f"coverage {inf['coverage_pct']}%, {time.time() - t1:.0f}s", flush=True)
    (OUT / "stats.json").write_text(json.dumps({"generated": pd.Timestamp.now("UTC").isoformat(), "books": books,
                                                "info": info, "stats": allstats}))
    txt = write_report(allstats, info, books, OUT / "REPORT.md")
    print(txt)
    if a.telegram:
        S.telegram("📊 BTC history study finished. Summary:\n\n" + txt[:3500])


if __name__ == "__main__":
    main()
