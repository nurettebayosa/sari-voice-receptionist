"""The agent's turn handling without a phone or a model: python test_agent.py"""
import asyncio, os, tempfile
from types import SimpleNamespace as NS
os.environ["CLINIC_DB"] = os.path.join(tempfile.mkdtemp(), "clinic.db")
from app import clinic
from app.agent import Agent
clinic.init(seed=False)
bad = []
def check(name, ok):
    if not ok: bad.append(name)

def chunk(text):
    return NS(choices=[NS(delta=NS(content=text, tool_calls=None))])

async def run():
    sent = []
    async def send(m): sent.append(m)
    a = Agent("CA1", "+6281111111111", send)
    a.lang = "en-US"

    # 1. The model fails halfway through a reply: the caller hears an apology, not silence.
    async def broken():
        yield chunk("Sure, Monday works. ")
        raise ConnectionError("stream reset")
    async def open_broken(): return broken()
    a.open_stream = open_broken
    await a.on_prompt("Can I book a check-up on Monday?")
    spoken = " ".join(m.get("token", "") for m in sent if m.get("type") == "text")
    check("first sentence still spoken", "Monday works" in spoken)
    check("apology after the failure", "say that again" in spoken)
    check("partial reply kept in memory", any(m["role"] == "assistant" and "Monday works" in (m.get("content") or "") for m in a.messages))

    # 2. The caller interrupts a reply that is still being written: it stops, and memory holds what they heard.
    gate = asyncio.Event()
    async def slow():
        yield chunk("We have nine, nine thirty, ten, ")
        await gate.wait()
        yield chunk("and many more slots. ")
    async def open_slow(): return slow()
    a.open_stream = open_slow
    before = len(a.messages)
    a.task = asyncio.create_task(a.on_prompt("What times are free on Tuesday?"))
    await asyncio.sleep(0.05)
    a.interrupted("We have nine, nine")
    await asyncio.sleep(0.05)
    check("in-flight reply cancelled", a.task.done())
    last = a.messages[-1]
    check("memory holds only what was heard", last["role"] == "assistant" and last["content"].startswith("We have nine, nine") and "many more" not in last["content"])
    check("the earlier reply is untouched", any("Monday works" in (m.get("content") or "") for m in a.messages[:before]))

asyncio.run(run())
total = 6
for b in bad: print("WRONG:", b)
print(f"{total - len(bad)}/{total} right")
raise SystemExit(1 if bad else 0)
