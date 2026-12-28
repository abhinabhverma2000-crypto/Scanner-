#!/usr/bin/env python3
"""Read-only probe of the free PumpPortal websocket (new coins, trades, migrations). Prints message shapes for ~90 s. No secrets."""
import asyncio, json, time
import websockets

URL = "wss://pumpportal.fun/api/data"


async def main():
    t0 = time.time()
    kinds, samples, mints, trades_seen, per_mint = {}, {}, [], 0, {}
    async with websockets.connect(URL, ping_interval=20, open_timeout=20) as ws:
        await ws.send(json.dumps({"method": "subscribeNewToken"}))
        await ws.send(json.dumps({"method": "subscribeMigration"}))
        print("connected, subscribed")
        subscribed = 0
        while time.time() - t0 < 90:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=10)
            except asyncio.TimeoutError:
                continue
            m = json.loads(raw)
            k = m.get("txType") or ("msg" if "message" in m else "other")
            kinds[k] = kinds.get(k, 0) + 1
            if k not in samples:
                samples[k] = m
            if k == "create" and subscribed < 400:
                mints.append(m["mint"])
                await ws.send(json.dumps({"method": "subscribeTokenTrade", "keys": [m["mint"]]}))
                subscribed += 1
            if k in ("buy", "sell"):
                per_mint[m["mint"]] = per_mint.get(m["mint"], 0) + 1
            if k == "migrate":
                print("MIGRATE", json.dumps(m)[:400])
    print("msg kinds:", kinds)
    for k, m in samples.items():
        print("sample", k, json.dumps(m)[:700])
    print("tokens subscribed:", subscribed, "tokens with trades:", len(per_mint), "max trades on one token:", max(per_mint.values()) if per_mint else 0)
    print("msgs/sec:", round(sum(kinds.values()) / (time.time() - t0), 1))


asyncio.run(main())
