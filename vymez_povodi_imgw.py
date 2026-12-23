# Vymezení polských stanic IMGW v povodí Odry a jejich rozdělení do dílčích povodí podle HydroBASINS.
# Spouští se ručně, třeba když IMGW přidá nebo zruší stanice nebo když se mají změnit dílčí povodí:
#   python vymez_povodi_imgw.py                   seznam stanic stáhne z API IMGW (jeden dotaz, asi 0,5 MB)
#   python vymez_povodi_imgw.py --seznam X.json   použije uloženou odpověď https://danepubliczne.imgw.pl/api/data/hydro/
#   python vymez_povodi_imgw.py --nanecisto       jen vypíše výsledek, nic nezapíše
#   python vymez_povodi_imgw.py --jen-obrysy      jen znovu vygeneruje obrysy dílčích povodí (seznam stanic nemění)
# Výstup data/stanice_imgw.csv čte stahování (backend/pipeline/imgw.py). Obrysy dílčích povodí pro mapu
# a analýzu ve webu se zapíšou do frontend/data/povodi_imgw.geojson (bez české části povodí, kterou kreslí
# rozvodnice ČHMÚ).
#
# Vstupy:
#   data/hydrobasins/hybas_eu_lev07_v1c.shp    HydroBASINS v1c pro Evropu, úroveň 7 (stáhnout ručně, viz README)
#   data/povodi_imgw.csv                       dílčí povodí: kód, název a jednotky HydroBASINS (PFAF_ID)
#   data/stanice_imgw_rucne.csv                ruční opravy: ústí Odry, stanice bez souřadnic, chyby u rozvodnice
#   frontend/data/povodi.geojson               obrysy českých povodí (ČHMÚ), odečtou se od polských
# Polygony HydroBASINS ani obrysy z nich odvozené do Gitu nepatří (licence HydroSHEDS nedovoluje šířit data
# samostatně). Obrysy pro kontrolu (data/obrysy_povodi_imgw.geojson) i pro web (frontend/data/povodi_imgw.geojson)
# si proto každý vygeneruje sám a .gitignore je vynechává.

import argparse
import csv
import io
import json
import math
import re
import sys
from pathlib import Path

DEFINICE = Path("data/povodi_imgw.csv")
RUCNE = Path("data/stanice_imgw_rucne.csv")
VYSTUP = Path("data/stanice_imgw.csv")
HYDROBASINS = Path("data/hydrobasins/hybas_eu_lev07_v1c.shp")
OBRYSY = Path("data/obrysy_povodi_imgw.geojson")
OBRYSY_MAPY = Path("frontend/data/povodi_imgw.geojson")
CESKA_POVODI = Path("frontend/data/povodi.geojson")

ODRA = "2422"                       # Pfafstetterův kód povodí Odry v HydroBASINS (od úrovně 4)
METRICKY_CRS = "EPSG:3035"          # pro vzdálenosti v metrech
KONTROLA_M = 1000                   # stanice blíž hranici svého dílčího povodí se vypíšou ke kontrole
VYRADIT = "-"                       # ruční oprava: stanice se nestahuje, i když leží v povodí
VZOR_KODU = re.compile(r"PL-\d{2}", re.ASCII)
SLOUPCE_VYSTUPU = ["id_stacji", "povodi", "nazev", "tok", "poznamka"]

TOLERANCE = 0.002        # zjednodušení obrysů ve stupních (~150-220 m)
DESETINNYCH_MIST = 5     # ~1 m

# obrysy pro web: odečtou se česká povodí ČHMÚ, zbytky užší než 2 × OTEVRENI_M podél české hranice (rozvodnice
# HydroBASINS a ČHMÚ se o kousek liší) a samostatné kousky menší než MIN_CAST_KM2 se zahodí
TOLERANCE_MAPY_M = 200
OTEVRENI_M = 150
MIN_CAST_KM2 = 3
DESETINNYCH_MIST_MAPY = 4   # ~10 m


class ChybaVstupu(Exception):
    pass


def _nacti_csv(cesta: Path, nutne: list[str]) -> list[tuple[int, dict]]:
    try:
        with open(cesta, encoding="utf-8-sig", newline="") as soubor:
            ctenar = csv.DictReader(soubor)
            sloupce = ctenar.fieldnames or []
            for nutny in nutne:
                if nutny not in sloupce:
                    raise ChybaVstupu(f"{cesta}: v hlavičce chybí sloupec {nutny} (hlavička: {sloupce}). "
                                      "Pokud soubor uložil Excel, mohl změnit oddělovače.")
            return [(ctenar.line_num, {klic: (hodnota or "") for klic, hodnota in radek.items() if klic})
                    for radek in ctenar]
    except FileNotFoundError:
        raise ChybaVstupu(f"{cesta} neexistuje") from None
    except UnicodeDecodeError as chyba:
        raise ChybaVstupu(f"{cesta}: soubor není v kódování UTF-8 ({chyba})") from None
    except csv.Error as chyba:
        raise ChybaVstupu(f"{cesta}: soubor není platné CSV ({chyba})") from None


# Dílčí povodí: kód PL-01 až PL-99, název a jednotky HydroBASINS (začátky PFAF_ID oddělené mezerou).
# Stanice patří do povodí, jehož jednotka má s PFAF_ID stanice nejdelší společný začátek, takže jde
# z většího povodí vyčlenit menší (např. 242229 a 2422292). Povodí bez jednotek se plní jen ručně.
def nacti_definice(cesta: Path = DEFINICE) -> list[dict]:
    definice = []
    jednotky = {}
    for radek_cislo, radek in _nacti_csv(cesta, ["kod", "nazev", "hydrobasins"]):
        kde = f"{cesta}, řádek č. {radek_cislo}"
        kod = radek["kod"].strip()
        if not VZOR_KODU.fullmatch(kod):
            raise ChybaVstupu(f"{kde}: kód {kod!r} má mít tvar PL-01")
        if any(d["kod"] == kod for d in definice):
            raise ChybaVstupu(f"{kde}: kód {kod} je v souboru podruhé")
        predpony = radek["hydrobasins"].split()
        for predpona in predpony:
            if not (predpona.isascii() and predpona.isdigit() and predpona.startswith(ODRA)):
                raise ChybaVstupu(f"{kde}: jednotka {predpona!r} má být PFAF_ID HydroBASINS z povodí Odry "
                                  f"(číslo začínající {ODRA})")
            if predpona in jednotky:
                raise ChybaVstupu(f"{kde}: jednotka {predpona} už patří do povodí {jednotky[predpona]}")
            jednotky[predpona] = kod
        nazev = radek["nazev"].strip()
        if not nazev:
            raise ChybaVstupu(f"{kde}: povodí {kod} nemá název")
        definice.append({"kod": kod, "nazev": nazev, "nazev_pl": radek.get("nazev_pl", "").strip(),
                         "predpony": predpony})
    if not definice:
        raise ChybaVstupu(f"{cesta}: v souboru není žádné povodí")
    return definice


def povodi_jednotky(pfaf: str, definice: list[dict]) -> str | None:
    nejlepsi, delka = None, 0
    for povodi in definice:
        for predpona in povodi["predpony"]:
            if pfaf.startswith(predpona) and len(predpona) > delka:
                nejlepsi, delka = povodi["kod"], len(predpona)
    return nejlepsi


# Ruční opravy: id_stacji -> kód povodí, nebo "-" pro vyřazení. Mají přednost před výpočtem.
def nacti_rucne(cesta: Path, definice: list[dict]) -> dict[str, dict]:
    kody = {povodi["kod"] for povodi in definice}
    rucne = {}
    for radek_cislo, radek in _nacti_csv(cesta, ["id_stacji", "povodi"]):
        kde = f"{cesta}, řádek č. {radek_cislo}"
        cislo = radek["id_stacji"].strip()
        if not cislo or cislo.startswith("#"):
            continue
        if not (cislo.isascii() and cislo.isdigit()):
            raise ChybaVstupu(f"{kde}: id_stacji {cislo!r} má být číslo stanice IMGW (např. 149180020)")
        if cislo in rucne:
            raise ChybaVstupu(f"{kde}: stanice {cislo} je v souboru podruhé")
        povodi = radek["povodi"].strip()
        if povodi != VYRADIT and povodi not in kody:
            raise ChybaVstupu(f"{kde}: povodí {povodi!r} není v {DEFINICE} (stanici vyřadí znak {VYRADIT})")
        rucne[cislo] = {"povodi": None if povodi == VYRADIT else povodi, "duvod": radek.get("duvod", "").strip()}
    return rucne


# Celý seznam stanic z API IMGW (pole záznamů). Souřadnice 0, 0 znamenají, že je IMGW nemá.
def nacti_stanice(zdroj: str | None = None) -> list[dict]:
    if zdroj:
        try:
            data = json.loads(Path(zdroj).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as chyba:
            raise ChybaVstupu(f"{zdroj}: soubor nejde přečíst jako JSON ({chyba})") from None
    else:
        from backend.pipeline import fetch, imgw
        try:
            data = fetch.json_z_adresy(imgw.ADRESA)
        except fetch.ChybaStahovani as chyba:
            raise ChybaVstupu(f"seznam stanic IMGW nejde stáhnout: {chyba}") from None
    if not isinstance(data, list):
        raise ChybaVstupu("seznam stanic IMGW má být pole záznamů (odpověď "
                          "https://danepubliczne.imgw.pl/api/data/hydro/), je to " + type(data).__name__)
    stanice = []
    videne = set()
    for poradi, zaznam in enumerate(data, start=1):
        if not isinstance(zaznam, dict) or "id_stacji" not in zaznam:
            raise ChybaVstupu(f"záznam č. {poradi} v seznamu IMGW nemá id_stacji")
        cislo = str(zaznam["id_stacji"]).strip()
        if cislo in videne:
            print(f"  ! stanice {cislo} je v seznamu IMGW podruhé, platí první záznam")
            continue
        videne.add(cislo)
        lat, lon = souradnice(zaznam.get("lat"), zaznam.get("lon"))
        stanice.append({"id": cislo, "nazev": _text(zaznam.get("stacja")), "tok": _text(zaznam.get("rzeka")),
                        "km": _cislo(zaznam.get("kilometr_biegu_rzeki")), "lat": lat, "lon": lon})
    return stanice


def souradnice(lat, lon) -> tuple:
    lat, lon = _cislo(lat), _cislo(lon)
    if lat is None or lon is None or (lat == 0 and lon == 0) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None, None
    return lat, lon


def _cislo(hodnota) -> float | None:
    if hodnota is None or isinstance(hodnota, bool):
        return None
    try:
        cislo = float(str(hodnota).strip())
    except ValueError:
        return None
    return cislo if math.isfinite(cislo) else None


def _text(hodnota) -> str:
    return "" if hodnota is None else str(hodnota).strip()


def nacti_jednotky(cesta: Path = HYDROBASINS):
    import geopandas as gpd

    if not cesta.exists():
        raise ChybaVstupu(f"{cesta} neexistuje. Vrstvu HydroBASINS pro Evropu je potřeba stáhnout ručně "
                          "(postup je v README v oddílu Polská data IMGW).")
    vrstva = gpd.read_file(cesta)   # celá Evropa úrovně 7 je asi 8 000 jednotek, čte se pod sekundu
    if "PFAF_ID" not in vrstva.columns:
        raise ChybaVstupu(f"{cesta}: vrstva nemá sloupec PFAF_ID, není to HydroBASINS")
    if vrstva.crs is None:
        raise ChybaVstupu(f"{cesta}: vrstva nemá určený souřadnicový systém")
    vrstva["pfaf"] = vrstva["PFAF_ID"].astype("int64").astype(str)
    vrstva = vrstva[vrstva["pfaf"].str.startswith(ODRA)]
    if vrstva.empty:
        raise ChybaVstupu(f"{cesta}: ve vrstvě není povodí Odry (PFAF_ID {ODRA}…), je to HydroBASINS pro Evropu?")
    return vrstva[["pfaf", "geometry"]].to_crs("EPSG:4326").reset_index(drop=True)


def zkontroluj_pokryti(jednotky, definice: list[dict]) -> list[str]:
    problemy = []
    bez_povodi = sorted(p for p in jednotky["pfaf"] if povodi_jednotky(p, definice) is None)
    if bez_povodi:
        problemy.append(f"jednotky HydroBASINS bez dílčího povodí (stanice v nich se nevyberou): "
                        f"{', '.join(bez_povodi)}")
    for povodi in definice:
        for predpona in povodi["predpony"]:
            if not any(p.startswith(predpona) for p in jednotky["pfaf"]):
                problemy.append(f"jednotka {predpona} ({povodi['kod']}) ve vrstvě není. Má vrstva aspoň úroveň "
                                f"{len(predpona)}?")
    return problemy


# Vrátí {id_stacji: {"pfaf", "povodi", "hranice_m"}} pro stanice uvnitř povodí Odry.
def prirad(stanice: list[dict], jednotky, definice: list[dict]) -> dict[str, dict]:
    import geopandas as gpd
    from shapely.geometry import Point

    s_polohou = [s for s in stanice if s["lat"] is not None]
    if not s_polohou:
        return {}
    body = gpd.GeoDataFrame({"id": [s["id"] for s in s_polohou]},
                            geometry=[Point(s["lon"], s["lat"]) for s in s_polohou], crs="EPSG:4326")
    spojene = gpd.sjoin(body, jednotky, how="inner", predicate="within")

    jednotky = jednotky.assign(povodi=[povodi_jednotky(p, definice) for p in jednotky["pfaf"]])
    obrysy = jednotky[jednotky["povodi"].notna()].dissolve(by="povodi").to_crs(METRICKY_CRS)
    hranice = {kod: tvar.boundary for kod, tvar in obrysy.geometry.items()}
    body_m = dict(zip(body["id"], body.to_crs(METRICKY_CRS).geometry))

    vysledek = {}
    for _, radek in spojene.sort_values("index_right").iterrows():
        cislo = radek["id"]
        if cislo in vysledek:
            continue   # bod na hraně dvou jednotek, platí první
        kod = povodi_jednotky(radek["pfaf"], definice)
        vzdalenost = round(hranice[kod].distance(body_m[cislo])) if kod in hranice else None
        vysledek[cislo] = {"pfaf": radek["pfaf"], "povodi": kod, "hranice_m": vzdalenost}
    return vysledek


# Seznam stanic ke stahování seřazený podle povodí, toku a kilometru (od pramene k ústí).
# Poznámka je důvod ruční opravy, jinak zůstává poznámka z dosavadního seznamu.
def sestav(stanice: list[dict], prirazeni: dict, rucne: dict, definice: list[dict],
           vypnute: set = frozenset(), poznamky: dict | None = None) -> list[dict]:
    poradi = {povodi["kod"]: i for i, povodi in enumerate(definice)}
    poznamky = poznamky or {}
    radky = []
    for s in stanice:
        if s["id"] in rucne:
            povodi, poznamka = rucne[s["id"]]["povodi"], rucne[s["id"]]["duvod"] or poznamky.get(s["id"], "")
        elif s["id"] in prirazeni:
            povodi, poznamka = prirazeni[s["id"]]["povodi"], poznamky.get(s["id"], "")
        else:
            continue
        if povodi is None:
            continue
        radky.append({"id_stacji": ("#" if s["id"] in vypnute else "") + s["id"], "povodi": povodi,
                      "nazev": s["nazev"], "tok": s["tok"], "poznamka": poznamka, "km": s["km"]})
    radky.sort(key=lambda r: (poradi[r["povodi"]], r["tok"].casefold(), r["km"] is None, -(r["km"] or 0),
                              r["nazev"].casefold(), r["id_stacji"]))
    return radky


# Dosavadní seznam: {id_stacji: povodi} všech stanic včetně vypnutých, stanice vypnuté znakem # (zůstanou
# vypnuté) a {id_stacji: poznámka}. Řádek, který po # nemá číslo stanice, je komentář.
def nacti_dosavadni(cesta: Path = VYSTUP) -> tuple[dict, set, dict]:
    if not cesta.exists():
        return {}, set(), {}
    povodi, vypnute, poznamky = {}, set(), {}
    for _, radek in _nacti_csv(cesta, ["id_stacji"]):
        cislo = radek["id_stacji"].strip()
        vypnuta = cislo.startswith("#")
        cislo = cislo.lstrip("#").strip()
        if not (cislo.isascii() and cislo.isdigit()):
            continue
        if vypnuta:
            vypnute.add(cislo)
        povodi[cislo] = radek.get("povodi", "").strip() or None
        if radek.get("poznamka", "").strip():
            poznamky[cislo] = radek["poznamka"].strip()
    return povodi, vypnute, poznamky


def porovnej(dosavadni: dict, radky: list[dict]) -> tuple[list, list, list]:
    nove = {r["id_stacji"].lstrip("#"): r["povodi"] for r in radky}
    pribyly = [cislo for cislo in nove if cislo not in dosavadni]
    ubyly = [cislo for cislo in dosavadni if cislo not in nove]
    presunute = [(cislo, dosavadni[cislo], nove[cislo]) for cislo in nove
                 if cislo in dosavadni and dosavadni[cislo] and dosavadni[cislo] != nove[cislo]]
    return pribyly, ubyly, presunute


def jako_csv(radky: list[dict]) -> bytes:
    vystup = io.StringIO(newline="")
    zapisovac = csv.DictWriter(vystup, fieldnames=SLOUPCE_VYSTUPU, lineterminator="\n", extrasaction="ignore")
    zapisovac.writeheader()
    zapisovac.writerows(radky)
    return ("\ufeff" + vystup.getvalue()).encode("utf-8")   # BOM, ať Excel ukáže diakritiku


def _zaokrouhli(souradnice):
    if isinstance(souradnice[0], (int, float)):
        return [round(souradnice[0], DESETINNYCH_MIST), round(souradnice[1], DESETINNYCH_MIST)]
    return [_zaokrouhli(cast) for cast in souradnice]


def obrysy_geojson(jednotky, definice: list[dict]) -> dict:
    nazvy = {povodi["kod"]: povodi["nazev"] for povodi in definice}
    jednotky = jednotky.assign(povodi=[povodi_jednotky(p, definice) for p in jednotky["pfaf"]])
    obrysy = jednotky[jednotky["povodi"].notna()].dissolve(by="povodi", as_index=False)
    obrysy["geometry"] = obrysy.geometry.simplify(TOLERANCE, preserve_topology=True)
    prvky = []
    for prvek in json.loads(obrysy.to_json())["features"]:
        kod = prvek["properties"]["povodi"]
        prvek["geometry"]["coordinates"] = _zaokrouhli(prvek["geometry"]["coordinates"])
        prvky.append({"type": "Feature", "properties": {"kod": kod, "nazev": nazvy[kod]},
                      "geometry": prvek["geometry"]})
    return {"type": "FeatureCollection",
            "zdroj": "odvozeno z HydroBASINS v1c (Lehner a Grill 2013, © World Wildlife Fund, Inc.), "
                     "jen pro vlastní kontrolu, bez souhlasu WWF nešířit",
            "features": prvky}


# Obrysy české části povodí Odry (ČHMÚ) pro odečtení od polských dílčích povodí. Bez souboru vrátí None.
def nacti_ceska_povodi(cesta: Path = CESKA_POVODI):
    import geopandas as gpd

    if not cesta.exists():
        return None
    try:
        vrstva = gpd.read_file(cesta)
    except Exception as chyba:   # pyogrio hlásí poškozený soubor různými výjimkami
        raise ChybaVstupu(f"{cesta}: obrysy českých povodí nejde přečíst ({chyba})") from None
    if vrstva.empty:
        return None
    return (vrstva if vrstva.crs else vrstva.set_crs("EPSG:4326")).to_crs(METRICKY_CRS).geometry


def _polygony(tvar) -> list:
    if tvar is None or tvar.is_empty:
        return []
    if tvar.geom_type == "Polygon":
        return [tvar]
    return [cast for dil in getattr(tvar, "geoms", []) for cast in _polygony(dil)]


# Zahodí úzké zbytky a malé kousky povodí i malé díry, které po odečtení českých povodí zůstanou podél hranice.
def _ocisti(tvar):
    from shapely.geometry import MultiPolygon, Polygon

    minimum = MIN_CAST_KM2 * 1e6
    otevreny = tvar.buffer(-OTEVRENI_M).buffer(OTEVRENI_M).intersection(tvar)
    casti = [Polygon(cast.exterior, [dira for dira in cast.interiors if Polygon(dira).area >= minimum])
             for cast in _polygony(otevreny) if cast.area >= minimum]
    if not casti:
        return None
    return casti[0] if len(casti) == 1 else MultiPolygon(casti)


# Obrysy dílčích povodí pro web: bez české části (tu kreslí rozvodnice ČHMÚ), bez úzkých zbytků podél hranice,
# zjednodušené a s kódem, českým a polským názvem.
def obrysy_mapy(jednotky, definice: list[dict], ceska=None) -> dict:
    from shapely.ops import unary_union

    podle_kodu = {povodi["kod"]: povodi for povodi in definice}
    jednotky = jednotky.assign(povodi=[povodi_jednotky(p, definice) for p in jednotky["pfaf"]])
    obrysy = jednotky[jednotky["povodi"].notna()].dissolve(by="povodi", as_index=False).to_crs(METRICKY_CRS)
    if ceska is not None and len(ceska):
        cesko = unary_union(list(ceska))
        obrysy["geometry"] = obrysy.geometry.difference(cesko)
    obrysy["geometry"] = obrysy.geometry.apply(_ocisti)
    obrysy = obrysy[obrysy.geometry.notna()]
    obrysy["geometry"] = obrysy.geometry.simplify(TOLERANCE_MAPY_M, preserve_topology=True)
    obrysy = obrysy.to_crs("EPSG:4326")
    prvky = []
    for prvek in json.loads(obrysy.to_json())["features"]:
        kod = prvek["properties"]["povodi"]
        souradnice = prvek["geometry"]["coordinates"]
        prvek["geometry"]["coordinates"] = _zaokrouhli_na(souradnice, DESETINNYCH_MIST_MAPY)
        vlastnosti = {"kod": kod, "nazev": podle_kodu[kod]["nazev"], "nazev_pl": podle_kodu[kod]["nazev_pl"]}
        prvky.append({"type": "Feature", "properties": vlastnosti, "geometry": prvek["geometry"]})
    prvky.sort(key=lambda p: p["properties"]["kod"])
    return {"type": "FeatureCollection",
            "zdroj": "odvozeno z HydroBASINS v1c (HydroSHEDS v1, © World Wildlife Fund, Inc.), bez české části povodí "
                     "(rozvodnice ČHMÚ); vygenerováno lokálně skriptem vymez_povodi_imgw.py, bez souhlasu WWF nešířit",
            "features": prvky}


def _zaokrouhli_na(souradnice, mist: int):
    if isinstance(souradnice[0], (int, float)):
        return [round(souradnice[0], mist), round(souradnice[1], mist)]
    return [_zaokrouhli_na(cast, mist) for cast in souradnice]


# Zapíše obrysy pro kontrolu i pro web. Chyba zápisu obrysů nezastaví zbytek (seznam stanic je důležitější).
def zapis_obrysy(jednotky, definice: list[dict], obrysy: Path, obrysy_mapy_cesta: Path, ceska_povodi: Path) -> bool:
    from backend.pipeline import fetch

    v_poradku = True
    try:
        obrysy.parent.mkdir(parents=True, exist_ok=True)
        obsah = json.dumps(obrysy_geojson(jednotky, definice), ensure_ascii=False, separators=(",", ":"))
        fetch.zapis_naraz(str(obrysy), obsah.encode("utf-8"))
        print(f"Obrysy dílčích povodí pro kontrolu: {obrysy} (odvozené z HydroBASINS, do Gitu nepatří)")
    except OSError as chyba:
        print(f"! Obrysy pro kontrolu se nezapsaly ({chyba})")
        v_poradku = False
    try:
        ceska = nacti_ceska_povodi(ceska_povodi)
        if ceska is None:
            print(f"! {ceska_povodi} chybí, obrysy pro web budou i přes českou část povodí")
        mapa = obrysy_mapy(jednotky, definice, ceska)
        obrysy_mapy_cesta.parent.mkdir(parents=True, exist_ok=True)
        obsah = json.dumps(mapa, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        fetch.zapis_naraz(str(obrysy_mapy_cesta), obsah)
        print(f"Obrysy dílčích povodí pro web: {obrysy_mapy_cesta} ({len(mapa['features'])} povodí, "
              f"{len(obsah) / 1024:.0f} kB, do Gitu nepatří)")
    except (OSError, ChybaVstupu) as chyba:
        print(f"! Obrysy pro web se nezapsaly ({chyba})")
        v_poradku = False
    return v_poradku


def main(argumenty: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Vybere stanice IMGW v povodí Odry a rozdělí je do dílčích povodí podle HydroBASINS.")
    parser.add_argument("--seznam", metavar="SOUBOR",
                        help="uložená odpověď API IMGW (jinak se seznam stáhne)")
    parser.add_argument("--hydrobasins", metavar="CESTA", type=Path, default=HYDROBASINS,
                        help=f"vrstva HydroBASINS (výchozí {HYDROBASINS})")
    parser.add_argument("--vystup", metavar="CESTA", type=Path, default=VYSTUP,
                        help=f"kam zapsat seznam stanic (výchozí {VYSTUP})")
    parser.add_argument("--obrysy", metavar="CESTA", type=Path, default=OBRYSY,
                        help=f"kam zapsat obrysy dílčích povodí pro kontrolu (výchozí {OBRYSY})")
    parser.add_argument("--obrysy-mapy", metavar="CESTA", type=Path, default=OBRYSY_MAPY,
                        help=f"kam zapsat obrysy dílčích povodí pro web (výchozí {OBRYSY_MAPY})")
    parser.add_argument("--ceska-povodi", metavar="CESTA", type=Path, default=CESKA_POVODI,
                        help=f"obrysy českých povodí, které se od polských odečtou (výchozí {CESKA_POVODI})")
    parser.add_argument("--nanecisto", action="store_true", help="jen vypsat výsledek, nic nezapisovat")
    parser.add_argument("--jen-obrysy", action="store_true",
                        help="jen vygenerovat obrysy dílčích povodí, seznam stanic se nestahuje ani nemění")
    args = parser.parse_args(argumenty)
    if args.jen_obrysy and args.nanecisto:
        parser.error("--jen-obrysy a --nanecisto nejde použít zároveň")

    if args.jen_obrysy:
        try:
            definice = nacti_definice(DEFINICE)
            print(f"Načítám HydroBASINS… ({len(definice)} dílčích povodí v {DEFINICE})")
            jednotky = nacti_jednotky(args.hydrobasins)
            for problem in zkontroluj_pokryti(jednotky, definice):
                print(f"  ! {problem}")
        except ChybaVstupu as chyba:
            print(f"CHYBA: {chyba}")
            return 1
        return 0 if zapis_obrysy(jednotky, definice, args.obrysy, args.obrysy_mapy, args.ceska_povodi) else 1

    try:
        print("Načítám dílčí povodí…")
        definice = nacti_definice(DEFINICE)
        print(f"  {len(definice)} povodí ({DEFINICE})")
        rucne = nacti_rucne(RUCNE, definice)
        print(f"  ručních oprav: {len(rucne)} ({RUCNE})")

        print("Načítám seznam stanic IMGW…")
        stanice = nacti_stanice(args.seznam)
        bez_polohy = [s for s in stanice if s["lat"] is None]
        print(f"  {len(stanice)} stanic, z toho bez souřadnic: {len(bez_polohy)}")

        print("Načítám HydroBASINS…")
        jednotky = nacti_jednotky(args.hydrobasins)
        print(f"  {len(jednotky)} jednotek v povodí Odry")
        for problem in zkontroluj_pokryti(jednotky, definice):
            print(f"  ! {problem}")

        print("Počítám průnik…")
        prirazeni = prirad(stanice, jednotky, definice)
        dosavadni, vypnute, poznamky = nacti_dosavadni(args.vystup)
        radky = sestav(stanice, prirazeni, rucne, definice, vypnute, poznamky)
    except ChybaVstupu as chyba:
        print(f"CHYBA: {chyba}")
        return 1

    if not radky:
        print("!! Nevybrala se ŽÁDNÁ stanice. Je vrstva HydroBASINS pro Evropu a odpovídá seznam stanic IMGW?")
        return 1

    podle_cisla = {s["id"]: s for s in stanice}
    v_povodi = {c for c, p in prirazeni.items() if p["povodi"]}
    pridano = sum(1 for c, r in rucne.items() if r["povodi"] and c not in v_povodi and c in podle_cisla)
    vyrazeno = sum(1 for c, r in rucne.items() if r["povodi"] is None and c in v_povodi)
    print(f"\nVYBRÁNO: {len(radky)} stanic (podle HydroBASINS {len(v_povodi)}, ručně přidáno {pridano}, "
          f"ručně vyřazeno {vyrazeno})")
    for povodi in definice:
        pocet = sum(1 for r in radky if r["povodi"] == povodi["kod"])
        print(f"  {povodi['kod']} {povodi['nazev']}: {pocet}")

    chybi_v_imgw = [c for c, r in rucne.items() if c not in podle_cisla]
    if chybi_v_imgw:
        print(f"\n! Stanice z ručních oprav, které v seznamu IMGW nejsou: {', '.join(chybi_v_imgw)}")
    blizko = sorted((p["hranice_m"], c, p["povodi"]) for c, p in prirazeni.items()
                    if p["povodi"] and p["hranice_m"] is not None and p["hranice_m"] < KONTROLA_M and c not in rucne)
    if blizko:
        print(f"\nKe kontrole (blíž než {KONTROLA_M} m od hranice dílčího povodí, ověř podle toku):")
        for vzdalenost, cislo, kod in blizko:
            s = podle_cisla[cislo]
            print(f"  {kod} {cislo} {s['nazev']} ({s['tok']}): {vzdalenost} m")
    nezarazene = [s for s in bez_polohy if s["id"] not in rucne]
    if nezarazene:
        print(f"\nBez souřadnic a bez ruční opravy, nevybrány ({len(nezarazene)}): "
              + ", ".join(f"{s['id']} {s['nazev']} ({s['tok']})" for s in nezarazene))

    pribyly, ubyly, presunute = porovnej(dosavadni, radky)
    print(f"\nOproti dosavadnímu seznamu: přibylo {len(pribyly)}, ubylo {len(ubyly)}, "
          f"jiné povodí {len(presunute)}")
    for cislo in ubyly:
        s = podle_cisla.get(cislo)
        print(f"  - {cislo} {s['nazev'] + ' (' + s['tok'] + ')' if s else '(v seznamu IMGW už není)'}")
    for cislo, bylo, je in presunute:
        print(f"  ~ {cislo} {podle_cisla[cislo]['nazev']}: {bylo} -> {je}")
    if len(pribyly) <= 30:
        for cislo in pribyly:
            print(f"  + {cislo} {podle_cisla[cislo]['nazev']} ({podle_cisla[cislo]['tok']})")
    if vypnute:
        print(f"  vypnuté znakem # zůstávají vypnuté: {', '.join(sorted(vypnute))}")

    if args.nanecisto:
        print("\nNanečisto, nic se nezapsalo.")
        return 0

    from backend.pipeline import fetch
    args.vystup.parent.mkdir(parents=True, exist_ok=True)
    fetch.zapis_naraz(str(args.vystup), jako_csv(radky))
    print(f"\nZapsáno do {args.vystup}")
    if not zapis_obrysy(jednotky, definice, args.obrysy, args.obrysy_mapy, args.ceska_povodi):
        print("  (seznam stanic je v pořádku, obrysy jde zkusit znovu přes --jen-obrysy)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
