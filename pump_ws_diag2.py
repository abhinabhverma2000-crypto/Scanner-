#!/usr/bin/env python3
"""Read-only: do trades arrive on the PumpPortal websocket for coins that ARE trading right now? (GeckoTerminal tells which.)"""
import asyncio, json, time
import requests
import websockets

H = {"Accept": "application/json;version=20230302"}


def active_mints():
    out = []
    for dex in ("pump-fun", "pumpswap"):
        for sort in ("h24_tx_count_desc",):
            r = requests.get(f"https://api.geckoterminal.com/api/v2/networks/solana/dexes/{dex}/pools?page=1&sort={sort}", headers=H, timeout=25)
            print(dex, r.status_code)
            if r.status_code != 200:
                continue
            for d in r.json()["data"]:
                a = d["attributes"]
                m5 = a["transactions"]["m5"]
                mint = d["relationships"]["base_token"]["data"]["id"].split("_", 1)[1]
                out.append((dex, mint, m5["buys"] + m5["sells"], a["market_cap_usd"] or a["fdv_usd"], a["name"]))
            time.sleep(2.5)
    return out


async def main():
    pools = active_mints()
    print("pools:", len(pools))
    for p in sorted(pools, key=lambda x: -x[2])[:6]:
        print("  ", p)
    act = [p for p in pools if p[2] > 0]
    mints = [p[1] for p in act][:40]
    kind = {p[1]: p[0] for p in pools}
    got = {}
    async with websockets.connect("wss://pumpportal.fun/api/data", ping_interval=20, open_timeout=20) as ws:
        await ws.send(json.dumps({"method": "subscribeTokenTrade", "keys": mints}))
        print("subscribed to", len(mints), "currently trading coins")
        t0 = time.time()
        sample = None
        while time.time() - t0 < 60:
            try:
                m = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
            except asyncio.TimeoutError:
                continue
            if m.get("txType") in ("buy", "sell"):
                got[m["mint"]] = got.get(m["mint"], 0) + 1
                sample = sample or m
            elif "message" in m:
                print("msg:", m["message"][:100])
    print("coins that sent trades:", len(got), "total trades:", sum(got.values()))
    for mnt, n in sorted(got.items(), key=lambda kv: -kv[1])[:6]:
        print("  ", kind.get(mnt), mnt[:8], n)
    print("sample trade:", json.dumps(sample)[:600])


asyncio.run(main())
