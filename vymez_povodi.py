"""
Vymezení české části povodí Odry - stanice ČHMÚ, které do něj patří

Spustí se ručně a jednou. Výstupem bude CSV se seznamem stanic, ze kterého se bude moci plnit sloupec "sub_basin" v databázi.

Metoda: prostorový průnik (pojnt-in-polygon). Bod = souřadnice stanice, polygon = rozvodnice povodí od ČHMÚ.
Stanice patří do povodí, pokud její bod leží uvnitř polygonu.

Použití:
    python vymez_povodi.py --inspect  <- jen na otestování
    python vymez_povodi.py            <- výstup csv
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point


# Katalog stanic: /hydrology/recent/metadata/meta1-<RRRRMMDD>.json
# (meta2 je číselník veličin)

KATALOG = Path("data-input/meta1.json")
ROZVODNICE = Path("data/rozvodnice.geojson")
VYSTUP = Path("data/stanice_povodi_odry.csv")

# Ověřeno 18. 9. 2026: stažená vrstva obsahuje POUZE povodí Odry — čtyři polygony
# II. řádu (2-01 až 2-04) se sloupci "chp_2" a "naz_pov". Filtr proto není potřeba;
# necháme ho vypnutý (None). Kdyby se někdy stahovala vrstva celé ČR, stačí nastavit
# SLOUPEC_CHP = "chp_2" a PREFIX_ODRA = "2".
SLOUPEC_CHP = None
PREFIX_ODRA = "2"
 
# Rozdělení na dílčí povodí podle čísla hydrologického pořadí II. řádu.
# 2-01 až 2-03 = Horní Odra (Ostravsko), 2-04 = Lužická Nisa a polské přítoky Odry.
SLOUPEC_NAZEV_POVODI = "naz_pov"
SLOUPEC_CHP2 = "chp_2"
DILCI_POVODI = {
    "2-01": "horni-odra",
    "2-02": "horni-odra",
    "2-03": "horni-odra",
    "2-04": "luzicka-nisa-a-polske-pritoky",
}

# Očekávány řád velikosti výsledku - pro kontrolu
# Celá republika má 545 stanic; na Odru je to zhruba 20 %
OCEKAVANO_MIN = 40
OCEKAVANO_MAX = 250



# ---------------
# 1) Načtení katalogu stanic
# ---------------

def nacti_katalog(cesta: Path) -> pd.DataFrame:
    """
    Katalog ČHMÚ přichází ve dvou tvarech (viz kvalita-dat.md, nález A1):
 
      a) seznam objektů:   [{"ID": ..., "LAT": ...}, ...]
      b) obal DataCollection s odděleným hlavičkovým řádkem:
         {"data": {"header": "ID,LAT,LON", "values": [[...], [...]]}}
 
    Varianta b) ukládá hodnoty jako holé seznamy (nález A2). Záznamy proto
    skládáme podle `header`, NIKDY podle pevných indexů — kdyby ČHMÚ přidalo
    sloupec doprostřed, pevné indexy by tiše četly špatné hodnoty.
    """
    syrovy = json.loads(cesta.read_text(encoding="utf-8"))
 
    uzel = _najdi_datacollection(syrovy)
    if uzel is not None:
        header = uzel["header"]
        sloupce = [s.strip() for s in (header.split(",") if isinstance(header, str) else header)]
        return pd.DataFrame(uzel["values"], columns=sloupce)
 
    if isinstance(syrovy, list):
        return pd.DataFrame(syrovy)
 
    for hodnota in (syrovy.values() if isinstance(syrovy, dict) else []):
        if isinstance(hodnota, list) and hodnota and isinstance(hodnota[0], dict):
            return pd.DataFrame(hodnota)
 
    raise ValueError(
        "Nepoznávám strukturu katalogu. Spusť skript s --inspect a pošli mi výpis."
    )


def _najdi_datacollection(uzel):
    """Rekurzivně hledá první slovník, který má 'header' i 'values'."""
    if isinstance(uzel, dict):
        if "header" in uzel and "values" in uzel:
            return uzel
        for hodnota in uzel.values():
            nalez = _najdi_datacollection(hodnota)
            if nalez is not None:
                return nalez
    elif isinstance(uzel, list):
        for polozka in uzel:
            nalez = _najdi_datacollection(polozka)
            if nalez is not None:
                return nalez
    return None
 
 
def najdi_sloupec(df: pd.DataFrame, kandidati: list[str]) -> str | None:
    """Najde sloupec podle seznamu obvyklých názvů, bez ohledu na velikost písmen."""
    mapa = {s.upper(): s for s in df.columns}
    for kandidat in kandidati:
        if kandidat.upper() in mapa:
            return mapa[kandidat.upper()]
    return None


# ---------------------------------------------------------------------------
# 2) Průnik
# ---------------------------------------------------------------------------
 
def vymez(katalog: pd.DataFrame, povodi: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    # GEOGR1 = zeměpisná šířka, GEOGR2 = délka (ověřeno na meta1 z 17. 9. 2026:
    # GEOGR1 je v rozsahu 48,6–51,0 a GEOGR2 v 12,4–18,8, což odpovídá ČR).
    sl_lat = najdi_sloupec(katalog, ["GEOGR1", "LAT", "LATITUDE", "GPS_LAT", "Y"])
    sl_lon = najdi_sloupec(katalog, ["GEOGR2", "LON", "LONG", "LONGITUDE", "GPS_LON", "X"])
    if not sl_lat or not sl_lon:
        raise ValueError(
            f"Nenašel jsem sloupce se souřadnicemi. Dostupné: {list(katalog.columns)}"
        )
 
    katalog[sl_lat] = pd.to_numeric(katalog[sl_lat], errors="coerce")
    katalog[sl_lon] = pd.to_numeric(katalog[sl_lon], errors="coerce")
    bez_souradnic = katalog[sl_lat].isna() | katalog[sl_lon].isna()
    if bez_souradnic.any():
        print(f"  ! {bez_souradnic.sum()} stanice nemá souřadnice, vynechávám ji")
        katalog = katalog[~bez_souradnic]
 
    # Body vytvoříme ve WGS-84 (EPSG:4326) — v tom ČHMÚ souřadnice stanic uvádí.
    stanice = gpd.GeoDataFrame(
        katalog.copy(),
        geometry=[Point(lon, lat) for lon, lat in zip(katalog[sl_lon], katalog[sl_lat])],
        crs="EPSG:4326",
    )
 
    # PAST (kvalita-dat.md, D1): rozvodnice jsou v EPSG:3035 (metry), stanice ve
    # stupních. Bez převodu `contains` nespadne — jen na všechno odpoví False.
    if povodi.crs is None:
        raise ValueError("Vrstva rozvodnic nemá určený souřadnicový systém.")
    if stanice.crs != povodi.crs:
        print(f"  převádím stanice z {stanice.crs.to_string()} do {povodi.crs.to_string()}")
        stanice = stanice.to_crs(povodi.crs)
 
    # Prostorové spojení: ke každé stanici přilepí atributy polygonu, ve kterém leží.
    return gpd.sjoin(stanice, povodi, how="inner", predicate="within")


# ---------------------------------------------------------------------------
# 3) Režim --inspect: neurčuje nic, jen ukáže, co v souborech je
# ---------------------------------------------------------------------------
 
def inspect() -> None:
    print("=" * 70)
    print("KATALOG STANIC:", KATALOG)
    print("=" * 70)
    if KATALOG.exists():
        katalog = nacti_katalog(KATALOG)
        print(f"řádků: {len(katalog)}")
        print(f"sloupce: {list(katalog.columns)}")
        print("\nprvní dva záznamy:")
        print(katalog.head(2).to_string())
    else:
        print("!! soubor neexistuje")
 
    print()
    print("=" * 70)
    print("ROZVODNICE:", ROZVODNICE)
    print("=" * 70)
    if ROZVODNICE.exists():
        povodi = gpd.read_file(ROZVODNICE)
        print(f"polygonů: {len(povodi)}")
        print(f"CRS: {povodi.crs}")
        print(f"sloupce: {list(povodi.columns)}")
        print("\nprvních pět záznamů (bez geometrie):")
        print(povodi.drop(columns="geometry").head().to_string())
    else:
        print("!! soubor neexistuje")
 
    print("\nPošli mi tenhle výpis a doplníme podle něj SLOUPEC_CHP a názvy sloupců.")
 
 
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inspect", action="store_true",
                        help="jen vypsat strukturu obou souborů a skončit")
    args = parser.parse_args()
 
    if args.inspect:
        inspect()
        return 0
 
    print("Načítám katalog stanic…")
    katalog = nacti_katalog(KATALOG)
    print(f"  {len(katalog)} stanic celkem")
 
    print("Načítám rozvodnice…")
    povodi = gpd.read_file(ROZVODNICE)
    print(f"  {len(povodi)} polygonů, CRS {povodi.crs}")
 
    # Zúžení na povodí Odry. Když SLOUPEC_CHP není nastavený, bereme vrstvu celou —
    # to je v pořádku, pokud sis stáhl rovnou jen povodí Odry.
    if SLOUPEC_CHP:
        pred = len(povodi)
        povodi = povodi[povodi[SLOUPEC_CHP].astype(str).str.startswith(PREFIX_ODRA)]
        print(f"  filtr {SLOUPEC_CHP} začíná na '{PREFIX_ODRA}': {pred} -> {len(povodi)}")
        if povodi.empty:
            print("!! Filtr nevybral žádný polygon. Zkontroluj SLOUPEC_CHP a PREFIX_ODRA.")
            return 1
 
    print("Počítám průnik…")
    vysledek = vymez(katalog, povodi)
 
    # --- Kontroly. Nula i úplnost jsou příznaky chyby, ne výsledky. -----------
    pocet = len(vysledek)
    print(f"\nVYBRÁNO: {pocet} stanic z {len(katalog)}")
 
    if pocet == 0:
        print("!! ŽÁDNÁ stanice. Nejpravděpodobnější příčina je špatný souřadnicový")
        print("   systém nebo prohozené zeměpisné šířky a délky. Spusť --inspect.")
        return 1
    if pocet == len(katalog):
        print("!! VŠECHNY stanice. Polygon je nejspíš moc velký nebo filtr nevybral nic.")
        return 1
    if not (OCEKAVANO_MIN <= pocet <= OCEKAVANO_MAX):
        print(f"!! Počet je mimo očekávaný rozsah {OCEKAVANO_MIN}–{OCEKAVANO_MAX}.")
        print("   Nemusí to být chyba, ale podívej se na výsledek na mapě.")
 
    # --- Odvození dílčího povodí ---------------------------------------------
    # Číslo hydrologického pořadí II. řádu říká, do které části povodí stanice
    # patří. Mapování je v DILCI_POVODI nahoře; neznámý kód dostane "?" místo
    # toho, aby tiše propadl jako prázdná hodnota.
    if SLOUPEC_CHP2 in vysledek.columns:
        vysledek["sub_basin"] = (
            vysledek[SLOUPEC_CHP2].map(DILCI_POVODI).fillna("?")
        )
        print("\nRozdělení podle dílčího povodí:")
        print(vysledek["sub_basin"].value_counts().to_string())
        if (vysledek["sub_basin"] == "?").any():
            print("!! Některé polygony mají kód mimo DILCI_POVODI — doplň mapování.")
 
    if SLOUPEC_NAZEV_POVODI in vysledek.columns:
        print("\nRozdělení podle povodí II. řádu:")
        print(vysledek[SLOUPEC_NAZEV_POVODI].value_counts().to_string())
 
    # --- Výstup --------------------------------------------------------------
    VYSTUP.parent.mkdir(parents=True, exist_ok=True)
    vysledek.drop(columns="geometry").to_csv(VYSTUP, index=False, encoding="utf-8-sig")
    print(f"\nZapsáno do {VYSTUP}")
 
    sl_nazev = najdi_sloupec(vysledek, ["STATION_NAME", "NAME", "NAZEV"])
    sl_tok = najdi_sloupec(vysledek, ["STREAM_NAME", "TOK"])
    if sl_nazev and sl_tok:
        print("\nUkázka:")
        print(vysledek[[sl_nazev, sl_tok]].head(10).to_string(index=False))
 
    return 0
 
 
if __name__ == "__main__":
    sys.exit(main())
