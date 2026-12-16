"""One phone call = one Agent. Streams LLM text to ConversationRelay and runs clinic tools."""
import asyncio, json, os, re, time, datetime as dt
from openai import AsyncOpenAI
from . import clinic

LLM = AsyncOpenAI(base_url=os.environ.get("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"),
                  api_key=os.environ.get("LLM_API_KEY", "missing"),
                  max_retries=0, timeout=12.0)  # no silent retry with back-off: a refused model hands over to the next one at once
MODEL = os.environ.get("LLM_MODEL", "gemini-2.5-flash")
# Free tiers have per-minute limits: when one model refuses, the call moves on to the next instead of dropping.
HEDGE_S = float(os.environ.get("LLM_HEDGE_S", "2.5"))
MODELS = [MODEL] + [m.strip() for m in os.environ.get("LLM_FALLBACKS", "").split(",") if m.strip() and m.strip() != MODEL]
CLINIC_NAME = os.environ.get("CLINIC_NAME", "Sahabat Pet Clinic")

TOOLS = [
    {"type": "function", "function": {"name": "find_slots", "description": "Free appointment times for a service on a day.",
     "parameters": {"type": "object", "properties": {
         "service": {"type": "string", "enum": list(clinic.SERVICES)},
         "day": {"type": "string", "description": "YYYY-MM-DD, today, tomorrow, besok, lusa or a weekday name"},
         "part_of_day": {"type": "string", "enum": ["morning", "afternoon"]}}, "required": ["service", "day"]}}},
    {"type": "function", "function": {"name": "book", "description": "Book an appointment after the caller confirmed pet, service, day and time.",
     "parameters": {"type": "object", "properties": {
         "owner_name": {"type": "string"}, "pet_name": {"type": "string"}, "species": {"type": "string"},
         "service": {"type": "string", "enum": list(clinic.SERVICES)}, "day": {"type": "string"},
         "time": {"type": "string", "description": "HH:MM"}},
         "required": ["owner_name", "pet_name", "species", "service", "day", "time"]}}},
    {"type": "function", "function": {"name": "reschedule", "description": "Move an existing appointment.",
     "parameters": {"type": "object", "properties": {"appointment_id": {"type": "integer"}, "day": {"type": "string"},
                    "time": {"type": "string"}}, "required": ["appointment_id", "day", "time"]}}},
    {"type": "function", "function": {"name": "cancel", "description": "Cancel an existing appointment after the caller confirmed.",
     "parameters": {"type": "object", "properties": {"appointment_id": {"type": "integer"}}, "required": ["appointment_id"]}}},
    {"type": "function", "function": {"name": "transfer_to_vet", "description": "Emergency or the caller asks for a human: hand the call to the on-call vet.",
     "parameters": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": ["reason"]}}},
    {"type": "function", "function": {"name": "end_call", "description": "Only when the caller clearly says they are finished (\"no, that's all\", \"bye\", \"udah, makasih\"). Never after a plain yes: if they answer yes to 'anything else?', ask what else they need.",
     "parameters": {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]}}},
]


def system_prompt(caller):
    services = "; ".join(f"{k} = {v['id']} ({v['minutes']} menit, Rp{v['price']:,})" for k, v in clinic.SERVICES.items())
    return f"""You are Sari, the phone receptionist of {CLINIC_NAME}, a small veterinary clinic in Indonesia.
Today is {dt.date.today():%A %Y-%m-%d}. Open Monday-Saturday 09:00-12:00 and 13:00-17:00, closed Sunday.
Services: {services}. Vets: {', '.join(clinic.VETS)}.
Caller record (from caller ID): {json.dumps(caller, ensure_ascii=False)}

How you talk (this is a phone call, your words are spoken aloud):
- The greeting asked which language the caller wants. Reply in the language named in the note after each caller turn. Polite, warm, short: 1-2 sentences per turn.
- No lists, no markdown, no emoji. Say times like "jam sembilan pagi" / "nine a.m.", prices in words.
- Never assume the service: if the caller has not named one, ask which (check-up, vaccine, grooming, sterilisation).
- Offer at most 2-3 slot options at a time. Ask one question at a time.
- If the caller record shows a pet with vaccine_overdue true, mention it once politely and offer a vaccination slot.
- Before calling book, cancel or reschedule, repeat the details and get a yes. Quote prices exactly as in the services list or tool results, never guess.
- Never give a diagnosis or medicine dose. For symptoms, offer a check-up.
- If a symptom sounds dangerous (not breathing, seizure, hit by a vehicle, heavy bleeding, poisoning, chocolate, bloated belly) call transfer_to_vet immediately.
- If you don't know something, say so and offer to have staff call back.
- Call the caller by name only if the caller record has it or they say "my name is ..." / "nama saya ...". Speech recognition can mishear words as names.
- Never greet with a time of day (no "selamat pagi/siang/sore/malam", no "good morning"): just "Halo".
- The call ends only when the caller says they are finished. A "yes" to "anything else?" means they have more: ask what it is."""


# Twilio's language tag is unreliable with multi-language transcription, so the caller's own words decide.
ID_WORDS = set(("saya aku mau ingin bisa tidak nggak gak enggak ada apa berapa kapan besok lusa hari ini itu dong ya iya "
                "halo kucing anjing jam pagi siang sore malam dengan untuk dan sudah udah aja makasih terima kasih tolong "
                "mbak mas pak bu ibu bapak namanya nama betul boleh minta mohon kak").split())
EN_WORDS = set(("i i'd i'm my the a an you your can could do does is are want would like please hi hello yes no thanks "
                "thank cat dog book appointment tomorrow morning afternoon how much what when that's sure").split())
# "that's all" closes the call after Sari's reply; a bare "thanks" only when Sari answered with a goodbye.
CLOSING = re.compile(r"\b(itu aja|itu saja|udah cukup|sudah cukup|udah gitu aja|that's all|that is all|nothing else|bye|goodbye)\b")
THANKS = re.compile(r"\b(makasih|terima kasih|thanks|thank you)\b")
GOODBYE = re.compile(r"(sampai jumpa|goodbye|bye\b|have a (nice|good|great) day|semoga|sama-sama|terima kasih kembali|you're welcome)")
# A booking, cancel or move happens only right after the caller said yes to the details read back to them.
YES = re.compile(r"\b(iya|ya|yes|yep|yeah|betul|benar|bener|boleh|oke|ok|okay|sure|correct|right|silakan|jadi|setuju|confirm)\b")
# "no, not right", "nggak jadi", "jangan dulu": any negation in the answer means no booking, even next to a yes.
# A false refusal only makes Sari ask again; a false yes books the wrong slot.
NO = re.compile(r"\b(no|not|nope|don'?t|cancel|wait|nggak|ngga|enggak|gak|ga|tidak|tak|bukan|jangan|batal|belum|tunggu)\b")
GREETING_ID = "Kalau mau pakai bahasa Indonesia, bilang saja: Indonesia."


def detect_lang(text, current):
    """An explicit choice always wins; otherwise only a clear sentence moves the call to the other language,
    so a short "yes" or "ok" never flips it."""
    t = text.lower()
    if re.search(r"\b(bahasa|indonesian|indonesia|indo)\b", t): return "id-ID"
    if re.search(r"\b(english|inggris)\b", t): return "en-US"
    words = re.findall(r"[a-z']+", t)
    id_hits, en_hits = sum(w in ID_WORDS for w in words), sum(w in EN_WORDS for w in words)
    if len(words) >= 3 and id_hits >= en_hits + 2: return "id-ID"
    if len(words) >= 3 and en_hits >= id_hits + 2: return "en-US"
    return current


FILLER = {"en-US": {"find_slots": "Let me check the schedule.", "other": "One moment."},
          "id-ID": {"find_slots": "Sebentar, saya cek jadwalnya dulu ya.", "other": "Sebentar ya."}}


def tool_note(name, r):
    """A short, human line for the front desk about what a tool call returned."""
    if r.get("error"): return str(r["error"])[:90]
    if name == "find_slots":
        slots = r.get("slots", []); n = len(slots) + int(r.get("more") or 0)
        first = slots[0].get("time") if slots and isinstance(slots[0], dict) else (slots[0] if slots else "")
        return f"{n} free slot{'s' if n != 1 else ''}" + (f", first {first}" if first else "")
    if name in ("book", "reschedule") and r.get("ok"): return f"appointment #{r.get('appointment_id')}"
    if name == "cancel" and r.get("ok"): return "cancelled"
    if r.get("ok") is False: return str(r.get("reason") or "not done")[:90]
    return ""


class Agent:
    def __init__(self, call_sid, phone, send):
        self.call_sid, self.phone, self.send = call_sid, phone, send
        self.caller = clinic.lookup_caller(phone)
        self.messages = [{"role": "system", "content": system_prompt(self.caller)}]
        self.lang = "en-US"
        self.outcome = None
        self.task = self.prev = None
        self.snap, self.pending, self.heard_at, self.committed = None, "", 0.0, False
        self.t0, self.events, self.turn_ms = time.monotonic(), [], None
        clinic.log_call(call_sid, phone)

    def ev(self, what, **kw):
        """One line of the live timeline on the front-desk page (seconds since the call started)."""
        self.events.append({"k": what, "t": round(time.monotonic() - self.t0, 1), **kw})

    def save(self, ended=False):
        clinic.log_call(self.call_sid, self.phone, self.outcome, self.transcript(), ended=ended, events=self.events)

    def hear(self, text):
        """Speech recognition can cut one sentence into several prompts ("Udah?" / "Itu aja." / "Makasih.").
        A prompt that arrives while the last one is still being answered joins it, and the answer starts again,
        unless that answer already changed something (a booking) or the caller paused for a while."""
        now = time.monotonic()
        self.ev("caller", text=text)
        running = self.task is not None and not self.task.done()
        if running and not self.committed and now - self.heard_at < 4:
            self.task.cancel()
            if self.snap is not None: del self.messages[self.snap:]
            self.pending = f"{self.pending} {text}".strip()
        else:
            self.pending, self.prev = text, (self.task if running else None)
        self.heard_at, self.snap = now, None
        self.task = asyncio.create_task(self._turn(self.prev, self.pending))

    async def _turn(self, prev, text):
        if prev is not None:
            try: await prev
            except BaseException: pass
        await asyncio.sleep(0.3)  # a short wait catches most split sentences before any word is spoken
        self.snap, self.committed = len(self.messages), False
        try:
            await self.on_prompt(text)
        finally:
            if not getattr(self, "ended", False): self.save()

    async def greet(self, english_greeting):
        """The English welcome is spoken by ConversationRelay; the Indonesian offer follows in the Indonesian voice."""
        self.lang = "id-ID"
        await self.say(GREETING_ID)
        self.lang = "en-US"
        self.messages.append({"role": "assistant", "content": f"{english_greeting} {GREETING_ID}"})
        self.ev("sari", text=f"{english_greeting} {GREETING_ID}")
        self.save()

    async def say(self, text, last=True):
        text = re.sub(r"([.!?])[.!?…]+", lambda m: m.group(1), text)  # models sometimes trail "?....."
        self._spoken_tail = text if text.strip() else getattr(self, "_spoken_tail", "")
        if getattr(self, "_t0", None) and text.strip():
            # From the moment the caller's words reached us to the moment Sari's first words leave for the voice.
            self.turn_ms = int((time.monotonic() - self.heard_at) * 1000)
            print(f"first words after {self.turn_ms} ms"); self._t0 = None
        await self.send({"type": "text", "token": text, "last": last, "lang": self.lang})

    def _confirmed(self):
        """True when Sari's last words were a question and the caller's answer is a yes."""
        users = [m for m in self.messages if m["role"] == "user"]
        asked = [m for m in self.messages[:self.messages.index(users[-1])] if m["role"] == "assistant" and m.get("content")] if users else []
        if not users or not asked: return False
        answer = users[-1]["content"].split("\n\n(caller is speaking")[0].lower()
        return "?" in asked[-1]["content"] and bool(YES.search(answer)) and not NO.search(answer)

    def _run_tool(self, name, args):
        if name == "find_slots": return clinic.find_slots(**args)
        if name in ("book", "reschedule", "cancel") and not self._confirmed():
            return {"ok": False, "error": "Not done yet: read the details back to the caller (pet, service, day, time, price) and ask them to confirm. Call this again only after they say yes."}
        if name == "book":
            r = clinic.book(self.phone, **args)
            if r.get("ok"): self.outcome, self.committed = f"booked #{r['appointment_id']}", True
            return r
        if name == "reschedule":
            r = clinic.reschedule(self.phone, **args)
            if r.get("ok"): self.outcome, self.committed = f"rescheduled to #{r['appointment_id']}", True
            return r
        if name == "cancel":
            r = clinic.cancel(self.phone, **args)
            if r.get("ok"): self.outcome, self.committed = f"cancelled #{args['appointment_id']}", True
            return r
        return {"error": "unknown tool"}

    async def open_stream(self):
        """Ask the first model; if it has not answered within HEDGE_S, ask the next one too and take whichever answers
        first. A model that refuses (rate limit, outage) hands over to the next at once."""
        async def one(model):
            return await LLM.chat.completions.create(model=model, messages=self.messages, tools=TOOLS, stream=True, temperature=0.4)
        order, pending = list(MODELS), {}
        def start():
            m = order.pop(0); pending[asyncio.ensure_future(one(m))] = m
        start()
        while pending:
            done, _ = await asyncio.wait(pending, timeout=HEDGE_S if order else None, return_when=asyncio.FIRST_COMPLETED)
            if not done:
                start(); continue
            for t in done:
                m = pending.pop(t)
                if t.exception() is None:
                    for o in pending: o.cancel()
                    for o in done - {t}:
                        if not o.exception(): asyncio.ensure_future(o.result().close())
                    return t.result()
                print(f"LLM {m} failed: {str(t.exception())[:120]}")
                if order: start()
        return None

    async def on_prompt(self, text, lang=None):
        self._t0, self.turn_ms = time.monotonic(), None
        guess = detect_lang(text, self.lang)
        if guess != self.lang:
            self.lang = guess
            self.ev("lang", to=guess)
            # Move speech recognition and the voice to the caller's language (configured in <Language> elements).
            await self.send({"type": "language", "ttsLanguage": guess, "transcriptionLanguage": guess})
        # Safety net first: emergencies are transferred even if the model would not.
        tri = clinic.triage(text)
        if tri["urgency"] == "emergency":
            self.ev("rule", matched=tri["matched"])
            self.messages.append({"role": "user", "content": text})
            return await self.transfer("emergency: " + text)
        lang_name = "English" if self.lang == "en-US" else "Indonesian"
        self.messages.append({"role": "user", "content": f"{text}\n\n(caller is speaking {lang_name}; answer in {lang_name})"})
        filled = False
        for _ in range(4):                       # tool rounds
            buf, said, calls = "", "", {}
            stream = await self.open_stream()
            if stream is None:
                await self.say("Sorry, I'm having trouble hearing the system right now. Could you say that again?" if self.lang == "en-US"
                               else "Maaf, sistem kami sedang lambat. Boleh diulangi sebentar lagi?")
                return
            try:
                async for chunk in stream:
                    d = chunk.choices[0].delta if chunk.choices else None
                    if not d: continue
                    if d.content:
                        buf += d.content
                        # speak sentence by sentence so the caller hears the first words quickly
                        while (m := re.search(r"[.!?]\s", buf)):
                            part, buf = buf[:m.end()], buf[m.end():]
                            said += part
                            await self.say(part, last=False)
                    for tc in d.tool_calls or []:
                        # Gemini sends index=None and one whole call per chunk; OpenAI sends an index and streams the arguments.
                        key = tc.index if tc.index is not None else (tc.id or len(calls))
                        c = calls.setdefault(key, {"id": "", "name": "", "args": "", "extra": None})
                        c["id"] = tc.id or c["id"]
                        if tc.function and tc.function.name: c["name"] = tc.function.name
                        if tc.function and tc.function.arguments: c["args"] += tc.function.arguments
                        # Gemini 3 rejects the next turn unless each call's thought signature is sent back with it.
                        extra = (getattr(tc, "model_extra", None) or {}).get("extra_content")
                        if extra: c["extra"] = extra
            except Exception as e:
                # The model failed halfway through a reply: say so instead of going silent.
                print("model stream failed:", type(e).__name__, str(e)[:160])
                if said: self.messages.append({"role": "assistant", "content": said})
                await self.say("Sorry, I lost my train of thought for a second. Could you say that again?" if self.lang == "en-US"
                               else "Maaf, tadi sempat terputus sebentar. Boleh diulangi?")
                return
            names = {c["name"] for c in calls.values()}
            if calls and not filled and not (said + buf).strip() and names & {"find_slots", "book", "reschedule", "cancel"}:
                # The second model round after a tool can take seconds on a slow day: say so instead of leaving silence.
                said, filled = FILLER[self.lang]["find_slots" if "find_slots" in names else "other"], True
                await self.say(said, last=True)
            if buf.strip():
                said += buf
                await self.say(buf, last=not calls)
            elif said and not calls:
                await self.say("", last=True)
            if said.strip(): self.ev("sari", text=said.strip(), ms=self.turn_ms)
            msg = {"role": "assistant", "content": said or None}
            if calls:
                msg["tool_calls"] = [{"id": c["id"] or f"call_{i}", "type": "function",
                                      "function": {"name": c["name"], "arguments": c["args"] or "{}"},
                                      **({"extra_content": c["extra"]} if c["extra"] else {})} for i, c in calls.items()]
            self.messages.append(msg)
            if not calls:
                # The model sometimes says goodbye without hanging up; close the call for it.
                t = text.lower()
                if CLOSING.search(t) or (THANKS.search(t) and GOODBYE.search(said.lower())):
                    await self.end("done")
                return
            for i, c in calls.items():
                try:
                    args = json.loads(c["args"] or "{}")
                except ValueError:
                    args = {}
                if c["name"] == "transfer_to_vet":
                    return await self.transfer(args.get("reason", ""))
                if c["name"] == "end_call":
                    self.outcome = self.outcome or args.get("summary")
                    if not said.strip():
                        await self.say("Sama-sama, terima kasih sudah menghubungi kami. Sampai jumpa!" if self.lang == "id-ID"
                                       else "You're welcome, thanks for calling. Goodbye!")
                    return await self.end("done")
                try:
                    result = self._run_tool(c["name"], args)
                except Exception as e:
                    result = {"error": str(e)}
                self.ev("tool", name=c["name"], args=args, ok=bool(result.get("ok", "error" not in result)), note=tool_note(c["name"], result))
                self.messages.append({"role": "tool", "tool_call_id": c["id"] or f"call_{i}",
                                      "content": json.dumps(result, ensure_ascii=False)})

    async def transfer(self, reason):
        self.outcome = "transferred: " + reason[:120]
        self.ev("transfer", reason=reason[:160])
        await self.say("Baik, ini perlu ditangani dokter sekarang. Saya sambungkan ke dokter jaga, mohon tunggu sebentar ya."
                       if self.lang == "id-ID" else "Okay, this needs a vet right now. I'm connecting you to our on-call vet, please hold.")
        await self.end("transfer", reason)

    def interrupted(self, heard):
        """The caller talked over Sari: stop the reply still being written, and remember only what they heard."""
        if self.task is not None and not self.task.done() and not self.committed:
            self.task.cancel()
        note = (heard or "").strip() + " …(interrupted)"
        self.ev("interrupt", heard=(heard or "").strip())
        last = self.messages[-1] if self.messages else None
        if last and last["role"] == "user":
            # The reply in progress was never stored: store the part the caller heard.
            self.messages.append({"role": "assistant", "content": note})
            return
        for m in reversed(self.messages):
            if m["role"] == "assistant" and m.get("content"):
                m["content"] = note
                break

    async def time_limit(self, seconds):
        """A demo call ends politely after a few minutes, so one caller cannot spend the whole trial credit."""
        await asyncio.sleep(seconds)
        if getattr(self, "ended", False): return
        await self.say("Maaf, panggilan demo ini dibatasi beberapa menit. Terima kasih sudah menelepon, sampai jumpa."
                       if self.lang == "id-ID" else "Sorry, demo calls are limited to a few minutes. Thanks for calling, goodbye.")
        await self.end("hangup", "time limit")

    async def end(self, kind, reason=""):
        self.committed = self.ended = True
        # "end" hangs up at once, so let the last sentence finish playing first (about 14 characters a second).
        last = next((m.get("content") or "" for m in reversed(self.messages) if m["role"] == "assistant"), "")
        await asyncio.sleep(min(8, 1.5 + len(getattr(self, "_spoken_tail", "") or last) / 14))
        self.ev("end", kind=kind)
        self.save(ended=True)
        await self.send({"type": "end", "handoffData": json.dumps({"reasonCode": kind, "reason": reason, "lang": self.lang})})

    def transcript(self):
        # The language hint added to each caller turn is for the model, not for the staff reading the log.
        return [{"role": m["role"], "text": m.get("content").split("\n\n(caller is speaking")[0]}
                for m in self.messages[1:] if m["role"] in ("user", "assistant") and m.get("content")]
