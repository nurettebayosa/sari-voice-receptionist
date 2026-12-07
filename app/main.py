"""FastAPI server: TwiML webhook, ConversationRelay WebSocket, handoff action and a staff dashboard."""
import json, os, html
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response, HTMLResponse, JSONResponse
from . import clinic
from .agent import Agent, CLINIC_NAME

PUBLIC_HOST = os.environ.get("PUBLIC_HOST", "localhost:8000")      # e.g. abc.trycloudflare.com
ON_CALL_VET = os.environ.get("ON_CALL_VET_NUMBER", "")
app = FastAPI(title="Sari – voice receptionist")
clinic.init()


def twiml(body):
    return Response('<?xml version="1.0" encoding="UTF-8"?><Response>' + body + "</Response>", media_type="text/xml")


@app.post("/twiml")
async def incoming(request: Request):
    greet = f"Halo, {CLINIC_NAME}, dengan Sari. Ada yang bisa saya bantu?"
    return twiml(
        f'<Connect action="https://{PUBLIC_HOST}/handoff">'
        f'<ConversationRelay url="wss://{PUBLIC_HOST}/ws" welcomeGreeting="{html.escape(greet)}" '
        f'ttsLanguage="id-ID" transcriptionLanguage="multi" interruptible="any" ignoreBackchannel="true" '
        f'hints="vaksin,grooming,sterilisasi,steril,kucing,anjing,besok,lusa">'
        f'<Language code="id-ID"/><Language code="en-US"/>'
        f"</ConversationRelay></Connect>")


@app.post("/handoff")
async def handoff(request: Request):
    form = await request.form()
    data = json.loads(form.get("HandoffData") or "{}")
    if data.get("reasonCode") == "transfer" and ON_CALL_VET:
        return twiml(f"<Dial>{html.escape(ON_CALL_VET)}</Dial>")
    return twiml("<Hangup/>")


@app.websocket("/ws")
async def ws(socket: WebSocket):
    await socket.accept()
    agent = None
    send = lambda m: socket.send_text(json.dumps(m))
    try:
        while True:
            msg = json.loads(await socket.receive_text())
            t = msg.get("type")
            if t == "setup":
                agent = Agent(msg.get("callSid", "sim"), msg.get("from", ""), send)
            elif t == "prompt" and agent and msg.get("last", True):
                await agent.on_prompt(msg.get("voicePrompt", ""), msg.get("lang"))
            elif t == "interrupt" and agent:
                # keep the model's memory honest: the caller only heard part of the last reply
                for m in reversed(agent.messages):
                    if m["role"] == "assistant" and m.get("content"):
                        m["content"] = msg.get("utteranceUntilInterrupt", "") + " …(interrupted)"
                        break
            elif t == "error":
                print("ConversationRelay error:", msg.get("description"))
    except WebSocketDisconnect:
        if agent:
            clinic.log_call(agent.call_sid, agent.phone, agent.outcome, agent.transcript(), ended=True)


@app.get("/api/today")
def today():
    with clinic.db() as c:
        appts = [dict(r) for r in c.execute(
            "select a.id, a.start, a.service, a.vet, a.status, p.name pet, p.species, o.name owner, a.owner_phone "
            "from appointments a join pets p on p.id=a.pet_id left join owners o on o.phone=a.owner_phone "
            "order by a.start desc limit 50")]
        calls = [dict(r) for r in c.execute("select call_sid, phone, started, ended, outcome, transcript from calls order by started desc limit 20")]
    return JSONResponse({"appointments": appts, "calls": calls})


@app.get("/", response_class=HTMLResponse)
def dashboard():
    return open(os.path.join(os.path.dirname(__file__), "dashboard.html"), encoding="utf-8").read()
