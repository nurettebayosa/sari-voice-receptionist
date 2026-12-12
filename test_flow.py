"""Scripted calls against the running server (no Twilio needed)."""
import asyncio, json, sys, websockets
SCRIPTS = {
 "booking": ["Halo mbak, saya mau vaksin kucing saya", "Besok pagi bisa?", "Jam sembilan aja", "Iya betul, namanya Mochi", "Udah itu aja, makasih"],
 "emergency": ["Tolong mbak, anjing saya ketabrak motor, darahnya banyak"],
 "english": ["Hi, do you do grooming for dogs?", "How much is it?", "Can I come on Saturday afternoon?"],
 # a "yes" to "anything else?" must not end the call
 "english_more": ["Hi, I'd like to book a vaccine for my cat", "Monday at ten is fine", "Yes, that's right", "Yes", "Do you also do grooming? How much?", "No, that's all, bye"],
 # picks Indonesian first, as the greeting asks; a short "iya" must not flip back to English
 "pilih_id": ["Indonesia", "Halo, saya mau steril kucing saya", "Kucing betina, namanya Kiko", "Selasa pagi ada?", "Jam sembilan", "Nama saya Rina", "Iya", "Udah itu aja, makasih"],
 # speech recognition splits one sentence into pieces sent back to back: they must become one turn
 "pecah": ["Indonesia", ["Halo,", "saya mau", "vaksin kucing saya."], ["Udah?", "Itu aja.", "Makasih."]],
 # a first-time caller in Indonesian
 "baru_id": ["Halo, saya mau steril kucing saya", "Kucing betina, namanya Kiko", "Selasa pagi ada?", "Jam sembilan", "Nama saya Rina", "Iya betul", "Udah itu aja, makasih"],
}
PHONES = {"pecah": "+6285700003333", "english": "+15550001111", "baru_id": "+6285700001111", "pilih_id": "+6285700002222"}
async def run(name, phone):
    async with websockets.connect("ws://localhost:8000/ws") as ws:
        await ws.send(json.dumps({"type": "setup", "callSid": "CA" + name, "from": phone}))
        print(f"\n=== {name} ({phone})")
        g = json.loads(await asyncio.wait_for(ws.recv(), 30))   # the Indonesian language offer after the welcome
        print("Sari (greeting):", g.get("token"))
        for i, text in enumerate(SCRIPTS[name]):
            parts = text if isinstance(text, list) else [text]
            print("Caller:", " | ".join(parts))
            for k, part in enumerate(parts):
                if k: await asyncio.sleep(0.6)
                await ws.send(json.dumps({"type": "prompt", "voicePrompt": part, "lang": "en-US", "last": True}))
            line = ""
            while True:
                m = json.loads(await asyncio.wait_for(ws.recv(), 90))
                if m["type"] == "language":
                    print("   [switch to", m.get("transcriptionLanguage"), "]"); continue
                if m["type"] == "text":
                    line += m["token"]
                    if m.get("last"): print("Sari:", line.strip()); break
                elif m["type"] == "end":
                    print("Sari:", line.strip()); print("[end]", m.get("handoffData"))
                    if i < len(SCRIPTS[name]) - 1 and name != "emergency": print("!! ENDED EARLY")
                    return
for n in (sys.argv[1:] or SCRIPTS):
    asyncio.run(run(n, PHONES.get(n, "+6281234567890")))
