# Čtení z databáze pro webové API: stanice s aktuálním stavem, detail stanice,
# časové řady a předpovědi. Jen čte. Na FastAPI nezávisí (HTTP řeší api.py),
# takže jde použít i z testů nebo z notebooku.

import math
import os
import re
import sqlite3
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from backend import db

# Povodí II. řádu zájmového území (vymezení, kapitola 2.2 práce).
POVODI = {
    "2-01": "Odra po Opavu",
    "2-02": "Opava a Odra od Opavy po Ostravici",
    "2-03": "Ostravice a Odra od Ostravice po Olši a Olše",
    "2-04": "Lužická Nisa a povodí polských přítoků Odry v ČR",
}

# Web se ptá na veličinu, ne na kód ukazatele ČHMÚ. Ukazatel vybere server.
VELICINY = {"H": "Vodní stav", "Q": "Průtok", "T": "Teplota vody"}
PROVOZNI = {"H": "H", "Q": "Q", "T": "TH"}       # veličina -> ukazatel z now a recent (10 min)

KROKY = ("puvodni", "hodina", "den", "mesic")     # od nejjemnějšího

# Řady měření, ze kterých se skládá graf: ukazatel -> (veličina, vlastní krok, ověřeno).
# Data z now a recent nejsou validovaná, data z historical ano (kvalita-dat A4, A10).
RADY = {
    "H": ("H", "puvodni", False),
    "HH": ("H", "hodina", True),
    "HD": ("H", "den", True),
    "Q": ("Q", "puvodni", False),
    "QH": ("Q", "hodina", True),
    "QD": ("Q", "den", True),
    "QM": ("Q", "mesic", True),
    "TH": ("T", "puvodni", False),
    "TD": ("T", "den", True),
    "TM": ("T", "mesic", True),
}

# Klíč období pro GROUP BY. Časy jsou v UTC a mají vždy tvar 2026-10-18T15:10:00Z,
# začátek hodiny, dne nebo měsíce je tedy začátek textu.
KLIC_OBDOBI = {
    "hodina": "substr(ts, 1, 13) || ':00:00Z'",
    "den": "substr(ts, 1, 10) || 'T00:00:00Z'",
    "mesic": "substr(ts, 1, 7) || '-01T00:00:00Z'",
}
DELKA_KLICE = {"hodina": 13, "den": 10, "mesic": 7}

# Výchozí délka okna podle kroku nejnovější řady: týden jako graf na HPPS, u stanic,
# které mají jen průměry (třeba teplota jen z historical), delší.
VYCHOZI_OKNA = {
    "puvodni": timedelta(days=7),
    "hodina": timedelta(days=30),
    "den": timedelta(days=365),
    "mesic": timedelta(days=3653),
}
MAX_BODU = 10_000                         # víc bodů graf nevyužije, jen by se stránka sekala
STARI_DAT = timedelta(hours=6)            # o tolik starší měření než nejnovější v území = stanice nehlásí
TENDENCE_ZA = timedelta(hours=3)          # tendence je změna za 3 hodiny (HPPS)
TENDENCE_ROZPTYL = timedelta(minutes=30)  # hodnota „před 3 hodinami“ smí být o tolik starší (výpadek)

FORMAT_CASU = "%Y-%m-%dT%H:%M:%SZ"

# Čas v adrese dotazu: datum, nebo datum a čas (sekundy a jejich zlomky smí chybět),
# případně Z nebo posun. Mezera místo + u posunu: znak + v adrese znamená mezeru,
# takže z ...T15:10+02:00 dorazí ...T15:10 02:00. Pevný tvar: Python 3.10 a 3.13
# by jinak přijímaly různé zápisy.
TVAR_CASU = re.compile(r"(\d{4}-\d{2}-\d{2})(?:[Tt ](\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)([Zz]|[+\- ]\d{2}:\d{2})?)?")

STAVY = {
    "bez_dat": "Bez aktuálních dat",
    "bez_limitu": "Limity neuvedeny",
    "sucho": "Sucho",
    "normalni": "Normální stav",
    "spa1": "1. SPA – bdělost",
    "spa2": "2. SPA – pohotovost",
    "spa3": "3. SPA – ohrožení",
    "extremni": "3. SPA – extrémní povodeň",
}

TENDENCE = {
    "rychle_klesajici": "rychle klesající",
    "klesajici": "klesající",
    "setrvaly": "setrvalý stav",
    "stoupajici": "stoupající",
    "rychle_stoupajici": "rychle stoupající",
}

SLOUPCE_STANICE = """
    station_id, dbc, name, stream, lat, lon, spa_typ, area_km2, hlgp4, chp_2, source_created,
    EXISTS (SELECT 1 FROM forecast f WHERE f.station_id = s.station_id)
"""


class DatabazeNedostupna(Exception):
    pass                                       # soubor chybí nebo má jinou stavbu; API odpoví 503


class ChybaParametru(ValueError):
    pass                                       # nesmyslný dotaz (čas, rozsah, moc bodů); API odpoví 422


# ---------------------------------------------------------------------------
# Připojení a časy
# ---------------------------------------------------------------------------

def otevri_pro_cteni(cesta: str) -> sqlite3.Connection:
    if not os.path.isfile(cesta):
        raise DatabazeNedostupna(f"databáze {cesta} neexistuje (vytvoří ji stahování, navod-stahovani.md)")

    # mode=ro: API databázi nezmění ani omylem. isolation_level=None: transakci řídí jen
    # BEGIN níž, Python sám žádnou nezačíná. check_same_thread: FastAPI smí spojení otevřít
    # v jiném vlákně, než ve kterém ho použije; slouží ale vždy jen jednomu požadavku.
    # absolute(), ne resolve(): to by na Windows z namapovaného disku udělalo síťovou cestu,
    # kterou SQLite v adrese file: nepřijme.
    uri = Path(cesta).absolute().as_uri() + "?mode=ro"
    try:
        spojeni = sqlite3.connect(uri, uri=True, timeout=10, isolation_level=None, check_same_thread=False)
    except sqlite3.Error as chyba:
        raise DatabazeNedostupna(f"databáze {cesta} nejde otevřít: {chyba}") from None
    try:
        verze = spojeni.execute("PRAGMA user_version").fetchone()[0]
        if verze in db.PREVODITELNE:
            # API jen čte, převést databázi samo nesmí
            raise DatabazeNedostupna(f"databáze {cesta} má stavbu verze {verze}, program čeká "
                                     f"{db.VERZE_STAVBY}. Převede ji příští kolo stahování, nebo hned "
                                     "příkaz python -m backend.db")
        if verze != db.VERZE_STAVBY:
            raise DatabazeNedostupna(f"databáze {cesta} má stavbu verze {verze}, program čeká "
                                     f"{db.VERZE_STAVBY} (prázdný nebo starý soubor)")
        # Jedna čtecí transakce na požadavek: všechny jeho dotazy vidí databázi ve stejném
        # stavu, i když stahování mezitím zapíše nová data (díky WAL na sebe nečekají).
        spojeni.execute("BEGIN")
    except sqlite3.DatabaseError as chyba:     # třeba „file is not a database“
        spojeni.close()
        raise DatabazeNedostupna(f"databáze {cesta} nejde číst: {chyba}") from None
    except Exception:
        spojeni.close()
        raise
    return spojeni


def na_text(cas: datetime) -> str:
    return cas.strftime(FORMAT_CASU)


def z_textu(text: str) -> datetime:
    # časy z databáze mají vždy tvar 2026-10-18T15:10:00Z; fromisoformat je rychlejší než strptime
    return datetime.fromisoformat(text[:-1]).replace(tzinfo=timezone.utc)


# Čas z adresy dotazu: 2026-10-18, 2026-10-18T15:10, 2026-10-18T15:10:00Z nebo s posunem
# (+02:00). Bez posunu je to UTC. Samotné datum je začátek dne, s konec_dne=True jeho konec.
# Zlomky sekundy (Date.toISOString() v prohlížeči) se zahodí.
def precti_cas(text: str, parametr: str, konec_dne: bool = False) -> datetime:
    shoda = TVAR_CASU.fullmatch(text.strip())
    try:
        if shoda is None:
            raise ValueError
        datum, hodiny, posun = shoda.groups()
        if hodiny is None:
            den = date.fromisoformat(datum)
            cas = datetime(den.year, den.month, den.day, tzinfo=timezone.utc)
            if konec_dne:
                cas += timedelta(days=1, seconds=-1)
        else:
            if posun in (None, "Z", "z"):
                posun = "+00:00"                       # bez posunu UTC; Python 3.10 písmeno Z nezná
            elif posun[0] == " ":
                posun = "+" + posun[1:]
            hodiny = hodiny.split(".")[0]             # zlomky sekundy pryč
            cas = datetime.fromisoformat(f"{datum}T{hodiny}{posun}").astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ChybaParametru(f"{parametr}: '{text}' není datum ani čas "
                             "(příklad: 2026-10-18 nebo 2026-10-18T15:10:00Z)") from None
    if not 1800 <= cas.year <= 2200:
        raise ChybaParametru(f"{parametr}: rok {cas.year} je mimo rozsah 1800 až 2200")
    return cas


# ---------------------------------------------------------------------------
# Stav stanice
# ---------------------------------------------------------------------------

# Stupeň povodňové aktivity podle veličiny ze SPA_TYP (C10): stupeň je dosažený, když
# hodnota dosáhne limitu. Extrémní povodeň je část 3. SPA od úrovně Q50 (HPPS, C11),
# proto musí být splněno obojí. Sucho: průtok pod Q355 (vysvětlivky ČHMÚ); bez průtoku
# vodní stav nejvýš DRYH, nejvyšší stav, při kterém je průtok pod Q355 (C19).
def urci_stav(spa_typ, limity: dict, h, q) -> str:
    if h is None and q is None:
        return "bez_dat"
    hodnota = {"H": h, "Q": q}.get(spa_typ)
    lim = limity.get(spa_typ) or {}
    stupne = [lim.get("spa1"), lim.get("spa2"), lim.get("spa3")]
    ma_spa = any(limit is not None for limit in stupne)

    if ma_spa and hodnota is not None:
        # nejvyšší dosažený stupeň; limity nemusí být seřazené (C14)
        stupen = max((i for i, limit in enumerate(stupne, start=1)
                      if limit is not None and hodnota >= limit), default=0)
        if stupen == 3 and lim.get("q50") is not None and hodnota >= lim["q50"]:
            return "extremni"
        if stupen:
            return f"spa{stupen}"

    sucho_q = (limity.get("Q") or {}).get("sucho")
    sucho_h = (limity.get("H") or {}).get("sucho")
    if q is not None and sucho_q is not None:
        if q < sucho_q:
            return "sucho"
    elif h is not None and sucho_h is not None and h <= sucho_h:
        return "sucho"

    if not ma_spa:
        return "bez_limitu"          # povodňový stupeň nejde určit (C9, C16)
    if hodnota is None:
        return "bez_dat"             # chybí veličina, podle které se SPA vyhlašují
    return "normalni"


# Kategorie a meze podle legendy HPPS: změna vodního stavu za 3 hodiny v cm.
def urci_tendenci(zmena):
    if zmena is None:
        return None
    if zmena > 30:
        return "rychle_stoupajici"
    if zmena > 15:
        return "stoupajici"
    if zmena < -20:
        return "rychle_klesajici"
    if zmena < -10:
        return "klesajici"
    return "setrvaly"


def _posledni(spojeni, stanice_id: str, ukazatel: str):
    return spojeni.execute("""
        SELECT ts, value FROM observation
        WHERE station_id = ? AND tscon_id = ? AND value IS NOT NULL
        ORDER BY ts DESC LIMIT 1
    """, (stanice_id, ukazatel)).fetchone()           # (čas, hodnota), nebo None


# Nejnovější vodní stav nebo průtok v území. K němu se měří, jestli stanice hlásí, ne k času
# serveru: když stojí stahování, nezešednou všechny stanice naráz. Stáří dat celé
# platformy ukazuje /api/info.
def nejnovejsi_mereni(spojeni) -> str | None:
    return spojeni.execute("""
        SELECT MAX(cas) FROM (
            SELECT (SELECT ts FROM observation o
                    WHERE o.station_id = s.station_id AND o.tscon_id = 'H' AND o.value IS NOT NULL
                    ORDER BY ts DESC LIMIT 1) AS cas
            FROM station s WHERE s.chp_2 IS NOT NULL
            UNION ALL
            SELECT (SELECT ts FROM observation o
                    WHERE o.station_id = s.station_id AND o.tscon_id = 'Q' AND o.value IS NOT NULL
                    ORDER BY ts DESC LIMIT 1)
            FROM station s WHERE s.chp_2 IS NOT NULL
        )
    """).fetchone()[0]


# Aktuální stav stanice a poslední hodnoty veličin (i ty starší, ty ukáže detail stanice).
def _aktualni(spojeni, stanice: dict, limity: dict, nejnovejsi) -> tuple[dict, dict]:
    hranice = na_text(z_textu(nejnovejsi) - STARI_DAT) if nejnovejsi else None
    posledni = {velicina: _posledni(spojeni, stanice["id"], kod) for velicina, kod in PROVOZNI.items()}
    # starší hodnota než hranice se za aktuální nepovažuje
    hodnoty = {velicina: (p[1] if p and hranice and p[0] >= hranice else None)
               for velicina, p in posledni.items()}
    casy = [posledni[v][0] for v in hodnoty if hodnoty[v] is not None]

    zmena = None
    if hodnoty["H"] is not None:
        pred = z_textu(posledni["H"][0]) - TENDENCE_ZA
        drive = spojeni.execute("""
            SELECT value FROM observation
            WHERE station_id = ? AND tscon_id = 'H' AND ts <= ? AND ts >= ? AND value IS NOT NULL
            ORDER BY ts DESC LIMIT 1
        """, (stanice["id"], na_text(pred), na_text(pred - TENDENCE_ROZPTYL))).fetchone()
        if drive is not None:
            zmena = round(hodnoty["H"] - drive[0], 3)    # bez toho by 145,2 − 130,2 dalo 14,999999…

    stav = urci_stav(stanice["spa_podle"], limity, hodnoty["H"], hodnoty["Q"])
    aktualni = {
        "cas": max(casy) if casy else None,
        "H": hodnoty["H"],
        "Q": hodnoty["Q"],
        "T": hodnoty["T"],
        "stav": stav,
        "stav_nazev": STAVY[stav],
        "tendence": urci_tendenci(zmena),
        "zmena_3h": zmena,
    }
    return aktualni, posledni


# ---------------------------------------------------------------------------
# Stanice
# ---------------------------------------------------------------------------

def _stanice(radek) -> dict:
    (station_id, dbc, name, stream, lat, lon, spa_typ, area_km2, hlgp4, chp_2,
     source_created, ma_predpoved) = radek
    return {
        "id": station_id,
        "dbc": dbc,
        "nazev": name,
        "tok": stream,
        "lat": lat,
        "lon": lon,
        "povodi": chp_2,
        "hlgp4": hlgp4,
        "plocha_povodi_km2": area_km2,
        "spa_podle": spa_typ,
        "predpoved": bool(ma_predpoved),
        "katalog": source_created,
    }


def _jednotky(spojeni) -> dict:
    return dict(spojeni.execute("SELECT tscon_id, unit FROM indicator").fetchall())


# {stanice: {"H": {...}, "Q": {...}}}. Bez stanice_id pro všechny stanice území.
def _limity(spojeni, stanice_id: str | None = None) -> dict:
    jednotky = _jednotky(spojeni)
    vysledek = {}
    for (station_id, quantity, dry, spa1, spa2, spa3, q50, source_created) in spojeni.execute("""
            SELECT station_id, quantity, dry, spa1, spa2, spa3, q50, source_created
            FROM station_limit
            WHERE station_id IN (SELECT station_id FROM station
                                 WHERE (? IS NULL AND chp_2 IS NOT NULL) OR station_id = ?)
            """, (stanice_id, stanice_id)):
        vysledek.setdefault(station_id, {})[quantity] = {
            "jednotka": jednotky.get(quantity),
            "sucho": dry,
            "spa1": spa1,
            "spa2": spa2,
            "spa3": spa3,
            "q50": q50,                 # úroveň padesátiletého průtoku (C11), není to 4. stupeň
            "katalog": source_created,
        }
    return vysledek


def seznam_stanic(spojeni, povodi: str | None = None) -> list[dict]:
    nejnovejsi = nejnovejsi_mereni(spojeni)
    limity = _limity(spojeni)
    radky = spojeni.execute(f"""
        SELECT {SLOUPCE_STANICE} FROM station s
        WHERE chp_2 IS NOT NULL AND (? IS NULL OR chp_2 = ?)
        ORDER BY chp_2, dbc
    """, (povodi, povodi)).fetchall()
    stanice = []
    for radek in radky:
        s = _stanice(radek)
        s["aktualni"], _ = _aktualni(spojeni, s, limity.get(s["id"], {}), nejnovejsi)
        stanice.append(s)
    return stanice


# Stanici jde zadat identifikátorem WIGOS (0-203-1-294000) i číslem ČHMÚ (294000).
def najdi_stanici(spojeni, oznaceni: str) -> dict | None:
    radek = spojeni.execute(f"""
        SELECT {SLOUPCE_STANICE} FROM station s
        WHERE station_id = ? OR dbc = ?
    """, (oznaceni, oznaceni)).fetchone()
    return _stanice(radek) if radek else None


def detail_stanice(spojeni, oznaceni: str) -> dict | None:
    s = najdi_stanici(spojeni, oznaceni)
    if s is None:
        return None
    s["povodi_nazev"] = POVODI.get(s["povodi"])
    s["limity"] = _limity(spojeni, s["id"]).get(s["id"], {})

    aktualni, posledni = _aktualni(spojeni, s, s["limity"], nejnovejsi_mereni(spojeni))
    aktualni["posledni"] = {v: ({"cas": p[0], "hodnota": p[1]} if p else None) for v, p in posledni.items()}
    s["aktualni"] = aktualni

    s["rady"] = _rady(spojeni, s["id"])
    s["veliciny"] = []
    jednotky = _jednotky(spojeni)
    for velicina, nazev in VELICINY.items():
        sve = [r for r in s["rady"] if r["ukazatel"] in RADY and RADY[r["ukazatel"]][0] == velicina]
        if sve:
            s["veliciny"].append({
                "velicina": velicina,
                "nazev": nazev,
                "jednotka": jednotky.get(PROVOZNI[velicina]),
                "od": min(r["od"] for r in sve),
                "do": max(r["do"] for r in sve),
            })

    s["predpovedi"] = {}
    for velicina in ("H", "Q"):
        s["predpovedi"][velicina] = spojeni.execute("""
            SELECT MAX(origin_ts) FROM forecast WHERE station_id = ? AND tscon_id = ?
        """, (s["id"], velicina + "_F")).fetchone()[0]      # počátek posledního běhu, nebo None

    s["charakteristiky"] = charakteristiky(spojeni, s["id"])
    krivka = merna_krivka(spojeni, s["id"])
    s["merna_krivka"] = None
    if krivka["body"]:
        stavy = [b["h"] for b in krivka["body"]]
        s["merna_krivka"] = {k: krivka[k] for k in ("cislo", "platnost_od", "platnost_do")}
        s["merna_krivka"].update(bodu=len(stavy), h_od=min(stavy), h_do=max(stavy))
    return s


# Všechny řady měření stanice (i ty, které graf nepoužívá: HC, QK, PD …).
def _rady(spojeni, stanice_id: str) -> list[dict]:
    rady = []
    for kod, nazev, jednotka in spojeni.execute(
            "SELECT tscon_id, name, unit FROM indicator ORDER BY tscon_id").fetchall():
        od, do, pocet = spojeni.execute("""
            SELECT MIN(ts), MAX(ts), COUNT(*) FROM observation
            WHERE station_id = ? AND tscon_id = ?
        """, (stanice_id, kod)).fetchone()
        if pocet:
            rady.append({
                "ukazatel": kod,
                "nazev": nazev,
                "jednotka": jednotka,
                "overeno": kod not in PROVOZNI.values(),
                "hodnot": pocet,
                "od": od,
                "do": do,
            })
    return rady


# Dlouhodobé charakteristiky ČHMÚ ve tvaru pro web; None, když je stanice nemá.
# Průtoky v m3/s, srážka v mm.
def charakteristiky(spojeni, stanice_id: str) -> dict | None:
    hodnoty, obdobi = {}, {}
    for typ, param, hodnota, per in spojeni.execute("""
            SELECT char_type, param, value, period FROM characteristic
            WHERE station_id = ? ORDER BY char_type, param
            """, (stanice_id,)):
        hodnoty.setdefault(typ, {})[param] = hodnota
        obdobi[typ] = per
    if not hodnoty:
        return None
    mesice = sorted(set().union(*(hodnoty.get(typ, {}) for typ in ("QM_AVG", "QM_MIN", "QM_MAX"))))
    return {
        "prumerny_prutok": hodnoty.get("QA", {}).get(0),     # Qa
        "prumerna_srazka": hodnoty.get("PA", {}).get(0),     # Pa, srážka na povodí za rok
        "obdobi": obdobi.get("QM") or obdobi.get("QA"),
        "m_denni": [{"m": m, "q": q} for m, q in sorted(hodnoty.get("QM", {}).items())],
        "mesicni": [{"mesic": mesic,
                     "prumer": hodnoty.get("QM_AVG", {}).get(mesic),
                     "min": hodnoty.get("QM_MIN", {}).get(mesic),
                     "max": hodnoty.get("QM_MAX", {}).get(mesic)} for mesic in mesice],
        "mesicni_obdobi": obdobi.get("QM_AVG") or obdobi.get("QM_MIN") or obdobi.get("QM_MAX"),
        "n_lete": [{"n": n, "q": q} for n, q in sorted(hodnoty.get("QN", {}).items())],
        "n_lete_vyhodnoceno": obdobi.get("QN"),
    }


def merna_krivka(spojeni, stanice_id: str) -> dict:
    radky = spojeni.execute("""
        SELECT h, q, curve_id, valid_from, valid_to FROM rating_curve WHERE station_id = ? ORDER BY h
    """, (stanice_id,)).fetchall()
    jednotky = _jednotky(spojeni)
    return {
        "stanice": stanice_id,
        "cislo": radky[0][2] if radky else None,
        "platnost_od": radky[0][3] if radky else None,
        "platnost_do": radky[0][4] if radky else None,
        "jednotka_h": jednotky.get("H"),
        "jednotka_q": jednotky.get("Q"),
        "body": [{"h": h, "q": q} for h, q, _, _, _ in radky],
    }


# ---------------------------------------------------------------------------
# Časová řada
# ---------------------------------------------------------------------------

# Odkud brát veličinu v daném kroku: řady s krokem nejvýš tak dlouhým. Přednost mají
# ověřené (historical) a z nich ty s krokem nejbližším požadovanému; provozní data
# doplní jen období, pro která ověřená nejsou.
def _zdroje(velicina: str, krok: str) -> list[tuple]:
    poradi = KROKY.index(krok)
    zdroje = [(kod, krok_rady, overeno) for kod, (v, krok_rady, overeno) in RADY.items()
              if v == velicina and KROKY.index(krok_rady) <= poradi]
    return sorted(zdroje, key=lambda z: (not z[2], -KROKY.index(z[1])))


def _zacatek_obdobi(cas: datetime, krok: str) -> datetime:
    if krok == "hodina":
        return cas.replace(minute=0, second=0)
    if krok == "den":
        return cas.replace(hour=0, minute=0, second=0)
    if krok == "mesic":
        return cas.replace(day=1, hour=0, minute=0, second=0)
    return cas


def _dalsi_obdobi(zacatek: datetime, krok: str) -> datetime:
    if krok == "hodina":
        return zacatek + timedelta(hours=1)
    if krok == "den":
        return zacatek + timedelta(days=1)
    return (zacatek.replace(day=28) + timedelta(days=4)).replace(day=1)   # 1. den dalšího měsíce


# Okno [začátek, konec) roztáhne na celá období, ať krajní body nejsou průměrem
# jen z části hodiny, dne nebo měsíce.
def _zarovnej(zacatek: datetime, konec: datetime, krok: str) -> tuple:
    if krok == "puvodni":
        return zacatek, konec
    zaokrouhleny = _zacatek_obdobi(konec, krok)
    if zaokrouhleny < konec:
        konec = _dalsi_obdobi(zaokrouhleny, krok)
    return _zacatek_obdobi(zacatek, krok), konec


# Krok podle délky okna, aby bodů nebylo víc, než graf využije (nejvýš asi 2 200).
# Když ale hrubší krok začíná v okně o celé své období dřív, má přednost: okno přes Nový rok
# by jinak ukázalo jen letošní provozní data, ne loňská historická (ta jsou jen po dnech).
def _zvol_krok(spojeni, stanice_id: str, velicina: str, zacatek: datetime, konec: datetime) -> str:
    delka = konec - zacatek
    if delka <= timedelta(days=10):
        zakladni = 0
    elif delka <= timedelta(days=90):
        zakladni = 1
    elif delka <= timedelta(days=5 * 366):
        zakladni = 2
    else:
        zakladni = 3

    prvni = {}                                     # ukazatel -> první čas v okně
    for kod, (v, _, _) in RADY.items():
        if v == velicina:
            prvni[kod] = spojeni.execute("""
                SELECT MIN(ts) FROM observation
                WHERE station_id = ? AND tscon_id = ? AND ts >= ? AND ts < ?
            """, (stanice_id, kod, na_text(zacatek), na_text(konec))).fetchone()[0]

    def zacatek_kroku(krok):
        casy = [prvni[kod] for kod, _, _ in _zdroje(velicina, krok) if prvni[kod]]
        return min(casy) if casy else None

    for i in range(zakladni, len(KROKY)):
        krok = KROKY[i]
        zacina = zacatek_kroku(krok)
        if zacina is None:
            continue
        drive = False
        for hrubsi in KROKY[i + 1:]:
            zacina_hrubsi = zacatek_kroku(hrubsi)
            n = DELKA_KLICE[hrubsi]
            if zacina_hrubsi is not None and zacina_hrubsi[:n] < zacina[:n]:
                drive = True
        if not drive:
            return krok
    return KROKY[zakladni]


def _zaokrouhli(cislo):
    # průměr vychází na mnoho desetinných míst (145.33333333333334); 6 platných číslic stačí
    return None if cislo is None else float(f"{cislo:.6g}")


def _nacti_body(spojeni, stanice_id, velicina, krok, zacatek, konec, max_bodu) -> tuple:
    od_text, do_text = na_text(zacatek), na_text(konec)
    if krok == "puvodni":
        kod = PROVOZNI[velicina]
        radky = spojeni.execute("""
            SELECT ts, value FROM observation
            WHERE station_id = ? AND tscon_id = ? AND ts >= ? AND ts < ?
            ORDER BY ts LIMIT ?
        """, (stanice_id, kod, od_text, do_text, max_bodu + 1)).fetchall()
        _hlidej_pocet(len(radky), max_bodu)
        body = [{"cas": ts, "hodnota": hodnota, "min": None, "max": None, "overeno": False}
                for ts, hodnota in radky]
        return body, Counter({kod: len(body)} if body else {})

    body = {}                                      # klíč období -> bod
    puvod = {}                                     # klíč období -> ukazatel, ze kterého bod je
    for kod, krok_rady, overeno in _zdroje(velicina, krok):
        prepocet = krok_rady != krok               # průměr z jemnější řady (min a max dávají smysl)
        for obdobi, prumer, nejmensi, nejvetsi in spojeni.execute(f"""
                SELECT {KLIC_OBDOBI[krok]} AS obdobi, AVG(value), MIN(value), MAX(value)
                FROM observation
                WHERE station_id = ? AND tscon_id = ? AND ts >= ? AND ts < ?
                GROUP BY obdobi
                """, (stanice_id, kod, od_text, do_text)):
            dosavadni = body.get(obdobi)
            if dosavadni is not None and (dosavadni["hodnota"] is not None or prumer is None):
                continue                           # období už má hodnotu z řady s větší předností
            body[obdobi] = {
                "cas": obdobi,
                "hodnota": _zaokrouhli(prumer) if prepocet else prumer,
                "min": nejmensi if prepocet else None,
                "max": nejvetsi if prepocet else None,
                "overeno": overeno,
            }
            puvod[obdobi] = kod
    _hlidej_pocet(len(body), max_bodu)
    return [body[k] for k in sorted(body)], Counter(puvod.values())


def _hlidej_pocet(pocet: int, max_bodu: int) -> None:
    if pocet > max_bodu:
        raise ChybaParametru(f"bodů by bylo víc než {max_bodu}; zvol delší krok nebo kratší období")


def rada(spojeni, stanice_id: str, velicina: str, od: str | None = None, do: str | None = None,
         krok: str = "auto", max_bodu: int = MAX_BODU) -> dict:
    od_cas = precti_cas(od, "od") if od else None
    do_cas = precti_cas(do, "do", konec_dne=True) if do else None
    if od_cas and do_cas and od_cas > do_cas:
        raise ChybaParametru("od musí být dřív než do")

    # Poslední hodnota veličiny v kterékoli řadě (po řadách: MAX jedné řady je jeden skok
    # v indexu). Podle kroku té řady se určí výchozí délka okna.
    posledni, krok_posledni = None, "puvodni"
    for kod, (v, krok_rady, _) in RADY.items():
        if v == velicina:
            cas = spojeni.execute("SELECT MAX(ts) FROM observation WHERE station_id = ? AND tscon_id = ?",
                                  (stanice_id, kod)).fetchone()[0]
            if cas is not None and (posledni is None or cas > posledni):
                posledni, krok_posledni = cas, krok_rady
    okno = VYCHOZI_OKNA[krok_posledni]

    # okno [začátek, konec): bez „do“ až po poslední hodnotu, bez „od“ výchozí délka
    zacatek = konec = None
    if do_cas is not None:
        konec = do_cas + timedelta(seconds=1)
        zacatek = od_cas if od_cas is not None else konec - okno
    elif posledni is not None:
        konec = z_textu(posledni) + timedelta(seconds=1)
        zacatek = od_cas if od_cas is not None else z_textu(posledni) - okno
        konec = max(konec, zacatek)                # „od“ až po posledních datech: prázdné okno

    nazvy = dict(spojeni.execute("SELECT tscon_id, name FROM indicator").fetchall())
    vysledek = {
        "stanice": stanice_id,
        "velicina": velicina,
        "nazev": VELICINY[velicina],
        "jednotka": _jednotky(spojeni).get(PROVOZNI[velicina]),
        "krok": None,
        "od": None,
        "do": None,
        "body": [],
        "zdroje": [],
    }
    if zacatek is None or konec is None:           # veličinu stanice nemá a okno není zadané
        vysledek["krok"] = "puvodni" if krok == "auto" else krok
        return vysledek

    if krok == "auto":
        krok = _zvol_krok(spojeni, stanice_id, velicina, zacatek, konec)
    zacatek, konec = _zarovnej(zacatek, konec, krok)
    body, pocty = _nacti_body(spojeni, stanice_id, velicina, krok, zacatek, konec, max_bodu)

    vysledek.update(
        krok=krok,
        od=na_text(zacatek),
        do=na_text(max(zacatek, konec - timedelta(seconds=1))),   # „do“ včetně
        body=body,
        zdroje=[{"ukazatel": kod, "nazev": nazvy.get(kod), "overeno": RADY[kod][2], "bodu": n}
                for kod, n in sorted(pocty.items(), key=lambda p: -p[1])],
    )
    return vysledek


# ---------------------------------------------------------------------------
# Předpovědi
# ---------------------------------------------------------------------------

# Běh předpovědi; bez počátku poslední. Neexistující zadaný počátek vrátí None.
def predpoved(spojeni, stanice_id: str, velicina: str, pocatek: str | None = None) -> dict | None:
    kod = velicina + "_F"
    if pocatek is None:
        pocatek_text = spojeni.execute("""
            SELECT MAX(origin_ts) FROM forecast WHERE station_id = ? AND tscon_id = ?
        """, (stanice_id, kod)).fetchone()[0]
    else:
        pocatek_text = na_text(precti_cas(pocatek, "pocatek"))

    body = []
    if pocatek_text is not None:
        body = [{"cas": ts, "hodnota": hodnota} for ts, hodnota in spojeni.execute("""
            SELECT ts, value FROM forecast
            WHERE station_id = ? AND tscon_id = ? AND origin_ts = ?
            ORDER BY ts
        """, (stanice_id, kod, pocatek_text))]
    if pocatek is not None and not body:
        return None

    nazev, jednotka = _ukazatel(spojeni, kod)
    return {
        "stanice": stanice_id,
        "velicina": velicina,
        "nazev": nazev,
        "jednotka": jednotka,
        "pocatek": pocatek_text,
        "nejvyssi": _nejvyssi(spojeni, stanice_id, velicina, body),
        "body": body,
    }


def _ukazatel(spojeni, kod: str) -> tuple:
    return spojeni.execute("SELECT name, unit FROM indicator WHERE tscon_id = ?", (kod,)).fetchone() or (None, None)


# Nejvyšší hodnota běhu a stav, kterého by podle ní stanice dosáhla. Stav jen u veličiny,
# podle které se vyhlašují SPA (C10); druhou veličinu není s čím porovnat.
def _nejvyssi(spojeni, stanice_id: str, velicina: str, body: list) -> dict | None:
    s_hodnotou = [b for b in body if b["hodnota"] is not None]
    if not s_hodnotou:
        return None
    nejvyssi = max(s_hodnotou, key=lambda b: b["hodnota"])          # při shodě ten dřívější
    stav = None
    spa_typ = spojeni.execute("SELECT spa_typ FROM station WHERE station_id = ?", (stanice_id,)).fetchone()
    if spa_typ and spa_typ[0] == velicina:
        limity = _limity(spojeni, stanice_id).get(stanice_id, {})
        h, q = (nejvyssi["hodnota"], None) if velicina == "H" else (None, nejvyssi["hodnota"])
        stav = urci_stav(velicina, limity, h, q)
    return {"cas": nejvyssi["cas"], "hodnota": nejvyssi["hodnota"], "stav": stav, "stav_nazev": STAVY.get(stav)}


def _okno_pocatku(od: str | None, do: str | None) -> tuple:
    od_cas = precti_cas(od, "od") if od else None
    do_cas = precti_cas(do, "do", konec_dne=True) if do else None
    if od_cas and do_cas and od_cas > do_cas:
        raise ChybaParametru("od musí být dřív než do")
    return (na_text(od_cas) if od_cas else None), (na_text(do_cas) if do_cas else None)


# Víc běhů i s hodnotami, třeba pro srovnání v grafu: nejnovějších nejvýš `pocet` běhů
# s počátkem v okně [od, do], seřazené od nejstaršího.
def behy(spojeni, stanice_id: str, velicina: str, od: str | None = None, do: str | None = None,
         pocet: int = 20) -> dict:
    od_text, do_text = _okno_pocatku(od, do)
    kod = velicina + "_F"
    pocatky = [radek[0] for radek in spojeni.execute("""
        SELECT DISTINCT origin_ts FROM forecast
        WHERE station_id = ? AND tscon_id = ? AND (? IS NULL OR origin_ts >= ?) AND (? IS NULL OR origin_ts <= ?)
        ORDER BY origin_ts DESC LIMIT ?
    """, (stanice_id, kod, od_text, od_text, do_text, do_text, pocet))]
    pocatky.reverse()

    body = {}
    if pocatky:
        # vybrané počátky jdou v klíči tabulky za sebou, stačí jeden průchod od prvního k poslednímu
        for pocatek, ts, hodnota in spojeni.execute("""
                SELECT origin_ts, ts, value FROM forecast
                WHERE station_id = ? AND tscon_id = ? AND origin_ts >= ? AND origin_ts <= ?
                ORDER BY origin_ts, ts
                """, (stanice_id, kod, pocatky[0], pocatky[-1])):
            body.setdefault(pocatek, []).append({"cas": ts, "hodnota": hodnota})

    nazev, jednotka = _ukazatel(spojeni, kod)
    return {
        "stanice": stanice_id,
        "velicina": velicina,
        "nazev": nazev,
        "jednotka": jednotka,
        "behy": [{"pocatek": p, "body": body.get(p, [])} for p in pocatky],
    }


# Přesnost předpovědí podle předstihu (o kolik hodin dopředu hodnota platí): každá hodnota
# běhu se porovná s měřením ve stejný čas. Pro srovnání „setrvalý stav“: předpověď, že
# zůstane poslední měření před počátkem běhu (nejvýš hodinu staré). Počátek je čas první
# hodnoty běhu; ČHMÚ ho vydává pár minut předtím (HPPS: vydáno 6:55, první hodnota 7:00).
def presnost(spojeni, stanice_id: str, velicina: str, od: str | None = None, do: str | None = None) -> dict:
    od_text, do_text = _okno_pocatku(od, do)
    parametry = {"stanice": stanice_id, "kod_f": velicina + "_F", "kod_o": PROVOZNI[velicina],
                 "od": od_text, "do": do_text}
    # dvojice předpověď – měření: hodnota běhu a měření ve stejný čas
    tabulky = """
        FROM forecast f
        JOIN observation o ON o.station_id = f.station_id AND o.tscon_id = :kod_o AND o.ts = f.ts
    """
    podminky = """
        WHERE f.station_id = :stanice AND f.tscon_id = :kod_f
          AND (:od IS NULL OR f.origin_ts >= :od) AND (:do IS NULL OR f.origin_ts <= :do)
          AND f.value IS NOT NULL AND o.value IS NOT NULL
    """
    behu, prvni, posledni = spojeni.execute(
        f"SELECT COUNT(DISTINCT f.origin_ts), MIN(f.origin_ts), MAX(f.origin_ts) {tabulky} {podminky}",
        parametry).fetchone()

    radky = spojeni.execute(f"""
        WITH vychozi AS (
            SELECT origin_ts,
                   (SELECT value FROM observation m
                    WHERE m.station_id = :stanice AND m.tscon_id = :kod_o AND m.value IS NOT NULL
                      AND m.ts < b.origin_ts
                      AND m.ts >= strftime('%Y-%m-%dT%H:%M:%SZ', b.origin_ts, '-1 hour')
                    ORDER BY m.ts DESC LIMIT 1) AS hodnota
            FROM (SELECT DISTINCT origin_ts FROM forecast
                  WHERE station_id = :stanice AND tscon_id = :kod_f
                    AND (:od IS NULL OR origin_ts >= :od) AND (:do IS NULL OR origin_ts <= :do)) AS b
        )
        SELECT CAST(ROUND((julianday(f.ts) - julianday(f.origin_ts)) * 24) AS INTEGER) AS predstih,
               COUNT(*),
               AVG(f.value - o.value),
               AVG(ABS(f.value - o.value)),
               AVG((f.value - o.value) * (f.value - o.value)),
               MAX(ABS(f.value - o.value)),
               COUNT(v.hodnota),
               AVG(ABS(v.hodnota - o.value))
        {tabulky}
        JOIN vychozi v ON v.origin_ts = f.origin_ts
        {podminky}
        GROUP BY predstih
        ORDER BY predstih
    """, parametry).fetchall()

    return {
        "stanice": stanice_id,
        "velicina": velicina,
        "nazev": VELICINY[velicina],
        "jednotka": _ukazatel(spojeni, PROVOZNI[velicina])[1],
        "behu": behu,
        "od": prvni,
        "do": posledni,
        "predstih": [{
            "hodin": hodin,
            "dvojic": n,
            "chyba": _zaokrouhli(chyba),                  # průměrná chyba: + = předpověď vyšší než skutečnost
            "abs_chyba": _zaokrouhli(abs_chyba),          # průměrná absolutní chyba (MAE)
            "kv_chyba": _zaokrouhli(math.sqrt(ctverec)),  # odmocnina z průměru čtverců (RMSE)
            "max_chyba": _zaokrouhli(nejvetsi),
            "setrvalost": _zaokrouhli(setrvalost),        # průměrná absolutní chyba setrvalého stavu
            "dvojic_setrvalost": n_setrvalost,
        } for hodin, n, chyba, abs_chyba, ctverec, nejvetsi, n_setrvalost, setrvalost in radky],
    }


# Poslední běh předpovědi všech stanic území najednou (záložka Přehled): nejvyšší hodnota,
# stav, kterého by podle ní stanice dosáhla, a konec běhu. Veličina jako v hlavičce detailu:
# ta, podle které se vyhlašují SPA, když pro ni předpověď je, jinak ta, pro kterou je
# (přednost má vodní stav).
def prehled_predpovedi(spojeni) -> list[dict]:
    vysledek = []
    for station_id, spa_typ in spojeni.execute("""
            SELECT station_id, spa_typ FROM station s
            WHERE chp_2 IS NOT NULL AND EXISTS (SELECT 1 FROM forecast f WHERE f.station_id = s.station_id)
            ORDER BY chp_2, dbc"""):
        mozne = [v for v in ("H", "Q") if spojeni.execute(
            "SELECT 1 FROM forecast WHERE station_id = ? AND tscon_id = ? LIMIT 1", (station_id, v + "_F")).fetchone()]
        if not mozne:
            continue
        velicina = spa_typ if spa_typ in mozne else mozne[0]
        beh = predpoved(spojeni, station_id, velicina)
        if not beh or not beh["body"]:
            continue
        vysledek.append({
            "stanice": station_id,
            "velicina": velicina,
            "jednotka": beh["jednotka"],
            "pocatek": beh["pocatek"],
            "konec": beh["body"][-1]["cas"],
            "nejvyssi": beh["nejvyssi"],
        })
    return vysledek


def pocatky_predpovedi(spojeni, stanice_id: str, velicina: str, pocet: int = 50) -> list[dict]:
    return [{"pocatek": pocatek, "od": od, "do": do, "hodnot": n}
            for pocatek, od, do, n in spojeni.execute("""
                SELECT origin_ts, MIN(ts), MAX(ts), COUNT(*) FROM forecast
                WHERE station_id = ? AND tscon_id = ?
                GROUP BY origin_ts
                ORDER BY origin_ts DESC
                LIMIT ?
            """, (stanice_id, velicina + "_F", pocet))]


# ---------------------------------------------------------------------------
# Přehled
# ---------------------------------------------------------------------------

def info(spojeni) -> dict:
    povodi = spojeni.execute("""
        SELECT chp_2, COUNT(*) FROM station WHERE chp_2 IS NOT NULL GROUP BY chp_2 ORDER BY chp_2
    """).fetchall()
    # MAX(origin_ts) přes celou tabulku by ji celou prošel; po stanicích stačí skok v indexu
    posledni_predpoved = spojeni.execute("""
        SELECT MAX((SELECT MAX(origin_ts) FROM forecast f
                    WHERE f.station_id = s.station_id AND f.tscon_id = 'H_F'))
        FROM station s WHERE s.chp_2 IS NOT NULL
    """).fetchone()[0]
    jednotky = _jednotky(spojeni)
    return {
        "posledni_mereni": nejnovejsi_mereni(spojeni),
        "posledni_predpoved": posledni_predpoved,
        "katalog_stanic": spojeni.execute("SELECT MAX(source_created) FROM station").fetchone()[0],
        "stanic": sum(n for _, n in povodi),
        "povodi": [{"kod": kod, "nazev": POVODI.get(kod, kod), "stanic": n} for kod, n in povodi],
        "veliciny": [{"kod": v, "nazev": n, "jednotka": jednotky.get(PROVOZNI[v])}
                     for v, n in VELICINY.items()],
        "kroky": list(KROKY),
        "stavy": [{"kod": k, "nazev": n} for k, n in STAVY.items()],
        "tendence": [{"kod": k, "nazev": n} for k, n in TENDENCE.items()],
    }


def ukazatele(spojeni) -> list[dict]:
    return [{"kod": kod, "nazev": nazev, "jednotka": jednotka}
            for kod, nazev, jednotka in spojeni.execute(
                "SELECT tscon_id, name, unit FROM indicator ORDER BY tscon_id")]
