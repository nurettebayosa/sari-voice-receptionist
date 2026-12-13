# Sari: a phone receptionist for small vet clinics

Most small vet clinics in Indonesia run on one front-desk phone. When the receptionist is busy, calls ring out, bookings get lost, and an owner with a sick pet waits on hold.

Sari answers that phone. Callers talk normally, in Indonesian or English, and Sari:

- books, moves and cancels appointments against the clinic's real schedule (two vets, opening hours, service lengths)
- recognises returning callers by caller ID, knows their pets, and reminds them when a vaccine is overdue
- quotes prices and times from clinic data, never from guesswork
- sends emergencies (seizure, hit by a vehicle, poisoning, heavy bleeding…) straight to the on-call vet, using a rule-based check that runs before the model so it cannot be talked out of it
- logs every call with outcome and transcript on a staff dashboard

## How it works

```
caller ──► Twilio number ──► POST /twiml ──► <Connect><ConversationRelay>
                                                   │  (Deepgram STT, Google Chirp 3 HD voice, en-US + id-ID)
                                                   ▼
                                       wss://…/ws  (FastAPI)
                                       Agent: LLM with tools ──► SQLite clinic schedule
                                       emergency? ──► end + handoff ──► POST /handoff ──► <Dial> on-call vet
```

- `app/main.py`: TwiML webhook, ConversationRelay WebSocket, handoff action, dashboard API
- `app/agent.py`: one Agent per call; streams the reply sentence by sentence so the caller hears the first words quickly; handles interruptions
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

## Host it (free)

`render.yaml` describes one free Render web service: connect the repo, enter the secrets in the dashboard, and the server uses Render's own hostname for the TwiML and WebSocket URLs. Free services sleep after 15 minutes idle, so `.github/workflows/keep-alive.yml` pings `/health` (no model call) every 10 minutes; change its URL to your own service. Set `TZ` to the clinic's time zone. The demo clinic is seeded on start.

## License

MIT
