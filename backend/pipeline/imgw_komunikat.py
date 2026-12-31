# Předpovědi vodních stavů IMGW z denního hydrologického komunikátu (PDF, 6:00 UTC + 1 až 3 dny).
# Ukládá se do forecast pod ukazatelem H_F, nejdřív zápis do DB a pak soubor na disk.
# Starší měsíční archivy (od 01/2021): python -m backend.pipeline.run --jen-imgw --imgw-predpovedi 2021-2027

import io
import logging
import os
import re
import tarfile
import zlib
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import NamedTuple

from backend.pipeline import fetch, imgw_archiv, load, parse

log = logging.getLogger(__name__)

ADRESA = "https://danepubliczne.imgw.pl/datastore/getfiledown/Oper/biuletynhydrologiczny/codzienny/"
ADRESA_ARCHIVU = "https://danepubliczne.imgw.pl/datastore/getfiledown/Arch/biuletynhydrologiczny/codzienny/"
PRVNI_MESIC_ARCHIVU = (2021, 1)
KOMUNIKATY = "komunikaty"
UKAZATEL = "H_F"
HODINA_STAVU = 6                       # UTC
DNI_NA_SERVERU = 7                     # poslední dny ve složce Oper, starší jen v měsíčním archivu
VYCHAZI_OD = 8                         # UTC, dřív se dnešní komunikát nehledá
ARCHIV_PO_DNECH = 9                    # komunikát se v měsíčním archivu objeví asi osm dní po vydání
KONTROLA_PO = timedelta(minutes=55)    # i když se kolo IMGW spouští po deseti minutách
KONTROLA_ARCHIVU_PO = timedelta(hours=23)
SOUBOR_KONTROLY = "posledni_kontrola.txt"
SOUBOR_KONTROLY_ARCHIVU = "posledni_kontrola_archivu.txt"
ROZSAH_STAVU = (-200, 1500)            # cm, pojistka proti špatně přečtenému sloupci

# stanice tabulky povodí Odry v komunikátu -> kód IMGW (ověřeno porovnáním stavů v 6:00 UTC s telemetrií)
STANICE = {
    "CHAŁUPKI": "149180020",
    "RACIBÓRZ MIEDONIA": "150180060",
    "KOŹLE": "150180030",
    "KRAPKOWICE": "150170240",
    "OPOLE GROSZOWICE": "150170290",
    "UJŚCIE NYSY KŁODZKIEJ": "150170130",
    "TRESTNO": "151170030",
    "BRZEG DOLNY": "151160170",
    "MALCZYCE": "151160150",
    "ŚCINAWA": "151160130",
    "GŁOGÓW": "151160060",
    "NOWA SÓL": "151150150",
    "POŁĘCKO": "152140130",
    "SŁUBICE": "152140050",
    "GOZDOWICE": "152140020",
    "WIDUCHOWA": "153140020",
    "SZCZECIN MOST DŁUGI": "153140050",
    "KŁODZKO": "150160180",
    "SKOROGOSZCZ": "150170140",
    "JARNOŁTÓW": "151160190",
    "PIĄTNICA": "151160100",
    "OSETNO": "151160140",
    "ŻAGAŃ": "151150080",
    "ZGORZELEC": "151140060",
    "GUBIN": "151140010",
    "SIERADZ": "151180080",
    "SŁAWSK": "152180050",
    "POZNAŃ MOST ROCHA": "152160140",
    "SKWIERZYNA": "152150110",
    "GORZÓW WIELKOPOLSKI": "152150040",
    "PIWONICE": "151180020",
    "NOWE DREZDENKO": "152150190",
}

VZOR_DATA = re.compile(r"(\d{1,2})[. ]+(\d{1,2})[. ]+(\d{4})", re.ASCII)   # výjimečně i 5 06 2022
VZOR_PLATNOSTI = re.compile(r"na\s+godz\.?\s*\d{1,2}[:.]\d{2}", re.ASCII)
VZOR_CISLA = re.compile(r"-?\d+(?:[.,]\d+)?", re.ASCII)
NADPIS_TABULKY = "W DORZECZU ODRY"
KONEC_TABULKY = ("STANY WODY", "NAPEŁNIENIE")

# hodnoty jsou zarovnané vpravo pod data hlavičky, šířky znaků podle Arialu v násobcích velikosti písma
SIRKY_ZNAKU = {**dict.fromkeys("0123456789", 0.556), **dict.fromkeys("., ", 0.278), "-": 0.333}
ODCHYLKA_SLOUPCE = 0.25                # část vzdálenosti sloupců, o kterou může být hodnota vedle
SLOUPEC_STAVU = -2.6                   # vodní stav je o 2,6 sloupce vlevo od první předpovědi

SQL_SMAZ = "DELETE FROM forecast WHERE station_id = ? AND tscon_id = ? AND origin_ts = ?"


class Kus(NamedTuple):
    """Kus textu na stránce, x a y je levý dolní roh v bodech (y roste nahoru)."""
    x: float
    y: float
    velikost: float
    text: str

    @property
    def pravy_okraj(self) -> float:
        return self.x + self.velikost * sum(SIRKY_ZNAKU.get(znak, 0.556) for znak in self.text)


class Komunikat(NamedTuple):
    den: date
    stavy: dict             # {číslo stanice: vodní stav v 6:00 UTC (cm) nebo None}
    predpovedi: dict        # {číslo stanice: {den: vodní stav v 6:00 UTC (cm)}}
    nezname: list           # jména stanic, které nejsou ve STANICE


# Čtení PDF

# soubor je cesta nebo otevřený stream (člen TAR), jmeno nese datum komunikátu
def precti(soubor, jmeno: str, zdroj: str | None = None) -> Komunikat:
    zdroj = zdroj or jmeno
    import pypdf   # až tady, bez knihovny funguje zbytek stahování
    try:
        for strana in pypdf.PdfReader(soubor).pages:
            radky = _radky(kusy_textu(strana))
            nadpis = next((i for i, radek in enumerate(radky) if NADPIS_TABULKY in _text(radek)), None)
            if nadpis is not None:
                break
        else:
            nadpis = None
    except (pypdf.errors.PyPdfError, zlib.error, ValueError, KeyError, TypeError, AttributeError, IndexError) as chyba:
        raise parse.ChybaFormatu(f"{zdroj}: PDF nejde přečíst ({chyba})") from chyba
    if nadpis is None:
        raise parse.ChybaFormatu(f"{zdroj}: v komunikátu není tabulka stanic v povodí Odry")
    # den ze jména souboru se použije, jen když datum v textu nejde přečíst (jednou v něm byl měsíc slovem)
    return _tabulka(radky[nadpis + 1:], zdroj, den_komunikatu(jmeno))


# pypdf vrací polohu a text zvlášť (operand_pred před Tj/TJ, text_kusu po uzavření bloku)
def kusy_textu(strana) -> list[Kus]:
    kusy, polohy = [], []

    def operand_pred(operator, operandy, cm, tm):
        if operator == b"BT":
            polohy.clear()
        elif operator in (b"Tj", b"TJ"):
            polohy.append((tm[4] * cm[0] + tm[5] * cm[2] + cm[4], tm[4] * cm[1] + tm[5] * cm[3] + cm[5]))

    def text_kusu(text, cm, tm, pismo, velikost):
        if polohy and text.strip():
            kusy.append(Kus(*polohy[0], velikost, " ".join(text.split())))
            polohy.clear()

    strana.extract_text(visitor_operand_before=operand_pred, visitor_text=text_kusu)
    return kusy


# řádky shora dolů, v řádku zleva doprava (kusy jednoho řádku se můžou lišit o zlomek bodu)
def _radky(kusy: list[Kus]) -> list[list[Kus]]:
    radky = []
    for kus in sorted(kusy, key=lambda k: -k.y):
        if radky and radky[-1][0].y - kus.y <= kus.velikost / 2:
            radky[-1].append(kus)
        else:
            radky.append([kus])
    return [sorted(radek) for radek in radky]


def _text(radek: list[Kus]) -> str:
    return " ".join(kus.text for kus in radek)


def _datum(shoda: re.Match, zdroj: str) -> date:
    den, mesic, rok = map(int, shoda.groups())
    try:
        return date(rok, mesic, den)
    except ValueError:
        raise parse.ChybaFormatu(f"{zdroj}: datum {shoda.group(0)!r} neexistuje") from None


def _tabulka(radky: list[list[Kus]], zdroj: str, den_ze_jmena: date | None) -> Komunikat:
    den, sloupce, stavy, predpovedi, nezname = None, None, {}, {}, []
    for radek in radky:
        text = _text(radek)
        if den is None:
            if VZOR_PLATNOSTI.search(text):
                datum = VZOR_DATA.search(text)
                den = _datum(datum, zdroj) if datum else den_ze_jmena
            continue
        if sloupce is None:
            sloupce = _sloupce(radek, den, zdroj)
            continue
        if any(konec in text for konec in KONEC_TABULKY):
            break
        if len(radek) < 3:
            continue
        nazev = " ".join(re.sub(r"[^\w]+", " ", radek[1].text.upper()).split())
        cislo = STANICE.get(nazev)
        if cislo is None:
            nezname.append(radek[1].text)
            continue
        stavy[cislo], hodnoty = _hodnoty(radek[2:], sloupce, f"{zdroj}, stanice {radek[1].text}")
        if hodnoty:
            predpovedi[cislo] = hodnoty
    if den is None or sloupce is None:
        raise parse.ChybaFormatu(f"{zdroj}: v tabulce povodí Odry chybí datum komunikátu nebo dny předpovědi")
    if not stavy:
        raise parse.ChybaFormatu(f"{zdroj}: v tabulce povodí Odry není žádná známá stanice "
                                 f"({', '.join(nezname[:3]) or 'tabulka je prázdná'})")
    return Komunikat(den, stavy, predpovedi, nezname)


# pravé okraje sloupců předpovědi [(x, den)], nebo None když v řádku nejsou jen data
def _sloupce(radek: list[Kus], den: date, zdroj: str) -> list[tuple[float, date]] | None:
    data = [VZOR_DATA.fullmatch(kus.text) for kus in radek]
    if len(radek) < 2 or not all(data):
        return None
    sloupce = [(kus.pravy_okraj, _datum(datum, zdroj)) for kus, datum in zip(radek, data)]
    if sloupce[1][0] - sloupce[0][0] <= 0:
        return None
    ocekavane = [den + timedelta(days=i) for i in range(1, len(sloupce) + 1)]
    if [d for _, d in sloupce] != ocekavane:
        # IMGW občas nechá v hlavičce jiné datum, sloupce ale jdou vždy po dnech od zítřka
        log.warning("%s: dny předpovědi v hlavičce (%s) nenavazují na den komunikátu %s, berou se podle pořadí",
                    zdroj, ", ".join(d.isoformat() for _, d in sloupce), den.isoformat())
        sloupce = [(x, d) for (x, _), d in zip(sloupce, ocekavane)]
    return sloupce


def _hodnoty(kusy: list[Kus], sloupce: list[tuple[float, date]], kde: str) -> tuple[float | None, dict]:
    prvni, roztec = sloupce[0][0], sloupce[1][0] - sloupce[0][0]
    stav, predpoved = None, {}
    for kus in kusy:
        if not VZOR_CISLA.fullmatch(kus.text):
            continue
        poloha = (kus.pravy_okraj - prvni) / roztec
        hodnota = float(kus.text.replace(",", "."))
        poradi = round(poloha)
        if abs(poloha - SLOUPEC_STAVU) <= ODCHYLKA_SLOUPCE:
            stav = hodnota
        elif 0 <= poradi < len(sloupce) and abs(poloha - poradi) <= ODCHYLKA_SLOUPCE:
            if not ROZSAH_STAVU[0] <= hodnota <= ROZSAH_STAVU[1]:
                log.warning("%s: předpověď %s cm je mimo rozsah, nezapíše se", kde, kus.text)
                continue
            predpoved[sloupce[poradi][1]] = hodnota
    return stav, predpoved


# Zápis do databáze

def _cas(den: date) -> str:
    return f"{den.isoformat()}T{HODINA_STAVU:02d}:00:00Z"


def _zapis_do_transakce(spojeni, komunikat: Komunikat, stanice) -> tuple[int, int]:
    pocatek = _cas(komunikat.den)
    radky = [{"station_id": parse.PREDPONA_IMGW + cislo, "tscon_id": UKAZATEL, "origin_ts": pocatek,
              "ts": _cas(den), "value": hodnota}
             for cislo, hodnoty in komunikat.predpovedi.items() if cislo in stanice
             for den, hodnota in hodnoty.items()]
    spojeni.executemany(SQL_SMAZ, [(parse.PREDPONA_IMGW + cislo, UKAZATEL, pocatek)
                                   for cislo in komunikat.stavy if cislo in stanice])
    spojeni.executemany(load.SQL_PREDPOVED, radky)
    return len({radek["station_id"] for radek in radky}), len(radky)


# zapíše předpovědi pro zadané stanice (novější vydání téhož dne přepíše starší), vrací (stanic, hodnot)
def zapis(spojeni, komunikat: Komunikat, stanice) -> tuple[int, int]:
    with spojeni:
        return _zapis_do_transakce(spojeni, komunikat, stanice)


# zapíše komunikát (PDF) nebo měsíční archiv (TAR), volá pipeline i load.py
def zapis_soubor(spojeni, cesta: str, stanice, jmeno: str | None = None) -> str:
    jmeno = jmeno or os.path.basename(cesta)
    problemy = imgw_archiv.chybi_ukazatele(spojeni, {UKAZATEL: "CM"})
    if problemy:
        raise load.NesouladSDatabazi("soubor se nezapsal: " + "; ".join(problemy))
    if parse.druh_archivu_imgw(jmeno) == "imgw_komunikaty":
        return _zapis_archivu(spojeni, cesta, stanice, jmeno)
    komunikat = precti(cesta, jmeno)
    _varuj_nezname(jmeno, komunikat.nezname)
    stanic, hodnot = zapis(spojeni, komunikat, stanice)
    return f"předpověď stavů u stanic: {stanic}, hodnot: {hodnot}" if hodnot else "bez předpovědi pro povodí Odry"


def _zapis_archivu(spojeni, cesta: str, stanice, jmeno: str) -> str:
    nactene, vadne, nezname = [], [], []
    try:
        with tarfile.open(cesta) as archiv:
            clenove = [(den, clen) for clen in archiv.getmembers()
                       if clen.isfile() and (den := den_komunikatu(clen.name)) is not None]
            # opravené vydání ("aktualizacja") až po původním, při více opravách podle jména
            clenove.sort(key=lambda c: (c[0], _je_oprava(c[1].name), c[1].name))
            for _, clen in clenove:
                kde = f"{jmeno}, {os.path.basename(clen.name)}"
                try:
                    komunikat = precti(io.BytesIO(archiv.extractfile(clen).read()), clen.name, kde)
                except parse.ChybaFormatu as chyba:
                    vadne.append(str(chyba))
                    continue
                nezname += komunikat.nezname
                nactene.append(komunikat)
    except (tarfile.TarError, EOFError) as chyba:
        raise parse.ChybaFormatu(f"{jmeno}: archiv TAR je poškozený nebo neúplný ({chyba})") from chyba
    if vadne and not nactene:
        raise parse.ChybaFormatu(f"{jmeno}: žádný komunikát v archivu nejde přečíst (první: {vadne[0]})")
    dni = hodnot = 0
    se_stanicemi = Counter()
    with spojeni:
        for komunikat in nactene:
            stanic, zapsano = _zapis_do_transakce(spojeni, komunikat, stanice)
            dni += 1
            hodnot += zapsano
            se_stanicemi[stanic > 0] += 1
    if vadne:
        log.warning("%s: komunikátů, které nejdou přečíst: %d (první: %s)", jmeno, len(vadne), vadne[0])
    _varuj_nezname(jmeno, nezname)
    return f"komunikátů: {dni}, z toho s předpovědí pro povodí Odry: {se_stanicemi[True]}, hodnot: {hodnot}"


def _varuj_nezname(jmeno: str, nezname: list) -> None:
    if nezname:
        log.warning("%s: stanice v tabulce povodí Odry, které program nezná, se přeskočily: %s (doplňte je do STANICE "
                    "v imgw_komunikat.py)", jmeno, ", ".join(sorted(set(nezname))))


# Jména a cesty souborů

def jmeno_komunikatu(den: date) -> str:
    return f"BIULETYN_CODZIENNY_{den:%Y%m%d}.pdf"


def cesta_komunikatu(s: dict, den: date) -> str:
    return os.path.join(s["imgw_komunikaty"], f"{den:%Y-%m}", jmeno_komunikatu(den))


def jmeno_archivu(rok: int, mesic: int) -> str:
    return f"codzienny_{rok}-{mesic:02d}.tar"


def adresa_archivu(rok: int, mesic: int) -> str:
    return f"{ADRESA_ARCHIVU}{rok}/{jmeno_archivu(rok, mesic)}"


def cesta_archivu(s: dict, rok: int, mesic: int) -> str:
    return os.path.join(s["imgw_archiv"], KOMUNIKATY, str(imgw_archiv.hydrologicky_rok(date(rok, mesic, 1))),
                        jmeno_archivu(rok, mesic))


def den_komunikatu(jmeno: str) -> date | None:
    shoda = parse.VZOR_KOMUNIKAT_IMGW.fullmatch(jmeno.replace("\\", "/").rsplit("/", 1)[-1])
    if shoda is None:
        return None
    try:
        return date(*(int(cast) for cast in shoda.groups()[:3]))
    except ValueError:
        return None


def _je_oprava(jmeno: str) -> bool:
    shoda = parse.VZOR_KOMUNIKAT_IMGW.fullmatch(jmeno.replace("\\", "/").rsplit("/", 1)[-1])
    return bool(shoda and shoda.group(4))


def dny_na_disku(s: dict) -> set[date]:
    dny = set()
    for _, _, jmena in os.walk(s["imgw_komunikaty"]):
        dny.update(den for den in map(den_komunikatu, jmena) if den is not None)
    return dny


# Stahování

# max jednou za hodinu stáhne chybějící komunikáty za posledních 7 dní, jednou denně doplní starší z archivu
def krok(prubeh, ted: datetime) -> None:
    slozka = prubeh.s["imgw_komunikaty"]
    chybi = chybejici_dny(prubeh.s, ted)
    if chybi and _je_cas(os.path.join(slozka, SOUBOR_KONTROLY), KONTROLA_PO, ted):
        stanice = _pripraveno(prubeh)
        if not stanice:
            return
        chyb = prubeh.chyb
        for den in chybi:
            stahni_den(prubeh, den, stanice)
        if prubeh.chyb == chyb:
            _zapis_kontrolu(os.path.join(slozka, SOUBOR_KONTROLY), ted)
    mesice = mesice_k_doplneni(prubeh.s, ted)
    if mesice and _je_cas(os.path.join(slozka, SOUBOR_KONTROLY_ARCHIVU), KONTROLA_ARCHIVU_PO, ted):
        stanice = _pripraveno(prubeh)
        if not stanice:
            return
        chyb = prubeh.chyb
        for rok, mesic in mesice:
            stahni_mesic(prubeh, rok, mesic, stanice)
        if prubeh.chyb == chyb:
            _zapis_kontrolu(os.path.join(slozka, SOUBOR_KONTROLY_ARCHIVU), ted)


# vrátí stanice ze seznamu v DB, nebo None při chybějící knihovně či číselníku
def _pripraveno(prubeh) -> set[str] | None:
    try:
        import pypdf   # noqa: F401
    except ImportError:
        log.warning("IMGW předpovědi se nestahují, chybí knihovna pypdf. Nainstalujte ji: "
                    "python -m pip install -r requirements.txt")
        return None
    if imgw_archiv.chybi_ukazatele(prubeh.spojeni, {UKAZATEL: "CM"}):
        log.warning("IMGW předpovědi se zatím nestahují, v databázi chybí číselník ukazatelů ČHMÚ (stáhne ho hodinové "
                    "kolo)")
        return None
    return imgw_archiv.stanice_archivu(prubeh, zkouska=False, hlasit=False)


def chybejici_dny(s: dict, ted: datetime) -> list[date]:
    dnes = ted.astimezone(timezone.utc).date()
    posledni = dnes if ted.astimezone(timezone.utc).hour >= VYCHAZI_OD else dnes - timedelta(days=1)
    dny = [dnes - timedelta(days=i) for i in range(DNI_NA_SERVERU - 1, -1, -1)]
    return [den for den in dny if den <= posledni and not os.path.exists(cesta_komunikatu(s, den))]


def stahni_den(prubeh, den: date, stanice: set[str]) -> str:
    jmeno = jmeno_komunikatu(den)
    stav = prubeh.stahni(ADRESA + jmeno, cesta_komunikatu(prubeh.s, den),
                         zpracovani=lambda docasny: zapis_soubor(prubeh.spojeni, docasny, stanice, jmeno))
    if stav in (fetch.NOVY, fetch.ZMENENY):
        log.info("IMGW komunikát %s: %s", den.isoformat(), prubeh.posledni_hlaseni)
    return stav


# měsíce s chybějícími dny před posledním týdnem (včetně mezery mezi posledním neúplným TARem a prvními PDF)
def mesice_k_doplneni(s: dict, ted: datetime) -> list[tuple[int, int]]:
    na_disku = dny_na_disku(s)
    konec_archivu = _posledni_den_v_archivech(s)
    if not na_disku and konec_archivu is None:
        return []
    dnes = ted.astimezone(timezone.utc).date()
    mez = dnes - timedelta(days=ARCHIV_PO_DNECH)
    v_archivu = {}
    mesice = []
    starty = []
    if na_disku:
        starty.append(min(na_disku))
    if konec_archivu is not None:
        # kdyby poslední TAR končil před prvním jednotlivým PDF, doplníme i mezeru mezi nimi
        dalsi = konec_archivu + timedelta(days=1)
        if not na_disku or dalsi < min(na_disku):
            starty.append(dalsi)
    den = min(starty)
    while den <= mez:
        mesic = (den.year, den.month)
        if den not in na_disku and mesic not in mesice:
            if mesic not in v_archivu:
                v_archivu[mesic] = _dny_v_archivu(cesta_archivu(s, *mesic))
            if den > max(v_archivu[mesic], default=date.min):
                mesice.append(mesic)
        den += timedelta(days=1)
    return mesice


def _posledni_den_v_archivech(s: dict) -> date | None:
    slozka = os.path.join(s["imgw_archiv"], KOMUNIKATY)
    if not os.path.isdir(slozka):
        return None
    archivy = []
    for koren, _, jmena in os.walk(slozka):
        for jmeno in jmena:
            shoda = parse.VZOR_KOMUNIKATY_IMGW.fullmatch(jmeno)
            if shoda is not None:
                archivy.append(((int(shoda.group(1)), int(shoda.group(2))), os.path.join(koren, jmeno)))
    if not archivy:
        return None
    _, posledni = max(archivy)
    dny = _dny_v_archivu(posledni)
    return max(dny) if dny else None


def _dny_v_archivu(cesta: str) -> set[date]:
    try:
        with tarfile.open(cesta) as archiv:
            return {den for den in map(den_komunikatu, archiv.getnames()) if den is not None}
    except (OSError, tarfile.TarError, EOFError):
        return set()


def stahni_mesic(prubeh, rok: int, mesic: int, stanice: set[str]) -> str:
    jmeno = jmeno_archivu(rok, mesic)
    stav = prubeh.stahni(adresa_archivu(rok, mesic), cesta_archivu(prubeh.s, rok, mesic),
                         zpracovani=lambda docasny: zapis_soubor(prubeh.spojeni, docasny, stanice, jmeno))
    if stav in (fetch.NOVY, fetch.ZMENENY):
        log.info("IMGW archiv komunikátů %s: %s", jmeno, prubeh.posledni_hlaseni)
    return stav


# volba --imgw-predpovedi: měsíční archivy za hydrologické roky (od, do)
def stahni_archiv(prubeh, obdobi: tuple[int, int], ted: datetime, hlidac) -> None:
    stanice = _pripraveno(prubeh)
    if not stanice:
        prubeh.chyba("IMGW archiv předpovědí se nestáhne (důvod je výš)")
        return
    dnes = ted.astimezone(timezone.utc).date()
    pocty, bez_archivu = Counter(), []
    for rok in range(obdobi[0], obdobi[1] + 1):
        for mesic in imgw_archiv.mesice_roku(rok):
            if not PRVNI_MESIC_ARCHIVU <= mesic <= (dnes.year, dnes.month):
                continue
            hlidac.kdyz_je_cas()
            if _je_uplny(cesta_archivu(prubeh.s, *mesic), mesic):
                pocty[imgw_archiv.UZ_STAZENO] += 1
                continue
            stav = stahni_mesic(prubeh, *mesic, stanice)
            pocty[stav] += 1
            if stav == fetch.CHYBI:
                bez_archivu.append(f"{mesic[0]}-{mesic[1]:02d}")
    log.info("IMGW archiv předpovědí za hydrologické roky %d až %d: %s", *obdobi,
             ", ".join(f"{stav}: {pocet}" for stav, pocet in sorted(pocty.items())) or "nic")
    if bez_archivu:
        log.info("IMGW archiv předpovědí: na serveru zatím není %s", ", ".join(bez_archivu))


# archiv je úplný, jakmile obsahuje poslední den měsíce
def _je_uplny(cesta: str, mesic: tuple[int, int]) -> bool:
    posledni = date(mesic[0] + mesic[1] // 12, mesic[1] % 12 + 1, 1) - timedelta(days=1)
    return posledni in _dny_v_archivu(cesta)


def _je_cas(znacka: str, po: timedelta, ted: datetime) -> bool:
    minule = imgw_archiv.cas_kontroly(znacka)
    return minule is None or not minule <= ted < minule + po


def _zapis_kontrolu(znacka: str, ted: datetime) -> None:
    os.makedirs(os.path.dirname(znacka), exist_ok=True)
    fetch.zapis_naraz(znacka, f"{ted.astimezone(timezone.utc):%Y-%m-%dT%H:%M:%SZ}\n".encode("ascii"))
