"""Emergency triage runs before the LLM: check both misses and false alarms. python test_triage.py"""
from app.clinic import triage
EMERGENCY = [
    "Tolong mbak, anjing saya ketabrak motor, darahnya banyak",
    "darahnya banyak banget", "kucing saya ga bisa nafas", "anjing saya susah bernapas dari tadi",
    "kucingnya kejang-kejang", "dia pingsan", "kucing jantan saya gak bisa pipis dari kemarin",
    "anjing saya makan coklat satu batang", "coklatnya kemakan sama anjing saya", "keracunan racun tikus",
    "perutnya kembung dan keras", "My dog was hit by a car", "my cat can't breathe", "he ate a whole chocolate bar",
    "she's straining to pee and nothing comes out", "bleeding from the mouth", "muntah darah",
    # added 17 Dec 2026 after the audit
    "my dog is choking on a toy", "anjing saya keselek tulang", "kucing saya tersedak", "there's a bone stuck in his throat",
    "anjingnya kelindas mobil tadi", "my cat got hit, she's limping and crying", "our dog was run over",
    "anjing saya digigit ular di kebun", "I think a snake bite, his face is swelling",
    "anjing saya kepanasan habis di mobil", "he has heatstroke I think",
    "kucing saya melahirkan dari tadi tapi anaknya belum keluar", "she's giving birth and the puppy is stuck",
    "my dog ate a handful of grapes", "anggurnya kemakan sama anjing saya", "he ate gum with xylitol",
    "my cat licked lily pollen", "kucing saya gigit bunga lili", "the dog drank antifreeze in the garage",
    "she's unresponsive", "my cat won't wake up", "anjing saya tidak bangun dari tadi", "he had a fit this morning",
    "she can't stand up", "kucing saya lemas, tidak bisa berdiri",
]
ROUTINE = [
    "Halo mbak, saya mau vaksin kucing saya", "kucing saya warna cokelat, mau grooming", "my chocolate lab needs a bath",
    "Besok pagi bisa?", "anjing saya napasnya normal, cuma mau cek rutin", "Hi, do you do grooming for dogs?",
    "mau steril kucing betina", "kucingnya bersin-bersin sedikit",
    # added 17 Dec 2026: negations, pet names and everyday words that look like red flags
    "he's not bleeding, just a small scratch", "nggak ada darah kok, cuma lecet", "no bleeding, she just limps a bit",
    "tidak muntah darah, cuma muntah sekali", "my cat Lily needs her vaccine", "Lily is due for a nail trim",
    "I'd like a check-up, he got a bit hot after the walk", "can we book a dental clean?",
    "anjing saya suka makan, mau tanya pakan diet", "mau cek kehamilan kucing saya",
    "she's had her puppies, all fine, we want a check-up", "kucing saya susah bangun pagi, malas aja",
    "my dog chews everything, any toy tips?", "anggur saya taruh tinggi, aman kok, mau tanya vaksin",
    "Bisa reschedule ke Kamis?",
]
bad = [t for t in EMERGENCY if triage(t)["urgency"] != "emergency"] + [t for t in ROUTINE if triage(t)["urgency"] != "routine"]
for t in bad: print("WRONG:", t, triage(t))
print(f"{len(EMERGENCY)+len(ROUTINE)-len(bad)}/{len(EMERGENCY)+len(ROUTINE)} right")
raise SystemExit(1 if bad else 0)
