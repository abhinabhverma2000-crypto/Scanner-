"""Telegram connection diagnosis. Prints only safe facts: bot username, chat-id shape, masked ids. Never the token."""
import os, requests
tok, chat = os.getenv("TELEGRAM_BOT_TOKEN", ""), os.getenv("TELEGRAM_CHAT_ID", "")
def mask(s):
    s = str(s)
    return s if len(s) <= 4 else s[:2] + "*" * (len(s) - 4) + s[-2:]
print(f"chat id secret: length {len(chat)}, digits-only(ignoring leading '-'): {chat.lstrip('-').isdigit()}, "
      f"has spaces/newline: {chat != chat.strip()}, masked: {mask(chat.strip())}")
r = requests.get(f"https://api.telegram.org/bot{tok.strip()}/getMe", timeout=20)
j = r.json()
print("getMe:", "OK -> bot username @" + j["result"]["username"] if r.ok else f"FAILED {r.status_code} {j.get('description')}")
if r.ok:
    u = requests.get(f"https://api.telegram.org/bot{tok.strip()}/getUpdates", timeout=20).json().get("result", [])
    ids = sorted({str((x.get("message") or x.get("my_chat_member") or {}).get("chat", {}).get("id")) for x in u})
    ids = [i for i in ids if i != "None"]
    print(f"people who pressed Start / wrote to this bot: {len(ids)} -> masked ids: {[mask(i) for i in ids]}")
    print("secret chat id is among them:", chat.strip() in ids)
