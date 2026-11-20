# Jedno kolo stahování: stáhne ze serveru ČHMÚ, co je nového, a hned to zapíše do databáze.
# Stahuje fetch.py, čte parse.py, zapisuje load.py
# Tady se jen rozhoduje, co a v jakém pořadí.
#
# Spuštění, složka projektu (.venv):
#   python -m backend.pipeline.run                 běžné kolo
#   python -m backend.pipeline.run --historie      navíc sekce historical (denní a měsíční)
#   python -m backend.pipeline.run --historie --hodinova   i hodinová ověřená data (velká)
#   python -m backend.pipeline.run --od 2026-01-01 projít recent od zadaného dne
#   python -m backend.pipeline.run --zkouska       zkušební kolo do složky data-zkouska
# Plánovač úloh ve Windows ho spouští přes stahovani.pyw.
# Návratový kód: 0 = vše v pořádku, 1 = něco se nepodařilo, 2 = kolo nemohlo začít
# (už běží jiné, stará nebo smazaná databáze, žádné stanice).
#
# Kolo: 1. metadata (katalog a číselník, jen když má být venku nový; s --historie i historická),
# 2. seznam stanic z databáze (stanice z vymezení); s novým katalogem se do vymezení samy přidají
# stanice, které leží v povodí Odry (viz pridej_nove_stanice), 3. now každé stanice,
# 4. recent (viz krok_recent), 5. charakteristiky a měrné křivky (jednou denně, viz
# stahni_charakteristiky), 6. historical (jen s --historie).
#
# Každý stažený soubor se hned zapíše do databáze a pod svým jménem se na disk uloží, až když
# zápis projde (fetch.stahni). Co je na disku, je tedy i v databázi; co se nepovedlo, na disku
# není a příští kolo to zkusí znovu.
#
# Kopie souborů now s každým během předpovědi jdou do raw/now/predpovedi: ranní běh v pracovní
# den je jen v now, recent ho nemá, a databáze musí jít kdykoli postavit znovu ze souborů.
#
# Složka dat:
#   metadata/meta1-RRRRMMDD.json, meta2-RRRRMMDD.json    denní katalog a číselník
#   metadata/historical/meta1.json, meta2.json             historická metadata
#   raw/now/<objID>.json                                   poslední stažený now
#   raw/now/predpovedi/<počátek>_<objID>.json              now s každým během předpovědi
#   raw/recent/RRRR-MM/RRRRMMDD_<objID>.json
#   raw/historical/<sada>/H_<objID>_<KÓD>_<RRRR>.json
#   raw/characteristic/hydrological_characteristic/CHAR_MDQ_<objID>.json, CHAR_MONQ_…, NY_…
#   raw/characteristic/discharge_rating_curve/RC_<objID>.json
#   hydro.sqlite                                           databáze
#   stanice_povodi_odry.csv                                vymezení (vymez_povodi.py), nové stanice připisuje kolo
#   rozvodnice.geojson                                     vrstva rozvodnic pro kontrolu nových stanic
#   stav-stahovani.txt                                     stav recent (JSON; .txt, aby ho load.py nebral jako data)
#   logs/stahovani-RRRR-MM.log                             log, jeden soubor na měsíc
#   stahovani.lock                                         zámek proti dvěma kolům najednou

import argparse
import csv
import io
import json
import logging
import os
import re
import sqlite3
import sys
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone

from backend import db
from backend.pipeline import fetch, load, parse, povodi

log = logging.getLogger(__name__)

SLOZKA_DAT = "data"
SLOZKA_ZKOUSKY = "data-zkouska"
VYMEZENI = "stanice_povodi_odry.csv"   # výsledek vymez_povodi.py, leží ve složce dat
ROZVODNICE = "rozvodnice.geojson"      # vrstva rozvodnic (stejná jako pro vymez_povodi.py), ve složce dat
PRIDAVAT_NOVE_STANICE = True           # False = nové stanice v povodí jen hlásit v logu, nepřidávat
NEJVIC_NOVYCH_STANIC = 5               # víc stanic najednou kolo samo nepřidá (změněná vrstva, chyba v katalogu)

# Sady ze sekce historical pro --historie. Na statistickou analýzu stačí denní a měsíční.
# Hodinová (HH, QH) jen s --hodinova: soubor stanice za celý rok má kolem 0,5 MB a 17 500 hodnot.
# Další (stačí dopsat): "monthly_max" (QK), "natural" (QNEX, QNEY),
# "flowmeter" (QC), "measured_water_level", "measured_temperature" (HC, TO),
# "morning_water_level", "morning_temperature" (HR, TR)
HISTORICKE_SADY = ("daily", "monthly")
HODINOVA_SADA = "hourly"

# Složky sekce characteristic: dlouhodobé charakteristiky (M-denní, měsíční a N-leté průtoky)
# a měrné křivky. Charakteristiky se mění zřídka (28. 10. 2026 nesly na serveru datum
# 13. 5. 2026), soubory křivek ČHMÚ vytváří každou noc znovu.
SADY_CHARAKTERISTIK = ("hydrological_characteristic", "discharge_rating_curve")

ZKUSEBNI_STANICE = ("0-203-1-294000",)   # Bohumín: stav, průtok i předpověď
PREKRYV_RECENT = 2                # o kolik dní zpátky se recent prochází znovu (soubory se zpožděním)
NEPOVEDLO_ZA_SEBOU = 5            # po tolika chybách (CHYBA) za sebou kolo skončí
CEKAT_NA_OPRAVU = 7               # v tolika různých dnech se nepovedený soubor recent zkusí, pak se to vzdá
NOW_ZNOVU_PO = 50 * 60            # s, jak často stáhnout now znovu uprostřed dlouhého kola
SNIMEK_METADAT_PO = (23, 5)       # nový katalog a číselník vznikají ve 23:01 UTC, od 23:05 se čeká dnešní

# Výsledky souborů v přehledech kola (vedle výsledků fetch.stahni)
UZ_STAZENO = "už staženo"         # soubor už na disku byl, na server se neptal
CHYBA = "chyba"                   # odpověď nepřišla nebo nejde zapisovat (důvod v logu)
VADNY = "vadný"                   # server odpověděl, ale soubor nejde použít (důvod v logu)
K_DOPLNENI = "k doplnění"         # soubor ze seznamu k doplnění, zkusí se až na konci kroku recent
NA_DISKU = (UZ_STAZENO, fetch.NOVY, fetch.ZMENENY, fetch.BEZE_ZMENY)
VZOR_JMENA_RECENT = re.compile(r"\d{8}_0-\d+-\d+-[0-9A-Za-z]+\.json", re.ASCII)


class KoloPreruseno(Exception):
    pass                          # moc souborů za sebou se nepovedlo, nemá smysl pokračovat


class KoloNemuzeZacit(Exception):
    pass                          # stará nebo smazaná databáze, žádné stanice, chybí vymezení …


class KoloUzBezi(KoloNemuzeZacit):
    pass                          # jiné kolo ještě běží; není to chyba, jen se počká


# Jedno kolo do složky koren, vrátí návratový kód. ted (UTC) si nastavují testy.
def kolo(koren: str = SLOZKA_DAT, historie: bool = False, recent_od: date | None = None,
         zkouska: bool = False, ted: datetime | None = None, hodinova: bool = False) -> int:
    ted = ted or datetime.now(timezone.utc)
    s = slozky(koren)
    zacatek = time.monotonic()
    try:
        with Zamek(s["zamek"]):
            _zkontroluj_smazanou_databazi(s, zkouska)
            try:
                spojeni = db.pripoj(s["databaze"])
            except (sqlite3.Error, db.StaraDatabaze) as chyba:
                raise KoloNemuzeZacit(f"databázi nejde otevřít: {chyba}") from None
            try:
                prubeh = Prubeh(spojeni, s)
                pred = db.pocty(spojeni)
                _kolo(prubeh, historie, recent_od, zkouska, ted, hodinova)
                po = db.pocty(spojeni)
                _uloz_do_hlavniho_souboru(spojeni)
            except sqlite3.Error as chyba:
                # databáze přestala fungovat uprostřed kola; chyby zápisu souborů chytá už Prubeh.stahni
                log.error("chyba databáze, kolo končí: %s", chyba)
                return 1
            finally:
                spojeni.close()
    except KoloUzBezi as chyba:
        log.warning("%s", chyba)
        return 2
    except KoloNemuzeZacit as chyba:
        log.error("%s", chyba)
        return 2

    for tabulka, popis in db.TABULKY.items():
        if po[tabulka] != pred[tabulka]:
            log.info("databáze, %s: %d -> %d (+%d)", popis, pred[tabulka], po[tabulka], po[tabulka] - pred[tabulka])
    log.info("kolo skončilo za %.0f s, chyb: %d", time.monotonic() - zacatek, prubeh.chyb)
    return 1 if prubeh.chyb else 0


def _kolo(prubeh, historie: bool, recent_od: date | None, zkouska: bool, ted: datetime,
          hodinova: bool = False) -> None:
    s = prubeh.s
    log.info("kolo stahování: složka %s%s", s["koren"], ", ZKUŠEBNÍ PROVOZ" if zkouska else "")
    stav = None if zkouska else _nacti_stav(s)       # poškozený soubor stavu: kolo radši nezačne
    try:
        novy_katalog = stahni_metadata(prubeh, ted)
        if historie or zkouska:
            stahni_historicka_metadata(prubeh)

        prubeh.stanice = list(ZKUSEBNI_STANICE) if zkouska else stanice_z_databaze(prubeh)
        pridane = []
        if novy_katalog and not zkouska:
            try:
                pridane = pridej_nove_stanice(prubeh)
            except Exception:
                # chyba v programu nesmí zastavit stahování ostatních stanic; s výpisem, kde nastala
                prubeh.chyb += 1
                log.exception("kontrola nových stanic: neočekávaná chyba, stahují se stanice jako dosud")
        if pridane:
            prubeh.stanice = stanice_z_databaze(prubeh)
        log.info("stanic ke stažení: %d", len(prubeh.stanice))

        stahni_now(prubeh)
        krok_recent(prubeh, ted, recent_od, zkouska, stav, nove_stanice=pridane)

        # Jednou denně spolu s novým katalogem stanic (ten vychází ve 23:01 UTC). Poprvé hned
        # a znovu v každém kole, dokud je složka některé sady prázdná (výpis se nepovedl).
        if historie or zkouska or novy_katalog or _chybi_charakteristiky(s):
            stahni_charakteristiky(prubeh)

        if historie or zkouska:
            sady = HISTORICKE_SADY + ((HODINOVA_SADA,) if hodinova and not zkouska else ())
            for sada in sady:
                stahni_historical(prubeh, sada, jen_posledni_rok=zkouska)
    except KoloPreruseno as chyba:
        prubeh.chyb += 1
        log.error("%s Kolo končí, příští to zkusí znovu.", chyba)


# Databáze chybí, ale stažená data na disku jsou: nejspíš se smazala. Kolo by stáhlo jen
# nové soubory a staré by v ní chyběly napořád (co je na disku, se znovu nestahuje).
def _zkontroluj_smazanou_databazi(s: dict, zkouska: bool) -> None:
    if os.path.exists(s["databaze"]):
        return
    # i metadata: číselník na disku se znovu nestáhne, v nové databázi by chyběl
    for slozka in (s["metadata"], s["now"], s["recent"], s["historical"], s["charakteristiky"]):
        for _, _, jmena in os.walk(slozka):
            if any(jmeno.endswith(".json") for jmeno in jmena):
                if zkouska:      # load.py zapisuje do ostré databáze, zkušební složku je lepší smazat
                    rada = f"Smažte celou zkušební složku {s['koren']} a spusťte zkoušku znovu."
                else:
                    rada = ("Nejdřív naplňte databázi ze stažených souborů: "
                            f"python -m backend.pipeline.load data-input {s['koren']}")
                raise KoloNemuzeZacit(f"databáze {s['databaze']} neexistuje, ale ve složce {slozka} "
                                      f"už jsou stažená data. {rada}")


# Ve WAL jdou nové řádky do hydro.sqlite-wal. Když databázi drží otevřenou jiný program
# (třeba API), samy se do hlavního souboru při zavření nepřenesou, proto checkpoint.
# PASSIVE nečeká na ostatní; co právě čtou, se přenese příště.
def _uloz_do_hlavniho_souboru(spojeni: sqlite3.Connection) -> None:
    try:
        spojeni.execute("PRAGMA wal_checkpoint(PASSIVE)")
    except sqlite3.Error as chyba:
        log.warning("databázi se na konci kola nepodařilo uložit do hlavního souboru (%s); "
                    "data jsou v souboru hydro.sqlite-wal a přenesou se později", chyba)


# Nejnovější číselník (meta2) a katalog (meta1) ze sekce recent. Výpis složky (stovky souborů)
# se stahuje, jen když na disku chybí snímek, který už má být venku. True = přišel nový katalog.
# Stanice, které v databázi s novým katalogem přibyly, si poznamená do prubeh.nove_v_katalogu.
def stahni_metadata(prubeh, ted: datetime) -> bool:
    s = prubeh.s
    ocekavany = _ocekavany_snimek(ted)
    mistni = _mistni_snimky(s["metadata"])
    if all(mistni.get(druh, "") >= ocekavany for druh in ("meta1", "meta2")):
        log.debug("metadata: nejnovější katalog i číselník už na disku jsou")
        return False
    try:
        polozky = prubeh.vypis(fetch.adresa("recent", "metadata", ""))
    except fetch.ChybaStahovani as chyba:
        prubeh.chyba(f"metadata: {chyba}")
        return False
    nejnovejsi = fetch.nejnovejsi_metadata(polozky)
    novy_katalog = False
    for druh in ("meta2", "meta1"):                  # číselník před katalogem
        jmeno = nejnovejsi.get(druh)
        if jmeno is None:
            prubeh.chyba(f"metadata: ve výpisu složky recent/metadata není žádný soubor {druh}")
            continue
        cil = os.path.join(s["metadata"], jmeno)
        if os.path.exists(cil):
            continue
        zname = _vsechny_stanice(prubeh.spojeni) if druh == "meta1" else set()
        stav = prubeh.stahni(fetch.adresa("recent", "metadata", jmeno), cil)
        if stav not in (CHYBA, VADNY):                 # chyba už je v logu
            log.info("metadata: %s %s%s", jmeno, stav, f" ({prubeh.posledni_hlaseni})" if prubeh.posledni_hlaseni else "")
        if druh == "meta1" and stav in (fetch.NOVY, fetch.ZMENENY):
            novy_katalog = True
            if zname:                                  # do prázdné databáze jsou nové všechny, to se nehlásí
                prubeh.nove_v_katalogu = _vsechny_stanice(prubeh.spojeni) - zname
    return novy_katalog


def _vsechny_stanice(spojeni: sqlite3.Connection) -> set:
    return {radek[0] for radek in spojeni.execute("SELECT station_id FROM station")}


# Historický číselník (meta2) a metadata stanic (meta1), když chybí nebo se změnily.
# Bez číselníku nejdou zapsat historická data (HD, QD, QM …).
def stahni_historicka_metadata(prubeh) -> None:
    s = prubeh.s
    try:
        polozky = prubeh.vypis(fetch.adresa("historical", "metadata", ""))
    except fetch.ChybaStahovani as chyba:
        prubeh.chyba(f"historická metadata: {chyba}")
        return
    for jmeno in ("meta2.json", "meta1.json"):
        if jmeno not in polozky:
            prubeh.chyba(f"historická metadata: ve výpisu složky historical/metadata není {jmeno}")
            continue
        cil = os.path.join(s["metadata_hist"], jmeno)
        if _je_aktualni(cil, polozky[jmeno]):
            continue
        stav = prubeh.stahni(fetch.adresa("historical", "metadata", jmeno), cil, cas_na_serveru=polozky[jmeno])
        if stav not in (CHYBA, VADNY):
            log.info("historická metadata: %s %s%s", jmeno, stav,
                     f" ({prubeh.posledni_hlaseni})" if prubeh.posledni_hlaseni else "")


# Stanice s povodím II. řádu. Když v databázi nejsou a soubor s vymezením je, nejdřív ho zapíše.
def stanice_z_databaze(prubeh) -> list[str]:
    s = prubeh.s
    dotaz = "SELECT station_id FROM station WHERE chp_2 IS NOT NULL ORDER BY station_id"
    stanice = [radek[0] for radek in prubeh.spojeni.execute(dotaz)]
    if stanice:
        return stanice

    soubor = os.path.join(s["koren"], VYMEZENI)
    if prubeh.spojeni.execute("SELECT 1 FROM station LIMIT 1").fetchone() is None:
        raise KoloNemuzeZacit(
            "tabulka stanic je prázdná: katalog stanic se nestáhl nebo nezapsal (chyba je výš). "
            "Když katalog na disku je, zapište ho: python -m backend.pipeline.load data-input " + s["koren"])
    if not os.path.exists(soubor):
        raise KoloNemuzeZacit(
            f"v databázi nejsou stanice s povodím II. řádu a soubor s vymezením {soubor} chybí. "
            "Bez vymezení program neví, které stanice stahovat.")
    log.info("vymezení povodí v databázi není, zapisuji %s", soubor)
    try:
        log.info("  %s", load.zapis(prubeh.spojeni, parse.precti(soubor)))
    except (OSError, parse.ChybaFormatu, load.NesouladSDatabazi, sqlite3.Error) as chyba:
        raise KoloNemuzeZacit(
            f"vymezení povodí ze souboru {soubor} se nepodařilo zapsat: {chyba}. Když v tabulce stanic "
            "chybí stanice, zapište nejdřív katalog, ze kterého vymezení vzniklo: "
            "python -m backend.pipeline.load data-input") from None
    return [radek[0] for radek in prubeh.spojeni.execute(dotaz)]


# S novým katalogem (jednou denně): stanice katalogu, které leží v povodí Odry a nejsou ve vymezení,
# se připíšou do souboru vymezení a zapíšou do databáze, takže se stahují už od tohoto kola. Stejná
# metoda jako vymez_povodi.py (povodi.v_povodi). Jen přidává, nic neubírá. Prochází všechny stanice
# mimo vymezení, ne jen dnešní nové: co se dnes nepovede, zkusí příští katalog znovu. Vrátí přidané.
def pridej_nove_stanice(prubeh) -> list[str]:
    kandidati = povodi.stanice_mimo_vymezeni(prubeh.spojeni)
    nove = [k for k in kandidati if k["station_id"] in prubeh.nove_v_katalogu]
    uvnitr = _v_povodi(prubeh, kandidati, nove)
    if uvnitr is None:                                   # kontrola nešla udělat, důvod je v logu
        return []
    for k in nove:
        if k["lat"] is None or k["lon"] is None:
            log.warning("katalog: nová stanice %s nemá souřadnice, nejde určit, jestli leží v povodí Odry",
                        povodi.popis(k))
        elif k["station_id"] not in uvnitr:
            log.info("katalog: nová stanice %s leží mimo povodí Odry, nestahuje se", povodi.popis(k))

    pridat = [k for k in kandidati if k["station_id"] in uvnitr]
    if not pridat:
        log.info("kontrola nových stanic: ze stanic katalogu mimo vymezení (%d) neleží v povodí Odry žádná",
                 len(kandidati))
        return []
    if not PRIDAVAT_NOVE_STANICE:
        for k in pridat:
            log.warning("stanice %s leží v povodí Odry (%s) a není ve vymezení; samo přidávání je vypnuté "
                        "(PRIDAVAT_NOVE_STANICE v run.py)", povodi.popis(k), uvnitr[k["station_id"]].get("chp_2"))
        return []
    if len(pridat) > NEJVIC_NOVYCH_STANIC:
        prubeh.chyba(f"kontrola nových stanic: v povodí Odry by přibylo stanic: {len(pridat)} (první: "
                     f"{pridat[0]['station_id']}). Tolik najednou je podezřelé (jiná vrstva rozvodnic?), nic se "
                     "nepřidalo. Když jsou opravdu nové, vymezte povodí znovu (vymez_povodi.py s novým katalogem), "
                     "nebo zvyšte NEJVIC_NOVYCH_STANIC v run.py.")
        return []
    soubor = os.path.join(prubeh.s["koren"], VYMEZENI)
    try:
        _pripis_do_vymezeni(soubor, pridat, uvnitr)
        hlaseni = load.zapis(prubeh.spojeni, parse.precti(soubor))
    except (OSError, parse.ChybaFormatu, load.NesouladSDatabazi, sqlite3.Error) as chyba:
        prubeh.chyba(f"kontrola nových stanic: do vymezení {soubor} se nepodařilo přidat stanice v povodí Odry "
                     f"({', '.join(k['station_id'] for k in pridat)}): {chyba}. Zkusí se znovu s příštím katalogem.")
        return []
    for k in pridat:
        polygon = uvnitr[k["station_id"]]
        nova = "nová stanice" if k["station_id"] in prubeh.nove_v_katalogu else "stanice"
        log.warning("%s %s leží v povodí Odry (%s %s) a ve vymezení nebyla: přidána do %s, stahuje se od tohoto kola",
                    nova, povodi.popis(k), polygon.get("chp_2"), polygon.get("naz_pov") or "", soubor)
    log.info("  %s", hlaseni)
    return [k["station_id"] for k in pridat]


# povodi.v_povodi, nebo None, když kontrola nejde udělat: bez vrstvy nebo knihovny geopandas jen
# upozornění (na tomhle počítači se kontrola nedělá), jiná chyba se počítá mezi chyby kola.
def _v_povodi(prubeh, kandidati: list[dict], nove: list[dict]) -> dict | None:
    vrstva = os.path.join(prubeh.s["koren"], ROZVODNICE)
    try:
        if not os.path.exists(vrstva):
            raise FileNotFoundError(f"vrstva rozvodnic {vrstva} chybí")
        return povodi.v_povodi(kandidati, vrstva)
    except FileNotFoundError as chyba:
        log.warning("kontrola nových stanic se vynechala: %s", chyba)
    except ImportError as chyba:
        log.warning("kontrola nových stanic se vynechala: chybí knihovna geopandas (%s); nainstalujte ji: "
                    "python -m pip install -r requirements.txt", chyba)
    except Exception:
        # chyba ve vrstvě nebo v programu; s výpisem, kde nastala
        prubeh.chyb += 1
        log.exception("kontrola nových stanic se nepovedla (vrstva %s), zkusí se s příštím katalogem", vrstva)
    for k in nove:
        log.warning("katalog: nová stanice %s; jestli leží v povodí Odry, teď nejde ověřit", povodi.popis(k))
    return None


# Připíše na konec souboru vymezení stanice, které v něm ještě nejsou (minule třeba prošel zápis
# souboru, ale ne databáze). Sloupce podle hlavičky souboru, jako ve výstupu vymez_povodi.py:
# údaje stanice z katalogu a polygonu z vrstvy; limity zůstanou prázdné, program je bere z katalogu.
# Začátek souboru (i značka BOM) zůstane, jak byl, nové řádky mají stejné konce řádků.
def _pripis_do_vymezeni(soubor: str, pridat: list[dict], uvnitr: dict) -> None:
    ve_vymezeni = {p["station_id"] for p in parse.precti_vymezeni(soubor)}    # zkontroluje i stavbu souboru
    chybi = [k for k in pridat if k["station_id"] not in ve_vymezeni]
    if not chybi:
        return
    with open(soubor, "rb") as zdroj:
        puvodni = zdroj.read()
    text = puvodni.decode("utf-8-sig")
    hlavicka = next(csv.reader(io.StringIO(text)))
    konec = "\r\n" if "\r\n" in text else "\n"
    radky = io.StringIO()
    zapisovac = csv.writer(radky, lineterminator=konec)
    for k in chybi:
        hodnoty = dict(uvnitr[k["station_id"]], objID=k["station_id"], DBC=k["dbc"], STATION_NAME=k["name"],
                       STREAM_NAME=k["stream"], GEOGR1=k["lat"], GEOGR2=k["lon"], SPA_TYP=k["spa_typ"],
                       ISFORECAST=k["has_forecast"])
        zapisovac.writerow(["" if hodnoty.get(sloupec) is None else hodnoty[sloupec] for sloupec in hlavicka])
    if not puvodni.endswith(b"\n"):
        puvodni += konec.encode("ascii")
    _zapis_naraz(soubor, puvodni + radky.getvalue().encode("utf-8"))


def stahni_now(prubeh) -> None:
    s = prubeh.s
    pocty = Counter()
    behu_pred = prubeh.novych_behu
    for objid in prubeh.stanice:
        jmeno = f"{objid}.json"
        stav = prubeh.stahni(fetch.adresa("now", "data", jmeno), os.path.join(s["now"], jmeno),
                             predpovedi=(s["predpovedi"], objid))
        pocty[stav] += 1
    novych = prubeh.novych_behu - behu_pred
    log.info("now: %s%s", _rozpis(pocty), f", nových běhů předpovědi: {novych}" if novych else "")
    prubeh.posledni_now = time.monotonic()


# Krok recent. Soubory recent se po zveřejnění nemění, takže co je na disku, se nestahuje.
# Stav (stav-stahovani.txt): recent_do = poslední prošlý den, ze kterého je na disku aspoň
# jeden soubor; k_doplneni = soubory, které se nepovedly, a v kolika různých dnech.
#  1. okno: od recent_do - PREKRYV_RECENT (první kolo od --od, jinak od 1. 1.) do včerejška
#  2. kontrola serveru na posledních třech dnech okna: když nejde získat ani jeden soubor,
#     krok se vynechá (jinak by při výpadku každé kolo zkoušelo pořád víc dní)
#  3. dny okna, kromě souborů k doplnění; co se nepovede, přibude k doplnění
#  4. nakonec soubory k doplnění, aby nové dny nečekaly na staré chyby; po CEKAT_NA_OPRAVU
#     různých dnech se soubor vzdá a v logu je příkaz, jak ho dostahovat
#  5. stanice, které právě přibyly do vymezení (nove_stanice): letošní dny před oknem, jednou
# Zkouška prochází jen dva poslední dny a stav neukládá.
def krok_recent(prubeh, ted: datetime, recent_od: date | None, zkouska: bool, stav: dict | None,
                nove_stanice: list[str] = ()) -> None:
    s = prubeh.s
    vcera = ted.date() - timedelta(days=1)
    if zkouska:
        od = vcera - timedelta(days=1)
        stav = {"recent_do": od - timedelta(days=1), "k_doplneni": {}}
    elif stav is None:
        od = recent_od or date(ted.year, 1, 1)               # recent má data od 1. 1.
        stav = {"recent_do": od - timedelta(days=1), "k_doplneni": {}}
    else:
        od = stav["recent_do"] - timedelta(days=PREKRYV_RECENT)
        if recent_od:
            od = min(od, recent_od)                          # --od smí jen přidat starší dny
    if od > vcera:                                           # třeba první kolo 1. ledna
        return
    zacato = False                                           # dostahování nových stanic (krok 5) začalo
    try:
        if _projdi_recent(prubeh, od, vcera, stav, ted.date()) and nove_stanice:
            zacato = True
            _dostahuj_nove(prubeh, nove_stanice, date(ted.year, 1, 1), od - timedelta(days=1), stav, ted.date())
    finally:
        if nove_stanice and not zacato:                      # výpadek nebo přerušení v krocích 2 až 4
            log.warning("recent: letošní data nových stanic (%s) se nedostahovala; dostahujte je: "
                        "python -m backend.pipeline.run --od %s", ", ".join(nove_stanice), date(ted.year, 1, 1))
        # i po přerušení (pojistka, Ctrl+C): nepovedené soubory už jsou k doplnění,
        # další kolo je zkusí až na konci
        if not zkouska:
            try:
                _uloz_stav(s, stav)
            except OSError as chyba:
                prubeh.chyba(f"{s['stav']}: stav nejde uložit ({chyba}); příští kolo projde recent jako tohle")


# False = krok se vynechal (výpadek serveru)
def _projdi_recent(prubeh, od: date, do: date, stav: dict, dnes: date) -> bool:
    k_doplneni = stav["k_doplneni"]
    zkuseno = {}                                        # (den, stanice) -> výsledek, na co se kolo už ptalo

    # 2. kontrola serveru
    kontrolni = [d for d in (do - timedelta(days=2), do - timedelta(days=1), do) if d >= od]
    if len(kontrolni) > 1:
        pred_kontrolou = {jmeno: dict(zaznam) for jmeno, zaznam in k_doplneni.items()}
        if not _server_vydava_recent(prubeh, kontrolni, zkuseno, k_doplneni, dnes):
            # výpadek: nepovedené soubory kontroly se nepočítají, seznam zůstane, jak byl
            k_doplneni.clear()
            k_doplneni.update(pred_kontrolou)
            prubeh.chyba(f"recent: za {kontrolni[0]} až {do} nejde získat ani jeden použitelný soubor "
                         f"({_rozpis(Counter(zkuseno.values()))}). Buď server soubory nevydává, nebo nejdou "
                         "zpracovat (chyby výš); krok recent se v tomhle kole vynechá")
            return False

    # 3. dny okna
    dny = {}                                            # den -> Counter výsledků jeho souborů
    den = od
    while den <= do:
        prubeh.now_kdyz_je_cas()
        pocty = Counter()
        for objid in prubeh.stanice:
            if (den, objid) in zkuseno:                 # stažený už při kontrole serveru
                vysledek = zkuseno[(den, objid)]
            elif _jmeno_recent(den, objid) in k_doplneni and not os.path.exists(_cesta_recent(prubeh.s, den, objid)):
                vysledek = K_DOPLNENI                   # až v kroku 4
            else:
                vysledek = _zkus_recent(prubeh, den, objid, k_doplneni, dnes)
                if vysledek != UZ_STAZENO:
                    zkuseno[(den, objid)] = vysledek
            pocty[vysledek] += 1
        dny[den] = pocty
        if set(pocty) - {UZ_STAZENO, fetch.CHYBI, K_DOPLNENI}:     # do logu jen dny, kde se něco dělo
            log.info("recent %s: %s", den.isoformat(), _rozpis(pocty))
        den += timedelta(days=1)

    _posun_recent_do(stav, dny)                         # už teď, kdyby krok 4 nedoběhl

    # 4. soubory k doplnění
    stanice = set(prubeh.stanice)
    for jmeno in sorted(k_doplneni):
        den, objid = _rozloz_jmeno_recent(jmeno)
        if objid not in stanice:                        # stanice vypadla z vymezení
            del k_doplneni[jmeno]
            continue
        if os.path.exists(_cesta_recent(prubeh.s, den, objid)):
            del k_doplneni[jmeno]                       # stáhl se v kroku 2 nebo 3
            continue
        if (den, objid) in zkuseno:
            vysledek = zkuseno[(den, objid)]
            if vysledek != fetch.CHYBI:
                continue                                # nepovedený je už započítaný
        else:
            prubeh.now_kdyz_je_cas()
            vysledek = _zkus_recent(prubeh, den, objid, k_doplneni, dnes)
        if vysledek in NA_DISKU:
            k_doplneni.pop(jmeno, None)
            log.info("recent: doplněn soubor %s", jmeno)
            if den in dny:
                dny[den][vysledek] += 1
        elif vysledek == fetch.CHYBI:
            k_doplneni.pop(jmeno, None)
            log.info("recent: soubor %s už na serveru není, dál se nezkouší", jmeno)

    _posun_recent_do(stav, dny)
    if stav["recent_do"] < do:
        log.info("recent: prošlé do %s; z pozdějších dnů zatím na disku nic není (ČHMÚ je ještě "
                 "nezveřejnilo, nebo se nepovedly)", stav["recent_do"].isoformat())
    if k_doplneni:
        log.info("recent: k doplnění zůstává souborů: %d", len(k_doplneni))
    return True


# 5. stanice, které právě přibyly do vymezení: letošní dny od..do (před oknem kroku 3), jen jejich
# soubory. Jednou, v kole, kdy přibyly; nepovedené soubory jdou k doplnění jako v kroku 3. Když se
# to přeruší (pojistka, Ctrl+C), zbytek už se sám nestáhne, proto je v logu příkaz.
def _dostahuj_nove(prubeh, stanice: list[str], od: date, do: date, stav: dict, dnes: date) -> None:
    if od > do:
        return
    for objid in stanice:
        pocty = Counter()
        den = od
        try:
            while den <= do:
                prubeh.now_kdyz_je_cas()
                pocty[_zkus_recent(prubeh, den, objid, stav["k_doplneni"], dnes)] += 1
                den += timedelta(days=1)
        except (KoloPreruseno, KeyboardInterrupt):
            log.warning("recent: dostahování nové stanice %s se přerušilo u dne %s; zbytek dostahujte: "
                        "python -m backend.pipeline.run --od %s", objid, den.isoformat(), den.isoformat())
            raise
        log.info("recent, nová stanice %s, %s až %s: %s", objid, od.isoformat(), do.isoformat(), _rozpis(pocty))


# recent_do jen dopředu, na poslední den okna, ze kterého je na disku aspoň jeden soubor.
# Den bez jediného souboru, po kterém už soubory jsou, opravdu chybí: upozornění jednou.
def _posun_recent_do(stav: dict, dny: dict) -> None:
    posledni = max((d for d, pocty in dny.items() if any(pocty[v] for v in NA_DISKU)), default=None)
    if posledni is None or posledni <= stav["recent_do"]:
        return
    for d, pocty in dny.items():
        if stav["recent_do"] < d < posledni and set(pocty) == {fetch.CHYBI}:
            log.warning("recent %s: na serveru není soubor ani jedné stanice z vymezení, den chybí", d.isoformat())
    stav["recent_do"] = posledni


# Zkouší soubory posledních dnů okna, dokud nenajde jeden použitelný (na disku, nebo stažený
# a zapsaný). Soubory k doplnění až nakonec, ale taky (jinak by recent mohl stát navždy).
# Výsledky jdou do zkuseno, takže kontrola nestojí žádný dotaz navíc.
def _server_vydava_recent(prubeh, dny: list, zkuseno: dict, k_doplneni: dict, dnes: date) -> bool:
    kandidati = [(den, objid) for den in dny for objid in prubeh.stanice]
    kandidati.sort(key=lambda dvojice: _jmeno_recent(*dvojice) in k_doplneni)   # False před True
    for den, objid in kandidati:
        vysledek = _zkus_recent(prubeh, den, objid, k_doplneni, dnes)
        if vysledek != UZ_STAZENO:
            zkuseno[(den, objid)] = vysledek
        if vysledek in NA_DISKU:
            return True
    return False


def _zkus_recent(prubeh, den: date, objid: str, k_doplneni: dict, dnes: date) -> str:
    jmeno = _jmeno_recent(den, objid)
    try:
        vysledek = _stahni_recent_soubor(prubeh, den, objid)
    except KoloPreruseno:
        # i soubor, po kterém pojistka ukončí kolo, jde k doplnění, ať nové dny příště nezdrží
        _nepovedeny(prubeh, k_doplneni, jmeno, CHYBA, dnes)
        raise
    if vysledek in (CHYBA, VADNY):
        _nepovedeny(prubeh, k_doplneni, jmeno, vysledek, dnes)
    return vysledek


# Počítají se různé dny, ne kola (dny, kdy počítač neběžel, se nepočítají).
def _nepovedeny(prubeh, k_doplneni: dict, jmeno: str, vysledek: str, dnes: date) -> None:
    zaznam = k_doplneni.setdefault(jmeno, {"dni": 0, "naposledy": "", "chyba": vysledek})
    zaznam["chyba"] = vysledek
    if zaznam["naposledy"] != dnes.isoformat():
        zaznam["dni"] += 1
        zaznam["naposledy"] = dnes.isoformat()
    if zaznam["dni"] >= CEKAT_NA_OPRAVU:
        del k_doplneni[jmeno]
        prubeh.chyba(f"recent: soubor {jmeno} se nepovedl ani v {CEKAT_NA_OPRAVU} různých dnech (poslední "
                     f"chyba výš), dál se nezkouší. Až bude příčina pryč, dostahujte ho: "
                     f"python -m backend.pipeline.run --od {_rozloz_jmeno_recent(jmeno)[0]}")


def _stahni_recent_soubor(prubeh, den: date, objid: str) -> str:
    cil = _cesta_recent(prubeh.s, den, objid)
    if os.path.exists(cil):
        return UZ_STAZENO
    return prubeh.stahni(fetch.adresa("recent", "data", os.path.basename(cil)), cil)


def _jmeno_recent(den: date, objid: str) -> str:
    return f"{den:%Y%m%d}_{objid}.json"             # 20261007_0-203-1-294000.json


def _rozloz_jmeno_recent(jmeno: str) -> tuple:
    datum, objid = jmeno[:-len(".json")].split("_", 1)
    return datetime.strptime(datum, "%Y%m%d").date(), objid


def _cesta_recent(s: dict, den: date, objid: str) -> str:
    return os.path.join(s["recent"], f"{den:%Y-%m}", _jmeno_recent(den, objid))


# Soubory stanic z vymezení z jedné sady historical (daily, monthly …). Co na serveru je a kdy se
# to změnilo, je ve výpisu složky; stahuje se jen chybějící a změněné.
# jen_posledni_rok: u každé stanice jen nejnovější rok (zkouška).
def stahni_historical(prubeh, sada: str, jen_posledni_rok: bool = False) -> None:
    s = prubeh.s
    try:
        polozky = prubeh.vypis(fetch.adresa("historical", "data", sada, ""))
    except fetch.ChybaStahovani as chyba:
        prubeh.chyba(f"historical {sada}: {chyba}")
        return
    soubory = fetch.soubory_stanic(polozky, set(prubeh.stanice))
    if jen_posledni_rok:
        posledni = {}                                  # stanice -> (jméno, stanice, rok, čas)
        for soubor in soubory:
            if soubor[1] not in posledni or soubor[2] > posledni[soubor[1]][2]:
                posledni[soubor[1]] = soubor
        soubory = sorted(posledni.values())
    pocty = Counter()
    for poradi, (jmeno, objid, rok, cas) in enumerate(soubory, start=1):
        prubeh.now_kdyz_je_cas()
        cil = os.path.join(s["historical"], sada, jmeno)
        if _je_aktualni(cil, cas):
            pocty[UZ_STAZENO] += 1
        else:
            stav = prubeh.stahni(fetch.adresa("historical", "data", sada, jmeno), cil, cas_na_serveru=cas)
            pocty[stav] += 1
        if poradi % 500 == 0:                          # průběžná zpráva u dlouhého stahování
            log.info("historical %s: zatím %d z %d (%s)", sada, poradi, len(soubory), _rozpis(pocty))
    log.info("historical %s: souborů stanic z vymezení na serveru: %d; %s", sada, len(soubory), _rozpis(pocty))


# Charakteristiky a měrné křivky stanic z vymezení ze sekce characteristic, stejně jako historical:
# podle výpisu složky jen chybějící a změněné. Křivky mají ve výpisu každý den nový čas, stáhnou
# se tedy znovu, ale do databáze se zapíše jen ta, jejíž obsah se změnil (fetch.BEZE_ZMENY).
def stahni_charakteristiky(prubeh) -> None:
    s = prubeh.s
    for sada in SADY_CHARAKTERISTIK:
        try:
            polozky = prubeh.vypis(fetch.adresa("characteristic", "data", sada, ""))
        except fetch.ChybaStahovani as chyba:
            prubeh.chyba(f"charakteristiky {sada}: {chyba}")
            continue
        soubory = fetch.soubory_charakteristik(polozky, set(prubeh.stanice))
        pocty = Counter()
        for jmeno, objid, cas in soubory:
            prubeh.now_kdyz_je_cas()
            cil = os.path.join(s["charakteristiky"], sada, jmeno)
            if _je_aktualni(cil, cas):
                pocty[UZ_STAZENO] += 1
            else:
                stav = prubeh.stahni(fetch.adresa("characteristic", "data", sada, jmeno), cil, cas_na_serveru=cas)
                pocty[stav] += 1
                if stav == fetch.ZMENENY:              # třeba nová měrná křivka
                    log.info("charakteristiky: %s", prubeh.posledni_hlaseni)
        log.info("charakteristiky %s: souborů stanic z vymezení na serveru: %d; %s", sada, len(soubory), _rozpis(pocty))


# Prázdná složka některé sady: první kolo, nebo se výpis složky minule nepovedl.
def _chybi_charakteristiky(s: dict) -> bool:
    for sada in SADY_CHARAKTERISTIK:
        slozka = os.path.join(s["charakteristiky"], sada)
        if not os.path.isdir(slozka) or not any(jmeno.endswith(".json") for jmeno in os.listdir(slozka)):
            return True
    return False


# Společné věci kola: spojení, složky, stanice a počítání chyb. Nepovedený soubor je:
#  - CHYBA: nepřišel ani po několika pokusech (spojení, server), nebo nejde zapisovat do
#    databáze či na disk. Týká se nejspíš všech souborů, proto po NEPOVEDLO_ZA_SEBOU
#    takových za sebou kolo skončí.
#  - VADNY: server odpověděl, ale soubor nejde použít (403, není JSON, neznámý ukazatel,
#    chyba v programu). Týká se jen jeho, kolo jde dál a do pojistky se nepočítá, jinak by
#    pár trvale vadných souborů zastavilo stahování všech stanic.
class Prubeh:

    def __init__(self, spojeni: sqlite3.Connection, s: dict):
        self.spojeni = spojeni
        self.s = s                    # složky kola (slozky)
        self.stanice = []
        self.chyb = 0                 # chyby za celé kolo
        self.za_sebou = 0             # CHYBA za sebou, bez odpovědi serveru mezi nimi
        self.vypis_chyby_programu = True   # traceback jen u první neočekávané chyby
        self.novych_behu = 0          # nové běhy předpovědi ze souborů now
        self.nove_v_katalogu = set()  # stanice, které do databáze přibyly s dnešním katalogem
        self.posledni_hlaseni = ""    # co hlásil zápis posledního souboru
        self.posledni_now = None      # time.monotonic() posledního kroku now

    def chyba(self, zprava: str) -> None:
        self.chyb += 1
        log.error("%s", zprava)

    def vypis(self, url: str) -> dict:
        # výpis složky se do pojistky počítá stejně jako soubory
        try:
            polozky = fetch.vypis_slozky(url)
        except fetch.ChybaStahovani as chyba:
            if chyba.sit:
                self._nepovedlo_se(str(chyba))
            else:                                # server odpověděl, jen ne výpisem
                self.za_sebou = 0
            raise
        self.za_sebou = 0
        return polozky

    # Stáhne soubor a hned ho zapíše do databáze. Vrátí výsledek fetch.stahni, nebo CHYBA či VADNY.
    # predpovedi = (složka, stanice) u souborů now, jejichž běhy předpovědi se archivují.
    def stahni(self, url: str, cil: str, predpovedi: tuple | None = None,
               cas_na_serveru: datetime | None = None) -> str:
        self.posledni_hlaseni = ""

        def zpracuj(docasny):
            obsah = precti_stazene(docasny, cil)
            self.posledni_hlaseni = load.zapis(self.spojeni, obsah)
            log.debug("%s: %s", cil, self.posledni_hlaseni)
            if predpovedi is not None and _archivuj_predpoved(obsah, docasny, *predpovedi):
                self.novych_behu += 1

        try:
            stav = fetch.stahni(url, cil, zpracuj=zpracuj, cas_na_serveru=cas_na_serveru)
        except fetch.ChybaStahovani as chyba:
            self.chyba(str(chyba))
            if chyba.sit:
                self._nepovedlo_se(str(chyba))
                return CHYBA
            self.za_sebou = 0                    # odpověděl (403, není JSON): jen tento soubor
            return VADNY
        except (parse.ChybaFormatu, load.NesouladSDatabazi, sqlite3.IntegrityError, sqlite3.DataError,
                OverflowError) as chyba:
            # soubor přišel, ale nejde zapsat (hodnota, kterou databáze nepřijme); jen tento soubor
            self.chyba(f"{cil}: soubor se stáhl, ale nezapsal: {chyba}")
            self.za_sebou = 0
            return VADNY
        except (sqlite3.Error, OSError) as chyba:
            # ostatní chyby databáze (zamčená, poškozená) a disku (plný) se týkají všech souborů;
            # až za obsahovými, protože IntegrityError a DataError jsou podtřídy sqlite3.Error
            zprava = f"{cil}: chyba při zápisu: {chyba}"
            self.chyba(zprava)
            self._nepovedlo_se(zprava)
            return CHYBA
        except Exception as chyba:
            # chyba v programu: bere se jako vadný soubor; poprvé do logu i s tracebackem
            self.chyb += 1
            if self.vypis_chyby_programu:
                log.exception("%s: neočekávaná chyba při zpracování souboru", cil)
                self.vypis_chyby_programu = False
            else:
                log.error("%s: neočekávaná chyba při zpracování souboru: %r", cil, chyba)
            self.za_sebou = 0
            return VADNY
        self.za_sebou = 0                        # povedlo se (i „na serveru není“ je odpověď)
        return stav

    def _nepovedlo_se(self, zprava: str) -> None:
        self.za_sebou += 1
        if self.za_sebou >= NEPOVEDLO_ZA_SEBOU:
            raise KoloPreruseno(f"{self.za_sebou} souborů za sebou se nepodařilo stáhnout nebo zapsat "
                                f"(poslední: {zprava}).")

    def now_kdyz_je_cas(self) -> None:
        if self.posledni_now is not None and time.monotonic() - self.posledni_now >= NOW_ZNOVU_PO:
            stahni_now(self)


# Jako parse.precti, jen hlášky parseru uvádějí pravé jméno souboru, ne dočasné .part.
def precti_stazene(docasny: str, cil: str) -> dict:
    return parse.rozeber_obsah(parse.nacti_json(docasny), zdroj=cil)


# Soubor s předpovědí zkopíruje do složky předpovědí pod jménem podle počátku běhu
# (20261005T0500Z_0-203-1-294000.json). True = nový běh.
def _archivuj_predpoved(obsah: dict, docasny: str, slozka: str, objid: str) -> bool:
    casy = [z["ts"] for z in obsah.get("zaznamy", []) if z["tscon_id"].endswith(load.PRIPONA_PREDPOVEDI)]
    if not casy:
        return False
    pocatek = min(casy)                     # časy jde porovnávat jako text
    kratce = pocatek[:10].replace("-", "") + "T" + pocatek[11:16].replace(":", "") + "Z"   # 20261005T0500Z
    archiv = os.path.join(slozka, f"{kratce}_{objid}.json")
    novy = not os.path.exists(archiv)
    os.makedirs(slozka, exist_ok=True)
    with open(docasny, "rb") as zdroj:
        _zapis_naraz(archiv, zdroj.read())
    return novy


def slozky(koren: str) -> dict:
    return {
        "koren": koren,
        "metadata": os.path.join(koren, "metadata"),
        "metadata_hist": os.path.join(koren, "metadata", "historical"),
        "now": os.path.join(koren, "raw", "now"),
        "predpovedi": os.path.join(koren, "raw", "now", "predpovedi"),
        "recent": os.path.join(koren, "raw", "recent"),
        "historical": os.path.join(koren, "raw", "historical"),
        "charakteristiky": os.path.join(koren, "raw", "characteristic"),
        "databaze": os.path.join(koren, "hydro.sqlite"),
        "stav": os.path.join(koren, "stav-stahovani.txt"),
        "zamek": os.path.join(koren, "stahovani.lock"),
        "logy": os.path.join(koren, "logs"),
    }


def _ocekavany_snimek(ted: datetime) -> str:
    # RRRRMMDD nejnovějšího katalogu a číselníku, který už má na serveru být
    hodina, minuta = SNIMEK_METADAT_PO
    den = ted.date() if (ted.hour, ted.minute) >= (hodina, minuta) else ted.date() - timedelta(days=1)
    return f"{den:%Y%m%d}"


def _mistni_snimky(slozka: str) -> dict:
    # {"meta1": "20261010", "meta2": …} podle souborů na disku
    nejnovejsi = {}
    if os.path.isdir(slozka):
        for jmeno in os.listdir(slozka):
            shoda = fetch.VZOR_METADAT_RECENT.fullmatch(jmeno)   # .part se nepočítá
            if shoda and shoda.group(2) > nejnovejsi.get(shoda.group(1), ""):
                nejnovejsi[shoda.group(1)] = shoda.group(2)
    return nejnovejsi


# Soubor na disku má čas změny ze serveru (na sekundy), výpis složky ho má na minuty, proto se
# porovnávají minuty. Jakýkoli rozdíl = stáhnout znovu (nezměněný obsah pozná fetch.stahni).
def _je_aktualni(cesta: str, cas_na_serveru: datetime | None) -> bool:
    if not os.path.exists(cesta) or cas_na_serveru is None:
        return False
    na_disku = datetime.fromtimestamp(int(os.path.getmtime(cesta)), timezone.utc).replace(second=0)
    return na_disku == cas_na_serveru


# None = soubor stavu není (první kolo). Poškozený soubor kolo zastaví, jinak by se recent
# potichu prošel celý znovu od začátku roku.
def _nacti_stav(s: dict) -> dict | None:
    try:
        with open(s["stav"], encoding="utf-8") as soubor:
            obsah = json.load(soubor)
        recent_do = date.fromisoformat(obsah["recent_do"])
        k_doplneni = {}
        for jmeno, zaznam in obsah["k_doplneni"].items():
            if not VZOR_JMENA_RECENT.fullmatch(jmeno):
                raise ValueError(f"jméno souboru {jmeno!r}")
            date.fromisoformat(zaznam["naposledy"])     # jen kontrola tvaru
            k_doplneni[jmeno] = {"dni": int(zaznam["dni"]), "naposledy": zaznam["naposledy"],
                                 "chyba": str(zaznam["chyba"])}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as chyba:
        raise KoloNemuzeZacit(
            f"soubor stavu {s['stav']} nejde přečíst ({chyba!r}). Opravte ho, nebo ho smažte; recent se pak "
            "projde jako v prvním kole (od 1. 1., nebo ode dne zadaného volbou --od).") from None
    return {"recent_do": recent_do, "k_doplneni": k_doplneni}


def _uloz_stav(s: dict, stav: dict) -> None:
    obsah = {"recent_do": stav["recent_do"].isoformat(), "k_doplneni": stav["k_doplneni"]}
    text = json.dumps(obsah, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    _zapis_naraz(s["stav"], text.encode("utf-8"))


# Zápis přes dočasný .part, fsync a přejmenování: na disku je buď celý starý, nebo celý nový soubor.
def _zapis_naraz(cesta: str, data: bytes) -> None:
    docasny = cesta + ".part"
    try:
        with open(docasny, "wb") as soubor:
            soubor.write(data)
            soubor.flush()
            os.fsync(soubor.fileno())
        fetch.nahrad_soubor(docasny, cesta)
    except BaseException:
        try:
            os.remove(docasny)
        except OSError:
            pass
        raise


def _rozpis(pocty: Counter) -> str:
    # Counter({"nový": 80, "na serveru není": 3}) -> "na serveru není: 3, nový: 80"
    return ", ".join(f"{stav}: {pocet}" for stav, pocet in sorted(pocty.items())) or "nic"


# Zámek proti dvěma kolům najednou (třeba ruční --historie a kolo z Plánovače). Kolo drží
# stahovani.lock otevřený a zamčený zámkem systému; druhé ho nezamkne a skončí. Když kolo
# skončí nebo spadne, systém zámek uvolní sám, soubor sám o sobě nic neznamená.
class Zamek:

    def __init__(self, cesta: str):
        self.cesta = cesta
        self._soubor = None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.cesta) or ".", exist_ok=True)
        soubor = open(self.cesta, "ab")          # "a" soubor vytvoří a nic nesmaže
        try:
            _zamkni(soubor)
        except OSError:
            soubor.close()
            raise KoloUzBezi(f"jiné kolo stahování právě běží (zámek {self.cesta}). Tohle kolo končí.") from None
        self._soubor = soubor
        return self

    def __exit__(self, *chyba):
        try:
            _odemkni(self._soubor)
        finally:
            self._soubor.close()
        return False


def _zamkni(soubor) -> None:
    soubor.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(soubor.fileno(), msvcrt.LK_NBLCK, 1)   # první bajt, bez čekání
    else:
        import fcntl
        fcntl.flock(soubor.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _odemkni(soubor) -> None:
    soubor.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(soubor.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(soubor.fileno(), fcntl.LOCK_UN)


class CeskyFormat(logging.Formatter):
    # čas, u upozornění a chyb české označení, zpráva

    OZNACENI = {logging.WARNING: "UPOZORNĚNÍ: ", logging.ERROR: "CHYBA: ", logging.CRITICAL: "CHYBA: "}

    def format(self, zaznam):
        zaznam.oznaceni = self.OZNACENI.get(zaznam.levelno, "")
        return super().format(zaznam)


# Log do logs/stahovani-RRRR-MM.log a do terminálu. Pod pythonw (Plánovač) terminál není
# (sys.stdout je None), pak jen do souboru. Vrátí výstupy, aby šly na konci odebrat.
def nastav_log(slozka: str, podrobne: bool = False) -> list:
    os.makedirs(slozka, exist_ok=True)
    soubor = os.path.join(slozka, f"stahovani-{datetime.now():%Y-%m}.log")
    tvar = CeskyFormat("%(asctime)s  %(oznaceni)s%(message)s", "%Y-%m-%d %H:%M:%S")
    uroven = logging.DEBUG if podrobne else logging.INFO
    vystupy = [logging.FileHandler(soubor, encoding="utf-8")]
    if sys.stdout is not None:
        vystupy.append(logging.StreamHandler(sys.stdout))
    korenovy = logging.getLogger()                   # společný předek všech loggerů, i parseru
    korenovy.setLevel(logging.DEBUG)
    for vystup in vystupy:
        vystup.setFormatter(tvar)
        vystup.setLevel(uroven)
        korenovy.addHandler(vystup)
    return vystupy


def main(argumenty: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.pipeline.run",
        description="Stáhne nová data ČHMÚ a zapíše je do databáze (jedno kolo).")
    parser.add_argument("--zkouska", action="store_true",
                        help="zkušební provoz: jen Bohumín, poslední dva dny, složka data-zkouska")
    parser.add_argument("--historie", action="store_true",
                        help="stáhnout i sekci historical (poprvé to trvá dlouho)")
    parser.add_argument("--hodinova", action="store_true",
                        help="se --historie i hodinová ověřená data (velká: kolem 0,5 MB na stanici a rok)")
    parser.add_argument("--od", metavar="RRRR-MM-DD",
                        help="projít sekci recent od tohoto dne (jinak od posledního kola)")
    parser.add_argument("--podrobne", action="store_true", help="vypisovat i každý zapsaný soubor")
    volby = parser.parse_args(argumenty)

    if volby.hodinova and not volby.historie:
        parser.error("--hodinova jde jen spolu se --historie")
    if volby.hodinova and volby.zkouska:
        parser.error("--hodinova nejde použít se --zkouska")

    ted = datetime.now(timezone.utc)
    recent_od = None
    if volby.od:
        if volby.zkouska:
            parser.error("--od nejde použít se --zkouska (zkouška stahuje vždy dva poslední dny)")
        try:
            recent_od = date.fromisoformat(volby.od)
        except ValueError:
            parser.error(f"--od: datum musí mít tvar RRRR-MM-DD, je tam {volby.od!r}")
        # recent má jen letošek do včerejška; starší den = tisíce zbytečných dotazů
        zacatek_roku, vcera = date(ted.year, 1, 1), ted.date() - timedelta(days=1)
        if vcera < zacatek_roku:
            parser.error("--od: dnes (UTC) je 1. ledna, letošní dny v sekci recent ještě nejsou")
        if not zacatek_roku <= recent_od <= vcera:
            parser.error(f"--od: sekce recent má jen dny od {zacatek_roku} do včerejška ({vcera}). "
                         "Starší data jsou v sekci historical (volba --historie).")

    koren = SLOZKA_ZKOUSKY if volby.zkouska else SLOZKA_DAT
    vystupy = nastav_log(slozky(koren)["logy"], volby.podrobne)
    try:
        kod = kolo(koren, historie=volby.historie, recent_od=recent_od, zkouska=volby.zkouska, ted=ted,
                   hodinova=volby.hodinova)
        if volby.zkouska and kod != 2 and sys.stdout is not None:
            print()
            db.main(slozky(koren)["databaze"])          # přehled zkušební databáze
        return kod
    except KeyboardInterrupt:
        log.warning("kolo přerušeno klávesami Ctrl+C; co se stihlo uložit, platí")
        return 1
    except Exception:
        # chyba v programu; z Plánovače by se o ní jinak nikdo nedozvěděl
        log.exception("neočekávaná chyba, kolo skončilo")
        return 1
    finally:
        for vystup in vystupy:
            logging.getLogger().removeHandler(vystup)
            vystup.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))