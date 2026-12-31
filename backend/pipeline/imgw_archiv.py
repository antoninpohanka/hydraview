# Archivní data IMGW z danepubliczne.imgw.pl po hydrologických letech (1. 11. předchozího roku až 31. 10.).
# Roční archiv (od 1951): denní data (HD, QD, TD), ledové jevy (phenomenon_imgw) a charakteristiky (period_imgw).
# Telemetrie (od 01/2008): desetiminutová provozní data (H, Q, TH). Spuštění: --imgw-denni / --imgw-telemetrie.

import csv
import io
import logging
import math
import os
import re
import time
import zipfile
import zlib
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import NamedTuple

from backend.pipeline import fetch, imgw, load, parse

log = logging.getLogger(__name__)

ADRESA_HYDRO = "https://danepubliczne.imgw.pl/data/dane_pomiarowo_obserwacyjne/dane_hydrologiczne/"
ADRESA_DENNI = ADRESA_HYDRO + "dobowe/"
ADRESA_MESICNI = ADRESA_HYDRO + "miesieczne/"
ADRESA_POLROCNI = ADRESA_HYDRO + "polroczne_i_roczne/"
ADRESA_TELEMETRIE = "https://danepubliczne.imgw.pl/datastore/getfiledown/Arch/Telemetria/Hydro/"
PASMO_VYPISU = "Europe/Warsaw"      # výpisy složek IMGW uvádějí místní čas
PRVNI_ROK_DENNI = 1951
PRVNI_MESIC_TELEMETRIE = (2008, 1)

DENNI = "denni"
MESICNI = "mesicni"
POLROCNI = "polrocni"
TELEMETRIE = "telemetrie"
UZ_STAZENO = "už staženo"
ROCNI_ARCHIV = "IMGW roční archiv"

# hodinové kolo jednou denně zkontroluje poslední rok na disku a od června hledá další rok
DOPLNOVAT_ROCNI = True
KONTROLA_ROCNIHO_PO = timedelta(hours=23)
DALSI_ROK_OD_MESICE = 6             # rok RRRR IMGW vydává koncem léta roku RRRR+1, hledá se od června
SOUBOR_KONTROLY = "posledni_kontrola_rocniho_archivu.txt"

# hodinové kolo samo doplní další vydaný měsíc telemetrie, pokud řada neskončila před víc než rokem
DOPLNOVAT_TELEMETRII = True
NAVAZAT_NEJVIC_PO = 12              # měsíců mezi posledním měsícem na disku a dneškem, jinak se řada sama neprodlužuje
TELEMETRIE_OD_DNE = 10              # měsíc IMGW vydává asi 12. až 15. dne měsíce následujícího
API_ZNOVU_PO = 10 * 60              # s, během dlouhého stahování archivu mezitím stahujeme aktuální API

# kód veličiny -> (ukazatel, jednotka), B00014A se ignoruje, B00101A je před B00100S kvůli přepisu automatickou
KODY_TELEMETRIE = {
    "B00020S": ("H", "CM"),
    "B00050S": ("Q", "M3_S"),
    "B00101A": ("TH", "0C"),
    "B00100S": ("TH", "0C"),
}
UKAZATELE_TELEMETRIE = {"H": "CM", "Q": "M3_S", "TH": "0C"}

# denní soubor: pole od konce řádku -> (ukazatel, jednotka, hodnota chybějícího údaje do 2023)
SLOUPCE_DENNI = ((-4, "HD", "CM", 9999.0), (-3, "QD", "M3_S", 99999.999), (-2, "TD", "0C", 99.9))
UKAZATELE_DENNI = {"HD": "CM", "QD": "M3_S", "TD": "0C"}

# měsíční soubor: pole od konce řádku -> (veličina, hodnota chybějícího údaje do 2023)
SLOUPCE_MESICNI = ((-4, "H", 9999.0), (-3, "Q", 99999.999), (-2, "T", 99.9))
VELICINY_OBDOBI = ("H", "Q", "T")
# hodnoty značící chybějící údaj v půlročních a ročních souborech (od 2024 prázdné pole)
CHYBI_POLROCNI = {"H": (9999.0, 99999.999), "Q": (99999.999,), "T": (99.9, 99999.999)}
OBDOBI_POLROCNI = ("13", "14", "15")     # zimní půlrok, letní půlrok, celý hydrologický rok
EXTREMY = ("1", "2", "3")                # minimum, průměr, maximum
PRUMER = 2
VZOR_ZARUSTANI = re.compile(r"[0-3]{3}", re.ASCII)

VZOR_CASU = re.compile(rb"(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2})", re.ASCII)
BOM = b"\xef\xbb\xbf"
NEJVIC_PRIKLADU = 3

SQL_MERENI = """
INSERT INTO observation (station_id, tscon_id, ts, value)
VALUES (?, ?, ?, ?)
ON CONFLICT (station_id, tscon_id, ts) DO UPDATE SET value = excluded.value
"""
# chybějící denní hodnota smaže dřívější (IMGW občas hodnotu dodatečně stáhne, např. průtoky z roku 1997)
SQL_SMAZ = "DELETE FROM observation WHERE station_id = ? AND tscon_id = ? AND ts = ?"
SQL_JEV = """
INSERT INTO phenomenon_imgw (station_id, day, ice_code, ice_share, ice_cm, overgrowth)
VALUES (?, ?, ?, ?, ?, ?)
ON CONFLICT (station_id, day) DO UPDATE SET
    ice_code = excluded.ice_code, ice_share = excluded.ice_share, ice_cm = excluded.ice_cm,
    overgrowth = excluded.overgrowth
"""
SQL_OBDOBI = """
INSERT INTO period_imgw (station_id, quantity, hydro_year, period, stat, value, occurred_from, occurred_to,
                         occurrences)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT (station_id, quantity, hydro_year, period, stat) DO UPDATE SET
    value = excluded.value, occurred_from = excluded.occurred_from, occurred_to = excluded.occurred_to,
    occurrences = excluded.occurrences
"""

# druh souboru ročního archivu -> co obsahuje (do hlášení)
NAZVY_SOUBORU = {
    "imgw_denni": "denní data",
    "imgw_jevy": "ledové jevy",
    "imgw_mesicni": "měsíční charakteristiky",
    "imgw_polrocni": "půlroční a roční charakteristiky",
}


class Sekce(NamedTuple):
    """Část ročního archivu IMGW: složka na serveru se složkami hydrologických let."""
    adresa: str
    slozka: str              # složka v raw/imgw/archiv
    nazev: str               # do hlášení
    hlavni: str              # druh souboru, který ve složce roku musí být
    ocekavane: tuple         # další soubory, které by tam měly být (RRRR = rok)


# sekce skládáme za běhu, aby testy mohly přepsat adresy
def sekce_archivu() -> tuple[Sekce, ...]:
    return (Sekce(ADRESA_DENNI, DENNI, "denní data a ledové jevy", "imgw_denni", ("zjaw_RRRR.zip",)),
            Sekce(ADRESA_MESICNI, MESICNI, "měsíční charakteristiky", "imgw_mesicni", ()),
            Sekce(ADRESA_POLROCNI, POLROCNI, "půlroční a roční charakteristiky", "imgw_polrocni",
                  ("polr_H_RRRR.zip", "polr_Q_RRRR.zip", "polr_T_RRRR.zip")))


# Hydrologické roky

def hydrologicky_rok(den: date) -> int:
    return den.year + 1 if den.month >= 11 else den.year


# 1. měsíc hydrologického roku = listopad předchozího roku, 12. = říjen
def kalendarni_mesic(rok: int, poradi: int) -> tuple[int, int]:
    mesic = (poradi + 9) % 12 + 1
    return (rok - 1 if mesic >= 11 else rok), mesic


def mesice_roku(rok: int) -> list[tuple[int, int]]:
    return [kalendarni_mesic(rok, poradi) for poradi in range(1, 13)]


def popis_roku(rok: int) -> str:
    return f"hydrologický rok {rok} (1. 11. {rok - 1} až 31. 10. {rok})"


# "2025" nebo "1991-2025" -> (od, do)
def roky(text: str) -> tuple[int, int]:
    shoda = re.fullmatch(r"\s*(\d{4})\s*(?:-\s*(\d{4})\s*)?", text or "", re.ASCII)
    if shoda is None:
        raise ValueError(f"{text!r} není hydrologický rok ani rozsah let (zadejte např. 2025 nebo 1991-2025)")
    od = int(shoda.group(1))
    do = int(shoda.group(2) or od)
    if od > do:
        raise ValueError(f"rozsah {text!r} začíná pozdějším rokem, než končí")
    return od, do


def _dalsi_mesic(mesic: tuple[int, int]) -> tuple[int, int]:
    rok, cislo = mesic
    return (rok + 1, 1) if cislo == 12 else (rok, cislo + 1)


def _zacatek(mesic: tuple[int, int]) -> str:
    return f"{mesic[0]:04d}-{mesic[1]:02d}-01T00:00:00Z"


# měsíc je vydaný zhruba od TELEMETRIE_OD_DNE. dne následujícího měsíce
def je_vydany(mesic: tuple[int, int], ted: datetime) -> bool:
    nasledujici = _dalsi_mesic(mesic)
    return ted.date() >= date(nasledujici[0], nasledujici[1], TELEMETRIE_OD_DNE)


def posledni_skonceny(ted: datetime) -> tuple[int, int]:
    return (ted.year - 1, 12) if ted.month == 1 else (ted.year, ted.month - 1)


# Soubory a cesty

def jmeno_telemetrie(rok: int, mesic: int) -> str:
    return f"Hydro_{rok:04d}-{mesic:02d}.zip"


def adresa_telemetrie(rok: int, mesic: int) -> str:
    return f"{ADRESA_TELEMETRIE}{rok:04d}/{jmeno_telemetrie(rok, mesic)}"


def cesta_telemetrie(s: dict, rok: int, mesic: int) -> str:
    return os.path.join(s["imgw_archiv"], TELEMETRIE, str(hydrologicky_rok(date(rok, mesic, 1))),
                        jmeno_telemetrie(rok, mesic))


def cesta_rocni(s: dict, slozka: str, rok: int, jmeno: str) -> str:
    return os.path.join(s["imgw_archiv"], slozka, str(rok), jmeno)


def cesta_denni(s: dict, rok: int, jmeno: str) -> str:
    return cesta_rocni(s, DENNI, rok, jmeno)


# hydrologický rok a pořadí měsíce (None za celý rok) ze jména denního souboru
def rok_denniho_souboru(jmeno: str) -> tuple[int, int | None] | None:
    shoda = parse.VZOR_DENNI_IMGW.fullmatch(jmeno)
    if shoda is None:
        return None
    poradi = int(shoda.group(2)) if shoda.group(2) else None
    if poradi is not None and not 1 <= poradi <= 12:
        return None
    return int(shoda.group(1)), poradi


# hydrologický rok ze jména souboru ročního archivu
def rok_rocniho_souboru(jmeno: str) -> int | None:
    for vzor in (parse.VZOR_JEVY_IMGW, parse.VZOR_MESICNI_IMGW, parse.VZOR_POLROCNI_IMGW):
        shoda = vzor.fullmatch(jmeno)
        if shoda is not None:
            return int(shoda.groups()[-1])
    rok_a_poradi = rok_denniho_souboru(jmeno)
    return None if rok_a_poradi is None else rok_a_poradi[0]


def mesic_telemetrie(jmeno: str) -> tuple[int, int] | None:
    shoda = parse.VZOR_TELEMETRIE_IMGW.fullmatch(jmeno)
    if shoda is None or not 1 <= int(shoda.group(2)) <= 12:
        return None
    return int(shoda.group(1)), int(shoda.group(2))


# období souboru jako (od, do) v UTC, do je vyloučené
def obdobi_souboru(jmeno: str) -> tuple[str, str]:
    mesic = mesic_telemetrie(jmeno)
    if mesic is not None:
        return _zacatek(mesic), _zacatek(_dalsi_mesic(mesic))
    rok_a_poradi = rok_denniho_souboru(jmeno)
    if rok_a_poradi is None:
        raise parse.ChybaFormatu(f"{jmeno}: jméno neodpovídá souboru z archivu IMGW (codz_RRRR.zip, "
                                 "codz_RRRR_MM.zip nebo Hydro_RRRR-MM.zip)")
    rok, poradi = rok_a_poradi
    if poradi is None:
        return _zacatek((rok - 1, 11)), _zacatek((rok, 11))
    mesic = kalendarni_mesic(rok, poradi)
    return _zacatek(mesic), _zacatek(_dalsi_mesic(mesic))


def mesice_na_disku(s: dict) -> set[tuple[int, int]]:
    mesice = set()
    for _, _, jmena in os.walk(os.path.join(s["imgw_archiv"], TELEMETRIE)):
        for jmeno in jmena:
            mesic = mesic_telemetrie(jmeno)
            if mesic is not None:
                mesice.add(mesic)
    return mesice


# Stanice

# rozdělí stanice ze seznamu na (v DB jako IMGW, zatím chybí), zakládá je až stahování z API
def stanice_v_databazi(spojeni, seznam) -> tuple[set[str], list[str]]:
    v_databazi = {radek[0] for radek in spojeni.execute("SELECT station_id FROM station WHERE provider = 'IMGW'")}
    zapsat = {cislo for cislo in seznam if parse.PREDPONA_IMGW + cislo in v_databazi}
    return zapsat, [cislo for cislo in seznam if cislo not in zapsat]


def chybi_ukazatele(spojeni, ukazatele: dict) -> list[str]:
    jednotky = dict(spojeni.execute("SELECT tscon_id, unit_id FROM indicator").fetchall())
    problemy = []
    for ukazatel, jednotka in ukazatele.items():
        if ukazatel not in jednotky:
            problemy.append(f"ukazatel {ukazatel} není v číselníku ukazatelů")
        elif jednotky[ukazatel] != jednotka:
            problemy.append(f"ukazatel {ukazatel} má v číselníku jednotku {jednotky[ukazatel]}, archiv IMGW {jednotka}")
    return problemy


# Čtení souborů

class Souhrn:
    """Počty z jednoho souboru archivu pro hlášení a varování."""

    def __init__(self, jmeno: str):
        self.jmeno = jmeno
        self.hodnot = Counter()          # zapisované hodnoty podle ukazatele
        self.chybejicich = 0             # denní hodnoty, které IMGW nemá (z databáze se smažou)
        self.stanice = set()
        self.cizich_radku = 0            # řádky stanic mimo seznam
        self.preskocene_kody = Counter()
        self.prazdnych = 0
        self.necitelne = []              # prvních pár nečitelných hodnot (kde, text)
        self.necitelnych = 0
        self.neplatne_dny = []
        self.neplatnych_dnu = 0
        self.mimo_obdobi = 0
        self.opakovanych = 0
        self.nesedi_mesic = []           # prvních pár řádků, kde kalendářní měsíc nesedí s měsícem hydrologického roku
        self.nesedicich = 0
        self.ruznych_extremu = 0         # opakovaný výskyt extrému s jinou hodnotou
        self.vadna_id = []               # ojedinělá poškozená čísla stanic uvnitř jinak platného souboru
        self.vadnych_id = 0

    def necitelna(self, kde: str, text) -> None:
        self.necitelnych += 1
        if len(self.necitelne) < NEJVIC_PRIKLADU:
            self.necitelne.append(f"{kde}: {text!r}")

    def neplatny_den(self, kde: str) -> None:
        self.neplatnych_dnu += 1
        if len(self.neplatne_dny) < NEJVIC_PRIKLADU:
            self.neplatne_dny.append(kde)

    def nesedi(self, kde: str) -> None:
        self.nesedicich += 1
        if len(self.nesedi_mesic) < NEJVIC_PRIKLADU:
            self.nesedi_mesic.append(kde)

    def vadne_id(self, kde: str, cislo: str) -> None:
        self.vadnych_id += 1
        if len(self.vadna_id) < NEJVIC_PRIKLADU:
            self.vadna_id.append(f"{kde}: {_citelne(cislo[:20])!r}")

    def varuj(self) -> None:
        if self.necitelnych:
            log.warning("%s: hodnot, které nejsou číslo, se přeskočilo: %d (%s)", self.jmeno, self.necitelnych,
                        "; ".join(self.necitelne))
        if self.neplatnych_dnu:
            log.warning("%s: řádků s neexistujícím dnem se přeskočilo: %d (%s)", self.jmeno, self.neplatnych_dnu,
                        "; ".join(self.neplatne_dny))
        if self.opakovanych:
            log.warning("%s: stanice a den jsou v souboru víckrát: %d, platí poslední řádek", self.jmeno,
                        self.opakovanych)
        if self.nesedicich:
            log.warning("%s: řádků, kde kalendářní měsíc nesedí s měsícem hydrologického roku, se přeskočilo: %d "
                        "(%s)", self.jmeno, self.nesedicich, "; ".join(self.nesedi_mesic))
        if self.ruznych_extremu:
            log.warning("%s: extrém je v souboru víckrát s různou hodnotou: %d, platí první řádek", self.jmeno,
                        self.ruznych_extremu)
        if self.vadnych_id:
            log.warning("%s: řádků s poškozeným číslem stanice se přeskočilo: %d (%s)", self.jmeno,
                        self.vadnych_id, "; ".join(self.vadna_id))
        if self.mimo_obdobi:
            log.info("%s: hodnot s časem mimo měsíc souboru: %d (zapíšou se také)", self.jmeno, self.mimo_obdobi)
        if self.preskocene_kody:
            log.debug("%s: nečtené veličiny: %s", self.jmeno, ", ".join(sorted(self.preskocene_kody)))


# měření z měsíčního souboru telemetrie jako (station_id, ukazatel, ts, hodnota) pro vybrané stanice
def mereni_telemetrie(cesta: str, stanice, souhrn: Souhrn, jmeno: str | None = None):
    jmeno = jmeno or os.path.basename(cesta)
    mesic = mesic_telemetrie(jmeno)
    if mesic is None:
        raise parse.ChybaFormatu(f"{jmeno}: jméno neodpovídá souboru telemetrie IMGW (Hydro_RRRR-MM.zip)")
    predpona_mesice = f"{mesic[0]:04d}-{mesic[1]:02d}"
    idcka = {cislo.encode("ascii"): parse.PREDPONA_IMGW + cislo for cislo in stanice}
    try:
        with zipfile.ZipFile(cesta) as archiv:
            for kod, info in _soubory_telemetrie(archiv, jmeno, souhrn):
                ukazatel = KODY_TELEMETRIE[kod][0]
                kod_b = kod.encode("ascii")
                casy = {}
                kde_souboru = f"{jmeno}, {info.filename}"
                muze_byt_hlavicka = True
                with archiv.open(info) as soubor:
                    platnych = 0
                    for cislo_radku, radek in enumerate(soubor, start=1):
                        # IMGW občas spojí části CSV a vloží UTF-8 BOM i doprostřed souboru
                        if radek.startswith(BOM):
                            radek = radek[len(BOM):]
                        cislo, _, zbytek = radek.partition(b";")
                        cislo = cislo.strip()
                        station_id = idcka.get(cislo)
                        if station_id is None:
                            if cislo:
                                if not cislo.isdigit():
                                    _kontroluj_cizi(cislo.decode("latin-1"), muze_byt_hlavicka,
                                                    f"{kde_souboru}, řádek č. {cislo_radku}", souhrn, platnych)
                                else:
                                    platnych += 1
                                souhrn.cizich_radku += 1
                                muze_byt_hlavicka = False
                            continue
                        platnych += 1
                        muze_byt_hlavicka = False
                        pole = zbytek.rstrip(b"\r\n").split(b";")
                        if len(pole) == 4 and not pole[3].strip():
                            pole.pop()   # starší soubory končí středníkem
                        if len(pole) != 3 or pole[0] != kod_b:
                            raise parse.ChybaFormatu(f"{kde_souboru}, řádek č. {cislo_radku}: řádek nemá tvar "
                                                     f"stanice;{kod};RRRR-MM-DD HH:MM;hodnota ({radek[:80]!r})")
                        ts = casy.get(pole[1])
                        if ts is None:
                            ts = casy[pole[1]] = _cas_telemetrie(pole[1], f"{kde_souboru}, řádek č. {cislo_radku}")
                        text = pole[2].strip()
                        if not text:
                            souhrn.prazdnych += 1
                            continue
                        try:
                            hodnota = float(text.replace(b",", b"."))
                        except ValueError:
                            hodnota = math.nan
                        if not math.isfinite(hodnota):
                            souhrn.necitelna(f"{cislo.decode('ascii')} {ts}", text.decode("ascii", "replace"))
                            continue
                        if not ts.startswith(predpona_mesice):
                            souhrn.mimo_obdobi += 1
                        souhrn.hodnot[ukazatel] += 1
                        souhrn.stanice.add(station_id)
                        yield station_id, ukazatel, ts, hodnota
    except (zipfile.BadZipFile, zlib.error, EOFError) as chyba:
        raise parse.ChybaFormatu(f"{jmeno}: soubor ZIP je poškozený nebo neúplný ({chyba})") from chyba


def _soubory_telemetrie(archiv: zipfile.ZipFile, jmeno: str, souhrn: Souhrn) -> list:
    soubory = []
    for info in archiv.infolist():
        if info.is_dir():
            continue
        kod = os.path.basename(info.filename).split("_", 1)[0].upper()
        if kod in KODY_TELEMETRIE:
            soubory.append((list(KODY_TELEMETRIE).index(kod), kod, info))
        else:
            souhrn.preskocene_kody[kod] += 1
    if not soubory:
        raise parse.ChybaFormatu(f"{jmeno}: v archivu není žádný soubor s vodním stavem, průtokem ani teplotou vody "
                                 f"({', '.join(info.filename for info in archiv.infolist()[:5]) or 'je prázdný'})")
    return [(kod, info) for _, kod, info in sorted(soubory, key=lambda trojice: trojice[0])]


def _cas_telemetrie(text: bytes, kde: str) -> str:
    shoda = VZOR_CASU.fullmatch(text.strip())
    if shoda is None:
        raise parse.ChybaFormatu(f"{kde}: čas {text!r} nemá tvar RRRR-MM-DD HH:MM")
    datum, hodina, minuta = (cast.decode("ascii") for cast in shoda.groups())
    try:
        date.fromisoformat(datum)
    except ValueError:
        raise parse.ChybaFormatu(f"{kde}: datum {datum} neexistuje") from None
    if int(hodina) > 23 or int(minuta) > 59:
        raise parse.ChybaFormatu(f"{kde}: čas {text!r} neexistuje")
    return f"{datum}T{hodina}:{minuta}:00Z"


# cizí stanice nečteme, ale ověřujeme číselné ID proti tiché změně sloupců (kromě hlavičky na 1. řádku;
# ojedinělé poškozené řádky uvnitř jinak platného rozsáhlého CSV přeskočíme s varováním)
MAX_VADNYCH_ID = 100
MIN_PLATNYCH_PRO_PRESKOK = 20


def _kontroluj_cizi(cislo: str, muze_byt_hlavicka: bool, kde: str, souhrn: Souhrn | None = None,
                    platnych: int = 0) -> None:
    if not muze_byt_hlavicka and not (cislo.isascii() and cislo.isdigit()):
        if (souhrn is not None and platnych >= MIN_PLATNYCH_PRO_PRESKOK
                and souhrn.vadnych_id < MAX_VADNYCH_ID
                and (souhrn.vadnych_id + 1) * 20 <= platnych):
            souhrn.vadne_id(kde, cislo)
            return
        raise parse.ChybaFormatu(f"{kde}: první pole {_citelne(cislo[:20])!r} není číslo stanice, formát souboru "
                                 "se nejspíš změnil")


# dekódování textu z latin-1 pro čitelná chybová hlášení
def _citelne(text: str) -> str:
    bajty = text.encode("latin-1", "replace")
    try:
        return bajty.decode("utf-8")
    except UnicodeDecodeError:
        return bajty.decode("cp1250", "replace")


BOM_LATIN1 = BOM.decode("latin-1")


# řádky vybraných stanic jako (kde, cislo, pole), čteme jen ASCII pole od konce kvůli různému kódování a čárkám
def _radky_stanic(text: str, jmeno: str, stanice, souhrn: Souhrn):
    oddelovac = _oddelovac(text)
    muze_byt_hlavicka = True
    platnych = 0
    radky = (radek.removeprefix(BOM_LATIN1) for radek in io.StringIO(text, newline=""))
    for cislo_radku, pole in enumerate(csv.reader(radky, delimiter=oddelovac), start=1):
        if len(pole) == 1 and oddelovac in pole[0]:
            pole = next(csv.reader([pole[0]], delimiter=oddelovac))   # celý řádek v uvozovkách (rok 2024)
        if not any(cast.strip() for cast in pole):
            continue
        kde = f"{jmeno}, řádek č. {cislo_radku}"
        cislo = pole[0].removeprefix(BOM_LATIN1).strip()
        if cislo not in stanice:
            _kontroluj_cizi(cislo, muze_byt_hlavicka, kde, souhrn, platnych)
            if cislo.isascii() and cislo.isdigit():
                platnych += 1
            souhrn.cizich_radku += 1
            muze_byt_hlavicka = False
            continue
        platnych += 1
        muze_byt_hlavicka = False
        yield kde, cislo, pole


def _aspon_poli(pole: list, pocet: int, kde: str) -> None:
    if len(pole) < pocet:
        raise parse.ChybaFormatu(f"{kde}: řádek má {len(pole)} polí místo {pocet} ({_citelne(','.join(pole)[:80])!r})")


# hydrologický rok a pořadí měsíce z polí -7 a -6, rok musí sedět se jménem souboru
def _rok_a_mesic(pole: list, rok: int, kde: str) -> int:
    rok_radku = _cele_cislo(pole[-7], kde, "hydrologický rok")
    poradi = _cele_cislo(pole[-6], kde, "měsíc hydrologického roku")
    if rok_radku != rok:
        raise parse.ChybaFormatu(f"{kde}: hydrologický rok {rok_radku} nesedí se jménem souboru ({rok})")
    if not 1 <= poradi <= 12:
        raise parse.ChybaFormatu(f"{kde}: měsíc hydrologického roku {poradi} neexistuje")
    return poradi


def _prazdne(text: str) -> bool:
    text = text.strip()
    return not text or text.upper() == "NULL"


# číselná hodnota pole, None při chybějícím údaji, nan při nečitelném zápisu
def _hodnota(text: str, chybi, souhrn: Souhrn, kde: str) -> float | None:
    if _prazdne(text):
        return None
    try:
        hodnota = float(text.strip())
    except ValueError:
        hodnota = math.nan
    if not math.isfinite(hodnota):
        souhrn.necitelna(kde, text.strip())
        return math.nan
    return None if hodnota in chybi else hodnota


# měření z denního souboru jako (station_id, ukazatel, ts, hodnota), None značí chybějící údaj
def mereni_denni(cesta: str, stanice, souhrn: Souhrn, jmeno: str | None = None):
    jmeno = jmeno or os.path.basename(cesta)
    rok_a_poradi = rok_denniho_souboru(jmeno)
    if rok_a_poradi is None:
        raise parse.ChybaFormatu(f"{jmeno}: jméno neodpovídá dennímu souboru IMGW (codz_RRRR.zip nebo codz_RRRR_MM.zip)")
    rok, poradi_souboru = rok_a_poradi
    videne = set()
    for kde, cislo, pole in _radky_stanic(_text_souboru(cesta, jmeno), jmeno, stanice, souhrn):
        _aspon_poli(pole, 10, kde)
        poradi = _rok_a_mesic(pole, rok, kde)
        den = _cele_cislo(pole[-5], kde, "den")
        kalendarni = _cele_cislo(pole[-1], kde, "kalendářní měsíc")
        if poradi_souboru is not None and poradi != poradi_souboru:
            raise parse.ChybaFormatu(f"{kde}: měsíc hydrologického roku {poradi} nesedí se jménem souboru")
        rok_kalendarni, mesic = kalendarni_mesic(rok, poradi)
        if kalendarni != mesic:
            raise parse.ChybaFormatu(f"{kde}: kalendářní měsíc {kalendarni} neodpovídá {poradi}. měsíci "
                                     f"hydrologického roku (má být {mesic}), sloupce se nejspíš změnily")
        try:
            datum = date(rok_kalendarni, mesic, den)
        except ValueError:
            souhrn.neplatny_den(f"stanice {cislo}, {den}. {mesic}. {rok_kalendarni}")
            continue
        station_id = parse.PREDPONA_IMGW + cislo
        if (station_id, datum) in videne:
            souhrn.opakovanych += 1
        videne.add((station_id, datum))
        ts = f"{datum.isoformat()}T00:00:00Z"
        souhrn.stanice.add(station_id)
        for index, ukazatel, _, chybi in SLOUPCE_DENNI:
            hodnota = _hodnota(pole[index], (chybi,), souhrn, f"stanice {cislo} {ukazatel} {datum}")
            if hodnota is not None and math.isnan(hodnota):
                continue
            if hodnota is None:
                souhrn.chybejicich += 1
            else:
                souhrn.hodnot[ukazatel] += 1
            yield station_id, ukazatel, ts, hodnota


# ledové jevy a zarůstání (zjaw), řádky bez obou se přeskočí (tloušťka 0/999 a zarůstání 000 = bez údaje)
def jevy(cesta: str, stanice, souhrn: Souhrn, jmeno: str | None = None):
    jmeno = jmeno or os.path.basename(cesta)
    rok = _rok_ze_jmena(jmeno, parse.VZOR_JEVY_IMGW, "ledovým jevům IMGW (zjaw_RRRR.zip)")
    videne = set()
    for kde, cislo, pole in _radky_stanic(_text_souboru(cesta, jmeno), jmeno, stanice, souhrn):
        _aspon_poli(pole, 10, kde)
        poradi = _rok_a_mesic(pole, rok, kde)
        den = _cele_cislo(pole[-5], kde, "den")
        rok_kalendarni, mesic = kalendarni_mesic(rok, poradi)
        try:
            datum = date(rok_kalendarni, mesic, den)
        except ValueError:
            souhrn.neplatny_den(f"stanice {cislo}, {den}. {mesic}. {rok_kalendarni}")
            continue
        kde_hodnoty = f"stanice {cislo} {datum}"
        tloustka = _hodnota(pole[-4], (0.0, 999.0), souhrn, f"{kde_hodnoty} tloušťka ledu")
        if tloustka is not None and (math.isnan(tloustka) or tloustka < 0):
            if not math.isnan(tloustka):
                souhrn.necitelna(f"{kde_hodnoty} tloušťka ledu", pole[-4].strip())
            tloustka = None
        kod = _maly_kod(pole[-3], range(1, 100), souhrn, f"{kde_hodnoty} kód ledového jevu")
        podil = _maly_kod(pole[-2], range(0, 11), souhrn, f"{kde_hodnoty} podíl ledového jevu") or None
        zarustani = pole[-1].strip()
        if _prazdne(zarustani):
            zarustani = None
        else:
            zarustani = zarustani.zfill(3) if zarustani.isascii() and zarustani.isdigit() else zarustani
            if not VZOR_ZARUSTANI.fullmatch(zarustani):
                souhrn.necitelna(f"{kde_hodnoty} kód zarůstání", zarustani)
                zarustani = None
            elif zarustani == "000":
                zarustani = None
        if kod is None and zarustani is None:
            souhrn.prazdnych += 1
            continue
        station_id = parse.PREDPONA_IMGW + cislo
        if (station_id, datum) in videne:
            souhrn.opakovanych += 1
        videne.add((station_id, datum))
        souhrn.stanice.add(station_id)
        if kod is not None:
            souhrn.hodnot["led"] += 1
        if zarustani is not None:
            souhrn.hodnot["zarůstání"] += 1
        yield station_id, datum.isoformat(), kod, podil, tloustka, zarustani


# malé celé číslo v rozsahu (kód jevu, podíl), None když je prázdné nebo nečitelné
def _maly_kod(text: str, rozsah: range, souhrn: Souhrn, kde: str) -> int | None:
    if _prazdne(text):
        return None
    text = text.strip()
    if text.isascii() and text.isdigit() and int(text) in rozsah:
        return int(text)
    souhrn.necitelna(kde, text)
    return None


def _rok_ze_jmena(jmeno: str, vzor: re.Pattern, popis: str) -> int:
    shoda = vzor.fullmatch(jmeno)
    if shoda is None:
        raise parse.ChybaFormatu(f"{jmeno}: jméno neodpovídá {popis}")
    return int(shoda.groups()[-1])


# měsíční charakteristiky (mies), řádky s nesedícím kalendářním měsícem se přeskakují
def mesicni(cesta: str, stanice, souhrn: Souhrn, jmeno: str | None = None):
    jmeno = jmeno or os.path.basename(cesta)
    rok = _rok_ze_jmena(jmeno, parse.VZOR_MESICNI_IMGW, "měsíčním charakteristikám IMGW (mies_RRRR.zip)")
    hodnoty = {}
    radku = 0
    for kde, cislo, pole in _radky_stanic(_text_souboru(cesta, jmeno), jmeno, stanice, souhrn):
        _aspon_poli(pole, 10, kde)
        radku += 1
        poradi = _rok_a_mesic(pole, rok, kde)
        extrem = _cele_cislo(pole[-5], kde, "ukazatel extrému")
        if str(extrem) not in EXTREMY:
            raise parse.ChybaFormatu(f"{kde}: ukazatel extrému {extrem} není 1, 2 ani 3, sloupce se nejspíš změnily")
        kalendarni = _cele_cislo(pole[-1], kde, "kalendářní měsíc")
        if kalendarni != kalendarni_mesic(rok, poradi)[1]:
            souhrn.nesedi(f"stanice {cislo}, {poradi}. měsíc hydrologického roku a kalendářní měsíc {kalendarni}")
            continue
        station_id = parse.PREDPONA_IMGW + cislo
        souhrn.stanice.add(station_id)
        for index, velicina, chybi in SLOUPCE_MESICNI:
            hodnota = _hodnota(pole[index], (chybi,), souhrn, f"stanice {cislo} {velicina} {rok}/{poradi}")
            if hodnota is None:
                souhrn.chybejicich += 1
            elif not math.isnan(hodnota):
                klic = (station_id, velicina, poradi, extrem)
                if klic in hodnoty:
                    souhrn.opakovanych += 1
                hodnoty[klic] = hodnota
    if souhrn.nesedicich * 2 > radku:
        raise parse.ChybaFormatu(f"{jmeno}: kalendářní měsíc nesedí s měsícem hydrologického roku u {souhrn.nesedicich} "
                                 f"řádků z {radku}, sloupce se nejspíš změnily")
    for (station_id, velicina, poradi, extrem), hodnota in hodnoty.items():
        souhrn.hodnot[velicina] += 1
        yield station_id, velicina, rok, poradi, extrem, hodnota, None, None, None


# půlroční a roční charakteristiky (polr), pole hledáme podle kódu veličiny kvůli proměnlivému počtu sloupců
def polrocni(cesta: str, stanice, souhrn: Souhrn, jmeno: str | None = None):
    jmeno = jmeno or os.path.basename(cesta)
    shoda = parse.VZOR_POLROCNI_IMGW.fullmatch(jmeno)
    if shoda is None:
        raise parse.ChybaFormatu(f"{jmeno}: jméno neodpovídá půlročním a ročním charakteristikám IMGW "
                                 "(polr_H_RRRR.zip, polr_Q_RRRR.zip nebo polr_T_RRRR.zip)")
    velicina, rok = shoda.group(1).upper(), int(shoda.group(2))
    extremy = {}
    for kde, cislo, pole in _radky_stanic(_text_souboru(cesta, jmeno), jmeno, stanice, souhrn):
        index = next((i for i in range(3, len(pole) - 2) if pole[i].strip().upper() == velicina
                      and pole[i - 1].strip() in OBDOBI_POLROCNI and pole[i + 1].strip() in EXTREMY), None)
        if index is None:
            raise parse.ChybaFormatu(f"{kde}: v řádku není veličina {velicina} s obdobím 13 až 15 a ukazatelem "
                                     f"extrému 1 až 3 ({_citelne(','.join(pole)[:100])!r}), formát se nejspíš změnil")
        rok_radku = _cele_cislo(pole[index - 2], kde, "hydrologický rok")
        if rok_radku != rok:
            raise parse.ChybaFormatu(f"{kde}: hydrologický rok {rok_radku} nesedí se jménem souboru ({rok})")
        obdobi, extrem = int(pole[index - 1]), int(pole[index + 1])
        hodnota = _hodnota(pole[index + 2], CHYBI_POLROCNI[velicina], souhrn,
                           f"stanice {cislo} {velicina} {rok}/{obdobi}")
        if hodnota is None:
            souhrn.chybejicich += 1
            continue
        if math.isnan(hodnota):
            continue
        station_id = parse.PREDPONA_IMGW + cislo
        souhrn.stanice.add(station_id)
        # průměr výskyt nemá
        od, do = (None, None) if extrem == PRUMER else _vyskyt(
            _bez_roku_navic(pole[index + 3:], rok), souhrn, f"stanice {cislo} {velicina} {rok}/{obdobi}")
        klic = (station_id, obdobi, extrem)
        drive = extremy.get(klic)
        if drive is None:
            extremy[klic] = [hodnota, od, do, 1]
            continue
        if drive[0] != hodnota:
            souhrn.ruznych_extremu += 1
            continue
        drive[1] = min(filter(None, (drive[1], od)), default=None)
        drive[2] = max(filter(None, (drive[2], do)), default=None)
        drive[3] += 1
    for (station_id, obdobi, extrem), (hodnota, od, do, vyskytu) in extremy.items():
        souhrn.hodnot[velicina] += 1
        if extrem == PRUMER:
            od = do = vyskytu = None
        yield station_id, velicina, rok, obdobi, extrem, hodnota, od, do, vyskytu


def _je_rok(text: str) -> bool:
    text = text.strip()
    return len(text) == 4 and text.isascii() and text.isdigit()


# soubory polr_H_1997 a polr_Q_1997 mají před výskytem sloupec s hydrologickým rokem navíc
def _bez_roku_navic(pole: list, rok: int) -> list:
    zbytek = pole[1:]
    if pole and pole[0].strip() == str(rok) and (not any(cast.strip() for cast in zbytek) or _je_rok(zbytek[0])):
        return zbytek
    return pole


# rozparsuje výskyt extrému (od, do) ze skupin polí za hodnotou
def _vyskyt(pole: list, souhrn: Souhrn, kde: str) -> tuple[str | None, str | None]:
    pole = [cast.strip() for cast in pole]
    roky_ = [i for i, cast in enumerate(pole) if _je_rok(cast)]
    if not roky_:
        if any(pole):
            souhrn.necitelna(f"{kde} výskyt extrému", ",".join(pole))
        return None, None
    if len(roky_) > 2:
        souhrn.necitelna(f"{kde} výskyt extrému", ",".join(pole))
        return None, None
    od = _cas_vyskytu(pole[roky_[0]:roky_[1] if len(roky_) == 2 else None], souhrn, kde)
    do = _cas_vyskytu(pole[roky_[1]:], souhrn, kde) if len(roky_) == 2 else od
    return od, do or od


def _cas_vyskytu(skupina: list, souhrn: Souhrn, kde: str) -> str | None:
    cisla = []
    for cast in skupina[:5]:
        if not cast:
            break
        if not (cast.isascii() and cast.isdigit()):
            souhrn.necitelna(f"{kde} výskyt extrému", ",".join(skupina))
            return None
        cisla.append(int(cast))
    if len(cisla) == 1:
        return f"{cisla[0]:04d}"
    if len(cisla) == 2 and 1 <= cisla[1] <= 12:
        return f"{cisla[0]:04d}-{cisla[1]:02d}"
    if len(cisla) < 3:
        souhrn.necitelna(f"{kde} výskyt extrému", ",".join(skupina))
        return None
    try:
        den = date(*cisla[:3])
    except ValueError:
        souhrn.necitelna(f"{kde} výskyt extrému", ",".join(skupina))
        return None
    hodina = cisla[3] if len(cisla) > 3 else None
    minuta = cisla[4] if len(cisla) > 4 else 0
    if hodina is None or not (0 <= hodina <= 23 and 0 <= minuta <= 59):
        return den.isoformat()
    return f"{den.isoformat()} {hodina:02d}:{minuta:02d}"


def _text_souboru(cesta: str, jmeno: str) -> str:
    try:
        with zipfile.ZipFile(cesta) as archiv:
            soubory = [info for info in archiv.infolist() if not info.is_dir()]
            if len(soubory) != 1:
                raise parse.ChybaFormatu(f"{jmeno}: archiv má obsahovat jeden soubor CSV, souborů v něm je "
                                         f"{len(soubory)}")
            data = archiv.read(soubory[0])
    except (zipfile.BadZipFile, zlib.error, EOFError) as chyba:
        raise parse.ChybaFormatu(f"{jmeno}: soubor ZIP je poškozený nebo neúplný ({chyba})") from chyba
    # latin-1 přečte každý bajt jako jeden znak, ASCII oddělovače a čísla tak zůstanou na místě
    return data.removeprefix(BOM).decode("latin-1")


def _oddelovac(text: str) -> str:
    for radek in text.splitlines():
        if radek.strip():
            return ";" if radek.count(";") >= 9 else ","
    return ","


def _cele_cislo(text: str, kde: str, nazev: str) -> int:
    text = text.strip()
    if not (text.isascii() and text.isdigit()):
        raise parse.ChybaFormatu(f"{kde}: {nazev} {text!r} není celé číslo")
    return int(text)


# Zápis do databáze

# zapíše soubor archivu podle druhu a období (cesta může být .part), vrací hlášení
def zapis_soubor(spojeni, cesta: str, stanice, jmeno: str | None = None) -> str:
    jmeno = jmeno or os.path.basename(cesta)
    druh = parse.druh_archivu_imgw(jmeno)
    if druh is None:
        raise parse.ChybaFormatu(f"{jmeno}: neznámý soubor archivu IMGW")
    if druh == "imgw_jevy":
        return _zapis_jevu(spojeni, cesta, stanice, jmeno)
    if druh in ("imgw_mesicni", "imgw_polrocni"):
        return _zapis_obdobi(spojeni, cesta, stanice, jmeno, druh)
    denni = druh == "imgw_denni"
    ukazatele = UKAZATELE_DENNI if denni else UKAZATELE_TELEMETRIE
    problemy = chybi_ukazatele(spojeni, ukazatele)
    if problemy:
        rada = (" Denní ukazatele jsou v historickém číselníku ČHMÚ, stahování ho stáhne samo, ručně ho načte "
                "python -m backend.pipeline.load data/metadata/historical/meta2.json") if denni else ""
        raise load.NesouladSDatabazi("soubor se nezapsal: " + "; ".join(problemy) + "." + rada)
    od, do = obdobi_souboru(jmeno)
    station_ids = sorted(parse.PREDPONA_IMGW + cislo for cislo in stanice)
    pred = _pocet(spojeni, station_ids, ukazatele, od, do)
    souhrn = Souhrn(jmeno)
    smazano = 0
    with spojeni:
        if denni:
            # při duplicitním (stanice, den) platí poslední řádek, takže zapsat a smazat se nesmí překrývat
            posledni = {}
            for station_id, ukazatel, ts, hodnota in mereni_denni(cesta, stanice, souhrn, jmeno):
                posledni[(station_id, ukazatel, ts)] = hodnota
            zapsat = [(*klic, hodnota) for klic, hodnota in posledni.items() if hodnota is not None]
            smazat = [klic for klic, hodnota in posledni.items() if hodnota is None]
            spojeni.executemany(SQL_MERENI, zapsat)
            smazano = spojeni.executemany(SQL_SMAZ, smazat).rowcount if smazat else 0
        else:
            spojeni.executemany(SQL_MERENI, mereni_telemetrie(cesta, stanice, souhrn, jmeno))
    po = _pocet(spojeni, station_ids, ukazatele, od, do)
    souhrn.varuj()
    rozpis = ", ".join(f"{ukazatel} {souhrn.hodnot[ukazatel]}" for ukazatel in ukazatele if souhrn.hodnot[ukazatel])
    hlaseni = (f"stanic ze seznamu: {len(souhrn.stanice)}, hodnot: {rozpis or 'žádné'} "
               f"(nových: {max(po - pred + smazano, 0)})")
    if smazano:
        hlaseni += f", hodnot, které IMGW už neuvádí, smazáno: {smazano}"
    return hlaseni


# ledové jevy za hydrologický rok kompletně nahradí předchozí data vybraných stanic
def _zapis_jevu(spojeni, cesta: str, stanice, jmeno: str) -> str:
    rok = _rok_ze_jmena(jmeno, parse.VZOR_JEVY_IMGW, "ledovým jevům IMGW (zjaw_RRRR.zip)")
    souhrn = Souhrn(jmeno)
    radky = list(jevy(cesta, stanice, souhrn, jmeno))
    podminka = ("day >= ? AND day < ?", (f"{rok - 1}-11-01", f"{rok}-11-01"))
    pred, po = _nahrad(spojeni, "phenomenon_imgw", stanice, podminka, SQL_JEV, radky)
    souhrn.varuj()
    return (f"stanic ze seznamu: {len(souhrn.stanice)}, dní s ledovými jevy: {souhrn.hodnot['led']}, "
            f"se zarůstáním koryta: {souhrn.hodnot['zarůstání']}{_zmena(pred, po, 'dní')}")


# měsíční či půlroční charakteristiky kompletně nahradí předchozí data vybraných stanic
def _zapis_obdobi(spojeni, cesta: str, stanice, jmeno: str, druh: str) -> str:
    souhrn = Souhrn(jmeno)
    if druh == "imgw_mesicni":
        radky = list(mesicni(cesta, stanice, souhrn, jmeno))
        rok = _rok_ze_jmena(jmeno, parse.VZOR_MESICNI_IMGW, "měsíčním charakteristikám IMGW")
        podminka = ("hydro_year = ? AND period <= 12", (rok,))
    else:
        radky = list(polrocni(cesta, stanice, souhrn, jmeno))
        shoda = parse.VZOR_POLROCNI_IMGW.fullmatch(jmeno)
        podminka = ("quantity = ? AND hydro_year = ? AND period >= 13", (shoda.group(1).upper(), int(shoda.group(2))))
    pred, po = _nahrad(spojeni, "period_imgw", stanice, podminka, SQL_OBDOBI, radky)
    souhrn.varuj()
    rozpis = ", ".join(f"{velicina} {souhrn.hodnot[velicina]}" for velicina in VELICINY_OBDOBI
                       if souhrn.hodnot[velicina])
    return f"stanic ze seznamu: {len(souhrn.stanice)}, hodnot: {rozpis or 'žádné'}{_zmena(pred, po, 'hodnot')}"


# v jedné transakci smaže odpovídající řádky stanic a zapíše nové, vrací (před, po)
def _nahrad(spojeni, tabulka: str, stanice, podminka: tuple[str, tuple], sql: str, radky: list) -> tuple[int, int]:
    station_ids = sorted(parse.PREDPONA_IMGW + cislo for cislo in stanice)
    pred = _radky_stanic_v_tabulce(spojeni, "SELECT COUNT(*)", tabulka, station_ids, podminka)
    with spojeni:
        _radky_stanic_v_tabulce(spojeni, "DELETE", tabulka, station_ids, podminka)
        spojeni.executemany(sql, radky)
    return pred, _radky_stanic_v_tabulce(spojeni, "SELECT COUNT(*)", tabulka, station_ids, podminka)


# spočítá nebo smaže řádky po dávkách 500 kvůli limitu parametrů SQLite
def _radky_stanic_v_tabulce(spojeni, prikaz: str, tabulka: str, station_ids: list[str],
                            podminka: tuple[str, tuple]) -> int:
    celkem = 0
    for zacatek in range(0, len(station_ids), 500):
        kus = station_ids[zacatek:zacatek + 500]
        kurzor = spojeni.execute(f"{prikaz} FROM {tabulka} WHERE station_id IN ({','.join('?' * len(kus))}) "
                                 f"AND {podminka[0]}", (*kus, *podminka[1]))
        celkem += kurzor.fetchone()[0] if prikaz.startswith("SELECT") else kurzor.rowcount
    return celkem


def _zmena(pred: int, po: int, ceho: str) -> str:
    text = f" (nových: {max(po - pred, 0)})"
    if po < pred:
        text += f", {ceho}, které IMGW už neuvádí, smazáno: {pred - po}"
    return text


# počet měření v intervalu [od, do), využije primární klíč
def _pocet(spojeni, station_ids: list[str], ukazatele, od: str, do: str) -> int:
    celkem = 0
    for zacatek in range(0, len(station_ids), 500):
        kus = station_ids[zacatek:zacatek + 500]
        otazniky = ",".join("?" * len(kus))
        for ukazatel in ukazatele:
            celkem += spojeni.execute(
                f"SELECT COUNT(*) FROM observation WHERE station_id IN ({otazniky}) AND tscon_id = ? "
                "AND ts >= ? AND ts < ?", (*kus, ukazatel, od, do)).fetchone()[0]
    return celkem


# stanice ze seznamu stanice_imgw.csv, které už jsou v DB (pro ruční import)
def stanice_pro_import(spojeni) -> set[str]:
    zapsat, _ = stanice_v_databazi(spojeni, imgw.nacti_seznam(imgw.SEZNAM_STANIC))
    return zapsat


# Stahování

# krok pipeline po stažení z API: roční archiv a telemetrie za zadané hydrologické roky
def krok(prubeh, denni: tuple[int, int] | None = None, telemetrie: tuple[int, int] | None = None,
         zkouska: bool = False, ted: datetime | None = None) -> None:
    ted = ted or datetime.now(timezone.utc)
    stanice = stanice_archivu(prubeh, zkouska, hlasit=True)
    if not stanice:
        return
    hlidac = Hlidac(prubeh, zkouska)
    # bez ukazatelů v číselníku by se každý soubor stáhl a pak nezapsal
    if denni and not _chybi(prubeh, "denní data", UKAZATELE_DENNI):
        stahni_denni(prubeh, denni, stanice, hlidac)
    if telemetrie and not _chybi(prubeh, "telemetrie", UKAZATELE_TELEMETRIE):
        stahni_telemetrii(prubeh, telemetrie, stanice, ted, hlidac)


def _chybi(prubeh, co: str, ukazatele: dict) -> bool:
    problemy = chybi_ukazatele(prubeh.spojeni, ukazatele)
    if problemy:
        prubeh.chyba(f"IMGW {co}: {'; '.join(problemy)}, archiv se nestáhne. Číselník ukazatelů ČHMÚ (u denních dat "
                     "historický) se načte stahováním: python -m backend.pipeline.run --historie")
    return bool(problemy)


def stanice_archivu(prubeh, zkouska: bool, hlasit: bool) -> set[str] | None:
    seznam = imgw.stanice_ke_stazeni(prubeh, zkouska)
    if seznam is None:
        if hlasit:
            prubeh.chyba(f"IMGW archiv: bez seznamu stanic {imgw.SEZNAM_STANIC} nejde vybrat, co zapsat")
        return None
    zapsat, chybi = stanice_v_databazi(prubeh.spojeni, seznam)
    if chybi:
        (log.warning if hlasit else log.debug)(
            "IMGW archiv: stanice ze seznamu, které ještě nejsou v databázi, se přeskočí: %d (%s%s). Do databáze "
            "je zapíše kolo stahování z API, pokud je IMGW v API posílá.",
            len(chybi), ", ".join(chybi[:5]), ", …" if len(chybi) > 5 else "")
    if not zapsat and hlasit:
        prubeh.chyba("IMGW archiv: žádná stanice ze seznamu není v databázi, archiv nemá ke kterým stanicím "
                     "zapsat. Nejdřív nechte proběhnout kolo stahování z API.")
    return zapsat


class Hlidac:
    """Při dlouhém stahování archivu mezitím stáhne aktuální data (API IMGW smaže, co se včas nestáhne)."""

    def __init__(self, prubeh, zkouska: bool):
        self.prubeh = prubeh
        self.zkouska = zkouska
        self.posledni_api = time.monotonic()

    def kdyz_je_cas(self) -> None:
        # výpadek ČHMÚ now nesmí přerušit zdravé stahování archivu IMGW
        try:
            self.prubeh.now_kdyz_je_cas()   # now ČHMÚ v celém kole
        except Exception as chyba:
            if type(chyba).__name__ != "KoloPreruseno":
                raise
            self.prubeh.chyb += 1
            self.prubeh.za_sebou = 0
            self.prubeh.posledni_now = time.monotonic()
            log.error("průběžné stažení ČHMÚ now se nepovedlo (%s), archiv IMGW pokračuje", chyba)
        if time.monotonic() - self.posledni_api >= API_ZNOVU_PO:
            log.info("IMGW archiv: stahování trvá déle, mezitím stahuji aktuální data z API")
            imgw.krok(self.prubeh, self.zkouska)
            self.posledni_api = time.monotonic()


# roční archiv po hydrologických letech (denní data, jevy, měsíční a půlroční charakteristiky)
def stahni_denni(prubeh, obdobi: tuple[int, int], stanice: set[str], hlidac: Hlidac) -> None:
    od, do = obdobi
    vydane = {}
    for sekce in sekce_archivu():
        try:
            slozky = prubeh.vypis(sekce.adresa, pasmo=PASMO_VYPISU, slozky=True)
        except fetch.ChybaStahovani as chyba:
            prubeh.chyba(f"IMGW {sekce.nazev}: seznam let nejde stáhnout, v tomhle kole se nestáhnou: {chyba}")
            continue
        vydane[sekce] = {int(jmeno) for jmeno in slozky if jmeno.isascii() and jmeno.isdigit() and len(jmeno) == 4}
    if not vydane:
        return
    celkem = Counter()
    for rok in range(od, do + 1):
        pocty = Counter()
        for sekce, roky_sekce in vydane.items():
            if rok in roky_sekce:
                hlidac.kdyz_je_cas()
                pocty.update(_stahni_rok_sekce(prubeh, sekce, rok, stanice, hlidac))
        if pocty:
            log.info("%s, %s: %s", ROCNI_ARCHIV, popis_roku(rok), _rozpis(pocty))
        celkem.update(pocty)
    vsechny = set().union(*vydane.values())
    nevydane = [rok for rok in range(od, do + 1) if rok not in vsechny]
    if nevydane:
        posledni = max(vsechny, default=None)
        co = "hydrologický rok %s na serveru není" if len(nevydane) == 1 else "hydrologické roky %s na serveru nejsou"
        log.info(ROCNI_ARCHIV + ": " + co + "%s. Rok RRRR IMGW vydává obvykle koncem léta roku RRRR+1.",
                 _rozsah(nevydane), f" (poslední vydaný je {posledni})" if posledni else "")
    for sekce, roky_sekce in vydane.items():
        jen_jinde = [rok for rok in range(od, do + 1) if rok in vsechny and rok not in roky_sekce]
        if jen_jinde:
            log.warning("IMGW %s: %s na serveru zatím %s, ostatní části archivu ano", sekce.nazev,
                        ("hydrologický rok " if len(jen_jinde) == 1 else "hydrologické roky ") + _rozsah(jen_jinde),
                        "není" if len(jen_jinde) == 1 else "nejsou")
    if do > od and celkem:
        log.info("%s, roky %d až %d celkem: %s", ROCNI_ARCHIV, od, do, _rozpis(celkem))


def _stahni_rok_sekce(prubeh, sekce: Sekce, rok: int, stanice: set[str], hlidac: Hlidac) -> Counter:
    adresa = f"{sekce.adresa}{rok}/"
    try:
        polozky = prubeh.vypis(adresa, pasmo=PASMO_VYPISU)
    except fetch.ChybaStahovani as chyba:
        prubeh.chyba(f"IMGW {sekce.nazev}, {popis_roku(rok)}: {chyba}")
        return Counter()
    soubory = [jmeno for jmeno in polozky if rok_rocniho_souboru(jmeno) == rok
               and parse.druh_archivu_imgw(jmeno) in NAZVY_SOUBORU and _je_v_sekci(jmeno, sekce)]
    # denní data před ledovými jevy, ostatní podle jména
    soubory.sort(key=lambda jmeno: (parse.druh_archivu_imgw(jmeno) != sekce.hlavni, jmeno.lower()))
    if not any(parse.druh_archivu_imgw(jmeno) == sekce.hlavni for jmeno in soubory):
        vzor = {"imgw_denni": "codz", "imgw_mesicni": "mies", "imgw_polrocni": "polr"}[sekce.hlavni]
        prubeh.chyba(f"IMGW {sekce.nazev}, {popis_roku(rok)}: ve složce na serveru není žádný soubor {vzor} "
                     f"(soubory: {', '.join(sorted(polozky)[:5]) or 'žádné'}), formát archivu se nejspíš změnil")
        return Counter()
    mala = {jmeno.lower() for jmeno in soubory}
    chybi = [ocekavany.replace("RRRR", str(rok)) for ocekavany in sekce.ocekavane
             if ocekavany.replace("RRRR", str(rok)).lower() not in mala]
    if chybi:
        log.warning("IMGW %s, %s: ve složce na serveru chybí %s", sekce.nazev, popis_roku(rok), ", ".join(chybi))
    pocty = Counter()
    for jmeno in soubory:
        hlidac.kdyz_je_cas()
        cil = cesta_rocni(prubeh.s, sekce.slozka, rok, jmeno)
        if fetch.je_aktualni(cil, polozky[jmeno]):
            pocty[UZ_STAZENO] += 1
            continue
        stav = prubeh.stahni(adresa + jmeno, cil, cas_na_serveru=polozky[jmeno],
                             zpracovani=_zapisovac(prubeh.spojeni, stanice, jmeno))
        pocty[stav] += 1
        if stav in (fetch.NOVY, fetch.ZMENENY):
            log.info("IMGW %s %s: %s", NAZVY_SOUBORU[parse.druh_archivu_imgw(jmeno)], jmeno, prubeh.posledni_hlaseni)
    return pocty


def _je_v_sekci(jmeno: str, sekce: Sekce) -> bool:
    druh = parse.druh_archivu_imgw(jmeno)
    return druh == sekce.hlavni or (sekce.slozka == DENNI and druh == "imgw_jevy")


def stahni_telemetrii(prubeh, obdobi: tuple[int, int], stanice: set[str], ted: datetime, hlidac: Hlidac) -> None:
    od, do = obdobi
    posledni = posledni_skonceny(ted)
    mesice = [mesic for rok in range(od, do + 1) for mesic in mesice_roku(rok)
              if PRVNI_MESIC_TELEMETRIE <= mesic <= posledni]
    stahnout = sum(1 for rok, mesic in mesice if not os.path.exists(cesta_telemetrie(prubeh.s, rok, mesic)))
    if stahnout:
        log.info("IMGW telemetrie: měsíců ke stažení: %d (každý má asi 17 MB a v databázi zabere asi 125 MB)",
                 stahnout)
    celkem = Counter()
    for rok in range(od, do + 1):
        mesice_roku_ = [mesic for mesic in mesice if hydrologicky_rok(date(mesic[0], mesic[1], 1)) == rok]
        if not mesice_roku_:
            log.info("IMGW telemetrie, %s: žádný měsíc tohoto roku ještě neskončil nebo je před lednem 2008",
                     popis_roku(rok))
            continue
        pocty = Counter()
        nevydane = []
        for rok_mesice, mesic in mesice_roku_:
            hlidac.kdyz_je_cas()
            stav = stahni_mesic(prubeh, rok_mesice, mesic, stanice)
            pocty[stav] += 1
            if stav == fetch.CHYBI:
                nevydane.append(f"{rok_mesice}-{mesic:02d}")
        log.info("IMGW telemetrie, %s: %s", popis_roku(rok), _rozpis(pocty))
        if nevydane:
            log.info("IMGW telemetrie: %s %s IMGW zatím nevydal (měsíc vychází asi dva týdny po svém konci)",
                     "měsíc" if len(nevydane) == 1 else "měsíce", ", ".join(nevydane))
        celkem.update(pocty)
    if do > od and celkem:
        log.info("IMGW telemetrie, roky %d až %d celkem: %s", od, do, _rozpis(celkem))


def stahni_mesic(prubeh, rok: int, mesic: int, stanice: set[str]) -> str:
    cil = cesta_telemetrie(prubeh.s, rok, mesic)
    if os.path.exists(cil):
        return UZ_STAZENO
    jmeno = jmeno_telemetrie(rok, mesic)
    stav = prubeh.stahni(adresa_telemetrie(rok, mesic), cil, zpracovani=_zapisovac(prubeh.spojeni, stanice, jmeno))
    if stav in (fetch.NOVY, fetch.ZMENENY):
        log.info("IMGW telemetrie %s: %s", jmeno, prubeh.posledni_hlaseni)
    return stav


# v hodinovém kole doplní další vydaný měsíc telemetrie (max 1 za kolo; vrací se i k opožděným mezerám v okně)
def doplnuj_telemetrii(prubeh, ted: datetime) -> str | None:
    if not DOPLNOVAT_TELEMETRII:
        return None
    na_disku = mesice_na_disku(prubeh.s)
    if not na_disku:
        return None
    posledni = max(na_disku)
    if (ted.year * 12 + ted.month) - (posledni[0] * 12 + posledni[1]) - 1 > NAVAZAT_NEJVIC_PO:
        return None   # řada skončila před víc než rokem, sama se neprodlužuje
    # od nejstaršího měsíce v okně (ale ne před min(na_disku)) hledáme mezery i nové měsíce
    limit = _posun_mesic((ted.year, ted.month), -(NAVAZAT_NEJVIC_PO + 1))
    zacatek = max(min(na_disku), limit)
    kandidati = []
    mesic = zacatek
    while je_vydany(mesic, ted):
        if mesic not in na_disku:
            kandidati.append(mesic)
        mesic = _dalsi_mesic(mesic)
    if not kandidati:
        return None
    stanice = stanice_archivu(prubeh, zkouska=False, hlasit=False)
    if not stanice:
        return None
    for rok, cislo in kandidati:
        stav = stahni_mesic(prubeh, rok, cislo, stanice)
        if stav == fetch.CHYBI:
            log.debug("IMGW telemetrie: měsíc %d-%02d IMGW zatím nevydal", rok, cislo)
            continue
        return stav   # stažený měsíc nebo chyba, další měsíc až v příštím kole
    return fetch.CHYBI


def _posun_mesic(mesic: tuple[int, int], posun: int) -> tuple[int, int]:
    celkem = mesic[0] * 12 + (mesic[1] - 1) + posun
    return celkem // 12, celkem % 12 + 1


# hydrologické roky s denními daty na disku
def roky_na_disku(s: dict) -> set[int]:
    slozka = os.path.join(s["imgw_archiv"], DENNI)
    roky_ = set()
    if os.path.isdir(slozka):
        for jmeno in os.listdir(slozka):
            cesta = os.path.join(slozka, jmeno)
            if (len(jmeno) == 4 and jmeno.isascii() and jmeno.isdigit() and os.path.isdir(cesta)
                    and any(rok_denniho_souboru(soubor) for soubor in os.listdir(cesta))):
                roky_.add(int(jmeno))
    return roky_


# jednou denně zkontroluje poslední rok na disku a od června hledá další (starší řadu neprodlužuje)
def doplnuj_rocni(prubeh, ted: datetime) -> bool:
    if not DOPLNOVAT_ROCNI:
        return False
    roky_ = roky_na_disku(prubeh.s)
    if not roky_:
        return False
    posledni = max(roky_)
    if posledni < hydrologicky_rok(ted.date()) - 3:
        return False
    znacka = os.path.join(prubeh.s["imgw_archiv"], SOUBOR_KONTROLY)
    minule = cas_kontroly(znacka)
    if minule is not None and minule <= ted < minule + KONTROLA_ROCNIHO_PO:
        return False
    stanice = stanice_archivu(prubeh, zkouska=False, hlasit=False)
    if not stanice or chybi_ukazatele(prubeh.spojeni, UKAZATELE_DENNI):
        return False
    do = posledni + 1 if ted.date() >= date(posledni + 2, DALSI_ROK_OD_MESICE, 1) else posledni
    chyb = prubeh.chyb
    stahni_denni(prubeh, (posledni, do), stanice, Hlidac(prubeh, zkouska=False))
    if prubeh.chyb == chyb:
        fetch.zapis_naraz(znacka, f"{ted.astimezone(timezone.utc):%Y-%m-%dT%H:%M:%SZ}\n".encode("ascii"))
    return True


def cas_kontroly(cesta: str) -> datetime | None:
    try:
        with open(cesta, encoding="ascii") as soubor:
            return datetime.strptime(soubor.read().strip(), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _zapisovac(spojeni, stanice: set[str], jmeno: str):
    def zpracuj(docasny: str) -> str:
        return zapis_soubor(spojeni, docasny, stanice, jmeno=jmeno)
    return zpracuj


def _rozpis(pocty: Counter) -> str:
    return ", ".join(f"{stav}: {pocet}" for stav, pocet in sorted(pocty.items())) or "nic"


# [1951, 1952, 1953, 1960] -> "1951 až 1953, 1960"
def _rozsah(roky_: list[int]) -> str:
    useky = []
    for rok in roky_:
        if useky and rok == useky[-1][1] + 1:
            useky[-1][1] = rok
        else:
            useky.append([rok, rok])
    return ", ".join(str(od) if od == do else f"{od} až {do}" for od, do in useky)
