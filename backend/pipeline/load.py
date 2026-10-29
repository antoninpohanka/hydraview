import glob        # hledání souborů podle vzoru s hvězdičkou
import logging
import os
import sqlite3
import sys
from collections import Counter   # počítadlo: kolikrát se která hodnota vyskytla

from backend import db               # připojení k databázi
from backend.pipeline import parse   # čtení souborů

PRIPONA_PREDPOVEDI = "_F"   # kódy H_F a Q_F jsou modelové předpovědi (číselník ČHMÚ, nález B7)
PRIPONY = (".json", ".csv")  # soubory, které program hledá ve složkách

# V jakém pořadí se druhy souborů zapisují. Co je v seznamu dřív, jde dřív.
PORADI_DRUHU = ("ciselnik", "katalog", "metadata_stanic", "vymezeni", "charakteristiky", "merna_krivka", "data")

# Příkazy SQL. Obecně:
#   - :station_id, :tscon_id … jsou místa, kam databáze dosadí hodnoty
#     ze záznamu podle jmen jeho klíčů. Hodnoty se do příkazu nikdy
#     nelepí jako text.
#   - ON CONFLICT ... DO UPDATE: když řádek se stejným klíčem už existuje,
#     místo chyby se přepíše. "excluded" je řádek, který se nepodařilo
#     vložit, tedy ten nový.
#   - WHERE za DO UPDATE: přepiš, jen když je nový řádek ze stejně starého
#     nebo novějšího souboru. Časy mají stejný tvar, proto je jde
#     porovnávat jako text.

SQL_UKAZATEL = """
INSERT INTO indicator (tscon_id, name, unit_id, unit, source_created)
VALUES (:tscon_id, :name, :unit_id, :unit, :source_created)
ON CONFLICT (tscon_id) DO UPDATE SET
    name = excluded.name, unit_id = excluded.unit_id, unit = excluded.unit,
    source_created = excluded.source_created
WHERE excluded.source_created >= indicator.source_created
"""

# Plocha povodí, HLGP4 a povodí II. řádu tu nejsou: katalog je nenese,
# takže je zápis katalogu nechá, jak jsou.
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

# UPDATE nic nevkládá: stanice, která v tabulce není, se jen přeskočí.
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

SQL_PREDPOVED = """
INSERT INTO forecast (station_id, tscon_id, origin_ts, ts, value)
VALUES (:station_id, :tscon_id, :origin_ts, :ts, :value)
ON CONFLICT (station_id, tscon_id, origin_ts, ts)
DO UPDATE SET value = excluded.value
"""

# Charakteristiky a křivka se zapisují po smazání těch starých (zapis_charakteristik,
# zapis_merne_krivky), konflikt s existujícím řádkem tedy nastat nemůže. U křivky jen
# opakovaný vodní stav v jednom souboru: platí poslední (parser na něj upozorní).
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
    """
    Soubor je v pořádku, ale nesedí k tomu, co je v databázi: chybí
    stanice nebo ukazatel, na který odkazuje, nebo nesouhlasí jednotka.
    Soubor se v tom případě nezapíše vůbec.
    """


# ---------------------------------------------------------------------------
# Zápis jednotlivých druhů souborů
# ---------------------------------------------------------------------------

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
        rozpis = ", ".join(f"{chp}: {n}" for chp, n in sorted(pocty.items()))   # {"2-01": 12, …} -> "2-01: 12, …"
        return f"vymezení povodí: stanic: {sum(pocty.values())} ({rozpis})"
    if druh == "charakteristiky":
        zapsano = zapis_charakteristik(spojeni, obsah)
        return f"hydrologické charakteristiky stanice {obsah['station_id']}: zapsáno hodnot: {zapsano}"
    if druh == "merna_krivka":
        zapsano, predchozi = zapis_merne_krivky(spojeni, obsah)
        zmena = f" (nahradila křivku č. {predchozi})" if predchozi not in (None, obsah["curve_id"]) else ""
        return (f"měrná křivka stanice {obsah['station_id']} č. {obsah['curve_id']}: "
                f"zapsáno bodů: {zapsano}{zmena}")
    mereni, predpovedi = zapis_zaznamy(spojeni, obsah["zaznamy"])
    return f"zapsáno měření: {mereni}, hodnot předpovědi: {predpovedi}"


def zapis_ciselniku(spojeni: sqlite3.Connection, obsah: dict) -> int:
    # dict(u, source_created=…) je kopie slovníku u s jedním klíčem navíc
    ukazatele = [dict(u, source_created=obsah["vytvoreno"]) for u in obsah["ukazatele"]]
    with spojeni:   # transakce: buď se zapíše všechno, nebo při chybě nic
        # rowcount = kolik řádků příkaz změnil; řádky, které WHERE nepustilo, se nepočítají
        zapsano = spojeni.executemany(SQL_UKAZATEL, ukazatele).rowcount
    return zapsano


def zapis_katalogu(spojeni: sqlite3.Connection, obsah: dict) -> int:
    stanice = [dict(s, source_created=obsah["vytvoreno"]) for s in obsah["stanice"]]
    limity = [dict(l, source_created=obsah["vytvoreno"]) for l in obsah["limity"]]
    with spojeni:
        zapsano = spojeni.executemany(SQL_STANICE, stanice).rowcount
        spojeni.executemany(SQL_LIMIT, limity)     # limity až po stanicích: odkazují na ně
    return zapsano


def zapis_metadat_stanic(spojeni: sqlite3.Connection, obsah: dict) -> tuple[int, int]:
    with spojeni:
        doplneno = spojeni.executemany(SQL_METADATA_STANICE, obsah["stanice"]).rowcount
    return doplneno, len(obsah["stanice"]) - doplneno


def zapis_vymezeni(spojeni: sqlite3.Connection, prirazeni: list[dict]) -> dict:
    zname = {radek[0] for radek in spojeni.execute("SELECT station_id FROM station")}   # množina známých stanic
    chybi = [p["station_id"] for p in prirazeni if p["station_id"] not in zname]
    if chybi:
        raise NesouladSDatabazi(
            f"vymezení se nezapsalo, stanic, které nejsou v tabulce stanic: {len(chybi)} "
            f"(první: {chybi[0]}). Načti nejdřív katalog stanic, ze kterého vymezení vzniklo.")
    with spojeni:
        spojeni.execute("UPDATE station SET chp_2 = NULL")    # staré vymezení pryč
        spojeni.executemany(SQL_POVODI, prirazeni)
    return dict(Counter(p["chp_2"] for p in prirazeni))       # Counter spočítá stanice v každém povodí


# Soubor charakteristik nahradí u stanice všechny typy, za které odpovídá (obsah["typy"]).
def zapis_charakteristik(spojeni: sqlite3.Connection, obsah: dict) -> int:
    _zkontroluj_stanici(spojeni, obsah["station_id"])
    with spojeni:
        spojeni.executemany("DELETE FROM characteristic WHERE station_id = ? AND char_type = ?",
                            [(obsah["station_id"], typ) for typ in obsah["typy"]])
        spojeni.executemany(SQL_CHARAKTERISTIKA, obsah["radky"])
    return len(obsah["radky"])


# Platná křivka nahradí tu dosavadní celou. Vrátí (počet bodů, číslo dosavadní křivky nebo None).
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

    # "with spojeni" je transakce: na konci bloku se změny potvrdí (commit),
    # když uvnitř nastane chyba, vrátí se zpět (rollback).
    with spojeni:
        spojeni.executemany(SQL_MERENI, mereni)          # provede příkaz jednou pro každý záznam
        spojeni.executemany(SQL_PREDPOVED, predpovedi)

    return len(mereni), len(predpovedi)


def _zkontroluj_proti_databazi(spojeni: sqlite3.Connection, zaznamy: list[dict]) -> None:
    zname_stanice = {radek[0] for radek in spojeni.execute("SELECT station_id FROM station")}
    jednotky = dict(spojeni.execute("SELECT tscon_id, unit_id FROM indicator").fetchall())   # kód -> jednotka

    problemy = []
    for station_id in sorted({z["station_id"] for z in zaznamy}):        # {…} = množina, každá stanice jednou
        if station_id not in zname_stanice:
            problemy.append(f"stanice {station_id} není v tabulce stanic "
                            "(není v žádném načteném denním katalogu stanic meta1)")
    for tscon_id, unit in sorted({(z["tscon_id"], z["unit"]) for z in zaznamy}):
        if tscon_id not in jednotky:
            problemy.append(f"ukazatel {tscon_id} není v číselníku ukazatelů (načti číselník meta2)")
        elif unit != jednotky[tscon_id]:
            problemy.append(f"řada {tscon_id} má jednotku {unit}, číselník uvádí {jednotky[tscon_id]}")
    if problemy:
        raise NesouladSDatabazi("soubor se nezapsal: " + "; ".join(problemy))


def _dopln_pocatek(predpovedi: list[dict]) -> list[dict]:
    pocatky = {}   # (stanice, ukazatel) -> zatím nejmenší nalezený čas
    for z in predpovedi:
        rada = (z["station_id"], z["tscon_id"])
        if rada not in pocatky or z["ts"] < pocatky[rada]:
            pocatky[rada] = z["ts"]

    doplnene = []
    for z in predpovedi:
        novy = dict(z)                                               # kopie záznamu, ať neměníme vstup
        novy["origin_ts"] = pocatky[(z["station_id"], z["tscon_id"])]
        doplnene.append(novy)
    return doplnene


def _poznamka_o_starsim(zapsano: int, v_souboru: int) -> str:
    if zapsano < v_souboru:
        return " (ostatní mají v databázi údaje z novějšího souboru)"
    return ""


# ---------------------------------------------------------------------------
# Spuštění z příkazové řádky
# ---------------------------------------------------------------------------

def rozbal_cesty(argumenty: list[str]) -> list[str]:
    soubory = []
    for argument in argumenty:
        if os.path.isdir(argument):
            soubory.extend(_soubory_ve_slozce(argument))
        elif any(znak in argument for znak in "*?["):      # je v argumentu některý ze znaků vzoru?
            nalezene = sorted(glob.glob(argument))
            if not nalezene:
                soubory.append(argument)
            for cesta in nalezene:
                if os.path.isdir(cesta):
                    soubory.extend(_soubory_ve_slozce(cesta))
                elif cesta.lower().endswith(PRIPONY):        # endswith umí porovnat s více příponami najednou
                    soubory.append(cesta)
        else:
            soubory.append(argument)

    # Opakování poznáme podle úplné cesty: abspath doplní složku, ve které
    # program běží, a zruší ".\", normcase na Windows srovná velká a malá písmena.
    jedinecne = []
    videne = set()
    for cesta in soubory:
        klic = os.path.normcase(os.path.abspath(cesta))
        if klic not in videne:
            videne.add(klic)
            jedinecne.append(cesta)                       # do výpisu jde cesta tak, jak byla zadaná
    return jedinecne


def _soubory_ve_slozce(slozka: str) -> list[str]:
    nalezene = []
    for koren, _, jmena in os.walk(slozka):             # projde složku i všechny podsložky
        for jmeno in jmena:
            if jmeno.lower().endswith(PRIPONY):
                nalezene.append(os.path.join(koren, jmeno))
    return sorted(nalezene)


def main(argumenty: list[str], cesta_databaze: str = db.VYCHOZI_DATABAZE) -> int:
    if not argumenty:
        print("Použití: python -m backend.pipeline.load <soubory nebo složky>")
        return 2
    soubory = rozbal_cesty(argumenty)
    if not soubory:
        print("V zadaných složkách není žádný soubor .json ani .csv.")
        return 1

    try:
        spojeni = db.pripoj(cesta_databaze)
    except (sqlite3.Error, db.StaraDatabaze) as chyba:   # soubor nejde otevřít nebo má starou stavbu
        print(f"CHYBA: {chyba}")
        return 1

    nepodarilo = 0
    try:
        pred = db.pocty(spojeni)

        # 1. průchod: zjistit druh každého souboru
        fronta = []
        for poradi, cesta in enumerate(soubory):
            try:
                druh = parse.druh_souboru(cesta)
            except (OSError, parse.ChybaFormatu) as chyba:
                print(cesta)
                print(f"  CHYBA: {_popis_chyby(chyba)}")
                nepodarilo += 1
                continue
            # trojice (pořadí druhu, pořadí v seznamu, cesta). Řadí se podle prvních
            # dvou čísel; cesta na pořadí vliv nemá, protože pořadí v seznamu je
            # u každého souboru jiné.
            fronta.append((PORADI_DRUHU.index(druh), poradi, cesta))

        # Každé vymezení nahradí to předchozí celé (zapis_vymezeni), takže
        # u dvou vymezení v jednom běhu by platilo to poslední. Raději to říct.
        vymezeni = [cesta for druh, _, cesta in fronta if PORADI_DRUHU[druh] == "vymezeni"]
        if len(vymezeni) > 1:
            print(f"UPOZORNĚNÍ: zadaná vymezení povodí: {len(vymezeni)}. Každé nahradí to předchozí, "
                  f"platit bude poslední ({vymezeni[-1]}).")

        # 2. průchod: zapsat soubory seřazené podle druhu, v rámci druhu v zadaném pořadí
        for _, _, cesta in sorted(fronta):
            print(cesta)
            try:
                print(f"  {zapis(spojeni, parse.precti(cesta))}")
            except (OSError, parse.ChybaFormatu, NesouladSDatabazi) as chyba:
                print(f"  CHYBA: {_popis_chyby(chyba)}")
                nepodarilo += 1
            except (sqlite3.Error, OverflowError) as chyba:   # zápis selhal; transakce se vrátila zpět
                print(f"  CHYBA při zápisu do databáze: {chyba}")
                nepodarilo += 1

        po = db.pocty(spojeni)
    finally:
        spojeni.close()                           # zavřít spojení, ať se stalo cokoli

    print(cesta_databaze)
    for tabulka, popis in db.TABULKY.items():     # .items() dává dvojice (klíč, hodnota)
        print(f"  {popis}: řádků před zápisem: {pred[tabulka]}, po zápisu: {po[tabulka]}")
    return 1 if nepodarilo else 0


def _popis_chyby(chyba: Exception) -> str:
    if isinstance(chyba, OSError):                # soubor neexistuje, je to složka, chybí práva …
        return f"soubor nejde otevřít ({chyba})"
    return str(chyba)


# Spustí se jen při "python -m backend.pipeline.load", ne při importu.
if __name__ == "__main__":
    # Upozornění z parseru (log.warning) se vypíšou do terminálu, do stejného
    # proudu jako ostatní výpis (stdout), aby byla vždy u svého souboru.
    logging.basicConfig(level=logging.WARNING, format="  UPOZORNĚNÍ: %(message)s", stream=sys.stdout)
    sys.exit(main(sys.argv[1:]))   # sys.argv[1:] = všechno, co je za názvem modulu