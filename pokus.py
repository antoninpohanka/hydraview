import requests

URL = "https://opendata.chmi.cz/hydrology/recent/metadata/meta1-20260617.json"

odpoved = requests.get(URL)
odpoved.raise_for_status()
data = odpoved.json()

# Informace o souboru samotném – budou se hodit později do auditu stahování
print("Vytvořeno:", data["datumVytvoreni"])
print("Verze dat:", data["verzeDat"])
print()

# O úroveň hlouběji
vnitrek = data["data"]
print("Klíče v 'data':", list(vnitrek.keys()))
print("Typ obsahu:", vnitrek.get("type"))
print()

# A ještě o úroveň
jadro = vnitrek["data"]
print("Klíče v 'data' -> 'data':", list(jadro.keys()))
print("Header:", jadro["header"])
print()

# Samotné záznamy
zaznamy = jadro["values"]
print("Počet záznamů:", len(zaznamy))
print("Typ jednoho záznamu:", type(zaznamy[0]))
print()
print("První záznam:")
print(zaznamy[0])