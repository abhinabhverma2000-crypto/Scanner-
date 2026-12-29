#!/usr/bin/env python3
"""Runs the pump.fun paper test (see pump_paper.py) for a few hours, then saves and exits; the workflow starts the next run right after.
Free public data only: PumpPortal websocket (new coins + graduations), DexScreener (price/volume), GeckoTerminal (holders).
Fake money only - no wallet, no keys, no real trade.

usage: pump_listener.py [--hours 5.6] [--state pump_status/pump_state.json] [--tokens pump_tokens.json]
Env: PUMP_COMMIT=1 -> commit the report + trade state to the repo every 20 min; TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID for alerts."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

import pump_paper as PP

URL = "wss://pumpportal.fun/api/data"
DS_URL = "https://api.dexscreener.com/tokens/v1/solana/"
GT_INFO = "https://api.geckoterminal.com/api/v2/networks/solana/tokens/{}/info"
STATUS = Path("pump_status")
HDR = {"Accept": "application/json;version=20230302", "User-Agent": "Mozilla/5.0 (paper-test)"}


def now_ms() -> int:
    return int(time.time() * 1000)


# ------------------------------------------------------------ files / git / telegram
def load_state(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text())
        except Exception as e:
            print(f"[pump] could not read {path}: {e}", file=sys.stderr)
    return PP.new_state(now_ms())


BOOKS_GZ = Path("pump_status/books.json.gz")      # committed copy of the coins that matter, so a restart does not forget them


def load_books(path: Path) -> dict:
    """Coins from the workflow cache AND from the committed copy; for a coin in both, the fresher one wins.
    (A cancelled run does not save the cache, so the cache alone can be hours old.)"""
    import gzip
    books: dict = {}
    for src in (path, BOOKS_GZ):
        if not src.exists():
            continue
        try:
            raw = gzip.decompress(src.read_bytes()).decode() if src.suffix == ".gz" else src.read_text()
            rows = json.loads(raw)
            for d in rows:
                b = PP.Book.from_dict(d)
                if b.mint not in books or b.polled_ms > books[b.mint].polled_ms:
                    books[b.mint] = b
            print(f"[pump] read {len(rows)} coins from {src}")
        except Exception as e:
            print(f"[pump] could not read {src}: {e}", file=sys.stderr)
    return books


def save(st: dict, books: dict, state_path: Path, tok_path: Path) -> None:
    import gzip
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(st))
    tok_path.write_text(json.dumps([b.to_dict() for b in list(books.values())]))
    n = now_ms()
    open_m = {t["mint"] for s in st["sets"].values() for t in s["open"]}      # coins with an open trade are always kept
    keep = [b.to_dict() for b in list(books.values()) if b.mint in open_m or not b.dead and (b.grad or 8 <= (n - b.created_ms) / PP.MIN <= 190)]
    BOOKS_GZ.write_bytes(gzip.compress(json.dumps(keep).encode()))


def git_commit(paths: list[str], msg: str) -> None:
    if os.getenv("PUMP_COMMIT") != "1":
        return
    try:
        run = lambda *a: subprocess.run(a, capture_output=True, text=True, timeout=120)
        run("git", "config", "user.name", "github-actions")
        run("git", "config", "user.email", "actions@users.noreply.github.com")
        run("git", "add", *paths)
        if run("git", "diff", "--cached", "--quiet").returncode == 0:
            return
        run("git", "commit", "-m", msg)
        for _ in range(4):
            run("git", "pull", "--rebase", "-q", "origin", "main")
            if run("git", "push", "-q", "origin", "HEAD:main").returncode == 0:
                return
            time.sleep(5)
        print("[pump] git push failed", file=sys.stderr)
    except Exception as e:
        print(f"[pump] git error: {e}", file=sys.stderr)


def telegram(text: str) -> None:
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat or not text:
        return
    import requests
    parts, cur = [], ""                                      # Telegram allows ~4000 characters per message
    for line in text.split("\n"):
        if cur and len(cur) + len(line) + 1 > 3900:
            parts.append(cur)
            cur = ""
        cur += ("\n" if cur else "") + line[:3900]
    parts.append(cur)
    try:
        for part in parts:
            requests.post(f"https://api.telegram.org/bot{token}/sendMessage", data={"chat_id": chat, "text": part}, timeout=20)
    except Exception as e:
        print(f"[pump] telegram error {type(e).__name__}", file=sys.stderr)


def sol_usd() -> Optional[float]:
    try:
        import hyperliquid as hl
        return float(hl.load_universe()["SOL"].mark_price)
    except Exception:
        return None


# ------------------------------------------------------------ free data sources
def ds_fetch(mints: list[str]) -> Optional[dict]:
    """DexScreener batch lookup (30 coins per request). Returns {mint: best pair} or None when the request failed."""
    import requests
    out: dict = {}
    for i in range(0, len(mints), 30):
        chunk = mints[i:i + 30]
        try:
            r = requests.get(DS_URL + ",".join(chunk), headers=HDR, timeout=25)
            if r.status_code != 200:
                print(f"[pump] dexscreener {r.status_code}", file=sys.stderr)
                return out or None
            by: dict = {}
            for p in r.json():
                a = (p.get("baseToken") or {}).get("address")
                if a:
                    by.setdefault(a, []).append(p)
            for a, ps in by.items():
                pref = [p for p in ps if p.get("dexId") == "pumpswap"] or [p for p in ps if p.get("dexId") == "pumpfun"] or ps
                out[a] = max(pref, key=lambda p: ((p.get("volume") or {}).get("h24") or 0))
        except Exception as e:
            print(f"[pump] dexscreener error {type(e).__name__}", file=sys.stderr)
            return out or None
        time.sleep(0.4)
    return out


_gt_last = [0.0]


def gt_holders(book: PP.Book) -> Optional[int]:
    """Holder count from GeckoTerminal (free, rate limited: asked only for coins that pass every other rule)."""
    import requests
    wait = 2.5 - (time.time() - _gt_last[0])
    if wait > 0:
        time.sleep(wait)
    _gt_last[0] = time.time()
    try:
        r = requests.get(GT_INFO.format(book.mint), headers=HDR, timeout=25)
        if r.status_code != 200:
            return None
        h = (r.json().get("data", {}).get("attributes", {}) or {}).get("holders") or {}
        return int(h["count"]) if h.get("count") is not None else None
    except Exception:
        return None


_rpc_last = [0.0]
SOLANA_RPC = "https://api.mainnet-beta.solana.com"
SYS_PROGRAM = "11111111111111111111111111111111"


def _rpc(method: str, params: list):
    import requests
    r = requests.post(SOLANA_RPC, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout=25)
    j = r.json() if r.status_code == 200 else {}
    return j.get("result")


def rpc_top3(book: PP.Book) -> Optional[float]:
    """% of supply held by the 3 biggest WALLETS of a coin (token accounts whose owner is a program, e.g. the bonding curve or a
    pool, are dropped). Free public RPC only: it often answers 429, then None is returned and the coin is looked at again later."""
    wait = 6.0 - (time.time() - _rpc_last[0])
    if wait > 0:
        time.sleep(wait)
    _rpc_last[0] = time.time()
    try:
        big = _rpc("getTokenLargestAccounts", [book.mint])
        if not big:
            return None
        accs = big["value"]
        sup = _rpc("getTokenSupply", [book.mint])
        supply = float(sup["value"]["uiAmount"])
        ai = _rpc("getMultipleAccounts", [[a["address"] for a in accs], {"encoding": "jsonParsed"}])
        owners = [(x["data"]["parsed"]["info"]["owner"] if x else None) for x in ai["value"]]
        oi = _rpc("getMultipleAccounts", [[o for o in owners if o], {"encoding": "base64", "dataSlice": {"offset": 0, "length": 0}}])
        progs = iter([(x["owner"] if x else SYS_PROGRAM) for x in oi["value"]])
        wallets = []
        for a, o in zip(accs, owners):
            if o and next(progs) == SYS_PROGRAM:
                wallets.append(float(a["uiAmount"]) / supply * 100)
        return round(sum(wallets[:3]), 2)
    except Exception:
        return None


# ------------------------------------------------------------ main loop
async def run(args) -> int:
    import websockets
    state_path, tok_path = Path(args.state), Path(args.tokens)
    st, books = load_state(state_path), load_books(tok_path)
    if st.get("version") != 2:                                   # state written by an older layout
        st = PP.new_state(now_ms())
    PP.ensure_sets(st)
    deadline = time.time() + args.hours * 3600
    loop = asyncio.get_running_loop()
    outbox: list[str] = []
    ctx = {"sol": sol_usd(), "sol_at": time.time(), "last_save": 0.0, "last_commit": time.time() - 1020, "reconnects": 0}
    print(f"[pump] start: round {st['round']} (window {PP._t(st['start_ms'])} -> {PP._t(st['end_ms'])}), {len(books)} coins restored, "
          f"{sum(len(s['open']) for s in st['sets'].values())} open trades, SOL {ctx['sol']}")

    def counted_top3(b):
        v = rpc_top3(b)
        st["stats"]["top3_ok" if v is not None else "top3_fail"] += 1
        return v

    def poll_scan(now: int) -> None:
        """One cycle (runs in a worker thread): refresh prices, check open trades, look for new entries."""
        sol = ctx["sol"]
        if not sol:
            return
        open_m = {t["mint"] for s in st["sets"].values() for t in s["open"]}
        due = []
        for b in list(books.values()):
            age = (now - b.created_ms) / PP.MIN
            if b.mint in open_m or b.dead and not b.grad:
                continue
            if 10 <= age <= 62 and now - b.polled_ms >= 110_000:
                due.append(b.mint)
            elif 62 < age <= 190 and b.grad and now - b.polled_ms >= 300_000:
                due.append(b.mint)
        mints = list(open_m) + due[:120]
        if mints:
            res = ds_fetch(mints)
            st["stats"]["polls"] += 1
            if res is None:
                st["stats"]["poll_errors"] += 1
            else:
                for m in mints:
                    b = books.get(m)
                    if b is None:
                        continue
                    pair = res.get(m)
                    if pair is None:
                        b.miss += 1
                        if b.miss >= 6 and (now - b.created_ms) / PP.MIN > 25 and m not in open_m:
                            b.dead = True
                        continue
                    b.miss = 0
                    b.update(pair, sol, now)
                    if (now - b.created_ms) / PP.MIN >= 15 and b.mcap < 40 and not b.grad and m not in open_m:
                        b.dead = True                              # never took off: stop polling it
                    elif b.grad:
                        b.dead = False
                    outbox.extend(PP.on_price(st, m, b.px, now))
                    outbox.extend(PP.on_liquidity(st, b, pair, now))
        # LIQ sets: look at every graduated coin about once a minute (only its liquidity, so the other tests see the same prices as before)
        extra = [b.mint for b in list(books.values()) if b.grad and now - b.lq_ms >= 55_000 and (now - b.created_ms) / PP.MIN <= 190][:150]
        if extra:
            for m, pair in (ds_fetch(extra) or {}).items():
                b = books.get(m)
                if b is not None:
                    outbox.extend(PP.on_liquidity(st, b, pair, now))
        outbox.extend(PP.expire(st, books, now))
        outbox.extend(PP.scan(st, books, now, gt_holders, counted_top3))

    def housekeeping(now: int) -> None:
        open_m = {t["mint"] for s in st["sets"].values() for t in s["open"]}
        for m, b in list(books.items()):
            age = (now - b.created_ms) / PP.MIN
            if m in open_m:
                continue
            if age > 190 or (age > 70 and b.dead):
                del books[m]

    async def tick() -> None:
        while time.time() < deadline and not st.get("stopped"):
            await asyncio.sleep(20)
            now = now_ms()
            await loop.run_in_executor(None, poll_scan, now)
            housekeeping(now)
            if now >= st["end_ms"]:
                summ = PP.finalize(st, books, now, stop=Path("paper_stop.txt").exists())
                final = PP.report(st, books, now, ctx["sol"], final=True)
                STATUS.mkdir(exist_ok=True)
                (STATUS / f"round_{st['round']}_final.txt").write_text(final)
                telegram(final)
                git_commit([str(STATUS)], f"pump paper round {st['round']} final")
                rounds = st.get("rounds", []) + [summ]
                print(f"[pump] round {summ['round']} finished: {summ['sets']}")
                if Path("paper_stop.txt").exists():
                    print("[pump] paper_stop.txt present - test stopped after this round")
                    st["stopped"] = True
                    save(st, books, state_path, tok_path)
                    return
                fresh = PP.new_state(now, summ["round"] + 1, rounds)
                PP.carry_over(st, fresh)
                st.clear()
                st.update(fresh)
            if time.time() - ctx["sol_at"] > 600:
                ctx["sol"], ctx["sol_at"] = sol_usd() or ctx["sol"], time.time()
            if time.time() - ctx["last_save"] > 300:
                save(st, books, state_path, tok_path)
                ctx["last_save"] = time.time()
            if time.time() - ctx["last_commit"] > 1200:
                STATUS.mkdir(exist_ok=True)
                (STATUS / "last_report.txt").write_text(PP.report(st, books, now, ctx["sol"]))
                save(st, books, state_path, tok_path)
                await loop.run_in_executor(None, git_commit, [str(STATUS)], "pump paper status")
                ctx["last_commit"] = time.time()
            if outbox:
                text = "\n".join(outbox)
                outbox.clear()
                print(text)
                await loop.run_in_executor(None, telegram, "🧪 PUMP PAPER\n" + text)

    def handle(ev: dict) -> None:
        tx, now = ev.get("txType"), now_ms()
        if tx == "create" and ev.get("mint") and ev["mint"] not in books:
            books[ev["mint"]] = PP.book_from_create(ev, now)
            st["stats"]["created"] += 1
            outbox.extend(PP.on_create(st, books[ev["mint"]], ev, ctx["sol"], now))
        elif tx == "migrate":
            b = books.get(ev.get("mint"))
            if b is not None and not b.grad:
                b.grad, b.dead = True, False
                st["stats"]["graduated"] += 1

    async def listen() -> None:
        backoff = 2
        while time.time() < deadline and not st.get("stopped"):
            try:
                async with websockets.connect(URL, ping_interval=20, open_timeout=20, max_size=2 ** 22) as ws:
                    backoff = 2
                    await ws.send(json.dumps({"method": "subscribeNewToken"}))
                    await ws.send(json.dumps({"method": "subscribeMigration"}))
                    print("[pump] websocket connected")
                    while time.time() < deadline and not st.get("stopped"):
                        try:
                            handle(json.loads(await asyncio.wait_for(ws.recv(), timeout=5)))
                        except asyncio.TimeoutError:
                            pass
            except Exception as e:
                ctx["reconnects"] += 1
                print(f"[pump] connection problem ({type(e).__name__}: {str(e)[:80]}), retry in {backoff}s", file=sys.stderr)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    await asyncio.gather(listen(), tick())
    now = now_ms()
    STATUS.mkdir(exist_ok=True)
    (STATUS / "last_report.txt").write_text(PP.report(st, books, now, ctx["sol"]))
    save(st, books, state_path, tok_path)
    git_commit([str(STATUS)], "pump paper status (run end)")
    print(f"[pump] run end: {len(books)} coins saved, websocket reconnects {ctx['reconnects']}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=5.6)
    ap.add_argument("--state", default="pump_status/pump_state.json")
    ap.add_argument("--tokens", default="pump_tokens.json")
    return asyncio.run(run(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
