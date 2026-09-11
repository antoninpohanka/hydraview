import requests

STANICE = [
    ("0-203-1-247800", "Odry"),
    ("0-203-1-252000", "Bartošovice"),
    ("0-203-1-257000", "Svinov"),
    ("0-203-1-294000", "Bohumín"),
]

ROKY = [1900, 1910, 1920, 1930, 1940, 1950,
        1960, 1970, 1980, 1990, 2000, 2010, 2020, 2025]

for obj_id, jmeno in STANICE:
    nalezeno = []
    for rok in ROKY:
        url = f"https://opendata.chmi.cz/hydrology/historical/data/daily/H_{obj_id}_DQ_{rok}.json"
        try:
            if requests.head(url, timeout=10).status_code == 200:
                nalezeno.append(rok)
        except requests.RequestException:
            pass
    print(f"{jmeno:14} {nalezeno}")