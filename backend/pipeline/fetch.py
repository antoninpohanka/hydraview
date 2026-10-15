"""
fetch.py -- stahování souborů ze serveru otevřených dat ČHMÚ.

Místo v programu:  STAŽENÍ -> parser (parse.py) -> zápis (load.py) -> databáze

Modul umí jen stahovat: dostane adresu souboru a místo na disku, soubor
stáhne a uloží. O databázi nic neví (rozdělení práce podle plánu,
kapitola 6.2). Co, kdy a v jakém pořadí se stahuje, rozhoduje run.py.

Jak server vypadá (výpisy složek, ověřeno 11. 10. 2026):

  https://opendata.chmi.cz/hydrology/
    now/data/<objID>.json                 aktuální den stanice; během dne se přepisuje
    recent/data/RRRRMMDD_<objID>.json     jeden den jedné stanice, od 1. 1. letošního
                                          roku; soubor za den D vzniká další den
                                          kolem 00:20 UTC a pak se už nemění
    recent/metadata/meta1-RRRRMMDD.json   katalog stanic, nový každý den ve 23:01 UTC
    recent/metadata/meta2-RRRRMMDD.json   číselník ukazatelů, také každý den
    historical/data/<sada>/H_<objID>_<KÓD>_<RRRR>.json
                                          jedna stanice, jedna datová sada, jeden rok
    historical/metadata/meta1.json        historická metadata stanic
    historical/metadata/meta2.json        číselník ukazatelů sekce historical

Složku server ukazuje jako stránku "Index of …": u každého souboru je
odkaz, čas poslední změny (UTC, na minuty) a velikost. Z ní se pozná,
které soubory na serveru jsou a kdy se naposledy změnily (vypis_slozky).

Jak se stahuje jeden soubor (funkce stahni):
  1. Dotaz na server. Když už soubor na disku je, dotaz říká „pošli ho,
     jen když se od té doby změnil“ (hlavička If-Modified-Since).
  2. Když spojení selže nebo je server přetížený, zkusí to znovu, nejvýš
     POKUSY krát, a mezi pokusy chvíli počká.
  3. Obsah musí být platný JSON. Chybovou stránku tak program neuloží.
  4. Soubor se uloží nejdřív pod dočasným jménem (.part). Volající ho
     může zpracovat (run.py ho zapíše do databáze) a teprve když se to
     povede, dostane soubor své pravé jméno. Na disku tak nikdy nezůstane
     napůl stažený soubor ani soubor, který se do databáze nezapsal.

Mezi dvěma dotazy je vždy pauza (PAUZA), aby program server nezahlcoval.
"""

import email.utils    # převod času do tvaru, jaký používají hlavičky HTTP, a zpět
import gzip           # rozbalení odpovědi, kterou server poslal zabalenou
import html           # převod &amp; a podobných zápisů ve stránce na znaky
import http.client    # chyby přenosu (spojení přerušené uprostřed odpovědi)
import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse   # převod %20 a podobných zápisů v odkazech na znaky
import urllib.request # samotné stahování (součást Pythonu, nic se neinstaluje)
import zlib           # chyba poškozených zabalených dat
from datetime import datetime, timezone

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Nastavení
# ---------------------------------------------------------------------------

ADRESA = "https://opendata.chmi.cz/hydrology/"   # musí končit lomítkem
CASOVY_LIMIT = 60          # s: jak dlouho nejvýš čekat na odpověď serveru
POKUSY = 3                 # kolikrát zkusit dotaz, než to program vzdá
CEKANI_MEZI_POKUSY = (3, 10)   # s: čekání před 2. a před 3. pokusem
PAUZA = 0.2                # s: nejmenší rozestup dvou dotazů na server
# Podle tohoto řetězce správce serveru pozná, kdo se ptá (hlavička User-Agent).
IDENTIFIKACE = "private-oder-hydrology/1.0 (studentska prace, VUT FEKT)"

# Kódy odpovědi, po kterých má smysl to zkusit znovu: vypršel čas (408),
# příliš mnoho dotazů (429), chyba nebo přetížení serveru (500, 502, 503, 504).
# Ostatní chyby (třeba 403 = přístup odepřen) se opakováním nespraví.
OPAKOVAT_PRI_KODU = (408, 429, 500, 502, 503, 504)

# Výsledky funkce stahni. Jsou to texty, aby šly rovnou vypsat.
NOVY = "nový"                  # soubor na disku nebyl, teď je
ZMENENY = "změněný"            # soubor na disku byl, server poslal jiný obsah
BEZE_ZMENY = "beze změny"      # server poslal totéž (nebo odpověděl 304)
CHYBI = "na serveru není"      # odpověď 404

# Jména souborů na serveru (regulární výrazy, porovnávají se s celým jménem
# přes fullmatch; \d = číslice, re.ASCII = jen číslice 0–9, ne jiná písma):
#   meta1-20261010.json                     katalog stanic za den
#   meta2-20261010.json                     číselník ukazatelů za den
#   H_0-203-1-294000_DQ_2025.json           historická data: stanice, sada, rok
# Identifikátor stanice může mít v poslední části i písmena (0-203-1-CB110100).
VZOR_METADAT_RECENT = re.compile(r"(meta[12])-(\d{8})\.json", re.ASCII)
VZOR_HISTORICAL = re.compile(r"H_(0-\d+-\d+-[0-9A-Za-z]+)_([A-Z0-9]+)_(\d{4})\.json", re.ASCII)

# Řádek výpisu složky vypadá takhle (odkaz, pak čas změny a velikost):
#   <a href="meta1.json">meta1.json</a>       06-Feb-2026 11:08      154554
# VZOR_ODKAZU najde odkaz a vezme i text za ním, až do konce řádku nebo do
# dalšího odkazu: (?!<a\s) znamená „jen když tu nezačíná další odkaz“.
# VZOR_CASU v tom textu najde čas. Názvy měsíců jsou anglické vždy,
# nezávisle na jazyce systému, proto vlastní tabulka místo strptime.
VZOR_ODKAZU = re.compile(r'<a\s+href="([^"]+)"[^>]*>[^<]*</a>((?:(?!<a\s)[^\n])*)', re.IGNORECASE)
VZOR_CASU = re.compile(r"(\d{1,2})-([A-Za-z]{3})-(\d{4})\s+(\d{1,2}):(\d{2})", re.ASCII)
MESICE = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
          "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}


class ChybaStahovani(Exception):
    """
    Soubor se nepodařilo stáhnout. Atribut sit říká, jestli soubor nepřišel
    ani po POKUSY pokusech kvůli spojení nebo serveru (spojení selhalo,
    vypršel čas, server hlásil svou chybu 5xx nebo přetížení). To se týká
    všech souborů a může se to příště samo spravit; run.py takové chyby
    počítá a po několika za sebou kolo ukončí. sit=False: server odpověděl,
    ale ne použitelným souborem (třeba 403 nebo obsah, který není JSON).
    To se týká jen toho souboru.
    """

    def __init__(self, zprava: str, sit: bool = False):
        super().__init__(zprava)
        self.sit = sit


# ---------------------------------------------------------------------------
# Adresy
# ---------------------------------------------------------------------------

def adresa(*casti: str) -> str:
    """
    Složí adresu na serveru z částí cesty:
      adresa("now", "data", "0-203-1-294000.json")
        -> https://opendata.chmi.cz/hydrology/now/data/0-203-1-294000.json
    Poslední část "" dá lomítko na konci, tedy adresu složky:
      adresa("recent", "metadata", "") -> …/hydrology/recent/metadata/
    ADRESA se čte až při volání, takže ji testy můžou nahradit svým serverem.
    """
    return ADRESA + "/".join(casti)


# ---------------------------------------------------------------------------
# Stažení jednoho souboru
# ---------------------------------------------------------------------------

def stahni(url: str, cil: str, zpracuj=None, cas_na_serveru: datetime | None = None) -> str:
    """
    Stáhne soubor z adresy url a uloží ho na disk jako cil. Vrátí, jak to
    dopadlo: NOVY, ZMENENY, BEZE_ZMENY nebo CHYBI. Když se stáhnout nepodaří,
    vyhodí ChybaStahovani.

    zpracuj: funkce, kterou stahni zavolá s cestou k dočasnému souboru,
      než ho uloží pod pravým jménem (run.py v ní soubor zapíše do
      databáze). Když vyhodí výjimku, dočasný soubor se smaže, cil zůstane,
      jak byl, a výjimka jde dál k volajícímu.
    cas_na_serveru: čas změny souboru z výpisu složky. Použije se, když
      server v odpovědi nepošle hlavičku Last-Modified.

    Soubor na disku dostane čas poslední změny, jaký má na serveru. Podle
    něj se příště pozná, jestli se soubor mezitím změnil.
    """
    existuje = os.path.exists(cil)
    zmeneno_po = _cas_souboru(cil) if existuje else None
    kod, data, posledni_zmena = _dotaz(url, zmeneno_po)
    if kod == 404:
        return CHYBI
    if kod == 304:                        # „od té doby se nezměnil“
        return BEZE_ZMENY

    if cil.lower().endswith(".json"):
        try:
            json.loads(data)              # jen kontrola; rozbor obsahu je práce parseru
        except (ValueError, RecursionError) as chyba:
            raise ChybaStahovani(f"{url}: server poslal obsah, který není platný JSON ({chyba})") from None

    cas = posledni_zmena or cas_na_serveru
    if existuje and _stejny_obsah(cil, data):
        # Server hlavičku If-Modified-Since nevzal v potaz a poslal totéž znovu.
        _nastav_cas(cil, cas)
        return BEZE_ZMENY

    os.makedirs(os.path.dirname(cil) or ".", exist_ok=True)   # složka, když ještě není
    docasny = cil + ".part"
    try:
        with open(docasny, "wb") as soubor:   # "wb" = zápis bajtů tak, jak přišly
            soubor.write(data)
            # Uložit až na disk, ne jen do paměti systému: po výpadku proudu by
            # jinak mohl zůstat soubor s pravým jménem, ale bez obsahu.
            soubor.flush()
            os.fsync(soubor.fileno())
        if zpracuj is not None:
            zpracuj(docasny)
        _nastav_cas(docasny, cas)         # čas ze serveru dostane soubor ještě před přejmenováním
        nahrad_soubor(docasny, cil)       # přejmenování naráz: cil je buď starý, nebo celý nový
    except BaseException:
        # BaseException zachytí i přerušení klávesami Ctrl+C. Dočasný soubor
        # uklidíme a chybu pošleme dál beze změny ("raise" bez argumentu).
        _smaz(docasny)
        raise
    return ZMENENY if existuje else NOVY


def nahrad_soubor(zdroj: str, cil: str) -> None:
    """
    Přejmenuje soubor zdroj na cil; když cil existuje, nahradí ho.
    Na Windows to selže, když má cil zrovna otevřený jiný program (třeba
    antivirus, který nový soubor kontroluje). Proto pár pokusů s krátkou
    pauzou, než se chyba pošle dál.
    """
    for pokus in range(5):
        try:
            os.replace(zdroj, cil)
            return
        except PermissionError:
            if pokus == 4:
                raise
            time.sleep(0.2)


def _dotaz(url: str, zmeneno_po: datetime | None = None) -> tuple:
    """
    Pošle na server dotaz a vrátí trojici (kód, obsah, čas poslední změny):
      (200, bajty, datetime nebo None)   soubor přišel
      (304, None, None)                  nezměnil se od času zmeneno_po
      (404, None, None)                  na serveru není
    Při chybě spojení a při kódech z OPAKOVAT_PRI_KODU to zkusí znovu.
    Když se nepovede ani poslední pokus nebo přijde jiná chyba, vyhodí
    ChybaStahovani.
    """
    hlavicky = {"User-Agent": IDENTIFIKACE, "Accept-Encoding": "gzip"}
    if zmeneno_po is not None:
        # usegmt=True dá tvar "Sat, 11 Oct 2026 15:20:23 GMT", jaký HTTP chce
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
                    data = gzip.decompress(data)       # server poslal obsah zabalený
                return 200, data, _cas_z_hlavicky(odpoved.headers.get("Last-Modified"))
        except urllib.error.HTTPError as chyba:
            # Server odpověděl, ale ne obsahem souboru. HTTPError je zároveň
            # otevřená odpověď; zavřeme ji, ať po ní nezůstane spojení.
            chyba.close()
            if chyba.code == 304:
                return 304, None, None
            if chyba.code == 404:
                return 404, None, None
            if chyba.code not in OPAKOVAT_PRI_KODU:
                raise ChybaStahovani(f"{url}: server odpověděl {chyba.code} {chyba.reason}") from None
            posledni_chyba = f"server odpověděl {chyba.code} {chyba.reason}"
            cekani = max(cekani, _pockat_podle_serveru(chyba.headers))
        except (OSError, http.client.HTTPException, EOFError, zlib.error) as chyba:
            # OSError zahrnuje nedostupný server, vypršený čas, přerušené
            # spojení i chybu šifrování (URLError je jeho podtřída).
            # HTTPException = odpověď skončila uprostřed, EOFError a zlib.error
            # = poškozená zabalená data.
            posledni_chyba = _popis(chyba)
        if pokus < POKUSY:
            log.warning("%s: pokus %d se nepovedl (%s), další za %d s", url, pokus, posledni_chyba, cekani)
            time.sleep(cekani)
    raise ChybaStahovani(f"{url}: nepodařilo se stáhnout ani na {POKUSY}. pokus ({posledni_chyba})", sit=True)


# Kdy odešel poslední dotaz. time.monotonic() jsou sekundy od libovolného
# počátku, které jdou jen dopředu (nevadí jim změna hodin v systému).
_posledni_dotaz = 0.0


def _pockej() -> None:
    """Počká, aby od posledního dotazu uběhlo aspoň PAUZA sekund."""
    global _posledni_dotaz          # měníme proměnnou modulu, ne místní
    zbyva = _posledni_dotaz + PAUZA - time.monotonic()
    if zbyva > 0:
        time.sleep(zbyva)
    _posledni_dotaz = time.monotonic()


def _pockat_podle_serveru(hlavicky) -> int:
    """
    Přetížený server může v hlavičce Retry-After říct, za kolik sekund
    se má dotaz zopakovat. Vrátí to číslo (nejvýš 120), jinak 0.
    """
    hodnota = ((hlavicky or {}).get("Retry-After") or "").strip()
    # isascii: isdigit by pustil i znaky jako "²", které int() nepřevede
    return min(int(hodnota), 120) if hodnota.isascii() and hodnota.isdigit() else 0


def _popis(chyba: Exception) -> str:
    """Krátký text chyby spojení. URLError nese skutečnou příčinu v atributu reason."""
    if isinstance(chyba, urllib.error.URLError):
        return str(chyba.reason)
    return str(chyba) or type(chyba).__name__


def _cas_z_hlavicky(text: str | None) -> datetime | None:
    """Převede hlavičku Last-Modified ("Fri, 02 Oct 2026 15:20:23 GMT") na čas. Vadnou přeskočí."""
    if not text:
        return None
    try:
        cas = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if cas.tzinfo is None:                 # hlavička bez časového pásma: HTTP myslí GMT
        cas = cas.replace(tzinfo=timezone.utc)
    return cas


def _cas_souboru(cesta: str) -> datetime:
    """Čas poslední změny souboru na disku v UTC, na celé sekundy."""
    return datetime.fromtimestamp(int(os.path.getmtime(cesta)), timezone.utc)


def _nastav_cas(cesta: str, cas: datetime | None) -> None:
    """Nastaví souboru čas poslední změny (ten, který má soubor na serveru)."""
    if cas is not None:
        os.utime(cesta, (time.time(), cas.timestamp()))   # (čas přístupu, čas změny)


def _stejny_obsah(cesta: str, data: bytes) -> bool:
    """Má soubor na disku přesně tyto bajty?"""
    if os.path.getsize(cesta) != len(data):          # různá velikost: rovnou ne
        return False
    with open(cesta, "rb") as soubor:
        return soubor.read() == data


def _smaz(cesta: str) -> None:
    """Smaže soubor; když to nejde (už neexistuje), nevadí."""
    try:
        os.remove(cesta)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Výpis složky
# ---------------------------------------------------------------------------

def vypis_slozky(url: str) -> dict:
    """
    Stáhne stránku se seznamem souborů složky (url končí lomítkem) a vrátí
    slovník {jméno souboru: čas poslední změny}. Čas je v UTC na minuty,
    nebo None, když ho ve výpisu nenajde. Podsložky a odkaz "../" vynechá.
    """
    kod, data, _ = _dotaz(url)
    if kod != 200:
        raise ChybaStahovani(f"{url}: výpis složky nejde stáhnout (server odpověděl {kod})")
    text = data.decode("utf-8", errors="replace")    # nečitelný znak nahradí, místo aby spadl
    polozky = {}
    for odkaz, zbytek_radku in VZOR_ODKAZU.findall(text):
        if odkaz.endswith("/") or odkaz.startswith("?"):
            continue                     # podsložka, "../" nebo odkaz na řazení výpisu
        # Odkaz může být zapsaný s %xx nebo &amp; a může obsahovat i cestu;
        # bereme jen jméno souboru za posledním lomítkem.
        jmeno = html.unescape(urllib.parse.unquote(odkaz)).rsplit("/", 1)[-1]
        polozky[jmeno] = _cas_ve_vypisu(zbytek_radku)
    return polozky


def _cas_ve_vypisu(text: str) -> datetime | None:
    """Najde v textu čas ve tvaru 06-Feb-2026 11:08 a vrátí ho v UTC. Jinak None."""
    shoda = VZOR_CASU.search(text)
    if shoda is None:
        return None
    den, mesic, rok, hodina, minuta = shoda.groups()
    if mesic.lower() not in MESICE:
        return None
    try:
        return datetime(int(rok), MESICE[mesic.lower()], int(den), int(hodina), int(minuta), tzinfo=timezone.utc)
    except ValueError:                   # neexistující datum, třeba 31-Feb
        return None


def nejnovejsi_metadata(polozky: dict) -> dict:
    """
    Z výpisu složky recent/metadata vybere nejnovější katalog a číselník:
    {"meta1": "meta1-20261010.json", "meta2": "meta2-20261010.json"}.
    Datum je v názvu ve tvaru RRRRMMDD, takže nejnovější je největší text.
    """
    nejnovejsi = {}                      # druh -> (datum, jméno)
    for jmeno in polozky:
        shoda = VZOR_METADAT_RECENT.fullmatch(jmeno)
        if shoda:
            druh, datum = shoda.groups()
            if druh not in nejnovejsi or datum > nejnovejsi[druh][0]:
                nejnovejsi[druh] = (datum, jmeno)
    return {druh: jmeno for druh, (_, jmeno) in nejnovejsi.items()}


def soubory_stanic(polozky: dict, stanice) -> list[tuple]:
    """
    Z výpisu složky historických dat vybere soubory zadaných stanic.
    Vrátí seřazený seznam n-tic (jméno, stanice, rok, čas změny).
    """
    vybrane = []
    for jmeno, cas in polozky.items():
        shoda = VZOR_HISTORICAL.fullmatch(jmeno)
        if shoda and shoda.group(1) in stanice:
            vybrane.append((jmeno, shoda.group(1), int(shoda.group(3)), cas))
    return sorted(vybrane)
