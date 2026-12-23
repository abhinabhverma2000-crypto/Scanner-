"""Diagnostic (read-only, public data): which non-crypto (HIP-3) markets does Hyperliquid list, and can we read their candles?"""
import json, sys, time
import hyperliquid as H

def show(title, x):
    print(f"--- {title}"); print(x if isinstance(x, str) else json.dumps(x)[:1500]); sys.stdout.flush()

try:
    dexs = H._post({"type": "perpDexs"})
    names = [d["name"] for d in dexs if d]
    show("perpDexs", names)
except Exception as e:
    names = ["xyz"]; show("perpDexs FAILED", repr(e))
for dex in names[:8]:
    try:
        pl = H._post({"type": "metaAndAssetCtxs", "dex": dex})
        rows = []
        for u, c in zip(pl[0]["universe"], pl[1]):
            if u.get("isDelisted"):
                continue
            rows.append((float(c.get("dayNtlVlm") or 0), u["name"], c.get("markPx")))
        rows.sort(reverse=True)
        print(f"=== dex {dex}: {len(rows)} markets (24h volume USD | name | mark)")
        for v, n, m in rows[:70]:
            print(f"{v:>14,.0f} | {n} | {m}")
    except Exception as e:
        print(f"=== dex {dex} FAILED: {e!r}")
now = int(time.time() * 1000)
for coin in ("xyz:GOLD", "xyz:SILVER", "xyz:EUR", "xyz:NVDA", "xyz:SP500", "GOLD"):
    for iv in ("5m", "1m"):
        try:
            r = H._post({"type": "candleSnapshot", "req": {"coin": coin, "interval": iv, "startTime": now - 400 * H.INTERVAL_MS[iv], "endTime": now}})
            print(f"candles {coin} {iv}: {len(r)} rows" + (f", last t={r[-1]['t']} c={r[-1]['c']}" if r else ""))
        except Exception as e:
            print(f"candles {coin} {iv} FAILED: {e!r}")
        time.sleep(0.5)
