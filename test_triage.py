"""Emergency triage runs before the LLM: check both misses and false alarms. python test_triage.py"""
from app.clinic import triage
EMERGENCY = [
    "Tolong mbak, anjing saya ketabrak motor, darahnya banyak",
    "darahnya banyak banget", "kucing saya ga bisa nafas", "anjing saya susah bernapas dari tadi",
    "kucingnya kejang-kejang", "dia pingsan", "kucing jantan saya gak bisa pipis dari kemarin",
    "anjing saya makan coklat satu batang", "coklatnya kemakan sama anjing saya", "keracunan racun tikus",
    "perutnya kembung dan keras", "My dog was hit by a car", "my cat can't breathe", "he ate a whole chocolate bar",
    "she's straining to pee and nothing comes out", "bleeding from the mouth", "muntah darah",
]
ROUTINE = [
    "Halo mbak, saya mau vaksin kucing saya", "kucing saya warna cokelat, mau grooming", "my chocolate lab needs a bath",
    "Besok pagi bisa?", "anjing saya napasnya normal, cuma mau cek rutin", "Hi, do you do grooming for dogs?",
    "mau steril kucing betina", "kucingnya bersin-bersin sedikit",
]
bad = [t for t in EMERGENCY if triage(t)["urgency"] != "emergency"] + [t for t in ROUTINE if triage(t)["urgency"] != "routine"]
for t in bad: print("WRONG:", t, triage(t))
print(f"{len(EMERGENCY)+len(ROUTINE)-len(bad)}/{len(EMERGENCY)+len(ROUTINE)} right")
raise SystemExit(1 if bad else 0)
