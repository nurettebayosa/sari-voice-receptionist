"""Clinic data and the actions the voice agent can take (SQLite, no external services)."""
import sqlite3, os, datetime as dt, json, re

DB = os.environ.get("CLINIC_DB", os.path.join(os.path.dirname(__file__), "..", "clinic.db"))
OPEN_HOURS = [(9, 12), (13, 17)]          # clinic hours, 30-minute slots
SLOT_MIN = 30
SERVICES = {
    "checkup": {"id": "Pemeriksaan umum", "en": "General check-up", "minutes": 30, "price": 75000},
    "vaccine": {"id": "Vaksinasi", "en": "Vaccination", "minutes": 30, "price": 150000},
    "grooming": {"id": "Grooming", "en": "Grooming", "minutes": 60, "price": 120000},
    "sterilization": {"id": "Sterilisasi", "en": "Spay / neuter", "minutes": 120, "price": 850000},
}
VETS = ["drh. Rina", "drh. Bayu"]
# Symptoms that must go straight to the on-call vet, never into a booking.
EMERGENCY = "|".join([
    # breathing
    r"\b(tidak|tak|ga|gak|nggak|enggak|ngga) (bisa |mau )?(ber)?na[pf]as", r"\b(susah|sulit|sesak) (ber)?na[pf]as", r"\bsesak\b",
    r"not breathing", r"can'?t breathe", r"cannot breathe", r"(struggling|trouble|hard) (to )?breath",
    # bleeding
    r"\bdarah(nya)? (banyak|terus|ngucur|mengucur|(tidak|ga|gak|nggak) (mau )?berhenti)", r"\bberdarah (banyak|terus|parah|hebat)",
    r"\b(pen|per)darahan", r"muntah darah", r"\bbleeding", r"vomiting blood",
    # collapse, seizures
    r"\bkejang", r"\bpingsan", r"\b(tidak|ga|gak|nggak) sadar", r"seizure", r"collapsed", r"unconscious",
    # trauma
    r"\b(ter|ke|di)tabrak", r"\b(ter|ke)lindas", r"hit by (a )?(car|bike|motorbike|motorcycle|truck|scooter)",
    # poisoning (cokelat alone is also the colour brown; chocolate alone is also a Labrador colour)
    r"\bkeracunan", r"\bracun", r"\b(makan|nelen|menelan|ketelan|tertelan) (\w+ ){0,2}(coklat|cokelat)", r"\b(coklat|cokelat)(nya)? (\w+ ){0,2}(dimakan|kemakan|termakan|ketelan|tertelan)",
    r"poison", r"\b(ate|eaten|eating|swallowed) (\w+ ){0,3}chocolate",
    # bloat, urinary blockage
    r"perut(nya)? (kembung|membesar|bengkak)", r"\bbloat",
    r"\b(tidak|ga|gak|nggak) bisa (pipis|kencing)", r"can'?t (pee|urinate)", r"straining to (pee|urinate)",
    # choking
    r"\bchok(e|es|ed|ing)\b", r"\b(tersedak|keselek|keselak)", r"stuck in (his|her|its|the) throat", r"nyangkut di tenggorok",
    # more trauma: hit, run over, snake bite
    r"\b(was|got|been|just) hit\b", r"\b(run|ran) over\b", r"\bdigigit ular", r"snake ?bite", r"bitten by a snake",
    # heat
    r"heat ?stroke", r"\bkepanasan", r"\boverheat(ed|ing)\b",
    # a birth that is stuck
    r"\b(melahirkan|lahiran|beranak)\b.{0,40}\b(tidak|ga|gak|nggak|belum) (juga )?(keluar|lahir)",
    r"(giving birth|in labou?r|whelping).{0,40}(stuck|not coming|won'?t come|no (puppy|puppies|kitten|kittens))",
    # toxins: grapes and raisins, xylitol, lilies for cats, antifreeze ("Lily" alone is often a pet's name)
    r"\b(ate|eaten|eating|swallowed|makan|termakan|kemakan|ketelan|tertelan) (\w+ ){0,3}(grapes?|raisins?|anggur|kismis)\b",
    r"\b(grapes?|raisins?|anggur|kismis)(nya)? (\w+ ){0,2}(dimakan|kemakan|termakan|ketelan|tertelan)",
    r"\bxylitol", r"\bantifreeze", r"\b(ate|chewed|licked|eaten|makan|gigit|jilat|menjilat) (\w+ ){0,3}(lil(y|ies)|bunga lili)\b", r"lily pollen",
    # not responding, fits, cannot stand
    r"\bunresponsive", r"won'?t wake( up)?", r"\b(tidak|ga|gak|nggak) (bisa )?(di)?bangun(in|kan)?\b",
    r"\b(had|having|has) a fit\b", r"can'?t (stand|get) up", r"\b(tidak|ga|gak|nggak) bisa berdiri",
])

# "not bleeding", "nggak ada darah", "no vomiting blood": a negation up to two words before a bleeding or vomit
# term is a reassurance, not a red flag.
NEGATED = (r"\b(not|no|never|isn'?t|wasn'?t|nggak|ngga|gak|ga|tidak|tak|bukan|enggak)\s+(\w+\s+){0,1}"
           r"(bleeding|berdarah|perdarahan|pendarahan|muntah darah|vomiting blood|darah(nya)?)\b")


def db():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c


def init(seed=True):
    with db() as c:
        c.executescript("""
        create table if not exists owners(phone text primary key, name text);
        create table if not exists pets(id integer primary key, owner_phone text, name text, species text,
            last_vaccine date, notes text);
        create table if not exists appointments(id integer primary key, pet_id integer, owner_phone text,
            service text, vet text, start text, minutes int, status text default 'booked', created text,
            source text default 'phone');
        create table if not exists calls(id integer primary key, call_sid text, phone text, started text,
            ended text, outcome text, transcript text, events text);
        """)
        if "events" not in [r[1] for r in c.execute("pragma table_info(calls)")]:
            c.execute("alter table calls add column events text")  # databases made before the live timeline
        if seed and not c.execute("select 1 from owners").fetchone():
            c.execute("insert into owners values(?,?)", ("+6281234567890", "Budi"))
            c.executemany("insert into pets(owner_phone,name,species,last_vaccine) values(?,?,?,?)", [
                ("+6281234567890", "Mochi", "kucing", (dt.date.today() - dt.timedelta(days=380)).isoformat()),
                ("+6281234567890", "Bruno", "anjing", (dt.date.today() - dt.timedelta(days=90)).isoformat()),
            ])


def _slots_for(day, minutes):
    out = []
    for a, b in OPEN_HOURS:
        t = dt.datetime.combine(day, dt.time(a))
        end = dt.datetime.combine(day, dt.time(b))
        while t + dt.timedelta(minutes=minutes) <= end:
            out.append(t)
            t += dt.timedelta(minutes=SLOT_MIN)
    return out


def _busy(c, vet, start, minutes):
    s, e = start, start + dt.timedelta(minutes=minutes)
    for r in c.execute("select start, minutes from appointments where vet=? and status='booked' and substr(start,1,10)=?",
                       (vet, start.date().isoformat())):
        rs = dt.datetime.fromisoformat(r["start"]); re_ = rs + dt.timedelta(minutes=r["minutes"])
        if s < re_ and rs < e:
            return True
    return False


def parse_day(text, today=None):
    """Accepts YYYY-MM-DD, 'today/hari ini', 'tomorrow/besok', 'lusa' or a weekday name."""
    today = today or dt.date.today()
    t = (text or "").strip().lower()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t):
        return dt.date.fromisoformat(t)
    if t in ("today", "hari ini", "sekarang"):
        return today
    if t in ("tomorrow", "besok"):
        return today + dt.timedelta(days=1)
    if t in ("lusa", "day after tomorrow"):
        return today + dt.timedelta(days=2)
    names = {"senin": 0, "selasa": 1, "rabu": 2, "kamis": 3, "jumat": 4, "sabtu": 5, "minggu": 6,
             "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}
    if t in names:
        d = (names[t] - today.weekday()) % 7 or 7
        return today + dt.timedelta(days=d)
    raise ValueError("unknown day: " + text)


# ---------- actions exposed to the LLM ----------

def lookup_caller(phone):
    with db() as c:
        o = c.execute("select * from owners where phone=?", (phone,)).fetchone()
        if not o:
            return {"known": False}
        pets = []
        for p in c.execute("select * from pets where owner_phone=?", (phone,)):
            due = None
            if p["last_vaccine"]:
                due = (dt.date.fromisoformat(p["last_vaccine"]) + dt.timedelta(days=365)).isoformat()
            pets.append({"name": p["name"], "species": p["species"], "vaccine_due": due,
                         "vaccine_overdue": bool(due and due < dt.date.today().isoformat())})
        appts = [dict(r) for r in c.execute(
            "select a.id, p.name pet, a.service, a.vet, a.start from appointments a join pets p on p.id=a.pet_id "
            "where a.owner_phone=? and a.status='booked' and a.start>=? order by a.start", (phone, dt.datetime.now().isoformat()))]
        return {"known": True, "name": o["name"], "pets": pets, "upcoming": appts}


def find_slots(service, day, part_of_day=None):
    if service not in SERVICES:
        return {"error": "unknown service", "services": list(SERVICES)}
    d = parse_day(day)
    if d.weekday() == 6:
        return {"day": d.isoformat(), "closed": True, "note": "Clinic is closed on Sunday"}
    m = SERVICES[service]["minutes"]
    now = dt.datetime.now()
    free = []
    with db() as c:
        for t in _slots_for(d, m):
            if t <= now:
                continue
            if part_of_day == "morning" and t.hour >= 12: continue
            if part_of_day == "afternoon" and t.hour < 12: continue
            vets = [v for v in VETS if not _busy(c, v, t, m)]
            if vets:
                free.append({"time": t.strftime("%H:%M"), "vet": vets[0]})
    return {"day": d.isoformat(), "service": service, "service_name": SERVICES[service]["id"], "price_idr": SERVICES[service]["price"],
            "minutes": m, "slots": free[:6], "more": max(0, len(free) - 6)}


def book(phone, owner_name, pet_name, species, service, day, time):
    if service not in SERVICES:
        return {"ok": False, "reason": "unknown service", "services": list(SERVICES)}
    m = SERVICES[service]["minutes"]
    try:
        d = parse_day(day)
        start = dt.datetime.combine(d, dt.time.fromisoformat(time))
    except (ValueError, TypeError):
        return {"ok": False, "reason": "slot not available", "alternatives": []}
    # Only a real opening slot in the future: never a Sunday, a lunch hour, after closing or in the past.
    if d.weekday() == 6 or start not in _slots_for(d, m) or start <= dt.datetime.now():
        return {"ok": False, "reason": "slot not available", "alternatives": find_slots(service, day).get("slots", [])[:3]}
    with db() as c:
        pet = c.execute("select id from pets where owner_phone=? and lower(name)=lower(?)", (phone, pet_name)).fetchone()
        if pet:
            # A repeated "yes" (or a second call) must not book the same pet twice for the same service and time.
            same = c.execute("select id, vet from appointments where pet_id=? and service=? and start=? and status='booked'",
                             (pet["id"], service, start.isoformat())).fetchone()
            if same:
                return {"ok": True, "already_booked": True, "appointment_id": same["id"], "vet": same["vet"],
                        "start": start.isoformat(), "price_idr": SERVICES[service]["price"]}
        vet = next((v for v in VETS if not _busy(c, v, start, m)), None)
        if not vet:
            return {"ok": False, "reason": "slot taken", "alternatives": find_slots(service, day)["slots"][:3]}
        c.execute("insert or ignore into owners values(?,?)", (phone, owner_name))
        pid = pet["id"] if pet else c.execute("insert into pets(owner_phone,name,species) values(?,?,?)",
                                              (phone, pet_name, species)).lastrowid
        aid = c.execute("insert into appointments(pet_id,owner_phone,service,vet,start,minutes,created) values(?,?,?,?,?,?,?)",
                        (pid, phone, service, vet, start.isoformat(), m, dt.datetime.now().isoformat())).lastrowid
    return {"ok": True, "appointment_id": aid, "vet": vet, "start": start.isoformat(),
            "price_idr": SERVICES[service]["price"]}


def cancel(phone, appointment_id):
    with db() as c:
        r = c.execute("update appointments set status='cancelled' where id=? and owner_phone=? and status='booked'",
                      (appointment_id, phone))
        return {"ok": r.rowcount == 1}


def reschedule(phone, appointment_id, day, time):
    with db() as c:
        a = c.execute("select * from appointments where id=? and owner_phone=? and status='booked'",
                      (appointment_id, phone)).fetchone()
    if not a:
        return {"ok": False, "reason": "appointment not found"}
    p = None
    with db() as c:
        p = c.execute("select * from pets where id=?", (a["pet_id"],)).fetchone()
        o = c.execute("select * from owners where phone=?", (phone,)).fetchone()
        c.execute("update appointments set status='moved' where id=?", (appointment_id,))
    try:
        r = book(phone, o["name"], p["name"], p["species"], a["service"], day, time)
    except Exception:
        r = {"ok": False, "reason": "could not move the appointment"}
    if not r["ok"]:
        with db() as c:
            c.execute("update appointments set status='booked' where id=?", (appointment_id,))
    return r


def triage(description):
    """Rule-based safety net that runs before the LLM decides anything about symptoms."""
    text = re.sub(NEGATED, " ", (description or "").lower())
    m = re.search(EMERGENCY, text)
    if m:
        return {"urgency": "emergency", "action": "transfer_to_on_call_vet", "matched": m.group(0).strip()}
    return {"urgency": "routine", "action": "offer_checkup"}


def calls_today():
    """Calls started today, for the daily cap."""
    with db() as c:
        return c.execute("select count(*) from calls where substr(started,1,10)=?", (dt.date.today().isoformat(),)).fetchone()[0]


def log_call(call_sid, phone, outcome=None, transcript=None, ended=False, events=None):
    """Called when a call starts, after every turn (so the front desk sees it live) and when it ends."""
    with db() as c:
        if not c.execute("select 1 from calls where call_sid=?", (call_sid,)).fetchone():
            c.execute("insert into calls(call_sid,phone,started) values(?,?,?)", (call_sid, phone, dt.datetime.now().isoformat()))
        if outcome or transcript or ended or events:
            c.execute("update calls set outcome=coalesce(?,outcome), transcript=coalesce(?,transcript), ended=coalesce(ended,?),"
                      " events=coalesce(?,events) where call_sid=?",
                      (outcome, json.dumps(transcript, ensure_ascii=False) if transcript else None,
                       dt.datetime.now().isoformat() if ended else None,
                       json.dumps(events, ensure_ascii=False) if events else None, call_sid))
