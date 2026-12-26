#!/usr/bin/env python3
"""One chart per paper trade of one book (default: 5 MIN TEST PHASE 0.7% = state key t5b, book t5b_pro), all in one PDF.
Usage: chart_trades.py paper.json [key] [book] [out_prefix]
Each chart: the candles of the trade's signal timeframe (3m/5m) around the trade, entry, SL line, TP line, the exit point.
Read-only: it only reads public candles from Hyperliquid and writes files."""
import csv
import json
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Rectangle

IST = timezone(timedelta(hours=5, minutes=30))
TF_MS = {"1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000}
GREEN, RED, GREY = "#16a34a", "#dc2626", "#6b7280"


def ist(ms, fmt="%d %b %H:%M"):
    return datetime.fromtimestamp(ms / 1000, IST).strftime(fmt)


def px(v):
    return f"{v:.6g}"


def fetch(coin, tf, start_ms, end_ms):
    import hyperliquid as hl
    raw = hl._post({"type": "candleSnapshot", "req": {"coin": coin, "interval": tf, "startTime": int(start_ms), "endTime": int(end_ms)}})
    time.sleep(1.1)
    return sorted(raw, key=lambda r: int(r["t"]))


def exit_px(tr):
    if "exit" in tr:
        return tr["exit"]
    legs = tr.get("legs") or []
    return legs[-1].get("fill") if legs and "exit_ms" in tr else None


def draw(ax, tr, candles, now_ms):
    tf = tr["tf"]
    step = TF_MS[tf]
    t0 = tr["opened_ms"]
    t1 = tr.get("exit_ms", now_ms)
    lo_ms, hi_ms = t0 - 25 * step, max(t1 + 20 * step, t0 + 30 * step)
    cs = [c for c in candles if lo_ms <= int(c["t"]) <= hi_ms]
    long_ = tr["side"] == "LONG"
    entry, sl, tp = tr["entry"], tr["sl0"], tr["tps"][0]
    for c in cs:
        x = int(c["t"]) / 60000.0
        o, h, l, cl = float(c["o"]), float(c["h"]), float(c["l"]), float(c["c"])
        col = GREEN if cl >= o else RED
        ax.vlines(x + step / 120000.0, l, h, color=col, linewidth=0.6)
        ax.add_patch(Rectangle((x + step / 600000.0, min(o, cl)), step / 60000.0 * 0.7, max(abs(cl - o), entry * 1e-6), color=col, linewidth=0))
    xs, xe = t0 / 60000.0, t1 / 60000.0
    xl, xr = lo_ms / 60000.0, hi_ms / 60000.0
    for lvl, colr in ((tp, GREEN), (sl, RED), (entry, GREY)):
        ax.hlines(lvl, xl, xr, colors=colr, linestyles=":", linewidth=0.5, alpha=0.6)
    ax.hlines(tp, xs, xe, colors=GREEN, linestyles="--", linewidth=1.0)
    ax.hlines(sl, xs, xe, colors=RED, linestyles="--", linewidth=1.0)
    ax.hlines(entry, xs, xe, colors=GREY, linestyles="-", linewidth=0.8)
    ax.text(xe, tp, " TP", color=GREEN, fontsize=6, va="center")
    ax.text(xe, sl, " SL", color=RED, fontsize=6, va="center")
    ax.plot([xs], [entry], marker="^" if long_ else "v", color="#2563eb", markersize=6, zorder=5)
    if exit_px(tr) is not None:
        ok = tr.get("pnl", 0) > 0
        ax.plot([xe], [exit_px(tr)], marker="o", color=GREEN if ok else RED, markeredgecolor="black", markersize=5, zorder=5)
    ys = [tp, sl, entry] + [float(c["h"]) for c in cs] + [float(c["l"]) for c in cs]
    pad = (max(ys) - min(ys)) * 0.06 or entry * 0.001
    ax.set_ylim(min(ys) - pad, max(ys) + pad)
    ax.set_xlim(lo_ms / 60000.0, (hi_ms + 8 * step) / 60000.0)
    ticks = ax.get_xticks()
    ax.set_xticks(ticks)
    ax.set_xticklabels([ist(int(x * 60000), "%H:%M") for x in ticks], fontsize=5)
    ax.tick_params(axis="y", labelsize=5)
    ax.grid(alpha=0.2, linewidth=0.4)


def main(path="paper.json", key="t5b", book="t5b_pro", out="paper_status/trades_5min_0.7"):
    st = json.loads(Path(path).read_text())[key]
    trades = [t for t in st["closed"] + st["open"] if t["book"] == book]
    trades.sort(key=lambda t: t["opened_ms"])
    now_ms = int(time.time() * 1000)
    print(f"{len(trades)} trades of book {book} (state {key}), round {st.get('round', 1)}")
    if trades:
        print("sample trade keys:", sorted(trades[0].keys()))

    need = {}
    for t in trades:
        k = (t["coin"], t["tf"])
        need[k] = min(need.get(k, t["opened_ms"]), t["opened_ms"])
    data = {}
    for (coin, tf), first in need.items():
        try:
            data[(coin, tf)] = fetch(coin, tf, first - 50 * TF_MS[tf], now_ms)
        except Exception as e:
            print(f"# no candles {coin} {tf}: {e}", file=sys.stderr)
            data[(coin, tf)] = []
    print(f"fetched candles for {len(data)} coin/timeframe pairs")

    Path(out).parent.mkdir(parents=True, exist_ok=True)
    wins = [t for t in trades if t.get("pnl", 0) > 0]
    losses = [t for t in trades if "pnl" in t and t["pnl"] <= 0]
    net = sum(t.get("pnl", 0) for t in trades)

    with open(out + ".csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["no", "opened_IST", "closed_IST", "coin", "side", "tf", "entry", "SL", "TP", "exit", "result", "pnl_usd", "held_min"])
        for i, t in enumerate(trades, 1):
            w.writerow([i, ist(t["opened_ms"]), ist(t["exit_ms"]) if "exit_ms" in t else "OPEN", t["coin"], t["side"], t["tf"],
                        px(t["entry"]), px(t["sl0"]), px(t["tps"][0]), px(exit_px(t)) if exit_px(t) is not None else "",
                        t.get("reason", "OPEN"), f"{t['pnl']:.2f}" if "pnl" in t else "", round((t.get("exit_ms", now_ms) - t["opened_ms"]) / 60000)])

    PER, COLS, ROWS = 6, 2, 3
    with PdfPages(out + ".pdf") as pdf:
        fig = plt.figure(figsize=(8.27, 11.69))
        fig.text(0.5, 0.94, "5 MIN TEST PHASE 0.7% - all trades", ha="center", fontsize=16, weight="bold")
        lines = [f"Round {st.get('round', 1)}: {ist(st['start_ms'])} to {ist(st['end_ms'])} IST" if "start_ms" in st else "",
                 f"Trades {len(trades)} | closed {len(wins) + len(losses)} | open {len(trades) - len(wins) - len(losses)}",
                 f"Win {len(wins)} / Loss {len(losses)} | net of closed trades {sum(t['pnl'] for t in wins + losses):+.2f}$",
                 "", "Chart: green/red candles = signal timeframe (3m or 5m)",
                 "Blue triangle = entry (up = LONG, down = SHORT)", "Green dashed line = TP, red dashed line = SL, grey = entry price",
                 "Circle = exit (green = profit, red = loss); no circle = trade still open", "Times are IST. Fees 0.045% + slippage 0.03% per side are in the P&L.",
                 "Fake money (paper test)."]
        fig.text(0.08, 0.88, "\n".join(lines), va="top", fontsize=9)
        pdf.savefig(fig)
        plt.close(fig)
        for p in range(0, len(trades), PER):
            fig, axes = plt.subplots(ROWS, COLS, figsize=(8.27, 11.69))
            for ax in axes.flat:
                ax.axis("off")
            for j, t in enumerate(trades[p:p + PER]):
                ax = axes.flat[j]
                ax.axis("on")
                cs = data.get((t["coin"], t["tf"]), [])
                n = p + j + 1
                if cs:
                    draw(ax, t, cs, now_ms)
                else:
                    ax.text(0.5, 0.5, "no candles", ha="center")
                if "pnl" in t:
                    res = f"{t['reason']} {t['pnl']:+.2f}$"
                    col = GREEN if t["pnl"] > 0 else RED
                else:
                    res, col = "OPEN", GREY
                ax.set_title(f"#{n} {t['coin']} {t['side']} {t['tf']}  {res}\nopen {ist(t['opened_ms'])}"
                             + (f" -> {ist(t['exit_ms'], '%H:%M')}" if "exit_ms" in t else "")
                             + f"\nE {px(t['entry'])}  SL {px(t['sl0'])}  TP {px(t['tps'][0])}", fontsize=6.5, color=col, loc="left")
            fig.tight_layout()
            pdf.savefig(fig)
            plt.close(fig)
    print("wrote", out + ".pdf", Path(out + ".pdf").stat().st_size // 1024, "KB;", out + ".csv")


if __name__ == "__main__":
    main(*sys.argv[1:5])
