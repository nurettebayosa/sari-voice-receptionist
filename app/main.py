"""FastAPI server: TwiML webhook, ConversationRelay WebSocket, handoff action and a staff dashboard."""
import asyncio, datetime as dt, json, os, html, time, hmac, hashlib, base64, secrets
from urllib.parse import urlencode
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response, HTMLResponse, JSONResponse
from . import clinic
from .agent import Agent, CLINIC_NAME

# e.g. abc.trycloudflare.com; on Render the service's own hostname is used when PUBLIC_HOST is not set
PUBLIC_HOST = os.environ.get("PUBLIC_HOST") or os.environ.get("RENDER_EXTERNAL_HOSTNAME") or "localhost:8000"
ON_CALL_VET = os.environ.get("ON_CALL_VET_NUMBER", "")
# Browser calls (Twilio Voice SDK) need no phone number: the page gets a short-lived token for the TwiML App.
ACCOUNT_SID = os.environ.get("TWILIO_ACCOUNT_SID", "")
API_KEY = os.environ.get("TWILIO_API_KEY", "")
API_SECRET = os.environ.get("TWILIO_API_SECRET", "")
TWIML_APP_SID = os.environ.get("TWIML_APP_SID", "")
CALL_PAGE_KEY = os.environ.get("CALL_PAGE_KEY", "")   # optional: /call?key=... so a public tunnel can't spend the minutes
# One voice for both languages, so Sari sounds like the same person when the caller switches.
TTS_PROVIDER = os.environ.get("TTS_PROVIDER", "Google")
VOICE_EN = os.environ.get("VOICE_EN", "en-US-Chirp3-HD-Aoede")
VOICE_ID = os.environ.get("VOICE_ID", "id-ID-Chirp3-HD-Aoede")
# Speech recognition per language, "Provider:model".
STT_EN = os.environ.get("STT_EN", "Deepgram:nova-3-general").split(":")
STT_ID = os.environ.get("STT_ID", "Deepgram:nova-3-general").split(":")  # Twilio's own default for id-ID; nova-2 heard nothing after the switch (17 Dec)
DEMO_CALLERS = {"budi": "+6281234567890"}               # a saved client from the demo data, to show caller recognition
# Optional: the WebSocket accepts only calls that came through /twiml (an HMAC of the CallSid in the URL).
WS_SECRET = os.environ.get("WS_SECRET", "")
# Caps that protect the trial credit and the model's free tier.
MAX_CALLS_PER_DAY = int(os.environ.get("MAX_CALLS_PER_DAY", "40"))
MAX_CALL_SECONDS = int(os.environ.get("MAX_CALL_SECONDS", "360"))


def ws_sig(call_sid):
    return hmac.new(WS_SECRET.encode(), (call_sid or "").encode(), hashlib.sha256).hexdigest()[:32]


def mask(phone):
    """The public dashboard shows only the last three digits of a number."""
    if (phone or "").startswith("client:"):
        return "browser"
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    return ("•••• " + digits[-3:]) if len(digits) > 3 else ("browser" if phone else "")
app = FastAPI(title="Sari – voice receptionist")
clinic.init()


def twiml(body):
    return Response('<?xml version="1.0" encoding="UTF-8"?><Response>' + body + "</Response>", media_type="text/xml")


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def access_token(identity, ttl=600):
    """Twilio Access Token (a JWT signed with the API key secret) with an outgoing Voice grant."""
    now = int(time.time())
    head = {"typ": "JWT", "alg": "HS256", "cty": "twilio-fpa;v=1"}
    body = {"jti": f"{API_KEY}-{now}", "iss": API_KEY, "sub": ACCOUNT_SID, "iat": now, "nbf": now, "exp": now + ttl,
            "grants": {"identity": identity, "voice": {"outgoing": {"application_sid": TWIML_APP_SID}}}}
    signing = _b64(json.dumps(head, separators=(",", ":")).encode()) + "." + _b64(json.dumps(body, separators=(",", ":")).encode())
    return signing + "." + _b64(hmac.new(API_SECRET.encode(), signing.encode(), hashlib.sha256).digest())


@app.get("/token")
def token(key: str = ""):
    if not (ACCOUNT_SID and API_KEY and API_SECRET and TWIML_APP_SID):
        return JSONResponse({"error": "Browser calls are not set up on this server"}, status_code=503)
    if CALL_PAGE_KEY and not hmac.compare_digest(key, CALL_PAGE_KEY):
        return JSONResponse({"error": "Wrong key"}, status_code=403)
    return JSONResponse({"token": access_token("web-" + secrets.token_hex(4))})


@app.get("/call", response_class=HTMLResponse)
def call_page():
    return open(os.path.join(os.path.dirname(__file__), "call.html"), encoding="utf-8").read()


GREETING = f"Hi, thanks for calling {CLINIC_NAME}, this is Sari. Would you like to talk in English or in Indonesian?"


@app.post("/twiml")
async def incoming(request: Request):
    greet = GREETING
    form = await request.form()
    caller = DEMO_CALLERS.get(form.get("As", ""), "")
    ws_url = f"wss://{PUBLIC_HOST}/ws" + (f"?sig={ws_sig(form.get('CallSid', ''))}" if WS_SECRET else "")
    param = f'<Parameter name="caller" value="{html.escape(caller)}"/>' if caller else ""
    return twiml(
        f'<Connect action="https://{PUBLIC_HOST}/handoff">'
        f'<ConversationRelay url="{html.escape(ws_url)}" welcomeGreeting="{html.escape(greet)}" '
        f'language="en-US" interruptible="any" ignoreBackchannel="true" '
        f'ttsProvider="{TTS_PROVIDER}" voice="{VOICE_EN}" '
        f'hints="vaccine,grooming,neuter,spay,Indonesian,bahasa Indonesia">'
        # Multi-language transcription has no Indonesian, so each language gets its own recognizer;
        # the agent switches when the caller picks Indonesian.
        f'<Language code="en-US" ttsProvider="{TTS_PROVIDER}" voice="{VOICE_EN}" transcriptionProvider="{STT_EN[0]}" speechModel="{STT_EN[1]}"/>'
        f'<Language code="id-ID" ttsProvider="{TTS_PROVIDER}" voice="{VOICE_ID}" transcriptionProvider="{STT_ID[0]}" speechModel="{STT_ID[1]}"/>{param}'
        f"</ConversationRelay></Connect>")


@app.post("/handoff")
async def handoff(request: Request):
    form = await request.form()
    data = json.loads(form.get("HandoffData") or "{}")
    if data.get("reasonCode") != "transfer":
        return twiml("<Hangup/>")
    lang = "id-ID" if data.get("lang") == "id-ID" else "en-US"
    reason = (data.get("reason") or "").removeprefix("emergency: ")[:200]
    if ON_CALL_VET:
        # The vet hears what the caller said before the caller is put through.
        whisper = f"https://{PUBLIC_HOST}/whisper?" + urlencode({"r": reason, "l": lang})
        return twiml(f'<Dial><Number url="{html.escape(whisper)}">{html.escape(ON_CALL_VET)}</Number></Dial>')
    # No on-call number on this demo line: say so plainly instead of hanging up in silence.
    line = (f"Ini nomor demo, jadi tidak ada dokter jaga yang tersambung. Di klinik sungguhan, dokter jaga sekarang menerima panggilan ini dan lebih dulu mendengar: {reason}. Kalau ini darurat sungguhan, segera bawa hewan Anda ke klinik hewan terdekat."
            if lang == "id-ID" else
            f"This is a demo line, so no on-call vet is connected. At a real clinic, the on-call vet would take this call now, after first hearing: {reason}. If this is a real emergency, please take your pet to the nearest vet straight away.")
    return twiml(f'<Say language="{lang}" voice="{html.escape(say_voice(lang))}">{html.escape(line)}</Say><Hangup/>')


def say_voice(lang):
    voice = VOICE_ID if lang == "id-ID" else VOICE_EN
    return f"Google.{voice}" if TTS_PROVIDER == "Google" else voice


@app.api_route("/whisper", methods=["GET", "POST"])
async def whisper(r: str = "", l: str = "en-US"):
    lang = "id-ID" if l == "id-ID" else "en-US"
    line = (f"Darurat dari Sari. Penelepon mengatakan: {r[:200]}. Menyambungkan sekarang."
            if lang == "id-ID" else f"Emergency from Sari. The caller said: {r[:200]}. Connecting you now.")
    return twiml(f'<Say language="{lang}" voice="{html.escape(say_voice(lang))}">{html.escape(line)}</Say>')


@app.websocket("/ws")
async def ws(socket: WebSocket):
    await socket.accept()
    agent = None
    debug = os.environ.get("DEBUG_WS")
    async def send(m):
        if debug: print("->", json.dumps(m, ensure_ascii=False)[:160])
        await socket.send_text(json.dumps(m))
    try:
        while True:
            msg = json.loads(await socket.receive_text())
            t = msg.get("type")
            if debug and t != "setup": print("<-", json.dumps(msg, ensure_ascii=False)[:200])
            if t == "setup":
                if WS_SECRET and not hmac.compare_digest(socket.query_params.get("sig", ""), ws_sig(msg.get("callSid", ""))):
                    await socket.close(code=1008)
                    return
                caller = (msg.get("customParameters") or {}).get("caller") or msg.get("from", "")
                if clinic.calls_today() >= MAX_CALLS_PER_DAY:
                    await send({"type": "text", "token": "Sorry, this demo line has taken all its calls for today. Please try again tomorrow.", "last": True})
                    await send({"type": "end", "handoffData": json.dumps({"reasonCode": "daily-cap"})})
                    continue
                agent = Agent(msg.get("callSid", "sim"), caller, send)
                await agent.greet(GREETING)
                limit = asyncio.create_task(agent.time_limit(MAX_CALL_SECONDS))
            elif t == "prompt" and agent and msg.get("last", True):
                agent.hear(msg.get("voicePrompt", ""))
            elif t == "interrupt" and agent:
                # keep the model's memory honest: the caller only heard part of the reply
                agent.interrupted(msg.get("utteranceUntilInterrupt", ""))
            elif t == "error":
                print("ConversationRelay error:", msg.get("description"))
    except WebSocketDisconnect:
        if 'limit' in locals(): limit.cancel()
        if agent:
            if agent.task and not agent.task.done(): agent.task.cancel()
            if not getattr(agent, "ended", False): agent.ev("end", kind="caller hung up")
            agent.save(ended=True)


@app.get("/health")
def health():
    """Cheap check for the host and the keep-alive ping: no model call, no database write."""
    return {"ok": True}


@app.get("/api/today")
def today():
    with clinic.db() as c:
        appts = [dict(r) for r in c.execute(
            "select a.id, a.start, a.service, a.vet, a.status, p.name pet, p.species, o.name owner, a.owner_phone "
            "from appointments a join pets p on p.id=a.pet_id left join owners o on o.phone=a.owner_phone "
            "order by a.start desc limit 50")]
        calls = [dict(r) for r in c.execute("select call_sid, phone, started, ended, outcome, transcript, events from calls order by started desc limit 20")]
    for a in appts: a["owner_phone"] = mask(a["owner_phone"])
    for k in calls:
        k["phone"] = mask(k["phone"])
        k.pop("call_sid", None)  # Twilio's id is not for the public page
    return JSONResponse({"appointments": appts, "calls": calls, "now": dt.datetime.now().isoformat(timespec="seconds"),
                         "clinic": CLINIC_NAME, "vets": clinic.VETS, "hours": clinic.OPEN_HOURS})


@app.get("/", response_class=HTMLResponse)
def dashboard():
    return open(os.path.join(os.path.dirname(__file__), "dashboard.html"), encoding="utf-8").read()
