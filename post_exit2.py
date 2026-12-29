"""Read-only: how far did each trade in post_exit_in.json go after entry / after our exit? 1-minute GeckoTerminal candles of the main pool."""
import json, time, requests
H={"Accept":"application/json;version=20230302","User-Agent":"Mozilla/5.0 (paper-test)"}
def get(u,p=None):
    for a in range(6):
        try:
            r=requests.get(u,params=p,headers=H,timeout=30)
            if r.status_code==200: return r.json()
            code=r.status_code
        except Exception as e: code=type(e).__name__
        time.sleep(10*(a+1))
    print("fail",code,u[:90]); return None
for t in json.load(open("post_exit_in.json")):
    ds=get("https://api.dexscreener.com/tokens/v1/solana/"+t["mint"]) or []
    ps=sorted([p for p in ds if p["baseToken"]["address"]==t["mint"]],key=lambda p:(p["dexId"]!="pumpswap",-((p.get("liquidity") or {}).get("usd") or 0)))
    if not ps: print("ROW",json.dumps({"symbol":t["symbol"],"err":"no pair"})); continue
    en=t["opened_ms"]//1000; ex=(t["exit_ms"] or t["opened_ms"]+3600_000)//1000
    p=ps[0]; c={}
    for end in (en+59000,int(time.time())+60):
        time.sleep(3)
        j=get(f"https://api.geckoterminal.com/api/v2/networks/solana/pools/{p['pairAddress']}/ohlcv/minute",{"aggregate":1,"limit":1000,"currency":"usd","token":t["mint"],"before_timestamp":end})
        for x in (j or {}).get("data",{}).get("attributes",{}).get("ohlcv_list",[]): c[x[0]]=x
    c=sorted(c.values()); r=t["ref"]; f=lambda v: round((v/r-1)*100,1)
    aft=[x for x in c if x[0]>ex]; hold=[x for x in c if en-60<=x[0]<=ex]
    row={"symbol":t["symbol"],"reason":t["reason"],"dex":p["dexId"],"pools":len(ps),"liq":(p.get("liquidity") or {}).get("usd"),"n":len(c),"now":f(float(p["priceUsd"]))}
    if hold: row["first_close"]=f(hold[0][4]); row["hold_high"]=f(max(x[2] for x in hold))
    if aft:
        for nm,w in(("1h",[x for x in aft if x[0]<=ex+3600]),("all",aft)):
            if w:
                a=max(w,key=lambda x:x[4]); row[nm+"_high"]=f(max(x[2] for x in w)); row[nm+"_close"]=f(a[4]); row[nm+"_min_after_exit"]=round((a[0]-ex)/60)
        k=next((x for x in aft if x[3]<r*.5),None); row["crash_min_after_exit"]=round((k[0]-ex)/60) if k else None
        row["last_candle_h_after"]=round((aft[-1][0]-ex)/3600,1)
    print("ROW",json.dumps(row),flush=True)
