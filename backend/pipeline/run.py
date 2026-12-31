# Hlavní skript stahovací pipeline: stáhne nová data ČHMÚ a IMGW a zapíše je do SQLite.
# Spuštění: python -m backend.pipeline.run [--historie [--hodinova] | --od RRRR-MM-DD | --zkouska] [--bez-imgw | --jen-imgw]
#           [--imgw-denni ROKY] [--imgw-telemetrie ROKY] [--imgw-predpovedi ROKY]
# Průběh kola: metadata -> stanice -> now -> recent -> charakteristiky -> historical -> IMGW (API, výstrahy, komunikáty, archiv).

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
from backend.pipeline import fetch, imgw, imgw_archiv, imgw_komunikat, imgw_vystrahy, load, parse, povodi

log = logging.getLogger(__name__)

SLOZKA_DAT = "data"
SLOZKA_ZKOUSKY = "data-zkouska"
VYMEZENI = "stanice_povodi_odry.csv"
ROZVODNICE = "rozvodnice.geojson"
PRIDAVAT_NOVE_STANICE = True
NEJVIC_NOVYCH_STANIC = 5          # pojistka proti podezřele velkému přírůstku stanic najednou

HISTORICKE_SADY = ("daily", "monthly")
HODINOVA_SADA = "hourly"
SADY_CHARAKTERISTIK = ("hydrological_characteristic", "discharge_rating_curve")

ZKUSEBNI_STANICE = ("0-203-1-294000",)   # Bohumín
PREKRYV_RECENT = 2                # o kolik dní zpět se recent prochází znovu
NEPOVEDLO_ZA_SEBOU = 5            # po tolika síťových/zápisových chybách v řadě kolo skončí
CEKAT_NA_OPRAVU = 7               # po kolika různých dnech se nepovedený recent vzdá
NOW_ZNOVU_PO = 50 * 60            # s, u dlouhých běhů průběžně obnovujeme now
SNIMEK_METADAT_PO = (23, 5)       # nové meta1/meta2 vznikají ve 23:01 UTC

UZ_STAZENO = "už staženo"
CHYBA = "chyba"
VADNY = "vadný"
K_DOPLNENI = "k doplnění"
NA_DISKU = (UZ_STAZENO, fetch.NOVY, fetch.ZMENENY, fetch.BEZE_ZMENY)
VZOR_JMENA_RECENT = re.compile(r"\d{8}_0-\d+-\d+-[0-9A-Za-z]+\.json", re.ASCII)


class KoloPreruseno(Exception):
    pass


class KoloNemuzeZacit(Exception):
    pass


class KoloUzBezi(KoloNemuzeZacit):
    pass


def kolo(koren: str = SLOZKA_DAT, historie: bool = False, recent_od: date | None = None,
         zkouska: bool = False, ted: datetime | None = None, hodinova: bool = False,
         bez_imgw: bool = False, jen_imgw: bool = False, imgw_denni: tuple[int, int] | None = None,
         imgw_telemetrie: tuple[int, int] | None = None, imgw_predpovedi: tuple[int, int] | None = None) -> int:
    pevny_cas = ted is not None
    aktualni_cas = (lambda: ted) if pevny_cas else (lambda: datetime.now(timezone.utc))
    archiv = bool(imgw_denni or imgw_telemetrie or imgw_predpovedi)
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
                # při --jen-imgw (každých 10 min) přírůstky tabulek do logu nepíšeme
                sledovat = archiv or not jen_imgw
                if sledovat:
                    db.sleduj_zmeny(spojeni)
                chyba_chmu = None
                if jen_imgw:
                    log.info("kolo stahování, jen IMGW: složka %s", s["koren"])
                else:
                    try:
                        _kolo(prubeh, historie, recent_od, zkouska, aktualni_cas(), hodinova,
                              aktualni_cas=aktualni_cas)
                    except Exception as chyba:
                        # zápisy běží přes with spojeni, po chybě nezůstane otevřená transakce
                        chyba_chmu = chyba
                # stáhneme IMGW i po chybě ČHMÚ (API nedává data zpětně); vlastní čítač chyb v řadě
                if not bez_imgw:
                    if chyba_chmu is not None:
                        log.info("kroky ČHMÚ skončily chybou (popis je níž), polská data se stáhnou i tak")
                    prubeh.za_sebou = 0
                    imgw.krok(prubeh, zkouska)
                    if not zkouska:
                        krok_predpovedi_imgw(prubeh)
                    if archiv:
                        krok_imgw_archiv(prubeh, imgw_denni, imgw_telemetrie, imgw_predpovedi, zkouska, aktualni_cas())
                    elif not (jen_imgw or zkouska):
                        doplnuj_telemetrii(prubeh, aktualni_cas())
                        doplnuj_rocni(prubeh, aktualni_cas())
                if chyba_chmu is not None:
                    raise chyba_chmu
                zmeny = db.zmeny(spojeni) if sledovat else {}
                _uloz_do_hlavniho_souboru(spojeni)
            except sqlite3.Error as chyba:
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
        if tabulka in zmeny:
            log.info("databáze, %s: %+d", popis, zmeny[tabulka])
    log.info("kolo skončilo za %.0f s, chyb: %d", time.monotonic() - zacatek, prubeh.chyb)
    return 1 if prubeh.chyb else 0


def _kolo(prubeh, historie: bool, recent_od: date | None, zkouska: bool, ted: datetime,
          hodinova: bool = False, aktualni_cas=None) -> None:
    s = prubeh.s
    log.info("kolo stahování: složka %s%s", s["koren"], ", ZKUŠEBNÍ PROVOZ" if zkouska else "")
    stav = None if zkouska else _nacti_stav(s)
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
                prubeh.chyb += 1
                log.exception("kontrola nových stanic: neočekávaná chyba, stahují se stanice jako dosud")
        if pridane:
            prubeh.stanice = stanice_z_databaze(prubeh)
        log.info("stanic ke stažení: %d", len(prubeh.stanice))

        stahni_now(prubeh)
        krok_recent(prubeh, aktualni_cas() if aktualni_cas is not None else ted, recent_od, zkouska, stav,
                    nove_stanice=pridane)

        if historie or zkouska or novy_katalog or _chybi_charakteristiky(s):
            stahni_charakteristiky(prubeh)

        if historie or zkouska:
            sady = HISTORICKE_SADY + ((HODINOVA_SADA,) if hodinova and not zkouska else ())
            for sada in sady:
                stahni_historical(prubeh, sada, jen_posledni_rok=zkouska)
    except KoloPreruseno as chyba:
        prubeh.chyb += 1
        log.error("%s Kolo končí, příští to zkusí znovu.", chyba)


# pojistka proti chybějící DB, když už na disku leží stažené soubory
def _zkontroluj_smazanou_databazi(s: dict, zkouska: bool) -> None:
    if os.path.exists(s["databaze"]):
        return
    for slozka in (s["metadata"], s["now"], s["recent"], s["historical"], s["charakteristiky"], s["imgw_hydro"],
                   s["imgw_vystrahy"], s["imgw_komunikaty"], s["imgw_archiv"]):
        for _, _, jmena in os.walk(slozka):
            if any(jmeno.endswith((".json", ".json.zip", ".json.gz")) or parse.druh_archivu_imgw(jmeno)
                   for jmeno in jmena):
                if zkouska:
                    rada = f"Smažte celou zkušební složku {s['koren']} a spusťte zkoušku znovu."
                else:
                    rada = ("Nejdřív naplňte databázi ze stažených souborů: "
                            f"python -m backend.pipeline.load data-input {s['koren']}")
                raise KoloNemuzeZacit(f"databáze {s['databaze']} neexistuje, ale ve složce {slozka} "
                                      f"už jsou stažená data. {rada}")


def _uloz_do_hlavniho_souboru(spojeni: sqlite3.Connection) -> None:
    # PASSIVE checkpoint nepřekáží běžícímu API
    try:
        spojeni.execute("PRAGMA wal_checkpoint(PASSIVE)")
    except sqlite3.Error as chyba:
        log.warning("databázi se na konci kola nepodařilo uložit do hlavního souboru (%s); "
                    "data jsou v souboru hydro.sqlite-wal a přenesou se později", chyba)


# výstrahy a předpovědi IMGW, chyba jedné větve nezastaví druhou ani zbytek kola
def krok_predpovedi_imgw(prubeh) -> None:
    for co, stahni in (("výstrahy", imgw_vystrahy.krok), ("předpovědi", imgw_komunikat.krok)):
        prubeh.za_sebou = 0
        try:
            stahni(prubeh, datetime.now(timezone.utc))   # čas stažení, ne začátek kola
        except KoloPreruseno as chyba:
            prubeh.chyb += 1
            log.error("%s IMGW %s se zkusí v příštím kole.", chyba, co)
        except Exception:
            prubeh.chyb += 1
            log.exception("IMGW %s: neočekávaná chyba při stahování", co)


# archiv IMGW za zadané hydrologické roky (při chybějících HD/QD/TD stáhne historický číselník ČHMÚ)
def krok_imgw_archiv(prubeh, denni: tuple[int, int] | None, telemetrie: tuple[int, int] | None,
                     predpovedi: tuple[int, int] | None, zkouska: bool, ted: datetime) -> None:
    prubeh.za_sebou = 0
    try:
        if denni and imgw_archiv.chybi_ukazatele(prubeh.spojeni, imgw_archiv.UKAZATELE_DENNI):
            log.info("IMGW denní data: v číselníku ukazatelů chybí denní ukazatele (HD, QD, TD), "
                     "stahuji historický číselník ČHMÚ")
            stahni_historicka_metadata(prubeh)
        # předpovědi první, je jich málo a telemetrie za víc let se stahuje hodiny
        if predpovedi and not zkouska:
            imgw_komunikat.stahni_archiv(prubeh, predpovedi, ted, imgw_archiv.Hlidac(prubeh, zkouska))
        if denni or telemetrie:
            imgw_archiv.krok(prubeh, denni=denni, telemetrie=telemetrie, zkouska=zkouska, ted=ted)
    except KoloPreruseno as chyba:
        prubeh.chyb += 1
        log.error("%s Stahování archivu IMGW končí, při dalším spuštění naváže.", chyba)
    except Exception:
        prubeh.chyb += 1
        log.exception("IMGW archiv: neočekávaná chyba, zbytek archivu se v tomhle kole nestáhne")


# v hodinovém kole doplní další vydaný měsíc telemetrie IMGW, chyba neshodí kolo
def doplnuj_telemetrii(prubeh, ted: datetime) -> None:
    prubeh.za_sebou = 0
    try:
        imgw_archiv.doplnuj_telemetrii(prubeh, ted)
    except KoloPreruseno as chyba:
        prubeh.chyb += 1
        log.error("%s Telemetrie IMGW se zkusí v příštím kole.", chyba)
    except Exception:
        prubeh.chyb += 1
        log.exception("IMGW telemetrie: neočekávaná chyba při průběžném doplňování")


# v hodinovém kole jednou denně zkontroluje roční archiv IMGW, chyba neshodí kolo
def doplnuj_rocni(prubeh, ted: datetime) -> None:
    prubeh.za_sebou = 0
    try:
        imgw_archiv.doplnuj_rocni(prubeh, ted)
    except KoloPreruseno as chyba:
        prubeh.chyb += 1
        log.error("%s Roční archiv IMGW se zkusí v příštím kole.", chyba)
    except Exception:
        prubeh.chyb += 1
        log.exception("IMGW roční archiv: neočekávaná chyba při průběžném doplňování")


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
    for druh in ("meta2", "meta1"):   # číselník před katalogem
        jmeno = nejnovejsi.get(druh)
        if jmeno is None:
            prubeh.chyba(f"metadata: ve výpisu složky recent/metadata není žádný soubor {druh}")
            continue
        cil = os.path.join(s["metadata"], jmeno)
        if os.path.exists(cil):
            continue
        zname = _vsechny_stanice(prubeh.spojeni) if druh == "meta1" else set()
        stav = prubeh.stahni(fetch.adresa("recent", "metadata", jmeno), cil)
        if stav not in (CHYBA, VADNY):
            log.info("metadata: %s %s%s", jmeno, stav, f" ({prubeh.posledni_hlaseni})" if prubeh.posledni_hlaseni else "")
        if druh == "meta1" and stav in (fetch.NOVY, fetch.ZMENENY):
            novy_katalog = True
            if zname:
                prubeh.nove_v_katalogu = _vsechny_stanice(prubeh.spojeni) - zname
    return novy_katalog


def _vsechny_stanice(spojeni: sqlite3.Connection) -> set:
    return {radek[0] for radek in spojeni.execute("SELECT station_id FROM station WHERE provider = 'CHMU'")}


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


def stanice_z_databaze(prubeh) -> list[str]:
    s = prubeh.s
    dotaz = "SELECT station_id FROM station WHERE provider = 'CHMU' AND chp_2 IS NOT NULL ORDER BY station_id"
    stanice = [radek[0] for radek in prubeh.spojeni.execute(dotaz)]
    if stanice:
        return stanice

    soubor = os.path.join(s["koren"], VYMEZENI)
    if prubeh.spojeni.execute("SELECT 1 FROM station WHERE provider = 'CHMU' LIMIT 1").fetchone() is None:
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


# po novém katalogu zkontroluje stanice mimo vymezení a ty v povodí Odry připíše do CSV a DB
def pridej_nove_stanice(prubeh) -> list[str]:
    kandidati = povodi.stanice_mimo_vymezeni(prubeh.spojeni)
    nove = [k for k in kandidati if k["station_id"] in prubeh.nove_v_katalogu]
    uvnitr = _v_povodi(prubeh, kandidati, nove)
    if uvnitr is None:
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
        prubeh.chyb += 1
        log.exception("kontrola nových stanic se nepovedla (vrstva %s), zkusí se s příštím katalogem", vrstva)
    for k in nove:
        log.warning("katalog: nová stanice %s; jestli leží v povodí Odry, teď nejde ověřit", povodi.popis(k))
    return None


def _pripis_do_vymezeni(soubor: str, pridat: list[dict], uvnitr: dict) -> None:
    ve_vymezeni = {p["station_id"] for p in parse.precti_vymezeni(soubor)}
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


# stahování recent se stavem v stav-stahovani.txt (test dostupnosti -> okno -> retry -> nové stanice)
def krok_recent(prubeh, ted: datetime, recent_od: date | None, zkouska: bool, stav: dict | None,
                nove_stanice: list[str] = ()) -> None:
    s = prubeh.s
    vcera = ted.date() - timedelta(days=1)
    if zkouska:
        od = vcera - timedelta(days=1)
        stav = {"recent_do": od - timedelta(days=1), "k_doplneni": {}}
    elif stav is None:
        od = recent_od or date(ted.year, 1, 1)
        stav = {"recent_do": od - timedelta(days=1), "k_doplneni": {}}
    else:
        od = stav["recent_do"] - timedelta(days=PREKRYV_RECENT)
        if recent_od:
            od = min(od, recent_od)
    if od > vcera:
        return
    zacato = False
    try:
        if _projdi_recent(prubeh, od, vcera, stav, ted.date()) and nove_stanice:
            zacato = True
            _dostahuj_nove(prubeh, nove_stanice, date(ted.year, 1, 1), od - timedelta(days=1), stav, ted.date())
    finally:
        if nove_stanice and not zacato:
            log.warning("recent: letošní data nových stanic (%s) se nedostahovala; dostahujte je: "
                        "python -m backend.pipeline.run --od %s", ", ".join(nove_stanice), date(ted.year, 1, 1))
        if not zkouska:
            try:
                _uloz_stav(s, stav)
            except OSError as chyba:
                prubeh.chyba(f"{s['stav']}: stav nejde uložit ({chyba}); příští kolo projde recent jako tohle")


def _projdi_recent(prubeh, od: date, do: date, stav: dict, dnes: date) -> bool:
    k_doplneni = stav["k_doplneni"]
    zkuseno = {}

    # rychlá kontrola na posledních 3 dnech, ať při výpadku neprojíždíme zbytečně celé okno
    kontrolni = [d for d in (do - timedelta(days=2), do - timedelta(days=1), do) if d >= od]
    if len(kontrolni) > 1:
        pred_kontrolou = {jmeno: dict(zaznam) for jmeno, zaznam in k_doplneni.items()}
        if not _server_vydava_recent(prubeh, kontrolni, zkuseno, k_doplneni, dnes):
            k_doplneni.clear()
            k_doplneni.update(pred_kontrolou)
            prubeh.chyba(f"recent: za {kontrolni[0]} až {do} nejde získat ani jeden použitelný soubor "
                         f"({_rozpis(Counter(zkuseno.values()))}). Buď server soubory nevydává, nebo nejdou "
                         "zpracovat (chyby výš); krok recent se v tomhle kole vynechá")
            return False

    dny = {}
    den = od
    while den <= do:
        prubeh.now_kdyz_je_cas()
        pocty = Counter()
        for objid in prubeh.stanice:
            if (den, objid) in zkuseno:
                vysledek = zkuseno[(den, objid)]
            elif _jmeno_recent(den, objid) in k_doplneni and not os.path.exists(_cesta_recent(prubeh.s, den, objid)):
                vysledek = K_DOPLNENI
            else:
                vysledek = _zkus_recent(prubeh, den, objid, k_doplneni, dnes)
                if vysledek != UZ_STAZENO:
                    zkuseno[(den, objid)] = vysledek
            pocty[vysledek] += 1
        dny[den] = pocty
        if set(pocty) - {UZ_STAZENO, fetch.CHYBI, K_DOPLNENI}:
            log.info("recent %s: %s", den.isoformat(), _rozpis(pocty))
        den += timedelta(days=1)

    _posun_recent_do(stav, dny)

    # dříve nepovedené soubory zkusíme až na konci, aby nebrzdily čerstvé dny
    stanice = set(prubeh.stanice)
    for jmeno in sorted(k_doplneni):
        den, objid = _rozloz_jmeno_recent(jmeno)
        if objid not in stanice:
            del k_doplneni[jmeno]
            continue
        if os.path.exists(_cesta_recent(prubeh.s, den, objid)):
            del k_doplneni[jmeno]
            continue
        if (den, objid) in zkuseno:
            vysledek = zkuseno[(den, objid)]
            if vysledek != fetch.CHYBI:
                continue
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


def _posun_recent_do(stav: dict, dny: dict) -> None:
    posledni = max((d for d, pocty in dny.items() if any(pocty[v] for v in NA_DISKU)), default=None)
    if posledni is None or posledni <= stav["recent_do"]:
        return
    for d, pocty in dny.items():
        if stav["recent_do"] < d < posledni and set(pocty) == {fetch.CHYBI}:
            log.warning("recent %s: na serveru není soubor ani jedné stanice z vymezení, den chybí", d.isoformat())
    stav["recent_do"] = posledni


def _server_vydava_recent(prubeh, dny: list, zkuseno: dict, k_doplneni: dict, dnes: date) -> bool:
    kandidati = [(den, objid) for den in dny for objid in prubeh.stanice]
    kandidati.sort(key=lambda dvojice: _jmeno_recent(*dvojice) in k_doplneni)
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
        _nepovedeny(prubeh, k_doplneni, jmeno, CHYBA, dnes)
        raise
    if vysledek in (CHYBA, VADNY):
        _nepovedeny(prubeh, k_doplneni, jmeno, vysledek, dnes)
    return vysledek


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
    return f"{den:%Y%m%d}_{objid}.json"


def _rozloz_jmeno_recent(jmeno: str) -> tuple:
    datum, objid = jmeno[:-len(".json")].split("_", 1)
    return datetime.strptime(datum, "%Y%m%d").date(), objid


def _cesta_recent(s: dict, den: date, objid: str) -> str:
    return os.path.join(s["recent"], f"{den:%Y-%m}", _jmeno_recent(den, objid))


def stahni_historical(prubeh, sada: str, jen_posledni_rok: bool = False) -> None:
    s = prubeh.s
    try:
        polozky = prubeh.vypis(fetch.adresa("historical", "data", sada, ""))
    except fetch.ChybaStahovani as chyba:
        prubeh.chyba(f"historical {sada}: {chyba}")
        return
    soubory = fetch.soubory_stanic(polozky, set(prubeh.stanice))
    if jen_posledni_rok:
        posledni = {}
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
        if poradi % 500 == 0:
            log.info("historical %s: zatím %d z %d (%s)", sada, poradi, len(soubory), _rozpis(pocty))
    log.info("historical %s: souborů stanic z vymezení na serveru: %d; %s", sada, len(soubory), _rozpis(pocty))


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
                if stav == fetch.ZMENENY:
                    log.info("charakteristiky: %s", prubeh.posledni_hlaseni)
        log.info("charakteristiky %s: souborů stanic z vymezení na serveru: %d; %s", sada, len(soubory), _rozpis(pocty))


def _chybi_charakteristiky(s: dict) -> bool:
    for sada in SADY_CHARAKTERISTIK:
        slozka = os.path.join(s["charakteristiky"], sada)
        if not os.path.isdir(slozka) or not any(jmeno.endswith(".json") for jmeno in os.listdir(slozka)):
            return True
    return False


# stav jednoho běhu (CHYBA = výpadek sítě/DB pro pojistku, VADNY = problém jednoho souboru)
class Prubeh:

    def __init__(self, spojeni: sqlite3.Connection, s: dict):
        self.spojeni = spojeni
        self.s = s
        self.stanice = []
        self.chyb = 0
        self.za_sebou = 0
        self.vypis_chyby_programu = True
        self.novych_behu = 0
        self.nove_v_katalogu = set()
        self.posledni_hlaseni = ""
        self.posledni_now = None

    def chyba(self, zprava: str) -> None:
        self.chyb += 1
        log.error("%s", zprava)

    def vypis(self, url: str, pasmo: str | None = None, slozky: bool = False) -> dict:
        try:
            polozky = fetch.vypis_slozky(url, pasmo=pasmo, slozky=slozky)
        except fetch.ChybaStahovani as chyba:
            if chyba.sit:
                self._nepovedlo_se(str(chyba))
            else:
                self.za_sebou = 0
            raise
        self.za_sebou = 0
        return polozky

    # zpracovani(docasny) -> hlášení: vlastní zápis místo souboru JSON (archiv IMGW)
    def stahni(self, url: str, cil: str, predpovedi: tuple | None = None,
               cas_na_serveru: datetime | None = None, zpracovani=None) -> str:
        self.posledni_hlaseni = ""

        def zpracuj(docasny):
            if zpracovani is not None:
                self.posledni_hlaseni = zpracovani(docasny)
                return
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
            self.za_sebou = 0
            return VADNY
        except (parse.ChybaFormatu, load.NesouladSDatabazi, sqlite3.IntegrityError, sqlite3.DataError,
                OverflowError) as chyba:
            self.chyba(f"{cil}: soubor se stáhl, ale nezapsal: {chyba}")
            self.za_sebou = 0
            return VADNY
        except (sqlite3.Error, OSError) as chyba:
            # musí být až za IntegrityError/DataError, které dědí ze sqlite3.Error
            zprava = f"{cil}: chyba při zápisu: {chyba}"
            self.chyba(zprava)
            self._nepovedlo_se(zprava)
            return CHYBA
        except Exception as chyba:
            self.chyb += 1
            if self.vypis_chyby_programu:
                log.exception("%s: neočekávaná chyba při zpracování souboru", cil)
                self.vypis_chyby_programu = False
            else:
                log.error("%s: neočekávaná chyba při zpracování souboru: %r", cil, chyba)
            self.za_sebou = 0
            return VADNY
        self.za_sebou = 0
        return stav

    def _nepovedlo_se(self, zprava: str) -> None:
        self.za_sebou += 1
        if self.za_sebou >= NEPOVEDLO_ZA_SEBOU:
            raise KoloPreruseno(f"{self.za_sebou} souborů za sebou se nepodařilo stáhnout nebo zapsat "
                                f"(poslední: {zprava}).")

    def now_kdyz_je_cas(self) -> None:
        if self.posledni_now is not None and time.monotonic() - self.posledni_now >= NOW_ZNOVU_PO:
            stahni_now(self)


def precti_stazene(docasny: str, cil: str) -> dict:
    return parse.rozeber_obsah(parse.nacti_json(docasny), zdroj=cil)


# ranní běhy předpovědi jsou jen v now (recent je nemá), kopie proto archivujeme zvlášť
def _archivuj_predpoved(obsah: dict, docasny: str, slozka: str, objid: str) -> bool:
    casy = [z["ts"] for z in obsah.get("zaznamy", []) if z["tscon_id"].endswith(load.PRIPONA_PREDPOVEDI)]
    if not casy:
        return False
    pocatek = min(casy)
    kratce = pocatek[:10].replace("-", "") + "T" + pocatek[11:16].replace(":", "") + "Z"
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
        "imgw_k_zapisu": os.path.join(koren, "raw", "imgw", "k_zapisu"),
        "imgw_hydro": os.path.join(koren, "raw", "imgw", "hydro"),
        "imgw_vystrahy": os.path.join(koren, "raw", "imgw", "vystrahy"),
        "imgw_komunikaty": os.path.join(koren, "raw", "imgw", imgw_komunikat.KOMUNIKATY),
        "imgw_archiv": os.path.join(koren, "raw", "imgw", "archiv"),
        "databaze": os.path.join(koren, "hydro.sqlite"),
        "stav": os.path.join(koren, "stav-stahovani.txt"),
        "zamek": os.path.join(koren, "stahovani.lock"),
        "logy": os.path.join(koren, "logs"),
    }


def _ocekavany_snimek(ted: datetime) -> str:
    hodina, minuta = SNIMEK_METADAT_PO
    den = ted.date() if (ted.hour, ted.minute) >= (hodina, minuta) else ted.date() - timedelta(days=1)
    return f"{den:%Y%m%d}"


def _mistni_snimky(slozka: str) -> dict:
    nejnovejsi = {}
    if os.path.isdir(slozka):
        for jmeno in os.listdir(slozka):
            shoda = fetch.VZOR_METADAT_RECENT.fullmatch(jmeno)
            if shoda and shoda.group(2) > nejnovejsi.get(shoda.group(1), ""):
                nejnovejsi[shoda.group(1)] = shoda.group(2)
    return nejnovejsi


# přesunuto do fetch.py, používá ho i imgw_archiv.py
_je_aktualni = fetch.je_aktualni


def _nacti_stav(s: dict) -> dict | None:
    try:
        with open(s["stav"], encoding="utf-8") as soubor:
            obsah = json.load(soubor)
        recent_do = date.fromisoformat(obsah["recent_do"])
        k_doplneni = {}
        for jmeno, zaznam in obsah["k_doplneni"].items():
            if not VZOR_JMENA_RECENT.fullmatch(jmeno):
                raise ValueError(f"jméno souboru {jmeno!r}")
            date.fromisoformat(zaznam["naposledy"])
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


# přesunuto do fetch.py kvůli cyklickému importu s imgw.py
_zapis_naraz = fetch.zapis_naraz


def _rozpis(pocty: Counter) -> str:
    return ", ".join(f"{stav}: {pocet}" for stav, pocet in sorted(pocty.items())) or "nic"


# OS zámek na souboru stahovani.lock proti souběžným kolům
class Zamek:

    def __init__(self, cesta: str):
        self.cesta = cesta
        self._soubor = None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.cesta) or ".", exist_ok=True)
        soubor = open(self.cesta, "ab")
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
        msvcrt.locking(soubor.fileno(), msvcrt.LK_NBLCK, 1)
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
    OZNACENI = {logging.WARNING: "UPOZORNĚNÍ: ", logging.ERROR: "CHYBA: ", logging.CRITICAL: "CHYBA: "}

    def format(self, zaznam):
        zaznam.oznaceni = self.OZNACENI.get(zaznam.levelno, "")
        return super().format(zaznam)


def nastav_log(slozka: str, podrobne: bool = False) -> list:
    os.makedirs(slozka, exist_ok=True)
    soubor = os.path.join(slozka, f"stahovani-{datetime.now():%Y-%m}.log")
    tvar = CeskyFormat("%(asctime)s  %(oznaceni)s%(message)s", "%Y-%m-%d %H:%M:%S")
    uroven = logging.DEBUG if podrobne else logging.INFO
    vystupy = [logging.FileHandler(soubor, encoding="utf-8")]
    if sys.stdout is not None:   # pod pythonw.exe terminál není
        vystupy.append(logging.StreamHandler(sys.stdout))
    korenovy = logging.getLogger()
    korenovy.setLevel(logging.DEBUG)
    for vystup in vystupy:
        vystup.setFormatter(tvar)
        vystup.setLevel(uroven)
        korenovy.addHandler(vystup)
    return vystupy


def main(argumenty: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.pipeline.run",
        description="Stáhne nová data ČHMÚ a IMGW a zapíše je do databáze (jedno kolo).")
    parser.add_argument("--zkouska", action="store_true",
                        help="zkušební provoz: jen Bohumín (a z IMGW Chałupki), poslední dva dny, složka data-zkouska")
    parser.add_argument("--historie", action="store_true",
                        help="stáhnout i sekci historical (poprvé to trvá dlouho)")
    parser.add_argument("--hodinova", action="store_true",
                        help="se --historie i hodinová ověřená data (velká: kolem 0,5 MB na stanici a rok)")
    parser.add_argument("--od", metavar="RRRR-MM-DD",
                        help="projít sekci recent od tohoto dne (jinak od posledního kola)")
    parser.add_argument("--podrobne", action="store_true", help="vypisovat i každý zapsaný soubor")
    parser.add_argument("--bez-imgw", action="store_true", help="nestahovat polská data IMGW")
    parser.add_argument("--jen-imgw", action="store_true",
                        help="stáhnout jen polská data IMGW (samostatná úloha po 10 minutách)")
    parser.add_argument("--imgw-denni", metavar="ROKY",
                        help="stáhnout i roční archiv IMGW (denní ověřená data, ledové jevy a měsíční, půlroční "
                             "a roční charakteristiky) za hydrologické roky, např. 2025 nebo 1991-2025 "
                             "(rok 2025 = 1. 11. 2024 až 31. 10. 2025, data jsou od roku 1951)")
    parser.add_argument("--imgw-telemetrie", metavar="ROKY",
                        help="stáhnout i desetiminutová data IMGW z telemetrie za hydrologické roky, např. 2027 "
                             "(od roku 2008, v databázi asi 1,5 GB na rok)")
    parser.add_argument("--imgw-predpovedi", metavar="ROKY",
                        help="stáhnout i starší předpovědi stavů IMGW z denních komunikátů za hydrologické roky, "
                             "např. 2021-2027 (od ledna 2021, asi 80 MB na rok)")
    volby = parser.parse_args(argumenty)

    if volby.bez_imgw and volby.jen_imgw:
        parser.error("--bez-imgw a --jen-imgw nejdou použít spolu")
    if volby.jen_imgw and (volby.historie or volby.od or volby.zkouska):
        parser.error("--jen-imgw nejde použít se --historie, --od ani --zkouska")

    if volby.hodinova and not volby.historie:
        parser.error("--hodinova jde jen spolu se --historie")
    if volby.hodinova and volby.zkouska:
        parser.error("--hodinova nejde použít se --zkouska")

    ted = datetime.now(timezone.utc)
    letos = imgw_archiv.hydrologicky_rok(ted.date())
    imgw_denni = _hydrologicke_roky(parser, "--imgw-denni", volby.imgw_denni, imgw_archiv.PRVNI_ROK_DENNI, letos)
    imgw_telemetrie = _hydrologicke_roky(parser, "--imgw-telemetrie", volby.imgw_telemetrie,
                                         imgw_archiv.PRVNI_MESIC_TELEMETRIE[0], letos)
    imgw_predpovedi = _hydrologicke_roky(parser, "--imgw-predpovedi", volby.imgw_predpovedi,
                                         imgw_komunikat.PRVNI_MESIC_ARCHIVU[0], letos)
    if (imgw_denni or imgw_telemetrie or imgw_predpovedi) and volby.bez_imgw:
        parser.error("--imgw-denni, --imgw-telemetrie ani --imgw-predpovedi nejdou použít s --bez-imgw")
    if imgw_predpovedi and volby.zkouska:
        parser.error("--imgw-predpovedi nejde použít se --zkouska")

    recent_od = None
    if volby.od:
        if volby.zkouska:
            parser.error("--od nejde použít se --zkouska (zkouška stahuje vždy dva poslední dny)")
        try:
            recent_od = date.fromisoformat(volby.od)
        except ValueError:
            parser.error(f"--od: datum musí mít tvar RRRR-MM-DD, je tam {volby.od!r}")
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
                   hodinova=volby.hodinova, bez_imgw=volby.bez_imgw, jen_imgw=volby.jen_imgw,
                   imgw_denni=imgw_denni, imgw_telemetrie=imgw_telemetrie, imgw_predpovedi=imgw_predpovedi)
        if volby.zkouska and kod != 2 and sys.stdout is not None:
            print()
            db.main(slozky(koren)["databaze"])
        return kod
    except KeyboardInterrupt:
        log.warning("kolo přerušeno klávesami Ctrl+C; co se stihlo uložit, platí")
        return 1
    except Exception:
        log.exception("neočekávaná chyba, kolo skončilo")
        return 1
    finally:
        for vystup in vystupy:
            logging.getLogger().removeHandler(vystup)
            vystup.close()


def _hydrologicke_roky(parser, volba: str, text: str | None, prvni: int, letos: int) -> tuple[int, int] | None:
    if text is None:
        return None
    try:
        od, do = imgw_archiv.roky(text)
    except ValueError as chyba:
        parser.error(f"{volba}: {chyba}")
    if od < prvni or do > letos:
        parser.error(f"{volba}: hydrologické roky jdou od {prvni} do {letos} (letošní hydrologický rok {letos} "
                     f"trvá od 1. 11. {letos - 1} do 31. 10. {letos})")
    return od, do


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))