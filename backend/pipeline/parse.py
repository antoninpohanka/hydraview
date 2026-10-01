"""
parse.py -- převod datových souborů ČHMÚ na jednotný seznam záznamů.

Místo v programu:  stažení souboru -> PARSER -> databáze

Parser dostane obsah jednoho JSON souboru ČHMÚ a vrátí seznam záznamů,
kde jeden záznam = jedna hodnota. Soubor nestahuje a nic neukládá.

Verze 1 (1. 10. 2026): umí tvar souborů ze sekce historical.
Tvar sekce recent přidáme v další verzi.

Jeden záznam vypadá takto:
  {"station_id": "0-203-1-294000", "tscon_id": "QM", "unit": "M3_S",
   "ts": "2025-01-01T00:00:00Z", "value": 37.7581}
"""

import json   # čtení formátu JSON (standardní knihovna, nic se neinstaluje)
import sys    # argumenty z příkazové řádky (sys.argv)


def precti_soubor(cesta: str) -> list[dict]:
    with open(cesta, encoding="utf-8") as soubor:   # utf-8: jinak by Windows četl soubor jako cp1250
        data = json.load(soubor)                      # text JSON -> slovník Pythonu
    return rozeber(data)


def rozeber(data: dict) -> list[dict]:
    zaznamy = []
    for stanice in _najdi_stanice(data):
        for rada in stanice["tsList"]:                # jedna řada = jeden ukazatel (QM, TM …)
            for cas, hodnota in _precti_hodnoty(rada["tsData"]):   # každá dvojice se rozbalí do dvou proměnných
                zaznamy.append({
                    "station_id": stanice["objID"],   # identifikátor stanice
                    "tscon_id": rada["tsConID"],      # kód ukazatele ČHMÚ
                    "unit": rada["unit"],             # jednotka tak, jak ji píše ČHMÚ
                    "ts": cas,                        # čas beze změny (nález A9)
                    "value": hodnota,                 # None = hodnota chybí (nula to není)
                })
    return zaznamy


def _najdi_stanice(data: dict) -> list[dict]:
    if "objID" in data:          # tvar historical: {"objID": ..., "tsList": [...]}
        return [data]            # jedna stanice -> seznam o jedné položce

    # Jiný tvar parser zatím nezná. Raději skončit chybou, než tiše
    # vrátit prázdný seznam, který by vypadal jako soubor bez dat.
    raise ValueError(f"Neznámý tvar souboru. Klíče na nejvyšší úrovni: {list(data)}")


def _precti_hodnoty(ts_data) -> list[tuple]:
    dvojice = []

    if isinstance(ts_data, dict) and ts_data.get("type") == "DataCollection":   # tvar historical
        sloupce = ts_data["data"]["header"].split(",")   # "DT,VAL" -> ["DT", "VAL"]
        for radek in ts_data["data"]["values"]:          # radek = ["2025-01-01T00:00:00Z", 37.7581]
            bod = dict(zip(sloupce, radek))              # -> {"DT": "2025-01-01T00:00:00Z", "VAL": 37.7581}
            dvojice.append((bod["DT"], bod["VAL"]))
        return dvojice

    # Stejný princip jako v _najdi_stanice: neznámý tvar = chyba.
    raise ValueError(f"Neznámý tvar tsData: {type(ts_data).__name__}")


# Tahle část se spustí jen při spuštění souboru z příkazové řádky.
# Když parse.py později naimportuje jiný soubor, nespustí se.
if __name__ == "__main__":
    if len(sys.argv) != 2:      # sys.argv[0] = jméno skriptu, sys.argv[1] = cesta k souboru
        print("Použití: python backend/pipeline/parse.py <soubor.json>")
        sys.exit(1)

    zaznamy = precti_soubor(sys.argv[1])
    print("Počet záznamů:", len(zaznamy))
    if zaznamy:                             # prázdný seznam nemá první ani poslední položku
        print("První:", zaznamy[0])
        print("Poslední:", zaznamy[-1])     # index -1 = poslední položka seznamu
