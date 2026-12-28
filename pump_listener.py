#!/usr/bin/env python3
"""Runs the pump.fun paper test (see pump_paper.py): listens to the free PumpPortal websocket for a few hours, then saves and exits.
The workflow starts the next run right after, so the test keeps going. Fake money only - no wallet, no keys, no real trade.

usage: pump_listener.py [--hours 5.7] [--state pump_status/pump_state.json] [--tokens pump_tokens.json]
Env: PUMP_COMMIT=1 -> commit the report + trade state to the repo every 20 min (the workflow sets it); TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pump_paper as PP

URL = "wss://pumpportal.fun/api/data"
STATUS = Path("pump_status")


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


def load_books(path: Path) -> dict:
    books = {}
    if path.exists():
        try:
            for d in json.loads(path.read_text()):
                b = PP.Book.from_dict(d)
                books[b.mint] = b
        except Exception as e:
            print(f"[pump] could not read {path}: {e}", file=sys.stderr)
    return books


def save(st: dict, books: dict, state_path: Path, tok_path: Path) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(st))
    tok_path.write_text(json.dumps([b.to_dict() for b in books.values()]))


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
    try:
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage", data={"chat_id": chat, "text": text[:4000]}, timeout=20)
    except Exception as e:
        print(f"[pump] telegram error {type(e).__name__}", file=sys.stderr)


def sol_usd() -> float | None:
    try:
        import hyperliquid as hl
        return float(hl.load_universe()["SOL"].mark_price)
    except Exception:
        return None


# ------------------------------------------------------------ main loop
async def run(args) -> int:
    import websockets
    state_path, tok_path = Path(args.state), Path(args.tokens)
    st, books = load_state(state_path), load_books(tok_path)
    deadline = time.time() + args.hours * 3600
    loop = asyncio.get_running_loop()
    pending_subs: list[str] = []
    pending_unsubs: list[str] = []
    outbox: list[str] = []
    ctx = {"sol": sol_usd(), "sol_at": time.time(), "last_save": 0.0, "last_commit": time.time() - 1020, "reconnects": 0}
    print(f"[pump] start: round {st['round']} (window {PP._t(st['start_ms'])} -> {PP._t(st['end_ms'])}), {len(books)} coins restored, "
          f"{sum(len(s['open']) for s in st['sets'].values())} open trades")

    def emit(lines: list[str]) -> None:
        outbox.extend(lines)

    def housekeeping(now: int) -> None:
        for m, b in list(books.items()):
            age = (now - b.created_ms) / PP.MIN
            holding = any(t["mint"] == m for s in st["sets"].values() for t in s["open"])
            if holding:
                continue
            if age > 185 or (age > 40 and b.holders() < 50 and not b.grad) or (age > 75 and not b.grad):
                del books[m]
                pending_unsubs.append(m)

    async def tick() -> None:
        while time.time() < deadline:
            await asyncio.sleep(20)
            now = now_ms()
            emit(PP.expire(st, books, now))
            emit(PP.scan(st, books, now))
            housekeeping(now)
            if now >= st["end_ms"]:
                summ = PP.finalize(st, books, now)
                final = PP.report(st, books, now, ctx["sol"], final=True)
                STATUS.mkdir(exist_ok=True)
                (STATUS / f"round_{st['round']}_final.txt").write_text(final)
                telegram(final)
                git_commit([str(STATUS)], f"pump paper round {st['round']} final")
                if Path("paper_stop.txt").exists():
                    print("[pump] paper_stop.txt present - test stopped after this round")
                    st["stopped"] = True
                    save(st, books, state_path, tok_path)
                    return
                rounds = st.get("rounds", []) + [summ]
                st.clear()
                st.update(PP.new_state(now, summ["round"] + 1, rounds))
                print(f"[pump] round {summ['round']} finished: {summ['sets']}")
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
            if st.get("stopped"):
                return

    async def listen() -> None:
        backoff = 2
        while time.time() < deadline and not st.get("stopped"):
            try:
                async with websockets.connect(URL, ping_interval=20, open_timeout=20, max_size=2**22) as ws:
                    backoff = 2
                    await ws.send(json.dumps({"method": "subscribeNewToken"}))
                    await ws.send(json.dumps({"method": "subscribeMigration"}))
                    keys = list(books)                              # re-subscribe the coins we already follow
                    for i in range(0, len(keys), 100):
                        await ws.send(json.dumps({"method": "subscribeTokenTrade", "keys": keys[i:i + 100]}))
                    print(f"[pump] connected (re-subscribed {len(keys)} coins)")
                    last_flush = time.time()
                    while time.time() < deadline and not st.get("stopped"):
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=5)
                            ev = json.loads(raw)
                            handle(ev)
                        except asyncio.TimeoutError:
                            pass
                        if (pending_subs or pending_unsubs) and time.time() - last_flush > 1.5:
                            if pending_subs:
                                batch, pending_subs[:] = pending_subs[:100], pending_subs[100:]
                                await ws.send(json.dumps({"method": "subscribeTokenTrade", "keys": batch}))
                            if pending_unsubs:
                                batch, pending_unsubs[:] = pending_unsubs[:100], pending_unsubs[100:]
                                await ws.send(json.dumps({"method": "unsubscribeTokenTrade", "keys": batch}))
                            last_flush = time.time()
            except Exception as e:
                ctx["reconnects"] += 1
                print(f"[pump] connection problem ({type(e).__name__}: {str(e)[:80]}), retry in {backoff}s", file=sys.stderr)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    def handle(ev: dict) -> None:
        tx = ev.get("txType")
        now = now_ms()
        if tx == "create" and ev.get("mint"):
            if ev["mint"] not in books:
                books[ev["mint"]] = PP.book_from_create(ev, now)
                pending_subs.append(ev["mint"])
                st["stats"]["created"] += 1
        elif tx in ("buy", "sell"):
            b = books.get(ev.get("mint"))
            if b is None:
                return
            st["stats"]["events"] += 1
            b.on_trade(ev, now)
            emit(PP.on_price(st, b.mint, b.mcap, now))
        elif tx == "migrate":
            b = books.get(ev.get("mint"))
            if b is not None and not b.grad:
                b.grad = True
                st["stats"]["graduated"] += 1

    await asyncio.gather(listen(), tick())
    # normal end of this run
    now = now_ms()
    STATUS.mkdir(exist_ok=True)
    (STATUS / "last_report.txt").write_text(PP.report(st, books, now, ctx["sol"]))
    save(st, books, state_path, tok_path)
    git_commit([str(STATUS)], "pump paper status (run end)")
    print(f"[pump] run end: {len(books)} coins saved, reconnects {ctx['reconnects']}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=5.7)
    ap.add_argument("--state", default="pump_status/pump_state.json")
    ap.add_argument("--tokens", default="pump_tokens.json")
    args = ap.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
