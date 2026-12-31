# Jednorázové vymezení stanic ČHMÚ ležících v povodí Odry podle vrstvy rozvodnic.
# Spuštění: python vymez_povodi.py (případně --inspect pro výpis struktury vstupů).
# Výstup data/stanice_povodi_odry.csv používá stahovací pipeline.

import argparse
import json
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point

KATALOG = Path("data-input/meta1.json")
ROZVODNICE = Path("data/rozvodnice.geojson")
VYSTUP = Path("data/stanice_povodi_odry.csv")
VYSTUP_XLSX = Path("data/stanice_povodi_odry.xlsx")

# Vrstva rozvodnic obsahuje jen povodí Odry (2-01 až 2-04), filtr je proto vypnutý.
# Pro vrstvu celé ČR nastavit SLOUPEC_CHP = "chp_2".
SLOUPEC_CHP = None
PREFIX_ODRA = "2"

SLOUPEC_NAZEV_POVODI = "naz_pov"

# orientační meze pro kontrolu počtu vybraných stanic
OCEKAVANO_MIN = 40
OCEKAVANO_MAX = 250

SLOUPCE_PRYC = ["index_right", "globalid", "OBJECTID"]

HLAVICKY_XLSX = {
    "DBC": "Kód stanice",
    "STATION_NAME": "Stanice",
    "STREAM_NAME": "Tok",
    "GEOGR1": "Šířka [°]",
    "GEOGR2": "Délka [°]",
    "SPA_TYP": "Prahy podle",
    "DRYH": "Sucho [cm]",
    "SPA1H": "SPA 1 [cm]",
    "SPA2H": "SPA 2 [cm]",
    "SPA3H": "SPA 3 [cm]",
    "DRYQ": "Sucho [m3/s]",
    "SPA1Q": "SPA 1 [m3/s]",
    "SPA2Q": "SPA 2 [m3/s]",
    "SPA3Q": "SPA 3 [m3/s]",
    "ISFORECAST": "Předpověď",
    "naz_pov": "Povodí II. řádu",
}


# Načtení katalogu (podporuje DataCollection i prostý seznam objektů)

def nacti_katalog(cesta: Path) -> pd.DataFrame:
    syrovy = json.loads(cesta.read_text(encoding="utf-8"))

    uzel = _najdi_datacollection(syrovy)
    if uzel is not None:
        header = uzel["header"]
        surove_nazvy = header.split(",") if isinstance(header, str) else header
        sloupce = [s.strip() for s in surove_nazvy]
        return pd.DataFrame(uzel["values"], columns=sloupce)

    if isinstance(syrovy, list):
        return pd.DataFrame(syrovy)

    for hodnota in (syrovy.values() if isinstance(syrovy, dict) else []):
        if isinstance(hodnota, list) and hodnota and isinstance(hodnota[0], dict):
            return pd.DataFrame(hodnota)

    raise ValueError(
        "Nepoznávám strukturu katalogu. Co v souboru je, vypíše: python vymez_povodi.py --inspect"
    )


def _najdi_datacollection(uzel):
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
    mapa = {s.upper(): s for s in df.columns}
    for kandidat in kandidati:
        if kandidat.upper() in mapa:
            return mapa[kandidat.upper()]
    return None


# Prostorový průnik stanic a polygonů povodí

def vymez(katalog: pd.DataFrame, povodi: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    # v meta1 je GEOGR1 zeměpisná šířka a GEOGR2 délka
    sl_lat = najdi_sloupec(katalog, ["GEOGR1", "LAT", "LATITUDE", "GPS_LAT", "Y"])
    sl_lon = najdi_sloupec(katalog, ["GEOGR2", "LON", "LONG", "LONGITUDE", "GPS_LON", "X"])

    if not sl_lat or not sl_lon:
        raise ValueError(
            f"V katalogu chybí sloupce se souřadnicemi. Dostupné: {list(katalog.columns)}"
        )

    katalog[sl_lat] = pd.to_numeric(katalog[sl_lat], errors="coerce")
    katalog[sl_lon] = pd.to_numeric(katalog[sl_lon], errors="coerce")

    bez_souradnic = katalog[sl_lat].isna() | katalog[sl_lon].isna()
    if bez_souradnic.any():
        print(f"  ! {bez_souradnic.sum()} stanic nemá souřadnice, vynechávám je")
        katalog = katalog[~bez_souradnic]

    # pozor: Point bere (lon, lat)
    stanice = gpd.GeoDataFrame(
        katalog.copy(),
        geometry=[Point(lon, lat) for lon, lat in zip(katalog[sl_lon], katalog[sl_lat])],
        crs="EPSG:4326",
    )

    if povodi.crs is None:
        raise ValueError("Vrstva rozvodnic nemá určený souřadnicový systém.")

    if stanice.crs != povodi.crs:
        print(f"  převádím stanice z {stanice.crs.to_string()} do {povodi.crs.to_string()}")
        stanice = stanice.to_crs(povodi.crs)

    spojene = gpd.sjoin(stanice, povodi, how="inner", predicate="covered_by")
    if "index_right" in spojene.columns:
        spojene = spojene.sort_values("index_right")
    sl_id = najdi_sloupec(spojene, ["objID"])
    if sl_id:
        spojene = spojene.drop_duplicates(subset=[sl_id], keep="first")
    else:
        spojene = spojene[~spojene.index.duplicated(keep="first")]
    return spojene.sort_index()


# Export pro lidi do Excelu (při ručním otevření CSV Excel přepisuje "2-01" na datum)

def uloz_xlsx(df: pd.DataFrame, cesta: Path) -> None:
    tabulka = df.drop(columns=[s for s in SLOUPCE_PRYC if s in df.columns])
    tabulka = tabulka.rename(columns=HLAVICKY_XLSX)

    with pd.ExcelWriter(cesta, engine="openpyxl") as writer:
        tabulka.to_excel(writer, sheet_name="Stanice", index=False)

        list_ = writer.sheets["Stanice"]
        list_.freeze_panes = "A2"
        list_.auto_filter.ref = list_.dimensions

        for i, nazev in enumerate(tabulka.columns, start=1):
            nejdelsi = max(
                [len(str(nazev))] + [len(str(v)) for v in tabulka[nazev].head(200)]
            )
            list_.column_dimensions[
                list_.cell(row=1, column=i).column_letter
            ].width = min(nejdelsi + 2, 40)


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


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Vymezí stanice katalogu ČHMÚ, které leží v povodí Odry.")
    parser.add_argument(
        "--inspect",
        action="store_true",
        help="jen vypsat strukturu obou souborů a skončit",
    )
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

    if SLOUPEC_CHP:
        pred = len(povodi)
        povodi = povodi[
            povodi[SLOUPEC_CHP]
            .astype(str)
            .str.startswith(PREFIX_ODRA)
        ]
        print(f"  filtr {SLOUPEC_CHP} začíná na '{PREFIX_ODRA}': {pred} -> {len(povodi)}")

        if povodi.empty:
            print("!! Filtr nevybral žádný polygon. Zkontrolujte SLOUPEC_CHP a PREFIX_ODRA.")
            return 1

    print("Počítám průnik…")
    vysledek = vymez(katalog, povodi)

    pocet = len(vysledek)
    print(f"\nVYBRÁNO: {pocet} stanic z {len(katalog)}")

    if pocet == 0:
        print("!! ŽÁDNÁ stanice. Nejpravděpodobnější příčina je špatný souřadnicový")
        print("   systém nebo prohozené zeměpisné šířky a délky. Spusťte s volbou --inspect.")
        return 1

    if pocet == len(katalog):
        print("!! VŠECHNY stanice. Polygon je nejspíš moc velký nebo filtr nevybral nic.")
        return 1

    if not (OCEKAVANO_MIN <= pocet <= OCEKAVANO_MAX):
        print(f"!! Počet je mimo očekávaný rozsah {OCEKAVANO_MIN}–{OCEKAVANO_MAX}.")
        print("   Nemusí to být chyba, ale výsledek je dobré zkontrolovat na mapě.")

    if SLOUPEC_NAZEV_POVODI in vysledek.columns:
        print("\nRozdělení podle povodí II. řádu:")
        print(vysledek[SLOUPEC_NAZEV_POVODI].value_counts().to_string())

    VYSTUP.parent.mkdir(parents=True, exist_ok=True)
    bez_geometrie = vysledek.drop(columns="geometry")

    # CSV pro pipeline (raději neotvírat/neukládat v Excelu, přepisuje 2-01 na datum)
    bez_geometrie.to_csv(VYSTUP, index=False, encoding="utf-8-sig", lineterminator="\n")
    print(f"\nZapsáno do {VYSTUP}")

    try:
        uloz_xlsx(bez_geometrie, VYSTUP_XLSX)
        print(f"Zapsáno do {VYSTUP_XLSX}")
    except ImportError:
        print("!! Pro zápis .xlsx chybí knihovna openpyxl: pip install openpyxl")

    sl_nazev = najdi_sloupec(vysledek, ["STATION_NAME", "NAME", "NAZEV"])
    sl_tok = najdi_sloupec(vysledek, ["STREAM_NAME", "TOK"])

    if sl_nazev and sl_tok:
        print("\nUkázka:")
        print(vysledek[[sl_nazev, sl_tok]].head(10).to_string(index=False))

    return 0


if __name__ == "__main__":
    sys.exit(main())