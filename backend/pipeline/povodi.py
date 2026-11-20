# Které stanice leží v povodí Odry: bod stanice uvnitř některého polygonu vrstvy rozvodnic
# (data\rozvodnice.geojson). Stejná metoda jako ve vymez_povodi.py: knihovna geopandas, stanice
# převedené do souřadnicového systému vrstvy a prostorové spojení s podmínkou „bod leží uvnitř“.
# Používá ho kolo stahování po novém katalogu stanic (run.pridej_nove_stanice).
#
# Ruční kontrola (ze složky projektu), nic nemění:  python -m backend.pipeline.povodi
#
# geopandas se načítá až ve funkci v_povodi: zbytek stahování ho nepotřebuje, a když chybí,
# kolo jen vynechá kontrolu nových stanic.

import logging
import os
import sqlite3
import sys
import warnings
from pathlib import Path

from backend import db

log = logging.getLogger(__name__)

VRSTVA = os.path.join("data", "rozvodnice.geojson")
PREFIX_ODRA = "2-"             # povodí II. řádu v povodí Odry mají čísla 2-01 až 2-04 (Labe 1-, Dunaj 4-)

# Stanice z nejnovějšího katalogu (mají jeho source_created), které nejsou ve vymezení.
SQL_MIMO_VYMEZENI = """
SELECT station_id, dbc, name, stream, lat, lon, spa_typ, has_forecast
FROM station
WHERE chp_2 IS NULL AND source_created = (SELECT MAX(source_created) FROM station)
ORDER BY station_id
"""

SQL_VE_VYMEZENI = """
SELECT station_id, dbc, name, stream, lat, lon, chp_2
FROM station
WHERE chp_2 IS NOT NULL
ORDER BY station_id
"""


def stanice_mimo_vymezeni(spojeni: sqlite3.Connection) -> list[dict]:
    return _radky(spojeni, SQL_MIMO_VYMEZENI)


# stanice: slovníky s klíči station_id, lat, lon (WGS 84). Vrátí {station_id: údaje polygonu}
# jen pro stanice uvnitř některého polygonu povodí Odry. Údaje jsou sloupce vrstvy (chp_2,
# naz_pov …) a index_right (pořadí polygonu ve vrstvě), stejně jako ve výstupu vymez_povodi.py.
def v_povodi(stanice: list[dict], vrstva: str = VRSTVA) -> dict:
    # Varování knihoven (třeba GDAL ke stavbě souboru), která by se jinak vypsala, jdou do logu:
    # pod pythonw by skončila v data\logs\spoustec-chyby.log, který je pro chyby spouštěče.
    with warnings.catch_warnings(record=True) as varovani:
        spojene, sloupce = _spoj(stanice, vrstva)
    for varovani_knihovny in varovani:
        log.warning("vrstva rozvodnic %s: %s", vrstva, varovani_knihovny.message)
    vysledek = {}
    if spojene is not None:
        for _, radek in spojene.sort_values("index_right").iterrows():
            # bod na styku dvou polygonů by byl v obou; platí ten dřív ve vrstvě
            vysledek.setdefault(radek["station_id"], {sloupec: _hodnota(radek[sloupec]) for sloupec in sloupce})
    return vysledek


# Tabulka stanic spojená s polygony, ve kterých leží, a sloupce vrstvy; (None, None), když není co spojit.
def _spoj(stanice: list[dict], vrstva: str):
    import geopandas as gpd
    from shapely.geometry import Point

    povodi = gpd.read_file(vrstva)
    if povodi.crs is None:
        raise ValueError(f"vrstva {vrstva} nemá určený souřadnicový systém")
    if "chp_2" not in povodi.columns:
        raise ValueError(f"vrstva {vrstva} nemá sloupec chp_2 (číslo povodí II. řádu)")
    povodi = povodi[povodi["chp_2"].astype(str).str.startswith(PREFIX_ODRA)]   # i kdyby vrstva byla celé ČR
    body = [s for s in stanice if s["lat"] is not None and s["lon"] is not None]
    if povodi.empty or not body:
        return None, None

    # Point bere nejdřív délku (x), pak šířku (y). crs= je jen štítek, to_crs souřadnice přepočítá.
    stanice_vrstvy = gpd.GeoDataFrame({"station_id": [s["station_id"] for s in body]},
                                      geometry=[Point(s["lon"], s["lat"]) for s in body],
                                      crs="EPSG:4326").to_crs(povodi.crs)
    spojene = gpd.sjoin(stanice_vrstvy, povodi, how="inner", predicate="within")
    return spojene, ["index_right"] + [sloupec for sloupec in povodi.columns if sloupec != "geometry"]


def popis(stanice: dict) -> str:
    # 0-203-1-294000 Bohumín (Odra)
    return f"{stanice['station_id']} {stanice['name']}" + (f" ({stanice['stream']})" if stanice.get("stream") else "")


# Hodnota z tabulky geopandas jako obyčejná hodnota Pythonu: číslo z numpy jako int nebo float,
# prázdná buňka (NaN) jako None.
def _hodnota(hodnota):
    import pandas as pd

    if hasattr(hodnota, "item"):
        hodnota = hodnota.item()
    try:
        if pd.isna(hodnota):
            return None
    except (TypeError, ValueError):
        pass
    return hodnota


def _radky(spojeni: sqlite3.Connection, sql: str) -> list[dict]:
    kurzor = spojeni.execute(sql)
    sloupce = [popis_sloupce[0] for popis_sloupce in kurzor.description]
    return [dict(zip(sloupce, radek)) for radek in kurzor]


# Ruční kontrola: které stanice nejnovějšího katalogu mimo vymezení leží v povodí Odry (ty by
# kolo přidalo) a jestli stanice z vymezení leží podle svých souřadnic ve svém povodí. Jen čte.
def main(cesta_databaze: str = db.VYCHOZI_DATABAZE, vrstva: str = VRSTVA) -> int:
    for cesta, co in ((cesta_databaze, "databáze"), (vrstva, "vrstva rozvodnic")):
        if not os.path.isfile(cesta):
            print(f"CHYBA: {co} {cesta} neexistuje (spouští se ze složky projektu)")
            return 1
    try:
        spojeni = sqlite3.connect(Path(cesta_databaze).absolute().as_uri() + "?mode=ro", uri=True)
        try:
            mimo = stanice_mimo_vymezeni(spojeni)
            ve_vymezeni = _radky(spojeni, SQL_VE_VYMEZENI)
        finally:
            spojeni.close()
    except sqlite3.Error as chyba:
        print(f"CHYBA: databázi {cesta_databaze} nejde přečíst: {chyba}")
        return 1
    try:
        uvnitr = v_povodi(mimo + ve_vymezeni, vrstva)
    except ImportError as chyba:
        print(f"CHYBA: chybí knihovna geopandas ({chyba}). Nainstalujte ji: python -m pip install -r requirements.txt")
        return 1
    except ValueError as chyba:                            # vrstva bez souřadnicového systému nebo bez chp_2
        print(f"CHYBA: {chyba}")
        return 1

    pridat =[s for s in mimo if s["station_id"] in uvnitr]
    bez_souradnic = [s for s in mimo if s["lat"] is None or s["lon"] is None]
    print(f"Stanice nejnovějšího katalogu mimo vymezení: {len(mimo)}, z nich v povodí Odry: {len(pridat)}")
    for s in pridat:
        print(f"  {popis(s)}: {uvnitr[s['station_id']]['chp_2']} {uvnitr[s['station_id']].get('naz_pov') or ''}")
    if pridat:
        print("  Tyhle stanice přidá do vymezení příští kolo stahování s novým katalogem (po 23:05 UTC).")
    for s in bez_souradnic:
        print(f"  bez souřadnic, nejde určit: {popis(s)}")

    jinde = [s for s in ve_vymezeni if uvnitr.get(s["station_id"], {}).get("chp_2") != s["chp_2"]]
    print(f"Stanice ve vymezení: {len(ve_vymezeni)}, podle souřadnic jinde než ve svém povodí: {len(jinde)}")
    for s in jinde:
        if s["lat"] is None or s["lon"] is None:
            kde = "nejde určit, nemá souřadnice"
        else:
            kde = "podle souřadnic " + (uvnitr.get(s["station_id"], {}).get("chp_2") or "mimo povodí Odry")
        print(f"  {popis(s)}: ve vymezení {s['chp_2']}, {kde}")
    if jinde:
        print("  Kolo stahování stanice z vymezení samo neubírá; jestli tam patří, je třeba rozhodnout ručně.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
