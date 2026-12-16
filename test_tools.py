"""Booking safety without a phone or a model: python test_tools.py"""
import datetime as dt, os, tempfile
os.environ["CLINIC_DB"] = os.path.join(tempfile.mkdtemp(), "clinic.db")
from app import clinic
from app.agent import Agent

clinic.init(seed=False)
bad = []

def check(name, ok):
    if not ok: bad.append(name)

# The yes-gate: only a plain yes to a read-back question books.
def confirmed(question, answer):
    fake = type("A", (), {})()
    fake.messages = [{"role": "assistant", "content": question}, {"role": "user", "content": answer}]
    return Agent._confirmed(fake)

Q = "Vaccination for Mochi on Monday at 10:00, 150,000 rupiah. Shall I book it?"
for a in ["yes", "ya betul", "iya boleh", "yes please", "oke"]:
    check(f"yes-gate accepts {a!r}", confirmed(Q, a))
for a in ["no, not right", "nggak jadi", "ya tapi jangan hari Senin", "wait, not Monday", "tidak, besok saja", "belum, tunggu dulu"]:
    check(f"yes-gate refuses {a!r}", not confirmed(Q, a))
check("yes-gate needs a question", not confirmed("Booked for Monday.", "yes"))

# book(): only an opening slot in the future.
next_monday = dt.date.today() + dt.timedelta(days=(0 - dt.date.today().weekday()) % 7 or 7)
day = next_monday.isoformat()
for t, why in [("12:00", "lunch hour"), ("17:00", "after closing"), ("08:30", "before opening"), ("10:15", "between slots"), ("25:00", "not a time")]:
    r = clinic.book("0812", "Budi", "Mochi", "cat", "vaccine", day, t)
    check(f"book refuses {why}", r.get("ok") is False and r.get("reason") == "slot not available")
sunday = (next_monday + dt.timedelta(days=6)).isoformat()
check("book refuses Sunday", clinic.book("0812", "Budi", "Mochi", "cat", "vaccine", sunday, "10:00").get("ok") is False)
yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
check("book refuses the past", clinic.book("0812", "Budi", "Mochi", "cat", "vaccine", yesterday, "10:00").get("ok") is False)
check("book refuses an unknown service", clinic.book("0812", "Budi", "Mochi", "cat", "surgery", day, "10:00").get("ok") is False)
ok = clinic.book("0812", "Budi", "Mochi", "cat", "vaccine", day, "10:00")
check("book takes a real slot", ok.get("ok") is True)

# reschedule(): a failed move leaves the original booking in place.
r = clinic.reschedule("0812", ok["appointment_id"], day, "12:00")
check("reschedule to a closed slot fails", r.get("ok") is False)
with clinic.db() as c:
    status = c.execute("select status from appointments where id=?", (ok["appointment_id"],)).fetchone()["status"]
check("the original booking is kept", status == "booked")
moved = clinic.reschedule("0812", ok["appointment_id"], day, "14:00")
check("reschedule to an open slot works", moved.get("ok") is True)

total = 5 + 6 + 1 + 5 + 4 + 1 + 3
for b in bad: print("WRONG:", b)
print(f"{total - len(bad)}/{total} right")
raise SystemExit(1 if bad else 0)
