# Sari: a phone receptionist for small vet clinics

Most small vet clinics in Indonesia run on one front-desk phone. When the receptionist is busy, calls ring out, bookings get lost, and an owner with a sick pet waits on hold.

Sari answers that phone. Callers talk normally, in Indonesian or English, and Sari:

- books, moves and cancels appointments against the clinic's real schedule (two vets, opening hours, service lengths)
- recognises returning callers by caller ID, knows their pets, and reminds them when a vaccine is overdue
- quotes prices and times from clinic data, never from guesswork
- sends emergencies (seizure, hit by a vehicle, poisoning, heavy bleeding…) straight to the on-call vet, using a rule-based check that runs before the model so it cannot be talked out of it
- shows every call on the clinic's front desk as it happens: what the caller said, which tool Sari used and what it returned, her reply with its first-words time, interruptions and the emergency rule that fired

Live demo: call Sari from your browser at `/call` (the demo key is in the Devpost testing instructions) and watch the call on the front desk at https://sari-voice-receptionist.onrender.com/

## How it works

![How a call reaches Sari](docs/architecture.svg)

```
caller ──► Twilio number ──► POST /twiml ──► <Connect><ConversationRelay>
                                                   │  (Deepgram nova-3 STT, Google Chirp 3 HD voice, en-US + id-ID)
                                                   ▼
                                       wss://…/ws  (FastAPI)
                                       Agent: LLM with tools ──► SQLite clinic schedule
                                       emergency? ──► end + handoff ──► POST /handoff ──► <Dial> on-call vet
```

- `app/main.py`: TwiML webhook, ConversationRelay WebSocket, handoff action, dashboard API
- `app/agent.py`: one Agent per call; streams the reply sentence by sentence so the caller hears the first words quickly; handles interruptions; says “let me check the schedule” while a lookup runs; if the first Gemini model has not answered in 2.5 s (`LLM_HEDGE_S`), asks the next one in `LLM_FALLBACKS` too and takes the first answer
- `app/clinic.py`: schedule, slot search, booking rules, triage rules

## Run it

```bash
pip install -r requirements.txt
cp .env.example .env   # fill in your LLM key and public host
uvicorn app.main:app --port 8000
cloudflared tunnel --url http://localhost:8000   # or ngrok
```

Point your Twilio number's voice webhook to `https://<PUBLIC_HOST>/twiml` (HTTP POST) and call it.

No phone number yet? Open `https://<PUBLIC_HOST>/call` to call Sari from the browser with the Twilio Voice SDK. Or `python sim.py` lets you type to Sari over the same WebSocket protocol Twilio uses, and `python test_flow.py` runs scripted calls (booking, emergency, English).

Offline checks, no phone and no model: `python test_triage.py` (65 phrasings, emergencies and look-alikes), `python test_tools.py` (the yes-gate, real slots only, safe reschedule) `python test_server.py` (masked numbers on the dashboard, the signed WebSocket, the daily cap, the emergency handoff) and `python test_agent.py` (a model failure mid-reply is apologised for; an interruption stops the reply and keeps only what the caller heard; the front desk timeline; no silence during a lookup; a slow or refused model is replaced at once).

## Safety and cost guards

- Emergency words are matched by plain rules before the model sees the turn, so a red flag never waits on a model. "Not bleeding" or "nggak ada darah" is not a red flag.
- Sari books, cancels or moves only right after the caller says yes to the details read back to them; any "no", "nggak jadi" or "jangan" in that answer stops it.
- The dashboard shows only the last three digits of a caller's number.
- `WS_SECRET` (optional) makes the WebSocket accept only calls that came through `/twiml`. `MAX_CALLS_PER_DAY` (40) and `MAX_CALL_SECONDS` (360) end extra calls politely.

## Host it (free)

`render.yaml` describes one free Render web service: connect the repo, enter the secrets in the dashboard, and the server uses Render's own hostname for the TwiML and WebSocket URLs. Free services sleep after 15 minutes idle, so `.github/workflows/keep-alive.yml` pings `/health` (no model call) every 10 minutes; change its URL to your own service. Set `TZ` to the clinic's time zone. The demo clinic is seeded on start.

## License

MIT
