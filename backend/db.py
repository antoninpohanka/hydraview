# SQLite databáze: schéma tabulek, připojení a jednoduchý výpis obsahu.
# Kontrola z příkazové řádky: python -m backend.db

import os
import sqlite3
import sys

VYCHOZI_DATABAZE = os.path.join("data", "hydro.sqlite")

# verze schématu v PRAGMA user_version (3: characteristic + rating_curve, 4: station.provider + station_imgw,
# 5: station_imgw.basin, 6: phenomenon_imgw + period_imgw, 7: warning_imgw + source_check)
VERZE_STAVBY = 7
PREVODITELNE = (2, 3, 4, 5, 6)

TABULKY = {
    "indicator": "číselník ukazatelů",
    "station": "stanice",
    "station_limit": "limity",
    "station_imgw": "údaje stanic IMGW",
    "observation": "měření",
    "forecast": "předpovědi",
    "characteristic": "charakteristiky",
    "rating_curve": "měrné křivky",
    "phenomenon_imgw": "ledové jevy a zarůstání IMGW",
    "period_imgw": "měsíční a roční charakteristiky IMGW",
    "warning_imgw": "výstrahy IMGW",
}

# NOT NULL u PK musí být výslovně, SQLite jinak dovolí NULL, source_created hlídá novější metadata
SCHEMA = """
CREATE TABLE IF NOT EXISTS indicator (
    tscon_id        TEXT NOT NULL PRIMARY KEY,   -- H, Q, H_F, HD, QM ...
    name            TEXT NOT NULL,
    unit_id         TEXT NOT NULL,
    unit            TEXT NOT NULL,
    source_created  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS station (
    station_id      TEXT NOT NULL PRIMARY KEY,   -- WIGOS ID (u IMGW "IMGW-" + číslo)
    dbc             TEXT NOT NULL,               -- číslo stanice ČHMÚ nebo IMGW
    name            TEXT NOT NULL,
    stream          TEXT,
    lat             REAL,                        -- WGS 84 (GEOGR1)
    lon             REAL,                        -- WGS 84 (GEOGR2)
    spa_typ         TEXT,                        -- H nebo Q
    has_forecast    INTEGER,
    area_km2        REAL,
    hlgp4           TEXT,
    chp_2           TEXT,                        -- povodí II. řádu (NULL = mimo zájmové území)
    source_created  TEXT NOT NULL,               -- u IMGW čas stažení
    -- až na konci kvůli shodě pořadí sloupců po ALTER TABLE při migraci
    provider        TEXT NOT NULL DEFAULT 'CHMU' CHECK (provider IN ('CHMU', 'IMGW'))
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

-- doplňkové údaje polských stanic (české SPA zůstávají v station_limit)
CREATE TABLE IF NOT EXISTS station_imgw (
    station_id      TEXT NOT NULL PRIMARY KEY REFERENCES station (station_id),
    river_km        REAL,                        -- říční kilometr od ústí
    gauge_zero_m    REAL,                        -- nula vodočtu (m n. m., polský výškový systém)
    warning_cm      REAL,                        -- stan ostrzegawczy
    alarm_cm        REAL,                        -- stan alarmowy
    source_created  TEXT NOT NULL,               -- čas stažení
    basin           TEXT                         -- dílčí povodí podle stanice_imgw.csv (NULL = mimo seznam nebo ještě nenastaveno)
);

-- ledové jevy a zarůstání koryta z archivu IMGW (soubory zjaw), jen dny, kdy pozorovatel jev zapsal
CREATE TABLE IF NOT EXISTS phenomenon_imgw (
    station_id      TEXT NOT NULL REFERENCES station (station_id),
    day             TEXT NOT NULL,               -- YYYY-MM-DD
    ice_code        INTEGER,                     -- kód ledového jevu IMGW (1 až 43), NULL = jen zarůstání
    ice_share       INTEGER,                     -- podíl ledového jevu v desítkách procent (1 až 10), NULL = neuveden
    ice_cm          REAL,                        -- tloušťka ledu, NULL = neměřena
    overgrowth      TEXT,                        -- zarůstání koryta, kód dpw (např. 101), NULL = bez zarůstání
    PRIMARY KEY (station_id, day)
) WITHOUT ROWID;

-- měsíční, půlroční a roční charakteristiky z archivu IMGW (soubory mies a polr)
CREATE TABLE IF NOT EXISTS period_imgw (
    station_id      TEXT NOT NULL REFERENCES station (station_id),
    quantity        TEXT NOT NULL,               -- H, Q nebo T
    hydro_year      INTEGER NOT NULL,            -- hydrologický rok (2025 = 1. 11. 2024 až 31. 10. 2025)
    period          INTEGER NOT NULL,            -- 1 až 12 měsíc hydrologického roku (1 = listopad), 13 zimní
                                                 -- půlrok, 14 letní půlrok, 15 celý rok (IMGW u něj uvádí jen
                                                 -- průměr, roční minimum a maximum jsou extrémy půlroků)
    stat            INTEGER NOT NULL,            -- 1 minimum, 2 průměr, 3 maximum (extrémy jsou okamžité hodnoty)
    value           REAL NOT NULL,
    occurred_from   TEXT,                        -- začátek prvního výskytu extrému (YYYY-MM-DD, případně
                                                 -- YYYY-MM-DD HH:MM v čase podle IMGW), jen u půlročních a ročních
    occurred_to     TEXT,                        -- konec posledního výskytu extrému
    occurrences     INTEGER,                     -- kolikrát extrém v období nastal (IMGW uvádí každý výskyt zvlášť)
    PRIMARY KEY (station_id, quantity, hydro_year, period, stat)
) WITHOUT ROWID;

-- hydrologické výstrahy IMGW, které se týkají povodí Odry (ostrzeżenia hydrologiczne)
CREATE TABLE IF NOT EXISTS warning_imgw (
    office          TEXT NOT NULL,               -- biuro, které výstrahu vydalo (každé má vlastní číslování)
    number          TEXT NOT NULL,               -- číslo výstrahy
    issued_ts       TEXT NOT NULL,               -- vydáno (UTC)
    level           INTEGER NOT NULL,            -- stupeň 1 až 3, -1 = hydrologické sucho
    event           TEXT NOT NULL,               -- jev (polsky)
    valid_from      TEXT NOT NULL,
    valid_to        TEXT,                        -- NULL = do odvolání
    probability     INTEGER,                     -- %
    course          TEXT,                        -- očekávaný průběh (polsky)
    comment         TEXT,
    areas           TEXT NOT NULL,               -- JSON [{"wojewodztwo", "opis", "kody"}]
    first_seen      TEXT NOT NULL,               -- kdy ji stahování vidělo v seznamu platných poprvé a naposledy
    last_seen       TEXT NOT NULL,
    PRIMARY KEY (office, number, issued_ts)
) WITHOUT ROWID;

-- kdy se zdroj naposledy podařilo zkontrolovat (i když se v něm nic nezměnilo)
CREATE TABLE IF NOT EXISTS source_check (
    source          TEXT NOT NULL PRIMARY KEY,   -- imgw_vystrahy
    checked_ts      TEXT NOT NULL
) WITHOUT ROWID;

-- pokrývající index pro výpočet SNQ a měsíčních normálů IMGW přes všechny stanice
CREATE INDEX IF NOT EXISTS idx_period_imgw_norm
    ON period_imgw (quantity, stat, period, hydro_year, station_id, value);
"""

INDEX_PERIOD_IMGW = (
    "CREATE INDEX IF NOT EXISTS idx_period_imgw_norm "
    "ON period_imgw (quantity, stat, period, hydro_year, station_id, value)"
)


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
            # WAL dovolí číst z API a zároveň zapisovat z pipeline (měníme jen když ještě není WAL)
            rezim = spojeni.execute("PRAGMA journal_mode").fetchone()[0]
            if str(rezim).lower() != "wal":
                spojeni.execute("PRAGMA journal_mode = WAL")

        ma_index = (pocet_tabulek > 0 and verze == VERZE_STAVBY and spojeni.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = 'idx_period_imgw_norm'"
        ).fetchone() is not None)
        if pocet_tabulek == 0 or verze != VERZE_STAVBY or not ma_index:
            pred_izolaci = spojeni.isolation_level
            spojeni.isolation_level = None
            try:
                spojeni.execute("BEGIN IMMEDIATE")
                try:
                    if pocet_tabulek > 0 and verze in PREVODITELNE:
                        _preved(spojeni)
                    if pocet_tabulek == 0 or verze != VERZE_STAVBY:
                        _spust_ddl(spojeni, SCHEMA)
                        spojeni.execute(f"PRAGMA user_version = {VERZE_STAVBY}")
                    else:
                        spojeni.execute(INDEX_PERIOD_IMGW)
                    spojeni.execute("COMMIT")
                except BaseException:
                    if spojeni.in_transaction:
                        spojeni.execute("ROLLBACK")
                    raise
            finally:
                spojeni.isolation_level = pred_izolaci
    except Exception:
        spojeni.close()
        raise
    return spojeni


def _spust_ddl(spojeni: sqlite3.Connection, sql: str) -> None:
    casti = []
    for radek in sql.splitlines():
        casti.append(radek)
        prikaz = "\n".join(casti)
        if sqlite3.complete_statement(prikaz) and prikaz.strip():
            spojeni.execute(prikaz)
            casti.clear()


# migrace staršího schématu (nové tabulky založí SCHEMA, tady jen idempotentní ALTER)
def _preved(spojeni: sqlite3.Connection) -> None:
    sloupce = {radek[1] for radek in spojeni.execute("PRAGMA table_info(station)")}
    if sloupce and "provider" not in sloupce:
        spojeni.execute("ALTER TABLE station ADD COLUMN provider TEXT NOT NULL DEFAULT 'CHMU' "
                        "CHECK (provider IN ('CHMU', 'IMGW'))")
    # ve verzi 2 a 3 tabulka station_imgw není a SCHEMA ji vytvoří i se sloupcem basin
    sloupce = {radek[1] for radek in spojeni.execute("PRAGMA table_info(station_imgw)")}
    if sloupce and "basin" not in sloupce:
        # povodí doplní nejbližší kolo stahování IMGW podle seznamu stanic
        spojeni.execute("ALTER TABLE station_imgw ADD COLUMN basin TEXT")


def pocet_radku(spojeni: sqlite3.Connection, tabulka: str = "observation") -> int:
    # název tabulky nejde dát jako parametr, kontrola přes TABULKY
    if tabulka not in TABULKY:
        raise ValueError(f"neznámá tabulka: {tabulka}")
    return spojeni.execute(f"SELECT COUNT(*) FROM {tabulka}").fetchone()[0]


def pocty(spojeni: sqlite3.Connection) -> dict:
    return {tabulka: pocet_radku(spojeni, tabulka) for tabulka in TABULKY}


# přírůstky tabulek pro log stahování přes dočasné triggery (COUNT(*) by na velké DB trval minuty)
def sleduj_zmeny(spojeni: sqlite3.Connection) -> None:
    spojeni.execute("CREATE TEMP TABLE zmena (tabulka TEXT NOT NULL PRIMARY KEY, radku INTEGER NOT NULL) WITHOUT ROWID")
    with spojeni:
        spojeni.executemany("INSERT INTO temp.zmena VALUES (?, 0)", [(tabulka,) for tabulka in TABULKY])
    for tabulka in TABULKY:
        # přepsání hodnoty přes ON CONFLICT DO UPDATE trigger AFTER INSERT nespustí
        for udalost, krok in (("INSERT", "+ 1"), ("DELETE", "- 1")):
            spojeni.execute(f"CREATE TEMP TRIGGER zmena_{tabulka}_{udalost.lower()} AFTER {udalost} ON main.{tabulka} "
                            f"BEGIN UPDATE zmena SET radku = radku {krok} WHERE tabulka = '{tabulka}'; END")


# o kolik řádků tabulky přibyly od sleduj_zmeny, jen ty změněné
def zmeny(spojeni: sqlite3.Connection) -> dict:
    return dict(spojeni.execute("SELECT tabulka, radku FROM temp.zmena WHERE radku <> 0").fetchall())


def prehled_stanic(spojeni: sqlite3.Connection) -> tuple:
    # u IMGW je source_created čas stažení, ne datum katalogu
    pocet, nejnovejsi = spojeni.execute(
        "SELECT COUNT(*), MAX(CASE WHEN provider = 'CHMU' THEN source_created END) FROM station").fetchone()
    povodi = spojeni.execute("""
        SELECT chp_2, COUNT(*)
        FROM station
        WHERE chp_2 IS NOT NULL
        GROUP BY chp_2
        ORDER BY chp_2
    """).fetchall()
    return pocet, nejnovejsi, povodi


def prehled_imgw(spojeni: sqlite3.Connection) -> tuple:
    pocet, stazeno = spojeni.execute(
        "SELECT COUNT(*), MAX(source_created) FROM station WHERE provider = 'IMGW'").fetchone()
    povodi = spojeni.execute("""
        SELECT basin, COUNT(*)
        FROM station_imgw
        GROUP BY basin
        ORDER BY basin IS NULL, basin
    """).fetchall()
    return pocet, stazeno, povodi


# ledové jevy a charakteristiky z archivu IMGW: (stanic, dní, první den, poslední den), {druh: (stanic, hodnot, od, do)}
def prehled_jevu_a_obdobi(spojeni: sqlite3.Connection) -> tuple:
    jevy = spojeni.execute(
        "SELECT COUNT(DISTINCT station_id), COUNT(*), MIN(day), MAX(day) FROM phenomenon_imgw").fetchone()
    obdobi = {}
    for druh, podminka in (("měsíční", "period <= 12"), ("půlroční a roční", "period > 12")):
        obdobi[druh] = spojeni.execute(
            f"SELECT COUNT(DISTINCT station_id), COUNT(*), MIN(hydro_year), MAX(hydro_year) FROM period_imgw "
            f"WHERE {podminka}").fetchone()
    return jevy, obdobi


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
        stanic_imgw, stazeno_imgw, povodi_imgw = prehled_imgw(spojeni)
        mereni = prehled(spojeni)
        predpovedi = prehled_predpovedi(spojeni)
        hodiny = pocatky_podle_hodiny(spojeni)
        delky = delky_behu(spojeni)
        typy, krivky = prehled_charakteristik(spojeni)
        jevy, obdobi_imgw = prehled_jevu_a_obdobi(spojeni)
        kontrola_vystrah = spojeni.execute("SELECT max(checked_ts) FROM source_check").fetchone()[0]
    finally:
        spojeni.close()

    print(cesta)
    print(f"číselník ukazatelů (tabulka indicator), ukazatelů: {pocet['indicator']}")
    if stanic == 0:
        print("stanice (tabulka station), stanic: 0 (načtěte katalog stanic)")
    else:
        print(f"stanice (tabulka station), stanic: {stanic}, nejnovější katalog: "
              f"{nejnovejsi or 'zatím žádný (načtěte katalog stanic)'}")
    if stanic_imgw:
        print(f"  z toho polských stanic IMGW: {stanic_imgw}, poslední stažení: {stazeno_imgw} "
              f"(údaje v tabulce station_imgw: {pocet['station_imgw']})")
        rozpis = ", ".join(f"{kod or 'bez povodí'}: {n}" for kod, n in povodi_imgw)
        print(f"  dílčí povodí polských stanic: {rozpis}")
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
    stanic_jevu, dni_jevu, prvni_den, posledni_den = jevy
    print(f"ledové jevy a zarůstání IMGW (tabulka phenomenon_imgw), stanic: {stanic_jevu}, dní: {dni_jevu}"
          + (f", od {prvni_den} do {posledni_den}" if prvni_den else ""))
    print(f"charakteristiky IMGW (tabulka period_imgw), řádků: {pocet['period_imgw']}")
    for druh, (stanic_druhu, n, od, do) in obdobi_imgw.items():
        if n:
            print(f"  {druh}: stanic: {stanic_druhu}, hodnot: {n}, hydrologické roky {od} až {do}")
    print(f"výstrahy IMGW pro povodí Odry (tabulka warning_imgw): {pocet['warning_imgw']}"
          + (f", poslední kontrola: {kontrola_vystrah}" if kontrola_vystrah else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())