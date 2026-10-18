import json   # knihovna pro práci s JSONem, je součástí Pythonu

# Otevřeme soubor a necháme JSON převést na pythonské slovníky a seznamy.
# encoding="utf-8" je na Windows nutné -- jinak Python sáhne po jiném
# kódování a na českých znacích spadne.
with open("data/20260101_0-203-1-001000.json", encoding="utf-8") as f:
    data = json.load(f)

# Soubor má tři úrovně zanoření:
#   objList -> seznam stanic (v tomhle souboru je jen jedna)
#   tsList  -> seznam řad dané stanice (vodní stav, případně průtok, teplota)
#   tsData  -> seznam jednotlivých měření v té řadě
for stanice in data["objList"]:
    print("Stanice:", stanice["objID"])

    for rada in stanice["tsList"]:
        mereni = rada["tsData"]
        print(f"  řada {rada['tsConID']} v jednotce {rada['unit']}: {len(mereni)} měření")

        # Prvních pět měření, ať vidíme, jak vypadají.
        for m in mereni[:5]:            # [:5] = prvních pět prvků seznamu
            print("    ", m["dt"], "->", m["value"])

        print("     ...")
        posledni = mereni[-1]           # [-1] = poslední prvek seznamu
        print("    ", posledni["dt"], "->", posledni["value"])
