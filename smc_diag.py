"""Diagnostic (read-only, public data, paper only): run the SMC model right now on the top-40 coins and print every setup it sees,
with the same acceptance check the paper engine uses, so we can see why a setup did or did not open a paper trade."""
import time, sys
from datetime import datetime, timezone
import hyperliquid as hl
import smcmodel as S

ctx = hl.load_universe()
now = int(time.time() * 1000)
print("now UTC", datetime.fromtimestamp(now / 1000, timezone.utc).strftime("%H:%M"), "| phase-1 window active:", S.in_active_period(now))
START = {"phase2": int(datetime(2026, 12, 23, 11, 6, tzinfo=timezone.utc).timestamp() * 1000), "phase1": int(datetime(2026, 12, 23, 10, 27, tzinfo=timezone.utc).timestamp() * 1000)}
for coin in hl.top_coins(ctx, 40, 0.0):
    try:
        d1 = hl.fetch_candles(coin, "1h", 300); time.sleep(1.0)
        d30 = hl.fetch_candles(coin, "30m", 300); time.sleep(1.0)
        d15 = hl.fetch_candles(coin, "15m", 300); time.sleep(1.0)
    except Exception as e:
        print("skip", coin, e); continue
    for mode in ("windows", "24h"):
        for sg in S.smc_signals(coin, d1, d30, d15, {}, mode=mode):
            px = ctx[coin].mark_price
            ok = (sg["sl"] < sg["fill_price"] < sg["tps"][0]) if sg["side"] == "LONG" else (sg["tps"][0] < sg["fill_price"] < sg["sl"])
            ph = "phase1" if mode == "windows" else "phase2"
            fl = datetime.fromtimestamp(sg["fill_ms"] / 1000, timezone.utc).strftime("%d %H:%M")
            print(f"{ph} {coin} {sg['side']} fill {fl}UTC after_start={sg['fill_ms'] >= START[ph]} fill_px={sg['fill_price']:g} sl={sg['sl']:g} tp={sg['tps'][0]:g} mark={px:g} price_order_ok={ok} key={sg['key']}")
