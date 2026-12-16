"""Server guards without a phone or a model: python test_server.py"""
import importlib, json, os, tempfile
os.environ["CLINIC_DB"] = os.path.join(tempfile.mkdtemp(), "clinic.db")
from fastapi.testclient import TestClient
bad = []
def check(name, ok):
    if not ok: bad.append(name)

def load(**env):
    for k in ("WS_SECRET", "MAX_CALLS_PER_DAY"): os.environ.pop(k, None)
    os.environ.update(env)
    import app.main as m
    return importlib.reload(m)

m = load()
c = TestClient(m.app)
# A call through the WebSocket is logged with the caller's full number...
with c.websocket_connect("/ws") as s:
    s.send_text(json.dumps({"type": "setup", "callSid": "CA1", "from": "+6281234567890"}))
    first = json.loads(s.receive_text())
    check("greets", first.get("type") == "text")
today = c.get("/api/today").json()
nums = [k["phone"] for k in today["calls"]] + [a["owner_phone"] for a in today["appointments"]]
check("dashboard masks every number", all("67890" not in (n or "") and "+62" not in (n or "") for n in nums))
check("dashboard keeps the last three digits", any((n or "").endswith("890") for n in nums))
check("mask of a browser caller", m.mask("client:abc") == "browser" and m.mask("") == "")

# With WS_SECRET, only a call that came through /twiml gets in.
m = load(WS_SECRET="s3cret")
c = TestClient(m.app)
tw = c.post("/twiml", data={"CallSid": "CA2"}).text
check("twiml signs the socket url", f"sig={m.ws_sig('CA2')}" in tw)
try:
    with c.websocket_connect("/ws") as s:
        s.send_text(json.dumps({"type": "setup", "callSid": "CA2"}))
        s.receive_text()
    check("unsigned socket is refused", False)
except Exception:
    pass
with c.websocket_connect(f"/ws?sig={m.ws_sig('CA2')}") as s:
    s.send_text(json.dumps({"type": "setup", "callSid": "CA2"}))
    check("signed socket is served", json.loads(s.receive_text()).get("type") == "text")

# The daily cap turns callers away politely.
m = load(MAX_CALLS_PER_DAY="0")
c = TestClient(m.app)
with c.websocket_connect("/ws") as s:
    s.send_text(json.dumps({"type": "setup", "callSid": "CA3"}))
    said, end = json.loads(s.receive_text()), json.loads(s.receive_text())
    check("cap says why", "demo line" in said.get("token", ""))
    check("cap hangs up", end.get("type") == "end")

total = 9
for b in bad: print("WRONG:", b)
print(f"{total - len(bad)}/{total} right")
raise SystemExit(1 if bad else 0)
