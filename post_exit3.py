"""Read-only: minute-by-minute path of the stopped-out trades in post_exit_in.json."""
import json,time,requests
H={"Accept":"application/json;version=20230302","User-Agent":"Mozilla/5.0 (paper-test)"}
def get(u,p=None):
    for a in range(6):
        r=requests.get(u,params=p,headers=H,timeout=30)
        if r.status_code==200: return r.json()
        time.sleep(10*(a+1))
for t in json.load(open("post_exit_in.json")):
    if t["reason"]!="SL": continue
    ps=[p for p in get("https://api.dexscreener.com/tokens/v1/solana/"+t["mint"]) if p["dexId"]=="pumpswap"]
    en=t["opened_ms"]//1000; time.sleep(3)
    j=get(f"https://api.geckoterminal.com/api/v2/networks/solana/pools/{ps[0]['pairAddress']}/ohlcv/minute",{"aggregate":1,"limit":1000,"currency":"usd","token":t["mint"],"before_timestamp":en+7200})
    f=lambda v:round((v/t["ref"]-1)*100,1)
    print("ROW",t["symbol"],t["opened_ms"],t["exit_ms"],[[round((x[0]-en)/60,1),f(x[1]),f(x[2]),f(x[3]),f(x[4])] for x in sorted(j["data"]["attributes"]["ohlcv_list"])],flush=True)
