# Zjednodušený obrys povodí II. řádu pro mapu na webu (frontend/data/povodi.geojson).
# Pro výpočet (vymez_povodi.py) se bere přesná vrstva, pro prohlížeč stačí zjednodušená:
# 3 MB by se načítaly zbytečně dlouho a mapa by se při posunu sekala.
#
# Spuštění ze složky projektu, jednou (stačí znovu, až se změní vrstva rozvodnic):
#   python obrys_povodi.py

import json
import sys
from pathlib import Path

import geopandas as gpd

ROZVODNICE = Path("data/rozvodnice.geojson")      # stejná vrstva jako ve vymez_povodi.py
VYSTUP = Path("frontend/data/povodi.geojson")

# Tolerance zjednodušení ve stupních: 0,002° je asi 140–220 m, na mapě celého povodí to není
# vidět. Souřadnice na 5 desetinných míst (asi 1 m) zkrátí soubor na zlomek.
TOLERANCE = 0.002
DESETINNYCH_MIST = 5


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
    povodi = povodi.to_crs("EPSG:4326")             # Leaflet čeká zeměpisnou šířku a délku (WGS 84)
    # Hranice spojí jen polygony se stejným číslem povodí; preserve_topology hlídá, aby
    # zjednodušení nevyrobilo překřížené hrany.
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
