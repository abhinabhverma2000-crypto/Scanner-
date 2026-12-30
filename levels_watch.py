#!/usr/bin/env python3
"""Watches the two setups the user drew on TradingView (30 Dec 2026) and sends a Telegram alert at every step. Alerts only, no trades.
GOLD  15m SHORT: zone 3561.5-3565.0 breaks down -> price retests the zone from below -> short towards 3541
USOIL 4h  LONG : price comes back into the zone 77.50-77.90 -> bullish close -> long towards 81.15
Prices: Hyperliquid xyz:CL matches TVC USOIL. xyz:GOLD trades ~1-2$ above spot, so it is shifted by the live difference to Swissquote XAU/USD."""
import argparse, json, os, statistics, subprocess, sys, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
import requests

IST = timezone(timedelta(hours=5, minutes=30))
STATE = Path("watch_status/levels.json")
MIN = 60_000
ms = lambda *a: int(datetime(*a, tzinfo=IST).timestamp() * 1000)
SETUPS = {
    "GOLD": {"coin": "xyz:GOLD", "lo": 3561.5, "hi": 3565.0, "brk": 3560.5, "tp": 3541.0, "until": ms(2027, 1, 3, 0, 0)},
    "USOIL": {"coin": "xyz:CL", "lo": 77.50, "hi": 77.90, "conf": 78.00, "tp": 81.15, "until": ms(2027, 1, 9, 0, 0)},
}


def closed_market(now: int) -> bool:
    """Weekend and New Year's Day: the real gold / oil markets are shut, the perp price means nothing for the chart."""
    d = datetime.fromtimestamp(now / 1000, timezone.utc)
    wd, h = d.weekday(), d.hour
    if wd == 5 or (wd == 4 and h >= 22) or (wd == 6 and h < 23):
        return True
    return (d.month, d.day) == (12, 31) and h >= 22 or (d.month, d.day) == (1, 1) and h < 23


# ---------------------------------------------------------------- rules (candles: dicts t,o,h,l,c in chart prices; m5/m15/h1 only closed ones)
def step_gold(s, st, m1, m5, m15, h1, now):
    out = []
    p = lambda x: f"{x:,.1f}"
    if st["phase"] == "wait_break":
        b = next((x for x in m5 if x["t"] >= st["since"] and x["c"] <= s["brk"]), None)
        if b:
            st.update(phase="wait_retest", since=b["t"] + 5 * MIN)
            out.append(f"⚠️ GOLD: zone {p(s['lo'])}-{p(s['hi'])} neeche TOOT gaya (5m close {p(b['c'])}).\nAbhi trade nahi, ab zone ke RETEST ka wait hai.")
    if st["phase"] == "wait_retest":
        for x in (x for x in m1 if x["t"] >= st["since"]):
            if x["h"] >= s["lo"]:
                st.update(phase="active", since=x["t"], conf=False)
                out.append(f"🔴 GOLD SHORT: RETEST HO GAYA, TRADE ACTIVE\nPrice zone {p(s['lo'])}-{p(s['hi'])} me wapas aaya (abhi ~{p(x['c'])}).\n"
                           f"Chart ka target: {p(s['tp'])}\nSetup fail: 15m candle {p(s['hi'])} ke upar band ho.\nAgla alert: 15m candle zone ke neeche band hone pe (confirmation).")
                break
            if x["l"] <= s["tp"]:
                st["phase"] = "done"
                out.append(f"GOLD: retest ke bina hi target {p(s['tp'])} tak gir gaya. Trade nahi bani, watch band.")
                break
    if st["phase"] == "active":
        ev = [(x["t"] + 15 * MIN, "c", x) for x in m15 if x["t"] + 15 * MIN > st["since"]] + [(x["t"] + MIN, "p", x) for x in m1 if x["t"] >= st["since"]]
        for t, kind, x in sorted(ev, key=lambda e: (e[0], e[1])):
            if kind == "p" and x["l"] <= s["tp"]:
                st["phase"] = "done"
                out.append(f"🎯 GOLD SHORT: target {p(s['tp'])} LAG GAYA. Watch band.")
                break
            if kind == "c" and x["c"] > s["hi"]:
                st.update(phase="wait_break", since=t)
                out.append(f"❌ GOLD SHORT FAIL: 15m candle zone ke upar band hui ({p(x['c'])}). Naye breakdown ka wait phir se shuru.")
                break
            if kind == "c" and x["c"] < s["lo"] and not st.get("conf"):
                st["conf"] = True
                out.append(f"✅ GOLD SHORT CONFIRM: retest ke baad 15m candle zone ke neeche band hui ({p(x['c'])}). Target {p(s['tp'])}.")
    return out


def step_oil(s, st, m1, m5, m15, h1, now):
    out = []
    p = lambda x: f"{x:.2f}"
    if st["phase"] == "wait_touch":
        for x in (x for x in m1 if x["t"] >= st["since"]):
            st["peak"] = max(st.get("peak", 0), x["h"])
            if x["l"] <= s["hi"]:
                b = f"Pehle {p(st['peak'])} tak bounce kiya tha." if st["peak"] >= 78.5 else "Dhyan do: chart wala 78.6 tak ka bounce pehle nahi aaya."
                st.update(phase="active", since=x["t"], conf=False)
                out.append(f"🟢 USOIL LONG: RETEST HO GAYA, TRADE ACTIVE ZONE\nPrice zone {p(s['lo'])}-{p(s['hi'])} me aaya (abhi ~{p(x['c'])}). {b}\n"
                           f"Chart ka target: {p(s['tp'])}\nSetup fail: 1h candle {p(s['lo'])} ke neeche band ho.\nAgla alert: green 15m candle {p(s['conf'])} ke upar band hone pe (confirmation).")
                break
    if st["phase"] == "active":
        ev = ([(x["t"] + 15 * MIN, "c", x) for x in m15 if x["t"] + 15 * MIN > st["since"]] + [(x["t"] + 60 * MIN, "f", x) for x in h1 if x["t"] + 60 * MIN > st["since"]]
              + [(x["t"] + MIN, "p", x) for x in m1 if x["t"] >= st["since"]])
        for t, kind, x in sorted(ev, key=lambda e: (e[0], e[1])):
            if kind == "p" and x["h"] >= s["tp"]:
                st["phase"] = "done"
                out.append(f"🎯 USOIL LONG: target {p(s['tp'])} LAG GAYA. Watch band.")
                break
            if kind == "f" and x["c"] < s["lo"]:
                st["phase"] = "done"
                out.append(f"❌ USOIL LONG FAIL: 1h candle zone ke neeche band hui ({p(x['c'])}). Setup khatam, watch band.")
                break
            if kind == "c" and x["c"] >= s["conf"] and x["c"] > x["o"] and not st.get("conf"):
                st["conf"] = True
                out.append(f"✅ USOIL LONG CONFIRM: zone se green 15m candle band hui ({p(x['c'])}). Target {p(s['tp'])}.")
    return out


STEP = {"GOLD": step_gold, "USOIL": step_oil}


# ---------------------------------------------------------------- data
def candles(coin, interval, start, now, shift=0.0):
    r = requests.post("https://api.hyperliquid.xyz/info", timeout=20,
                      json={"type": "candleSnapshot", "req": {"coin": coin, "interval": interval, "startTime": start, "endTime": now}})
    r.raise_for_status()
    return [{"t": x["t"], **{k: float(x[k]) - shift for k in "ohlc"}} for x in r.json()]


def spot_gold(now):
    """Swissquote mid price, or None when the quote is missing or old."""
    j = requests.get("https://forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/XAU/USD", headers={"User-Agent": "Mozilla/5.0"}, timeout=15).json()
    if now - j[0]["ts"] > 3 * MIN:
        return None
    q = j[0]["spreadProfilePrices"][0]
    return (q["bid"] + q["ask"]) / 2


def telegram(text):
    r = requests.post(f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage",
                      data={"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text}, timeout=20)
    print("telegram", r.status_code, "|", text.replace("\n", " / "), flush=True)
    return r.status_code == 200


def save(st, commit=True):
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(st, indent=1))
    if not commit or os.getenv("WATCH_COMMIT") != "1":
        return
    run = lambda *a: subprocess.run(a, capture_output=True, text=True, timeout=90)
    run("git", "config", "user.name", "github-actions"); run("git", "config", "user.email", "actions@users.noreply.github.com")
    run("git", "add", str(STATE)); run("git", "commit", "-m", "levels watch status")
    for _ in range(4):
        run("git", "pull", "--rebase", "-q", "origin", "main")
        if run("git", "push", "-q", "origin", "HEAD:main").returncode == 0:
            return
        time.sleep(4)
    print("push failed", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--hours", type=float, default=5.5); a = ap.parse_args()
    now = int(time.time() * 1000)
    if STATE.exists():
        st = json.loads(STATE.read_text())
    else:
        st = {"basis": [], "GOLD": {"phase": "wait_break", "since": ms(2026, 12, 30, 11, 30)}, "USOIL": {"phase": "wait_touch", "since": ms(2026, 12, 30, 11, 30)}}      # charts were drawn at 11:17 / 11:28
    end, last_log = time.time() + a.hours * 3600, 0.0
    while time.time() < end and any(st[k]["phase"] != "done" for k in SETUPS):
        now = int(time.time() * 1000)
        log = []
        if not closed_market(now):
            try:
                sp, h = spot_gold(now), candles("xyz:GOLD", "1m", now - 3 * MIN, now)
                if sp and h:
                    st["basis"] = (st["basis"] + [round(h[-1]["c"] - sp, 2)])[-20:]
            except Exception as e:
                print("spot error", type(e).__name__, file=sys.stderr)
            for k, s in SETUPS.items():
                if st[k]["phase"] == "done":
                    continue
                try:
                    if k == "GOLD" and not st["basis"]:
                        continue
                    shift = statistics.median(st["basis"]) if k == "GOLD" else 0.0
                    since = max(st[k]["since"], st[k].get("seen", 0) - 90 * MIN)
                    get = lambda iv, n: [x for x in candles(s["coin"], iv, since - n * MIN, now, shift) if n == 1 or x["t"] + n * MIN <= now]
                    m1 = get("1m", 1)
                    before = json.dumps(st[k])
                    msgs = STEP[k](s, st[k], m1, get("5m", 5) if k == "GOLD" else [], get("15m", 15), get("1h", 60) if k == "USOIL" else [], now)
                    st[k]["seen"] = now
                    if m1:
                        st[k]["price"] = round(m1[-1]["c"], 2); log.append(f"{k} {st[k]['price']} {st[k]['phase']}")
                    if msgs:
                        for m in msgs:
                            telegram(m) or telegram(m)
                        save(st)
                except Exception as e:
                    print(k, "error", type(e).__name__, str(e)[:100], file=sys.stderr)
        for k, s in SETUPS.items():
            if st[k]["phase"] != "done" and now > s["until"]:
                st[k]["phase"] = "done"
                telegram(f"{k}: setup time pe poora nahi hua, watch band kar diya. Naya chart bhejo to phir laga dunga.")
                save(st)
        if not st.get("hello") and log:
            st["hello"] = telegram(f"👀 WATCH SHURU\nGOLD (abhi {st['GOLD'].get('price')}): zone 3561.5-3565 tootne ke baad retest pe SHORT alert\n"
                                   f"USOIL (abhi {st['USOIL'].get('price')}): zone 77.50-77.90 me aane pe LONG alert")
            save(st)
        if time.time() - last_log > 600:
            print(datetime.now(IST).strftime("%d %H:%M"), log, "basis", st["basis"][-3:], flush=True); last_log = time.time()
        time.sleep(30)
    save(st)
    done = all(st[k]["phase"] == "done" for k in SETUPS)
    if os.getenv("GITHUB_OUTPUT"):
        open(os.environ["GITHUB_OUTPUT"], "a").write(f"done={'yes' if done else 'no'}\n")


if __name__ == "__main__":
    main()
