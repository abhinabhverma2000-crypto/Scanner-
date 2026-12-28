#!/usr/bin/env python3
"""Read-only: can DexScreener (batch lookup), GeckoTerminal token info (holders) and the public Solana RPC give what the rules need?"""
import json, time
import requests

H = {"Accept": "application/json;version=20230302", "User-Agent": "Mozilla/5.0 (paper-test)"}
GT = "https://api.geckoterminal.com/api/v2"


def get(url, **kw):
    r = requests.get(url, headers=H, timeout=25, **kw)
    print(f"[{r.status_code}] {url[:110]}  ({len(r.content)} bytes)")
    return r


def main():
    mints = []
    for dex in ("pump-fun", "pumpswap"):
        r = get(f"{GT}/networks/solana/dexes/{dex}/pools?page=1&sort=h24_tx_count_desc")
        if r.status_code == 200:
            for d in r.json()["data"][:15]:
                mints.append((dex, d["relationships"]["base_token"]["data"]["id"].split("_", 1)[1]))
        time.sleep(3)
    print("mints", len(mints))
    addr = ",".join(m for _, m in mints[:30])
    r = get(f"https://api.dexscreener.com/tokens/v1/solana/{addr}")
    if r.status_code == 200:
        j = r.json()
        print("dexscreener pairs:", len(j), "dexIds:", sorted({p.get("dexId") for p in j}))
        cur = [p for p in j if p.get("dexId") in ("pumpfun",)]
        print("curve pairs:", len(cur))
        for p in (cur[:1] or j[:1]):
            print(json.dumps({k: p.get(k) for k in ("dexId", "baseToken", "priceUsd", "txns", "volume", "priceChange", "liquidity", "fdv", "marketCap", "pairCreatedAt")})[:900])
    time.sleep(1)
    for dex, m in mints[:2] + mints[16:18]:
        r = get(f"{GT}/networks/solana/tokens/{m}/info")
        print("  GT info", dex, m[:8], r.status_code, json.dumps(r.json().get("data", {}).get("attributes", {}).get("holders"))[:300] if r.status_code == 200 else r.text[:120])
        time.sleep(4)
    m = mints[0][1]
    r = requests.post("https://api.mainnet-beta.solana.com", json={"jsonrpc": "2.0", "id": 1, "method": "getTokenLargestAccounts", "params": [m]}, timeout=25)
    print("[RPC mainnet-beta getTokenLargestAccounts]", r.status_code, r.text[:300].replace("\n", " "))
    r = requests.post("https://api.mainnet-beta.solana.com", json={"jsonrpc": "2.0", "id": 2, "method": "getTokenSupply", "params": [m]}, timeout=25)
    print("[RPC getTokenSupply]", r.status_code, r.text[:200].replace("\n", " "))


main()
