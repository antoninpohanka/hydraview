# Čtecí dotazy nad databází pro API (stanice, časové řady, předpovědi).
# Nezávisí na FastAPI, takže se dá volat i přímo z testů nebo skriptů.
# České stanice (ČHMÚ) mají povodí II. řádu (chp_2), polské (IMGW) dílčí povodí Odry PL-01 až PL-16.

import csv
import json
import math
import os
import re
import sqlite3
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from backend import db

POVODI = {
    "2-01": "Odra po Opavu",
    "2-02": "Opava a Odra od Opavy po Ostravici",
    "2-03": "Ostravice a Odra od Ostravice po Olši a Olše",
    "2-04": "Lužická Nisa a povodí polských přítoků Odry v ČR",
}

# dílčí povodí polské části Odry, názvy z data/povodi_imgw.csv (vytváří vymez_povodi_imgw.py)
SOUBOR_POVODI_IMGW = os.path.join("data", "povodi_imgw.csv")
VZOR_POVODI = re.compile(r"2-0[1-4]|PL-(?:0[1-9]|1[0-6])")
ZDROJE = {"chmu": "CHMU", "imgw": "IMGW"}
ZDROJ_DAT_IMGW = "IMGW-PIB (Instytut Meteorologii i Gospodarki Wodnej – Państwowy Instytut Badawczy)"
# věty, které podmínky IMGW vyžadují u zveřejněných a zpracovaných dat
ATRIBUCE_IMGW = (
    "Źródłem pochodzenia danych jest Instytut Meteorologii i Gospodarki Wodnej – Państwowy Instytut Badawczy.",
    "Dane Instytutu Meteorologii i Gospodarki Wodnej – Państwowego Instytutu Badawczego zostały przetworzone.",
)
# normály a charakteristické hodnoty z měsíčních a půlročních charakteristik IMGW
NORMAL_OD, NORMAL_DO = 1991, 2020
MIN_LET_NORMALU = 20
OBDOBI_NORMALU = f"{NORMAL_OD}–{NORMAL_DO}"

VELICINY = {"H": "Vodní stav", "Q": "Průtok", "T": "Teplota vody"}
PROVOZNI = {"H": "H", "Q": "Q", "T": "TH"}       # 10min provozní ukazatele

KROKY = ("puvodni", "hodina", "den", "mesic")

# kód ČHMÚ -> (veličina, krok, ověřeno), historical je validované, now/recent ne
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

# časy jsou v ISO UTC, takže začátek období pro GROUP BY stačí uříznout přes substr
KLIC_OBDOBI = {
    "hodina": "substr(ts, 1, 13) || ':00:00Z'",
    "den": "substr(ts, 1, 10) || 'T00:00:00Z'",
    "mesic": "substr(ts, 1, 7) || '-01T00:00:00Z'",
}
DELKA_KLICE = {"hodina": 13, "den": 10, "mesic": 7}

VYCHOZI_OKNA = {
    "puvodni": timedelta(days=7),
    "hodina": timedelta(days=30),
    "den": timedelta(days=365),
    "mesic": timedelta(days=3653),
}
MAX_BODU = 10_000
STARI_DAT = timedelta(hours=6)            # po 6 h bez měření se stanice bere jako bez aktuálních dat
TENDENCE_ZA = timedelta(hours=3)
TENDENCE_ROZPTYL = timedelta(minutes=30)  # tolerance při hledání hodnoty před 3 hodinami

FORMAT_CASU = "%Y-%m-%dT%H:%M:%SZ"

# povolujeme i mezeru místo "+" u posunu (v URL se neenkódované + dekóduje jako mezera)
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
    "pl_vystrazny": "Stan ostrzegawczy – výstražný stav",
    "pl_poplachovy": "Stan alarmowy – poplachový stav",
}

NAZEV_PREDPOVEDI_IMGW = "Předpověď vodního stavu z komunikátu IMGW"

# kódy ledových jevů IMGW -> (český název, polský název, skupina)
KODY_LEDU = {
    1: ("ledová kaše", "śryż", "plovouci"),
    2: ("ledové kry", "kra", "plovouci"),
    3: ("břehový led", "lód brzegowy", "brehovy"),
    4: ("ledová pokrývka", "pokrywa lodowa", "pokryvka"),
    5: ("ledová zácpa", "zator lodowy", "zacpa"),
    6: ("břehový led a ledová kaše", "lód brzegowy i śryż", "brehovy"),
    7: ("břehový led a kry", "lód brzegowy i kra", "brehovy"),
    8: ("ledová kaše a kry", "śryż i kra", "plovouci"),
    9: ("nápěch", "zator śryżowy", "zacpa"),
    32: ("led v zátoce", "lód zatokowy", "brehovy"),
    41: ("voda na ledě", "woda na lodzie", "pokryvka"),
    42: ("plovoucí led bez břehového", "lód pływający", "plovouci"),
    43: ("rozpadající se led", "lód zmurszały", "pokryvka"),
}
SKUPINY_LEDU = {
    "plovouci": "Plovoucí led (kaše, kry)",
    "brehovy": "Břehový led",
    "pokryvka": "Ledová pokrývka",
    "zacpa": "Ledová zácpa nebo nápěch",
}
# zarůstání koryta: číslice kódu dpw postupně pro rostliny ponořené, plovoucí a vynořené
ROSTLINY = ("ponořené", "plovoucí", "vynořené")
STUPNE_ZARUSTANI = {"0": None, "1": "do 1/3 průřezu", "2": "do 2/3 průřezu", "3": "téměř celý průřez"}

# hydrologické výstrahy IMGW: jev v polštině -> (kód, český název)
JEVY_VYSTRAH = {
    "susza hydrologiczna": ("sucho", "hydrologické sucho"),
    "gwałtowne wzrosty stanów wody": ("vzestup", "prudké vzestupy hladin"),
    "wezbranie z przekroczeniem stanów ostrzegawczych": ("vystrazny", "vzestup nad výstražné stavy"),
    "wezbranie z przekroczeniem stanów alarmowych": ("poplachovy", "vzestup nad poplachové stavy"),
}

# přesnost předpovědí za celé území: předstihy v hodinách a délka vyhodnocovaného období
PREDSTIHY = (24, 48, 72)
DNI_PRESNOSTI = 365
PREDPOVED_IMGW_DNI = timedelta(days=14)   # stanice, u kterých IMGW naposledy předpovídal dřív, v přehledu nejsou
PREDPOVED_CHMU_DNI = timedelta(days=14)   # totéž pro ČHMÚ (vyřadí zrušené/dlouho neaktualizované předpovědi)

TENDENCE = {
    "rychle_klesajici": "rychle klesající",
    "klesajici": "klesající",
    "setrvaly": "setrvalý stav",
    "stoupajici": "stoupající",
    "rychle_stoupajici": "rychle stoupající",
}

SLOUPCE_STANICE = """
    s.station_id, s.dbc, s.name, s.stream, s.lat, s.lon, s.spa_typ, s.area_km2, s.hlgp4,
    COALESCE(s.chp_2, i.basin), s.source_created,
    EXISTS (SELECT 1 FROM forecast f WHERE f.station_id = s.station_id),
    s.provider, i.river_km, i.gauge_zero_m
"""
TABULKY_STANICE = "station s LEFT JOIN station_imgw i ON i.station_id = s.station_id"
# stanice v platformě: české s povodím II. řádu a polské zařazené do dílčího povodí Odry
V_PLATFORME = "(s.chp_2 IS NOT NULL OR (s.provider = 'IMGW' AND i.basin IS NOT NULL))"
VYBER_ZDROJE = {
    "chmu": "SELECT station_id FROM station WHERE chp_2 IS NOT NULL",
    "imgw": "SELECT station_id FROM station_imgw WHERE basin IS NOT NULL",
}


class DatabazeNedostupna(Exception):
    pass


class ChybaParametru(ValueError):
    pass


# Připojení a parsování časů

def otevri_pro_cteni(cesta: str) -> sqlite3.Connection:
    if not os.path.isfile(cesta):
        raise DatabazeNedostupna(f"databáze {cesta} neexistuje (vytvoří ji stahování: python -m backend.pipeline.run)")

    # absolute() místo resolve(), které na Windows z namapovaného disku udělá síťovou cestu
    uri = Path(cesta).absolute().as_uri() + "?mode=ro"
    try:
        spojeni = sqlite3.connect(uri, uri=True, timeout=10, isolation_level=None, check_same_thread=False)
    except sqlite3.Error as chyba:
        raise DatabazeNedostupna(f"databáze {cesta} nejde otevřít: {chyba}") from None
    try:
        verze = spojeni.execute("PRAGMA user_version").fetchone()[0]
        if verze in db.PREVODITELNE:
            raise DatabazeNedostupna(f"databáze {cesta} má stavbu verze {verze}, program čeká "
                                     f"{db.VERZE_STAVBY}. Převede ji příští kolo stahování, nebo hned "
                                     "příkaz python -m backend.db")
        if verze != db.VERZE_STAVBY:
            raise DatabazeNedostupna(f"databáze {cesta} má stavbu verze {verze}, program čeká "
                                     f"{db.VERZE_STAVBY} (prázdný nebo starý soubor)")
        # jedna čtecí transakce na request, ať všechny dotazy vidí stejný stav DB
        spojeni.execute("BEGIN")
    except sqlite3.DatabaseError as chyba:
        spojeni.close()
        raise DatabazeNedostupna(f"databáze {cesta} nejde číst: {chyba}") from None
    except Exception:
        spojeni.close()
        raise
    return spojeni


def na_text(cas: datetime) -> str:
    return cas.strftime(FORMAT_CASU)


def z_textu(text: str) -> datetime:
    return datetime.fromisoformat(text[:-1]).replace(tzinfo=timezone.utc)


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
                posun = "+00:00"     # kvůli kompatibilitě s Pythonem 3.10
            elif posun[0] == " ":
                posun = "+" + posun[1:]
            hodiny = hodiny.split(".")[0]
            cas = datetime.fromisoformat(f"{datum}T{hodiny}{posun}").astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ChybaParametru(f"{parametr}: '{text}' není datum ani čas "
                             "(příklad: 2026-10-18 nebo 2026-10-18T15:10:00Z)") from None
    if not 1800 <= cas.year <= 2200:
        raise ChybaParametru(f"{parametr}: rok {cas.year} je mimo rozsah 1800 až 2200")
    return cas


# Stav stanice a tendence

# pravidla ČHMÚ: SPA od dosažení limitu, extrémní povodeň = 3. SPA + Q50, sucho u Q ostře pod a u H <= DRYH
def urci_stav(spa_typ, limity: dict, h, q) -> str:
    if h is None and q is None:
        return "bez_dat"
    hodnota = {"H": h, "Q": q}.get(spa_typ)
    lim = limity.get(spa_typ) or {}
    stupne = [lim.get("spa1"), lim.get("spa2"), lim.get("spa3")]
    ma_spa = any(limit is not None for limit in stupne)

    if ma_spa and hodnota is not None:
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
        return "bez_limitu"
    if hodnota is None:
        return "bez_dat"
    return "normalni"


# polské stanice: výstražný/poplachový stav podle vodního stavu, sucho při průtoku pod SNQ
def urci_stav_imgw(limity: dict, h, q) -> str:
    if h is None and q is None:
        return "bez_dat"
    lim = limity.get("H") or {}
    vystrazny, poplachovy = lim.get("vystrazny"), lim.get("poplachovy")
    ma_limity = vystrazny is not None or poplachovy is not None
    if h is not None:
        if poplachovy is not None and h >= poplachovy:
            return "pl_poplachovy"
        if vystrazny is not None and h >= vystrazny:
            return "pl_vystrazny"
    sucho = (limity.get("Q") or {}).get("sucho")
    if q is not None and sucho is not None and q < sucho:
        return "sucho"
    if not ma_limity:
        return "bez_limitu"
    if h is None:
        return "bez_dat"
    return "normalni"


# meze změny vodního stavu za 3 hodiny v cm (podle legendy HPPS)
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
    """, (stanice_id, ukazatel)).fetchone()


# stáří dat srovnáváme s posledním měřením téhož poskytovatele, aby při výpadku nezešedly všechny stanice
def nejnovejsi_mereni(spojeni, zdroj: str = "chmu") -> str | None:
    vyber = VYBER_ZDROJE[zdroj]
    return spojeni.execute(f"""
        SELECT MAX(cas) FROM (
            SELECT (SELECT ts FROM observation o
                    WHERE o.station_id = v.station_id AND o.tscon_id = 'H' AND o.value IS NOT NULL
                    ORDER BY ts DESC LIMIT 1) AS cas
            FROM ({vyber}) v
            UNION ALL
            SELECT (SELECT ts FROM observation o
                    WHERE o.station_id = v.station_id AND o.tscon_id = 'Q' AND o.value IS NOT NULL
                    ORDER BY ts DESC LIMIT 1)
            FROM ({vyber}) v
        )
    """).fetchone()[0]


def _aktualni(spojeni, stanice: dict, limity: dict, nejnovejsi) -> tuple[dict, dict]:
    hranice = na_text(z_textu(nejnovejsi) - STARI_DAT) if nejnovejsi else None
    posledni = {velicina: _posledni(spojeni, stanice["id"], kod) for velicina, kod in PROVOZNI.items()}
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
            zmena = round(hodnoty["H"] - drive[0], 3)

    if stanice["zdroj"] == "imgw":
        stav = urci_stav_imgw(limity, hodnoty["H"], hodnoty["Q"])
    else:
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


# Stanice a jejich detaily

def _stanice(radek) -> dict:
    (station_id, dbc, name, stream, lat, lon, spa_typ, area_km2, hlgp4, povodi,
     source_created, ma_predpoved, provider, river_km, gauge_zero_m) = radek
    imgw = provider == "IMGW"
    return {
        "id": station_id,
        "dbc": dbc,
        "nazev": name,
        "tok": stream,
        "lat": lat,
        "lon": lon,
        "zdroj": "imgw" if imgw else "chmu",
        "povodi": povodi,
        "hlgp4": hlgp4,
        "plocha_povodi_km2": area_km2,
        # polské výstražné a poplachové stavy jsou vždy podle vodního stavu
        "spa_podle": "H" if imgw else spa_typ,
        "predpoved": bool(ma_predpoved),
        "katalog": source_created,
        "km": river_km,                  # říční kilometr (IMGW)
        "nula_vodocetu": gauge_zero_m,   # m n. m. (IMGW)
    }


def _jednotky(spojeni) -> dict:
    return dict(spojeni.execute("SELECT tscon_id, unit FROM indicator").fetchall())


# limity podle stanic: ČHMÚ stupně SPA a sucho, IMGW výstražný/poplachový stav z API a SNQ z charakteristik
def _limity(spojeni, stanice_id: str | None = None, zdroj: str | None = None, bez_snq: bool = False) -> dict:
    jednotky = _jednotky(spojeni)
    vysledek = {}
    if zdroj in (None, "chmu"):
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
                "q50": q50,
                "katalog": source_created,
            }
    if zdroj in (None, "imgw"):
        for station_id, vystrazny, poplachovy, source_created in spojeni.execute("""
                SELECT station_id, warning_cm, alarm_cm, source_created FROM station_imgw
                WHERE (? IS NULL AND basin IS NOT NULL) OR station_id = ?
                """, (stanice_id, stanice_id)):
            if vystrazny is not None or poplachovy is not None:
                vysledek.setdefault(station_id, {})["H"] = {
                    "jednotka": jednotky.get("H"),
                    "vystrazny": vystrazny,
                    "poplachovy": poplachovy,
                    "katalog": source_created,
                }
        if not bez_snq:
            for station_id, snq, let in _snq_imgw(spojeni, stanice_id):
                vysledek.setdefault(station_id, {})["Q"] = {
                    "jednotka": jednotky.get("Q"),
                    "sucho": _zaokrouhli(snq),
                    "obdobi": OBDOBI_NORMALU,
                    "let": let,
                }
    return vysledek


# SNQ (průměrné roční minimum Q) za normálové období jen z let s oběma půlroky
def _snq_imgw(spojeni, stanice_id: str | None = None) -> list[tuple]:
    jen_stanice = "station_id = :stanice AND" if stanice_id else ""   # s podmínkou OR by se nepoužil index
    return spojeni.execute(f"""
        SELECT station_id, AVG(minimum), COUNT(*) FROM (
            SELECT station_id, hydro_year, MIN(value) AS minimum FROM period_imgw
            WHERE {jen_stanice} quantity = 'Q' AND period IN (13, 14)
              AND stat = 1 AND hydro_year BETWEEN :od AND :do
            GROUP BY station_id, hydro_year HAVING COUNT(*) = 2)
        GROUP BY station_id HAVING COUNT(*) >= :min_let
    """, {"stanice": stanice_id, "od": NORMAL_OD, "do": NORMAL_DO, "min_let": MIN_LET_NORMALU}).fetchall()


def seznam_stanic(spojeni, povodi: str | None = None, zdroj: str | None = None) -> list[dict]:
    zdroj_limitu = zdroj
    if zdroj_limitu is None and povodi:
        zdroj_limitu = "imgw" if povodi.startswith("PL-") else "chmu"
    nejnovejsi = {kod: nejnovejsi_mereni(spojeni, kod) for kod in ZDROJE if zdroj in (None, kod)}
    limity = _limity(spojeni, zdroj=zdroj_limitu)
    radky = spojeni.execute(f"""
        SELECT {SLOUPCE_STANICE} FROM {TABULKY_STANICE}
        WHERE {V_PLATFORME} AND (:povodi IS NULL OR COALESCE(s.chp_2, i.basin) = :povodi)
          AND (:zdroj IS NULL OR s.provider = :zdroj)
        ORDER BY s.provider, COALESCE(s.chp_2, i.basin), s.dbc
    """, {"povodi": povodi, "zdroj": ZDROJE.get(zdroj)}).fetchall()
    stanice = []
    for radek in radky:
        s = _stanice(radek)
        s["aktualni"], _ = _aktualni(spojeni, s, limity.get(s["id"], {}), nejnovejsi[s["zdroj"]])
        stanice.append(s)
    return stanice


def najdi_stanici(spojeni, oznaceni: str) -> dict | None:
    radek = spojeni.execute(f"""
        SELECT {SLOUPCE_STANICE} FROM {TABULKY_STANICE}
        WHERE s.station_id = ? OR s.dbc = ?
    """, (oznaceni, oznaceni)).fetchone()
    return _stanice(radek) if radek else None


# názvy polských dílčích povodí (cache podle mtime souboru)
_POVODI_IMGW = {}


def povodi_imgw(cesta: str | None = None) -> dict:
    cesta = cesta or SOUBOR_POVODI_IMGW
    try:
        klic = (os.path.abspath(cesta), os.path.getmtime(cesta))
    except OSError:
        return {}
    if klic not in _POVODI_IMGW:
        try:
            with open(cesta, encoding="utf-8-sig", newline="") as soubor:
                _POVODI_IMGW[klic] = {radek["kod"].strip(): {"nazev": radek["nazev"].strip(),
                                                              "nazev_pl": (radek.get("nazev_pl") or "").strip(),
                                                              "toky": (radek.get("toky") or "").strip()}
                                       for radek in csv.DictReader(soubor) if (radek.get("kod") or "").strip()}
        except (OSError, UnicodeDecodeError, csv.Error, KeyError, AttributeError):
            return {}
    return _POVODI_IMGW[klic]


def nazev_povodi(kod: str | None) -> str | None:
    if kod in POVODI:
        return POVODI[kod]
    return (povodi_imgw().get(kod) or {}).get("nazev")


def detail_stanice(spojeni, oznaceni: str) -> dict | None:
    s = najdi_stanici(spojeni, oznaceni)
    if s is None:
        return None
    s["povodi_nazev"] = nazev_povodi(s["povodi"])
    s["limity"] = _limity(spojeni, s["id"], zdroj=s["zdroj"]).get(s["id"], {})

    aktualni, posledni = _aktualni(spojeni, s, s["limity"], nejnovejsi_mereni(spojeni, s["zdroj"]))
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
        """, (s["id"], velicina + "_F")).fetchone()[0]

    if s["zdroj"] == "imgw":
        s["charakteristiky"] = charakteristiky_imgw(spojeni, s["id"])
        s["imgw"] = _udaje_imgw(spojeni, s)
    else:
        s["charakteristiky"] = charakteristiky(spojeni, s["id"])
    krivka = merna_krivka(spojeni, s["id"])
    s["merna_krivka"] = None
    if krivka["body"]:
        stavy = [b["h"] for b in krivka["body"]]
        s["merna_krivka"] = {k: krivka[k] for k in ("cislo", "platnost_od", "platnost_do")}
        s["merna_krivka"].update(bodu=len(stavy), h_od=min(stavy), h_do=max(stavy))
    return s


def _rady(spojeni, stanice_id: str) -> list[dict]:
    rady = []
    for kod, nazev, jednotka in spojeni.execute(
            "SELECT tscon_id, name, unit FROM indicator ORDER BY tscon_id").fetchall():
        # oddělený seek přes PK index (O(log N) místo skenu milionů řádků kvůli COUNT(*))
        od = spojeni.execute("""
            SELECT ts FROM observation
            WHERE station_id = ? AND tscon_id = ?
            ORDER BY ts ASC LIMIT 1
        """, (stanice_id, kod)).fetchone()
        if od is not None:
            do = spojeni.execute("""
                SELECT ts FROM observation
                WHERE station_id = ? AND tscon_id = ?
                ORDER BY ts DESC LIMIT 1
            """, (stanice_id, kod)).fetchone()
            rady.append({
                "ukazatel": kod,
                "nazev": nazev,
                "jednotka": jednotka,
                "overeno": kod not in PROVOZNI.values(),
                "od": od[0],
                "do": do[0],
            })
    return rady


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
        "prumerny_prutok": hodnoty.get("QA", {}).get(0),
        "prumerna_srazka": hodnoty.get("PA", {}).get(0),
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


# roční hodnoty polské stanice z půlročních charakteristik IMGW po hydrologických letech
def rocni_imgw(spojeni, stanice_id: str, velicina: str) -> dict:
    roky = {}
    for rok, obdobi, stat, hodnota, od, vyskytu in spojeni.execute("""
            SELECT hydro_year, period, stat, value, occurred_from, occurrences FROM period_imgw
            WHERE station_id = ? AND quantity = ? AND period >= 13 ORDER BY hydro_year, period, stat
            """, (stanice_id, velicina)):
        r = roky.setdefault(rok, {"rok": rok, "minimum": None, "minimum_od": None, "maximum": None,
                                  "maximum_od": None, "maximum_vyskytu": None, "prumer": None, "pulroku": set()})
        if obdobi == 15:
            if stat == 2:
                r["prumer"] = hodnota
            continue
        r["pulroku"].add((obdobi, stat))
        if stat == 1 and (r["minimum"] is None or hodnota < r["minimum"]):
            r.update(minimum=hodnota, minimum_od=od)
        elif stat == 3:
            if r["maximum"] is None or hodnota > r["maximum"]:
                r.update(maximum=hodnota, maximum_od=od, maximum_vyskytu=vyskytu)
            elif hodnota == r["maximum"]:
                if r["maximum_vyskytu"] is not None and vyskytu is not None:
                    r["maximum_vyskytu"] += vyskytu
                else:
                    r["maximum_vyskytu"] = None
    for r in roky.values():
        pulroky = r.pop("pulroku")
        r["uplny_minimum"] = {(13, 1), (14, 1)} <= pulroky
        r["uplny_maximum"] = {(13, 3), (14, 3)} <= pulroky
    return roky


def _prumer(hodnoty: list):
    return _zaokrouhli(math.fsum(hodnoty) / len(hodnoty)) if hodnoty else None


# charakteristické hodnoty: NN a WW z celé řady, SN, SS a SW průměry za normálové období
def _charakteristicke(roky: dict) -> dict | None:
    if not roky:
        return None
    v_normalu = [r for rok, r in roky.items() if NORMAL_OD <= rok <= NORMAL_DO]
    minima = [r for r in roky.values() if r["minimum"] is not None]
    maxima = [r for r in roky.values() if r["maximum"] is not None]
    nn = min(minima, key=lambda r: (r["minimum"], r["rok"])) if minima else None
    ww = max(maxima, key=lambda r: (r["maximum"], -r["rok"])) if maxima else None
    sn = [r["minimum"] for r in v_normalu if r["uplny_minimum"]]
    ss = [r["prumer"] for r in v_normalu if r["prumer"] is not None]
    sw = [r["maximum"] for r in v_normalu if r["uplny_maximum"]]
    return {
        "od": min(roky), "do": max(roky), "let": len(roky),
        "NN": {"hodnota": nn["minimum"], "datum": nn["minimum_od"], "rok": nn["rok"]} if nn else None,
        "SN": _prumer(sn) if len(sn) >= MIN_LET_NORMALU else None,
        "SS": _prumer(ss) if len(ss) >= MIN_LET_NORMALU else None,
        "SW": _prumer(sw) if len(sw) >= MIN_LET_NORMALU else None,
        "WW": {"hodnota": ww["maximum"], "datum": ww["maximum_od"], "rok": ww["rok"]} if ww else None,
        "let_normalu": {"SN": len(sn), "SS": len(ss), "SW": len(sw)},
    }


# převod měsíce hydrologického roku (1 = listopad až 12 = říjen) na kalendářní měsíc
def kalendarni_mesic(poradi: int) -> int:
    return (poradi + 9) % 12 + 1


# měsíční normály polské stanice za normálové období (průměr, min, max), každý měsíc musí mít aspoň MIN_LET_NORMALU let
def _mesicni_normaly(spojeni, stanice_id: str, velicina: str) -> list[dict]:
    po_mesicich = {}
    for poradi, stat, hodnota in spojeni.execute("""
            SELECT period, stat, value FROM period_imgw
            WHERE station_id = ? AND quantity = ? AND hydro_year BETWEEN ? AND ? AND period <= 12
              AND stat IN (1, 2, 3) AND value IS NOT NULL
            """, (stanice_id, velicina, NORMAL_OD, NORMAL_DO)):
        po_mesicich.setdefault(kalendarni_mesic(poradi), {}).setdefault(stat, []).append(hodnota)
    prumery = {mesic: statistiky.get(2, []) for mesic, statistiky in po_mesicich.items()}
    if not prumery or min(len(prumery.get(mesic, [])) for mesic in range(1, 13)) < MIN_LET_NORMALU:
        return []
    return [{"mesic": mesic, "prumer": _prumer(prumery[mesic]),
             "min": min(po_mesicich[mesic].get(1, []), default=None),
             "max": max(po_mesicich[mesic].get(3, []), default=None),
             "let": len(prumery[mesic])} for mesic in range(1, 13)]


# charakteristiky polské stanice ve stejné struktuře jako ČHMÚ + charakteristické hodnoty a měsíční normály H
def charakteristiky_imgw(spojeni, stanice_id: str) -> dict | None:
    veliciny = {}
    for velicina in VELICINY:
        hodnoty = _charakteristicke(rocni_imgw(spojeni, stanice_id, velicina))
        if hodnoty:
            veliciny[velicina] = hodnoty
    mesicni_q = _mesicni_normaly(spojeni, stanice_id, "Q")
    mesicni_h = _mesicni_normaly(spojeni, stanice_id, "H")
    if not veliciny and not mesicni_q and not mesicni_h:
        return None
    return {
        "zdroj": "imgw",
        "prumerny_prutok": (veliciny.get("Q") or {}).get("SS"),
        "prumerna_srazka": None,
        "obdobi": OBDOBI_NORMALU,
        "m_denni": [],
        "mesicni": mesicni_q,
        "mesicni_obdobi": OBDOBI_NORMALU if mesicni_q else None,
        "n_lete": [],
        "n_lete_vyhodnoceno": None,
        "mesicni_h": mesicni_h,
        "veliciny": veliciny,
        "min_let": MIN_LET_NORMALU,
    }


def _udaje_imgw(spojeni, s: dict) -> dict:
    km, nula, vystrazny, poplachovy, stazeno = spojeni.execute("""
        SELECT river_km, gauge_zero_m, warning_cm, alarm_cm, source_created FROM station_imgw WHERE station_id = ?
    """, (s["id"],)).fetchone() or (None,) * 5
    povodi = povodi_imgw().get(s["povodi"]) or {}
    dni, od, do = spojeni.execute("SELECT COUNT(*), MIN(day), MAX(day) FROM phenomenon_imgw WHERE station_id = ?",
                                  (s["id"],)).fetchone()
    return {
        "km": km,
        "nula_vodocetu": nula,
        "vystrazny": vystrazny,
        "poplachovy": poplachovy,
        "stazeno": stazeno,
        "povodi_pl": povodi.get("nazev_pl"),
        "toky_povodi": povodi.get("toky"),
        "jevy": {"dni": dni, "od": od, "do": do} if dni else None,
        "zdroj": ZDROJ_DAT_IMGW,
        "atribuce": list(ATRIBUCE_IMGW),
    }


# ledové jevy a zarůstání polské stanice po zimách a dny vybraného roku
def ledove_jevy(spojeni, stanice_id: str, rok: int | None = None) -> dict:
    zimy = {}
    for den, kod, tloustka, zarustani in spojeni.execute("""
            SELECT day, ice_code, ice_cm, overgrowth FROM phenomenon_imgw WHERE station_id = ? ORDER BY day
            """, (stanice_id,)):
        hydrologicky = int(den[:4]) + (1 if den[5:7] in ("11", "12") else 0)
        z = zimy.setdefault(hydrologicky, {"rok": hydrologicky, "dni_ledu": 0, "dni_zarustani": 0,
                                           **{skupina: 0 for skupina in SKUPINY_LEDU},
                                           "max_tloustka": None, "prvni": None, "posledni": None})
        if kod is not None:
            z["dni_ledu"] += 1
            skupina = KODY_LEDU.get(kod, (None, None, None))[2]
            if skupina:
                z[skupina] += 1
            z["prvni"] = z["prvni"] or den
            z["posledni"] = den
            if tloustka is not None and (z["max_tloustka"] is None or tloustka > z["max_tloustka"]):
                z["max_tloustka"] = tloustka
        if zarustani is not None:
            z["dni_zarustani"] += 1
    s_ledem = [r for r, z in zimy.items() if z["dni_ledu"]]
    if rok is None and zimy:
        rok = max(s_ledem) if s_ledem else max(zimy)
    dny = []
    if rok is not None:
        for den, kod, podil, tloustka, zarustani in spojeni.execute("""
                SELECT day, ice_code, ice_share, ice_cm, overgrowth FROM phenomenon_imgw
                WHERE station_id = ? AND day >= ? AND day < ? ORDER BY day
                """, (stanice_id, f"{rok - 1}-11-01", f"{rok}-11-01")):
            nazev, nazev_pl, skupina = KODY_LEDU.get(kod, (None, None, None)) if kod is not None else (None,) * 3
            dny.append({"den": den, "kod": kod, "nazev": nazev or (f"jev s kódem {kod}" if kod is not None else None),
                        "nazev_pl": nazev_pl, "skupina": skupina, "podil": podil * 10 if podil else None,
                        "tloustka": tloustka, "zarustani": _zarustani(zarustani)})
    return {
        "stanice": stanice_id,
        "rok": rok,
        "skupiny": [{"kod": kod, "nazev": nazev} for kod, nazev in SKUPINY_LEDU.items()],
        "kody": [{"kod": kod, "nazev": nazev, "nazev_pl": nazev_pl, "skupina": skupina}
                 for kod, (nazev, nazev_pl, skupina) in KODY_LEDU.items()],
        "zimy": [zimy[r] for r in sorted(zimy)],
        "dny": dny,
        "zdroj": ZDROJ_DAT_IMGW,
    }


def _zarustani(kod: str | None) -> dict | None:
    if not kod:
        return None
    return {"kod": kod, "rostliny": [{"druh": druh, "stupen": int(cislice), "popis": STUPNE_ZARUSTANI.get(cislice)}
                                     for druh, cislice in zip(ROSTLINY, kod) if cislice != "0"]}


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


# Časové řady a agregace

# přednost mají ověřené řady s krokem co nejbližším požadovanému, provozní data doplňují zbytek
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
    return (zacatek.replace(day=28) + timedelta(days=4)).replace(day=1)


# roztáhne okno na celá období, aby krajní body nebyly průměrem jen z části hodiny/dne/měsíce
def _zarovnej(zacatek: datetime, konec: datetime, krok: str) -> tuple:
    if krok == "puvodni":
        return zacatek, konec
    zaokrouhleny = _zacatek_obdobi(konec, krok)
    if zaokrouhleny < konec:
        konec = _dalsi_obdobi(zaokrouhleny, krok)
    return _zacatek_obdobi(zacatek, krok), konec


# automatický krok podle délky okna, pokud hrubší řada sahá dřív, zvolí se hrubší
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

    prvni = {}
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

    body = {}
    puvod = {}
    delka_useku = {"hodina": timedelta(hours=max_bodu + 1), "den": timedelta(days=max_bodu + 1)}.get(krok)
    for kod, krok_rady, overeno in _zdroje(velicina, krok):
        prepocet = krok_rady != krok               # min/max má smysl jen u přepočítaných průměrů
        prvni = spojeni.execute("""
            SELECT ts FROM observation
            WHERE station_id = ? AND tscon_id = ? AND ts >= ? AND ts < ?
            ORDER BY ts ASC LIMIT 1
        """, (stanice_id, kod, od_text, do_text)).fetchone()
        if prvni is None:
            continue
        posledni = spojeni.execute("""
            SELECT ts FROM observation
            WHERE station_id = ? AND tscon_id = ? AND ts >= ? AND ts < ?
            ORDER BY ts DESC LIMIT 1
        """, (stanice_id, kod, od_text, do_text)).fetchone()
        usek_od = _zacatek_obdobi(z_textu(prvni[0]), krok)
        konec_rady = min(konec, _dalsi_obdobi(_zacatek_obdobi(z_textu(posledni[0]), krok), krok))
        while usek_od < konec_rady:
            usek_do = min(konec_rady, usek_od + delka_useku) if delka_useku is not None else konec_rady
            for obdobi, prumer, nejmensi, nejvetsi in spojeni.execute(f"""
                    SELECT {KLIC_OBDOBI[krok]} AS obdobi, AVG(value), MIN(value), MAX(value)
                    FROM observation
                    WHERE station_id = ? AND tscon_id = ? AND ts >= ? AND ts < ?
                    GROUP BY obdobi
                    LIMIT ?
                    """, (stanice_id, kod, na_text(usek_od), na_text(usek_do), max_bodu + 1)):
                dosavadni = body.get(obdobi)
                if dosavadni is not None and (dosavadni["hodnota"] is not None or prumer is None):
                    continue                           # přednostní řada už toto období vyplnila
                body[obdobi] = {
                    "cas": obdobi,
                    "hodnota": _zaokrouhli(prumer) if prepocet else prumer,
                    "min": nejmensi if prepocet else None,
                    "max": nejvetsi if prepocet else None,
                    "overeno": overeno,
                }
                puvod[obdobi] = kod
                _hlidej_pocet(len(body), max_bodu)
            usek_od = usek_do
    _hlidej_pocet(len(body), max_bodu)
    return [body[k] for k in sorted(body)], Counter(puvod.values())


def _hlidej_pocet(pocet: int, max_bodu: int) -> None:
    if pocet > max_bodu:
        raise ChybaParametru(f"bodů by bylo víc než {max_bodu}; zvolte delší krok nebo kratší období")


def rada(spojeni, stanice_id: str, velicina: str, od: str | None = None, do: str | None = None,
         krok: str = "auto", max_bodu: int = MAX_BODU) -> dict:
    od_cas = precti_cas(od, "od") if od is not None else None
    do_cas = precti_cas(do, "do", konec_dne=True) if do is not None else None
    if od_cas and do_cas and od_cas > do_cas:
        raise ChybaParametru("od musí být dřív než do")

    # hledáme po řadách odpovídajících kroku (přes PK index je to rychlé)
    kandidati = ([(kod, krok_rady) for kod, (v, krok_rady, _) in RADY.items() if v == velicina]
                 if krok == "auto" else [(kod, krok_rady) for kod, krok_rady, _ in _zdroje(velicina, krok)])
    posledni, krok_posledni = None, "puvodni"
    for kod, krok_rady in kandidati:
        cas = spojeni.execute("SELECT MAX(ts) FROM observation WHERE station_id = ? AND tscon_id = ?",
                              (stanice_id, kod)).fetchone()[0]
        if cas is not None and (posledni is None or cas > posledni):
            posledni, krok_posledni = cas, krok_rady
    okno = VYCHOZI_OKNA[krok_posledni if krok == "auto" else krok]

    zacatek = konec = None
    if do_cas is not None:
        konec = do_cas + timedelta(seconds=1)
        zacatek = od_cas if od_cas is not None else konec - okno
    elif posledni is not None:
        konec = z_textu(posledni) + timedelta(seconds=1)
        zacatek = od_cas if od_cas is not None else z_textu(posledni) - okno
        konec = max(konec, zacatek)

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
    if zacatek is None or konec is None:
        vysledek["krok"] = "puvodni" if krok == "auto" else krok
        return vysledek

    if krok == "auto":
        krok = _zvol_krok(spojeni, stanice_id, velicina, zacatek, konec)
    zacatek, konec = _zarovnej(zacatek, konec, krok)
    body, pocty = _nacti_body(spojeni, stanice_id, velicina, krok, zacatek, konec, max_bodu)

    vysledek.update(
        krok=krok,
        od=na_text(zacatek),
        do=na_text(max(zacatek, konec - timedelta(seconds=1))),
        body=body,
        zdroje=[{"ukazatel": kod, "nazev": nazvy.get(kod), "overeno": RADY[kod][2], "bodu": n}
                for kod, n in sorted(pocty.items(), key=lambda p: -p[1])],
    )
    return vysledek


# Předpovědi

def _nazev_predpovedi(spojeni, stanice_id: str, kod: str) -> tuple:
    nazev, jednotka = _ukazatel(spojeni, kod)
    radek = spojeni.execute("SELECT provider FROM station WHERE station_id = ?", (stanice_id,)).fetchone()
    if radek is not None and radek[0] == "IMGW":
        nazev = NAZEV_PREDPOVEDI_IMGW          # v katalogu ČHMÚ je to "Modelová předpověď", komunikát o modelu nemluví
    return nazev, jednotka


def predpoved(spojeni, stanice_id: str, velicina: str, pocatek: str | None = None,
              limity: dict | None = None) -> dict | None:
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

    nazev, jednotka = _nazev_predpovedi(spojeni, stanice_id, kod)
    return {
        "stanice": stanice_id,
        "velicina": velicina,
        "nazev": nazev,
        "jednotka": jednotka,
        "pocatek": pocatek_text,
        "nejvyssi": _nejvyssi(spojeni, stanice_id, velicina, body, limity=limity),
        "body": body,
    }


def _ukazatel(spojeni, kod: str) -> tuple:
    return spojeni.execute("SELECT name, unit FROM indicator WHERE tscon_id = ?", (kod,)).fetchone() or (None, None)


def _nejvyssi(spojeni, stanice_id: str, velicina: str, body: list, limity: dict | None = None) -> dict | None:
    s_hodnotou = [b for b in body if b["hodnota"] is not None]
    if not s_hodnotou:
        return None
    nejvyssi = max(s_hodnotou, key=lambda b: b["hodnota"])
    stav = None
    spa_typ, provider = spojeni.execute("SELECT spa_typ, provider FROM station WHERE station_id = ?",
                                        (stanice_id,)).fetchone() or (None, None)
    if velicina == ("H" if provider == "IMGW" else spa_typ):
        if limity is None:
            zdroj = "imgw" if provider == "IMGW" else "chmu"
            limity = _limity(spojeni, stanice_id, zdroj=zdroj, bez_snq=(provider == "IMGW")).get(stanice_id, {})
        h, q = (nejvyssi["hodnota"], None) if velicina == "H" else (None, nejvyssi["hodnota"])
        stav = urci_stav_imgw(limity, h, q) if provider == "IMGW" else urci_stav(velicina, limity, h, q)
    return {"cas": nejvyssi["cas"], "hodnota": nejvyssi["hodnota"], "stav": stav, "stav_nazev": STAVY.get(stav)}


def _okno_pocatku(od: str | None, do: str | None) -> tuple:
    od_cas = precti_cas(od, "od") if od is not None else None
    do_cas = precti_cas(do, "do", konec_dne=True) if do is not None else None
    if od_cas and do_cas and od_cas > do_cas:
        raise ChybaParametru("od musí být dřív než do")
    return (na_text(od_cas) if od_cas else None), (na_text(do_cas) if do_cas else None)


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
        for pocatek, ts, hodnota in spojeni.execute("""
                SELECT origin_ts, ts, value FROM forecast
                WHERE station_id = ? AND tscon_id = ? AND origin_ts >= ? AND origin_ts <= ?
                ORDER BY origin_ts, ts
                """, (stanice_id, kod, pocatky[0], pocatky[-1])):
            body.setdefault(pocatek, []).append({"cas": ts, "hodnota": hodnota})

    nazev, jednotka = _nazev_predpovedi(spojeni, stanice_id, kod)
    return {
        "stanice": stanice_id,
        "velicina": velicina,
        "nazev": nazev,
        "jednotka": jednotka,
        "behy": [{"pocatek": p, "body": body.get(p, [])} for p in pocatky],
    }


# přesnost předpovědí podle předstihu v hodinách a srovnání se setrvalým stavem
def presnost(spojeni, stanice_id: str, velicina: str, od: str | None = None, do: str | None = None) -> dict:
    od_text, do_text = _okno_pocatku(od, do)
    parametry = {"stanice": stanice_id, "kod_f": velicina + "_F", "kod_o": PROVOZNI[velicina],
                 "od": od_text, "do": do_text}
    provider = (spojeni.execute("SELECT provider FROM station WHERE station_id = ?",
                                (stanice_id,)).fetchone() or (None,))[0]
    # komunikát IMGW vychází po 08:00 UTC s výchozím stavem v 06:00 UTC (<= zahrne i přesné měření v 06:00)
    porovnani = "<=" if provider == "IMGW" else "<"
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
        WITH vychozi AS MATERIALIZED (
            SELECT origin_ts,
                   (SELECT value FROM observation m
                    WHERE m.station_id = :stanice AND m.tscon_id = :kod_o AND m.value IS NOT NULL
                      AND m.ts {porovnani} b.origin_ts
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
               AVG(ABS(v.hodnota - o.value)),
               AVG(CASE WHEN v.hodnota IS NOT NULL THEN ABS(f.value - o.value) END)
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
            "chyba": _zaokrouhli(chyba),                  # bias (kladné = předpověď nad skutečností)
            "abs_chyba": _zaokrouhli(abs_chyba),          # MAE ze všech běhů
            "kv_chyba": _zaokrouhli(math.sqrt(ctverec)),  # RMSE
            "max_chyba": _zaokrouhli(nejvetsi),
            "setrvalost": _zaokrouhli(setrvalost),        # MAE setrvalého stavu
            "abs_chyba_setrvalost": _zaokrouhli(abs_chyba_setrvalost),  # spárovaná MAE předpovědi nad stejnými běhy
            "dvojic_setrvalost": n_setrvalost,
        } for hodin, n, chyba, abs_chyba, ctverec, nejvetsi, n_setrvalost, setrvalost, abs_chyba_setrvalost in radky],
    }


# přesnost předpovědí vodního stavu za celé území (24, 48, 72 h) včetně setrvalosti
def presnost_uzemi(spojeni, dni: int = DNI_PRESNOSTI) -> dict:
    stanice = [(station_id, zdroj, posledni) for zdroj, vyber in VYBER_ZDROJE.items()
               for station_id, posledni in spojeni.execute(f"""
                   SELECT v.station_id, (SELECT MAX(origin_ts) FROM forecast f
                                         WHERE f.station_id = v.station_id AND f.tscon_id = 'H_F')
                   FROM ({vyber}) v""") if posledni is not None]
    konec = max((posledni for _, _, posledni in stanice), default=None)
    od = na_text(z_textu(konec) - timedelta(days=dni)) if konec else None
    vysledek = []
    for station_id, zdroj, posledni in stanice:
        if posledni < od:
            continue
        predstih = {}
        for hodin in PREDSTIHY:
            dvojic, chyba, abs_chyba, setrvalost = _presnost_predstihu(spojeni, station_id, od, hodin, zdroj)
            if dvojic:
                predstih[str(hodin)] = {"dvojic": dvojic, "chyba": _zaokrouhli(chyba),
                                        "abs_chyba": _zaokrouhli(abs_chyba), "setrvalost": _zaokrouhli(setrvalost)}
        if predstih:
            vysledek.append({"stanice": station_id, "zdroj": zdroj, "predstih": predstih})
    return {"dni": dni, "od": od, "do": konec, "velicina": "H",
            "jednotka": _ukazatel(spojeni, PROVOZNI["H"])[1], "predstihy": list(PREDSTIHY), "stanice": vysledek}


# počátky běhů hledáme skokem po indexu, CROSS JOIN drží pořadí spojení proti full scanu měření
def _presnost_predstihu(spojeni, stanice_id: str, od: str, hodin: int, zdroj: str = "chmu") -> tuple:
    porovnani = "<=" if zdroj == "imgw" else "<"
    return spojeni.execute(f"""
        WITH RECURSIVE behy (pocatek) AS (
            SELECT MIN(origin_ts) FROM forecast WHERE station_id = :stanice AND tscon_id = 'H_F' AND origin_ts >= :od
            UNION ALL
            SELECT (SELECT MIN(origin_ts) FROM forecast
                    WHERE station_id = :stanice AND tscon_id = 'H_F' AND origin_ts > pocatek)
            FROM behy WHERE pocatek IS NOT NULL
        ), dvojice AS (
            SELECT f.value AS predpoved, o.value AS skutecnost,
                   (SELECT value FROM observation m
                    WHERE m.station_id = :stanice AND m.tscon_id = 'H' AND m.value IS NOT NULL AND m.ts {porovnani} b.pocatek
                      AND m.ts >= strftime('%Y-%m-%dT%H:%M:%SZ', b.pocatek, '-1 hour')
                    ORDER BY m.ts DESC LIMIT 1) AS vychozi
            FROM behy b
            CROSS JOIN forecast f ON f.station_id = :stanice AND f.tscon_id = 'H_F' AND f.origin_ts = b.pocatek
                           AND f.ts = strftime('%Y-%m-%dT%H:%M:%SZ', b.pocatek, :predstih)
            CROSS JOIN observation o ON o.station_id = :stanice AND o.tscon_id = 'H' AND o.ts = f.ts
            WHERE f.value IS NOT NULL AND o.value IS NOT NULL
        )
        SELECT COUNT(*), AVG(predpoved - skutecnost), AVG(ABS(predpoved - skutecnost)), AVG(ABS(vychozi - skutecnost))
        FROM dvojice WHERE vychozi IS NOT NULL
    """, {"stanice": stanice_id, "od": od, "predstih": f"+{hodin} hours"}).fetchone()


# poslední běh předpovědi pro stanice území (ČHMÚ hodinové, IMGW denní)
def prehled_predpovedi(spojeni, zdroj: str | None = None) -> list[dict]:
    vysledek = []
    if zdroj in (None, "chmu"):
        vysledek += _predpovedi_chmu(spojeni)
    if zdroj in (None, "imgw"):
        vysledek += _predpovedi_imgw(spojeni)
    return vysledek


# u polských stanic včetně stavů jednotlivých dnů (vypršení při víkendu se pozná podle konce předpovědi)
def _predpovedi_imgw(spojeni) -> list[dict]:
    posledni = [(station_id, pocatek) for station_id, pocatek in spojeni.execute("""
        SELECT s.station_id, (SELECT MAX(origin_ts) FROM forecast f
                              WHERE f.station_id = s.station_id AND f.tscon_id = 'H_F')
        FROM station s JOIN station_imgw i ON i.station_id = s.station_id
        WHERE i.basin IS NOT NULL ORDER BY i.basin, s.dbc""") if pocatek is not None]
    if not posledni:
        return []
    hranice = na_text(z_textu(max(pocatek for _, pocatek in posledni)) - PREDPOVED_IMGW_DNI)
    limity = _limity(spojeni, zdroj="imgw", bez_snq=True)
    vysledek = []
    for station_id, pocatek in posledni:
        if pocatek < hranice:
            continue
        lim_stanice = limity.get(station_id, {})
        beh = predpoved(spojeni, station_id, "H", limity=lim_stanice)
        vysledek.append({
            "stanice": station_id,
            "zdroj": "imgw",
            "velicina": "H",
            "jednotka": beh["jednotka"],
            "pocatek": pocatek,
            "konec": beh["body"][-1]["cas"],
            "nejvyssi": beh["nejvyssi"],
            "body": [dict(bod, stav=urci_stav_imgw(lim_stanice, bod["hodnota"], None))
                     for bod in beh["body"]],
        })
    return vysledek


def _predpovedi_chmu(spojeni) -> list[dict]:
    limity = _limity(spojeni, zdroj="chmu")
    kandidati = []
    for station_id, spa_typ in spojeni.execute("""
            SELECT station_id, spa_typ FROM station s
            WHERE chp_2 IS NOT NULL AND EXISTS (SELECT 1 FROM forecast f WHERE f.station_id = s.station_id)
            ORDER BY chp_2, dbc"""):
        mozne = [v for v in ("H", "Q") if spojeni.execute(
            "SELECT 1 FROM forecast WHERE station_id = ? AND tscon_id = ? LIMIT 1", (station_id, v + "_F")).fetchone()]
        if not mozne:
            continue
        velicina = spa_typ if spa_typ in mozne else mozne[0]
        beh = predpoved(spojeni, station_id, velicina, limity=limity.get(station_id, {}))
        if not beh or not beh["body"]:
            continue
        kandidati.append({
            "stanice": station_id,
            "zdroj": "chmu",
            "velicina": velicina,
            "jednotka": beh["jednotka"],
            "pocatek": beh["pocatek"],
            "konec": beh["body"][-1]["cas"],
            "nejvyssi": beh["nejvyssi"],
        })
    if not kandidati:
        return []
    hranice = na_text(z_textu(max(k["pocatek"] for k in kandidati)) - PREDPOVED_CHMU_DNI)
    return [k for k in kandidati if k["pocatek"] >= hranice]


def pocatky_predpovedi(spojeni, stanice_id: str, velicina: str, pocet: int = 50) -> list[dict]:
    return [{"pocatek": pocatek, "od": od, "do": do, "hodnot": n}
            for pocatek, od, do, n in spojeni.execute("""
                SELECT origin_ts, MIN(ts), MAX(ts), COUNT(*) FROM forecast
                WHERE station_id = ? AND tscon_id = ?
                GROUP BY origin_ts
                ORDER BY origin_ts DESC
                LIMIT ?
            """, (stanice_id, velicina + "_F", pocet))]


# výstrahy IMGW platné při poslední kontrole a dosud neexpirované k času ted
def vystrahy(spojeni, ted: datetime) -> dict:
    kontrola = spojeni.execute("SELECT checked_ts FROM source_check WHERE source = 'imgw_vystrahy'").fetchone()
    if kontrola is None:
        return {"zkontrolovano": None, "vystrahy": []}
    radky = spojeni.execute("""
        SELECT number, office, issued_ts, level, event, valid_from, valid_to, probability, course, comment, areas
        FROM warning_imgw WHERE last_seen >= ? AND (valid_to IS NULL OR valid_to > ?)
        ORDER BY level DESC, issued_ts DESC, number
    """, (kontrola[0], na_text(ted))).fetchall()
    vysledek = []
    for cislo, kancelar, vydano, stupen, jev, od, do, pravdepodobnost, prubeh, komentar, oblasti in radky:
        druh, nazev = JEVY_VYSTRAH.get(jev.lower(), ("jiny", jev))
        vysledek.append({
            "cislo": cislo, "kancelar": kancelar, "vydano": vydano, "od": od, "do": do,   # do: null = do odvolání
            "stupen": stupen if stupen > 0 else None,                                     # sucho stupeň nemá
            "druh": druh, "nazev": nazev, "jev": jev, "pravdepodobnost": pravdepodobnost,
            "prubeh": prubeh, "komentar": komentar, "oblasti": _oblasti_vystrahy(json.loads(oblasti), jev),
        })
    return {"zkontrolovano": kontrola[0], "vystrahy": vysledek}


# IMGW v popisu oblasti opakuje vojvodství i jev, odřízneme je a sloučíme duplicitní oblasti
def _oblasti_vystrahy(oblasti: list[dict], jev: str) -> list[dict]:
    podle_nazvu = {}
    for oblast in oblasti:
        casti = [cast.strip() for cast in oblast["opis"].split(",") if cast.strip()]
        if len(casti) > 1 and casti[0].lower() == oblast["wojewodztwo"].lower():
            casti = casti[1:]
        if len(casti) > 1 and casti[-1].lower() == jev.lower():
            casti = casti[:-1]
        podle_nazvu.setdefault(", ".join(casti), []).append(oblast["wojewodztwo"])
    return [{"nazev": nazev, "vojvodstvi": sorted({v for v in vojvodstvi if v})}
            for nazev, vojvodstvi in podle_nazvu.items()]


# Přehled a číselníky

def info(spojeni) -> dict:
    povodi = spojeni.execute("""
        SELECT chp_2, COUNT(*) FROM station WHERE chp_2 IS NOT NULL GROUP BY chp_2 ORDER BY chp_2
    """).fetchall()
    povodi_pl = spojeni.execute("""
        SELECT basin, COUNT(*) FROM station_imgw WHERE basin IS NOT NULL GROUP BY basin ORDER BY basin
    """).fetchall()
    nazvy_pl = povodi_imgw()
    # dotaz po stanicích přes index místo full scanu celé tabulky forecast (H_F i Q_F)
    posledni_predpoved = spojeni.execute("""
        SELECT MAX(cas) FROM (
            SELECT (SELECT MAX(origin_ts) FROM forecast f
                    WHERE f.station_id = s.station_id AND f.tscon_id = 'H_F') AS cas
            FROM station s WHERE s.chp_2 IS NOT NULL
            UNION ALL
            SELECT (SELECT MAX(origin_ts) FROM forecast f
                    WHERE f.station_id = s.station_id AND f.tscon_id = 'Q_F')
            FROM station s WHERE s.chp_2 IS NOT NULL
        )
    """).fetchone()[0]
    posledni_predpoved_pl = spojeni.execute("""
        SELECT MAX((SELECT MAX(origin_ts) FROM forecast f
                    WHERE f.station_id = i.station_id AND f.tscon_id = 'H_F'))
        FROM station_imgw i WHERE i.basin IS NOT NULL
    """).fetchone()[0]
    jednotky = _jednotky(spojeni)
    return {
        "posledni_mereni": nejnovejsi_mereni(spojeni),
        "posledni_predpoved": posledni_predpoved,
        "katalog_stanic": spojeni.execute(
            "SELECT MAX(source_created) FROM station WHERE provider = 'CHMU'").fetchone()[0],
        "stanic": sum(n for _, n in povodi),
        "povodi": [{"kod": kod, "nazev": POVODI.get(kod, kod), "stanic": n} for kod, n in povodi],
        "veliciny": [{"kod": v, "nazev": n, "jednotka": jednotky.get(PROVOZNI[v])}
                     for v, n in VELICINY.items()],
        "kroky": list(KROKY),
        "stavy": [{"kod": k, "nazev": n} for k, n in STAVY.items()],
        "tendence": [{"kod": k, "nazev": n} for k, n in TENDENCE.items()],
        "imgw": {
            "posledni_mereni": nejnovejsi_mereni(spojeni, "imgw") if povodi_pl else None,
            "posledni_predpoved": posledni_predpoved_pl,
            "stanic": sum(n for _, n in povodi_pl),
            "povodi": [{"kod": kod, "nazev": (nazvy_pl.get(kod) or {}).get("nazev", kod),
                        "nazev_pl": (nazvy_pl.get(kod) or {}).get("nazev_pl"),
                        "toky": (nazvy_pl.get(kod) or {}).get("toky"), "stanic": n} for kod, n in povodi_pl],
            "obdobi_normalu": OBDOBI_NORMALU,
            "zdroj": ZDROJ_DAT_IMGW,
            "atribuce": list(ATRIBUCE_IMGW),
        },
    }


def ukazatele(spojeni) -> list[dict]:
    return [{"kod": kod, "nazev": nazev, "jednotka": jednotka}
            for kod, nazev, jednotka in spojeni.execute(
                "SELECT tscon_id, name, unit FROM indicator ORDER BY tscon_id")]
