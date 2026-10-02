"""
load.py -- zápis záznamů z parseru do databáze.

Místo v programu:  stažení souboru -> parser -> ZÁPIS -> databáze

Dostane seznam záznamů, jak ho vrací parse.py, a uloží je do tabulky
observation. Soubory nečte sám (to dělá parser) a tabulky nezakládá
(to dělá db.py).

Zápis je "upsert" (insert + update): když řádek s daným klíčem
v databázi není, vloží se; když už tam je, přepíše se jeho hodnota.
Stejný soubor proto jde zapsat opakovaně a nic se nezdvojí. A když
ČHMÚ hodnotu dodatečně opraví, nová verze souboru tu starou přepíše
(nález A10).

Co se zatím NEUKLÁDÁ: předpovědi (řady, jejichž kód končí na _F).
Potřebují v klíči čas vydání, který v souboru není. Dokud není
rozhodnuto, čím ho nahradit, přeskakují se a program vypíše, kolik
jich bylo. Jednotku (unit) tabulka observation nemá, kontrola jednotek
přijde s číselníkem ukazatelů.

Spuštění (ze složky projektu), jeden nebo víc souborů:
  python -m backend.pipeline.load data/raw/<soubor>.json [další soubory]
Spouští se s "-m", protože modul importuje jiné části projektu.
"""

import logging
import sqlite3
import sys

from backend import db               # připojení k databázi
from backend.pipeline import parse   # čtení souborů ČHMÚ

PRIPONA_PREDPOVEDI = "_F"   # kódy H_F a Q_F jsou modelové předpovědi (číselník ČHMÚ, nález B7)

# Příkaz SQL pro jeden záznam.
#   - :station_id, :tscon_id, :ts, :value jsou místa, kam databáze dosadí
#     hodnoty ze záznamu podle jmen jeho klíčů. Hodnoty se do příkazu
#     nikdy nelepí jako text.
#   - issued_at je u měření prázdný text.
#   - ON CONFLICT ... DO UPDATE: když řádek se stejným klíčem už existuje,
#     místo chyby se přepíše jeho hodnota. "excluded" je řádek, který se
#     nepodařilo vložit, tedy ten nový.
SQL_ZAPIS = """
INSERT INTO observation (station_id, tscon_id, issued_at, ts, value)
VALUES (:station_id, :tscon_id, '', :ts, :value)
ON CONFLICT (station_id, tscon_id, issued_at, ts)
DO UPDATE SET value = excluded.value
"""


def zapis_zaznamy(spojeni: sqlite3.Connection, zaznamy: list[dict]) -> tuple[int, int]:
    """
    Zapíše měření do tabulky observation. Vrátí dvojici
    (počet zapsaných měření, počet přeskočených předpovědí).

    Celý seznam se zapíše v jedné transakci: buď projde všechno, nebo
    při chybě nic. V databázi tak nikdy nezůstane půlka souboru.
    """
    mereni = []
    preskoceno = 0
    for z in zaznamy:
        if z["tscon_id"].endswith(PRIPONA_PREDPOVEDI):   # předpověď: zatím neukládáme
            preskoceno += 1
        else:
            mereni.append(z)

    # "with spojeni" je transakce: na konci bloku se změny potvrdí (commit),
    # když uvnitř nastane chyba, vrátí se zpět (rollback).
    with spojeni:
        spojeni.executemany(SQL_ZAPIS, mereni)   # provede příkaz jednou pro každý záznam

    return len(mereni), preskoceno


def main(argumenty: list[str], cesta_databaze: str = db.VYCHOZI_DATABAZE) -> int:
    """
    Přečte zadané soubory parserem a zapíše je do databáze.

    Chybu v jednom souboru vypíše a pokračuje dalším, stejně jako
    parse.py. Na konci vypíše počet řádků v databázi před zápisem
    a po něm, aby bylo vidět, kolik jich opravdu přibylo.
    Návratový kód: 0 = vše v pořádku, 1 = něco se nepodařilo,
    2 = nebyl zadán žádný soubor.
    """
    if not argumenty:
        print("Použití: python -m backend.pipeline.load <soubor.json> [další soubory]")
        return 2

    try:
        spojeni = db.pripoj(cesta_databaze)
    except sqlite3.Error as chyba:                # např. do složky nejde zapisovat
        print(f"CHYBA: databázi {cesta_databaze} nejde otevřít ({chyba})")
        return 1

    nepodarilo = 0
    try:
        pred = db.pocet_radku(spojeni)
        for cesta in argumenty:
            print(cesta)
            try:
                zaznamy = parse.precti_soubor(cesta)
                zapsano, preskoceno = zapis_zaznamy(spojeni, zaznamy)
            except OSError as chyba:              # soubor neexistuje, je to složka, chybí práva …
                print(f"  CHYBA: soubor nejde otevřít ({chyba})")
                nepodarilo += 1
                continue                          # pokračuj dalším souborem
            except parse.ChybaFormatu as chyba:   # soubor nemá stavbu, kterou parser zná
                print(f"  CHYBA: {chyba}")
                nepodarilo += 1
                continue
            except (sqlite3.Error, OverflowError) as chyba:   # zápis selhal; transakce se vrátila zpět
                print(f"  CHYBA při zápisu do databáze: {chyba}")
                nepodarilo += 1
                continue
            print(f"  zapsáno měření: {zapsano}, přeskočeno předpovědí: {preskoceno}")
        po = db.pocet_radku(spojeni)
    finally:
        spojeni.close()                           # zavřít spojení, ať se stalo cokoli

    print(f"{cesta_databaze}: řádků před zápisem: {pred}, po zápisu: {po}")
    return 1 if nepodarilo else 0


# Spustí se jen při "python -m backend.pipeline.load", ne při importu.
if __name__ == "__main__":
    # Upozornění z parseru (log.warning) se vypíšou do terminálu.
    logging.basicConfig(level=logging.WARNING, format="  UPOZORNĚNÍ: %(message)s")
    sys.exit(main(sys.argv[1:]))   # sys.argv[1:] = všechno, co je za názvem modulu
