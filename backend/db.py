# Připojení k databázi (SQLite, jeden soubor), stavba tabulek a přehled obsahu.
# Zápis dat je v load.py.
#
# Kontrola obsahu (ze složky projektu):  python -m backend.db

import os
import sqlite3
import sys

VYCHOZI_DATABAZE = os.path.join("data", "hydro.sqlite")

# Číslo stavby tabulek, zvýšit při každé změně tabulek. Databáze si ho pamatuje
# (PRAGMA user_version), takže program pozná soubor ze starší verze.
#   0 = první verze: jen observation, i se sloupcem issued_at (číslo se ještě nezapisovalo)
#   1 = observation a forecast
#   2 = navíc indicator, station a station_limit; cizí klíče
VERZE_STAVBY = 2

# Tabulky, na které se program smí ptát (jejich jména jdou do SQL jako text), a popis pro výpisy.
TABULKY = {
    "indicator": "číselník ukazatelů",
    "station": "stanice",
    "station_limit": "limity",
    "observation": "měření",
    "forecast": "předpovědi",
}

# NOT NULL u klíčů je nutné napsat výslovně, SQLite by jinak kvůli staré chybě povolilo v klíči NULL.
# NULL = údaj chybí (nikdy nula). source_created = datumVytvoreni souboru, ze kterého řádek je;
# podle něj zápis pozná, co je novější. origin_ts = počátek běhu předpovědi (čas jeho první hodnoty).
SCHEMA = """
CREATE TABLE IF NOT EXISTS indicator (
    tscon_id        TEXT NOT NULL PRIMARY KEY,   -- kód ukazatele: H, Q, H_F, HD, QM …
    name            TEXT NOT NULL,               -- název: Vodní stav
    unit_id         TEXT NOT NULL,               -- kód jednotky, jak je v datech: CM
    unit            TEXT NOT NULL,               -- jednotka k zobrazení: cm
    source_created  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS station (
    station_id      TEXT NOT NULL PRIMARY KEY,   -- identifikátor WIGOS: 0-203-1-294000
    dbc             TEXT NOT NULL,               -- číslo stanice ČHMÚ: 294000
    name            TEXT NOT NULL,
    stream          TEXT,                        -- tok; NULL = v katalogu chybí
    lat             REAL,                        -- zeměpisná šířka (GEOGR1), WGS 84
    lon             REAL,                        -- zeměpisná délka (GEOGR2), WGS 84
    spa_typ         TEXT,                        -- SPA se vyhlašují podle H, nebo Q
    has_forecast    INTEGER,                     -- 1 = ČHMÚ pro stanici vydává předpověď
    area_km2        REAL,                        -- plocha povodí ke stanici (historická metadata)
    hlgp4           TEXT,                        -- povodí IV. řádu (historická metadata)
    chp_2           TEXT,                        -- povodí II. řádu (vymezení); NULL = mimo vymezení
    source_created  TEXT NOT NULL                -- katalog, ze kterého jsou údaje o stanici
);

CREATE TABLE IF NOT EXISTS station_limit (
    station_id      TEXT NOT NULL REFERENCES station (station_id),
    quantity        TEXT NOT NULL,               -- H = vodní stav, Q = průtok
    unit_id         TEXT,                        -- CM nebo M3_S
    dry             REAL,                        -- limit sucha
    spa1            REAL,                        -- 1. stupeň povodňové aktivity
    spa2            REAL,
    spa3            REAL,
    q50             REAL,                        -- úroveň padesátiletého průtoku (v katalogu SPA4)
    source_created  TEXT NOT NULL,               -- katalog, ze kterého limity jsou
    PRIMARY KEY (station_id, quantity)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS observation (
    station_id  TEXT NOT NULL REFERENCES station (station_id),
    tscon_id    TEXT NOT NULL REFERENCES indicator (tscon_id),
    ts          TEXT NOT NULL,                   -- čas měření, UTC
    value       REAL,
    PRIMARY KEY (station_id, tscon_id, ts)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS forecast (
    station_id  TEXT NOT NULL REFERENCES station (station_id),
    tscon_id    TEXT NOT NULL REFERENCES indicator (tscon_id),
    origin_ts   TEXT NOT NULL,                   -- počátek běhu předpovědi
    ts          TEXT NOT NULL,                   -- čas, pro který hodnota platí
    value       REAL,
    PRIMARY KEY (station_id, tscon_id, origin_ts, ts)
) WITHOUT ROWID;
"""


class StaraDatabaze(Exception):
    pass                                       # soubor má jinou stavbu tabulek; smazat a naplnit znovu


# Otevře databázi (když neexistuje, vznikne) a založí chybějící tabulky. Na existující
# data nesahá. Soubor ze starší verze odmítne (StaraDatabaze). ":memory:" = jen v paměti (testy).
def pripoj(cesta: str = VYCHOZI_DATABAZE) -> sqlite3.Connection:
    slozka = os.path.dirname(cesta)
    if slozka:                                 # u ":memory:" složka není
        os.makedirs(slozka, exist_ok=True)

    # timeout: když zapisuje jiný program, čekat až 30 s (výchozí je 5 s)
    spojeni = sqlite3.connect(cesta, timeout=30)
    try:
        # Cizí klíče SQLite samo nehlídá a zapínají se pro každé spojení zvlášť.
        spojeni.execute("PRAGMA foreign_keys = ON")

        verze = spojeni.execute("PRAGMA user_version").fetchone()[0]
        pocet_tabulek = spojeni.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'").fetchone()[0]

        if pocet_tabulek > 0 and verze != VERZE_STAVBY:
            raise StaraDatabaze(
                f"{cesta}: databáze má stavbu verze {verze}, program čeká verzi {VERZE_STAVBY}. "
                "Smaž ten soubor a naplň databázi znovu ze stažených souborů.")

        if cesta != ":memory:":
            # WAL: čtení (notebook, API) a zápis (stahování) se navzájem neblokují.
            # Režim si databáze pamatuje; za běhu vedle ní leží hydro.sqlite-wal a -shm.
            spojeni.execute("PRAGMA journal_mode = WAL")
        spojeni.executescript(SCHEMA)
        if verze != VERZE_STAVBY:
            # jen u nové databáze, zápis při každém otevření by musel čekat na ostatní programy
            spojeni.execute(f"PRAGMA user_version = {VERZE_STAVBY}")
    except Exception:
        spojeni.close()
        raise
    return spojeni


def pocet_radku(spojeni: sqlite3.Connection, tabulka: str = "observation") -> int:
    # Jméno tabulky nejde předat jako parametr, vkládá se do textu příkazu,
    # proto jen jméno z TABULKY.
    if tabulka not in TABULKY:
        raise ValueError(f"neznámá tabulka: {tabulka}")
    return spojeni.execute(f"SELECT COUNT(*) FROM {tabulka}").fetchone()[0]


def pocty(spojeni: sqlite3.Connection) -> dict:
    return {tabulka: pocet_radku(spojeni, tabulka) for tabulka in TABULKY}


# (počet stanic, datum nejnovějšího katalogu, [(povodí II. řádu, počet stanic), …])
def prehled_stanic(spojeni: sqlite3.Connection) -> tuple:
    pocet, nejnovejsi = spojeni.execute(
        "SELECT COUNT(*), MAX(source_created) FROM station").fetchone()
    povodi = spojeni.execute("""
        SELECT chp_2, COUNT(*)
        FROM station
        WHERE chp_2 IS NOT NULL           -- jen stanice s určeným povodím
        GROUP BY chp_2
        ORDER BY chp_2
    """).fetchall()
    return pocet, nejnovejsi, povodi


# Pro každou řadu měření: stanice, ukazatel, počet hodnot, z toho chybějících, první a poslední čas.
def prehled(spojeni: sqlite3.Connection) -> list[tuple]:
    dotaz = """
        SELECT station_id, tscon_id,
               COUNT(*),                  -- počet řádků ve skupině
               COUNT(*) - COUNT(value),   -- COUNT(value) nepočítá NULL, rozdíl = chybějící
               MIN(ts), MAX(ts)           -- časy mají stejný tvar, proto je jde porovnávat jako text
        FROM observation
        GROUP BY station_id, tscon_id     -- jedna skupina = jedna řada jedné stanice
        ORDER BY station_id, tscon_id
    """
    return spojeni.execute(dotaz).fetchall()


# Pro každou předpovědní řadu: stanice, ukazatel, počet běhů, počet hodnot, nejstarší a nejnovější počátek.
def prehled_predpovedi(spojeni: sqlite3.Connection) -> list[tuple]:
    dotaz = """
        SELECT station_id, tscon_id,
               COUNT(DISTINCT origin_ts),      -- kolik různých počátků = kolik běhů předpovědi
               COUNT(*),
               MIN(origin_ts), MAX(origin_ts)
        FROM forecast
        GROUP BY station_id, tscon_id
        ORDER BY station_id, tscon_id
    """
    return spojeni.execute(dotaz).fetchall()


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
    finally:
        spojeni.close()

    print(cesta)
    print(f"číselník ukazatelů (tabulka indicator), ukazatelů: {pocet['indicator']}")
    if stanic == 0:
        print("stanice (tabulka station), stanic: 0 (načti katalog stanic)")
    else:
        print(f"stanice (tabulka station), stanic: {stanic}, nejnovější katalog: {nejnovejsi}")
    if povodi:
        rozpis = ", ".join(f"{chp}: {n}" for chp, n in povodi)
        print(f"  povodí II. řádu: {rozpis} (celkem {sum(n for _, n in povodi)})")
    else:
        print("  povodí II. řádu: zatím neurčeno (načti vymezení povodí)")
    print(f"limity (tabulka station_limit), řádků: {pocet['station_limit']}")
    print(f"měření (tabulka observation), řádků: {pocet['observation']}")
    for stanice, ukazatel, n, chybi, od, do in mereni:
        print(f"  {stanice} {ukazatel}: hodnot: {n}, chybějících: {chybi}, od {od} do {do}")
    print(f"předpovědi (tabulka forecast), řádků: {pocet['forecast']}")
    for stanice, ukazatel, behy, n, prvni, posledni in predpovedi:
        print(f"  {stanice} {ukazatel}: běhů: {behy}, hodnot: {n}, "
              f"počátky od {prvni} do {posledni}")
    return 0


if __name__ == "__main__":
    sys.exit(main())