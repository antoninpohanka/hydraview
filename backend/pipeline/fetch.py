# Stahování souborů ze serveru otevřených dat ČHMÚ (https://opendata.chmi.cz/hydrology/).
# Modul jen stahuje, o databázi nic neví. Co a kdy se stahuje, řídí run.py.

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

log = logging.getLogger(__name__)

ADRESA = "https://opendata.chmi.cz/hydrology/"   # musí končit lomítkem
CASOVY_LIMIT = 60              # s, jak dlouho čekat na odpověď
POKUSY = 3
CEKANI_MEZI_POKUSY = (3, 10)   # s, před 2. a před 3. pokusem
PAUZA = 0.2                    # s, nejmenší rozestup dvou dotazů
IDENTIFIKACE = "private-oder-hydrology/1.0 (studentska prace, VUT FEKT)"   # User-Agent

# Po těchhle kódech má smysl to zkusit znovu (vypršel čas, moc dotazů, potíže serveru).
# Ostatní chyby, třeba 403, se opakováním nespraví.
OPAKOVAT_PRI_KODU = (408, 429, 500, 502, 503, 504)

# Výsledky funkce stahni (texty, aby šly rovnou vypsat do logu)
NOVY = "nový"
ZMENENY = "změněný"
BEZE_ZMENY = "beze změny"
CHYBI = "na serveru není"

# meta1-20261010.json, meta2-20261010.json, H_0-203-1-294000_DQ_2025.json
# Identifikátor stanice může mít na konci i písmena (0-203-1-CB110100).
VZOR_METADAT_RECENT = re.compile(r"(meta[12])-(\d{8})\.json", re.ASCII)
VZOR_HISTORICAL = re.compile(r"H_(0-\d+-\d+-[0-9A-Za-z]+)_([A-Z0-9]+)_(\d{4})\.json", re.ASCII)
# CHAR_MDQ_0-203-1-294000.json, CHAR_MONQ_…, NY_… (charakteristiky), RC_… (měrná křivka)
VZOR_CHARAKTERISTIK = re.compile(r"(CHAR_MDQ|CHAR_MONQ|NY|RC)_(0-\d+-\d+-[0-9A-Za-z]+)\.json", re.ASCII)

# Řádek výpisu složky:  <a href="meta1.json">meta1.json</a>       06-Feb-2026 11:08      154554
# VZOR_ODKAZU vezme odkaz a zbytek řádku až po další odkaz, VZOR_CASU v něm najde čas.
# Měsíce jsou ve výpisu vždy anglicky, proto vlastní tabulka a ne strptime (to by záviselo na jazyce systému).
VZOR_ODKAZU = re.compile(r'<a\s+href="([^"]+)"[^>]*>[^<]*</a>((?:(?!<a\s)[^\n])*)', re.IGNORECASE)
VZOR_CASU = re.compile(r"(\d{1,2})-([A-Za-z]{3})-(\d{4})\s+(\d{1,2}):(\d{2})", re.ASCII)
MESICE = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
          "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}


class ChybaStahovani(Exception):
    # sit=True: odpověď nepřišla ani po všech pokusech (spojení, server). Týká se nejspíš
    # všech souborů, run.py takové chyby počítá. sit=False: server odpověděl, ale ne
    # použitelným souborem (403, obsah, který není JSON), týká se jen toho souboru.

    def __init__(self, zprava: str, sit: bool = False):
        super().__init__(zprava)
        self.sit = sit


def adresa(*casti: str) -> str:
    # adresa("now", "data", "0-203-1-294000.json"); poslední část "" dá adresu složky.
    # ADRESA se čte až tady, aby ji testy mohly přepsat na napodobený server.
    return ADRESA + "/".join(casti)


# Stáhne soubor do cil a vrátí NOVY, ZMENENY, BEZE_ZMENY nebo CHYBI.
# zpracuj (z run.py) zapíše stažený soubor do databáze. Volá se s dočasným souborem
# ještě před přejmenováním, takže když zápis selže, pravý soubor se nezmění.
# cas_na_serveru: čas z výpisu složky pro případ, že server nepošle Last-Modified.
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
            json.loads(data)              # jen kontrola, obsah čte až parser
        except (ValueError, RecursionError) as chyba:
            raise ChybaStahovani(f"{url}: server poslal obsah, který není platný JSON ({chyba})") from None

    cas = posledni_zmena or cas_na_serveru
    if existuje and _stejny_obsah(cil, data):
        # server If-Modified-Since nevzal v potaz a poslal totéž
        _nastav_cas(cil, cas)
        return BEZE_ZMENY

    os.makedirs(os.path.dirname(cil) or ".", exist_ok=True)
    docasny = cil + ".part"
    try:
        with open(docasny, "wb") as soubor:
            soubor.write(data)
            soubor.flush()
            os.fsync(soubor.fileno())     # až na disk, jinak by po výpadku proudu mohl zůstat prázdný soubor
        if zpracuj is not None:
            zpracuj(docasny)
        _nastav_cas(docasny, cas)
        nahrad_soubor(docasny, cil)       # cil je pak buď celý starý, nebo celý nový
    except BaseException:                 # i Ctrl+C
        _smaz(docasny)
        raise
    return ZMENENY if existuje else NOVY


def nahrad_soubor(zdroj: str, cil: str) -> None:
    # Na Windows os.replace selže, když má cil zrovna otevřený jiný program
    # (typicky antivirus), proto pár pokusů.
    for pokus in range(5):
        try:
            os.replace(zdroj, cil)
            return
        except PermissionError:
            if pokus == 4:
                raise
            time.sleep(0.2)


# Vrátí (200, data, Last-Modified), (304, None, None) nebo (404, None, None).
# Chyby spojení a kódy z OPAKOVAT_PRI_KODU zkouší znovu, jinak ChybaStahovani.
def _dotaz(url: str, zmeneno_po: datetime | None = None) -> tuple:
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
            chyba.close()                 # HTTPError je zároveň otevřená odpověď
            if chyba.code == 304:
                return 304, None, None
            if chyba.code == 404:
                return 404, None, None
            if chyba.code not in OPAKOVAT_PRI_KODU:
                raise ChybaStahovani(f"{url}: server odpověděl {chyba.code} {chyba.reason}") from None
            posledni_chyba = f"server odpověděl {chyba.code} {chyba.reason}"
            cekani = max(cekani, _pockat_podle_serveru(chyba.headers))
        except (OSError, http.client.HTTPException, EOFError, zlib.error) as chyba:
            # OSError: nedostupný server, vypršený čas, přerušené spojení (URLError je jeho podtřída);
            # HTTPException: odpověď skončila uprostřed; EOFError, zlib.error: rozbitý gzip
            posledni_chyba = _popis(chyba)
        if pokus < POKUSY:
            log.warning("%s: pokus %d se nepovedl (%s), další za %d s", url, pokus, posledni_chyba, cekani)
            time.sleep(cekani)
    raise ChybaStahovani(f"{url}: nepodařilo se stáhnout ani na {POKUSY}. pokus ({posledni_chyba})", sit=True)


_posledni_dotaz = 0.0             # time.monotonic() posledního dotazu


def _pockej() -> None:
    global _posledni_dotaz
    zbyva = _posledni_dotaz + PAUZA - time.monotonic()
    if zbyva > 0:
        time.sleep(zbyva)
    _posledni_dotaz = time.monotonic()


def _pockat_podle_serveru(hlavicky) -> int:
    # Retry-After v sekundách, nejvýš 120; jinak 0
    hodnota = ((hlavicky or {}).get("Retry-After") or "").strip()
    # isascii kvůli znakům jako "²", které isdigit pustí, ale int() je nepřevede
    return min(int(hodnota), 120) if hodnota.isascii() and hodnota.isdigit() else 0


def _popis(chyba: Exception) -> str:
    if isinstance(chyba, urllib.error.URLError):
        return str(chyba.reason)
    return str(chyba) or type(chyba).__name__


def _cas_z_hlavicky(text: str | None) -> datetime | None:
    # "Fri, 02 Oct 2026 15:20:23 GMT" -> datetime; vadnou hlavičku přeskočí
    if not text:
        return None
    try:
        cas = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if cas.tzinfo is None:                 # bez pásma: HTTP myslí GMT
        cas = cas.replace(tzinfo=timezone.utc)
    return cas


def _cas_souboru(cesta: str) -> datetime:
    return datetime.fromtimestamp(int(os.path.getmtime(cesta)), timezone.utc)


def _nastav_cas(cesta: str, cas: datetime | None) -> None:
    # Soubor dostane čas změny ze serveru, podle něj se příště pozná, jestli se změnil.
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


# Stránka "Index of …" složky (url končí lomítkem) -> {jméno souboru: čas změny v UTC nebo None}.
# Podsložky a "../" vynechá.
def vypis_slozky(url: str) -> dict:
    kod, data, _ = _dotaz(url)
    if kod != 200:
        raise ChybaStahovani(f"{url}: výpis složky nejde stáhnout (server odpověděl {kod})")
    text = data.decode("utf-8", errors="replace")
    polozky = {}
    for odkaz, zbytek_radku in VZOR_ODKAZU.findall(text):
        if odkaz.endswith("/") or odkaz.startswith("?"):
            continue                     # podsložka, "../" nebo řazení výpisu
        # odkaz může mít %xx nebo &amp; i cestu, bereme jen jméno souboru
        jmeno = html.unescape(urllib.parse.unquote(odkaz)).rsplit("/", 1)[-1]
        polozky[jmeno] = _cas_ve_vypisu(zbytek_radku)
    return polozky


def _cas_ve_vypisu(text: str) -> datetime | None:
    shoda = VZOR_CASU.search(text)
    if shoda is None:
        return None
    den, mesic, rok, hodina, minuta = shoda.groups()
    if mesic.lower() not in MESICE:
        return None
    try:
        return datetime(int(rok), MESICE[mesic.lower()], int(den), int(hodina), int(minuta), tzinfo=timezone.utc)
    except ValueError:                   # třeba 31-Feb
        return None


# Z výpisu recent/metadata vybere nejnovější katalog a číselník:
# {"meta1": "meta1-20261010.json", "meta2": "meta2-20261010.json"}
def nejnovejsi_metadata(polozky: dict) -> dict:
    nejnovejsi = {}
    for jmeno in polozky:
        shoda = VZOR_METADAT_RECENT.fullmatch(jmeno)
        if shoda:
            druh, datum = shoda.groups()
            if druh not in nejnovejsi or datum > nejnovejsi[druh][0]:   # RRRRMMDD jde porovnat jako text
                nejnovejsi[druh] = (datum, jmeno)
    return {druh: jmeno for druh, (_, jmeno) in nejnovejsi.items()}


# Soubory zadaných stanic z výpisu historických dat, seřazené: [(jméno, stanice, rok, čas), …]
def soubory_stanic(polozky: dict, stanice) -> list[tuple]:
    vybrane = []
    for jmeno, cas in polozky.items():
        shoda = VZOR_HISTORICAL.fullmatch(jmeno)
        if shoda and shoda.group(1) in stanice:
            vybrane.append((jmeno, shoda.group(1), int(shoda.group(3)), cas))
    return sorted(vybrane)


# Soubory zadaných stanic z výpisu sekce characteristic, seřazené: [(jméno, stanice, čas), …]
def soubory_charakteristik(polozky: dict, stanice) -> list[tuple]:
    vybrane = []
    for jmeno, cas in polozky.items():
        shoda = VZOR_CHARAKTERISTIK.fullmatch(jmeno)
        if shoda and shoda.group(2) in stanice:
            vybrane.append((jmeno, shoda.group(2), cas))
    return sorted(vybrane)