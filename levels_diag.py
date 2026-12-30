"""Read-only: which free price source matches the user's TradingView charts (gold 15m, US oil 4h)?"""
import requests,time,datetime as D
H={"User-Agent":"Mozilla/5.0"}
ist=lambda ms:D.datetime.fromtimestamp(ms/1000+19800,D.timezone.utc).strftime("%d %H:%M")
def hl(b): return requests.post("https://api.hyperliquid.xyz/info",json=b,timeout=20).json()
try:
    m=hl({"type":"metaAndAssetCtxs","dex":"xyz"})
    for u,c in zip(m[0]["universe"],m[1]):
        if any(k in u["name"].upper() for k in("GOLD","XAU","CL","OIL","WTI","BRENT")): print("HL",u["name"],c.get("markPx"),"oracle",c.get("oraclePx"),"vol",c.get("dayNtlVlm"))
except Exception as e: print("HL err",e)
now=int(time.time()*1000)
def ca(c,i,h): return hl({"type":"candleSnapshot","req":{"coin":c,"interval":i,"startTime":now-h*3600_000,"endTime":now}})
for c in("xyz:GOLD","xyz:CL"):
    try:
        for x in ca(c,"1m",2):
            if ist(x["t"])[3:] in("11:16","11:17","11:18","11:27","11:28","11:29"): print(c,"1m",ist(x["t"]),x["o"],x["h"],x["l"],x["c"])
        for x in ca(c,"15m",7): print(c,"15m",ist(x["t"]),x["o"],x["h"],x["l"],x["c"])
    except Exception as e: print(c,"err",e)
for i in("XAU/USD","WTI/USD","USOIL/USD","OIL/USD","WTICO/USD"):
    try:
        r=requests.get("https://forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/"+i,headers=H,timeout=20); print("SQ",i,r.status_code,r.text[:230])
    except Exception as e: print("SQ",i,"err",type(e).__name__)
for s in("GC=F","CL=F"):
    try:
        r=requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{s}?interval=5m&range=1d",headers=H,timeout=20); j=r.json()["chart"]["result"][0]["meta"]; print("YH",s,r.status_code,j["regularMarketPrice"],ist(j["regularMarketTime"]*1000))
    except Exception as e: print("YH",s,"err",type(e).__name__)
try: print("GA",requests.get("https://api.gold-api.com/price/XAU",headers=H,timeout=20).text[:200])
except Exception as e: print("GA err",type(e).__name__)
print("now",ist(now))
