#!/usr/bin/env python3
"""Read-only probe: which free public sources give pump.fun coin data from GitHub Actions? Prints status + a short sample. No secrets."""
import json, sys, time
import requests

H = {"Accept": "application/json;version=20230302", "User-Agent": "Mozilla/5.0 (paper-test)"}
GT = "https://api.geckoterminal.com/api/v2"


def get(url, **kw):
    try:
        r = requests.get(url, headers=H, timeout=25, **kw)
        try:
            j = r.json()
        except Exception:
            j = None
        print(f"[{r.status_code}] {url}  ({len(r.content)} bytes)")
        return r.status_code, j, r
    except Exception as e:
        print(f"[ERR] {url}: {e}")
        return None, None, None
    finally:
        time.sleep(2.2)


def short(o, n=1800):
    s = json.dumps(o, indent=None)[:n]
    print("   ", s)


def main():
    # 1 dex slugs
    st, j, _ = get(f"{GT}/networks/solana/dexes?page=1")
    if j:
        print("   dexes:", [d["id"] for d in j.get("data", []) if "pump" in d["id"] or "pump" in d["attributes"]["name"].lower()])
    for dex in ("pump-fun", "pumpswap"):
        st, j, _ = get(f"{GT}/networks/solana/dexes/{dex}/pools?page=1&sort=h24_volume_usd_desc")
        if j and j.get("data"):
            print(f"   {dex}: {len(j['data'])} pools; first:")
            short(j["data"][0])
    st, j, _ = get(f"{GT}/networks/solana/new_pools?page=1")
    pool = tok = None
    if j and j.get("data"):
        print("   new_pools:", len(j["data"]), "ages(min):", [round((time.time() - time.mktime(time.strptime(d["attributes"]["pool_created_at"][:19], "%Y-%m-%dT%H:%M:%S")) + time.timezone) / 60) for d in j["data"][:8]])
        print("   dexes in new_pools:", sorted({d["relationships"]["dex"]["data"]["id"] for d in j["data"]}))
        short(j["data"][0])
    st, j, _ = get(f"{GT}/networks/solana/dexes/pumpswap/pools?page=1&sort=h24_volume_usd_desc")
    if j and j.get("data"):
        d = j["data"][0]
        pool = d["attributes"]["address"]
        tok = d["relationships"]["base_token"]["data"]["id"].split("_", 1)[1]
    if pool:
        st, j, _ = get(f"{GT}/networks/solana/pools/{pool}/ohlcv/minute?aggregate=1&limit=5")
        if j:
            short(j, 700)
        st, j, _ = get(f"{GT}/networks/solana/tokens/{tok}/info")
        if j:
            short(j, 1500)
    st, j, _ = get(f"{GT}/networks/solana/trending_pools?duration=1h&page=1")
    if j and j.get("data"):
        print("   trending_pools:", len(j["data"]), sorted({d["relationships"]["dex"]["data"]["id"] for d in j["data"]}))
    # DexScreener
    st, j, _ = get("https://api.dexscreener.com/token-profiles/latest/v1")
    if j:
        print("   dexscreener profiles:", len(j) if isinstance(j, list) else type(j), [x.get("chainId") for x in (j if isinstance(j, list) else [])][:10])
    st, j, _ = get("https://api.dexscreener.com/latest/dex/search?q=pumpswap%20SOL")
    if j and j.get("pairs"):
        print("   dexscreener search pairs:", len(j["pairs"]), "sample dex:", j["pairs"][0].get("dexId"))
        short(j["pairs"][0], 900)
    # pump.fun own API
    for u in ("https://frontend-api-v3.pump.fun/coins/latest", "https://frontend-api-v3.pump.fun/coins?offset=0&limit=5&sort=last_trade_timestamp&order=DESC&includeNsfw=false"):
        st, j, r = get(u)
        if j:
            short(j, 900)
        elif r is not None:
            print("   body:", r.text[:200].replace("\n", " "))


if __name__ == "__main__":
    main()
