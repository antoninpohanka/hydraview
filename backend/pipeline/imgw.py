# Stahování polských stanic z API IMGW, celý seznam jedním dotazem a z něj jen stanice ze stanice_imgw.csv
# (raw/imgw/k_zapisu -> DB -> raw/imgw/hydro/RRRR-MM, archiv jako ZIP).
# Volá se na konci kola v run.py, samostatně: python -m backend.pipeline.run --jen-imgw

import csv
import io
import json
import logging
import os
import sqlite3
import time
import zipfile
from datetime import datetime, timezone

from backend.pipeline import fetch, load, parse

log = logging.getLogger(__name__)

ADRESA = "https://danepubliczne.imgw.pl/api/data/hydro/"
SEZNAM_STANIC = os.path.join("data", "stanice_imgw.csv")
ZKUSEBNI_STANICE = ("149180020",)   # Chałupki (pod Bohumínem)
VADNY = ".vadny"
ARCHIV = ".zip"                     # přípona souboru v archivu raw/imgw/hydro (ZIP otevře i Průzkumník Windows)
CHYBI = "v odpovědi IMGW chybí"


# chyby IMGW nikdy neshodí zbytek kola
def krok(prubeh, zkouska: bool = False, ted: datetime | None = None) -> None:
    ted = ted or datetime.now(timezone.utc)   # čas stažení, ne začátek kola (--historie může běžet hodiny)
    stanice = _stanice_ke_stazeni(prubeh, zkouska)
    if stanice:
        try:
            stahni(prubeh, stanice, ted)
        except Exception:
            prubeh.chyb += 1
            log.exception("IMGW: neočekávaná chyba při stahování")
    # zkusíme zapsat i soubory čekající z dřívějška
    try:
        zapis_cekajici(prubeh)
    except Exception:
        prubeh.chyb += 1
        log.exception("IMGW: neočekávaná chyba při zápisu, soubory počkají na příští kolo")
    # seznam, který nejde přečíst (None), dílčí povodí v databázi nemění
    if stanice is not None:
        try:
            zapis_povodi(prubeh, stanice)
        except Exception:
            prubeh.chyb += 1
            log.exception("IMGW: neočekávaná chyba při zápisu dílčích povodí")


# {číslo stanice: dílčí povodí}, nebo None, když seznam chybí nebo nejde přečíst.
def _stanice_ke_stazeni(prubeh, zkouska: bool) -> dict | None:
    try:
        stanice = nacti_seznam(SEZNAM_STANIC)
    except FileNotFoundError:
        if zkouska:
            return dict.fromkeys(ZKUSEBNI_STANICE)
        log.warning("IMGW: seznam stanic %s chybí, polská data se nestahují", SEZNAM_STANIC)
        return None
    except (OSError, parse.ChybaFormatu) as chyba:
        if zkouska:
            return dict.fromkeys(ZKUSEBNI_STANICE)
        prubeh.chyba(f"IMGW: seznam stanic nejde přečíst, polská data se v tomhle kole nestahují: {chyba}")
        return None
    if zkouska:
        return {cislo: stanice.get(cislo) for cislo in ZKUSEBNI_STANICE}
    if not stanice:
        log.warning("IMGW: v seznamu stanic %s není žádná stanice", SEZNAM_STANIC)
    return stanice


# z CSV bereme id_stacji a povodi (řádky začínající # se přeskakují), vrací {číslo stanice: povodí nebo None}
def nacti_seznam(cesta: str = SEZNAM_STANIC) -> dict[str, str | None]:
    stanice = {}
    try:
        with open(cesta, encoding="utf-8-sig", newline="") as soubor:
            ctenar = csv.DictReader(soubor)
            if "id_stacji" not in (ctenar.fieldnames or []):
                raise parse.ChybaFormatu(
                    f"{cesta}: v hlavičce chybí sloupec id_stacji (hlavička: {ctenar.fieldnames}). "
                    "Pokud soubor uložil Excel, mohl změnit oddělovače.")
            for radek in ctenar:
                cislo = (radek["id_stacji"] or "").strip()
                if not cislo or cislo.startswith("#"):
                    continue
                if not (cislo.isascii() and cislo.isdigit()):
                    raise parse.ChybaFormatu(f"{cesta}, řádek č. {ctenar.line_num}: id_stacji {cislo!r} má být "
                                             "číslo stanice IMGW (např. 149180020)")
                if cislo in stanice:
                    log.warning("%s, řádek č. %d: stanice %s je v seznamu podruhé, stáhne se jednou",
                                cesta, ctenar.line_num, cislo)
                    continue
                stanice[cislo] = (radek.get("povodi") or "").strip() or None
    except UnicodeDecodeError as chyba:
        raise parse.ChybaFormatu(f"{cesta}: soubor není v kódování UTF-8 ({chyba})") from chyba
    except csv.Error as chyba:
        raise parse.ChybaFormatu(f"{cesta}: soubor není platné CSV ({chyba})") from chyba
    return stanice


# celý seznam jedním dotazem, stanice ze seznamu uložíme do jednoho souboru v k_zapisu (API nedává historii zpětně)
def stahni(prubeh, stanice: dict, ted: datetime) -> str | None:
    try:
        odpoved = fetch.json_z_adresy(ADRESA)
    except fetch.ChybaStahovani as chyba:
        prubeh.chyba(f"IMGW: data nejde stáhnout, v tomhle kole polská data chybí: {chyba}")
        return None
    if not isinstance(odpoved, list):
        prubeh.chyba(f"IMGW: {ADRESA} poslal místo pole záznamů stanic {_popis(odpoved)}")
        return None

    if not odpoved:
        prubeh.chyba(f"IMGW: {ADRESA} poslal prázdný seznam stanic, v tomhle kole polská data chybí")
        return None

    stazeno = f"{ted:%Y-%m-%dT%H:%M:%SZ}"
    zaznamy, chybi = vyber_stanice(odpoved, stanice)
    if not any(isinstance(z, dict) and "id_stacji" in z for z in odpoved):
        # formát odpovědi se změnil: celá odpověď se uloží stranou (zpětně ji stáhnout nejde) a nahlásí se chyba
        cesta = _uloz(prubeh, ted, {"zdroj": parse.ZDROJ_IMGW, "druh": "hydro", "stazeno": stazeno,
                                    "adresa": ADRESA, "stanice": odpoved, "chyby": []}, pripona=VADNY)
        prubeh.chyba(f"IMGW: záznamy v odpovědi nemají id_stacji, formát se nejspíš změnil. Odpověď je uložená "
                     f"v {cesta}, po opravě programu stačí smazat příponu {VADNY}.")
        return None
    if not zaznamy:
        prubeh.chyba(f"IMGW: v odpovědi ({len(odpoved)} záznamů) není žádná stanice ze seznamu. Nezměnil IMGW "
                     "čísla stanic? Seznam jde vytvořit znovu (vymez_povodi_imgw.py).")
        return None
    if chybi:
        log.warning("IMGW: v odpovědi chybí stanic ze seznamu: %d (%s%s). Pokud to trvá, IMGW stanice zrušil "
                    "a seznam stačí vytvořit znovu (vymez_povodi_imgw.py).",
                    len(chybi), ", ".join(chybi[:5]), ", …" if len(chybi) > 5 else "")
    log.info("IMGW: stanic v seznamu: %d, v odpovědi: %d (z %d záznamů)", len(stanice), len(zaznamy), len(odpoved))
    obal = {"zdroj": parse.ZDROJ_IMGW, "druh": "hydro", "stazeno": stazeno, "adresa": ADRESA,
            "stanice": zaznamy, "chyby": [{"id_stacji": cislo, "chyba": CHYBI} for cislo in chybi]}
    return _uloz(prubeh, ted, obal)


# Záznamy stanic ze seznamu v pořadí seznamu, beze změny (číslo jako text kontroluje až parser).
# Vrátí (záznamy, čísla stanic, které v odpovědi nejsou).
def vyber_stanice(odpoved: list, stanice: dict) -> tuple[list[dict], list[str]]:
    podle_cisla = {}
    opakovane = set()
    for zaznam in odpoved:
        if not isinstance(zaznam, dict) or "id_stacji" not in zaznam:
            continue
        cislo = str(zaznam["id_stacji"]).strip()
        if cislo in podle_cisla:
            opakovane.add(cislo)
            continue
        podle_cisla[cislo] = zaznam
    nase_opakovane = sorted(opakovane & set(stanice))
    if nase_opakovane:
        log.warning("IMGW: stanice %s je v odpovědi víckrát, platí první záznam", ", ".join(nase_opakovane))
    zaznamy = [podle_cisla[cislo] for cislo in stanice if cislo in podle_cisla]
    chybi = [cislo for cislo in stanice if cislo not in podle_cisla]
    return zaznamy, chybi


def _uloz(prubeh, ted: datetime, obal: dict, pripona: str = "") -> str | None:
    cesta = os.path.join(prubeh.s["imgw_k_zapisu"], f"{ted:%Y%m%dT%H%M%SZ}.json{pripona}")
    try:
        os.makedirs(prubeh.s["imgw_k_zapisu"], exist_ok=True)
        fetch.zapis_naraz(cesta, json.dumps(obal, ensure_ascii=False).encode("utf-8"))
    except OSError as chyba:
        prubeh.chyba(f"IMGW: staženou odpověď nejde uložit do {cesta}: {chyba}")
        return None
    return cesta


def _popis(odpoved) -> str:
    if isinstance(odpoved, dict):
        return "objekt s klíči " + ", ".join(str(klic) for klic in list(odpoved)[:5])
    return type(odpoved).__name__


def zapis_cekajici(prubeh) -> int:
    slozka = prubeh.s["imgw_k_zapisu"]
    if not os.path.isdir(slozka):
        return 0
    jmena = sorted(jmeno for jmeno in os.listdir(slozka) if jmeno.endswith(".json"))   # bez .part/.vadny, od nejstaršího
    souboru = mereni = novych = 0
    for jmeno in jmena:
        cesta = os.path.join(slozka, jmeno)
        try:
            obsah = parse.rozeber_obsah(parse.nacti_json(cesta), zdroj=cesta)
            if obsah["druh"] != "imgw_hydro":
                raise parse.ChybaFormatu(f"{cesta}: tohle je soubor druhu {parse.NAZVY_DRUHU[obsah['druh']]}, "
                                         "ne data IMGW")
            _, zapsano, nove = load.zapis_imgw(prubeh.spojeni, obsah)
        except (parse.ChybaFormatu, sqlite3.IntegrityError, sqlite3.DataError, OverflowError) as chyba:
            prubeh.chyba(f"{cesta}: soubor nejde zapsat, odkládám ho s příponou {VADNY} (po opravě programu ji "
                         f"stačí smazat): {chyba}")
            _odloz(prubeh, cesta)
            continue
        except (load.NesouladSDatabazi, sqlite3.Error, OSError) as chyba:
            # až za IntegrityError/DataError (dědí ze sqlite3.Error)
            prubeh.chyba(f"{cesta}: soubor se teď nezapsal, čekající soubory počkají na příští kolo: {chyba}")
            break
        souboru += 1
        mereni += zapsano
        novych += nove
        cil = os.path.join(prubeh.s["imgw_hydro"], obsah["stazeno"][:7], jmeno + ARCHIV)
        try:
            archivuj(cesta, cil)
        except OSError as chyba:
            # zůstane v k_zapisu, příště se zapíše beze změny a archivuje
            prubeh.chyba(f"{cesta}: soubor je v databázi, ale nejde uložit do archivu {cil}: {chyba}")
    if souboru:
        log.info("IMGW: zapsáno souborů: %d, měření: %d (nových: %d)", souboru, mereni, novych)
    return souboru


# ZIP s jediným souborem JSON má asi desetinu velikosti. Původní se smaže až po uložení archivu.
def archivuj(cesta: str, cil: str) -> None:
    with open(cesta, "rb") as soubor:
        obsah = soubor.read()
    vystup = io.BytesIO()
    with zipfile.ZipFile(vystup, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archiv:
        archiv.writestr(os.path.basename(cesta), obsah)
    data = vystup.getvalue()
    os.makedirs(os.path.dirname(cil), exist_ok=True)
    fetch.zapis_naraz(cil, data)
    # na Windows občas antivirus na chvíli zamkne právě zapsaný soubor
    for pokus in range(5):
        try:
            os.remove(cesta)
            return
        except PermissionError:
            if pokus == 4:
                raise
            time.sleep(0.2)


def _odloz(prubeh, cesta: str) -> None:
    try:
        fetch.nahrad_soubor(cesta, cesta + VADNY)
    except OSError as chyba:
        prubeh.chyba(f"{cesta}: soubor nejde přejmenovat na {VADNY} ({chyba}), příští kolo ho zkusí znovu")


# Dílčí povodí stanic v databázi podle seznamu. Stanice mimo seznam (i vypnuté znakem #) dostanou NULL,
# stejně jako české stanice mimo vymezení v chp_2.
def zapis_povodi(prubeh, stanice: dict) -> int:
    prirazeni = {parse.PREDPONA_IMGW + cislo: povodi for cislo, povodi in stanice.items()}
    try:
        zmen = load.zapis_povodi_imgw(prubeh.spojeni, prirazeni)
    except sqlite3.Error as chyba:
        prubeh.chyba(f"IMGW: dílčí povodí stanic nejde zapsat do databáze, zkusí se to příští kolo: {chyba}")
        return 0
    if zmen:
        log.info("IMGW: dílčí povodí nastaveno nebo změněno u stanic: %d", zmen)
    return zmen
