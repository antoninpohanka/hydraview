# SQLite databáze: schéma tabulek, připojení a jednoduchý výpis obsahu.
# Kontrola z příkazové řádky: python -m backend.db

import os
import sqlite3
import sys

VYCHOZI_DATABAZE = os.path.join("data", "hydro.sqlite")

# verze schématu v PRAGMA user_version (2 -> 3 jen přibyla characteristic a rating_curve)
VERZE_STAVBY = 3
PREVODITELNE = (2,)

TABULKY = {
    "indicator": "číselník ukazatelů",
    "station": "stanice",
    "station_limit": "limity",
    "observation": "měření",
    "forecast": "předpovědi",
    "characteristic": "charakteristiky",
    "rating_curve": "měrné křivky",
}

# NOT NULL u PK musí být výslovně, SQLite jinak dovolí NULL; source_created slouží k hlídání novějších metadat
SCHEMA = """
CREATE TABLE IF NOT EXISTS indicator (
    tscon_id        TEXT NOT NULL PRIMARY KEY,   -- H, Q, H_F, HD, QM ...
    name            TEXT NOT NULL,
    unit_id         TEXT NOT NULL,
    unit            TEXT NOT NULL,
    source_created  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS station (
    station_id      TEXT NOT NULL PRIMARY KEY,   -- WIGOS ID
    dbc             TEXT NOT NULL,               -- číslo stanice ČHMÚ
    name            TEXT NOT NULL,
    stream          TEXT,
    lat             REAL,                        -- WGS 84 (GEOGR1)
    lon             REAL,                        -- WGS 84 (GEOGR2)
    spa_typ         TEXT,                        -- H nebo Q
    has_forecast    INTEGER,
    area_km2        REAL,
    hlgp4           TEXT,
    chp_2           TEXT,                        -- povodí II. řádu (NULL = mimo zájmové území)
    source_created  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS station_limit (
    station_id      TEXT NOT NULL REFERENCES station (station_id),
    quantity        TEXT NOT NULL,               -- H nebo Q
    unit_id         TEXT,
    dry             REAL,
    spa1            REAL,
    spa2            REAL,
    spa3            REAL,
    q50             REAL,                        -- v katalogu vedeno jako SPA4
    source_created  TEXT NOT NULL,
    PRIMARY KEY (station_id, quantity)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS observation (
    station_id  TEXT NOT NULL REFERENCES station (station_id),
    tscon_id    TEXT NOT NULL REFERENCES indicator (tscon_id),
    ts          TEXT NOT NULL,                   -- UTC
    value       REAL,
    PRIMARY KEY (station_id, tscon_id, ts)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS forecast (
    station_id  TEXT NOT NULL REFERENCES station (station_id),
    tscon_id    TEXT NOT NULL REFERENCES indicator (tscon_id),
    origin_ts   TEXT NOT NULL,                   -- počátek běhu předpovědi
    ts          TEXT NOT NULL,
    value       REAL,
    PRIMARY KEY (station_id, tscon_id, origin_ts, ts)
) WITHOUT ROWID;

-- Dlouhodobé charakteristiky (pozn.: QM je tu M-denní průtok, ne měsíční průměr)
CREATE TABLE IF NOT EXISTS characteristic (
    station_id  TEXT NOT NULL REFERENCES station (station_id),
    char_type   TEXT NOT NULL,                   -- QM, QM_AVG, QM_MIN, QM_MAX, QN, QA, PA
    param       INTEGER NOT NULL,
    value       REAL,                            -- m3/s (PA v mm)
    period      TEXT,
    PRIMARY KEY (station_id, char_type, param)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS rating_curve (
    station_id  TEXT NOT NULL REFERENCES station (station_id),
    h           REAL NOT NULL,                   -- cm
    q           REAL,                            -- m3/s
    curve_id    TEXT NOT NULL,
    valid_from  TEXT,
    valid_to    TEXT,
    PRIMARY KEY (station_id, h)
) WITHOUT ROWID;
"""


class StaraDatabaze(Exception):
    pass


def pripoj(cesta: str = VYCHOZI_DATABAZE) -> sqlite3.Connection:
    slozka = os.path.dirname(cesta)
    if slozka:
        os.makedirs(slozka, exist_ok=True)

    spojeni = sqlite3.connect(cesta, timeout=30)
    try:
        # SQLite zapíná kontrolu cizích klíčů až pro každé spojení zvlášť
        spojeni.execute("PRAGMA foreign_keys = ON")

        verze = spojeni.execute("PRAGMA user_version").fetchone()[0]
        pocet_tabulek = spojeni.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'").fetchone()[0]

        if pocet_tabulek > 0 and verze != VERZE_STAVBY and verze not in PREVODITELNE:
            raise StaraDatabaze(
                f"{cesta}: databáze má stavbu verze {verze}, program čeká verzi {VERZE_STAVBY}. "
                "Smažte ten soubor a naplňte databázi znovu ze stažených souborů.")

        if cesta != ":memory:":
            # WAL dovolí číst z API a zároveň zapisovat z pipeline
            spojeni.execute("PRAGMA journal_mode = WAL")
        spojeni.executescript(SCHEMA)
        if verze != VERZE_STAVBY:
            # zapisovat jen při migraci, zbytečně by to jinak zamykalo DB
            spojeni.execute(f"PRAGMA user_version = {VERZE_STAVBY}")
    except Exception:
        spojeni.close()
        raise
    return spojeni


def pocet_radku(spojeni: sqlite3.Connection, tabulka: str = "observation") -> int:
    # název tabulky nejde dát jako parametr, kontrola přes TABULKY
    if tabulka not in TABULKY:
        raise ValueError(f"neznámá tabulka: {tabulka}")
    return spojeni.execute(f"SELECT COUNT(*) FROM {tabulka}").fetchone()[0]


def pocty(spojeni: sqlite3.Connection) -> dict:
    return {tabulka: pocet_radku(spojeni, tabulka) for tabulka in TABULKY}


def prehled_stanic(spojeni: sqlite3.Connection) -> tuple:
    pocet, nejnovejsi = spojeni.execute(
        "SELECT COUNT(*), MAX(source_created) FROM station").fetchone()
    povodi = spojeni.execute("""
        SELECT chp_2, COUNT(*)
        FROM station
        WHERE chp_2 IS NOT NULL
        GROUP BY chp_2
        ORDER BY chp_2
    """).fetchall()
    return pocet, nejnovejsi, povodi


def prehled(spojeni: sqlite3.Connection) -> list[tuple]:
    dotaz = """
        SELECT station_id, tscon_id,
               COUNT(*),
               COUNT(*) - COUNT(value),
               MIN(ts), MAX(ts),
               MIN(value), MAX(value)
        FROM observation
        GROUP BY station_id, tscon_id
        ORDER BY station_id, tscon_id
    """
    return spojeni.execute(dotaz).fetchall()


def prehled_predpovedi(spojeni: sqlite3.Connection) -> list[tuple]:
    dotaz = """
        SELECT station_id, tscon_id,
               COUNT(DISTINCT origin_ts),
               COUNT(*),
               MIN(origin_ts), MAX(origin_ts),
               MIN(value), MAX(value)
        FROM forecast
        GROUP BY station_id, tscon_id
        ORDER BY station_id, tscon_id
    """
    return spojeni.execute(dotaz).fetchall()


def pocatky_podle_hodiny(spojeni: sqlite3.Connection) -> list[tuple]:
    return spojeni.execute("""
        SELECT substr(origin_ts, 12, 2) AS hodina, COUNT(DISTINCT origin_ts)
        FROM forecast
        GROUP BY hodina
        ORDER BY hodina
    """).fetchall()


def delky_behu(spojeni: sqlite3.Connection) -> list[tuple]:
    return spojeni.execute("""
        SELECT tscon_id, hodnot, COUNT(*)
        FROM (SELECT tscon_id, COUNT(*) AS hodnot FROM forecast
              GROUP BY station_id, tscon_id, origin_ts)
        GROUP BY tscon_id, hodnot
        ORDER BY tscon_id, hodnot
    """).fetchall()


def prehled_charakteristik(spojeni: sqlite3.Connection) -> tuple:
    typy = spojeni.execute("""
        SELECT char_type, COUNT(DISTINCT station_id), COUNT(*)
        FROM characteristic
        GROUP BY char_type
        ORDER BY char_type
    """).fetchall()
    krivky = spojeni.execute("""
        SELECT COUNT(DISTINCT station_id), COUNT(*), MIN(valid_from), MAX(valid_from)
        FROM rating_curve
    """).fetchone()
    return typy, krivky


def _cislo(hodnota) -> str:
    return "?" if hodnota is None else f"{hodnota:g}"


def main(cesta: str = VYCHOZI_DATABAZE) -> int:
    try:
        spojeni = pripoj(cesta)
    except (sqlite3.Error, StaraDatabaze) as chyba:
        print(f"CHYBA: {chyba}")
        return 1
    try:
        pocet = pocty(spojeni)
        stanic, nejnovejsi, povodi = prehled_stanic(spojeni)
        mereni = prehled(spojeni)
        predpovedi = prehled_predpovedi(spojeni)
        hodiny = pocatky_podle_hodiny(spojeni)
        delky = delky_behu(spojeni)
        typy, krivky = prehled_charakteristik(spojeni)
    finally:
        spojeni.close()

    print(cesta)
    print(f"číselník ukazatelů (tabulka indicator), ukazatelů: {pocet['indicator']}")
    if stanic == 0:
        print("stanice (tabulka station), stanic: 0 (načtěte katalog stanic)")
    else:
        print(f"stanice (tabulka station), stanic: {stanic}, nejnovější katalog: {nejnovejsi}")
    if povodi:
        rozpis = ", ".join(f"{chp}: {n}" for chp, n in povodi)
        print(f"  povodí II. řádu: {rozpis} (celkem {sum(n for _, n in povodi)})")
    else:
        print("  povodí II. řádu: zatím neurčeno (načtěte vymezení povodí)")
    print(f"limity (tabulka station_limit), řádků: {pocet['station_limit']}")
    print(f"měření (tabulka observation), řádků: {pocet['observation']}")
    for stanice, ukazatel, n, chybi, od, do, nejmene, nejvice in mereni:
        print(f"  {stanice} {ukazatel}: hodnot: {n}, chybějících: {chybi}, od {od} do {do}, "
              f"hodnoty od {_cislo(nejmene)} do {_cislo(nejvice)}")
    print(f"předpovědi (tabulka forecast), řádků: {pocet['forecast']}")
    for stanice, ukazatel, behy, n, prvni, posledni, nejmene, nejvice in predpovedi:
        print(f"  {stanice} {ukazatel}: běhů: {behy}, hodnot: {n}, "
              f"počátky od {prvni} do {posledni}, hodnoty od {_cislo(nejmene)} do {_cislo(nejvice)}")
    if hodiny:
        print("  počátky běhů podle hodiny (UTC): " + ", ".join(f"{h}: {n}" for h, n in hodiny))
        rozpis = {}
        for ukazatel, hodnot, behu in delky:
            rozpis.setdefault(ukazatel, []).append(f"{hodnot} hodnot: {behu}")
        for ukazatel, casti in rozpis.items():
            print(f"  délka běhů {ukazatel}: " + ", ".join(casti))
    print(f"charakteristiky (tabulka characteristic), řádků: {pocet['characteristic']}")
    for typ, stanic_typu, n in typy:
        print(f"  {typ}: stanic: {stanic_typu}, hodnot: {n}")
    stanic_krivky, bodu, prvni, posledni = krivky
    print(f"měrné křivky (tabulka rating_curve), stanic: {stanic_krivky}, bodů: {bodu}"
          + (f", začátky platnosti od {prvni} do {posledni}" if prvni else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())