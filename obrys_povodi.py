# Vygeneruje zjednodušený GeoJSON obrysů čtyř povodí II. řádu pro mapu (frontend/data/povodi.geojson).
# Spouští se ručně při změně vrstvy rozvodnic: python obrys_povodi.py

import json
import sys
from pathlib import Path

import geopandas as gpd

ROZVODNICE = Path("data/rozvodnice.geojson")
VYSTUP = Path("frontend/data/povodi.geojson")

TOLERANCE = 0.002       # ve stupních (~150-220 m), na mapě povodí není znát
DESETINNYCH_MIST = 5    # ~1 m


def _zaokrouhli(souradnice):
    if isinstance(souradnice[0], (int, float)):
        return [round(souradnice[0], DESETINNYCH_MIST), round(souradnice[1], DESETINNYCH_MIST)]
    return [_zaokrouhli(cast) for cast in souradnice]


def main() -> int:
    if not ROZVODNICE.exists():
        print(f"CHYBA: {ROZVODNICE} neexistuje (vrstva rozvodnic z opendat ČHMÚ, viz vymez_povodi.py)")
        return 1
    povodi = gpd.read_file(ROZVODNICE)
    if povodi.crs is None:
        print("CHYBA: vrstva nemá souřadnicový systém, nejde převést na zeměpisné souřadnice")
        return 1
    povodi = povodi.to_crs("EPSG:4326")
    povodi = povodi.dissolve(by="chp_2", as_index=False)
    povodi["geometry"] = povodi.geometry.simplify(TOLERANCE, preserve_topology=True)

    prvky = []
    for _, radek in povodi.sort_values("chp_2").iterrows():
        geometrie = json.loads(gpd.GeoSeries([radek.geometry]).to_json())["features"][0]["geometry"]
        geometrie["coordinates"] = _zaokrouhli(geometrie["coordinates"])
        prvky.append({"type": "Feature",
                      "properties": {"chp_2": radek["chp_2"], "nazev": radek["naz_pov"]},
                      "geometry": geometrie})

    VYSTUP.parent.mkdir(parents=True, exist_ok=True)
    obsah = {"type": "FeatureCollection",
             "zdroj": "ČHMÚ, rozvodnice povodí II. řádu, licence CC BY 4.0; zjednodušeno pro zobrazení",
             "features": prvky}
    VYSTUP.write_text(json.dumps(obsah, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{VYSTUP}: povodí {len(prvky)}, velikost {VYSTUP.stat().st_size / 1024:.0f} kB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
