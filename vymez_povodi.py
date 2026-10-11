"""
Vymezení české části povodí Odry — které stanice ČHMÚ do něj patří.

Spouští se RUČNĚ a JEDNOU. Výstupem je CSV pro další zpracování a XLSX
pro čtení, ze kterých se pak plní sloupec `sub_basin` v databázi.

Metoda: prostorový průnik (point-in-polygon). Bod = souřadnice stanice,
polygon = rozvodnice povodí od ČHMÚ. Stanice patří do povodí, pokud její
bod leží uvnitř polygonu.

Použití:
    python vymez_povodi.py --inspect          <- první krok, jen se rozkouká
    python vymez_povodi.py                    <- ostrý běh

Závislosti:
    pip install geopandas pyogrio openpyxl
"""

# Umožňuje psát typy jako `list[str]` a `str | None` i ve starších Pythonech
# (3.7–3.9). Musí být úplně první příkaz souboru, hned za docstringem.
from __future__ import annotations

import argparse          # zpracování přepínačů z příkazové řádky (--inspect)
import json              # čtení katalogu stanic
import sys               # předání návratového kódu operačnímu systému
from pathlib import Path # cesty k souborům objektově (funguje na Win i Linuxu)

import geopandas as gpd            # tabulka s geometrií + prostorové operace
import pandas as pd                # tabulka bez geometrie
from shapely.geometry import Point # jeden bod v rovině

# ---------------------------------------------------------------------------
# Nastavení — uprav cesty podle toho, kam sis soubory stáhl
# ---------------------------------------------------------------------------

# Katalog stanic: /hydrology/recent/metadata/meta1-<RRRRMMDD>.json
# (meta2 je číselník veličin — pro vymezení ho nepotřebujeme)
KATALOG = Path("data-input/meta1.json")
ROZVODNICE = Path("data/rozvodnice.geojson")   # vrstva rozvodnic z opendat ČHMÚ
VYSTUP = Path("data/stanice_povodi_odry.csv")
VYSTUP_XLSX = Path("data/stanice_povodi_odry.xlsx")

# Ověřeno 18. 9. 2026: stažená vrstva obsahuje POUZE povodí Odry — čtyři
# polygony II. řádu (2-01 až 2-04). Filtr proto není potřeba a necháváme ho
# vypnutý (None). Kdyby se stahovala vrstva celé ČR, stačí nastavit
# SLOUPEC_CHP = "chp_2" a PREFIX_ODRA = "2".
SLOUPEC_CHP = None
PREFIX_ODRA = "2"

# Rozdělení na dílčí povodí podle čísla hydrologického pořadí II. řádu.
SLOUPEC_NAZEV_POVODI = "naz_pov"
SLOUPEC_CHP2 = "chp_2"
DILCI_POVODI = {
    "2-01": "horni-odra",                    # Odra po Opavu
    "2-02": "horni-odra",                    # Opava a Odra od Opavy po Ostravici
    "2-03": "horni-odra",                    # Ostravice a Odra po Olši a Olše
    "2-04": "luzicka-nisa-a-polske-pritoky", # Nisa a polské přítoky Odry v ČR
}

# Očekávaný řád velikosti výsledku — slouží jen ke kontrole, že výpočet
# neselhal tiše. Katalog má 545 stanic pro celou ČR, povodí Odry je zhruba
# pětina území, takže výsledek v řádu desítek až nižších stovek je v pořádku.
OCEKAVANO_MIN = 40
OCEKAVANO_MAX = 250

# Sloupce, které vzniknou při prostorovém spojení a nikoho nezajímají.
SLOUPCE_PRYC = ["index_right", "globalid", "OBJECTID"]

# Popisné názvy sloupců pro tabulku do Excelu. Co tu není, zůstane beze změny.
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
    "sub_basin": "Dílčí povodí",
}


# ---------------------------------------------------------------------------
# 1) Načtení katalogu stanic
# ---------------------------------------------------------------------------

def nacti_katalog(cesta: Path) -> pd.DataFrame:
    """
    Načte katalog stanic z JSONu a vrátí ho jako tabulku (DataFrame).

    Katalog ČHMÚ přichází ve dvou tvarech (viz kvalita-dat.md, nález A1):

      a) seznam objektů:   [{"ID": ..., "LAT": ...}, ...]
      b) obal DataCollection s odděleným hlavičkovým řádkem:
         {"data": {"header": "ID,LAT,LON", "values": [[...], [...]]}}

    Varianta b) ukládá hodnoty jako holé seznamy (nález A2). Záznamy proto
    skládáme podle `header`, NIKDY podle pevných indexů — kdyby ČHMÚ přidalo
    sloupec doprostřed, pevné indexy by tiše četly špatné hodnoty.
    """
    # encoding="utf-8" je na Windows nutné: bez něj by Python sáhl po
    # systémovém kódování a na názvech stanic s háčky by spadl.
    syrovy = json.loads(cesta.read_text(encoding="utf-8"))

    # --- varianta b): najdeme uzel s hlavičkou a hodnotami ---
    uzel = _najdi_datacollection(syrovy)
    if uzel is not None:
        header = uzel["header"]

        # `header` bývá jeden řetězec "objID,DBC,...", ale pro jistotu
        # zvládneme i případ, kdy by přišel rovnou jako seznam.
        surove_nazvy = header.split(",") if isinstance(header, str) else header

        # .strip() ořeže případné mezery kolem názvů sloupců.
        sloupce = [s.strip() for s in surove_nazvy]

        # Slepí poziční seznamy s názvy sloupců -> tabulka 545 x 22.
        return pd.DataFrame(uzel["values"], columns=sloupce)

    # --- varianta a): JSON je rovnou seznam slovníků ---
    if isinstance(syrovy, list):
        return pd.DataFrame(syrovy)

    # --- varianta a) schovaná o úroveň níž: {"neco": [{...}, {...}]} ---
    for hodnota in (syrovy.values() if isinstance(syrovy, dict) else []):
        # Zajímá nás jen neprázdný seznam, jehož první prvek je slovník.
        if isinstance(hodnota, list) and hodnota and isinstance(hodnota[0], dict):
            return pd.DataFrame(hodnota)

    # Radši se zastavíme, než abychom vrátili prázdnou tabulku, která by
    # dál v programu vypadala jako platný (ale prázdný) výsledek.
    raise ValueError(
        "Nepoznávám strukturu katalogu. Spusť skript s --inspect a pošli mi výpis."
    )


def _najdi_datacollection(uzel):
    """
    Rekurzivně prolézá strom JSONu a vrátí první slovník, který má zároveň
    klíč 'header' i 'values'.

    Podtržítko na začátku názvu je dohoda mezi programátory: tohle je vnitřní
    pomocná funkce, zvenku ji nevolej. Python to nijak nevynucuje.

    Rekurze = funkce volá sama sebe. Logika je: "jsi to ty? vrať se.
    nejsi? polož stejnou otázku každému svému potomkovi."

    Píšeme to takhle místo natvrdo `syrovy["data"]["data"]`, aby to fungovalo
    i kdyby ČHMÚ přidalo nebo ubralo obalovou úroveň.
    """
    if isinstance(uzel, dict):
        # Podmínka konce rekurze: tenhle slovník je ten hledaný.
        if "header" in uzel and "values" in uzel:
            return uzel

        # Jinak se zeptáme každé hodnoty ve slovníku.
        for hodnota in uzel.values():
            nalez = _najdi_datacollection(hodnota)
            if nalez is not None:   # našel potomek? hned to posíláme výš
                return nalez

    elif isinstance(uzel, list):
        # U seznamu se ptáme každé položky.
        for polozka in uzel:
            nalez = _najdi_datacollection(polozka)
            if nalez is not None:
                return nalez

    # Ani tenhle uzel, ani nikdo pod ním. None znamená "nenašel jsem".
    return None


def najdi_sloupec(df: pd.DataFrame, kandidati: list[str]) -> str | None:
    """
    Najde v tabulce sloupec podle seznamu obvyklých názvů, bez ohledu na
    velikost písmen. Vrátí skutečný název sloupce, nebo None.

    Existuje proto, aby skript přežil, kdyby ČHMÚ sloupec přejmenovalo —
    seznam kandidátů je seřazený podle pravděpodobnosti.
    """
    # Slovník {NÁZEV VELKÝMI: původní název}, abychom mohli hledat
    # bez ohledu na velikost písmen a vrátit přitom původní podobu.
    mapa = {s.upper(): s for s in df.columns}

    for kandidat in kandidati:
        if kandidat.upper() in mapa:
            return mapa[kandidat.upper()]   # první nalezený vyhrává

    return None


# ---------------------------------------------------------------------------
# 2) Prostorový průnik
# ---------------------------------------------------------------------------

def vymez(katalog: pd.DataFrame, povodi: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """
    Z katalogu vybere stanice, jejichž souřadnice leží uvnitř některého
    z polygonů povodí. Vrátí tabulku stanic doplněnou o atributy polygonu.
    """
    # --- 1. Najdeme sloupce se souřadnicemi ---------------------------------
    # GEOGR1 = zeměpisná šířka, GEOGR2 = délka (ověřeno na meta1 z 17. 9. 2026:
    # GEOGR1 je v rozsahu 48,6–51,0 a GEOGR2 v 12,4–18,8, což odpovídá ČR).
    sl_lat = najdi_sloupec(katalog, ["GEOGR1", "LAT", "LATITUDE", "GPS_LAT", "Y"])
    sl_lon = najdi_sloupec(katalog, ["GEOGR2", "LON", "LONG", "LONGITUDE", "GPS_LON", "X"])

    if not sl_lat or not sl_lon:
        # Do hlášky dáváme seznam dostupných sloupců, aby bylo hned vidět,
        # co v souboru doopravdy je, a nemuselo se to dohledávat.
        raise ValueError(
            f"Nenašel jsem sloupce se souřadnicemi. Dostupné: {list(katalog.columns)}"
        )

    # --- 2. Vyčistíme souřadnice --------------------------------------------
    # V JSONu můžou souřadnice přijít jako text, prázdný řetězec nebo null.
    # errors="coerce" znamená: co nejde převést na číslo, nahraď NaN
    # (Not a Number) místo toho, abys spadl.
    katalog[sl_lat] = pd.to_numeric(katalog[sl_lat], errors="coerce")
    katalog[sl_lon] = pd.to_numeric(katalog[sl_lon], errors="coerce")

    # .isna() nevrací jedno True/False, ale CELÝ SLOUPEC pravdivostních hodnot,
    # jednu pro každý řádek. Svislítko | je "nebo" po prvcích.
    bez_souradnic = katalog[sl_lat].isna() | katalog[sl_lon].isna()

    if bez_souradnic.any():          # .any() = je aspoň jedno True?
        print(f"  ! {bez_souradnic.sum()} stanic nemá souřadnice, vynechávám je")
        # Vlnovka ~ je negace masky; katalog[maska] vybere odpovídající řádky.
        # Čte se: "nech jen řádky, které NEjsou bez souřadnic".
        katalog = katalog[~bez_souradnic]

    # --- 3. Z dvojic čísel uděláme body -------------------------------------
    # zip spáruje oba sloupce po dvojicích, comprehension z každé udělá bod.
    #
    # POZOR: Point bere souřadnice v pořadí x, y — tedy NEJDŘÍV DÉLKU,
    # pak šířku. Lidé i ČHMÚ píšou opačně ("50,7 N, 15,6 E"). Kdyby se to
    # prohodilo, body skončí u Somálska a výsledek bude prázdný bez chyby.
    stanice = gpd.GeoDataFrame(
        katalog.copy(),   # .copy() = pracujeme na vlastní kopii, ne na vstupu
        geometry=[Point(lon, lat) for lon, lat in zip(katalog[sl_lon], katalog[sl_lat])],
        crs="EPSG:4326",  # jen ŠTÍTEK "tahle čísla jsou WGS-84", nic nepřepočítává
    )

    # --- 4. Srovnáme souřadnicové systémy -----------------------------------
    # PAST (kvalita-dat.md, D1): některé vrstvy rozvodnic jsou v EPSG:3035,
    # kde jsou souřadnice v metrech (čísla řádu milionů), kdežto stanice jsou
    # ve stupních. Bez převodu `within` nespadne — jen na všechno odpoví False.
    if povodi.crs is None:
        raise ValueError("Vrstva rozvodnic nemá určený souřadnicový systém.")

    if stanice.crs != povodi.crs:
        print(f"  převádím stanice z {stanice.crs.to_string()} do {povodi.crs.to_string()}")
        # Na rozdíl od crs= výše tohle čísla SKUTEČNĚ přepočítá.
        stanice = stanice.to_crs(povodi.crs)

    # --- 5. Samotný průnik ---------------------------------------------------
    # sjoin = spatial join. Funguje jako JOIN v SQL, jen se nespojuje podle
    # shody klíče, ale podle polohy.
    #   predicate="within" — podmínkou je "bod leží uvnitř polygonu"
    #   how="inner"        — ponech jen stanice, ke kterým se polygon našel
    return gpd.sjoin(stanice, povodi, how="inner", predicate="within")


# ---------------------------------------------------------------------------
# 3) Export do Excelu
# ---------------------------------------------------------------------------

def uloz_xlsx(df: pd.DataFrame, cesta: Path) -> None:
    """
    Zapíše tabulku rovnou do .xlsx.

    PROČ TAKHLE a ne přes ruční otevření CSV v Excelu:
    CSV je prostý text a Excel při jeho otevírání *hádá*, co která hodnota
    znamená. Hodnotu `2-01` si vyloží jako datum 2. ledna a kód stanice
    `001000` jako číslo 1000 bez vedoucích nul. Data se tím nenávratně mění.

    Soubor .xlsx naproti tomu nese u každé buňky i její typ. Když sem
    zapíšeme text, Excel ho jako text i přečte a nic nepřevádí.
    """
    # Zahodíme technické sloupce. Podmínka `if s in df.columns` ošetří případ,
    # že některý z nich ve vstupu není — drop by jinak spadl.
    tabulka = df.drop(columns=[s for s in SLOUPCE_PRYC if s in df.columns])

    # Přejmenování na čitelné hlavičky. rename projde jen klíče, které existují,
    # takže nevadí, že HLAVICKY_XLSX nepokrývá všechny sloupce.
    tabulka = tabulka.rename(columns=HLAVICKY_XLSX)

    # ExcelWriter jako kontextový manažer (with ...): po opuštění bloku se
    # soubor sám korektně uzavře i v případě chyby.
    with pd.ExcelWriter(cesta, engine="openpyxl") as writer:
        # index=False = nepřidávej sloupec s pořadovým číslem řádku.
        tabulka.to_excel(writer, sheet_name="Stanice", index=False)

        # Sáhneme na hotový list, abychom doladili vzhled.
        list_ = writer.sheets["Stanice"]

        # Zmrazí vše nad buňkou A2, tedy řádek se záhlavím.
        list_.freeze_panes = "A2"

        # Zapne filtrovací šipky nad celou vyplněnou oblastí.
        list_.auto_filter.ref = list_.dimensions

        # Šířka sloupců podle nejdelší hodnoty.
        for i, nazev in enumerate(tabulka.columns, start=1):   # start=1: Excel počítá od 1
            # Měříme jen prvních 200 řádků — na odhad to stačí a je to rychlé.
            nejdelsi = max(
                [len(str(nazev))] + [len(str(v)) for v in tabulka[nazev].head(200)]
            )
            # column_letter převede číslo sloupce na písmeno (1 -> "A").
            # +2 je rezerva na okraje, min(..., 40) strop, ať sloupec nepřeteče.
            list_.column_dimensions[
                list_.cell(row=1, column=i).column_letter
            ].width = min(nejdelsi + 2, 40)


# ---------------------------------------------------------------------------
# 4) Režim --inspect: neurčuje nic, jen ukáže, co v souborech je
# ---------------------------------------------------------------------------

def inspect() -> None:
    """
    Vypíše strukturu obou vstupních souborů a skončí.

    Existuje proto, že názvy sloupců se u různých verzí dat liší a hádat je
    je horší než se zeptat dat. Používej při každém problému jako první krok.
    """
    print("=" * 70)
    print("KATALOG STANIC:", KATALOG)
    print("=" * 70)

    if KATALOG.exists():
        katalog = nacti_katalog(KATALOG)
        print(f"řádků: {len(katalog)}")
        print(f"sloupce: {list(katalog.columns)}")
        print("\nprvní dva záznamy:")
        # .to_string() vypíše tabulku celou; bez něj ji pandas zkracuje tečkami.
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
        print(f"CRS: {povodi.crs}")           # souřadnicový systém vrstvy
        print(f"sloupce: {list(povodi.columns)}")
        print("\nprvních pět záznamů (bez geometrie):")
        # Geometrii vynecháváme — je to tisíce souřadnic a výpis by zahltila.
        print(povodi.drop(columns="geometry").head().to_string())
    else:
        print("!! soubor neexistuje")

    print("\nPošli mi tenhle výpis, když něco nesedí.")


# ---------------------------------------------------------------------------
# 5) Řízení běhu
# ---------------------------------------------------------------------------

def main() -> int:
    """
    Scénář celého skriptu: v jakém pořadí se volají ostatní funkce a co se
    stane s jejich výsledkem. Sama nic nepočítá.

    Vrací návratový kód: 0 = úspěch, 1 = chyba (unixová konvence).
    """
    # --- Přepínače z příkazové řádky ----------------------------------------
    # description=__doc__ použije jako nápovědu docstring nahoře v souboru,
    # takže `--help` vypíše něco smysluplného a nepíšeme to dvakrát.
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--inspect",
        action="store_true",   # přepínač bez hodnoty: buď tam je, nebo není
        help="jen vypsat strukturu obou souborů a skončit",
    )
    args = parser.parse_args()

    if args.inspect:
        inspect()
        return 0   # return ukončí celou funkci main, zbytek se neprovede

    # --- Načtení vstupů ------------------------------------------------------
    print("Načítám katalog stanic…")
    katalog = nacti_katalog(KATALOG)
    print(f"  {len(katalog)} stanic celkem")

    print("Načítám rozvodnice…")
    povodi = gpd.read_file(ROZVODNICE)   # geopandas si poradí s GeoJSONem i shapefilem
    print(f"  {len(povodi)} polygonů, CRS {povodi.crs}")

    # --- Volitelné zúžení vrstvy na povodí Odry -----------------------------
    # SLOUPEC_CHP je None, a None se v podmínce chová jako nepravda,
    # takže se celý blok přeskočí. Ožije, až se do konstanty něco doplní.
    if SLOUPEC_CHP:
        pred = len(povodi)
        povodi = povodi[
            povodi[SLOUPEC_CHP]
            .astype(str)                        # pro jistotu na text
            .str.startswith(PREFIX_ODRA)        # maska True/False pro každý řádek
        ]
        print(f"  filtr {SLOUPEC_CHP} začíná na '{PREFIX_ODRA}': {pred} -> {len(povodi)}")

        if povodi.empty:
            print("!! Filtr nevybral žádný polygon. Zkontroluj SLOUPEC_CHP a PREFIX_ODRA.")
            return 1

    # --- Výpočet -------------------------------------------------------------
    print("Počítám průnik…")
    vysledek = vymez(katalog, povodi)

    # --- Kontroly ------------------------------------------------------------
    # Nejdůležitější část skriptu. Prostorové operace při chybě obvykle
    # NESPADNOU — vrátí prázdno, které vypadá jako platná odpověď.
    pocet = len(vysledek)
    print(f"\nVYBRÁNO: {pocet} stanic z {len(katalog)}")

    if pocet == 0:
        print("!! ŽÁDNÁ stanice. Nejpravděpodobnější příčina je špatný souřadnicový")
        print("   systém nebo prohozené zeměpisné šířky a délky. Spusť --inspect.")
        return 1

    if pocet == len(katalog):
        print("!! VŠECHNY stanice. Polygon je nejspíš moc velký nebo filtr nevybral nic.")
        return 1

    # Řetězené porovnání a <= x <= b je pythonská zkratka; v C ani Javě to
    # takhle napsat nejde. Tahle kontrola jen varuje, běh nepřerušuje.
    if not (OCEKAVANO_MIN <= pocet <= OCEKAVANO_MAX):
        print(f"!! Počet je mimo očekávaný rozsah {OCEKAVANO_MIN}–{OCEKAVANO_MAX}.")
        print("   Nemusí to být chyba, ale podívej se na výsledek na mapě.")

    # --- Odvození dílčího povodí ---------------------------------------------
    # Podmínka `in vysledek.columns` je pojistka: kdyby sloupec chyběl,
    # přístup k němu by skript shodil.
    if SLOUPEC_CHP2 in vysledek.columns:
        vysledek["sub_basin"] = (          # přiřazení do neexistujícího sloupce ho vytvoří
            vysledek[SLOUPEC_CHP2]
            .map(DILCI_POVODI)             # překlad podle slovníku: "2-01" -> "horni-odra"
            .fillna("?")                   # co se přeložit nedalo, dostane otazník
        )
        print("\nRozdělení podle dílčího povodí:")
        # value_counts() spočítá, kolikrát se která hodnota vyskytla.
        print(vysledek["sub_basin"].value_counts().to_string())

        if (vysledek["sub_basin"] == "?").any():
            print("!! Některé polygony mají kód mimo DILCI_POVODI — doplň mapování.")

    if SLOUPEC_NAZEV_POVODI in vysledek.columns:
        print("\nRozdělení podle povodí II. řádu:")
        print(vysledek[SLOUPEC_NAZEV_POVODI].value_counts().to_string())

    # --- Zápis výstupů -------------------------------------------------------
    # parents=True vyrobí i mezilehlé složky, exist_ok=True nevadí, když už je.
    VYSTUP.parent.mkdir(parents=True, exist_ok=True)

    # Geometrii do tabulkových výstupů nedáváme — je to tisíce souřadnic.
    bez_geometrie = vysledek.drop(columns="geometry")

    # CSV = strojový výstup pro další kroky pipeline. NEOTVÍRAT v Excelu
    # a hlavně z něj v Excelu neukládat — viz kvalita-dat.md, nález D4.
    # utf-8-sig přidá na začátek značku, bez které Excel rozsype diakritiku.
    bez_geometrie.to_csv(VYSTUP, index=False, encoding="utf-8-sig")
    print(f"\nZapsáno do {VYSTUP}")

    # XLSX = tabulka pro lidi.
    try:
        uloz_xlsx(bez_geometrie, VYSTUP_XLSX)
        print(f"Zapsáno do {VYSTUP_XLSX}")
    except ImportError:
        # Chybějící openpyxl není důvod zahodit celý běh — CSV už je zapsané.
        print("!! Pro zápis .xlsx chybí knihovna openpyxl: pip install openpyxl")

    # --- Ukázka na závěr -----------------------------------------------------
    sl_nazev = najdi_sloupec(vysledek, ["STATION_NAME", "NAME", "NAZEV"])
    sl_tok = najdi_sloupec(vysledek, ["STREAM_NAME", "TOK"])

    if sl_nazev and sl_tok:
        print("\nUkázka:")
        # Dvojité hranaté závorky = výběr více sloupců najednou.
        print(vysledek[[sl_nazev, sl_tok]].head(10).to_string(index=False))

    return 0


# Podmínka znamená "spouštím se přímo, ne jako importovaný modul". Díky ní
# se při `from vymez_povodi import nacti_katalog` nespustí celý výpočet.
if __name__ == "__main__":
    # sys.exit předá návratovou hodnotu operačnímu systému,
    # takže v PowerShellu jde po běhu zkontrolovat $LASTEXITCODE.
    sys.exit(main())