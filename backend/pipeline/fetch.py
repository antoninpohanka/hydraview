# Stahování z otevřených dat ČHMÚ (https://opendata.chmi.cz/hydrology/), z API a z archivu IMGW.
# Řeší jen HTTP, retry a atomické ukládání, logiku běhu mají run.py, imgw.py a imgw_archiv.py.

import email.utils
import gzip
import html
import http.client
import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

log = logging.getLogger(__name__)

ADRESA = "https://opendata.chmi.cz/hydrology/"
CASOVY_LIMIT = 60              # s
POKUSY = 3
CEKANI_MEZI_POKUSY = (3, 10)   # s
PAUZA = 0.2                    # min. rozestup mezi dotazy (s)
IDENTIFIKACE = "hydraview/1.0 (studentska prace, VUT FEKT)"

OPAKOVAT_PRI_KODU = (408, 429, 500, 502, 503, 504)

NOVY = "nový"
ZMENENY = "změněný"
BEZE_ZMENY = "beze změny"
CHYBI = "na serveru není"

# vzory jmen souborů na serveru (WIGOS ID může obsahovat i písmena, např. CB110100)
VZOR_METADAT_RECENT = re.compile(r"(meta[12])-(\d{8})\.json", re.ASCII)
VZOR_HISTORICAL = re.compile(r"H_(0-\d+-\d+-[0-9A-Za-z]+)_([A-Z0-9]+)_(\d{4})\.json", re.ASCII)
VZOR_CHARAKTERISTIK = re.compile(r"(CHAR_MDQ|CHAR_MONQ|NY|RC)_(0-\d+-\d+-[0-9A-Za-z]+)\.json", re.ASCII)

# parsování HTML výpisu složky (řádky typu <a href="...">...</a> 06-Feb-2026 11:08)
VZOR_ODKAZU = re.compile(r'<a\s+href="([^"]+)"[^>]*>[^<]*</a>((?:(?!<a\s)[^\n])*)', re.IGNORECASE)
VZOR_CASU = re.compile(r"(\d{1,2})-([A-Za-z]{3})-(\d{4})\s+(\d{1,2}):(\d{2})", re.ASCII)
VZOR_CASU_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})\s+(\d{1,2}):(\d{2})", re.ASCII)   # výpis Apache (IMGW)
MESICE = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
          "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}

# hlavičkové značky souborů podle přípony (IMGW někdy posílá HTML 404 s kódem 200)
ZNACKY_SOUBORU = {".zip": (0, (b"PK\x03\x04", b"PK\x05\x06")), ".pdf": (0, (b"%PDF-",)), ".tar": (257, (b"ustar",))}


class ChybaStahovani(Exception):
    # sit=True znamená síťovou/serverovou chybu (počítá se do pojistky v run.py)
    def __init__(self, zprava: str, sit: bool = False):
        super().__init__(zprava)
        self.sit = sit


def adresa(*casti: str) -> str:
    return ADRESA + "/".join(casti)


# stáhne soubor přes dočasný .part, callback zpracuj (zápis do DB) běží ještě před přejmenováním
def stahni(url: str, cil: str, zpracuj=None, cas_na_serveru: datetime | None = None) -> str:
    existuje = os.path.exists(cil)
    zmeneno_po = _cas_souboru(cil) if existuje else None
    kod, data, posledni_zmena = _dotaz(url, zmeneno_po)
    if kod == 404:
        return CHYBI
    if kod == 304:
        return BEZE_ZMENY

    if cil.lower().endswith(".json"):
        try:
            json.loads(data)
        except (ValueError, RecursionError) as chyba:
            raise ChybaStahovani(f"{url}: server poslal obsah, který není platný JSON ({chyba})") from None
    pripona = os.path.splitext(cil)[1].lower()
    if pripona in ZNACKY_SOUBORU:
        misto, znacky = ZNACKY_SOUBORU[pripona]
        if not data.startswith(znacky, misto):
            if _je_stranka_404(data):
                return CHYBI
            raise ChybaStahovani(f"{url}: server poslal místo souboru {pripona[1:].upper()} jiný obsah "
                                 f"(začátek: {data[:40]!r})")

    cas = posledni_zmena or cas_na_serveru
    if existuje and _stejny_obsah(cil, data):
        _nastav_cas(cil, cas)
        return BEZE_ZMENY

    os.makedirs(os.path.dirname(cil) or ".", exist_ok=True)
    docasny = cil + ".part"
    try:
        with open(docasny, "wb") as soubor:
            soubor.write(data)
            soubor.flush()
            os.fsync(soubor.fileno())
        if zpracuj is not None:
            zpracuj(docasny)
        _nastav_cas(docasny, cas)
        nahrad_soubor(docasny, cil)
    except BaseException:
        _smaz(docasny)
        raise
    return ZMENENY if existuje else NOVY


# stažení JSONu jen do paměti pro API IMGW (soubor za celé kolo ukládá až imgw.py; pri_404=True přečte JSON i u 404)
def json_z_adresy(url: str, pri_404: bool = False):
    kod, data, _ = _dotaz(url, telo_404=pri_404)
    if kod != 200 and not (pri_404 and kod == 404 and data):
        raise ChybaStahovani(f"{url}: server odpověděl {kod}" + (" (adresa neexistuje)" if kod == 404 else ""))
    try:
        return json.loads(data)
    except (ValueError, RecursionError) as chyba:
        raise ChybaStahovani(f"{url}: server poslal obsah, který není platný JSON ({chyba})") from None


def zapis_naraz(cesta: str, data: bytes) -> None:
    docasny = cesta + ".part"
    try:
        with open(docasny, "wb") as soubor:
            soubor.write(data)
            soubor.flush()
            os.fsync(soubor.fileno())
        nahrad_soubor(docasny, cesta)
    except BaseException:
        _smaz(docasny)
        raise


def nahrad_soubor(zdroj: str, cil: str) -> None:
    # na Windows občas antivirus na chvíli zamkne cílový soubor
    for pokus in range(5):
        try:
            os.replace(zdroj, cil)
            return
        except PermissionError:
            if pokus == 4:
                raise
            time.sleep(0.2)


def _dotaz(url: str, zmeneno_po: datetime | None = None, telo_404: bool = False) -> tuple:
    hlavicky = {"User-Agent": IDENTIFIKACE, "Accept-Encoding": "gzip"}
    if zmeneno_po is not None:
        hlavicky["If-Modified-Since"] = email.utils.format_datetime(zmeneno_po, usegmt=True)

    posledni_chyba = ""
    for pokus in range(1, POKUSY + 1):
        _pockej()
        cekani = CEKANI_MEZI_POKUSY[min(pokus - 1, len(CEKANI_MEZI_POKUSY) - 1)]
        try:
            pozadavek = urllib.request.Request(url, headers=hlavicky)
            with urllib.request.urlopen(pozadavek, timeout=CASOVY_LIMIT) as odpoved:
                data = odpoved.read()
                if odpoved.headers.get("Content-Encoding", "").lower() == "gzip":
                    data = gzip.decompress(data)
                return 200, data, _cas_z_hlavicky(odpoved.headers.get("Last-Modified"))
        except urllib.error.HTTPError as chyba:
            data_404 = None
            if chyba.code == 404 and telo_404:
                try:
                    data_404 = chyba.read()
                    if chyba.headers and chyba.headers.get("Content-Encoding", "").lower() == "gzip":
                        data_404 = gzip.decompress(data_404)
                except (OSError, zlib.error):
                    data_404 = None
            chyba.close()
            if chyba.code == 304:
                return 304, None, None
            if chyba.code == 404:
                return 404, data_404, None
            if chyba.code not in OPAKOVAT_PRI_KODU:
                raise ChybaStahovani(f"{url}: server odpověděl {chyba.code} {chyba.reason}") from None
            posledni_chyba = f"server odpověděl {chyba.code} {chyba.reason}"
            cekani = max(cekani, _pockat_podle_serveru(chyba.headers))
        except (OSError, http.client.HTTPException, EOFError, zlib.error) as chyba:
            posledni_chyba = _popis(chyba)
        if pokus < POKUSY:
            log.warning("%s: pokus %d se nepovedl (%s), další za %d s", url, pokus, posledni_chyba, cekani)
            time.sleep(cekani)
    raise ChybaStahovani(f"{url}: nepodařilo se stáhnout ani na {POKUSY}. pokus ({posledni_chyba})", sit=True)


_posledni_dotaz = 0.0


def _pockej() -> None:
    global _posledni_dotaz
    zbyva = _posledni_dotaz + PAUZA - time.monotonic()
    if zbyva > 0:
        time.sleep(zbyva)
    _posledni_dotaz = time.monotonic()


def _pockat_podle_serveru(hlavicky) -> int:
    hodnota = ((hlavicky or {}).get("Retry-After") or "").strip()
    # isascii kvůli znakům jako "²", u kterých isdigit() vrací True, ale int() spadne
    return min(int(hodnota), 120) if hodnota.isascii() and hodnota.isdigit() else 0


def _popis(chyba: Exception) -> str:
    if isinstance(chyba, urllib.error.URLError):
        return str(chyba.reason)
    return str(chyba) or type(chyba).__name__


def _cas_z_hlavicky(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        cas = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if cas.tzinfo is None:
        cas = cas.replace(tzinfo=timezone.utc)
    return cas


def _cas_souboru(cesta: str) -> datetime:
    return datetime.fromtimestamp(int(os.path.getmtime(cesta)), timezone.utc)


def _nastav_cas(cesta: str, cas: datetime | None) -> None:
    if cas is not None:
        os.utime(cesta, (time.time(), cas.timestamp()))


def _stejny_obsah(cesta: str, data: bytes) -> bool:
    if os.path.getsize(cesta) != len(data):
        return False
    with open(cesta, "rb") as soubor:
        return soubor.read() == data


def _smaz(cesta: str) -> None:
    try:
        os.remove(cesta)
    except OSError:
        pass


def _je_stranka_404(data: bytes) -> bool:
    zacatek = data[:2000].lstrip().lower()
    return zacatek.startswith((b"<!doctype html", b"<html")) and b"404 not found" in zacatek


class _NejednoznacnyCas(datetime):
    """UTC čas z výpisu složky v opakované hodině podzimního přechodu DST."""
    alternativni: datetime


# porovnáváme jen minuty, výpis složky na serveru sekundy neuvádí (u podzimního přechodu DST bereme oba foldy)
def je_aktualni(cesta: str, cas_na_serveru: datetime | None) -> bool:
    if not os.path.exists(cesta) or cas_na_serveru is None:
        return False
    na_disku = datetime.fromtimestamp(int(os.path.getmtime(cesta)), timezone.utc).replace(second=0)
    if na_disku == cas_na_serveru:
        return True
    alternativni = getattr(cas_na_serveru, "alternativni", None)
    return alternativni is not None and na_disku == alternativni


# vrátí {jméno: čas_UTC} z HTML výpisu složky (slozky=True přidá podsložky, pasmo převede místní čas IMGW)
def vypis_slozky(url: str, pasmo: str | None = None, slozky: bool = False) -> dict:
    kod, data, _ = _dotaz(url)
    if kod != 200:
        raise ChybaStahovani(f"{url}: výpis složky nejde stáhnout (server odpověděl {kod})")
    if pasmo is not None:
        try:
            pasmo = ZoneInfo(pasmo)
        except ZoneInfoNotFoundError:
            raise ChybaStahovani(f"{url}: chybí údaje o časovém pásmu {pasmo}, nainstalujte balíček tzdata: "
                                 "python -m pip install -r requirements.txt") from None
    text = data.decode("utf-8", errors="replace")
    polozky = {}
    for odkaz, zbytek_radku in VZOR_ODKAZU.findall(text):
        if odkaz.startswith("?"):
            continue
        # nadřazená složka je "../" (ČHMÚ) nebo celá cesta "/data/.../" (IMGW)
        if odkaz.endswith("/") and (not slozky or odkaz.startswith(("/", "../")) or "://" in odkaz):
            continue
        jmeno = html.unescape(urllib.parse.unquote(odkaz)).rstrip("/").rsplit("/", 1)[-1]
        if jmeno:
            polozky[jmeno] = _cas_ve_vypisu(zbytek_radku, pasmo)
    return polozky


def _cas_ve_vypisu(text: str, pasmo: ZoneInfo | None = None) -> datetime | None:
    shoda = VZOR_CASU.search(text)
    if shoda is not None:
        den, mesic, rok, hodina, minuta = shoda.groups()
        if mesic.lower() not in MESICE:
            return None
        mesic = MESICE[mesic.lower()]
    else:
        shoda = VZOR_CASU_ISO.search(text)
        if shoda is None:
            return None
        rok, mesic, den, hodina, minuta = shoda.groups()
    try:
        cas = datetime(int(rok), int(mesic), int(den), int(hodina), int(minuta))
    except ValueError:
        return None
    if pasmo is None:
        return cas.replace(tzinfo=timezone.utc)
    prvni = cas.replace(tzinfo=pasmo, fold=0).astimezone(timezone.utc)
    druhy = cas.replace(tzinfo=pasmo, fold=1).astimezone(timezone.utc)
    if prvni != druhy:
        vysledek = _NejednoznacnyCas(prvni.year, prvni.month, prvni.day, prvni.hour, prvni.minute,
                                     prvni.second, prvni.microsecond, tzinfo=timezone.utc)
        vysledek.alternativni = druhy
        return vysledek
    return prvni


def nejnovejsi_metadata(polozky: dict) -> dict:
    nejnovejsi = {}
    for jmeno in polozky:
        shoda = VZOR_METADAT_RECENT.fullmatch(jmeno)
        if shoda:
            druh, datum = shoda.groups()
            if druh not in nejnovejsi or datum > nejnovejsi[druh][0]:
                nejnovejsi[druh] = (datum, jmeno)
    return {druh: jmeno for druh, (_, jmeno) in nejnovejsi.items()}


def soubory_stanic(polozky: dict, stanice) -> list[tuple]:
    vybrane = []
    for jmeno, cas in polozky.items():
        shoda = VZOR_HISTORICAL.fullmatch(jmeno)
        if shoda and shoda.group(1) in stanice:
            vybrane.append((jmeno, shoda.group(1), int(shoda.group(3)), cas))
    return sorted(vybrane)


def soubory_charakteristik(polozky: dict, stanice) -> list[tuple]:
    vybrane = []
    for jmeno, cas in polozky.items():
        shoda = VZOR_CHARAKTERISTIK.fullmatch(jmeno)
        if shoda and shoda.group(2) in stanice:
            vybrane.append((jmeno, shoda.group(2), cas))
    return sorted(vybrane)