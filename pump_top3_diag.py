"""Read-only: can we get the top-3 holders' share of a pump.fun coin from FREE public Solana RPCs?
Tries several keyless RPC endpoints; for each coin: getTokenLargestAccounts -> owners -> drop owners that are program accounts (bonding curve / pool)."""
import time, json, requests
SYS = "11111111111111111111111111111111"
RPCS = ["https://api.mainnet-beta.solana.com", "https://solana-rpc.publicnode.com", "https://solana.drpc.org", "https://rpc.ankr.com/solana"]
def rpc(url, method, params):
    r = requests.post(url, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout=25)
    return r.status_code, (r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text[:120])
def mints():
    out = []
    for q in ("pumpswap", "pump"):
        r = requests.get("https://api.dexscreener.com/latest/dex/search?q=" + q, timeout=25)
        for p in r.json().get("pairs", []):
            if p.get("chainId") == "solana" and p.get("dexId") in ("pumpswap", "pumpfun") and (p.get("txns", {}).get("h1", {}).get("buys", 0) > 20):
                out.append((p["dexId"], p["baseToken"]["address"], p["baseToken"]["symbol"]))
    seen, res = set(), []
    for d, m, s in out:
        if m not in seen:
            seen.add(m); res.append((d, m, s))
    return res
cand = mints()
print("candidates", len(cand), [c[0] for c in cand][:12])
pick = [c for c in cand if c[0] == "pumpswap"][:3] + [c for c in cand if c[0] == "pumpfun"][:3]
for url in RPCS:
    print("\n==", url)
    for d, m, s in pick:
        t = time.time()
        try:
            sc, j = rpc(url, "getTokenLargestAccounts", [m])
            if sc != 200 or not isinstance(j, dict) or "result" not in j:
                print(s, d, "largest ->", sc, str(j)[:140]); continue
            accs = j["result"]["value"]
            sc2, sup = rpc(url, "getTokenSupply", [m])
            supply = float(sup["result"]["value"]["uiAmount"])
            sc3, ai = rpc(url, "getMultipleAccounts", [[a["address"] for a in accs], {"encoding": "jsonParsed"}])
            owners = [(x["data"]["parsed"]["info"]["owner"] if x else None) for x in ai["result"]["value"]]
            sc4, oi = rpc(url, "getMultipleAccounts", [owners, {"encoding": "base64", "dataSlice": {"offset": 0, "length": 0}}])
            prog = [(x["owner"] if x else SYS) for x in oi["result"]["value"]]
            rows = [(float(a["uiAmount"]) / supply * 100, o[:6], pr == SYS) for a, o, pr in zip(accs, owners, prog)]
            wallets = [r for r in rows if r[2]]
            print(s, d, f"ok {time.time()-t:.1f}s | raw top3 {[round(r[0],1) for r in rows[:3]]} | wallet-only top3 {[round(r[0],1) for r in wallets[:3]]} sum {sum(r[0] for r in wallets[:3]):.1f}% | program-owned {[round(r[0],1) for r in rows if not r[2]]}")
        except Exception as e:
            print(s, d, "error", type(e).__name__, str(e)[:100])
        time.sleep(1.5)
