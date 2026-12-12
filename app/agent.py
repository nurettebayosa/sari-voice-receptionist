"""One phone call = one Agent. Streams LLM text to ConversationRelay and runs clinic tools."""
import json, os, re, datetime as dt
from openai import AsyncOpenAI
from . import clinic

LLM = AsyncOpenAI(base_url=os.environ.get("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"),
                  api_key=os.environ.get("LLM_API_KEY", "missing"))
MODEL = os.environ.get("LLM_MODEL", "gemini-2.5-flash")
# Free tiers have per-minute limits: when one model refuses, the call moves on to the next instead of dropping.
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
- Offer at most 2-3 slot options at a time. Ask one question at a time.
- If the caller record shows a pet with vaccine_overdue true, mention it once politely and offer a vaccination slot.
- Before calling book, cancel or reschedule, repeat the details and get a yes. Quote prices exactly as in the services list or tool results, never guess.
- Never give a diagnosis or medicine dose. For symptoms, offer a check-up.
- If a symptom sounds dangerous (not breathing, seizure, hit by a vehicle, heavy bleeding, poisoning, chocolate, bloated belly) call transfer_to_vet immediately.
- If you don't know something, say so and offer to have staff call back.
- Call the caller by name only if the caller record has it or they say "my name is ..." / "nama saya ...". Speech recognition can mishear words as names.
- The call ends only when the caller says they are finished. A "yes" to "anything else?" means they have more: ask what it is."""


# Twilio's language tag is unreliable with multi-language transcription, so the caller's own words decide.
ID_WORDS = set(("saya aku mau ingin bisa tidak nggak gak enggak ada apa berapa kapan besok lusa hari ini itu dong ya iya "
                "halo kucing anjing jam pagi siang sore malam dengan untuk dan sudah udah aja makasih terima kasih tolong "
                "mbak mas pak bu ibu bapak namanya nama betul boleh minta mohon kak").split())
EN_WORDS = set(("i i'd i'm my the a an you your can could do does is are want would like please hi hello yes no thanks "
                "thank cat dog book appointment tomorrow morning afternoon how much what when that's sure").split())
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


class Agent:
    def __init__(self, call_sid, phone, send):
        self.call_sid, self.phone, self.send = call_sid, phone, send
        self.caller = clinic.lookup_caller(phone)
        self.messages = [{"role": "system", "content": system_prompt(self.caller)}]
        self.lang = "en-US"
        self.outcome = None
        clinic.log_call(call_sid, phone)

    async def greet(self, english_greeting):
        """The English welcome is spoken by ConversationRelay; the Indonesian offer follows in the Indonesian voice."""
        self.lang = "id-ID"
        await self.say(GREETING_ID)
        self.lang = "en-US"
        self.messages.append({"role": "assistant", "content": f"{english_greeting} {GREETING_ID}"})

    async def say(self, text, last=True):
        text = re.sub(r"([.!?])[.!?…]+", lambda m: m.group(1), text)  # models sometimes trail "?....."
        await self.send({"type": "text", "token": text, "last": last, "lang": self.lang})

    def _run_tool(self, name, args):
        if name == "find_slots": return clinic.find_slots(**args)
        if name == "book":
            r = clinic.book(self.phone, **args)
            if r.get("ok"): self.outcome = f"booked #{r['appointment_id']}"
            return r
        if name == "reschedule":
            r = clinic.reschedule(self.phone, **args)
            if r.get("ok"): self.outcome = f"rescheduled to #{r['appointment_id']}"
            return r
        if name == "cancel":
            r = clinic.cancel(self.phone, **args)
            if r.get("ok"): self.outcome = f"cancelled #{args['appointment_id']}"
            return r
        return {"error": "unknown tool"}

    async def open_stream(self):
        for model in MODELS:
            try:
                return await LLM.chat.completions.create(model=model, messages=self.messages, tools=TOOLS, stream=True, temperature=0.4)
            except Exception as e:  # rate limit or provider down: try the next model
                print(f"LLM {model} failed: {str(e)[:120]}")
        return None

    async def on_prompt(self, text, lang=None):
        guess = detect_lang(text, self.lang)
        if guess != self.lang:
            self.lang = guess
            # Move speech recognition and the voice to the caller's language (configured in <Language> elements).
            await self.send({"type": "language", "ttsLanguage": guess, "transcriptionLanguage": guess})
        # Safety net first: emergencies are transferred even if the model would not.
        if clinic.triage(text)["urgency"] == "emergency":
            self.messages.append({"role": "user", "content": text})
            return await self.transfer("emergency: " + text)
        lang_name = "English" if self.lang == "en-US" else "Indonesian"
        self.messages.append({"role": "user", "content": f"{text}\n\n(caller is speaking {lang_name}; answer in {lang_name})"})
        for _ in range(4):                       # tool rounds
            buf, said, calls = "", "", {}
            stream = await self.open_stream()
            if stream is None:
                await self.say("Sorry, I'm having trouble hearing the system right now. Could you say that again?" if self.lang == "en-US"
                               else "Maaf, sistem kami sedang lambat. Boleh diulangi sebentar lagi?")
                return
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
                    c = calls.setdefault(tc.index, {"id": "", "name": "", "args": ""})
                    c["id"] = tc.id or c["id"]
                    if tc.function and tc.function.name: c["name"] = tc.function.name
                    if tc.function and tc.function.arguments: c["args"] += tc.function.arguments
            if buf.strip():
                said += buf
                await self.say(buf, last=not calls)
            elif said and not calls:
                await self.say("", last=True)
            msg = {"role": "assistant", "content": said or None}
            if calls:
                msg["tool_calls"] = [{"id": c["id"] or f"call_{i}", "type": "function",
                                      "function": {"name": c["name"], "arguments": c["args"] or "{}"}} for i, c in calls.items()]
            self.messages.append(msg)
            if not calls:
                return
            for i, c in calls.items():
                args = json.loads(c["args"] or "{}")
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
                self.messages.append({"role": "tool", "tool_call_id": c["id"] or f"call_{i}",
                                      "content": json.dumps(result, ensure_ascii=False)})

    async def transfer(self, reason):
        self.outcome = "transferred: " + reason[:120]
        await self.say("Baik, ini perlu ditangani dokter sekarang. Saya sambungkan ke dokter jaga, mohon tunggu sebentar ya."
                       if self.lang == "id-ID" else "Okay, this needs a vet right now. I'm connecting you to our on-call vet, please hold.")
        await self.end("transfer", reason)

    async def end(self, kind, reason=""):
        clinic.log_call(self.call_sid, self.phone, self.outcome, self.transcript(), ended=True)
        await self.send({"type": "end", "handoffData": json.dumps({"reasonCode": kind, "reason": reason})})

    def transcript(self):
        # The language hint added to each caller turn is for the model, not for the staff reading the log.
        return [{"role": m["role"], "text": m.get("content").split("\n\n(caller is speaking")[0]}
                for m in self.messages[1:] if m["role"] in ("user", "assistant") and m.get("content")]
