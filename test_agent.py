"""The agent's turn handling without a phone or a model: python test_agent.py"""
import asyncio, os, re, tempfile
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

    # 3. The front desk sees each turn live: what the caller said, the tool Sari used and what it returned,
    #    her reply with its first-words time, and an emergency rule that skips the model.
    from types import SimpleNamespace as N
    def tool_chunk():
        f = N(name="find_slots", arguments='{"service": "vaccine", "day": "tomorrow"}')
        return N(choices=[N(delta=N(content=None, tool_calls=[N(index=0, id="c1", function=f, model_extra={})]))])
    rounds = iter([[tool_chunk()], [chunk("Tomorrow we have nine and nine thirty. Which suits you? ")]])
    async def gen(items):
        for it in items: yield it
    async def open_tools(): return gen(next(rounds))
    b = Agent("CA2", "+6281222222222", send)
    b.lang = "en-US"; b.open_stream = open_tools
    b.hear("Can Milo get his vaccine tomorrow?")
    await b.task
    kinds = [e["k"] for e in b.events]
    tool = next((e for e in b.events if e["k"] == "tool"), {})
    reply = next((e for e in b.events if e["k"] == "sari"), {})
    check("timeline order: caller, Sari's 'let me check', tool, Sari", kinds[:4] == ["caller", "sari", "tool", "sari"])
    check("no silence while the schedule is checked", reply.get("text") == "Let me check the schedule." and b.events[3]["text"].startswith("Tomorrow"))
    check("tool line says what came back", tool.get("name") == "find_slots" and re.fullmatch(r"\d+ free slots?, first \d\d:\d\d", tool.get("note", "")))
    check("reply carries its first-words time", isinstance(reply.get("ms"), int) and reply["ms"] >= 300)
    row = clinic.db().execute("select events, ended from calls where call_sid='CA2'").fetchone()
    check("saved after the turn, while the call is still on", row[0] and '"find_slots"' in row[0] and row[1] is None)
    sent.clear()
    b.hear("Oh no, he is choking on a bone")
    await b.task
    rule = next((e for e in b.events if e["k"] == "rule"), {})
    check("emergency rule fired before the model", rule.get("matched", "").startswith("choking") and b.outcome.startswith("transferred"))
    ended = clinic.db().execute("select ended from calls where call_sid='CA2'").fetchone()[0]
    b.save()  # a late save must not reopen a call that has ended
    check("an ended call stays ended", ended and clinic.db().execute("select ended from calls where call_sid='CA2'").fetchone()[0] == ended)

    # 4. A slow model does not hold the call: after HEDGE_S the next model is asked too and the first answer wins;
    #    a model that refuses hands over at once.
    import app.agent as ag, time as _t
    class Slow:
        class chat:
            class completions:
                @staticmethod
                async def create(model, **k):
                    if model == "slow": await asyncio.sleep(5); return "slow-stream"
                    if model == "down": raise RuntimeError("429")
                    return "fast-stream"
    keep = (ag.LLM, ag.MODELS, ag.HEDGE_S)
    ag.LLM, ag.HEDGE_S = Slow, 0.2
    try:
        ag.MODELS = ["slow", "fast"]; t0 = _t.monotonic(); got = await Agent("CA3", "+620", send).open_stream()
        check("slow model hedged by the next one", got == "fast-stream" and _t.monotonic() - t0 < 1.0)
        ag.MODELS = ["down", "slow", "fast"]; t0 = _t.monotonic(); got = await Agent("CA4", "+620", send).open_stream()
        check("refused model hands over at once", got == "fast-stream" and _t.monotonic() - t0 < 1.0)
    finally:
        ag.LLM, ag.MODELS, ag.HEDGE_S = keep

asyncio.run(run())
total = 15
for b in bad: print("WRONG:", b)
print(f"{total - len(bad)}/{total} right")
raise SystemExit(1 if bad else 0)
