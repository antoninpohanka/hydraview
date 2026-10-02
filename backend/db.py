"""
db.py -- připojení k databázi a vytvoření tabulek.

Databáze je jeden soubor (SQLite). Tenhle modul umí dvě věci: otevřít
ho (když neexistuje, vznikne) a postarat se, aby v něm byly tabulky,
které program potřebuje. Zápis dat dělá load.py, čtení bude dělat API.

Zatím je tu jediná tabulka, observation: jeden řádek = jedna hodnota.
Tabulky stanic a ukazatelů přibudou v dalších krocích. Databázi jde
kdykoli smazat a naplnit znovu ze souborů v data/raw, proto se
nebojíme tabulku později změnit.

Spuštění pro kontrolu (ze složky projektu):
  python -m backend.db
Vypíše, kolik řádků v databázi je a jaké řady obsahuje.
"""

import os        # práce s cestami a složkami
import sqlite3   # databáze SQLite, součást Pythonu (nic se neinstaluje)
import sys

# Kde databáze leží. Později se cesta přestěhuje do souboru s nastavením.
VYCHOZI_DATABAZE = os.path.join("data", "hydro.sqlite")

# Popis tabulky v jazyce SQL.
#   - Sloupce se jmenují stejně jako klíče záznamů z parseru.
#   - PRIMARY KEY je čtveřice, která určuje jednu hodnotu. Dva řádky se
#     stejnou čtveřicí databáze nedovolí, takže totéž měření nejde
#     uložit dvakrát.
#   - issued_at je čas vydání předpovědi. U měření je to prázdný text.
#   - value smí být NULL: hodnota chybí (nula to není).
#   - IF NOT EXISTS: když tabulka už existuje, příkaz neudělá nic.
#   - WITHOUT ROWID: řádky leží seřazené podle klíče a databáze si
#     k nim nepřidává vlastní skryté číslo řádku.
SCHEMA = """
CREATE TABLE IF NOT EXISTS observation (
    station_id  TEXT NOT NULL,
    tscon_id    TEXT NOT NULL,
    issued_at   TEXT NOT NULL DEFAULT '',
    ts          TEXT NOT NULL,
    value       REAL,
    PRIMARY KEY (station_id, tscon_id, issued_at, ts)
) WITHOUT ROWID;
"""


def pripoj(cesta: str = VYCHOZI_DATABAZE) -> sqlite3.Connection:
    """
    Otevře databázi a vrátí spojení na ni. Tabulky založí, pokud chybí.

    Dá se volat opakovaně: existující databázi jen otevře a data v ní
    nechá být. Zvláštní cesta ":memory:" vytvoří databázi jen v paměti,
    což se hodí v testech (po skončení testu po ní nic nezůstane).
    Spojení je potřeba po práci zavřít metodou close().
    """
    slozka = os.path.dirname(cesta)            # "data/hydro.sqlite" -> "data"
    if slozka:                                 # u ":memory:" žádná složka není
        os.makedirs(slozka, exist_ok=True)     # když složka chybí, vytvoř ji
    spojeni = sqlite3.connect(cesta)           # když soubor neexistuje, vznikne prázdný
    spojeni.executescript(SCHEMA)              # založí tabulky, které ještě nejsou
    return spojeni


def prehled(spojeni: sqlite3.Connection) -> list[tuple]:
    """
    Vrátí pro každou řadu v databázi šestici: stanice, ukazatel,
    počet hodnot, počet chybějících, první čas, poslední čas.

    Tohle je první ukázka toho, proč databázi máme: souhrn si spočítá
    sama jedním dotazem, nemusíme procházet záznamy v Pythonu.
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


def pocet_radku(spojeni: sqlite3.Connection) -> int:
    """Vrátí počet řádků v tabulce observation."""
    # fetchone vrátí jeden řádek výsledku jako n-tici, tady (počet,); [0] z ní vezme to číslo
    return spojeni.execute("SELECT COUNT(*) FROM observation").fetchone()[0]


def main(cesta: str = VYCHOZI_DATABAZE) -> int:
    """Vypíše obsah databáze po řadách. Slouží ke kontrole očima."""
    spojeni = pripoj(cesta)
    try:
        radky = prehled(spojeni)
        celkem = pocet_radku(spojeni)
    finally:
        spojeni.close()                        # zavřít spojení i tehdy, když dotaz skončí chybou

    print(f"{cesta}: řádků v tabulce observation: {celkem}")
    for stanice, ukazatel, pocet, chybi, od, do in radky:   # každá šestice se rozbalí do proměnných
        print(f"  {stanice} {ukazatel}: hodnot: {pocet}, chybějících: {chybi}, od {od} do {do}")
    return 0


# Spustí se jen při "python -m backend.db", ne při importu z jiného souboru.
if __name__ == "__main__":
    sys.exit(main())
