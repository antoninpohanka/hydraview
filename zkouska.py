import json

cesta = "data/raw/H_0-203-1-294000_MQ_2025.json"

with open(cesta, encoding="utf-8") as soubor:
    data = json.load(soubor)

print("Klice nahore:", list(data))
print("Stanice:", data["objID"])
print("Pocet rad:", len(data["tsList"]))

for rada in data["tsList"]:
    print(rada["tsConID"], rada["unit"])