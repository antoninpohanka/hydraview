import requests

URL = "https://opendata.chmi.cz/hydrology/recent/metadata/meta1-20260617.json"

odpoved = requests.get(URL)
odpoved.raise_for_status()

data = odpoved.json()

print("Typ nejvyšší úrovně:", type(data))
print("Klíče nejvyšší úrovně:", list(data.keys()))