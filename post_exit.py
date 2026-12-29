"""Read-only: for every WINNING trade of a pump paper set, how high did the price go AFTER our exit?
Needs: pump_status/pump_state.json (committed by the listener), DexScreener (pair addresses), GeckoTerminal 1-minute candles (free)."""
import json, sys, time, csv
import requests
SET = sys.argv[1] if len(sys.argv) > 1 else "E"
H = {"Accept": "application/json;version=20230302", "User-Agent": "Mozilla/5.0 (paper-test)"}
st = json.load(open("pump_status/pump_state.json"))
s = st["sets"][SET]
wins = [t for t in s["closed"] if t["pnl"] > 0]
print(f"set {SET}: closed {len(s['closed'])} wins {len(wins)} (round {st['round']})")

def pools(mint):
    r = requests.get("https://api.dexscreener.com/tokens/v1/solana/" + mint, timeout=25)
    return [(p["pairAddress"], p["dexId"]) for p in (r.json() if r.status_code == 200 else [])]

def candles(pool):
    for attempt in range(4):
        r = requests.get(f"https://api.geckoterminal.com/api/v2/networks/solana/pools/{pool}/ohlcv/minute",
                         params={"aggregate": 1, "limit": 1000, "currency": "usd", "before_timestamp": int(time.time()) + 60}, headers=H, timeout=30)
        if r.status_code == 200:
            return r.json()["data"]["attributes"]["ohlcv_list"]
        time.sleep(8 * (attempt + 1))
    return None

rows = []
for t in wins:
    time.sleep(2.5)
    ps = pools(t["mint"])
    ex_s = t["exit_ms"] // 1000
    en_s = t["opened_ms"] // 1000
    allc = []
    for pool, dex in ps[:2]:
        time.sleep(2.5)
        c = candles(pool)
        if c:
            allc += c
    row = {"symbol": t["symbol"], "mint": t["mint"], "reason": t["reason"], "pnl": round(t["pnl"], 2),
           "opened": t["opened_ms"], "closed": t["exit_ms"], "entry_px": t["entry"], "ref": t["ref"], "exit_px": t["exit"]}
    if allc:
        after = [c for c in allc if c[0] > ex_s]
        near = [c for c in after if c[0] <= ex_s + 3600]
        before = [c for c in allc if en_s - 60 <= c[0] <= en_s + 60]
        row["candle_px_at_entry"] = before[0][4] if before else None
        row["peak_1h_after"] = max((c[2] for c in near), default=None)
        row["peak_all_after"] = max((c[2] for c in after), default=None)
        row["last_px"] = max(allc, key=lambda c: c[0])[4]
        row["candles"] = len(allc)
    rows.append(row)
    e = t["entry"]
    f = lambda v: f"{(v / e - 1) * 100:+.0f}%" if v else "n/a"
    print(f"{t['symbol']:<12} {t['reason']:<4} closed {f(t['exit'])} | peak 1h after {f(row.get('peak_1h_after'))} | peak after (all) {f(row.get('peak_all_after'))} | now {f(row.get('last_px'))} | candle@entry/ref {round(row['candle_px_at_entry']/t['ref'],2) if row.get('candle_px_at_entry') else 'n/a'}")
json.dump(rows, open(f"/tmp/post_exit_{SET}.json", "w"))
