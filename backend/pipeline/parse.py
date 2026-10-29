import csv                     # čtení souboru CSV s vymezením povodí
import json                    # čtení formátu JSON
import logging                 # upozornění do logu místo tichého přecházení problémů
import math                    # math.isfinite pozná nekonečno a NaN
import re                      # regulární výraz: kontrola tvaru čísla povodí
import sys                     # argumenty z příkazové řádky (sys.argv)
from collections import Counter   # počítadlo: kolikrát se která hodnota vyskytla
from datetime import date, datetime  # kontrola, že čas je skutečné datum a čas

# Logger tohoto modulu. Kam se upozornění vypíšou (terminál, soubor),
# neurčuje parser, ale ten, kdo ho spouští.
log = logging.getLogger(__name__)

DELKA_CASU = 20   # razítko ČHMÚ má vždy 20 znaků: 2026-09-29T00:10:00Z

# Sloupce metadat, které parser potřebuje. Když některý chybí, je to chyba
# stavby. Ostatní sloupce (třeba SPAH_DS = "vodní stav") parser přeskakuje.
SLOUPCE = {
    "ciselnik": ("TSCON_ID", "TSCON_DS", "UNIT_ID", "UNIT_DS"),
    "katalog": ("objID", "DBC", "STATION_NAME", "STREAM_NAME", "GEOGR1", "GEOGR2",
                "SPA_TYP", "ISFORECAST",
                "SPAH_UNIT", "DRYH", "SPA1H", "SPA2H", "SPA3H", "SPA4H",
                "SPAQ_UNIT", "DRYQ", "SPA1Q", "SPA2Q", "SPA3Q", "SPA4Q"),
    "metadata_stanic": ("objID", "PLO_STA", "HLGP4"),
    "vymezeni": ("objID", "chp_2"),
}

# Názvy druhů souborů pro výpisy.
NAZVY_DRUHU = {
    "data": "data",
    "ciselnik": "číselník ukazatelů",
    "katalog": "katalog stanic",
    "metadata_stanic": "metadata stanic",
    "vymezeni": "vymezení povodí",
    "charakteristiky": "hydrologické charakteristiky",
    "merna_krivka": "měrná křivka",
}

# Charakteristiky ze sekce characteristic (schémata *_SCHEMA.json ČHMÚ):
# typ -> (název prvního sloupce v hlavičce, typy řádků, které z položky vzniknou).
# Položka QM nese navíc dlouhodobý průměrný průtok Qa a srážku Pa, ty jdou do řádků QA a PA.
TYPY_CHARAKTERISTIK = {
    "QM": ("m", ("QM", "QA", "PA")),    # M-denní průtoky, m = počet dní v roce
    "QM_AVG": ("M", ("QM_AVG",)),       # průměrný denní průtok v měsíci, M = měsíc
    "QM_MIN": ("M", ("QM_MIN",)),       # nejmenší průměrný denní průtok v měsíci
    "QM_MAX": ("M", ("QM_MAX",)),       # největší průměrný denní průtok v měsíci
    "QN": ("n", ("QN",)),               # N-leté průtoky, n = počet let
}

# Začátek a konec platnosti měrné křivky mají tvar 28.07.2025.
TVAR_DATA_KRIVKY = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})")

# Číslo povodí II. řádu má tvar číslice, pomlčka, dvě číslice: 2-01.
# Kontrola zachytí soubor, který otevřel a uložil Excel: z 2-01 udělá
# datum 02.01.2026 (nález D4).
TVAR_CHP_2 = re.compile(r"[0-9]-[0-9]{2}")


class ChybaFormatu(ValueError):
    """
    Soubor nemá stavbu, kterou parser zná.

    Vlastní druh chyby: kdo parser volá (load.py, později run.py), ji
    může odchytit zvlášť od ostatních chyb, vypsat a pokračovat dalším
    souborem. Hláška vždy říká, kde přesně se problém našel.
    """


# ---------------------------------------------------------------------------
# Veřejné funkce: ty volá zbytek programu
# ---------------------------------------------------------------------------

def precti(cesta: str) -> dict:
    if cesta.lower().endswith(".csv"):         # lower(): přípona může být i .CSV
        return {"druh": "vymezeni", "stanice": precti_vymezeni(cesta)}
    return rozeber_obsah(nacti_json(cesta), zdroj=cesta)


# Načtený JSON libovolného druhu -> slovník s klíčem "druh". Zvlášť od precti, protože
# stahování čte dočasný soubor .part, ale v hláškách má být pravé jméno souboru (zdroj).
def rozeber_obsah(data, zdroj: str = "vstup") -> dict:
    druh = urci_druh(data, zdroj)
    if druh == "data":
        return {"druh": "data", "zaznamy": rozeber(data, zdroj=zdroj)}
    if druh == "charakteristiky":
        return rozeber_charakteristiky(data, zdroj=zdroj)
    if druh == "merna_krivka":
        return rozeber_mernou_krivku(data, zdroj=zdroj)
    return rozeber_metadata(data, zdroj=zdroj)


def druh_souboru(cesta: str) -> str:
    if cesta.lower().endswith(".csv"):
        return "vymezeni"
    return urci_druh(nacti_json(cesta), cesta)


def precti_soubor(cesta: str) -> list[dict]:
    return rozeber(nacti_json(cesta), zdroj=cesta)


def nacti_json(cesta: str):
    try:
        # utf-8-sig přečte UTF-8 s neviditelnou značkou BOM na začátku i bez ní.
        # BOM tam přidávají některé editory na Windows a json.load by na ní spadl.
        with open(cesta, encoding="utf-8-sig") as soubor:
            return json.load(soubor)                  # text JSON -> slovníky a seznamy Pythonu
    except (ValueError, RecursionError) as chyba:
        # ValueError zahrnuje vadný JSON (JSONDecodeError), jiné kódování než UTF-8
        # (UnicodeDecodeError) i číslo o tisících číslic, které Python odmítne převést.
        # RecursionError nastane u nesmyslně hluboko vnořených závorek.
        # "from chyba" připojí původní chybu, aby se neztratil její detail.
        raise ChybaFormatu(f"{cesta}: není platný JSON v kódování UTF-8 ({chyba})") from chyba


def urci_druh(data, zdroj: str = "vstup") -> str:
    if not isinstance(data, dict):
        raise ChybaFormatu(f"{zdroj}: soubor má být objekt JSON, je to {type(data).__name__}")

    # Charakteristiky a měrné křivky mají objID jako data, poznají se podle dalšího klíče.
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
    if "objID" in sloupce and "ISFORECAST" in sloupce:     # jen denní katalog má příznak předpovědi
        return "katalog"
    if "objID" in sloupce and "PLO_STA" in sloupce:        # jen historická metadata mají plochu povodí
        return "metadata_stanic"
    # Třeba metadata meteorologických stanic: mají stejný obal, ale jiné sloupce.
    raise ChybaFormatu(f"{zdroj}: neznámý druh metadat, sloupce v hlavičce: {sloupce}")


def rozeber(data, zdroj: str = "vstup") -> list[dict]:
    zaznamy = []
    for poradi, stanice in enumerate(_najdi_stanice(data, zdroj), start=1):   # enumerate čísluje stanice od 1
        station_id = _vezmi(stanice, "objID", f"{zdroj}, stanice č. {poradi}", str)
        kde_stanice = f"{zdroj}, stanice {station_id}"

        for rada in _vezmi(stanice, "tsList", kde_stanice, list):   # jedna řada = jeden ukazatel (H, Q, QM …)
            tscon_id = _vezmi(rada, "tsConID", kde_stanice, str)
            kde = f"{kde_stanice}, řada {tscon_id}"
            unit = _vezmi(rada, "unit", kde, str)

            dvojice = _precti_hodnoty(_vezmi(rada, "tsData", kde), kde)
            _zkontroluj_opakovane_casy(dvojice, kde)

            for cas, hodnota in dvojice:          # každá dvojice se rozbalí do dvou proměnných
                zaznamy.append({
                    "station_id": station_id,     # identifikátor stanice (WIGOS)
                    "tscon_id": tscon_id,         # kód ukazatele ČHMÚ
                    "unit": unit,                 # jednotka, jak ji píše ČHMÚ (CM, M3_S, 0C …)
                    "ts": cas,                    # čas beze změny (nález A9)
                    "value": hodnota,             # None = hodnota chybí (nula to není)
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
    videne = {}                                # objID -> číslo řádku, kde jsme stanici viděli
    try:
        # newline="" chce modul csv: konce řádků si hlídá sám
        with open(cesta, encoding="utf-8-sig", newline="") as soubor:
            ctenar = csv.DictReader(soubor)    # každý řádek jako slovník podle hlavičky
            sloupce = ctenar.fieldnames or []  # u prázdného souboru je fieldnames None
            for nutny in SLOUPCE["vymezeni"]:
                if nutny not in sloupce:
                    raise ChybaFormatu(
                        f"{cesta}: v hlavičce chybí sloupec {nutny} (hlavička: {sloupce}). "
                        "Je to výstup skriptu vymez_povodi.py? Pokud soubor uložil Excel, "
                        "mohl změnit oddělovače i hodnoty (nález D4).")

            for radek in ctenar:
                kde = f"{cesta}, řádek č. {ctenar.line_num}"     # line_num = číslo řádku v souboru
                station_id = radek["objID"]
                chp_2 = radek["chp_2"]
                if station_id is None or chp_2 is None:          # kratší řádek: chybějící sloupce jsou None
                    raise ChybaFormatu(f"{kde}: řádek je kratší než hlavička")
                station_id = station_id.strip()
                chp_2 = chp_2.strip()
                if not station_id:
                    raise ChybaFormatu(f"{kde}: chybí objID")
                if not TVAR_CHP_2.fullmatch(chp_2):              # fullmatch: celý text musí odpovídat vzoru
                    raise ChybaFormatu(
                        f"{kde}: chp_2 '{chp_2}' nemá tvar číslice-pomlčka-dvě číslice (např. 2-01). "
                        "Neotevřel a neuložil soubor Excel? (nález D4)")
                _hlidej_opakovani(videne, station_id, ctenar.line_num, cesta, "stanice")
                prirazeni.append({"station_id": station_id, "chp_2": chp_2})
    except UnicodeDecodeError as chyba:
        raise ChybaFormatu(f"{cesta}: soubor není v kódování UTF-8 ({chyba})") from chyba
    except csv.Error as chyba:
        raise ChybaFormatu(f"{cesta}: soubor není platné CSV ({chyba})") from chyba

    # Vymezení bez jediné stanice je poškozený soubor (skript vymez_povodi.py
    # prázdný výsledek nezapíše). Zápis by podle něj smazal povodí všem stanicím.
    if not prirazeni:
        raise ChybaFormatu(f"{cesta}: soubor vymezení neobsahuje žádnou stanici")
    return prirazeni


# Soubor CHAR_MDQ_, CHAR_MONQ_ nebo NY_ ze sekce characteristic -> řádky tabulky characteristic.
# "typy" jsou typy řádků, které soubor v databázi nahradí, i když v něm zrovna některý chybí
# (třeba PA): zápis tak nenechá v databázi hodnotu ze starší verze souboru.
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
            # nový typ, který ČHMÚ přidá, nezastaví zápis těch známých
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
            for klic, typ in (("Qa", "QA"), ("Pa", "PA")):      # Qa v m3/s, Pa v mm
                if klic in polozka:
                    radky.append({"station_id": station_id, "char_type": typ, "param": 0,
                                  "value": _cislo(polozka[klic], kde, klic), "period": obdobi})
        typy.extend(typy_radku)

    # Bez známé charakteristiky by zápis jen smazal, co v databázi je.
    if not typy:
        raise ChybaFormatu(f"{kde_stanice}: soubor neobsahuje žádnou známou charakteristiku")
    return {"druh": "charakteristiky", "station_id": station_id, "typy": typy, "radky": radky}


# Soubor RC_ ze sekce characteristic: platná měrná křivka stanice (vodní stav -> průtok).
def rozeber_mernou_krivku(data, zdroj: str = "vstup") -> dict:
    station_id = _text(_vezmi(data, "objID", zdroj), zdroj, "objID")
    kde = f"{zdroj}, stanice {station_id}"
    cislo_krivky = _vezmi(data, "curveID", kde)
    if type(cislo_krivky) is int:                  # schéma říká text, číslo by mělo stejný význam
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
        h = _povinne_cislo(radek["H"], kde_bodu, "H")          # vodní stav je klíč, bez něj bod nemá smysl
        if h in videne:
            opakovane.append(h)
        videne.add(h)
        body.append({"h": h, "q": _cislo(radek["Q"], kde_bodu, "Q")})
    if opakovane:
        log.warning(f"{kde}: opakovaných vodních stavů: {len(opakovane)} (první: {opakovane[0]:g}), platí poslední")
    # Prázdná křivka by při zápisu smazala tu dosavadní.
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


# ---------------------------------------------------------------------------
# Pomocné funkce pro data. Podtržítko na začátku jména říká: zvenku je nevolej.
# ---------------------------------------------------------------------------

def _najdi_stanice(data, zdroj: str) -> list:
    if not isinstance(data, dict):
        raise ChybaFormatu(f"{zdroj}: soubor má být objekt JSON, je to {type(data).__name__}")

    if "objList" in data:                      # tvar recent a now
        return _vezmi(data, "objList", zdroj, list)
    if "objID" in data:                        # tvar historical
        return [data]                          # jedna stanice -> seznam o jedné položce

    # Ani jeden známý tvar. Raději skončit chybou, než tiše vrátit prázdný
    # seznam, který by vypadal jako soubor bez dat.
    raise ChybaFormatu(f"{zdroj}: neznámý tvar souboru, klíče na nejvyšší úrovni: {list(data)}")


def _precti_hodnoty(ts_data, kde: str) -> list[tuple]:
    dvojice = []

    if isinstance(ts_data, list):                                   # tvar recent a now
        for cislo, bod in enumerate(ts_data, start=1):
            kde_bodu = f"{kde}, bod č. {cislo}"
            cas = _zkontroluj_cas(_vezmi(bod, "dt", kde_bodu), kde_bodu)
            hodnota = _zkontroluj_hodnotu(_vezmi(bod, "value", kde_bodu), kde_bodu)
            dvojice.append((cas, hodnota))
        return dvojice

    if isinstance(ts_data, dict):                                   # tvar historical
        typ = ts_data.get("type")              # .get vrátí None, když klíč chybí (místo chyby)
        if typ != "DataCollection":
            raise ChybaFormatu(f"{kde}: tsData má neznámý typ {typ}")

        sloupce, radky = _tabulka(_vezmi(ts_data, "data", kde, dict), kde)
        for nutny in ("DT", "VAL"):
            if nutny not in sloupce:
                raise ChybaFormatu(f"{kde}: v hlavičce {sloupce} chybí sloupec {nutny}")
        navic = [s for s in sloupce if s not in ("DT", "VAL")]     # sloupce, které parser nečte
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
    videne = set()            # množina: rychle odpoví, jestli jsme čas už viděli
    opakovane = []
    for cas, _ in dvojice:    # "_" = hodnotu tady nepotřebujeme
        if cas in videne:
            opakovane.append(cas)
        videne.add(cas)
    if opakovane:
        log.warning(f"{kde}: opakovaných časů v řadě: {len(opakovane)} (první: {opakovane[0]})")


# ---------------------------------------------------------------------------
# Pomocné funkce pro metadata
# ---------------------------------------------------------------------------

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
            "tscon_id": tscon_id,                                # kód: H, Q, HD, QM …
            "name": _text(radek["TSCON_DS"], kde, "TSCON_DS"),   # název: Vodní stav
            "unit_id": _text(radek["UNIT_ID"], kde, "UNIT_ID"),  # kód jednotky, jak je v datech: CM
            "unit": _text(radek["UNIT_DS"], kde, "UNIT_DS"),     # jednotka k zobrazení: cm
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
            "station_id": station_id,                                        # identifikátor WIGOS (C13)
            "dbc": _text(radek["DBC"], kde, "DBC"),                          # číslo stanice ČHMÚ, text (C18)
            "name": _text(radek["STATION_NAME"], kde, "STATION_NAME"),
            "stream": _volitelny_text(radek["STREAM_NAME"], kde, "STREAM_NAME"),   # tok může chybět (C1)
            "lat": _cislo(radek["GEOGR1"], kde, "GEOGR1"),                   # GEOGR1 = zeměpisná šířka (C8)
            "lon": _cislo(radek["GEOGR2"], kde, "GEOGR2"),                   # GEOGR2 = zeměpisná délka
            "spa_typ": _volitelny_text(radek["SPA_TYP"], kde, "SPA_TYP"),    # SPA se vyhlašují podle H, nebo Q (C10)
            "has_forecast": _priznak(radek["ISFORECAST"], kde, "ISFORECAST"),
        })

        for velicina in ("H", "Q"):                                          # H = vodní stav, Q = průtok
            limity.append({
                "station_id": station_id,
                "quantity": velicina,
                "unit_id": _volitelny_text(radek[f"SPA{velicina}_UNIT"], kde, f"SPA{velicina}_UNIT"),
                "dry": _cislo(radek[f"DRY{velicina}"], kde, f"DRY{velicina}"),     # limit sucha
                "spa1": _cislo(radek[f"SPA1{velicina}"], kde, f"SPA1{velicina}"),
                "spa2": _cislo(radek[f"SPA2{velicina}"], kde, f"SPA2{velicina}"),
                "spa3": _cislo(radek[f"SPA3{velicina}"], kde, f"SPA3{velicina}"),
                # SPA4 není 4. stupeň, ale úroveň padesátiletého průtoku (C11)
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
            "area_km2": _cislo(radek["PLO_STA"], kde, "PLO_STA"),         # plocha povodí ke stanici
            "hlgp4": _volitelny_text(radek["HLGP4"], kde, "HLGP4"),       # např. 2-03-02-0110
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
    return hodnota.strip() or None             # "" or None -> None; "Odra" or None -> "Odra"


def _cislo(hodnota, kde: str, sloupec: str):
    return _zkontroluj_hodnotu(hodnota, f"{kde}, sloupec {sloupec}")


def _priznak(hodnota, kde: str, sloupec: str):
    if hodnota is None:
        return None
    # type(...) is int vyloučí True a False: bool je v Pythonu podtyp int (True == 1)
    if type(hodnota) is int and hodnota in (0, 1):
        return hodnota
    log.warning(f"{kde}: sloupec {sloupec} má být 0 nebo 1, je v něm {hodnota!r}; ukládám ho jako neznámý")
    return None


# ---------------------------------------------------------------------------
# Pomocné funkce pro charakteristiky a měrné křivky
# ---------------------------------------------------------------------------

def _obdobi(polozka: dict, kde: str):
    # Schéma chce referencePeriod ("1991 - 2020"), soubory N-letých průtoků ale mají evalYear (2014).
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
    # M dní, měsíc nebo N let; je to část klíče, proto přísně. 30.0 z jiného zápisu čísla projde.
    if isinstance(hodnota, float) and hodnota.is_integer():
        hodnota = int(hodnota)
    nejvic = 12 if char_type.startswith("QM_") else 10_000
    if type(hodnota) is not int or not 1 <= hodnota <= nejvic:
        raise ChybaFormatu(f"{kde}: první sloupec má být celé číslo od 1 do {nejvic}, je v něm {hodnota!r}")
    return hodnota


def _povinne_cislo(hodnota, kde: str, sloupec: str):
    # Jako _zkontroluj_hodnotu, jen chybějící nebo vadné číslo je chyba, ne prázdná hodnota.
    if (hodnota is None or isinstance(hodnota, bool) or not isinstance(hodnota, (int, float))
            or (isinstance(hodnota, float) and not math.isfinite(hodnota))
            or (isinstance(hodnota, int) and not -2**63 <= hodnota < 2**63)):
        raise ChybaFormatu(f"{kde}: sloupec {sloupec} má být konečné číslo, je v něm {hodnota!r}")
    return hodnota


def _datum_krivky(hodnota, kde: str, klic: str):
    # "28.07.2025" -> "2025-07-28"; platnost je jen údaj navíc, vadné datum soubor neodmítne
    if hodnota is None or (isinstance(hodnota, str) and not hodnota.strip()):
        return None
    shoda = TVAR_DATA_KRIVKY.fullmatch(hodnota.strip()) if isinstance(hodnota, str) else None
    if shoda:
        den, mesic, rok = shoda.groups()
        try:
            return date(int(rok), int(mesic), int(den)).isoformat()
        except ValueError:                     # třeba 31.02.2025
            pass
    log.warning(f"{kde}: {klic} {hodnota!r} není datum ve tvaru DD.MM.RRRR, ukládám ho jako neuvedené")
    return None


# ---------------------------------------------------------------------------
# Pomocné funkce pro všechny druhy souborů
# ---------------------------------------------------------------------------

def _hlavicka(obsah, kde: str) -> list[str]:
    hlavicka = _vezmi(obsah, "header", kde, str)
    sloupce = [nazev.strip() for nazev in hlavicka.split(",")]   # strip ubere mezery kolem názvů
    if len(set(sloupce)) != len(sloupce):                        # set (množina) zahodí opakované názvy
        raise ChybaFormatu(f"{kde}: hlavička '{hlavicka}' má opakované názvy sloupců")
    return sloupce


def _tabulka(obsah, kde: str) -> tuple[list[str], list[dict]]:
    sloupce = _hlavicka(obsah, kde)
    radky = _vezmi(obsah, "values", kde, list)

    slovniky = []
    for cislo, radek in enumerate(radky, start=1):
        # zip by u kratšího nebo delšího řádku potichu něco zahodil, proto délku hlídáme sami
        if not isinstance(radek, list) or len(radek) != len(sloupce):
            raise ChybaFormatu(f"{kde}, řádek č. {cislo}: nesedí na hlavičku {sloupce} (řádek: {radek})")
        slovniky.append(dict(zip(sloupce, radek)))   # ["2025-01-01…", 37.7] -> {"DT": "2025-01-01…", "VAL": 37.7}
    return sloupce, slovniky


def _vezmi(slovnik, klic: str, kde: str, typ=None):
    if not isinstance(slovnik, dict):
        raise ChybaFormatu(f"{kde}: čekal jsem objekt s klíčem '{klic}', je to {type(slovnik).__name__}")
    if klic not in slovnik:
        raise ChybaFormatu(f"{kde}: chybí klíč '{klic}'")
    hodnota = slovnik[klic]
    if typ is not None and not isinstance(hodnota, typ):
        raise ChybaFormatu(f"{kde}: klíč '{klic}' má nečekaný typ {type(hodnota).__name__}")
    return hodnota


def _zkontroluj_cas(cas, kde: str) -> str:
    if not isinstance(cas, str):
        raise ChybaFormatu(f"{kde}: čas má být text, je to {type(cas).__name__}")
    # Správný čas má přesně 20 znaků a končí písmenem Z: 2026-09-29T00:10:00Z
    if len(cas) != DELKA_CASU or not cas.endswith("Z"):
        raise ChybaFormatu(f"{kde}: čas '{cas}' nemá tvar RRRR-MM-DDTHH:MM:SSZ")
    try:
        prevedeny = datetime.fromisoformat(cas[:-1])   # cas[:-1] = vše kromě Z; neexistující datum skončí chybou
    except ValueError as chyba:
        raise ChybaFormatu(f"{kde}: čas '{cas}' nemá tvar RRRR-MM-DDTHH:MM:SSZ nebo neexistuje") from chyba
    # fromisoformat je benevolentní (projde mu třeba mezera místo T),
    # proto datum převedeme zpátky na text. Musí vyjít přesně původní řetězec.
    if prevedeny.isoformat() + "Z" != cas:
        raise ChybaFormatu(f"{kde}: čas '{cas}' nemá tvar RRRR-MM-DDTHH:MM:SSZ")
    return cas                                # vracíme původní text, ne převedené datum


def _zkontroluj_hodnotu(hodnota, kde: str):
    if hodnota is None:                       # null v JSON = hodnota chybí, to je v pořádku
        return None
    # bool je v Pythonu podtyp int (True == 1), proto ho vylučujeme zvlášť.
    # !r vypíše hodnotu i s uvozovkami, takže je vidět, že jde o text.
    if isinstance(hodnota, bool) or not isinstance(hodnota, (int, float)):
        log.warning(f"{kde}: hodnota {hodnota!r} není číslo, ukládám ji jako chybějící")
        return None
    # json.load propustí NaN, Infinity i 1e999 (to se změní v nekonečno).
    # Celá čísla jsou vždy konečná, proto kontrolujeme jen desetinná.
    if isinstance(hodnota, float) and not math.isfinite(hodnota):
        log.warning(f"{kde}: hodnota {hodnota} není konečné číslo, ukládám ji jako chybějící")
        return None
    # SQLite uloží celé číslo jen do 64 bitů (zhruba do 9 trilionů). Větší číslo,
    # třeba 10**30, by při zápisu shodilo celý soubor; v hydrologických datech
    # stejně nedává smysl.
    if isinstance(hodnota, int) and not -2**63 <= hodnota < 2**63:
        log.warning(f"{kde}: hodnota {hodnota} je mimo rozsah, který databáze uloží, ukládám ji jako chybějící")
        return None
    return hodnota


# ---------------------------------------------------------------------------
# Spuštění z příkazové řádky (kontrola očima)
# ---------------------------------------------------------------------------

def vypis_prehled(zaznamy: list[dict]) -> None:
    rady = {}   # (stanice, ukazatel, jednotka) -> seznam záznamů té řady
    for z in zaznamy:
        klic = (z["station_id"], z["tscon_id"], z["unit"])
        if klic not in rady:
            rady[klic] = []                   # první záznam řady: založit prázdný seznam
        rady[klic].append(z)

    for (stanice, ukazatel, jednotka), zaznamy_rady in rady.items():   # klíč se rozbalí do tří proměnných
        casy = [z["ts"] for z in zaznamy_rady]                          # jen časy této řady
        chybi = [z for z in zaznamy_rady if z["value"] is None]         # záznamy bez hodnoty
        print(f"  {stanice} {ukazatel} [{jednotka}]: hodnot: {len(casy)}, chybějících: {len(chybi)}, "
              f"od {min(casy)} do {max(casy)}")
    print(f"  celkem záznamů: {len(zaznamy)}")


def popis_metadat(obsah: dict) -> str:
    druh = obsah["druh"]
    if druh == "ciselnik":
        kody = ", ".join(u["tscon_id"] for u in obsah["ukazatele"])
        return f"číselník ukazatelů z {obsah['vytvoreno']}: ukazatelů: {len(obsah['ukazatele'])} ({kody})"
    if druh == "katalog":
        s_predpovedi = sum(1 for s in obsah["stanice"] if s["has_forecast"] == 1)   # sum jedniček = počet
        return (f"katalog stanic z {obsah['vytvoreno']}: stanic: {len(obsah['stanice'])}, "
                f"s předpovědí: {s_predpovedi}")
    if druh == "metadata_stanic":
        return f"metadata stanic z {obsah['vytvoreno']}: stanic: {len(obsah['stanice'])}"
    if druh == "charakteristiky":
        pocty = Counter(r["char_type"] for r in obsah["radky"])
        rozpis = ", ".join(f"{typ}: {n}" for typ, n in sorted(pocty.items()))
        return f"hydrologické charakteristiky stanice {obsah['station_id']}: {rozpis}"
    if druh == "merna_krivka":
        stavy = [b["h"] for b in obsah["body"]]
        platnost = f", platná od {obsah['valid_from']}" if obsah["valid_from"] else ""
        return (f"měrná křivka stanice {obsah['station_id']} č. {obsah['curve_id']}{platnost}: "
                f"bodů: {len(stavy)}, vodní stav od {min(stavy):g} do {max(stavy):g} cm")
    # vymezení: kolik stanic připadá na které povodí, seřazeno podle čísla povodí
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
        except OSError as chyba:              # soubor neexistuje, je to složka, chybí práva …
            print(f"  CHYBA: soubor nejde otevřít ({chyba})")
            nepodarilo += 1
            continue                          # pokračuj dalším souborem
        except ChybaFormatu as chyba:
            print(f"  CHYBA: {chyba}")
            nepodarilo += 1
            continue
        if obsah["druh"] == "data":
            vypis_prehled(obsah["zaznamy"])
        else:
            print(f"  {popis_metadat(obsah)}")

    return 1 if nepodarilo else 0


# Tahle část se spustí jen při spuštění souboru z příkazové řádky.
# Když parse.py naimportuje jiný soubor (load.py, testy), nespustí se.
if __name__ == "__main__":
    # Upozornění z parseru (log.warning) se vypíšou do terminálu, do stejného
    # proudu jako ostatní výpis (stdout), aby byla vždy u svého souboru.
    logging.basicConfig(level=logging.WARNING, format="  UPOZORNĚNÍ: %(message)s", stream=sys.stdout)
    sys.exit(main(sys.argv[1:]))   # sys.argv[1:] = všechno, co je za názvem skriptu