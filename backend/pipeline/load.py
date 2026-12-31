# Zápis naparsovaných dat a metadat ČHMÚ a IMGW do SQLite databáze.
# Ruční import: python -m backend.pipeline.load <soubory nebo složky> (i soubory z archivu IMGW, ty zapisuje imgw_archiv.py)

import glob
import json
import logging
import os
import sqlite3
import sys
from collections import Counter

from backend import db
from backend.pipeline import parse

PRIPONA_PREDPOVEDI = "_F"
KONTROLA_VYSTRAH = "imgw_vystrahy"      # řádek tabulky source_check s časem posledního stažení výstrah
PRIPONY = (".json", ".json.zip", ".json.gz", ".csv")   # .json.zip a starší .json.gz jsou archiv IMGW
# seznamy stanic IMGW v data/ čte stahování, ve složce je import přeskočí (zadané jménem ne)
NEIMPORTOVAT = ("stanice_imgw.csv", "povodi_imgw.csv", "stanice_imgw_rucne.csv")

# pořadí zápisu kvůli cizím klíčům (IMGW sdílí číselník ukazatelů ČHMÚ, stanice IMGW zakládají soubory z API)
PORADI_DRUHU = ("ciselnik", "katalog", "metadata_stanic", "vymezeni", "charakteristiky", "merna_krivka", "data",
                "imgw_hydro", "imgw_denni", "imgw_telemetrie", "imgw_jevy", "imgw_mesicni", "imgw_polrocni",
                "imgw_komunikat", "imgw_komunikaty", "imgw_vystrahy")
KOMUNIKATY_IMGW = ("imgw_komunikat", "imgw_komunikaty")
ARCHIV_IMGW = ("imgw_denni", "imgw_telemetrie", "imgw_jevy", "imgw_mesicni", "imgw_polrocni", *KOMUNIKATY_IMGW)

SQL_UKAZATEL = """
INSERT INTO indicator (tscon_id, name, unit_id, unit, source_created)
VALUES (:tscon_id, :name, :unit_id, :unit, :source_created)
ON CONFLICT (tscon_id) DO UPDATE SET
    name = excluded.name, unit_id = excluded.unit_id, unit = excluded.unit,
    source_created = excluded.source_created
WHERE excluded.source_created >= indicator.source_created
"""

# area_km2, hlgp4 a chp_2 katalog nemá, při aktualizaci je necháváme beze změny
SQL_STANICE = """
INSERT INTO station (station_id, dbc, name, stream, lat, lon, spa_typ, has_forecast, source_created)
VALUES (:station_id, :dbc, :name, :stream, :lat, :lon, :spa_typ, :has_forecast, :source_created)
ON CONFLICT (station_id) DO UPDATE SET
    dbc = excluded.dbc, name = excluded.name, stream = excluded.stream,
    lat = excluded.lat, lon = excluded.lon, spa_typ = excluded.spa_typ,
    has_forecast = excluded.has_forecast, source_created = excluded.source_created
WHERE excluded.source_created >= station.source_created
"""

SQL_LIMIT = """
INSERT INTO station_limit (station_id, quantity, unit_id, dry, spa1, spa2, spa3, q50, source_created)
VALUES (:station_id, :quantity, :unit_id, :dry, :spa1, :spa2, :spa3, :q50, :source_created)
ON CONFLICT (station_id, quantity) DO UPDATE SET
    unit_id = excluded.unit_id, dry = excluded.dry, spa1 = excluded.spa1,
    spa2 = excluded.spa2, spa3 = excluded.spa3, q50 = excluded.q50,
    source_created = excluded.source_created
WHERE excluded.source_created >= station_limit.source_created
"""

SQL_METADATA_STANICE = """
UPDATE station SET area_km2 = :area_km2, hlgp4 = :hlgp4
WHERE station_id = :station_id
"""

SQL_POVODI = """
UPDATE station SET chp_2 = :chp_2
WHERE station_id = :station_id
"""

SQL_MERENI = """
INSERT INTO observation (station_id, tscon_id, ts, value)
VALUES (:station_id, :tscon_id, :ts, :value)
ON CONFLICT (station_id, tscon_id, ts)
DO UPDATE SET value = excluded.value
"""

# nepřepíše českou stanici ani novější stažení
SQL_STANICE_IMGW = """
INSERT INTO station (station_id, dbc, name, stream, lat, lon, has_forecast, source_created, provider)
VALUES (:station_id, :dbc, :name, :stream, :lat, :lon, 0, :source_created, 'IMGW')
ON CONFLICT (station_id) DO UPDATE SET
    dbc = excluded.dbc, name = excluded.name, stream = excluded.stream,
    lat = excluded.lat, lon = excluded.lon, source_created = excluded.source_created
WHERE station.provider = 'IMGW' AND excluded.source_created >= station.source_created
"""

SQL_UDAJE_IMGW = """
INSERT INTO station_imgw (station_id, river_km, gauge_zero_m, warning_cm, alarm_cm, source_created)
VALUES (:station_id, :river_km, :gauge_zero_m, :warning_cm, :alarm_cm, :source_created)
ON CONFLICT (station_id) DO UPDATE SET
    river_km = excluded.river_km, gauge_zero_m = excluded.gauge_zero_m,
    warning_cm = excluded.warning_cm, alarm_cm = excluded.alarm_cm,
    source_created = excluded.source_created
WHERE excluded.source_created >= station_imgw.source_created
"""

# stejná výstraha chodí v každém kole, dokud platí nebo dokud ji IMGW nezruší (starší stažení nepřepíše novější údaje)
SQL_VYSTRAHA_IMGW = """
INSERT INTO warning_imgw (office, number, issued_ts, level, event, valid_from, valid_to, probability, course, comment,
                          areas, first_seen, last_seen)
VALUES (:office, :number, :issued_ts, :level, :event, :valid_from, :valid_to, :probability, :course, :comment,
        :areas, :seen, :seen)
ON CONFLICT (office, number, issued_ts) DO UPDATE SET
    level = CASE WHEN excluded.last_seen >= warning_imgw.last_seen THEN excluded.level ELSE warning_imgw.level END,
    event = CASE WHEN excluded.last_seen >= warning_imgw.last_seen THEN excluded.event ELSE warning_imgw.event END,
    valid_from = CASE WHEN excluded.last_seen >= warning_imgw.last_seen THEN excluded.valid_from ELSE warning_imgw.valid_from END,
    valid_to = CASE WHEN excluded.last_seen >= warning_imgw.last_seen THEN excluded.valid_to ELSE warning_imgw.valid_to END,
    probability = CASE WHEN excluded.last_seen >= warning_imgw.last_seen THEN excluded.probability ELSE warning_imgw.probability END,
    course = CASE WHEN excluded.last_seen >= warning_imgw.last_seen THEN excluded.course ELSE warning_imgw.course END,
    comment = CASE WHEN excluded.last_seen >= warning_imgw.last_seen THEN excluded.comment ELSE warning_imgw.comment END,
    areas = CASE WHEN excluded.last_seen >= warning_imgw.last_seen THEN excluded.areas ELSE warning_imgw.areas END,
    first_seen = min(first_seen, excluded.first_seen), last_seen = max(last_seen, excluded.last_seen)
"""

SQL_KONTROLA_ZDROJE = """
INSERT INTO source_check (source, checked_ts) VALUES (?, ?)
ON CONFLICT (source) DO UPDATE SET checked_ts = max(checked_ts, excluded.checked_ts)
"""

SQL_PREDPOVED = """
INSERT INTO forecast (station_id, tscon_id, origin_ts, ts, value)
VALUES (:station_id, :tscon_id, :origin_ts, :ts, :value)
ON CONFLICT (station_id, tscon_id, origin_ts, ts)
DO UPDATE SET value = excluded.value
"""

SQL_CHARAKTERISTIKA = """
INSERT INTO characteristic (station_id, char_type, param, value, period)
VALUES (:station_id, :char_type, :param, :value, :period)
"""

SQL_BOD_KRIVKY = """
INSERT INTO rating_curve (station_id, h, q, curve_id, valid_from, valid_to)
VALUES (:station_id, :h, :q, :curve_id, :valid_from, :valid_to)
ON CONFLICT (station_id, h) DO UPDATE SET q = excluded.q
"""


class NesouladSDatabazi(Exception):
    """Soubor odkazuje na neznámou stanici/ukazatel nebo nesedí jednotka."""


def zapis(spojeni: sqlite3.Connection, obsah: dict) -> str:
    druh = obsah["druh"]
    if druh == "ciselnik":
        zapsano = zapis_ciselniku(spojeni, obsah)
        return (f"číselník ukazatelů z {obsah['vytvoreno']}: ukazatelů v souboru: {len(obsah['ukazatele'])}, "
                f"zapsáno: {zapsano}" + _poznamka_o_starsim(zapsano, len(obsah["ukazatele"])))
    if druh == "katalog":
        zapsano = zapis_katalogu(spojeni, obsah)
        return (f"katalog stanic z {obsah['vytvoreno']}: stanic v souboru: {len(obsah['stanice'])}, "
                f"zapsáno: {zapsano}" + _poznamka_o_starsim(zapsano, len(obsah["stanice"])))
    if druh == "metadata_stanic":
        doplneno, chybi = zapis_metadat_stanic(spojeni, obsah)
        return (f"metadata stanic z {obsah['vytvoreno']}: doplněno stanic: {doplneno}, "
                f"přeskočeno (nejsou v tabulce stanic): {chybi}")
    if druh == "vymezeni":
        pocty = zapis_vymezeni(spojeni, obsah["stanice"])
        rozpis = ", ".join(f"{chp}: {n}" for chp, n in sorted(pocty.items()))
        return f"vymezení povodí: stanic: {sum(pocty.values())} ({rozpis})"
    if druh == "charakteristiky":
        zapsano = zapis_charakteristik(spojeni, obsah)
        return f"hydrologické charakteristiky stanice {obsah['station_id']}: zapsáno hodnot: {zapsano}"
    if druh == "merna_krivka":
        zapsano, predchozi = zapis_merne_krivky(spojeni, obsah)
        zmena = f" (nahradila křivku č. {predchozi})" if predchozi not in (None, obsah["curve_id"]) else ""
        return (f"měrná křivka stanice {obsah['station_id']} č. {obsah['curve_id']}: "
                f"zapsáno bodů: {zapsano}{zmena}")
    if druh == "imgw_hydro":
        stanic, mereni, nove = zapis_imgw(spojeni, obsah)
        return f"data IMGW stažená {obsah['stazeno']}: stanic: {stanic}, měření: {mereni} (nových: {nove})"
    if druh == "imgw_vystrahy":
        novych = zapis_vystrah_imgw(spojeni, obsah)
        return (f"výstrahy IMGW stažené {obsah['stazeno']}: pro povodí Odry: {len(obsah['vystrahy'])} "
                f"(nových: {novych}), v celém Polsku: {obsah['celkem']}")
    mereni, predpovedi = zapis_zaznamy(spojeni, obsah["zaznamy"])
    return f"zapsáno měření: {mereni}, hodnot předpovědi: {predpovedi}"


def zapis_ciselniku(spojeni: sqlite3.Connection, obsah: dict) -> int:
    ukazatele = [dict(u, source_created=obsah["vytvoreno"]) for u in obsah["ukazatele"]]
    with spojeni:
        zapsano = spojeni.executemany(SQL_UKAZATEL, ukazatele).rowcount
    return zapsano


def zapis_katalogu(spojeni: sqlite3.Connection, obsah: dict) -> int:
    stanice = [dict(s, source_created=obsah["vytvoreno"]) for s in obsah["stanice"]]
    limity = [dict(l, source_created=obsah["vytvoreno"]) for l in obsah["limity"]]
    with spojeni:
        zapsano = spojeni.executemany(SQL_STANICE, stanice).rowcount
        spojeni.executemany(SQL_LIMIT, limity)
    return zapsano


def zapis_metadat_stanic(spojeni: sqlite3.Connection, obsah: dict) -> tuple[int, int]:
    with spojeni:
        doplneno = spojeni.executemany(SQL_METADATA_STANICE, obsah["stanice"]).rowcount
    return doplneno, len(obsah["stanice"]) - doplneno


def zapis_vymezeni(spojeni: sqlite3.Connection, prirazeni: list[dict]) -> dict:
    zname = {radek[0] for radek in spojeni.execute("SELECT station_id FROM station")}
    chybi = [p["station_id"] for p in prirazeni if p["station_id"] not in zname]
    if chybi:
        raise NesouladSDatabazi(
            f"vymezení se nezapsalo, stanic, které nejsou v tabulce stanic: {len(chybi)} "
            f"(první: {chybi[0]}). Načtěte nejdřív katalog stanic, ze kterého vymezení vzniklo.")
    with spojeni:
        spojeni.execute("UPDATE station SET chp_2 = NULL")
        spojeni.executemany(SQL_POVODI, prirazeni)
    return dict(Counter(p["chp_2"] for p in prirazeni))


def zapis_charakteristik(spojeni: sqlite3.Connection, obsah: dict) -> int:
    _zkontroluj_stanici(spojeni, obsah["station_id"])
    with spojeni:
        spojeni.executemany("DELETE FROM characteristic WHERE station_id = ? AND char_type = ?",
                            [(obsah["station_id"], typ) for typ in obsah["typy"]])
        spojeni.executemany(SQL_CHARAKTERISTIKA, obsah["radky"])
    return len(obsah["radky"])


def zapis_merne_krivky(spojeni: sqlite3.Connection, obsah: dict) -> tuple[int, str | None]:
    _zkontroluj_stanici(spojeni, obsah["station_id"])
    predchozi = spojeni.execute("SELECT curve_id FROM rating_curve WHERE station_id = ? LIMIT 1",
                                (obsah["station_id"],)).fetchone()
    spolecne = {k: obsah[k] for k in ("station_id", "curve_id", "valid_from", "valid_to")}
    with spojeni:
        spojeni.execute("DELETE FROM rating_curve WHERE station_id = ?", (obsah["station_id"],))
        spojeni.executemany(SQL_BOD_KRIVKY, [dict(spolecne, **bod) for bod in obsah["body"]])
    return len(obsah["body"]), predchozi[0] if predchozi else None


def _zkontroluj_stanici(spojeni: sqlite3.Connection, station_id: str) -> None:
    if spojeni.execute("SELECT 1 FROM station WHERE station_id = ?", (station_id,)).fetchone() is None:
        raise NesouladSDatabazi(f"soubor se nezapsal: stanice {station_id} není v tabulce stanic "
                                "(není v žádném načteném denním katalogu stanic meta1)")


def zapis_zaznamy(spojeni: sqlite3.Connection, zaznamy: list[dict]) -> tuple[int, int]:
    _zkontroluj_proti_databazi(spojeni, zaznamy)

    mereni = []
    predpovedi = []
    for z in zaznamy:
        if z["tscon_id"].endswith(PRIPONA_PREDPOVEDI):
            predpovedi.append(z)
        else:
            mereni.append(z)
    predpovedi = _dopln_pocatek(predpovedi)

    with spojeni:
        spojeni.executemany(SQL_MERENI, mereni)
        spojeni.executemany(SQL_PREDPOVED, predpovedi)

    return len(mereni), len(predpovedi)


def _zkontroluj_proti_databazi(spojeni: sqlite3.Connection, zaznamy: list[dict]) -> None:
    zname_stanice = {radek[0] for radek in spojeni.execute("SELECT station_id FROM station")}

    problemy = []
    for station_id in sorted({z["station_id"] for z in zaznamy}):
        if station_id not in zname_stanice:
            problemy.append(f"stanice {station_id} není v tabulce stanic "
                            "(není v žádném načteném denním katalogu stanic meta1)")
    problemy.extend(_problemy_ukazatelu(spojeni, zaznamy))
    if problemy:
        raise NesouladSDatabazi("soubor se nezapsal: " + "; ".join(problemy))


def _problemy_ukazatelu(spojeni: sqlite3.Connection, zaznamy: list[dict]) -> list[str]:
    jednotky = dict(spojeni.execute("SELECT tscon_id, unit_id FROM indicator").fetchall())
    problemy = []
    for tscon_id, unit in sorted({(z["tscon_id"], z["unit"]) for z in zaznamy}):
        if tscon_id not in jednotky:
            problemy.append(f"ukazatel {tscon_id} není v číselníku ukazatelů (načtěte číselník meta2)")
        elif unit != jednotky[tscon_id]:
            problemy.append(f"řada {tscon_id} má jednotku {unit}, číselník uvádí {jednotky[tscon_id]}")
    return problemy


def zapis_imgw(spojeni: sqlite3.Connection, obsah: dict) -> tuple[int, int, int]:
    problemy = _problemy_ukazatelu(spojeni, obsah["mereni"])
    for udaje in obsah["stanice"]:
        radek = spojeni.execute("SELECT provider FROM station WHERE station_id = ?", (udaje["station_id"],)).fetchone()
        if radek is not None and radek[0] != "IMGW":
            problemy.append(f"stanice {udaje['station_id']} už v tabulce stanic je, ale od jiného zdroje ({radek[0]})")
    if problemy:
        raise NesouladSDatabazi("soubor se nezapsal: " + "; ".join(problemy))

    nove = sum(1 for m in obsah["mereni"] if spojeni.execute(
        "SELECT 1 FROM observation WHERE station_id = ? AND tscon_id = ? AND ts = ?",
        (m["station_id"], m["tscon_id"], m["ts"])).fetchone() is None)
    stanice = [dict(udaje, source_created=obsah["stazeno"]) for udaje in obsah["stanice"]]
    with spojeni:
        spojeni.executemany(SQL_STANICE_IMGW, stanice)
        spojeni.executemany(SQL_UDAJE_IMGW, stanice)
        spojeni.executemany(SQL_MERENI, obsah["mereni"])
    return len(stanice), len(obsah["mereni"]), nove


# nastaví dílčí povodí polských stanic ({station_id: kód nebo None}), mění jen rozdílné řádky
def zapis_povodi_imgw(spojeni: sqlite3.Connection, prirazeni: dict) -> int:
    with spojeni:
        zmeny = [(prirazeni.get(station_id), station_id)
                 for station_id, basin in spojeni.execute("SELECT station_id, basin FROM station_imgw").fetchall()
                 if prirazeni.get(station_id) != basin]
        spojeni.executemany("UPDATE station_imgw SET basin = ? WHERE station_id = ?", zmeny)
    return len(zmeny)


# zapíše výstrahy a čas kontroly (i když žádná neplatí), vrací počet nově přidaných
def zapis_vystrah_imgw(spojeni: sqlite3.Connection, obsah: dict) -> int:
    radky = [dict(v, areas=json.dumps(v["areas"], ensure_ascii=False), seen=obsah["stazeno"])
             for v in obsah["vystrahy"]]
    pocet = "SELECT count(*) FROM warning_imgw"
    with spojeni:
        pred = spojeni.execute(pocet).fetchone()[0]
        spojeni.executemany(SQL_VYSTRAHA_IMGW, radky)
        spojeni.execute(SQL_KONTROLA_ZDROJE, (KONTROLA_VYSTRAH, obsah["stazeno"]))
        return spojeni.execute(pocet).fetchone()[0] - pred


def _dopln_pocatek(predpovedi: list[dict]) -> list[dict]:
    pocatky = {}
    for z in predpovedi:
        rada = (z["station_id"], z["tscon_id"])
        if rada not in pocatky or z["ts"] < pocatky[rada]:
            pocatky[rada] = z["ts"]

    doplnene = []
    for z in predpovedi:
        novy = dict(z)
        novy["origin_ts"] = pocatky[(z["station_id"], z["tscon_id"])]
        doplnene.append(novy)
    return doplnene


def _poznamka_o_starsim(zapsano: int, v_souboru: int) -> str:
    if zapsano < v_souboru:
        return " (ostatní mají v databázi údaje z novějšího souboru)"
    return ""


# CLI pro ruční import

def rozbal_cesty(argumenty: list[str]) -> list[str]:
    soubory = []
    for argument in argumenty:
        if os.path.isdir(argument):
            soubory.extend(_soubory_ve_slozce(argument))
        elif any(znak in argument for znak in "*?["):
            nalezene = sorted(glob.glob(argument))
            if not nalezene:
                soubory.append(argument)
            for cesta in nalezene:
                if os.path.isdir(cesta):
                    soubory.extend(_soubory_ve_slozce(cesta))
                elif _importovat(os.path.basename(cesta)):
                    soubory.append(cesta)
        else:
            soubory.append(argument)

    # deduplikace podle normalizované cesty (na Windows case-insensitive)
    jedinecne = []
    videne = set()
    for cesta in soubory:
        klic = os.path.normcase(os.path.abspath(cesta))
        if klic not in videne:
            videne.add(klic)
            jedinecne.append(cesta)
    return jedinecne


def _importovat(jmeno: str) -> bool:
    if parse.druh_archivu_imgw(jmeno):
        return True
    jmeno = jmeno.lower()
    return jmeno.endswith(PRIPONY) and jmeno not in NEIMPORTOVAT


def _soubory_ve_slozce(slozka: str) -> list[str]:
    nalezene = []
    for koren, _, jmena in os.walk(slozka):
        for jmeno in jmena:
            if _importovat(jmeno):
                nalezene.append(os.path.join(koren, jmeno))
    return sorted(nalezene)


def main(argumenty: list[str], cesta_databaze: str = db.VYCHOZI_DATABAZE) -> int:
    if not argumenty:
        print("Použití: python -m backend.pipeline.load <soubory nebo složky>")
        return 2
    soubory = rozbal_cesty(argumenty)
    if not soubory:
        print("V zadaných složkách není žádný soubor .json, .json.zip, .json.gz, .csv ani soubor archivu IMGW.")
        return 1

    try:
        spojeni = db.pripoj(cesta_databaze)
    except (sqlite3.Error, db.StaraDatabaze) as chyba:
        print(f"CHYBA: {chyba}")
        return 1

    nepodarilo = 0
    try:
        pred = db.pocty(spojeni)

        # nejdřív zjistíme druhy souborů, abychom je mohli zapsat ve správném pořadí
        fronta = []
        for poradi, cesta in enumerate(soubory):
            try:
                druh = parse.druh_souboru(cesta)
            except (OSError, parse.ChybaFormatu) as chyba:
                print(cesta)
                print(f"  CHYBA: {_popis_chyby(chyba)}")
                nepodarilo += 1
                continue
            fronta.append((PORADI_DRUHU.index(druh), _poradi_dat(cesta) if druh == "data" else 0, poradi, cesta))

        vymezeni = [cesta for druh, _, _, cesta in fronta if PORADI_DRUHU[druh] == "vymezeni"]
        if len(vymezeni) > 1:
            print(f"UPOZORNĚNÍ: zadaná vymezení povodí: {len(vymezeni)}. Každé nahradí to předchozí, "
                  f"platit bude poslední ({vymezeni[-1]}).")

        stanice_imgw = None
        for druh, _, _, cesta in sorted(fronta):
            print(cesta)
            try:
                if PORADI_DRUHU[druh] in ARCHIV_IMGW:
                    # stanice až po souborech z API, které je zakládají (jsou ve frontě dřív)
                    if stanice_imgw is None:
                        stanice_imgw = _stanice_archivu(spojeni)
                    print(f"  {_zapis_archivu(spojeni, cesta, stanice_imgw)}")
                else:
                    print(f"  {zapis(spojeni, parse.precti(cesta))}")
            except (OSError, parse.ChybaFormatu, NesouladSDatabazi) as chyba:
                print(f"  CHYBA: {_popis_chyby(chyba)}")
                nepodarilo += 1
            except (sqlite3.Error, OverflowError) as chyba:
                print(f"  CHYBA při zápisu do databáze: {chyba}")
                nepodarilo += 1

        if not _povodi_imgw(spojeni):
            nepodarilo += 1
        po = db.pocty(spojeni)
    finally:
        spojeni.close()

    print(cesta_databaze)
    for tabulka, popis in db.TABULKY.items():
        print(f"  {popis}: řádků před zápisem: {pred[tabulka]}, po zápisu: {po[tabulka]}")
    return 1 if nepodarilo else 0


# archiv IMGW obsahuje všechny polské stanice, bereme jen ty ze seznamu už založené v DB
def _stanice_archivu(spojeni: sqlite3.Connection) -> set[str] | Exception:
    from backend.pipeline import imgw, imgw_archiv   # až tady, oba moduly importují load.py
    try:
        stanice = imgw_archiv.stanice_pro_import(spojeni)
    except (OSError, parse.ChybaFormatu) as chyba:
        return parse.ChybaFormatu(f"seznam stanic {imgw.SEZNAM_STANIC} nejde přečíst, archiv IMGW nejde zapsat: "
                                  f"{_popis_chyby(chyba)}")
    if not stanice:
        return NesouladSDatabazi("v databázi není žádná stanice ze seznamu stanic IMGW, zadejte i soubory "
                                 "z API (data/raw/imgw/hydro), které stanice zakládají")
    return stanice


def _zapis_archivu(spojeni: sqlite3.Connection, cesta: str, stanice) -> str:
    from backend.pipeline import imgw_archiv, imgw_komunikat
    if isinstance(stanice, Exception):
        raise stanice
    if parse.druh_archivu_imgw(cesta) in KOMUNIKATY_IMGW:
        return imgw_komunikat.zapis_soubor(spojeni, cesta, stanice)
    return imgw_archiv.zapis_soubor(spojeni, cesta, stanice)


# doplní dílčí povodí polských stanic ze seznamu stanice_imgw.csv, aby byla obnovená DB úplná
def _povodi_imgw(spojeni: sqlite3.Connection) -> bool:
    if not spojeni.execute("SELECT 1 FROM station_imgw LIMIT 1").fetchone():
        return True
    from backend.pipeline import imgw   # až tady, imgw.py importuje load.py
    try:
        stanice = imgw.nacti_seznam(imgw.SEZNAM_STANIC)
        zmen = zapis_povodi_imgw(spojeni, {parse.PREDPONA_IMGW + cislo: povodi for cislo, povodi in stanice.items()})
    except (OSError, parse.ChybaFormatu, sqlite3.Error) as chyba:
        print(f"CHYBA: dílčí povodí polských stanic se nenastavila ({imgw.SEZNAM_STANIC}): {_popis_chyby(chyba)}")
        return False
    print(f"dílčí povodí polských stanic podle seznamu stanic: nastaveno nebo změněno u stanic: {zmen}")
    return True


# při obnově DB z celého data/ musí jít ranní zálohy now/predpovedi před now, recent a historical
def _poradi_dat(cesta: str) -> int:
    casti = os.path.normpath(cesta).replace("\\", "/").lower().split("/")[:-1]
    if "now" in casti and "predpovedi" in casti:
        return 0
    if "now" in casti:
        return 1
    if "recent" in casti:
        return 2
    if "historical" in casti:
        return 3
    return 2


def _popis_chyby(chyba: Exception) -> str:
    if isinstance(chyba, OSError):
        return f"soubor nejde otevřít ({chyba})"
    return str(chyba)


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="  UPOZORNĚNÍ: %(message)s", stream=sys.stdout)
    sys.exit(main(sys.argv[1:]))