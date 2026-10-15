"""
db.py -- připojení k databázi a stavba tabulek.

Databáze je jeden soubor (SQLite). Tenhle modul umí tři věci: otevřít
ho (když neexistuje, vznikne), postarat se, aby v něm byly tabulky,
které program potřebuje, a vypsat přehled obsahu. Zápis dat dělá
load.py, čtení bude dělat API.

Tabulky:

  indicator      číselník ukazatelů ČHMÚ: kód, název a jednotka (z meta2)
  station        stanice: číslo, jméno, tok, souřadnice, podle čeho se
                 vyhlašují SPA a zda má předpověď (z katalogu meta1);
                 plocha povodí a povodí IV. řádu (z historických metadat);
                 povodí II. řádu (z našeho vymezení povodí)
  station_limit  limity stanice: sucho, 1. až 3. SPA a úroveň padesátiletého
                 průtoku, zvlášť pro vodní stav (H) a pro průtok (Q)
  observation    měření. Hodnotu určuje stanice, ukazatel a čas.
  forecast       předpovědi ČHMÚ. Hodnotu určuje stanice, ukazatel,
                 POČÁTEK PŘEDPOVĚDI a čas, pro který hodnota platí.

Jak spolu tabulky souvisí: měření, předpovědi a limity patří ke
stanici, měření a předpovědi navíc k ukazateli z číselníku. Tyhle
odkazy (cizí klíče, FOREIGN KEY) databáze hlídá: nedovolí uložit
hodnotu stanice, kterou nezná, ani ukazatele, který v číselníku není.
Proto se do prázdné databáze musí nejdřív načíst číselník a katalog
stanic a teprve potom data.

Proč mají předpovědi vlastní tabulku a o jeden údaj v klíči víc:
předpověď se vydává každý den znovu a běhy se překrývají, takže pro
tutéž hodinu existuje několik různých předpovězených hodnot. Bez
počátku v klíči by se navzájem přepisovaly. Vlastní tabulka navíc
zaručuje, že se předpověď nikdy nepřimíchá mezi naměřené hodnoty.

Databázi jde kdykoli smazat a naplnit znovu ze stažených souborů.

Spuštění pro kontrolu (ze složky projektu):
  python -m backend.db
Vypíše, co v databázi je: ukazatele, stanice, limity a řady hodnot.
"""

import os        # práce s cestami a složkami
import sqlite3   # databáze SQLite, součást Pythonu (nic se neinstaluje)
import sys

# Kde databáze leží. Později se cesta přestěhuje do souboru s nastavením.
VYCHOZI_DATABAZE = os.path.join("data", "hydro.sqlite")

# Číslo stavby tabulek. Zvyšuje se pokaždé, když se tabulky změní.
# Databáze si ho pamatuje, takže program pozná soubor ze starší verze.
#   0 = úplně první verze: jen observation, i se sloupcem issued_at
#       (číslo se tehdy ještě nezapisovalo, proto nula)
#   1 = observation a forecast
#   2 = navíc indicator, station a station_limit; cizí klíče
VERZE_STAVBY = 2

# Jména tabulek, na která se smí program ptát, a jejich popis pro výpisy.
TABULKY = {
    "indicator": "číselník ukazatelů",
    "station": "stanice",
    "station_limit": "limity",
    "observation": "měření",
    "forecast": "předpovědi",
}

# Popis tabulek v jazyce SQL.
#   - PRIMARY KEY je sloupec nebo skupina sloupců, která určuje jeden
#     řádek. Dva řádky se stejným klíčem databáze nedovolí, takže tutéž
#     hodnotu nejde uložit dvakrát.
#   - NOT NULL u klíče stanice a ukazatele je nutné napsat výslovně: SQLite
#     by jinak v takovém klíči kvůli staré chybě povolilo prázdnou hodnotu.
#   - REFERENCES je cizí klíč: hodnota sloupce musí existovat v jiné tabulce.
#   - Prázdná hodnota (NULL) znamená „údaj chybí“, nula to není.
#   - source_created: kdy ČHMÚ vytvořilo soubor, ze kterého řádek pochází
#     (datumVytvoreni). Podle něj zápis pozná, které údaje jsou novější.
#   - IF NOT EXISTS: když tabulka už existuje, příkaz neudělá nic.
#   - WITHOUT ROWID: řádky leží seřazené podle klíče a databáze si k nim
#     nepřidává vlastní skryté číslo řádku.
#   - origin_ts je počátek předpovědi: čas její první hodnoty. Všechny
#     hodnoty jednoho běhu předpovědi ho mají stejný.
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
    """
    Soubor databáze má jinou stavbu tabulek, než jakou čeká tato verze
    programu. Řešení je soubor smazat a naplnit databázi znovu.
    """


def pripoj(cesta: str = VYCHOZI_DATABAZE) -> sqlite3.Connection:
    """
    Otevře databázi a vrátí spojení na ni. Tabulky založí, pokud chybí.

    Dá se volat opakovaně: existující databázi jen otevře a data v ní
    nechá být. Když soubor pochází ze starší verze programu (jiná stavba
    tabulek), skončí chybou StaraDatabaze a na soubor nesáhne.

    Zvláštní cesta ":memory:" vytvoří databázi jen v paměti, což se hodí
    v testech. Spojení je potřeba po práci zavřít metodou close().
    """
    slozka = os.path.dirname(cesta)            # "data/hydro.sqlite" -> "data"
    if slozka:                                 # u ":memory:" žádná složka není
        os.makedirs(slozka, exist_ok=True)     # když složka chybí, vytvoř ji

    # timeout: když do databáze právě zapisuje jiný program, počkat na něj až 30 s,
    # než to vzdát (bez něj by se čekalo jen 5 s)
    spojeni = sqlite3.connect(cesta, timeout=30)   # když soubor neexistuje, vznikne prázdný
    try:
        # SQLite cizí klíče kvůli zpětné kompatibilitě sama nehlídá.
        # Hlídání se zapíná pro každé spojení zvlášť, proto hned tady.
        spojeni.execute("PRAGMA foreign_keys = ON")

        # PRAGMA user_version je číslo, které si SQLite nese v souboru databáze.
        # U nové databáze je 0, my do něj ukládáme VERZE_STAVBY.
        verze = spojeni.execute("PRAGMA user_version").fetchone()[0]
        # sqlite_master je seznam všeho, co v databázi je; ptáme se, kolik je tam tabulek
        pocet_tabulek = spojeni.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'").fetchone()[0]

        if pocet_tabulek > 0 and verze != VERZE_STAVBY:
            raise StaraDatabaze(
                f"{cesta}: databáze má stavbu verze {verze}, program čeká verzi {VERZE_STAVBY}. "
                "Smaž ten soubor a naplň databázi znovu ze stažených souborů.")

        if cesta != ":memory:":
            # Režim WAL: čtení (přehled, notebook, později API) a zápis (stahování)
            # se navzájem neblokují. Bez něj by čtenář s rozečteným výsledkem
            # zastavil zápis. Databáze si režim pamatuje. Za běhu programu proto
            # vedle hydro.sqlite leží ještě hydro.sqlite-wal a hydro.sqlite-shm;
            # když se poslední spojení zavře, zmizí.
            spojeni.execute("PRAGMA journal_mode = WAL")
        spojeni.executescript(SCHEMA)                               # založí tabulky, které ještě nejsou
        if verze != VERZE_STAVBY:
            # Číslo stavby se zapisuje jen u nové databáze. Zbytečný zápis
            # při každém otevření by musel čekat na ostatní programy.
            spojeni.execute(f"PRAGMA user_version = {VERZE_STAVBY}")
    except Exception:
        spojeni.close()                        # při jakékoli chybě po sobě spojení zavřít
        raise                                  # a chybu poslat dál beze změny
    return spojeni


def pocet_radku(spojeni: sqlite3.Connection, tabulka: str = "observation") -> int:
    """
    Vrátí počet řádků v tabulce.

    Jméno tabulky nejde do SQL dosadit bezpečným způsobem jako hodnotu,
    musí se vložit do textu příkazu. Proto smí být jen jedno z TABULKY:
    do příkazu SQL se nikdy nevkládá text, který jsme si neověřili.
    """
    if tabulka not in TABULKY:
        raise ValueError(f"neznámá tabulka: {tabulka}")
    # fetchone vrátí jeden řádek výsledku jako n-tici, tady (počet,); [0] z ní vezme to číslo
    return spojeni.execute(f"SELECT COUNT(*) FROM {tabulka}").fetchone()[0]


def pocty(spojeni: sqlite3.Connection) -> dict:
    """Vrátí počty řádků všech tabulek: {"indicator": 21, "station": 545, …}."""
    return {tabulka: pocet_radku(spojeni, tabulka) for tabulka in TABULKY}


def prehled_stanic(spojeni: sqlite3.Connection) -> tuple:
    """
    Vrátí trojici: počet stanic, datum nejnovějšího katalogu a seznam
    dvojic (povodí II. řádu, počet stanic) pro stanice, které ho mají
    určené vymezením.
    """
    pocet, nejnovejsi = spojeni.execute(
        "SELECT COUNT(*), MAX(source_created) FROM station").fetchone()   # n-tice se rozbalí do dvou proměnných
    povodi = spojeni.execute("""
        SELECT chp_2, COUNT(*)
        FROM station
        WHERE chp_2 IS NOT NULL           -- jen stanice s určeným povodím
        GROUP BY chp_2
        ORDER BY chp_2
    """).fetchall()
    return pocet, nejnovejsi, povodi


def prehled(spojeni: sqlite3.Connection) -> list[tuple]:
    """
    Vrátí pro každou řadu měření šestici: stanice, ukazatel, počet
    hodnot, počet chybějících, první čas, poslední čas.

    Ukázka toho, proč databázi máme: souhrn si spočítá sama jedním
    dotazem, nemusíme procházet záznamy v Pythonu.
    """
    dotaz = """
        SELECT station_id, tscon_id,
               COUNT(*),                  -- počet řádků ve skupině
               COUNT(*) - COUNT(value),   -- COUNT(value) nepočítá NULL, rozdíl = chybějící
               MIN(ts), MAX(ts)           -- časy mají stejný tvar, proto je jde porovnávat jako text
        FROM observation
        GROUP BY station_id, tscon_id     -- jedna skupina = jedna řada jedné stanice
        ORDER BY station_id, tscon_id
    """
    return spojeni.execute(dotaz).fetchall()   # fetchall = všechny řádky výsledku jako seznam


def prehled_predpovedi(spojeni: sqlite3.Connection) -> list[tuple]:
    """
    Vrátí pro každou předpovědní řadu šestici: stanice, ukazatel, počet
    běhů předpovědi, počet hodnot, nejstarší počátek, nejnovější počátek.
    """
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
    """Vypíše obsah databáze: ukazatele, stanice, limity a řady hodnot. Slouží ke kontrole očima."""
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
        spojeni.close()                        # zavřít spojení i tehdy, když dotaz skončí chybou

    print(cesta)
    print(f"číselník ukazatelů (tabulka indicator), ukazatelů: {pocet['indicator']}")
    if stanic == 0:
        print("stanice (tabulka station), stanic: 0 (načti katalog stanic)")
    else:
        print(f"stanice (tabulka station), stanic: {stanic}, nejnovější katalog: {nejnovejsi}")
    if povodi:
        rozpis = ", ".join(f"{chp}: {n}" for chp, n in povodi)    # [("2-01", 12), …] -> "2-01: 12, …"
        print(f"  povodí II. řádu: {rozpis} (celkem {sum(n for _, n in povodi)})")
    else:
        print("  povodí II. řádu: zatím neurčeno (načti vymezení povodí)")
    print(f"limity (tabulka station_limit), řádků: {pocet['station_limit']}")
    print(f"měření (tabulka observation), řádků: {pocet['observation']}")
    for stanice, ukazatel, n, chybi, od, do in mereni:     # každá šestice se rozbalí do proměnných
        print(f"  {stanice} {ukazatel}: hodnot: {n}, chybějících: {chybi}, od {od} do {do}")
    print(f"předpovědi (tabulka forecast), řádků: {pocet['forecast']}")
    for stanice, ukazatel, behy, n, prvni, posledni in predpovedi:
        print(f"  {stanice} {ukazatel}: běhů: {behy}, hodnot: {n}, "
              f"počátky od {prvni} do {posledni}")
    return 0


# Spustí se jen při "python -m backend.db", ne při importu z jiného souboru.
if __name__ == "__main__":
    sys.exit(main())