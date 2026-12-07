"""Scripted calls against the running server (no Twilio needed)."""
import asyncio, json, sys, websockets
SCRIPTS = {
 "booking": ["Halo mbak, saya mau vaksin kucing saya", "Besok pagi bisa?", "Jam sembilan aja", "Iya betul, namanya Mochi", "Udah itu aja, makasih"],
 "emergency": ["Tolong mbak, anjing saya ketabrak motor, darahnya banyak"],
 "english": ["Hi, do you do grooming for dogs?", "How much is it?", "Can I come on Saturday afternoon?"],
}
async def run(name, phone):
    async with websockets.connect("ws://localhost:8000/ws") as ws:
        await ws.send(json.dumps({"type": "setup", "callSid": "CA" + name, "from": phone}))
        print(f"\n=== {name} ({phone})")
        for text in SCRIPTS[name]:
            print("Caller:", text)
            await ws.send(json.dumps({"type": "prompt", "voicePrompt": text, "lang": "en-US" if name == "english" else "id-ID", "last": True}))
            line = ""
            while True:
                m = json.loads(await asyncio.wait_for(ws.recv(), 90))
                if m["type"] == "text":
                    line += m["token"]
                    if m.get("last"): print("Sari:", line.strip()); break
                elif m["type"] == "end":
                    print("Sari:", line.strip()); print("[end]", m.get("handoffData")); return
for n in (sys.argv[1:] or SCRIPTS):
    asyncio.run(run(n, "+6281234567890" if n != "english" else "+15550001111"))
