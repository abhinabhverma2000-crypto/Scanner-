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

if __name__ == "__main__":
    main(*sys.argv[1:])
