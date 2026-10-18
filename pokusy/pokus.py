import requests

STANICE_ODRA = [
    ("0-203-1-247800", "Odra"),
    ("0-203-1-252000", "Bartošovice"),
    ("0-203-1-257000", "Svinov"),
    ("0-203-1-294000", "Bohumín"),
]

DATUM = "20260910"

for obj_id, jmeno in STANICE_ODRA:
    url = f"https://opendata.chmi.cz/hydrology/recent/data/{DATUM}_{obj_id}.json"

    try:
        odpoved = requests.get(url, timeout=30)
        odpoved.raise_for_status()
    except requests.RequestException as chyba:
        print(f"{jmeno}: nepovedlo se stáhnout — {chyba}")
        continue

    data = odpoved.json()
    rady = data["objList"][0]["tsList"]

    print(f"{jmeno} ({obj_id}):")
    for rada in rady:
        hodnoty = rada["tsData"]
        prvni = hodnoty[0]["dt"]
        posledni = hodnoty[-1]["dt"]
        print(f"{rada['tsConID']:2} [{rada['unit']:5}] {len(hodnoty):4} hodnot   {prvni} → {posledni}")
    print()