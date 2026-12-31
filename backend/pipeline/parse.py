# Parsování a kontrola vstupních souborů ČHMÚ (JSON data, metadata, charakteristiky, křivky),
# CSV s vymezením povodí a dat IMGW. Pro rychlou kontrolu jde spustit i samostatně z příkazové řádky.

import csv
import gzip
import json
import logging
import math
import re
import sys
import zipfile
import zlib
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

log = logging.getLogger(__name__)

DELKA_CASU = 20   # tvar 2026-09-29T00:10:00Z

SLOUPCE = {
    "ciselnik": ("TSCON_ID", "TSCON_DS", "UNIT_ID", "UNIT_DS"),
    "katalog": ("objID", "DBC", "STATION_NAME", "STREAM_NAME", "GEOGR1", "GEOGR2",
                "SPA_TYP", "ISFORECAST",
                "SPAH_UNIT", "DRYH", "SPA1H", "SPA2H", "SPA3H", "SPA4H",
                "SPAQ_UNIT", "DRYQ", "SPA1Q", "SPA2Q", "SPA3Q", "SPA4Q"),
    "metadata_stanic": ("objID", "PLO_STA", "HLGP4"),
    "vymezeni": ("objID", "chp_2"),
}

NAZVY_DRUHU = {
    "data": "data",
    "ciselnik": "číselník ukazatelů",
    "katalog": "katalog stanic",
    "metadata_stanic": "metadata stanic",
    "vymezeni": "vymezení povodí",
    "charakteristiky": "hydrologické charakteristiky",
    "merna_krivka": "měrná křivka",
    "imgw_hydro": "hydrologická data IMGW",
    "imgw_denni": "denní data IMGW z archivu",
    "imgw_telemetrie": "telemetrie IMGW z archivu",
    "imgw_jevy": "ledové jevy IMGW z archivu",
    "imgw_mesicni": "měsíční charakteristiky IMGW z archivu",
    "imgw_polrocni": "půlroční a roční charakteristiky IMGW z archivu",
    "imgw_komunikat": "denní komunikát IMGW s předpovědí stavů",
    "imgw_komunikaty": "měsíční archiv denních komunikátů IMGW",
    "imgw_vystrahy": "hydrologické výstrahy IMGW",
}

# mapování polí z obalu IMGW (skládá ho imgw.py)
ZDROJ_IMGW = "IMGW-PIB"
PREDPONA_IMGW = "IMGW-"   # prefix station_id (např. IMGW-149180020)
# pole hodnoty -> (tscon_id, pole času, jednotka)
VELICINY_IMGW = {
    "stan_wody": ("H", "stan_wody_data_pomiaru", "CM"),
    "przeplyw": ("Q", "przeplyw_data", "M3_S"),
    "temperatura_wody": ("TH", "temperatura_wody_data_pomiaru", "0C"),
}
# pole IMGW -> sloupec v station / station_imgw
UDAJE_IMGW = {
    "lat": "lat",
    "lon": "lon",
    "kilometr_biegu_rzeki": "river_km",
    "rzedna_zerawodowskazu": "gauge_zero_m",
    "stan_ostrzegawczy": "warning_cm",
    "stan_alarmowy": "alarm_cm",
}
TVAR_CASU_IMGW = "%Y-%m-%d %H:%M:%S"
# původní soubory z archivu IMGW (imgw_archiv.py): denní data za hydrologický rok nebo jeho měsíc, telemetrie za měsíc,
# ledové jevy, měsíční charakteristiky a půlroční a roční charakteristiky (zvlášť H, Q a T) za hydrologický rok
VZOR_DENNI_IMGW = re.compile(r"codz_(\d{4})(?:_(\d{2}))?\.zip", re.ASCII | re.IGNORECASE)
VZOR_TELEMETRIE_IMGW = re.compile(r"Hydro_(\d{4})-(\d{2})\.zip", re.ASCII | re.IGNORECASE)
VZOR_JEVY_IMGW = re.compile(r"zjaw_(\d{4})\.zip", re.ASCII | re.IGNORECASE)
VZOR_MESICNI_IMGW = re.compile(r"mies_(\d{4})\.zip", re.ASCII | re.IGNORECASE)
VZOR_POLROCNI_IMGW = re.compile(r"polr_([HQT])_(\d{4})\.zip", re.ASCII | re.IGNORECASE)
# denní komunikát (imgw_komunikat.py), opravené vydání má za datem "aktualizacja", a jeho měsíční archiv
VZOR_KOMUNIKAT_IMGW = re.compile(r"BIULETYN_CODZIENNY_(\d{4})(\d{2})(\d{2})(\D[^/\\]*)?\.pdf", re.IGNORECASE)
VZOR_KOMUNIKATY_IMGW = re.compile(r"codzienny_(\d{4})-(\d{2})\.tar", re.ASCII | re.IGNORECASE)
REZERVA_HODIN = timedelta(minutes=10)   # tolerance rozchodu hodin mezi měřením a stažením

# výstrahy IMGW uvádějí místní čas a kódy oblastí (hydrografické číslo: 1 Odra, 3 záliv/Dziwna, 2 Visla)
PASMO_IMGW = "Europe/Warsaw"
VZOR_OBLASTI_IMGW = re.compile(r"[A-Z]_[A-Z]_[A-Z]{2}_(\d+)(?:_\w+)?", re.ASCII)
CISLA_POVODI_ODRY = ("1", "3")
BIURO_ODRY = "we Wrocławiu"             # když oblast nemá čitelný kód, rozhodne kancelář pro povodí Odry
SUCHO_IMGW = -1

# charType -> (první sloupec tabulky, cílové char_type v DB), QM nese navíc Qa a Pa
TYPY_CHARAKTERISTIK = {
    "QM": ("m", ("QM", "QA", "PA")),
    "QM_AVG": ("M", ("QM_AVG",)),
    "QM_MIN": ("M", ("QM_MIN",)),
    "QM_MAX": ("M", ("QM_MAX",)),
    "QN": ("n", ("QN",)),
}

TVAR_DATA_KRIVKY = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})")
# hlídá tvar např. "2-01" (Excel z toho po uložení občas udělá datum)
TVAR_CHP_2 = re.compile(r"[0-9]-[0-9]{2}")


class ChybaFormatu(ValueError):
    """Vstupní soubor neodpovídá očekávanému formátu ČHMÚ."""


# Veřejné funkce

def precti(cesta: str) -> dict:
    if cesta.lower().endswith(".csv"):
        return {"druh": "vymezeni", "stanice": precti_vymezeni(cesta)}
    if druh_archivu_imgw(cesta):
        # miliony řádků se nečtou do paměti najednou, zapisuje je imgw_archiv.py po částech
        raise ChybaFormatu(f"{cesta}: soubor z archivu IMGW se zapisuje do databáze příkazem "
                           "python -m backend.pipeline.load nebo při stahování (run --imgw-denni, --imgw-telemetrie, "
                           "--imgw-predpovedi)")
    return rozeber_obsah(nacti_json(cesta), zdroj=cesta)


def rozeber_obsah(data, zdroj: str = "vstup") -> dict:
    druh = urci_druh(data, zdroj)
    if druh == "data":
        return {"druh": "data", "zaznamy": rozeber(data, zdroj=zdroj)}
    if druh == "charakteristiky":
        return rozeber_charakteristiky(data, zdroj=zdroj)
    if druh == "merna_krivka":
        return rozeber_mernou_krivku(data, zdroj=zdroj)
    if druh == "imgw_hydro":
        return rozeber_imgw(data, zdroj=zdroj)
    if druh == "imgw_vystrahy":
        return rozeber_vystrahy(data, zdroj=zdroj)
    return rozeber_metadata(data, zdroj=zdroj)


def druh_souboru(cesta: str) -> str:
    if cesta.lower().endswith(".csv"):
        return "vymezeni"
    return druh_archivu_imgw(cesta) or urci_druh(nacti_json(cesta), cesta)


# rozpozná archiv IMGW podle jména souboru (imgw_denni, imgw_telemetrie, imgw_jevy, ..., jinak None)
def druh_archivu_imgw(cesta: str) -> str | None:
    jmeno = cesta.replace("\\", "/").rsplit("/", 1)[-1]
    for vzor, druh in ((VZOR_DENNI_IMGW, "imgw_denni"), (VZOR_TELEMETRIE_IMGW, "imgw_telemetrie"),
                       (VZOR_JEVY_IMGW, "imgw_jevy"), (VZOR_MESICNI_IMGW, "imgw_mesicni"),
                       (VZOR_POLROCNI_IMGW, "imgw_polrocni"), (VZOR_KOMUNIKAT_IMGW, "imgw_komunikat"),
                       (VZOR_KOMUNIKATY_IMGW, "imgw_komunikaty")):
        if vzor.fullmatch(jmeno):
            return druh
    return None


def precti_soubor(cesta: str) -> list[dict]:
    return rozeber(nacti_json(cesta), zdroj=cesta)


# archiv IMGW (.zip s jedním JSON, starší .gz) čteme rozbalený
def nacti_json(cesta: str):
    try:
        if cesta.lower().endswith(".zip"):
            text = _jediny_soubor_zipu(cesta)
        elif cesta.lower().endswith(".gz"):
            with gzip.open(cesta, "rt", encoding="utf-8-sig") as soubor:
                text = soubor.read()
        else:
            with open(cesta, encoding="utf-8-sig") as soubor:
                text = soubor.read()
    except (gzip.BadGzipFile, zipfile.BadZipFile, EOFError, zlib.error) as chyba:
        raise ChybaFormatu(f"{cesta}: komprimovaný soubor je poškozený nebo neúplný ({chyba})") from chyba
    except UnicodeDecodeError as chyba:
        raise ChybaFormatu(f"{cesta}: není platný JSON v kódování UTF-8 ({chyba})") from chyba
    try:
        return json.loads(text)
    except (ValueError, RecursionError) as chyba:
        raise ChybaFormatu(f"{cesta}: není platný JSON v kódování UTF-8 ({chyba})") from chyba


def _jediny_soubor_zipu(cesta: str) -> str:
    with zipfile.ZipFile(cesta) as archiv:
        jmena = [jmeno for jmeno in archiv.namelist() if not jmeno.endswith("/")]
        if len(jmena) != 1:
            raise ChybaFormatu(f"{cesta}: archiv má obsahovat jeden soubor JSON, obsahuje souborů: {len(jmena)}")
        return archiv.read(jmena[0]).decode("utf-8-sig")


def urci_druh(data, zdroj: str = "vstup") -> str:
    if not isinstance(data, dict):
        raise ChybaFormatu(f"{zdroj}: soubor má být objekt JSON, je to {type(data).__name__}")

    # obal IMGW nemá objID ani datumVytvoreni
    if data.get("zdroj") == ZDROJ_IMGW:
        if data.get("druh") not in ("hydro", "vystrahy"):
            raise ChybaFormatu(f"{zdroj}: neznámý druh dat IMGW {data.get('druh')!r}")
        return f"imgw_{data['druh']}"
    if "objID" in data and "charList" in data:
        return "charakteristiky"
    if "objID" in data and "curveData" in data:
        return "merna_krivka"
    if "objList" in data or "objID" in data:
        return "data"
    if "datumVytvoreni" not in data:
        raise ChybaFormatu(f"{zdroj}: neznámý tvar souboru, klíče na nejvyšší úrovni: {list(data)}")

    sloupce = _hlavicka(_vnitrek_metadat(data, zdroj), zdroj)
    if "TSCON_ID" in sloupce:
        return "ciselnik"
    if "objID" in sloupce and "ISFORECAST" in sloupce:
        return "katalog"
    if "objID" in sloupce and "PLO_STA" in sloupce:
        return "metadata_stanic"
    raise ChybaFormatu(f"{zdroj}: neznámý druh metadat, sloupce v hlavičce: {sloupce}")


def rozeber(data, zdroj: str = "vstup") -> list[dict]:
    zaznamy = []
    for poradi, stanice in enumerate(_najdi_stanice(data, zdroj), start=1):
        station_id = _vezmi(stanice, "objID", f"{zdroj}, stanice č. {poradi}", str)
        kde_stanice = f"{zdroj}, stanice {station_id}"

        for rada in _vezmi(stanice, "tsList", kde_stanice, list):
            tscon_id = _vezmi(rada, "tsConID", kde_stanice, str)
            kde = f"{kde_stanice}, řada {tscon_id}"
            unit = _vezmi(rada, "unit", kde, str)

            dvojice = _precti_hodnoty(_vezmi(rada, "tsData", kde), kde)
            _zkontroluj_opakovane_casy(dvojice, kde)

            for cas, hodnota in dvojice:
                zaznamy.append({
                    "station_id": station_id,
                    "tscon_id": tscon_id,
                    "unit": unit,
                    "ts": cas,
                    "value": hodnota,
                })

    if not zaznamy:
        log.warning(f"{zdroj}: soubor neobsahuje žádné hodnoty")
    return zaznamy


def rozeber_metadata(data, zdroj: str = "vstup") -> dict:
    druh = urci_druh(data, zdroj)
    if druh == "data":
        raise ChybaFormatu(f"{zdroj}: tohle je soubor s daty, ne s metadaty")
    if druh not in SLOUPCE:
        raise ChybaFormatu(f"{zdroj}: tohle je soubor druhu {NAZVY_DRUHU[druh]}, ne s metadaty")
    vytvoreno = _zkontroluj_cas(_vezmi(data, "datumVytvoreni", zdroj), f"{zdroj}, datumVytvoreni")

    sloupce, radky = _tabulka(_vnitrek_metadat(data, zdroj), zdroj)
    for nutny in SLOUPCE[druh]:
        if nutny not in sloupce:
            raise ChybaFormatu(f"{zdroj}: v hlavičce chybí sloupec {nutny}")

    if druh == "ciselnik":
        return {"druh": druh, "vytvoreno": vytvoreno, "ukazatele": _ukazatele(radky, zdroj)}
    if druh == "katalog":
        stanice, limity = _katalog(radky, zdroj)
        return {"druh": druh, "vytvoreno": vytvoreno, "stanice": stanice, "limity": limity}
    return {"druh": druh, "vytvoreno": vytvoreno, "stanice": _metadata_stanic(radky, zdroj)}


def precti_vymezeni(cesta: str) -> list[dict]:
    prirazeni = []
    videne = {}
    try:
        with open(cesta, encoding="utf-8-sig", newline="") as soubor:
            ctenar = csv.DictReader(soubor)
            sloupce = ctenar.fieldnames or []
            for nutny in SLOUPCE["vymezeni"]:
                if nutny not in sloupce:
                    raise ChybaFormatu(
                        f"{cesta}: v hlavičce chybí sloupec {nutny} (hlavička: {sloupce}). "
                        "Je to výstup skriptu vymez_povodi.py? Pokud soubor uložil Excel, "
                        "mohl změnit oddělovače i hodnoty.")

            for radek in ctenar:
                kde = f"{cesta}, řádek č. {ctenar.line_num}"
                station_id = radek["objID"]
                chp_2 = radek["chp_2"]
                if station_id is None or chp_2 is None:
                    raise ChybaFormatu(f"{kde}: řádek je kratší než hlavička")
                station_id = station_id.strip()
                chp_2 = chp_2.strip()
                if not station_id:
                    raise ChybaFormatu(f"{kde}: chybí objID")
                if not TVAR_CHP_2.fullmatch(chp_2):
                    raise ChybaFormatu(
                        f"{kde}: chp_2 '{chp_2}' nemá tvar číslice-pomlčka-dvě číslice (např. 2-01). "
                        "Neotevřel a neuložil soubor Excel?")
                _hlidej_opakovani(videne, station_id, ctenar.line_num, cesta, "stanice")
                prirazeni.append({"station_id": station_id, "chp_2": chp_2})
    except UnicodeDecodeError as chyba:
        raise ChybaFormatu(f"{cesta}: soubor není v kódování UTF-8 ({chyba})") from chyba
    except csv.Error as chyba:
        raise ChybaFormatu(f"{cesta}: soubor není platné CSV ({chyba})") from chyba

    if not prirazeni:
        raise ChybaFormatu(f"{cesta}: soubor vymezení neobsahuje žádnou stanici")
    return prirazeni


def rozeber_charakteristiky(data, zdroj: str = "vstup") -> dict:
    station_id = _text(_vezmi(data, "objID", zdroj), zdroj, "objID")
    kde_stanice = f"{zdroj}, stanice {station_id}"
    radky = []
    typy = []
    videne_typy = {}
    for poradi, polozka in enumerate(_vezmi(data, "charList", kde_stanice, list), start=1):
        char_type = _vezmi(polozka, "charType", f"{kde_stanice}, charakteristika č. {poradi}", str)
        kde = f"{kde_stanice}, charakteristika {char_type}"
        if char_type not in TYPY_CHARAKTERISTIK:
            log.warning(f"{kde}: neznámý typ charakteristiky, parser ho přeskakuje")
            continue
        _hlidej_opakovani(videne_typy, char_type, poradi, kde_stanice, "charakteristika")
        prvni_sloupec, typy_radku = TYPY_CHARAKTERISTIK[char_type]
        obdobi = _obdobi(polozka, kde)

        obal = _vezmi(polozka, "charData", kde, dict)
        if obal.get("type") != "DataCollection":
            raise ChybaFormatu(f"{kde}: charData má neznámý typ {obal.get('type')}")
        sloupce, hodnoty = _tabulka(_vezmi(obal, "data", kde, dict), kde)
        if sloupce != [prvni_sloupec, "Q"]:
            raise ChybaFormatu(f"{kde}: hlavička má být {prvni_sloupec},Q, je {','.join(sloupce)}")

        videne = {}
        for cislo, radek in enumerate(hodnoty, start=1):
            kde_radku = f"{kde}, řádek č. {cislo}"
            param = _parametr(radek[prvni_sloupec], char_type, kde_radku)
            _hlidej_opakovani(videne, param, cislo, kde, f"{prvni_sloupec} =")
            radky.append({"station_id": station_id, "char_type": char_type, "param": param,
                          "value": _cislo(radek["Q"], kde_radku, "Q"), "period": obdobi})
        if char_type == "QM":
            for klic, typ in (("Qa", "QA"), ("Pa", "PA")):
                if klic in polozka:
                    radky.append({"station_id": station_id, "char_type": typ, "param": 0,
                                  "value": _cislo(polozka[klic], kde, klic), "period": obdobi})
        typy.extend(typy_radku)

    if not typy:
        raise ChybaFormatu(f"{kde_stanice}: soubor neobsahuje žádnou známou charakteristiku")
    return {"druh": "charakteristiky", "station_id": station_id, "typy": typy, "radky": radky}


def rozeber_mernou_krivku(data, zdroj: str = "vstup") -> dict:
    station_id = _text(_vezmi(data, "objID", zdroj), zdroj, "objID")
    kde = f"{zdroj}, stanice {station_id}"
    cislo_krivky = _vezmi(data, "curveID", kde)
    if type(cislo_krivky) is int:
        cislo_krivky = str(cislo_krivky)
    cislo_krivky = _text(cislo_krivky, kde, "curveID")

    obal = _vezmi(data, "curveData", kde, dict)
    if obal.get("type") != "DataCollection":
        raise ChybaFormatu(f"{kde}: curveData má neznámý typ {obal.get('type')}")
    sloupce, hodnoty = _tabulka(_vezmi(obal, "data", kde, dict), kde)
    if sloupce != ["H", "Q"]:
        raise ChybaFormatu(f"{kde}: hlavička má být H,Q, je {','.join(sloupce)}")

    body = []
    videne = set()
    opakovane = []
    for cislo, radek in enumerate(hodnoty, start=1):
        kde_bodu = f"{kde}, bod č. {cislo}"
        h = _povinne_cislo(radek["H"], kde_bodu, "H")
        if h in videne:
            opakovane.append(h)
        videne.add(h)
        body.append({"h": h, "q": _cislo(radek["Q"], kde_bodu, "Q")})
    if opakovane:
        log.warning(f"{kde}: opakovaných vodních stavů: {len(opakovane)} (první: {opakovane[0]:g}), platí poslední")
    if not body:
        raise ChybaFormatu(f"{kde}: měrná křivka nemá žádný bod")

    return {
        "druh": "merna_krivka",
        "station_id": station_id,
        "curve_id": cislo_krivky,
        "valid_from": _datum_krivky(data.get("dtFrom"), kde, "dtFrom"),
        "valid_to": _datum_krivky(data.get("dtTo"), kde, "dtTo"),
        "body": body,
    }


def rozeber_imgw(data, zdroj: str = "vstup") -> dict:
    if urci_druh(data, zdroj) != "imgw_hydro":
        raise ChybaFormatu(f"{zdroj}: nejsou to data IMGW")
    stazeno = _zkontroluj_cas(_vezmi(data, "stazeno", zdroj), f"{zdroj}, stazeno")
    chyby = data.get("chyby", [])
    if not isinstance(chyby, list):
        raise ChybaFormatu(f"{zdroj}: klíč 'chyby' má nečekaný typ {type(chyby).__name__}")
    nejpozdeji = (datetime.fromisoformat(stazeno[:-1]) + REZERVA_HODIN).strftime("%Y-%m-%dT%H:%M:%SZ")

    stanice = []
    mereni = []
    videne = {}
    po_stazeni = []
    for poradi, zaznam in enumerate(_vezmi(data, "stanice", zdroj, list), start=1):
        cislo = _vezmi(zaznam, "id_stacji", f"{zdroj}, stanice č. {poradi}", str).strip()
        if not (cislo.isascii() and cislo.isdigit()):
            raise ChybaFormatu(f"{zdroj}, stanice č. {poradi}: id_stacji {cislo!r} není číslo stanice IMGW")
        kde = f"{zdroj}, stanice {cislo}"
        _hlidej_opakovani(videne, cislo, poradi, zdroj, "stanice")
        station_id = PREDPONA_IMGW + cislo

        udaje = {
            "station_id": station_id,
            "dbc": cislo,
            "name": _text(_vezmi(zaznam, "stacja", kde), kde, "stacja"),
            "stream": _volitelny_text(_vezmi(zaznam, "rzeka", kde), kde, "rzeka"),
        }
        for pole, sloupec in UDAJE_IMGW.items():
            udaje[sloupec] = _cislo_imgw(_vezmi(zaznam, pole, kde), kde, pole)
        if udaje["lat"] == 0 and udaje["lon"] == 0:
            udaje["lat"] = udaje["lon"] = None   # IMGW posílá "0", když souřadnice stanice nemá
        stanice.append(udaje)

        for pole, (tscon_id, pole_casu, jednotka) in VELICINY_IMGW.items():
            hodnota = _cislo_imgw(_vezmi(zaznam, pole, kde), kde, pole)
            cas = _vezmi(zaznam, pole_casu, kde)
            if hodnota is None:
                continue
            if cas is None:
                log.warning(f"{kde}: {pole} {hodnota:g} nemá čas měření, nezapíše se")
                continue
            ts = cas_imgw(cas, f"{kde}, {pole_casu}")
            if ts > nejpozdeji:
                po_stazeni.append(f"{cislo} {tscon_id} {ts}")
            mereni.append({"station_id": station_id, "tscon_id": tscon_id, "unit": jednotka,
                           "ts": ts, "value": hodnota})

    if po_stazeni:
        log.warning(f"{zdroj}: hodnot s časem po stažení souboru ({stazeno}): {len(po_stazeni)} (první: "
                    f"{po_stazeni[0]}). Časy IMGW se berou jako UTC, nejsou v místním čase?")
    if not stanice:
        log.warning(f"{zdroj}: soubor neobsahuje žádnou stanici")
    return {"druh": "imgw_hydro", "stazeno": stazeno, "stanice": stanice, "mereni": mereni, "chyby": chyby}


# převod času IMGW bez pásma na UTC ("2026-12-20 13:20:00" -> "2026-12-20T13:20:00Z")
def cas_imgw(text, kde: str) -> str:
    if not isinstance(text, str):
        raise ChybaFormatu(f"{kde}: čas má být text, je to {type(text).__name__}")
    try:
        cas = datetime.strptime(text, TVAR_CASU_IMGW)
    except ValueError:
        raise ChybaFormatu(f"{kde}: čas {text!r} nemá tvar RRRR-MM-DD HH:MM:SS") from None
    # zpětný převod, protože strptime vezme i jednociferné měsíce a hodiny
    if cas.strftime(TVAR_CASU_IMGW) != text:
        raise ChybaFormatu(f"{kde}: čas {text!r} nemá tvar RRRR-MM-DD HH:MM:SS")
    return cas.strftime("%Y-%m-%dT%H:%M:%SZ")


# hydrologické výstrahy IMGW pro povodí Odry (vadná výstraha se přeskočí s varováním)
def rozeber_vystrahy(data, zdroj: str = "vstup") -> dict:
    if urci_druh(data, zdroj) != "imgw_vystrahy":
        raise ChybaFormatu(f"{zdroj}: nejsou to výstrahy IMGW")
    stazeno = _zkontroluj_cas(_vezmi(data, "stazeno", zdroj), f"{zdroj}, stazeno")
    zaznamy = _vezmi(data, "vystrahy", zdroj, list)
    vystrahy, vadne = [], []
    for poradi, zaznam in enumerate(zaznamy, start=1):
        try:
            vystraha = _vystraha(zaznam, f"{zdroj}, výstraha č. {poradi}")
        except ChybaFormatu as chyba:
            vadne.append(str(chyba))
            continue
        if _tyka_se_odry(vystraha):
            vystrahy.append(vystraha)
    if vadne:
        if len(vadne) == len(zaznamy):
            raise ChybaFormatu(f"{zdroj}: žádná z výstrah ({len(zaznamy)}) nejde přečíst, formát se nejspíš změnil "
                               f"(první chyba: {vadne[0]})")
        log.warning(f"{zdroj}: výstrah, které nejdou přečíst: {len(vadne)} (první: {vadne[0]})")
    return {"druh": "imgw_vystrahy", "stazeno": stazeno, "vystrahy": vystrahy, "celkem": len(zaznamy)}


def _vystraha(zaznam, kde: str) -> dict:
    if not isinstance(zaznam, dict):
        raise ChybaFormatu(f"{kde}: má být objekt, je to {type(zaznam).__name__}")
    oblasti = []
    for oblast in _vezmi(zaznam, "obszary", kde, list):
        if not isinstance(oblast, dict):
            raise ChybaFormatu(f"{kde}: oblast má být objekt, je to {type(oblast).__name__}")
        kody = oblast.get("kod_zlewni") or []
        oblasti.append({"wojewodztwo": str(oblast.get("wojewodztwo") or "").strip(),
                        "opis": str(oblast.get("opis") or "").strip(),
                        "kody": [str(kod).strip() for kod in (kody if isinstance(kody, list) else [kody])]})
    stopien = _vezmi(zaznam, "stopień", kde)
    try:
        stupen = int(stopien)
    except (TypeError, ValueError):
        raise ChybaFormatu(f"{kde}: stopień {stopien!r} není číslo") from None
    pravdepodobnost = str(zaznam.get("prawdopodobienstwo") or "").strip()
    numer = _vezmi(zaznam, "numer", kde)
    if numer is None or isinstance(numer, bool):
        raise ChybaFormatu(f"{kde}: sloupec numer má být neprázdný text, je v něm {numer!r}")
    do = _vezmi(zaznam, "data_do", kde)
    bez_konce = do is None or (isinstance(do, str) and (not do.strip() or do.strip().startswith("9999")))
    vydano = cas_v_polsku(_vezmi(zaznam, "opublikowano", kde), f"{kde}, opublikowano")
    return {
        "office": _text(_vezmi(zaznam, "biuro", kde), kde, "biuro"),
        "number": _text(str(numer), kde, "numer"),
        "issued_ts": vydano,
        "level": stupen,
        "event": _text(_vezmi(zaznam, "zdarzenie", kde), kde, "zdarzenie"),
        "valid_from": cas_v_polsku(_vezmi(zaznam, "data_od", kde), f"{kde}, data_od"),
        # do odvolání = "9999-12-31 23:59:59", prázdný text nebo null; u nejednoznačné hodiny DST volíme pozdější fold=1
        "valid_to": None if bez_konce else cas_v_polsku(do, f"{kde}, data_do", fold=1),
        "probability": int(pravdepodobnost) if pravdepodobnost.isascii() and pravdepodobnost.isdigit() else None,
        "course": str(zaznam.get("przebieg") or "").strip() or None,
        "comment": str(zaznam.get("komentarz") or "").strip() or None,
        "areas": oblasti,
    }


def _tyka_se_odry(vystraha: dict) -> bool:
    cisla = [shoda.group(1) for oblast in vystraha["areas"] for kod in oblast["kody"]
             if (shoda := VZOR_OBLASTI_IMGW.fullmatch(kod))]
    if cisla:
        return any(cislo.startswith(CISLA_POVODI_ODRY) for cislo in cisla)
    return BIURO_ODRY in vystraha["office"]


# místní čas v Polsku bez pásma na UTC ("2026-12-24 15:17:36" -> "2026-12-24T14:17:36Z")
def cas_v_polsku(text, kde: str, fold: int = 0) -> str:
    cas = datetime.fromisoformat(cas_imgw(text, kde)[:-1])
    try:
        pasmo = ZoneInfo(PASMO_IMGW)
    except ZoneInfoNotFoundError:
        raise ChybaFormatu(f"{kde}: chybí údaje o časovém pásmu {PASMO_IMGW}, nainstalujte balíček tzdata: "
                           "python -m pip install -r requirements.txt") from None
    return cas.replace(tzinfo=pasmo, fold=fold).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# z IMGW chodí čísla jako text ("92", "7.89"), ale vezmeme i normální číslo
def _cislo_imgw(hodnota, kde: str, pole: str):
    if isinstance(hodnota, str):
        text = hodnota.strip()
        if not text:
            return None
        try:
            hodnota = float(text)
        except ValueError:
            log.warning(f"{kde}: {pole} {hodnota!r} není číslo, uloží se jako chybějící")
            return None
    return _zkontroluj_hodnotu(hodnota, f"{kde}, {pole}")


# Pomocné funkce pro časové řady

def _najdi_stanice(data, zdroj: str) -> list:
    if not isinstance(data, dict):
        raise ChybaFormatu(f"{zdroj}: soubor má být objekt JSON, je to {type(data).__name__}")

    if "objList" in data:   # recent a now
        return _vezmi(data, "objList", zdroj, list)
    if "objID" in data:     # historical
        return [data]

    raise ChybaFormatu(f"{zdroj}: neznámý tvar souboru, klíče na nejvyšší úrovni: {list(data)}")


def _precti_hodnoty(ts_data, kde: str) -> list[tuple]:
    dvojice = []

    if isinstance(ts_data, list):   # recent a now
        for cislo, bod in enumerate(ts_data, start=1):
            kde_bodu = f"{kde}, bod č. {cislo}"
            cas = _zkontroluj_cas(_vezmi(bod, "dt", kde_bodu), kde_bodu)
            hodnota = _zkontroluj_hodnotu(_vezmi(bod, "value", kde_bodu), kde_bodu)
            dvojice.append((cas, hodnota))
        return dvojice

    if isinstance(ts_data, dict):   # historical (DataCollection)
        typ = ts_data.get("type")
        if typ != "DataCollection":
            raise ChybaFormatu(f"{kde}: tsData má neznámý typ {typ}")

        sloupce, radky = _tabulka(_vezmi(ts_data, "data", kde, dict), kde)
        for nutny in ("DT", "VAL"):
            if nutny not in sloupce:
                raise ChybaFormatu(f"{kde}: v hlavičce {sloupce} chybí sloupec {nutny}")
        navic = [s for s in sloupce if s not in ("DT", "VAL")]
        if navic:
            log.warning(f"{kde}: hlavička má navíc sloupce {navic}, parser je nečte")

        for cislo, radek in enumerate(radky, start=1):
            kde_radku = f"{kde}, řádek č. {cislo}"
            cas = _zkontroluj_cas(radek["DT"], kde_radku)
            hodnota = _zkontroluj_hodnotu(radek["VAL"], kde_radku)
            dvojice.append((cas, hodnota))
        return dvojice

    raise ChybaFormatu(f"{kde}: tsData má neznámý tvar ({type(ts_data).__name__})")


def _zkontroluj_opakovane_casy(dvojice: list[tuple], kde: str) -> None:
    videne = set()
    opakovane = []
    for cas, _ in dvojice:
        if cas in videne:
            opakovane.append(cas)
        videne.add(cas)
    if opakovane:
        log.warning(f"{kde}: opakovaných časů v řadě: {len(opakovane)} (první: {opakovane[0]})")


# Pomocné funkce pro metadata

def _vnitrek_metadat(data: dict, zdroj: str) -> dict:
    obal = _vezmi(data, "data", zdroj, dict)
    typ = obal.get("type")
    if typ != "DataCollection":
        raise ChybaFormatu(f"{zdroj}: metadata mají neznámý typ {typ}")
    return _vezmi(obal, "data", zdroj, dict)


def _ukazatele(radky: list[dict], zdroj: str) -> list[dict]:
    ukazatele = []
    videne = {}
    for cislo, radek in enumerate(radky, start=1):
        tscon_id = _text(radek["TSCON_ID"], f"{zdroj}, řádek č. {cislo}", "TSCON_ID")
        kde = f"{zdroj}, ukazatel {tscon_id}"
        _hlidej_opakovani(videne, tscon_id, cislo, zdroj, "ukazatel")
        ukazatele.append({
            "tscon_id": tscon_id,
            "name": _text(radek["TSCON_DS"], kde, "TSCON_DS"),
            "unit_id": _text(radek["UNIT_ID"], kde, "UNIT_ID"),
            "unit": _text(radek["UNIT_DS"], kde, "UNIT_DS"),
        })
    return ukazatele


def _katalog(radky: list[dict], zdroj: str) -> tuple[list[dict], list[dict]]:
    stanice = []
    limity = []
    videne = {}
    for cislo, radek in enumerate(radky, start=1):
        station_id = _text(radek["objID"], f"{zdroj}, řádek č. {cislo}", "objID")
        kde = f"{zdroj}, stanice {station_id}"
        _hlidej_opakovani(videne, station_id, cislo, zdroj, "stanice")

        stanice.append({
            "station_id": station_id,
            "dbc": _text(radek["DBC"], kde, "DBC"),
            "name": _text(radek["STATION_NAME"], kde, "STATION_NAME"),
            "stream": _volitelny_text(radek["STREAM_NAME"], kde, "STREAM_NAME"),
            "lat": _cislo(radek["GEOGR1"], kde, "GEOGR1"),
            "lon": _cislo(radek["GEOGR2"], kde, "GEOGR2"),
            "spa_typ": _volitelny_text(radek["SPA_TYP"], kde, "SPA_TYP"),
            "has_forecast": _priznak(radek["ISFORECAST"], kde, "ISFORECAST"),
        })

        for velicina in ("H", "Q"):
            limity.append({
                "station_id": station_id,
                "quantity": velicina,
                "unit_id": _volitelny_text(radek[f"SPA{velicina}_UNIT"], kde, f"SPA{velicina}_UNIT"),
                "dry": _cislo(radek[f"DRY{velicina}"], kde, f"DRY{velicina}"),
                "spa1": _cislo(radek[f"SPA1{velicina}"], kde, f"SPA1{velicina}"),
                "spa2": _cislo(radek[f"SPA2{velicina}"], kde, f"SPA2{velicina}"),
                "spa3": _cislo(radek[f"SPA3{velicina}"], kde, f"SPA3{velicina}"),
                # SPA4 v katalogu znamená padesátiletý průtok Q50
                "q50": _cislo(radek[f"SPA4{velicina}"], kde, f"SPA4{velicina}"),
            })
    return stanice, limity


def _metadata_stanic(radky: list[dict], zdroj: str) -> list[dict]:
    stanice = []
    videne = {}
    for cislo, radek in enumerate(radky, start=1):
        station_id = _text(radek["objID"], f"{zdroj}, řádek č. {cislo}", "objID")
        kde = f"{zdroj}, stanice {station_id}"
        _hlidej_opakovani(videne, station_id, cislo, zdroj, "stanice")
        stanice.append({
            "station_id": station_id,
            "area_km2": _cislo(radek["PLO_STA"], kde, "PLO_STA"),
            "hlgp4": _volitelny_text(radek["HLGP4"], kde, "HLGP4"),
        })
    return stanice


def _hlidej_opakovani(videne: dict, klic: str, cislo: int, zdroj: str, co: str) -> None:
    if klic in videne:
        raise ChybaFormatu(f"{zdroj}: {co} {klic} je v souboru dvakrát (řádky č. {videne[klic]} a {cislo})")
    videne[klic] = cislo


def _text(hodnota, kde: str, sloupec: str) -> str:
    if not isinstance(hodnota, str) or not hodnota.strip():
        raise ChybaFormatu(f"{kde}: sloupec {sloupec} má být neprázdný text, je v něm {hodnota!r}")
    return hodnota.strip()


def _volitelny_text(hodnota, kde: str, sloupec: str):
    if hodnota is None:
        return None
    if not isinstance(hodnota, str):
        raise ChybaFormatu(f"{kde}: sloupec {sloupec} má být text, je v něm {hodnota!r}")
    return hodnota.strip() or None


def _cislo(hodnota, kde: str, sloupec: str):
    return _zkontroluj_hodnotu(hodnota, f"{kde}, sloupec {sloupec}")


def _priznak(hodnota, kde: str, sloupec: str):
    if hodnota is None:
        return None
    if type(hodnota) is int and hodnota in (0, 1):   # type(...) is int vyloučí bool
        return hodnota
    log.warning(f"{kde}: sloupec {sloupec} má být 0 nebo 1, je v něm {hodnota!r}; ukládám ho jako neznámý")
    return None


# Charakteristiky a měrné křivky

def _obdobi(polozka: dict, kde: str):
    # N-leté průtoky používají místo referencePeriod klíč evalYear
    if "referencePeriod" in polozka:
        return _volitelny_text(polozka["referencePeriod"], kde, "referencePeriod")
    rok = polozka.get("evalYear")
    if rok is None:
        return None
    if type(rok) is int:
        return str(rok)
    if isinstance(rok, str) and rok.strip():
        return rok.strip()
    log.warning(f"{kde}: evalYear {rok!r} není rok, ukládám období jako neuvedené")
    return None


def _parametr(hodnota, char_type: str, kde: str) -> int:
    if isinstance(hodnota, float) and hodnota.is_integer():
        hodnota = int(hodnota)
    nejvic = 12 if char_type.startswith("QM_") else 10_000
    if type(hodnota) is not int or not 1 <= hodnota <= nejvic:
        raise ChybaFormatu(f"{kde}: první sloupec má být celé číslo od 1 do {nejvic}, je v něm {hodnota!r}")
    return hodnota


def _povinne_cislo(hodnota, kde: str, sloupec: str):
    if (hodnota is None or isinstance(hodnota, bool) or not isinstance(hodnota, (int, float))
            or (isinstance(hodnota, float) and not math.isfinite(hodnota))
            or (isinstance(hodnota, int) and not -2**63 <= hodnota < 2**63)):
        raise ChybaFormatu(f"{kde}: sloupec {sloupec} má být konečné číslo, je v něm {hodnota!r}")
    return hodnota


def _datum_krivky(hodnota, kde: str, klic: str):
    if hodnota is None or (isinstance(hodnota, str) and not hodnota.strip()):
        return None
    shoda = TVAR_DATA_KRIVKY.fullmatch(hodnota.strip()) if isinstance(hodnota, str) else None
    if shoda:
        den, mesic, rok = shoda.groups()
        try:
            return date(int(rok), int(mesic), int(den)).isoformat()
        except ValueError:
            pass
    log.warning(f"{kde}: {klic} {hodnota!r} není datum ve tvaru DD.MM.RRRR, ukládám ho jako neuvedené")
    return None


# Společné validace

def _hlavicka(obsah, kde: str) -> list[str]:
    hlavicka = _vezmi(obsah, "header", kde, str)
    sloupce = [nazev.strip() for nazev in hlavicka.split(",")]
    if len(set(sloupce)) != len(sloupce):
        raise ChybaFormatu(f"{kde}: hlavička '{hlavicka}' má opakované názvy sloupců")
    return sloupce


def _tabulka(obsah, kde: str) -> tuple[list[str], list[dict]]:
    sloupce = _hlavicka(obsah, kde)
    radky = _vezmi(obsah, "values", kde, list)

    slovniky = []
    for cislo, radek in enumerate(radky, start=1):
        if not isinstance(radek, list) or len(radek) != len(sloupce):
            raise ChybaFormatu(f"{kde}, řádek č. {cislo}: nesedí na hlavičku {sloupce} (řádek: {radek})")
        slovniky.append(dict(zip(sloupce, radek)))
    return sloupce, slovniky


def _vezmi(slovnik, klic: str, kde: str, typ=None):
    if not isinstance(slovnik, dict):
        raise ChybaFormatu(f"{kde}: má být objekt s klíčem '{klic}', je to {type(slovnik).__name__}")
    if klic not in slovnik:
        raise ChybaFormatu(f"{kde}: chybí klíč '{klic}'")
    hodnota = slovnik[klic]
    if typ is not None and not isinstance(hodnota, typ):
        raise ChybaFormatu(f"{kde}: klíč '{klic}' má nečekaný typ {type(hodnota).__name__}")
    return hodnota


def _zkontroluj_cas(cas, kde: str) -> str:
    if not isinstance(cas, str):
        raise ChybaFormatu(f"{kde}: čas má být text, je to {type(cas).__name__}")
    if len(cas) != DELKA_CASU or not cas.endswith("Z"):
        raise ChybaFormatu(f"{kde}: čas '{cas}' nemá tvar RRRR-MM-DDTHH:MM:SSZ")
    try:
        prevedeny = datetime.fromisoformat(cas[:-1])
    except ValueError as chyba:
        raise ChybaFormatu(f"{kde}: čas '{cas}' nemá tvar RRRR-MM-DDTHH:MM:SSZ nebo neexistuje") from chyba
    # kontrola zpětným převodem, protože fromisoformat je benevolentní (např. mezera místo T)
    if prevedeny.isoformat() + "Z" != cas:
        raise ChybaFormatu(f"{kde}: čas '{cas}' nemá tvar RRRR-MM-DDTHH:MM:SSZ")
    return cas


def _zkontroluj_hodnotu(hodnota, kde: str):
    if hodnota is None:
        return None
    if isinstance(hodnota, bool) or not isinstance(hodnota, (int, float)):
        log.warning(f"{kde}: hodnota {hodnota!r} není číslo, uloží se jako chybějící")
        return None
    if isinstance(hodnota, float) and not math.isfinite(hodnota):
        log.warning(f"{kde}: hodnota {hodnota} není konečné číslo, uloží se jako chybějící")
        return None
    # SQLite bere jen 64bitová celá čísla
    if isinstance(hodnota, int) and not -2**63 <= hodnota < 2**63:
        log.warning(f"{kde}: hodnota {hodnota} je mimo rozsah, který databáze uloží, uloží se jako chybějící")
        return None
    return hodnota


# CLI výpis

def vypis_prehled(zaznamy: list[dict]) -> None:
    rady = {}
    for z in zaznamy:
        klic = (z["station_id"], z["tscon_id"], z["unit"])
        if klic not in rady:
            rady[klic] = []
        rady[klic].append(z)

    for (stanice, ukazatel, jednotka), zaznamy_rady in rady.items():
        casy = [z["ts"] for z in zaznamy_rady]
        chybi = [z for z in zaznamy_rady if z["value"] is None]
        print(f"  {stanice} {ukazatel} [{jednotka}]: hodnot: {len(casy)}, chybějících: {len(chybi)}, "
              f"od {min(casy)} do {max(casy)}")
    print(f"  celkem záznamů: {len(zaznamy)}")


def popis_metadat(obsah: dict) -> str:
    druh = obsah["druh"]
    if druh == "ciselnik":
        kody = ", ".join(u["tscon_id"] for u in obsah["ukazatele"])
        return f"číselník ukazatelů z {obsah['vytvoreno']}: ukazatelů: {len(obsah['ukazatele'])} ({kody})"
    if druh == "katalog":
        s_predpovedi = sum(1 for s in obsah["stanice"] if s["has_forecast"] == 1)
        return (f"katalog stanic z {obsah['vytvoreno']}: stanic: {len(obsah['stanice'])}, "
                f"s předpovědí: {s_predpovedi}")
    if druh == "metadata_stanic":
        return f"metadata stanic z {obsah['vytvoreno']}: stanic: {len(obsah['stanice'])}"
    if druh == "charakteristiky":
        pocty = Counter(r["char_type"] for r in obsah["radky"])
        rozpis = ", ".join(f"{typ}: {n}" for typ, n in sorted(pocty.items()))
        return f"hydrologické charakteristiky stanice {obsah['station_id']}: {rozpis}"
    if druh == "imgw_hydro":
        pocty = Counter(m["tscon_id"] for m in obsah["mereni"])
        rozpis = ", ".join(f"{kod}: {n}" for kod, n in sorted(pocty.items())) or "žádná"
        chyby = f", stanic s chybou stažení: {len(obsah['chyby'])}" if obsah["chyby"] else ""
        return f"data IMGW stažená {obsah['stazeno']}: stanic: {len(obsah['stanice'])}, měření {rozpis}{chyby}"
    if druh == "imgw_vystrahy":
        return (f"výstrahy IMGW stažené {obsah['stazeno']}: v celém Polsku: {obsah['celkem']}, "
                f"v povodí Odry: {len(obsah['vystrahy'])}")
    if druh == "merna_krivka":
        stavy = [b["h"] for b in obsah["body"]]
        platnost = f", platná od {obsah['valid_from']}" if obsah["valid_from"] else ""
        return (f"měrná křivka stanice {obsah['station_id']} č. {obsah['curve_id']}{platnost}: "
                f"bodů: {len(stavy)}, vodní stav od {min(stavy):g} do {max(stavy):g} cm")
    pocty = Counter(p["chp_2"] for p in obsah["stanice"])
    rozpis = ", ".join(f"{chp}: {pocet}" for chp, pocet in sorted(pocty.items()))
    return f"vymezení povodí: stanic: {len(obsah['stanice'])} ({rozpis})"


def main(argumenty: list[str]) -> int:
    if not argumenty:
        print("Použití: python backend/pipeline/parse.py <soubor.json nebo .csv> [další soubory]")
        return 2

    nepodarilo = 0
    for cesta in argumenty:
        print(cesta)
        try:
            obsah = precti(cesta)
        except OSError as chyba:
            print(f"  CHYBA: soubor nejde otevřít ({chyba})")
            nepodarilo += 1
            continue
        except ChybaFormatu as chyba:
            print(f"  CHYBA: {chyba}")
            nepodarilo += 1
            continue
        if obsah["druh"] == "data":
            vypis_prehled(obsah["zaznamy"])
        else:
            print(f"  {popis_metadat(obsah)}")

    return 1 if nepodarilo else 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="  UPOZORNĚNÍ: %(message)s", stream=sys.stdout)
    sys.exit(main(sys.argv[1:]))