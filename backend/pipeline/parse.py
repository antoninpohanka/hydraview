"""
  recent, now   {"objList": [ {"objID": ..., "tsList": [...]} ]}
                tsData = seznam objektů [{"dt": ..., "value": ...}, ...]
 
  historical    {"objID": ..., "tsList": [...]}
                tsData = {"type": "DataCollection",
                          "data": {"header": "DT,VAL",
                                   "values": [[čas, hodnota], ...]}}
 
Oba tvary dají stejné záznamy:
  {"station_id": "0-203-1-294000", "tscon_id": "QM", "unit": "M3_S",
   "ts": "2025-01-01T00:00:00Z", "value": 37.7581}
"""

import enum
import json
import sys
import math
import logging                # pro loggování = cokoliv kromě printů pro uživatele
from datetime import datetime # pro kontrolu, že čas je skutečně datum a čas

log = logging.getLogger(__name__)

DELKA_CASU = 20 # cas od chmu ma vzdy 20 znaku

class ChybaFormatu(ValueError):
    """Vlastní výjimka pro chyby formátu dat z CHMU"""
    

# verejne funkce

def precti_soubor(cesta: str) -> list[dict]:
    try:
        with open(cesta, encoding="utf-8-sig") as soubor:
            data = json.load(soubor)
    except(json.JSONDecodeError, UnicodeDecodeError) as chyba:
        raise ChybaFormatu(f"{cesta}: není platný JSON v kódování UTF-8 ({chyba})") from chyba
    return rozeber(data, zdroj=cesta)
    
def rozeber(data, zdroj: str = "vstup") -> list[dict]:
    zaznamy = []
    for poradi, stanice in enumerate(_najdi_stanice(data, zdroj), start=1): # enumerate cisluje stanice od 1
        station_id = _vezmi(stanice, "objID", f"{zdroj}, stanice č. {poradi}", str)
        kde_stanice = f"{zdroj}, stanice {station_id}"

        for rada in _vezmi(stanice, "tsList", kde_stanice, list):
            tscon_id = _vezmi(rada, "tsConID", kde_stanice, str)
            kde = f"{kde_stanice}, řada {tscon_id}"
            unit = _vezmi(rada, "unit", kde, str)

            dvojice = _precti_hodnoty(_vezmi(rada, "tsData", kde), kde)
            _zkontroluj_opakovane_casy(dvojice, kde)

            for cas, hodnota in dvojice: # kazda dvojice se rozbali do dvou promennych
                zaznamy.append({
                    "station_id" : station_id, # identifikator stanice (WIGOS)
                    "tscon_id" : tscon_id, # kod ukazatele z CHMU
                    "unit" : unit, # jednotka, jak ji pise CHMU (CM, M3_S, OC,...)
                    "ts" : cas, # cas beze zmeny (UTC?)
                    "value": hodnota # None = hodnota chybi
                })

    if not zaznamy:
        log.warning(f"{zdroj}: soubor neobsahuje žádné hodnoty")
    return zaznamy


def _najdi_stanice(data, zdroj: str) -> list:
    if not isinstance(data, dict):
        raise ChybaFormatu(f"{zdroj}: soubor má být objekt JSON, je to {type(data).__name__}")

    if "objList" in data: # recent a now
        return _vezmi(data, "objList", zdroj, list)
    if "objID" in data: # historical
        return [data]

    raise ChybaFormatu(f"{zdroj}: neznámý tvar souboru, klíče na nejvyšší úrovní: {list(data)}")

def _precti_hodnoty(ts_data, kde: str) -> list[tuple]:
    """
    z tsData jedné řady vezme zkontrolované dvojice (čas, hodnota).

    tady je jediné místo, kde se tvary liší v obsahu řady:
        recent, now: seznam objektů, každý má klíče "dt" a "value",
        historical: obal "DataCollection", názvy sloupců jednou v "header" ("DT, VAL") a pod nimi holé řádky.

    obě větve vrací totéž, takže zbytek parseru rozdíl nevidí
    """

    dvojice = []
 
    if isinstance(ts_data, list):                                   # tvar recent a now
        for cislo, bod in enumerate(ts_data, start=1):
            kde_bodu = f"{kde}, bod č. {cislo}"
            cas = _zkontroluj_cas(_vezmi(bod, "dt", kde_bodu), kde_bodu)
            hodnota = _zkontroluj_hodnotu(_vezmi(bod, "value", kde_bodu), kde_bodu)
            dvojice.append((cas, hodnota))
        return dvojice
 
    if isinstance(ts_data, dict):                                   # tvar historical
        typ = ts_data.get("type")              # .get vrátí None, když klíč chybí (místo chyby)
        if typ != "DataCollection":
            raise ChybaFormatu(f"{kde}: tsData má neznámý typ {typ}")
 
        sloupce, radky = _tabulka(_vezmi(ts_data, "data", kde, dict), kde)
        for nutny in ("DT", "VAL"):
            if nutny not in sloupce:
                raise ChybaFormatu(f"{kde}: v hlavičce {sloupce} chybí sloupec {nutny}")
        navic = [s for s in sloupce if s not in ("DT", "VAL")]     # sloupce, které parser nečte
        if navic:
            log.warning(f"{kde}: hlavička má navíc sloupce {navic}, parser je nečte")
 
        for cislo, radek in enumerate(radky, start=1):
            kde_radku = f"{kde}, řádek č. {cislo}"
            cas = _zkontroluj_cas(radek["DT"], kde_radku)
            hodnota = _zkontroluj_hodnotu(radek["VAL"], kde_radku)
            dvojice.append((cas, hodnota))
        return dvojice
 
    raise ChybaFormatu(f"{kde}: tsData má neznámý tvar ({type(ts_data).__name__})")
 
 
def _tabulka(obsah, kde: str) -> tuple[list[str], list[dict]]:
    """
    Převede obsah DataCollection (hlavička + holé řádky) na názvy sloupců
    a seznam slovníků, jeden slovník na řádek.
 
    Hodnoty v řádku nemají jména, ta jsou jen jednou v hlavičce. Řádek
    proto párujeme s hlavičkou podle jmen, ne podle pořadí (nález A2):
    kdyby ČHMÚ sloupce přehodilo nebo přidalo, čteme pořád správně.
    Stejný obal má i katalog stanic (meta1), takže se funkce bude hodit
    i pro něj.
    """
    hlavicka = _vezmi(obsah, "header", kde, str)
    radky = _vezmi(obsah, "values", kde, list)
 
    sloupce = [nazev.strip() for nazev in hlavicka.split(",")]   # "DT,VAL" -> ["DT", "VAL"]; strip ubere mezery
    if len(set(sloupce)) != len(sloupce):                        # set (množina) zahodí opakované názvy
        raise ChybaFormatu(f"{kde}: hlavička '{hlavicka}' má opakované názvy sloupců")
 
    slovniky = []
    for cislo, radek in enumerate(radky, start=1):
        # zip by u kratšího nebo delšího řádku potichu něco zahodil, proto délku hlídáme sami
        if not isinstance(radek, list) or len(radek) != len(sloupce):
            raise ChybaFormatu(f"{kde}, řádek č. {cislo}: nesedí na hlavičku {sloupce} (řádek: {radek})")
        slovniky.append(dict(zip(sloupce, radek)))   # ["2025-01-01…", 37.7] -> {"DT": "2025-01-01…", "VAL": 37.7}
    return sloupce, slovniky
 
 
def _vezmi(slovnik, klic: str, kde: str, typ=None):
    """
    Vrátí slovnik[klic], ale jen když je to opravdu slovník, klíč v něm je
    a hodnota má očekávaný typ (typ=None znamená „jakýkoli“).
 
    Bez téhle kontroly by Python skončil obecnou chybou (KeyError,
    TypeError), ze které by nebylo poznat, ve které stanici a řadě
    se problém stal.
    """
    if not isinstance(slovnik, dict):
        raise ChybaFormatu(f"{kde}: čekal jsem objekt s klíčem '{klic}', je to {type(slovnik).__name__}")
    if klic not in slovnik:
        raise ChybaFormatu(f"{kde}: chybí klíč '{klic}'")
    hodnota = slovnik[klic]
    if typ is not None and not isinstance(hodnota, typ):
        raise ChybaFormatu(f"{kde}: klíč '{klic}' má nečekaný typ {type(hodnota).__name__}")
    return hodnota
 
 
def _zkontroluj_cas(cas, kde: str) -> str:
    """
    Ověří, že čas má přesně tvar RRRR-MM-DDTHH:MM:SSZ a že takové datum
    a čas existují. Vrátí ho beze změny.
 
    Proč tak přísně: časy ukládáme jako text (nález A9). Text se řadí
    správně jen tehdy, když mají všechny časy stejný tvar. A kdyby ČHMÚ
    tvar změnilo (třeba +01:00 místo Z), vznikly by v databázi dva
    záznamy pro tentýž okamžik. Lepší je o změně vědět hned.
    """
    if not isinstance(cas, str):
        raise ChybaFormatu(f"{kde}: čas má být text, je to {type(cas).__name__}")
    # Správný čas má přesně 20 znaků a končí písmenem Z: 2026-09-29T00:10:00Z
    if len(cas) != DELKA_CASU or not cas.endswith("Z"):
        raise ChybaFormatu(f"{kde}: čas '{cas}' nemá tvar RRRR-MM-DDTHH:MM:SSZ")
    try:
        prevedeny = datetime.fromisoformat(cas[:-1])   # cas[:-1] = vše kromě Z; neexistující datum skončí chybou
    except ValueError as chyba:
        raise ChybaFormatu(f"{kde}: čas '{cas}' nemá tvar RRRR-MM-DDTHH:MM:SSZ nebo neexistuje") from chyba
    # fromisoformat je benevolentní (projde mu třeba mezera místo T),
    # proto datum převedeme zpátky na text. Musí vyjít přesně původní řetězec.
    if prevedeny.isoformat() + "Z" != cas:
        raise ChybaFormatu(f"{kde}: čas '{cas}' nemá tvar RRRR-MM-DDTHH:MM:SSZ")
    return cas                                # vracíme původní text, ne převedené datum
 
 
def _zkontroluj_hodnotu(hodnota, kde: str):
    """
    Vrátí hodnotu, pokud je to číslo nebo None. Cokoli jiného (text,
    true/false, nekonečno, NaN) ohlásí do logu a vrátí None.
 
    Proč ne chyba: jedna divná hodnota není důvod zahodit celý soubor.
    Uloží se jako chybějící a upozornění v logu ukáže, kde byla.
    """
    if hodnota is None:                       # null v JSON = hodnota chybí, to je v pořádku
        return None
    # bool je v Pythonu podtyp int (True == 1), proto ho vylučujeme zvlášť.
    # !r vypíše hodnotu i s uvozovkami, takže je vidět, že jde o text.
    if isinstance(hodnota, bool) or not isinstance(hodnota, (int, float)):
        log.warning(f"{kde}: hodnota {hodnota!r} není číslo, ukládám ji jako chybějící")
        return None
    # json.load propustí NaN, Infinity i 1e999 (to se změní v nekonečno).
    # Celá čísla jsou vždy konečná, proto kontrolujeme jen desetinná.
    if isinstance(hodnota, float) and not math.isfinite(hodnota):
        log.warning(f"{kde}: hodnota {hodnota} není konečné číslo, ukládám ji jako chybějící")
        return None
    return hodnota
 
 
def _zkontroluj_opakovane_casy(dvojice: list[tuple], kde: str) -> None:
    """
    Ohlásí do logu, když se v jedné řadě opakuje stejný čas.
 
    V databázi je čas součástí klíče, takže ze dvou hodnot se stejným
    časem by zůstala jen jedna. Data neměníme, jen na to upozorníme.
    """
    videne = set()            # množina: rychle odpoví, jestli jsme čas už viděli
    opakovane = []
    for cas, _ in dvojice:    # "_" = hodnotu tady nepotřebujeme
        if cas in videne:
            opakovane.append(cas)
        videne.add(cas)
    if opakovane:
        log.warning(f"{kde}: opakovaných časů v řadě: {len(opakovane)} (první: {opakovane[0]})")
 
 
# ---------------------------------------------------------------------------
# Spuštění z příkazové řádky (kontrola očima)
# ---------------------------------------------------------------------------
 
def vypis_prehled(zaznamy: list[dict]) -> None:
    """
    Vypíše pro každou řadu počet hodnot, časové rozpětí a počet chybějících.
 
    Nejmenší a největší čas jde najít obyčejným min() a max() nad textem
    jen proto, že _zkontroluj_cas zaručila stejný tvar všech časů.
    """
    rady = {}   # (stanice, ukazatel, jednotka) -> seznam záznamů té řady
    for z in zaznamy:
        klic = (z["station_id"], z["tscon_id"], z["unit"])
        if klic not in rady:
            rady[klic] = []                   # první záznam řady: založit prázdný seznam
        rady[klic].append(z)
 
    for (stanice, ukazatel, jednotka), zaznamy_rady in rady.items():   # klíč se rozbalí do tří proměnných
        casy = [z["ts"] for z in zaznamy_rady]                          # jen časy této řady
        chybi = [z for z in zaznamy_rady if z["value"] is None]         # záznamy bez hodnoty
        print(f"  {stanice} {ukazatel} [{jednotka}]: hodnot: {len(casy)}, chybějících: {len(chybi)}, "
              f"od {min(casy)} do {max(casy)}")
    print(f"  celkem záznamů: {len(zaznamy)}")
 
 
def main(argumenty: list[str]) -> int:
    """
    Přečte zadané soubory a ke každému vypíše přehled.
 
    Chybu v jednom souboru vypíše a pokračuje dalším. Tak se má chovat
    i budoucí run.py: jeden vadný soubor nesmí zastavit zpracování
    ostatních stanic. Vrací návratový kód programu:
    0 = vše v pořádku, 1 = některý soubor se nepodařilo přečíst,
    2 = nebyl zadán žádný soubor.
    """
    if not argumenty:
        print("Použití: python backend/pipeline/parse.py <soubor.json> [další soubory]")
        return 2
 
    nepodarilo = 0
    for cesta in argumenty:
        print(cesta)
        try:
            zaznamy = precti_soubor(cesta)
        except OSError as chyba:              # soubor neexistuje, je to složka, chybí práva …
            print(f"  CHYBA: soubor nejde otevřít ({chyba})")
            nepodarilo += 1
            continue                          # pokračuj dalším souborem
        except ChybaFormatu as chyba:
            print(f"  CHYBA: {chyba}")
            nepodarilo += 1
            continue
        vypis_prehled(zaznamy)
 
    return 1 if nepodarilo else 0
 
 
# Tahle část se spustí jen při spuštění souboru z příkazové řádky.
# Když parse.py naimportuje jiný soubor (run.py, testy), nespustí se.
if __name__ == "__main__":
    # Upozornění z parseru (log.warning) se vypíšou do terminálu.
    logging.basicConfig(level=logging.WARNING, format="  UPOZORNĚNÍ: %(message)s")
    sys.exit(main(sys.argv[1:]))   # sys.argv[1:] = všechno, co je za názvem skriptu
