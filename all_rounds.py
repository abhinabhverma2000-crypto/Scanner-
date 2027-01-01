"""Read-only: net result of every finished round + the running round of all paper tests in paper.json."""
import json, sys
st = json.load(open(sys.argv[1]))
def dump(k, s):
    cur = {}
    for t in s.get("closed", []):
        b = t.get("book", "scale"); c = cur.setdefault(b, [0, 0, 0.0]); c[0] += 1; c[1] += t["pnl"] > 0; c[2] += t["pnl"]
    print("TEST " + json.dumps({"key": k, "name": s.get("name"), "round": s.get("round", 1), "start": s.get("start_ms"), "fin": s.get("finalized"),
        "invert": s.get("invert"), "rr11": s.get("rr11"), "history": s.get("history", []), "cur": cur, "open": len(s.get("open", []))}))
dump("main", st)
for k, v in st.items():
    if isinstance(v, dict) and "closed" in v: dump(k, v)
