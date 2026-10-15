"""
run.py -- jedno kolo stahování: stáhne ze serveru ČHMÚ, co je nového,
a hned to zapíše do databáze.

Místo v programu:  stažení (fetch.py) -> parser (parse.py) -> zápis (load.py) -> databáze

run.py je dirigent. Rozhoduje, co se stahuje a v jakém pořadí; samotnou
práci dělají ostatní moduly. Kolo má pět kroků:

  1. metadata: nejnovější katalog stanic a číselník ukazatelů (vycházejí
     jednou denně, takže se stahují, jen když je venku nový), s volbou
     --historie navíc historická metadata,
  2. seznam stanic: stanice, které mají v databázi povodí II. řádu, tedy
     našich 83 z vymezení (když vymezení v databázi ještě není, načte se
     ze souboru data/stanice_povodi_odry.csv),
  3. now: aktuální soubor každé stanice, v každém kole,
  4. recent: dny, které ještě nejsou prošlé, a soubory, které se dřív
     nepovedly (podrobně u funkce krok_recent),
  5. historical: roky ze sekce historical, jen s volbou --historie.

Každý stažený soubor se hned zapíše do databáze. Pod svým jménem se na
disk uloží, až když se zápis povede (fetch.stahni). Když se nepovede,
soubor na disku nebude a příští kolo ho stáhne a zkusí to znovu. Tak se
nemůže stát, že by soubor ležel na disku a v databázi chyběl.

Nepovedený soubor je jedno ze dvou (podrobně u třídy Prubeh):
  - CHYBA: odpověď se souborem nepřišla (spojení, vypršený čas, chyba
    nebo přetížení serveru), nebo nejde zapisovat do databáze. To se týká
    všech souborů, proto po NEPOVEDLO_ZA_SEBOU takových chybách za sebou
    kolo skončí.
  - VADNÝ: server odpověděl, ale soubor nejde použít (třeba 403, obsah,
    který není JSON, neznámý ukazatel). To se týká jen toho souboru.
Nepovedený soubor recent se zkouší znovu v dalších kolech; když se
nepovede ani v CEKAT_NA_OPRAVU různých dnech, program to vzdá a v logu
nechá návod, jak ho dostahovat později.

Proč se now archivuje: ranní běh předpovědi v pracovní den je jen v souboru
now, soubor recent ho nemá (nález B6). Databáze ho uloží, ale aby šla
kdykoli postavit znovu ze stažených souborů, schová se kopie souboru now
s každým během předpovědi do raw/now/predpovedi. Ze stejného důvodu se
now stahuje znovu i uprostřed dlouhého kola (první stažení celého roku,
historie), vždy po NOW_ZNOVU_PO sekundách.

Kam se co ukládá (pod složkou data, u zkušebního provozu data-zkouska):
  metadata/meta1-RRRRMMDD.json            denní katalog stanic
  metadata/meta2-RRRRMMDD.json            denní číselník ukazatelů
  metadata/historical/meta1.json, meta2.json   historická metadata
  raw/now/<objID>.json                    naposledy stažený soubor now
  raw/now/predpovedi/<počátek>_<objID>.json    soubor now s každým během předpovědi
  raw/recent/RRRR-MM/RRRRMMDD_<objID>.json     dny ze sekce recent
  raw/historical/<sada>/H_<objID>_<KÓD>_<RRRR>.json   roky ze sekce historical
  hydro.sqlite                            databáze
  stav-stahovani.txt                      do kterého dne je recent prošlý a které
                                          jeho soubory se mají zkusit znovu (zapsané
                                          jako JSON; přípona .txt, aby ho load.py
                                          při plnění databáze ze složky nebral jako data)
  logs/stahovani-RRRR-MM.log              záznam o každém kole, jeden soubor na měsíc
  stahovani.lock                          zámek proti dvěma kolům najednou (viz třída Zamek)

Spuštění (ze složky projektu):
  python -m backend.pipeline.run                 běžné kolo, ostrý provoz
  python -m backend.pipeline.run --historie      navíc historická data
  python -m backend.pipeline.run --od 2026-01-01 projít recent od zadaného dne
  python -m backend.pipeline.run --zkouska       zkušební provoz do složky data-zkouska
Plánovač úloh ve Windows ho spouští přes soubor stahovani.pyw.
Návratový kód: 0 = vše v pořádku, 1 = něco se nepodařilo, 2 = kolo
nemohlo začít (už běží jiné, stará nebo smazaná databáze, žádné stanice).
"""

import argparse        # volby z příkazové řádky (--zkouska, --od …)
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
from backend.pipeline import fetch, load, parse

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Nastavení
# ---------------------------------------------------------------------------

SLOZKA_DAT = "data"               # ostrý provoz
SLOZKA_ZKOUSKY = "data-zkouska"   # zkušební provoz (--zkouska)
VYMEZENI = "stanice_povodi_odry.csv"   # výsledek vymez_povodi.py, leží ve složce dat

# Které sady ze sekce historical se stahují s volbou --historie. Pro statistiku
# v semestrální práci stačí denní a měsíční. Další sady (stačí dopsat jméno):
#   "hourly"        hodinové průměry stavu a průtoku (HH, QH), velké soubory
#   "monthly_max"   měsíční maxima průtoku (QK)
#   "natural"       přirozené měsíční průtoky (QNEX, QNEY)
#   "flowmeter"     přímá měření průtoku (QC)
#   "measured_water_level", "measured_temperature"   okamžité hodnoty (HC, TO)
#   "morning_water_level", "morning_temperature"     hodnoty v 7:00 (HR, TR)
HISTORICKE_SADY = ("daily", "monthly")

ZKUSEBNI_STANICE = ("0-203-1-294000",)   # Bohumín: měří stav i průtok a má předpověď
PREKRYV_RECENT = 2                # o kolik dní před prošlým dnem se recent prochází znovu
NEPOVEDLO_ZA_SEBOU = 5            # po tolika chybách (CHYBA) za sebou kolo skončí
CEKAT_NA_OPRAVU = 7               # v tolika různých dnech se nepovedený soubor recent zkusí, pak se to vzdá
NOW_ZNOVU_PO = 50 * 60            # s: jak často stáhnout now znovu uprostřed dlouhého kola
# Nový katalog a číselník vznikají každý den ve 23:01 UTC. Od 23:05 UTC
# se tedy čeká dnešní, do té doby včerejší.
SNIMEK_METADAT_PO = (23, 5)

# Výsledky souborů v přehledech kola, vedle výsledků z fetch.stahni (nový,
# změněný, beze změny, na serveru není):
UZ_STAZENO = "už staženo"         # soubor na disku už byl, na server se program neptal
CHYBA = "chyba"                   # odpověď se souborem nepřišla, nebo nejde zapisovat (důvod je v logu)
VADNY = "vadný"                   # server odpověděl, ale soubor nejde použít (důvod je v logu)
K_DOPLNENI = "k doplnění"         # soubor recent ze seznamu k doplnění: zkusí se až na konci kroku
# Soubor, který po kroku leží na disku (dřív nebo teď stažený):
NA_DISKU = (UZ_STAZENO, fetch.NOVY, fetch.ZMENENY, fetch.BEZE_ZMENY)
# Jméno souboru recent RRRRMMDD_<objID>.json (kontrola souboru stavu; objID jako ve fetch.py).
VZOR_JMENA_RECENT = re.compile(r"\d{8}_0-\d+-\d+-[0-9A-Za-z]+\.json", re.ASCII)


class KoloPreruseno(Exception):
    """Několik souborů za sebou se nepodařilo stáhnout nebo zapsat: nemá smysl pokračovat."""


class KoloNemuzeZacit(Exception):
    """Kolo nejde spustit: stará nebo smazaná databáze, prázdná tabulka stanic, chybí vymezení povodí …"""


class KoloUzBezi(KoloNemuzeZacit):
    """Jiné kolo ještě běží (třeba dlouhé ruční stahování historie). To není chyba, jen se počká."""


# ---------------------------------------------------------------------------
# Hlavní funkce: jedno kolo
# ---------------------------------------------------------------------------

def kolo(koren: str = SLOZKA_DAT, historie: bool = False, recent_od: date | None = None,
         zkouska: bool = False, ted: datetime | None = None) -> int:
    """
    Provede jedno kolo stahování do složky koren a vrátí návratový kód
    (0, 1, 2; viz popis modulu). ted je „teď“ v UTC; testy si ho nastavují,
    jinak se vezme skutečný čas.
    """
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
                _kolo(prubeh, historie, recent_od, zkouska, ted)
                po = db.pocty(spojeni)
                _uloz_do_hlavniho_souboru(spojeni)
            except sqlite3.Error as chyba:
                # Databáze přestala fungovat uprostřed kola (poškozená, zamčená …).
                # Chyby při zápisu souborů zachytí už Prubeh.stahni; tohle jsou ostatní dotazy.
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


def _kolo(prubeh, historie: bool, recent_od: date | None, zkouska: bool, ted: datetime) -> None:
    """Pět kroků kola (viz popis modulu). Chyby jednotlivých souborů jen počítá, kolo jde dál."""
    s = prubeh.s
    log.info("kolo stahování: složka %s%s", s["koren"], ", ZKUŠEBNÍ PROVOZ" if zkouska else "")
    stav = None if zkouska else _nacti_stav(s)       # poškozený soubor stavu: kolo radši vůbec nezačne
    try:
        # 1. metadata
        stahni_metadata(prubeh, ted)
        if historie or zkouska:
            stahni_historicka_metadata(prubeh)

        # 2. stanice
        prubeh.stanice = list(ZKUSEBNI_STANICE) if zkouska else stanice_z_databaze(prubeh)
        log.info("stanic ke stažení: %d", len(prubeh.stanice))

        # 3. now
        stahni_now(prubeh)

        # 4. recent
        krok_recent(prubeh, ted, recent_od, zkouska, stav)

        # 5. historical
        if historie or zkouska:
            for sada in HISTORICKE_SADY:
                stahni_historical(prubeh, sada, jen_posledni_rok=zkouska)
    except KoloPreruseno as chyba:
        prubeh.chyb += 1
        log.error("%s Kolo končí, příští to zkusí znovu.", chyba)


def _zkontroluj_smazanou_databazi(s: dict, zkouska: bool) -> None:
    """
    Když soubor databáze není, ale na disku už stažená data jsou, databáze
    se nejspíš smazala. Kolo by stáhlo jen to nové a staré soubory by v ní
    chyběly napořád (co na disku je, se znovu nestahuje). Proto raději
    skončí, databázi nezaloží a poradí, co dělat.
    """
    if os.path.exists(s["databaze"]):
        return
    # I metadata: číselník na disku se znovu nestáhne, takže by v nové databázi chyběl.
    for slozka in (s["metadata"], s["now"], s["recent"], s["historical"]):
        for _, _, jmena in os.walk(slozka):
            if any(jmeno.endswith(".json") for jmeno in jmena):
                if zkouska:      # load.py zapisuje do ostré databáze, zkušební složku je lepší smazat
                    rada = f"Smaž celou zkušební složku {s['koren']} a zkoušku spusť znovu."
                else:
                    rada = ("Nejdřív databázi naplň ze stažených souborů: "
                            f"python -m backend.pipeline.load data-input {s['koren']}")
                raise KoloNemuzeZacit(f"databáze {s['databaze']} neexistuje, ale ve složce {slozka} "
                                      f"už jsou stažená data. {rada}")


def _uloz_do_hlavniho_souboru(spojeni: sqlite3.Connection) -> None:
    """
    V režimu WAL (viz db.pripoj) jdou nové řádky nejdřív do souboru
    hydro.sqlite-wal a do hlavního souboru se přenášejí po dávkách. Když
    kolo zavírá databázi jako poslední, přenese se všechno samo. Když ji
    ale zrovna drží otevřenou jiný program (notebook, API), přenese se na
    konci kola všechno, co jde, hned, aby byl hydro.sqlite úplný.
    PASSIVE = nečekat na ostatní programy; co se kvůli nim přenést nedá
    (právě z databáze čtou), přenese se příště.
    """
    try:
        spojeni.execute("PRAGMA wal_checkpoint(PASSIVE)")
    except sqlite3.Error as chyba:
        log.warning("databázi se na konci kola nepodařilo uložit do hlavního souboru (%s); "
                    "data jsou v souboru hydro.sqlite-wal a přenesou se později", chyba)


# ---------------------------------------------------------------------------
# Jednotlivé kroky
# ---------------------------------------------------------------------------

def stahni_metadata(prubeh, ted: datetime) -> None:
    """
    Stáhne a zapíše nejnovější číselník (meta2) a katalog stanic (meta1)
    ze sekce recent. Na server se ptá, jen když nejnovější soubor na disku
    je starší než ten, který už má být venku; jinak by se výpis složky
    (stovky souborů) stahoval zbytečně každou hodinu.
    """
    s = prubeh.s
    ocekavany = _ocekavany_snimek(ted)
    mistni = _mistni_snimky(s["metadata"])
    if all(mistni.get(druh, "") >= ocekavany for druh in ("meta1", "meta2")):
        log.debug("metadata: nejnovější katalog i číselník už na disku jsou")
        return
    try:
        polozky = prubeh.vypis(fetch.adresa("recent", "metadata", ""))
    except fetch.ChybaStahovani as chyba:
        prubeh.chyba(f"metadata: {chyba}")
        return
    nejnovejsi = fetch.nejnovejsi_metadata(polozky)
    for druh in ("meta2", "meta1"):                  # číselník před katalogem stanic
        jmeno = nejnovejsi.get(druh)
        if jmeno is None:
            prubeh.chyba(f"metadata: ve výpisu složky recent/metadata není žádný soubor {druh}")
            continue
        cil = os.path.join(s["metadata"], jmeno)
        if os.path.exists(cil):
            continue
        stav = prubeh.stahni(fetch.adresa("recent", "metadata", jmeno), cil)
        if stav not in (CHYBA, VADNY):                 # chyba už je v logu
            log.info("metadata: %s %s%s", jmeno, stav, f" ({prubeh.posledni_hlaseni})" if prubeh.posledni_hlaseni else "")


def stahni_historicka_metadata(prubeh) -> None:
    """
    Stáhne číselník (meta2) a metadata stanic (meta1) sekce historical,
    když na disku nejsou nebo se na serveru změnily. Číselník je nutný:
    bez něj nejdou zapsat historická data (ukazatele HD, QD, QM …).
    """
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
    """
    Vrátí stanice, které mají v databázi povodí II. řádu (vymezení).
    Když takové nejsou a ve složce dat leží soubor s vymezením, nejdřív
    ho zapíše (třeba u úplně nové databáze). Když ani pak žádné nejsou,
    vyhodí KoloNemuzeZacit s vysvětlením proč.
    """
    s = prubeh.s
    dotaz = "SELECT station_id FROM station WHERE chp_2 IS NOT NULL ORDER BY station_id"
    stanice = [radek[0] for radek in prubeh.spojeni.execute(dotaz)]
    if stanice:
        return stanice

    soubor = os.path.join(s["koren"], VYMEZENI)
    if prubeh.spojeni.execute("SELECT 1 FROM station LIMIT 1").fetchone() is None:
        raise KoloNemuzeZacit(
            "tabulka stanic je prázdná: katalog stanic se nestáhl nebo nezapsal (chyba je výš). "
            "Když katalog na disku je, zapiš ho: python -m backend.pipeline.load data-input " + s["koren"])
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
            "chybí stanice, zapiš nejdřív katalog, ze kterého vymezení vzniklo: "
            "python -m backend.pipeline.load data-input") from None
    return [radek[0] for radek in prubeh.spojeni.execute(dotaz)]


def stahni_now(prubeh) -> None:
    """
    Stáhne soubor now každé stanice a zapíše ho. Když soubor obsahuje
    předpověď, uloží jeho kopii do složky predpovedi pod jménem podle
    počátku běhu (jeden soubor na běh; novější verze téhož běhu ho přepíše).
    """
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


def krok_recent(prubeh, ted: datetime, recent_od: date | None, zkouska: bool, stav: dict | None) -> None:
    """
    Krok 4 kola: soubory recent (jeden soubor na stanici a den). Soubory
    recent se po zveřejnění nemění (na serveru mají i soubory z ledna pořád
    čas vzniku), takže co na disku je, se znovu nestahuje.

    Stav (soubor stav-stahovani.txt, viz _nacti_stav) si pamatuje:
      - recent_do: poslední den, který program prošel a ze kterého má na
        disku aspoň jeden soubor,
      - k_doplneni: soubory, které se nepovedly (CHYBA nebo VADNY), a v kolika
        různých dnech se nepovedly.

    Postup:
      1. Okno: dny od recent_do (s překryvem PREKRYV_RECENT dní, kdyby nějaký
         soubor vyšel se zpožděním) do včerejška. První kolo začíná dnem
         zadaným volbou --od, jinak 1. 1.; --od může okno rozšířit i dozadu.
      2. Kontrola serveru (_server_vydava_recent): když za poslední tři dny
         okna nejde získat ani jeden použitelný soubor, krok se vynechá a stav
         se nemění. Jinak by při výpadku každé kolo zkoušelo všechny dny od
         recent_do a těch by s každým dnem výpadku přibývalo.
      3. Projdou se dny okna a stáhne se, co na disku chybí, kromě souborů
         k doplnění. Co se nepovede, přibude mezi soubory k doplnění.
         recent_do se posune na poslední den, ze kterého je na disku aspoň
         jeden soubor; dny bez souborů na konci ČHMÚ ještě nezveřejnilo
         (včerejšek do 00:20 UTC).
      4. Až nakonec soubory k doplnění, aby nové dny nikdy nečekaly na staré
         chyby. Když se soubor nepovede ani v CEKAT_NA_OPRAVU různých dnech,
         program to vzdá: v logu je chyba i s příkazem, jak ho dostahovat.
    Zkušební provoz prochází jen dva poslední dny a stav si neukládá.
    """
    s = prubeh.s
    vcera = ted.date() - timedelta(days=1)
    if zkouska:
        od = vcera - timedelta(days=1)                      # jen dva poslední dny
        stav = {"recent_do": od - timedelta(days=1), "k_doplneni": {}}
    elif stav is None:
        od = recent_od or date(ted.year, 1, 1)               # první kolo: od 1. 1., odkud recent data má
        stav = {"recent_do": od - timedelta(days=1), "k_doplneni": {}}
    else:
        od = stav["recent_do"] - timedelta(days=PREKRYV_RECENT)
        if recent_od:
            od = min(od, recent_od)                          # --od smí jen přidat starší dny
    if od > vcera:                                           # třeba první kolo 1. ledna: není co procházet
        return
    try:
        _projdi_recent(prubeh, od, vcera, stav, ted.date())
    finally:
        # Uložit i po přerušení kola (pojistka chyb za sebou, Ctrl+C): soubory,
        # které se mezitím nepovedly, už jsou mezi soubory k doplnění, takže je
        # další kolo zkusí až na konci a nové dny přijdou na řadu dřív.
        if not zkouska:
            try:
                _uloz_stav(s, stav)
            except OSError as chyba:
                prubeh.chyba(f"{s['stav']}: stav nejde uložit ({chyba}); příští kolo projde recent jako tohle")


def _projdi_recent(prubeh, od: date, do: date, stav: dict, dnes: date) -> None:
    """Kroky 2 až 4 z popisu krok_recent (od <= do). Mění stav na místě; dnes je datum UTC."""
    k_doplneni = stav["k_doplneni"]
    zkuseno = {}                                        # (den, stanice) -> výsledek souboru, na který se kolo už ptalo

    # 2. Kontrola serveru
    kontrolni = [d for d in (do - timedelta(days=2), do - timedelta(days=1), do) if d >= od]
    if len(kontrolni) > 1:
        pred_kontrolou = {jmeno: dict(zaznam) for jmeno, zaznam in k_doplneni.items()}
        if not _server_vydava_recent(prubeh, kontrolni, zkuseno, k_doplneni, dnes):
            # Výpadek: nepovedené soubory kontroly se nezapočítají, seznam zůstane, jak byl.
            k_doplneni.clear()
            k_doplneni.update(pred_kontrolou)
            prubeh.chyba(f"recent: za {kontrolni[0]} až {do} nejde získat ani jeden použitelný soubor "
                         f"({_rozpis(Counter(zkuseno.values()))}). Buď server soubory nevydává, nebo nejdou "
                         "zpracovat (chyby výš); krok recent se v tomhle kole vynechá")
            return

    # 3. Dny okna
    dny = {}                                            # den -> výsledky jeho souborů (Counter); dny jdou popořadě
    den = od
    while den <= do:
        prubeh.now_kdyz_je_cas()                        # v dlouhém kole občas i now
        pocty = Counter()
        for objid in prubeh.stanice:
            if (den, objid) in zkuseno:                 # stažený už při kontrole serveru
                vysledek = zkuseno[(den, objid)]
            elif _jmeno_recent(den, objid) in k_doplneni and not os.path.exists(_cesta_recent(prubeh.s, den, objid)):
                vysledek = K_DOPLNENI                   # zkusí se až v kroku 4
            else:
                vysledek = _zkus_recent(prubeh, den, objid, k_doplneni, dnes)
                if vysledek != UZ_STAZENO:
                    zkuseno[(den, objid)] = vysledek
            pocty[vysledek] += 1
        dny[den] = pocty
        if set(pocty) - {UZ_STAZENO, fetch.CHYBI, K_DOPLNENI}:     # do logu jen dny, kde se něco dělo
            log.info("recent %s: %s", den.isoformat(), _rozpis(pocty))
        den += timedelta(days=1)

    _posun_recent_do(stav, dny)                         # hned teď, kdyby krok 4 nedoběhl

    # 4. Soubory k doplnění
    stanice = set(prubeh.stanice)
    for jmeno in sorted(k_doplneni):
        den, objid = _rozloz_jmeno_recent(jmeno)
        if objid not in stanice:                        # stanice mezitím vypadla z vymezení
            del k_doplneni[jmeno]
            continue
        if os.path.exists(_cesta_recent(prubeh.s, den, objid)):
            del k_doplneni[jmeno]                       # stáhl se v tomhle kole (krok 2 nebo 3)
            continue
        if (den, objid) in zkuseno:                     # v tomhle kole už zkoušený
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
                dny[den][vysledek] += 1                 # den z okna teď má soubor na disku
        elif vysledek == fetch.CHYBI:
            k_doplneni.pop(jmeno, None)
            log.info("recent: soubor %s už na serveru není, dál se nezkouší", jmeno)

    _posun_recent_do(stav, dny)
    if stav["recent_do"] < do:
        log.info("recent: prošlé do %s; z pozdějších dnů zatím na disku nic není (ČHMÚ je ještě "
                 "nezveřejnilo, nebo se nepovedly)", stav["recent_do"].isoformat())
    if k_doplneni:
        log.info("recent: k doplnění zůstává souborů: %d", len(k_doplneni))


def _posun_recent_do(stav: dict, dny: dict) -> None:
    """
    Posune recent_do na poslední den okna, ze kterého je na disku aspoň
    jeden soubor (nikdy zpátky). Den, ze kterého server nemá soubor ani
    jedné stanice, a přesto po něm jsou dny se soubory, opravdu chybí:
    ohlásí se jednou, když ho recent_do přeskočí.
    """
    posledni = max((d for d, pocty in dny.items() if any(pocty[v] for v in NA_DISKU)), default=None)
    if posledni is None or posledni <= stav["recent_do"]:
        return
    for d, pocty in dny.items():
        if stav["recent_do"] < d < posledni and set(pocty) == {fetch.CHYBI}:
            log.warning("recent %s: na serveru není soubor ani jedné naší stanice, den chybí", d.isoformat())
    stav["recent_do"] = posledni


def _server_vydava_recent(prubeh, dny: list, zkuseno: dict, k_doplneni: dict, dnes: date) -> bool:
    """
    Vydává server použitelné soubory recent? Zkouší dny dny (poslední tři
    dny okna; všechny už venku mají být, poslední ale až po 00:20 UTC),
    soubor po souboru, dokud nenajde první, který na disku už je, nebo se
    teď stáhl a zapsal. Soubory k doplnění zkouší až po ostatních (mají
    menší naději), ale zkouší i je: kdyby byly celé poslední dny k doplnění,
    recent by jinak stál navždy. Výsledky zapíše do zkuseno[(den, stanice)],
    aby se v kroku recent nestahovaly znovu; kontrola tak nestojí žádný dotaz
    navíc. False: nejde získat ani jeden soubor (server je nemá, odmítá je,
    nebo nejdou zapsat).
    """
    kandidati = [(den, objid) for den in dny for objid in prubeh.stanice]
    kandidati.sort(key=lambda dvojice: _jmeno_recent(*dvojice) in k_doplneni)   # False (ostatní) před True
    for den, objid in kandidati:
        vysledek = _zkus_recent(prubeh, den, objid, k_doplneni, dnes)
        if vysledek != UZ_STAZENO:
            zkuseno[(den, objid)] = vysledek
        if vysledek in NA_DISKU:
            return True
    return False


def _zkus_recent(prubeh, den: date, objid: str, k_doplneni: dict, dnes: date) -> str:
    """
    _stahni_recent_soubor, a když se soubor nepovede, zápis do seznamu
    k doplnění. Zapíše se i soubor, po kterém pojistka chyb za sebou ukončí
    kolo: další kolo ho tak zkusí až na konci a nové dny nezdrží.
    """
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
    """
    Zapíše do seznamu k doplnění, že se soubor recent nepovedl. Počítají se
    různé dny, ne kola: když se soubor nepovede ani v CEKAT_NA_OPRAVU různých
    dnech, program to vzdá a soubor ze seznamu vyřadí. Dny, kdy počítač
    neběžel, se tak nepočítají.
    """
    zaznam = k_doplneni.setdefault(jmeno, {"dni": 0, "naposledy": "", "chyba": vysledek})
    zaznam["chyba"] = vysledek
    if zaznam["naposledy"] != dnes.isoformat():         # dnes poprvé
        zaznam["dni"] += 1
        zaznam["naposledy"] = dnes.isoformat()
    if zaznam["dni"] >= CEKAT_NA_OPRAVU:
        del k_doplneni[jmeno]
        prubeh.chyba(f"recent: soubor {jmeno} se nepovedl ani v {CEKAT_NA_OPRAVU} různých dnech (poslední "
                     f"chyba výš), dál se nezkouší. Až bude příčina pryč, dostahuj ho: "
                     f"python -m backend.pipeline.run --od {_rozloz_jmeno_recent(jmeno)[0]}")


def _stahni_recent_soubor(prubeh, den: date, objid: str) -> str:
    """Stáhne a zapíše soubor recent stanice za den, když na disku ještě není. Vrátí výsledek."""
    cil = _cesta_recent(prubeh.s, den, objid)
    if os.path.exists(cil):
        return UZ_STAZENO
    return prubeh.stahni(fetch.adresa("recent", "data", os.path.basename(cil)), cil)


def _jmeno_recent(den: date, objid: str) -> str:
    """Jméno souboru recent, stejné na serveru i na disku: 20261007_0-203-1-294000.json."""
    return f"{den:%Y%m%d}_{objid}.json"


def _rozloz_jmeno_recent(jmeno: str) -> tuple:
    """Opak _jmeno_recent: "20261007_0-203-1-294000.json" -> (date(2026, 10, 7), "0-203-1-294000")."""
    datum, objid = jmeno[:-len(".json")].split("_", 1)
    return datetime.strptime(datum, "%Y%m%d").date(), objid


def _cesta_recent(s: dict, den: date, objid: str) -> str:
    """Kam se ukládá soubor recent: raw/recent/RRRR-MM/RRRRMMDD_<objID>.json."""
    return os.path.join(s["recent"], f"{den:%Y-%m}", _jmeno_recent(den, objid))


def stahni_historical(prubeh, sada: str, jen_posledni_rok: bool = False) -> None:
    """
    Stáhne soubory našich stanic z jedné sady sekce historical (daily,
    monthly …). Které soubory na serveru jsou a kdy se změnily, zjistí
    z výpisu složky; stahuje jen ty, které na disku nejsou nebo se změnily.
    jen_posledni_rok: u každé stanice jen nejnovější rok (zkušební provoz).
    """
    s = prubeh.s
    try:
        polozky = prubeh.vypis(fetch.adresa("historical", "data", sada, ""))
    except fetch.ChybaStahovani as chyba:
        prubeh.chyba(f"historical {sada}: {chyba}")
        return
    soubory = fetch.soubory_stanic(polozky, set(prubeh.stanice))
    if jen_posledni_rok:
        posledni = {}                                  # stanice -> nejnovější (jméno, stanice, rok, čas)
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
        if poradi % 500 == 0:                          # u dlouhého stahování průběžná zpráva
            log.info("historical %s: zatím %d z %d (%s)", sada, poradi, len(soubory), _rozpis(pocty))
    log.info("historical %s: souborů našich stanic na serveru: %d; %s", sada, len(soubory), _rozpis(pocty))


# ---------------------------------------------------------------------------
# Průběh kola: stažení se zápisem, počítání chyb
# ---------------------------------------------------------------------------

class Prubeh:
    """
    Společné věci jednoho kola: spojení do databáze, složky, seznam stanic
    a počítání chyb. Soubor, který se nepodaří stáhnout nebo zapsat, je:
      - CHYBA: soubor nepřišel ani po několika pokusech (spojení selhalo,
        vypršel čas, server hlásil chybu nebo přetížení), nebo nejde
        zapisovat do databáze či na disk (zamčená nebo poškozená databáze,
        plný disk). To se týká všech souborů, proto po NEPOVEDLO_ZA_SEBOU
        takových chybách za sebou kolo skončí: když nejde nic, nemá smysl
        zkoušet tisíce dalších.
      - VADNY: server odpověděl, ale soubor nejde použít (odpověď 403, obsah,
        který není JSON, neznámý ukazatel, chyba v programu). To se týká jen
        toho souboru, kolo jde dál. Do pojistky se takové soubory nepočítají,
        jinak by pár trvale vadných souborů zastavilo stahování všech stanic.
    """

    def __init__(self, spojeni: sqlite3.Connection, s: dict):
        self.spojeni = spojeni
        self.s = s                    # složky kola (funkce slozky)
        self.stanice = []             # nastaví krok 2
        self.chyb = 0                 # chyby za celé kolo
        self.za_sebou = 0             # chyby (CHYBA) bez odpovědi serveru mezi nimi
        self.vypis_chyby_programu = True   # výpis, kde v programu chyba nastala, jen u první
        self.novych_behu = 0          # nové běhy předpovědi uložené ze souborů now
        self.posledni_hlaseni = ""    # co hlásil zápis posledního souboru
        self.posledni_now = None      # kdy (time.monotonic) proběhl krok now

    def chyba(self, zprava: str) -> None:
        """Zapíše chybu do logu a započítá ji."""
        self.chyb += 1
        log.error("%s", zprava)

    def vypis(self, url: str) -> dict:
        """fetch.vypis_slozky, započítaný do pojistky stejně jako soubory."""
        try:
            polozky = fetch.vypis_slozky(url)
        except fetch.ChybaStahovani as chyba:
            if chyba.sit:                        # výpis nepřišel ani po několika pokusech
                self._nepovedlo_se(str(chyba))
            else:                                # server odpověděl, jen ne výpisem
                self.za_sebou = 0
            raise
        self.za_sebou = 0
        return polozky

    def stahni(self, url: str, cil: str, predpovedi: tuple | None = None,
               cas_na_serveru: datetime | None = None) -> str:
        """
        Stáhne soubor a hned ho zapíše do databáze (vnitřní funkce zpracuj).
        Vrátí výsledek z fetch.stahni, a když se to nepovede, CHYBA nebo
        VADNY (co se stalo, je v logu). predpovedi: (složka, stanice)
        u souborů now, jejichž běhy předpovědi se mají archivovat.
        """
        self.posledni_hlaseni = ""

        def zpracuj(docasny):
            # Funkce uvnitř funkce: fetch.stahni ji zavolá s dočasným souborem.
            # Vidí proměnné okolní funkce (cil, predpovedi, self).
            obsah = precti_stazene(docasny, cil)
            self.posledni_hlaseni = load.zapis(self.spojeni, obsah)
            log.debug("%s: %s", cil, self.posledni_hlaseni)
            if predpovedi is not None and _archivuj_predpoved(obsah, docasny, *predpovedi):
                self.novych_behu += 1

        try:
            stav = fetch.stahni(url, cil, zpracuj=zpracuj, cas_na_serveru=cas_na_serveru)
        except fetch.ChybaStahovani as chyba:
            self.chyba(str(chyba))
            if chyba.sit:                        # nepřišel ani po několika pokusech: týká se všech souborů
                self._nepovedlo_se(str(chyba))
                return CHYBA
            self.za_sebou = 0                    # odpověděl (403, obsah, který není JSON): jen tento soubor
            return VADNY
        except (parse.ChybaFormatu, load.NesouladSDatabazi, sqlite3.IntegrityError, sqlite3.DataError,
                OverflowError) as chyba:
            # Soubor přišel, ale nejde zapsat; týká se jen jeho (IntegrityError, DataError:
            # hodnota, kterou databáze nepřijme; OverflowError: číslo, které neuloží).
            self.chyba(f"{cil}: soubor se stáhl, ale nezapsal: {chyba}")
            self.za_sebou = 0
            return VADNY
        except (sqlite3.Error, OSError) as chyba:
            # Ostatní chyby databáze (zamčená, poškozená) a disku (plný disk) se týkají
            # všech souborů. Až za obsahovými chybami, protože IntegrityError a DataError
            # jsou zvláštní případy sqlite3.Error.
            zprava = f"{cil}: chyba při zápisu: {chyba}"
            self.chyba(zprava)
            self._nepovedlo_se(zprava)
            return CHYBA
        except Exception as chyba:
            # Chyba, se kterou program nepočítá (chyba v programu). Poprvé v kole jde do
            # logu i s výpisem, kde nastala, aby šla opravit; pak už jen jedním řádkem.
            # Bere se jako vadný soubor: týká se jen tohoto souboru, kolo jde dál.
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
        """Započítá chybu (CHYBA). Když jich je moc za sebou, ukončí kolo."""
        self.za_sebou += 1
        if self.za_sebou >= NEPOVEDLO_ZA_SEBOU:
            raise KoloPreruseno(f"{self.za_sebou} souborů za sebou se nepodařilo stáhnout nebo zapsat "
                                f"(poslední: {zprava}).")

    def now_kdyz_je_cas(self) -> None:
        """V dlouhém kole stáhne now znovu, když od posledního kroku now uběhlo NOW_ZNOVU_PO."""
        if self.posledni_now is not None and time.monotonic() - self.posledni_now >= NOW_ZNOVU_PO:
            stahni_now(self)


def precti_stazene(docasny: str, cil: str) -> dict:
    """
    Přečte stažený (zatím dočasný) soubor parserem. Totéž co parse.precti,
    jen hlášky parseru uvádějí pravé jméno souboru (cil), ne dočasné.
    """
    data = parse.nacti_json(docasny)
    if parse.urci_druh(data, cil) == "data":
        return {"druh": "data", "zaznamy": parse.rozeber(data, zdroj=cil)}
    return parse.rozeber_metadata(data, zdroj=cil)


def _archivuj_predpoved(obsah: dict, docasny: str, slozka: str, objid: str) -> bool:
    """
    Když soubor obsahuje předpověď, zkopíruje ho do složky předpovědí pod
    jménem podle počátku běhu, třeba 20261005T0500Z_0-203-1-294000.json.
    Vrátí True, když je ten běh nový (kopie dosud neexistovala).
    """
    casy = [z["ts"] for z in obsah.get("zaznamy", []) if z["tscon_id"].endswith(load.PRIPONA_PREDPOVEDI)]
    if not casy:
        return False
    pocatek = min(casy)                     # "2026-10-05T05:00:00Z"; časy jde porovnávat jako text
    kratce = pocatek[:10].replace("-", "") + "T" + pocatek[11:16].replace(":", "") + "Z"   # 20261005T0500Z
    archiv = os.path.join(slozka, f"{kratce}_{objid}.json")
    novy = not os.path.exists(archiv)
    os.makedirs(slozka, exist_ok=True)
    with open(docasny, "rb") as zdroj:
        _zapis_naraz(archiv, zdroj.read())
    return novy


# ---------------------------------------------------------------------------
# Pomocné funkce
# ---------------------------------------------------------------------------

def slozky(koren: str) -> dict:
    """Cesty ke složkám a souborům kola (viz „Kam se co ukládá“ v popisu modulu)."""
    return {
        "koren": koren,
        "metadata": os.path.join(koren, "metadata"),
        "metadata_hist": os.path.join(koren, "metadata", "historical"),
        "now": os.path.join(koren, "raw", "now"),
        "predpovedi": os.path.join(koren, "raw", "now", "predpovedi"),
        "recent": os.path.join(koren, "raw", "recent"),
        "historical": os.path.join(koren, "raw", "historical"),
        "databaze": os.path.join(koren, "hydro.sqlite"),
        "stav": os.path.join(koren, "stav-stahovani.txt"),
        "zamek": os.path.join(koren, "stahovani.lock"),
        "logy": os.path.join(koren, "logs"),
    }


def _ocekavany_snimek(ted: datetime) -> str:
    """Datum (RRRRMMDD) nejnovějšího katalogu a číselníku, který už má na serveru být."""
    hodina, minuta = SNIMEK_METADAT_PO
    den = ted.date() if (ted.hour, ted.minute) >= (hodina, minuta) else ted.date() - timedelta(days=1)
    return f"{den:%Y%m%d}"


def _mistni_snimky(slozka: str) -> dict:
    """Datum nejnovějšího katalogu a číselníku na disku: {"meta1": "20261010", …}."""
    nejnovejsi = {}
    if os.path.isdir(slozka):
        for jmeno in os.listdir(slozka):
            shoda = fetch.VZOR_METADAT_RECENT.fullmatch(jmeno)   # .part a jiné soubory se nepočítají
            if shoda and shoda.group(2) > nejnovejsi.get(shoda.group(1), ""):
                nejnovejsi[shoda.group(1)] = shoda.group(2)
    return nejnovejsi


def _je_aktualni(cesta: str, cas_na_serveru: datetime | None) -> bool:
    """
    Je soubor na disku stejný jako na serveru? Soubor na disku má čas změny
    ze serveru (na sekundy), výpis složky ho uvádí na minuty; proto se
    porovnávají celé minuty. Jakýkoli rozdíl (i opačným směrem) znamená
    soubor stáhnout znovu; když se nezměnil obsah, fetch.stahni to pozná.
    Když čas ze serveru neznáme, rozhodne až stažení.
    """
    if not os.path.exists(cesta) or cas_na_serveru is None:
        return False
    na_disku = datetime.fromtimestamp(int(os.path.getmtime(cesta)), timezone.utc).replace(second=0)
    return na_disku == cas_na_serveru


def _nacti_stav(s: dict) -> dict | None:
    """
    Přečte stav stahování recent ze souboru stav-stahovani.txt (co v něm
    je, popisuje krok_recent). None = soubor není, tedy první kolo. Když je
    soubor poškozený (třeba po ruční úpravě), kolo nezačne: jinak by se
    recent potichu prošel celý znovu od začátku roku.
    """
    try:
        with open(s["stav"], encoding="utf-8") as soubor:
            obsah = json.load(soubor)
        recent_do = date.fromisoformat(obsah["recent_do"])
        k_doplneni = {}
        for jmeno, zaznam in obsah["k_doplneni"].items():
            if not VZOR_JMENA_RECENT.fullmatch(jmeno):
                raise ValueError(f"jméno souboru {jmeno!r}")
            date.fromisoformat(zaznam["naposledy"])     # kontrola tvaru data
            k_doplneni[jmeno] = {"dni": int(zaznam["dni"]), "naposledy": zaznam["naposledy"],
                                 "chyba": str(zaznam["chyba"])}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as chyba:
        raise KoloNemuzeZacit(
            f"soubor stavu {s['stav']} nejde přečíst ({chyba!r}). Oprav ho, nebo ho smaž; recent se pak "
            "projde jako v prvním kole (od 1. 1., nebo ode dne zadaného volbou --od).") from None
    return {"recent_do": recent_do, "k_doplneni": k_doplneni}


def _uloz_stav(s: dict, stav: dict) -> None:
    """Uloží stav stahování recent do stav-stahovani.txt jako JSON, čitelně (jde otevřít v editoru)."""
    obsah = {"recent_do": stav["recent_do"].isoformat(), "k_doplneni": stav["k_doplneni"]}
    text = json.dumps(obsah, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    _zapis_naraz(s["stav"], text.encode("utf-8"))


def _zapis_naraz(cesta: str, data: bytes) -> None:
    """
    Zapíše soubor tak, aby byl na disku buď celý starý, nebo celý nový:
    nejdřív do dočasného souboru .part, ten nechá uložit až na disk (fsync,
    kvůli výpadku proudu) a pak ho naráz přejmenuje. Když se cokoli
    nepovede, dočasný soubor smaže a chybu pošle dál.
    """
    docasny = cesta + ".part"
    try:
        with open(docasny, "wb") as soubor:
            soubor.write(data)
            soubor.flush()                   # z paměti Pythonu do systému
            os.fsync(soubor.fileno())        # ze systému na disk
        fetch.nahrad_soubor(docasny, cesta)
    except BaseException:
        try:
            os.remove(docasny)
        except OSError:
            pass                             # dočasný soubor už není
        raise


def _rozpis(pocty: Counter) -> str:
    """Counter({"nový": 80, "na serveru není": 3}) -> "na serveru není: 3, nový: 80" (podle abecedy)."""
    return ", ".join(f"{stav}: {pocet}" for stav, pocet in sorted(pocty.items())) or "nic"


class Zamek:
    """
    Zámek proti dvěma kolům najednou (třeba dlouhé ruční --historie a kolo
    z Plánovače úloh). Kolo po celou dobu drží soubor stahovani.lock otevřený
    a zamčený zámkem operačního systému. Druhé kolo ho zamknout nemůže,
    pozná, že první ještě běží, a skončí. Když kolo skončí nebo spadne
    (i když počítač mezitím usne), systém zámek uvolní sám; soubor sám
    o sobě nic neznamená a může na disku zůstat.

    Použití:  with Zamek(cesta): ...   (na konci bloku se zámek uvolní)
    """

    def __init__(self, cesta: str):
        self.cesta = cesta
        self._soubor = None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.cesta) or ".", exist_ok=True)
        soubor = open(self.cesta, "ab")          # "a": vytvoří, když není, a nic nemaže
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
        return False                             # případná chyba jde dál


def _zamkni(soubor) -> None:
    """Zamkne soubor tak, aby ho jiný proces zamknout nemohl. Když už je zamčený, OSError."""
    soubor.seek(0)
    if os.name == "nt":                          # Windows
        import msvcrt
        msvcrt.locking(soubor.fileno(), msvcrt.LK_NBLCK, 1)   # 1 bajt od začátku, bez čekání
    else:                                        # Linux, macOS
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


# ---------------------------------------------------------------------------
# Log a spuštění z příkazové řádky
# ---------------------------------------------------------------------------

class CeskyFormat(logging.Formatter):
    """Formát řádku logu: čas, pak u upozornění a chyb české označení, pak zpráva."""

    OZNACENI = {logging.WARNING: "UPOZORNĚNÍ: ", logging.ERROR: "CHYBA: ", logging.CRITICAL: "CHYBA: "}

    def format(self, zaznam):
        zaznam.oznaceni = self.OZNACENI.get(zaznam.levelno, "")
        return super().format(zaznam)


def nastav_log(slozka: str, podrobne: bool = False) -> list:
    """
    Nastaví, kam jdou zprávy: do souboru logs/stahovani-RRRR-MM.log
    a do terminálu. Vrátí seznam výstupů (handler), aby šly na konci odebrat.
    Při spuštění z Plánovače úloh (pythonw) terminál není (sys.stdout je
    None); pak se píše jen do souboru.
    """
    os.makedirs(slozka, exist_ok=True)
    soubor = os.path.join(slozka, f"stahovani-{datetime.now():%Y-%m}.log")
    tvar = CeskyFormat("%(asctime)s  %(oznaceni)s%(message)s", "%Y-%m-%d %H:%M:%S")   # čas, označení, zpráva
    uroven = logging.DEBUG if podrobne else logging.INFO
    vystupy = [logging.FileHandler(soubor, encoding="utf-8")]
    if sys.stdout is not None:
        vystupy.append(logging.StreamHandler(sys.stdout))
    korenovy = logging.getLogger()                   # společný předek všech loggerů (i parseru)
    korenovy.setLevel(logging.DEBUG)
    for vystup in vystupy:
        vystup.setFormatter(tvar)
        vystup.setLevel(uroven)
        korenovy.addHandler(vystup)
    return vystupy


def main(argumenty: list[str]) -> int:
    """Zpracuje volby z příkazové řádky, nastaví log a spustí kolo."""
    parser = argparse.ArgumentParser(
        prog="python -m backend.pipeline.run",
        description="Stáhne nová data ČHMÚ a zapíše je do databáze (jedno kolo).")
    parser.add_argument("--zkouska", action="store_true",
                        help="zkušební provoz: jen Bohumín, poslední dva dny, složka data-zkouska")
    parser.add_argument("--historie", action="store_true",
                        help="stáhnout i sekci historical (poprvé to trvá dlouho)")
    parser.add_argument("--od", metavar="RRRR-MM-DD",
                        help="projít sekci recent od tohoto dne (jinak od posledního kola)")
    parser.add_argument("--podrobne", action="store_true", help="vypisovat i každý zapsaný soubor")
    volby = parser.parse_args(argumenty)

    ted = datetime.now(timezone.utc)
    recent_od = None
    if volby.od:
        if volby.zkouska:
            parser.error("--od nejde použít se --zkouska (zkouška stahuje vždy dva poslední dny)")
        try:
            recent_od = date.fromisoformat(volby.od)
        except ValueError:
            parser.error(f"--od: datum musí mít tvar RRRR-MM-DD, je tam {volby.od!r}")
        # Sekce recent má jen letošní rok a nejvýš včerejšek. Starší den by
        # znamenal tisíce zbytečných dotazů na soubory, které na serveru nejsou.
        zacatek_roku, vcera = date(ted.year, 1, 1), ted.date() - timedelta(days=1)
        if vcera < zacatek_roku:
            parser.error("--od: dnes (UTC) je 1. ledna, letošní dny v sekci recent ještě nejsou")
        if not zacatek_roku <= recent_od <= vcera:
            parser.error(f"--od: sekce recent má jen dny od {zacatek_roku} do včerejška ({vcera}). "
                         "Starší data jsou v sekci historical (volba --historie).")

    koren = SLOZKA_ZKOUSKY if volby.zkouska else SLOZKA_DAT
    vystupy = nastav_log(slozky(koren)["logy"], volby.podrobne)
    try:
        kod = kolo(koren, historie=volby.historie, recent_od=recent_od, zkouska=volby.zkouska, ted=ted)
        if volby.zkouska and kod != 2 and sys.stdout is not None:
            print()
            db.main(slozky(koren)["databaze"])          # přehled zkušební databáze
        return kod
    except KeyboardInterrupt:
        log.warning("kolo přerušeno klávesami Ctrl+C; co se stihlo uložit, platí")
        return 1
    except Exception:
        # Neočekávaná chyba (chyba v programu). Do logu i s výpisem, kde nastala,
        # protože z Plánovače úloh by se jinak nikdo nedozvěděl, co se stalo.
        log.exception("neočekávaná chyba, kolo skončilo")
        return 1
    finally:
        for vystup in vystupy:
            logging.getLogger().removeHandler(vystup)
            vystup.close()


# Spustí se jen při "python -m backend.pipeline.run", ne při importu.
if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
