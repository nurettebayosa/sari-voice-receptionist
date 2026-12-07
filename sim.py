"""Talk to the agent by typing, over the same WebSocket protocol Twilio uses. python sim.py [caller_phone]"""
import asyncio, json, sys, websockets

async def main():
    phone = sys.argv[1] if len(sys.argv) > 1 else "+6281234567890"
    async with websockets.connect("ws://localhost:8000/ws") as ws:
        await ws.send(json.dumps({"type": "setup", "callSid": "CAsim", "from": phone, "to": "+1555", "direction": "inbound"}))
        print("Sari: Halo, Klinik Hewan Sahabat, dengan Sari. Ada yang bisa saya bantu?")
        while True:
            text = await asyncio.to_thread(input, "Kamu: ")
            await ws.send(json.dumps({"type": "prompt", "voicePrompt": text, "lang": "id-ID", "last": True}))
            line = ""
            while True:
                m = json.loads(await ws.recv())
                if m["type"] == "text":
                    line += m["token"]
                    if m.get("last"): print("Sari:", line.strip()); break
                elif m["type"] == "end":
                    print("Sari:", line.strip()); print("[call ended]", m.get("handoffData")); return

asyncio.run(main())
