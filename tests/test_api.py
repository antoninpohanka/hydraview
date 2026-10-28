"""
test_api.py -- automatické testy webového API (backend/api.py) a čtení
z databáze (backend/dotazy.py).

Spuštění ze složky projektu, spolu s ostatními testy:
    python -m unittest -v

Testy nesahají na skutečnou databázi data/hydro.sqlite. Pokusnou databázi
s několika stanicemi postaví v dočasné složce a API se na ni ptá přes
TestClient z FastAPI (dotazy jdou rovnou do aplikace, server se nespouští).
"""

import csv
import hashlib
import io
import os
import sqlite3
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from backend import api, db, dotazy, export

A = "0-203-1-294000"      # Bohumín: SPA podle H, předpověď, historická data
B = "0-203-1-277000"      # Šance pod nádrží: SPA podle Q, teplota
C = "0-203-1-247900"      # Odry náhon: bez limitů SPA, jen limit sucha
D = "0-203-1-001000"      # Špindlerův Mlýn: mimo zájmové území
E = "0-203-1-257000"      # Svinov: poslední měření o 36 hodin starší než nejnovější
F = "0-203-1-999999"      # umělá stanice bez souřadnic a bez dat
G = "0-203-1-888888"      # umělá: poslední měření přesně 6 h před nejnovějším, výpadek před 3 h
K = "0-203-1-777777"      # umělá: poslední měření 6 h 10 min před nejnovějším

NEJNOVEJSI = "2026-10-18T12:00:00Z"      # poslední měření v území (stanice A, B, C)


def casy(od: str, do: str, minut: int = 10) -> list[str]:
    """Časy od `od` do `do` včetně po `minut` minutách, v tvaru jako v databázi."""
    cas = datetime.fromisoformat(od[:-1]).replace(tzinfo=timezone.utc)
    konec = datetime.fromisoformat(do[:-1]).replace(tzinfo=timezone.utc)
    vysledek = []
    while cas <= konec:
        vysledek.append(cas.strftime("%Y-%m-%dT%H:%M:%SZ"))
        cas += timedelta(minutes=minut)
    return vysledek


def vodni_stav_a(ts: str) -> float:
    """Vodní stav stanice A: 150 cm, od 18. 10. 9:00 rovnoměrně stoupá na 170 cm ve 12:00."""
    if ts <= "2026-10-18T09:00:00Z":
        return 150.0
    minut = (datetime.fromisoformat(ts[:-1]) - datetime(2026, 10, 18, 9)).total_seconds() / 60
    return 150 + minut / 180 * 20


def postav_databazi(cesta: str) -> None:
    """Pokusná databáze se stanicemi A až F; podrobnosti v komentářích u konstant výš."""
    spojeni = db.pripoj(cesta)
    vytvoreno = "2026-10-17T23:00:04Z"
    with spojeni:
        spojeni.executemany("INSERT INTO indicator VALUES (?, ?, ?, ?, ?)", [
            ("H", "Vodní stav", "CM", "cm", vytvoreno),
            ("Q", "Průtok", "M3_S", "m3/s", vytvoreno),
            ("TH", "Teplota vody", "0C", "°C", vytvoreno),
            ("H_F", "Modelová předpověď vodního stavu", "CM", "cm", vytvoreno),
            ("Q_F", "Modelová předpověď průtoku", "M3_S", "m3/s", vytvoreno),
            ("HC", "Měřené okamžité vodní stavy", "CM", "cm", vytvoreno),
            ("HH", "Průměrné hodinové vodní stavy", "CM", "cm", vytvoreno),
            ("HD", "Průměrné denní vodní stavy", "CM", "cm", vytvoreno),
            ("QD", "Průměrné denní průtoky", "M3_S", "m3/s", vytvoreno),
            ("QM", "Průměrné měsíční průtoky", "M3_S", "m3/s", vytvoreno),
            ("TD", "Průměrné denní teploty vody", "0C", "°C", vytvoreno),
            ("TM", "Průměrné měsíční teploty vody", "0C", "°C", vytvoreno),
        ])
        spojeni.executemany("INSERT INTO station VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [
            (A, "294000", "Bohumín", "Odra", 49.9211635, 18.3281217, "H", 1, 4662.0, "2-03-02-0110", "2-03", vytvoreno),
            (B, "277000", "Šance pod nádrží", "Ostravice", 49.51, 18.42, "Q", 0, 146.0, None, "2-03", vytvoreno),
            (C, "247900", "Odry náhon", "Odra", 49.66, 17.83, "H", 0, None, None, "2-01", vytvoreno),
            (D, "001000", "Špindlerův Mlýn", "Labe", 50.72, 15.60, "H", 0, None, None, None, vytvoreno),
            (E, "257000", "Svinov", "Opava", 49.81, 18.20, "H", 1, None, None, "2-02", vytvoreno),
            (F, "999999", "Bez souřadnic", None, None, None, None, 0, None, None, "2-04", vytvoreno),
            (G, "888888", "Na hraně stáří", "Opava", 49.9, 17.9, "H", 0, None, None, "2-02", vytvoreno),
            (K, "777777", "Za hranou stáří", "Opava", 49.9, 17.8, "H", 0, None, None, "2-02", vytvoreno),
        ])
        spojeni.executemany("INSERT INTO station_limit VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
            (A, "H", "CM", 144.0, 400.0, 500.0, 600.0, 686.0, vytvoreno),
            (A, "Q", "M3_S", 8.36, 288.0, 510.0, 896.0, 1450.0, vytvoreno),
            (B, "H", "CM", 30.0, None, None, None, None, vytvoreno),
            (B, "Q", "M3_S", 0.26, 50.0, 80.0, 120.0, 200.0, vytvoreno),
            (C, "H", "CM", 22.0, None, None, None, None, vytvoreno),
            (C, "Q", "M3_S", None, None, None, None, None, vytvoreno),
            (E, "H", "CM", 100.0, 200.0, 300.0, 400.0, 500.0, vytvoreno),
            (G, "H", "CM", 10.0, 300.0, 400.0, 500.0, 600.0, vytvoreno),
            (K, "H", "CM", 10.0, 300.0, 400.0, 500.0, 600.0, vytvoreno),
        ])

        mereni = []
        for ts in casy("2026-10-10T00:00:00Z", NEJNOVEJSI):
            mereni.append((A, "H", ts, vodni_stav_a(ts)))
            mereni.append((A, "Q", ts, 9.0))
        for ts in casy("2026-10-18T00:00:00Z", NEJNOVEJSI):
            mereni += [(B, "H", ts, 50.0), (B, "Q", ts, 100.0), (B, "TH", ts, 12.5)]
            if not "2026-10-18T08:20:00Z" <= ts <= "2026-10-18T09:00:00Z":    # výpadek: tendence nejde určit
                mereni.append((C, "H", ts, 20.0))
        for ts in casy("2026-10-18T00:00:00Z", "2026-10-18T06:00:00Z"):
            if ts not in ("2026-10-18T02:50:00Z", "2026-10-18T03:00:00Z"):     # před 3 h chybí, 2:40 stačí
                mereni.append((G, "H", ts, 100.0 if ts < "2026-10-18T03:00:00Z" else 118.0))
        for ts in casy("2026-10-18T00:00:00Z", "2026-10-18T05:50:00Z"):
            mereni.append((K, "H", ts, 100.0))
        for ts in casy("2026-10-16T00:00:00Z", "2026-10-17T00:00:00Z"):
            mereni.append((E, "H", ts, 250.0))
        mereni.append((D, "H", "2026-10-18T13:00:00Z", 80.0))        # novější než území, nesmí se počítat
        # přelom roku: denní ověřené v prosinci, provozní 31. 12. (přednost má ověřené) a v lednu
        for ts in casy("2025-12-01T00:00:00Z", "2025-12-31T00:00:00Z", 24 * 60):
            mereni.append((A, "HD", ts, None if ts.startswith("2025-12-29") else 140.0))
            mereni.append((A, "QD", ts, 5.0))
        for ts in casy("2025-12-29T00:00:00Z", "2025-12-29T23:50:00Z"):
            mereni.append((A, "H", ts, 555.0))                       # doplní den, kde ověřená hodnota chybí
        for ts in casy("2025-12-31T00:00:00Z", "2026-01-05T23:50:00Z"):
            mereni.append((A, "H", ts, 999.0 if ts < "2026-01-01" else 160.0))
        for mesic in range(1, 13):
            mereni.append((A, "QM", f"2025-{mesic:02d}-01T00:00:00Z", float(mesic)))
        for ts in casy("2025-01-01T00:00:00Z", "2025-12-31T00:00:00Z", 24 * 60):
            mereni.append((A, "TD", ts, 8.0))                             # teplota jen z historical
        mereni.append((A, "HC", "2024-05-01T06:00:00Z", 120.0))
        mereni.append((A, "H", "2026-10-09T12:00:00Z", None))           # chybějící hodnota
        spojeni.executemany("INSERT INTO observation VALUES (?, ?, ?, ?)", mereni)

        predpovedi = []
        for pocatek, posun in (("2026-10-17T05:00:00Z", 0.0), ("2026-10-18T05:00:00Z", 10.0)):
            for i, ts in enumerate(casy(pocatek, "2026-10-21T00:00:00Z", 60)[:66]):
                predpovedi.append((A, "H_F", pocatek, ts, 150.0 + i + posun))
                predpovedi.append((A, "Q_F", pocatek, ts, 9.0 + posun))
        spojeni.executemany("INSERT INTO forecast VALUES (?, ?, ?, ?, ?)", predpovedi)
    spojeni.close()


def otisk(cesta: str) -> str:
    """SHA-256 souboru: pozná, jestli se soubor změnil."""
    with open(cesta, "rb") as soubor:
        return hashlib.sha256(soubor.read()).hexdigest()


class SPokusnouDatabazi(unittest.TestCase):
    """Společný základ: jedna pokusná databáze pro celou třídu, API na ni napojené."""

    @classmethod
    def setUpClass(cls):
        cls.slozka = tempfile.TemporaryDirectory()
        cls.databaze = os.path.join(cls.slozka.name, "hydro.sqlite")
        postav_databazi(cls.databaze)
        cls.klient = TestClient(api.vytvor_aplikaci(cls.databaze, frontend=None))

    @classmethod
    def tearDownClass(cls):
        cls.slozka.cleanup()

    def get(self, adresa: str, kod: int = 200):
        """GET na API; zkontroluje stavový kód a vrátí odpověď."""
        odpoved = self.klient.get(adresa)
        self.assertEqual(odpoved.status_code, kod, odpoved.text)
        return odpoved

    def json(self, adresa: str, kod: int = 200):
        return self.get(adresa, kod).json()


# ---------------------------------------------------------------------------
# Čisté funkce bez databáze
# ---------------------------------------------------------------------------

class TestCasu(unittest.TestCase):

    def precti(self, text, konec_dne=False):
        return dotazy.na_text(dotazy.precti_cas(text, "od", konec_dne))

    def test_samotne_datum_je_zacatek_nebo_konec_dne(self):
        self.assertEqual(self.precti("2026-10-18"), "2026-10-18T00:00:00Z")
        self.assertEqual(self.precti("2026-10-18", konec_dne=True), "2026-10-18T23:59:59Z")

    def test_cas_bez_posunu_je_utc(self):
        self.assertEqual(self.precti("2026-10-18T15:10"), "2026-10-18T15:10:00Z")
        self.assertEqual(self.precti("2026-10-18T15:10:00"), "2026-10-18T15:10:00Z")

    def test_pismeno_z_a_posun(self):
        self.assertEqual(self.precti("2026-10-18T15:10:00Z"), "2026-10-18T15:10:00Z")
        self.assertEqual(self.precti("2026-10-18T15:10:00z"), "2026-10-18T15:10:00Z")
        self.assertEqual(self.precti("2026-10-18T17:10:00+02:00"), "2026-10-18T15:10:00Z")

    def test_cas_z_javascriptu_s_milisekundami(self):
        # Date.toISOString() v prohlížeči dává milisekundy
        self.assertEqual(self.precti("2026-10-18T15:10:00.123Z"), "2026-10-18T15:10:00Z")
        self.assertEqual(self.precti("2026-10-18T15:10:00.5Z"), "2026-10-18T15:10:00Z")

    def test_plus_z_adresy_dorazi_jako_mezera(self):
        self.assertEqual(self.precti("2026-10-18T17:10:00 02:00"), "2026-10-18T15:10:00Z")

    def test_stejne_tvary_na_vsech_verzich_pythonu(self):
        # Python 3.11+ by sám přijal i tyhle zápisy, 3.10 ne; API je odmítá všude
        for text in ("20261018", "2026-10-18Z", "2026-W42-1", "2026-10-18T15:10:00+0200", "2026-10-18T15:10.5"):
            with self.subTest(text=text), self.assertRaises(dotazy.ChybaParametru):
                dotazy.precti_cas(text, "od")

    def test_nesmysl_je_chyba_parametru(self):
        for text in ("", "nesmysl", "2026-13-01", "2026-10-18T25:00", "18. 10. 2026"):
            with self.subTest(text=text), self.assertRaises(dotazy.ChybaParametru):
                dotazy.precti_cas(text, "od")

    def test_rok_mimo_rozsah(self):
        for text in ("1700-01-01", "9999-12-31", "0001-01-01T00:00:00+01:00"):
            with self.subTest(text=text), self.assertRaises(dotazy.ChybaParametru):
                dotazy.precti_cas(text, "od")


class TestStavu(unittest.TestCase):
    """Pravidla stavu stanice (dotazy.urci_stav) na limitech Bohumína a umělých stanic."""

    BOHUMIN = {"H": {"sucho": 144.0, "spa1": 400.0, "spa2": 500.0, "spa3": 600.0, "q50": 686.0},
               "Q": {"sucho": 8.36, "spa1": 288.0, "spa2": 510.0, "spa3": 896.0, "q50": 1450.0}}

    def stav(self, h=None, q=None, spa_typ="H", limity=None):
        return dotazy.urci_stav(spa_typ, self.BOHUMIN if limity is None else limity, h, q)

    def test_stupne_podle_vodniho_stavu(self):
        self.assertEqual(self.stav(h=399.9, q=100), "normalni")
        self.assertEqual(self.stav(h=400, q=100), "spa1")       # dosažení limitu už je stupeň
        self.assertEqual(self.stav(h=500, q=100), "spa2")
        self.assertEqual(self.stav(h=650, q=100), "spa3")
        self.assertEqual(self.stav(h=686, q=100), "extremni")

    def test_extremni_jen_ve_3_spa(self):
        # Fulnek: úroveň Q50 (182) je pod 3. SPA (230), C14
        fulnek = {"H": {"sucho": 10.0, "spa1": 140.0, "spa2": 180.0, "spa3": 230.0, "q50": 182.0}}
        self.assertEqual(self.stav(h=200, limity=fulnek), "spa2")
        self.assertEqual(self.stav(h=230, limity=fulnek), "extremni")

    def test_stupne_podle_prutoku_u_spa_typ_q(self):
        sance = {"H": {"sucho": 30.0}, "Q": {"sucho": 0.26, "spa1": 50.0, "spa2": 80.0, "spa3": 120.0, "q50": 200.0}}
        self.assertEqual(self.stav(h=9999, q=10, spa_typ="Q", limity=sance), "normalni")   # H se nepočítá
        self.assertEqual(self.stav(h=10, q=80, spa_typ="Q", limity=sance), "spa2")

    def test_sucho_podle_prutoku_pod_q355(self):
        self.assertEqual(self.stav(h=150, q=8.35), "sucho")
        self.assertEqual(self.stav(h=150, q=8.36), "normalni")   # „pod Q355“, rovnost ještě ne

    def test_sucho_podle_vodniho_stavu_bez_prutoku(self):
        self.assertEqual(self.stav(h=144), "sucho")              # Bohumín 18. 10. 2026: 144 cm = Sucho
        self.assertEqual(self.stav(h=145), "normalni")

    def test_prutok_ma_u_sucha_prednost(self):
        self.assertEqual(self.stav(h=140, q=9.0), "normalni")

    def test_extremni_podle_prutoku(self):
        sance = {"Q": {"sucho": 0.26, "spa1": 50.0, "spa2": 80.0, "spa3": 120.0, "q50": 200.0}}
        self.assertEqual(self.stav(q=199.9, spa_typ="Q", limity=sance), "spa3")
        self.assertEqual(self.stav(q=200, spa_typ="Q", limity=sance), "extremni")

    def test_zaporny_vodni_stav(self):
        # Zlaté Hory: limit sucha −3 cm (C15)
        zlate_hory = {"H": {"sucho": -3.0, "spa1": 150.0, "spa2": 180.0, "spa3": 210.0}}
        self.assertEqual(self.stav(h=-3, limity=zlate_hory), "sucho")
        self.assertEqual(self.stav(h=-2.5, limity=zlate_hory), "normalni")

    def test_bez_limitu_spa(self):
        nahon = {"H": {"sucho": 22.0}}
        self.assertEqual(self.stav(h=50, limity=nahon), "bez_limitu")
        self.assertEqual(self.stav(h=20, limity=nahon), "sucho")
        self.assertEqual(self.stav(h=50, spa_typ=None, limity={}), "bez_limitu")

    def test_bez_dat(self):
        self.assertEqual(self.stav(), "bez_dat")
        sance = {"Q": {"spa1": 50.0, "spa2": 80.0, "spa3": 120.0}}
        self.assertEqual(self.stav(h=100, spa_typ="Q", limity=sance), "bez_dat")   # chybí rozhodný průtok

    def test_tendence_podle_hpps(self):
        for zmena, ocekavana in ((None, None), (0, "setrvaly"), (15, "setrvaly"), (15.1, "stoupajici"),
                                 (30, "stoupajici"), (30.1, "rychle_stoupajici"), (-10, "setrvaly"),
                                 (-10.1, "klesajici"), (-20, "klesajici"), (-20.1, "rychle_klesajici")):
            with self.subTest(zmena=zmena):
                self.assertEqual(dotazy.urci_tendenci(zmena), ocekavana)


# ---------------------------------------------------------------------------
# API na pokusné databázi
# ---------------------------------------------------------------------------

class TestPrehledu(SPokusnouDatabazi):

    def test_info(self):
        info = self.json("/api/info")
        self.assertEqual(info["posledni_mereni"], NEJNOVEJSI)      # stanice D mimo území se nepočítá
        self.assertEqual(info["posledni_predpoved"], "2026-10-18T05:00:00Z")
        self.assertEqual(info["stanic"], 7)
        self.assertEqual([p["kod"] for p in info["povodi"]], ["2-01", "2-02", "2-03", "2-04"])
        self.assertEqual(info["povodi"][2], {"kod": "2-03", "nazev": dotazy.POVODI["2-03"], "stanic": 2})
        self.assertIn({"kod": "sucho", "nazev": "Sucho"}, info["stavy"])
        self.assertEqual(info["veliciny"][2], {"kod": "T", "nazev": "Teplota vody", "jednotka": "°C"})
        self.assertIn("CC BY 4.0", info["zdroj_dat"])

    def test_ukazatele(self):
        kody = [u["kod"] for u in self.json("/api/ukazatele")]
        self.assertEqual(kody, sorted(kody))
        self.assertIn("H_F", kody)

    def test_uvodni_stranka_presmeruje_na_dokumentaci(self):
        odpoved = self.klient.get("/", follow_redirects=False)
        self.assertIn(odpoved.status_code, (302, 307))
        self.assertEqual(odpoved.headers["location"], "/docs")

    def test_dokumentace_jde_vytvorit(self):
        cesty = self.json("/openapi.json")["paths"]
        self.assertIn("/api/stanice/{stanice_id}/rada", cesty)
        self.get("/docs")


class TestSeznamuStanic(SPokusnouDatabazi):

    def setUp(self):
        self.prvky = {p["id"]: p for p in self.json("/api/stanice")["features"]}

    def test_geojson(self):
        data = self.json("/api/stanice")
        self.assertEqual(data["type"], "FeatureCollection")
        bohumin = self.prvky[A]
        self.assertEqual(bohumin["type"], "Feature")
        self.assertEqual(bohumin["geometry"], {"type": "Point", "coordinates": [18.3281217, 49.9211635]})
        self.assertNotIn("lat", bohumin["properties"])

    def test_jen_stanice_uzemi(self):
        self.assertEqual(set(self.prvky), {A, B, C, E, F, G, K})

    def test_stanice_bez_souradnic(self):
        self.assertIsNone(self.prvky[F]["geometry"])

    def test_stavy(self):
        stavy = {sid: p["properties"]["stav"] for sid, p in self.prvky.items()}
        self.assertEqual(stavy, {A: "normalni", B: "spa2", C: "sucho", E: "bez_dat", F: "bez_dat",
                                 G: "normalni", K: "bez_dat"})
        self.assertEqual(self.prvky[B]["properties"]["stav_nazev"], "2. SPA – pohotovost")

    def test_aktualni_hodnoty(self):
        a = self.prvky[A]["properties"]
        self.assertEqual((a["cas"], a["H"], a["Q"], a["T"]), (NEJNOVEJSI, 170.0, 9.0, None))
        self.assertEqual(self.prvky[B]["properties"]["T"], 12.5)
        e = self.prvky[E]["properties"]                          # starou hodnotu nevydává za aktuální
        self.assertEqual((e["cas"], e["H"]), (None, None))

    def test_hranice_stari_dat(self):
        g, k = self.prvky[G]["properties"], self.prvky[K]["properties"]
        self.assertEqual((g["cas"], g["H"]), ("2026-10-18T06:00:00Z", 118.0))     # přesně 6 h: ještě aktuální
        self.assertEqual((k["cas"], k["H"]), (None, None))                        # o 10 min víc: už ne

    def test_tendence(self):
        a = self.prvky[A]["properties"]
        self.assertEqual((a["zmena_3h"], a["tendence"]), (20.0, "stoupajici"))
        self.assertEqual(self.prvky[B]["properties"]["tendence"], "setrvaly")
        self.assertIsNone(self.prvky[E]["properties"]["tendence"])

    def test_tendence_pri_vypadku(self):
        g = self.prvky[G]["properties"]               # hodnota ve 3:00 chybí, bere se 2:40 (do 30 min)
        self.assertEqual((g["zmena_3h"], g["tendence"]), (18.0, "stoupajici"))
        c = self.prvky[C]["properties"]               # 8:20 až 9:00 chybí, 8:10 je moc staré
        self.assertEqual((c["zmena_3h"], c["tendence"]), (None, None))

    def test_predpoved(self):
        self.assertTrue(self.prvky[A]["properties"]["predpoved"])
        self.assertFalse(self.prvky[E]["properties"]["predpoved"])     # podle tabulky, ne podle katalogu

    def test_filtr_povodi(self):
        data = self.json("/api/stanice?povodi=2-03")
        self.assertEqual({p["id"] for p in data["features"]}, {A, B})
        self.json("/api/stanice?povodi=2-05", kod=422)


class TestDetailuStanice(SPokusnouDatabazi):

    def test_podle_wigos_i_cisla(self):
        self.assertEqual(self.json(f"/api/stanice/{A}"), self.json("/api/stanice/294000"))

    def test_obsah(self):
        detail = self.json("/api/stanice/294000")
        self.assertEqual(detail["nazev"], "Bohumín")
        self.assertEqual(detail["povodi_nazev"], dotazy.POVODI["2-03"])
        self.assertEqual(detail["plocha_povodi_km2"], 4662.0)
        self.assertEqual(detail["limity"]["H"]["sucho"], 144.0)
        self.assertEqual(detail["limity"]["Q"]["q50"], 1450.0)
        self.assertEqual(detail["limity"]["Q"]["jednotka"], "m3/s")
        self.assertEqual(detail["aktualni"]["stav"], "normalni")
        self.assertEqual(detail["predpovedi"], {"H": "2026-10-18T05:00:00Z", "Q": "2026-10-18T05:00:00Z"})

    def test_rady_a_veliciny(self):
        detail = self.json("/api/stanice/294000")
        rady = {r["ukazatel"]: r for r in detail["rady"]}
        self.assertEqual(set(rady), {"H", "Q", "HC", "HD", "QD", "QM", "TD"})
        self.assertFalse(rady["H"]["overeno"])
        self.assertTrue(rady["HC"]["overeno"])
        self.assertEqual(rady["QM"]["hodnot"], 12)
        veliciny = {v["velicina"]: v for v in detail["veliciny"]}
        self.assertEqual(set(veliciny), {"H", "Q", "T"})
        self.assertEqual(veliciny["T"]["do"], "2025-12-31T00:00:00Z")
        # HC graf nepoužívá, proto se do rozsahu vodního stavu nepočítá (je z roku 2024)
        self.assertEqual((veliciny["H"]["od"], veliciny["H"]["do"]), ("2025-12-01T00:00:00Z", NEJNOVEJSI))

    def test_stara_data_jsou_v_poslednich(self):
        aktualni = self.json(f"/api/stanice/{E}")["aktualni"]
        self.assertEqual(aktualni["stav"], "bez_dat")
        self.assertEqual(aktualni["posledni"]["H"], {"cas": "2026-10-17T00:00:00Z", "hodnota": 250.0})

    def test_stanice_mimo_uzemi_jde_otevrit(self):
        self.assertEqual(self.json("/api/stanice/001000")["id"], D)

    def test_neznama_stanice(self):
        self.assertIn("v databázi není", self.json("/api/stanice/123", kod=404)["detail"])


class TestRady(SPokusnouDatabazi):

    def rada(self, parametry: str = "", stanice: str = "294000", kod: int = 200):
        return self.json(f"/api/stanice/{stanice}/rada?{parametry}", kod)

    def test_vychozi_okno_je_tyden_po_10_minutach(self):
        rada = self.rada()
        self.assertEqual((rada["krok"], rada["od"], rada["do"]), ("puvodni", "2026-10-11T12:00:00Z", NEJNOVEJSI))
        self.assertEqual(len(rada["body"]), 7 * 144 + 1)
        self.assertEqual(rada["body"][-1], {"cas": NEJNOVEJSI, "hodnota": 170.0, "min": None, "max": None,
                                            "overeno": False})
        self.assertEqual(rada["zdroje"], [{"ukazatel": "H", "nazev": "Vodní stav", "overeno": False,
                                           "bodu": 1009}])

    def test_od_a_do_vcetne(self):
        rada = self.rada("od=2026-10-18T11:00:00Z&do=2026-10-18T11:30:00Z&krok=puvodni")
        self.assertEqual([b["cas"][11:16] for b in rada["body"]], ["11:00", "11:10", "11:20", "11:30"])

    def test_samotne_datum_do_je_cely_den(self):
        rada = self.rada("od=2026-10-17&do=2026-10-17&krok=puvodni")
        self.assertEqual(len(rada["body"]), 144)
        self.assertEqual(rada["do"], "2026-10-17T23:59:59Z")

    def test_chybejici_hodnota_zustane_mezerou(self):
        rada = self.rada("od=2026-10-09T12:00:00Z&do=2026-10-10T00:00:00Z&krok=puvodni")
        self.assertEqual([(b["cas"], b["hodnota"]) for b in rada["body"]],
                         [("2026-10-09T12:00:00Z", None), ("2026-10-10T00:00:00Z", 150.0)])

    def test_hodinove_prumery(self):
        rada = self.rada("od=2026-10-18T10:00:00Z&do=2026-10-18T10:59:00Z&krok=hodina")
        self.assertEqual(len(rada["body"]), 1)
        bod = rada["body"][0]
        hodnoty = [vodni_stav_a(ts) for ts in casy("2026-10-18T10:00:00Z", "2026-10-18T10:50:00Z")]
        self.assertEqual(bod["cas"], "2026-10-18T10:00:00Z")
        self.assertAlmostEqual(bod["hodnota"], sum(hodnoty) / 6, places=3)
        self.assertEqual((bod["min"], bod["max"]), (min(hodnoty), max(hodnoty)))
        self.assertFalse(bod["overeno"])

    def test_okno_se_zarovna_na_cela_obdobi(self):
        rada = self.rada("od=2026-10-17T10:20:00Z&do=2026-10-17T12:10:00Z&krok=hodina")
        self.assertEqual((rada["od"], rada["do"]), ("2026-10-17T10:00:00Z", "2026-10-17T12:59:59Z"))
        self.assertEqual(len(rada["body"]), 3)

    def test_overena_data_maji_prednost(self):
        rada = self.rada("od=2025-12-30&do=2026-01-01&krok=den")
        self.assertEqual([(b["cas"][:10], b["hodnota"], b["overeno"]) for b in rada["body"]],
                         [("2025-12-30", 140.0, True), ("2025-12-31", 140.0, True), ("2026-01-01", 160.0, False)])
        self.assertEqual({z["ukazatel"]: z["bodu"] for z in rada["zdroje"]}, {"HD": 2, "H": 1})

    def test_chybejici_overenou_hodnotu_doplni_provozni(self):
        bod = self.rada("od=2025-12-29&do=2025-12-29&krok=den")["body"][0]
        self.assertEqual((bod["hodnota"], bod["overeno"]), (555.0, False))

    def test_prime_hodnoty_nemaji_min_a_max(self):
        bod = self.rada("od=2025-12-30&do=2025-12-30&krok=den")["body"][0]
        self.assertEqual((bod["min"], bod["max"]), (None, None))

    def test_auto_pres_novy_rok_vezme_denni_krok(self):
        # 15 dní by byly hodiny, ale ty jsou jen od 31. 12.; denní ověřená data začínají dřív
        rada = self.rada("od=2025-12-20&do=2026-01-03")
        self.assertEqual(rada["krok"], "den")
        self.assertEqual(len(rada["body"]), 15)
        self.assertEqual(rada["body"][0]["cas"], "2025-12-20T00:00:00Z")

    def test_auto_kratke_okno_s_provoznimi_daty(self):
        self.assertEqual(self.rada("od=2026-10-15&do=2026-10-18")["krok"], "puvodni")
        self.assertEqual(self.rada("od=2026-10-01&do=2026-10-18")["krok"], "hodina")

    def test_auto_do_peti_let_po_dnech(self):
        self.assertEqual(self.rada("velicina=T&od=2023-01-01&do=2025-12-31")["krok"], "den")
        self.assertEqual(self.rada("velicina=T&od=2019-01-01&do=2025-12-31")["krok"], "mesic")

    def test_auto_bez_dat_v_okne(self):
        rada = self.rada("od=2020-01-01&do=2020-01-05")
        self.assertEqual((rada["krok"], rada["body"]), ("puvodni", []))

    def test_posun_v_adrese_se_znakem_plus(self):
        # nezakódované + v adrese přijde jako mezera; API ho musí přečíst stejně
        rada = self.rada("od=2026-10-18T13:00:00+02:00&do=2026-10-18T13:30:00+02:00&krok=puvodni")
        self.assertEqual([b["cas"] for b in rada["body"]][:1], ["2026-10-18T11:00:00Z"])
        self.assertEqual(len(rada["body"]), 4)

    def test_mesicni_prutoky(self):
        rada = self.rada("velicina=Q&od=2025-01-01&do=2025-12-31&krok=mesic")
        self.assertEqual([b["hodnota"] for b in rada["body"]], [float(m) for m in range(1, 13)])
        self.assertTrue(all(b["overeno"] for b in rada["body"]))

    def test_vychozi_okno_podle_nejnovejsi_rady(self):
        self.assertEqual(self.rada("velicina=T", stanice="277000")["krok"], "puvodni")   # B: po 10 minutách
        rada = self.rada("velicina=T")                                 # A: jen denní průměry za rok 2025
        self.assertEqual((rada["krok"], rada["od"], rada["do"]),
                         ("den", "2024-12-31T00:00:00Z", "2025-12-31T23:59:59Z"))
        self.assertEqual(len(rada["body"]), 365)
        prazdna = self.rada("velicina=T", stanice="247900")            # C: teplotu nemá
        self.assertEqual((prazdna["body"], prazdna["od"], prazdna["do"]), ([], None, None))

    def test_od_po_poslednich_datech(self):
        rada = self.rada("od=2026-11-01")
        self.assertEqual(rada["body"], [])

    def test_stanice_bez_dat(self):
        self.assertEqual(self.rada(stanice="999999")["body"], [])

    def test_chybne_parametry(self):
        self.assertIn("od musí být dřív", self.rada("od=2026-10-18&do=2026-10-17", kod=422)["detail"])
        self.assertIn("není datum", self.rada("od=zitra", kod=422)["detail"])
        self.rada("krok=tyden", kod=422)
        self.rada("velicina=X", kod=422)
        self.rada(stanice="123", kod=404)

    def test_omezeni_poctu_bodu(self):
        spojeni = dotazy.otevri_pro_cteni(self.databaze)
        try:
            with self.assertRaises(dotazy.ChybaParametru):
                dotazy.rada(spojeni, A, "H", "2026-10-10", "2026-10-18", "puvodni", max_bodu=100)
            vysledek = dotazy.rada(spojeni, A, "H", "2026-10-18T00:00Z", "2026-10-18T16:30Z", "puvodni",
                                   max_bodu=73)
            self.assertEqual(len(vysledek["body"]), 73)
            with self.assertRaises(dotazy.ChybaParametru):          # i u průměrů
                dotazy.rada(spojeni, A, "H", "2026-10-17", "2026-10-18", "hodina", max_bodu=24)
        finally:
            spojeni.close()


class TestPredpovedi(SPokusnouDatabazi):

    def test_posledni_beh(self):
        predpoved = self.json("/api/stanice/294000/predpoved")
        self.assertEqual(predpoved["pocatek"], "2026-10-18T05:00:00Z")
        self.assertEqual(len(predpoved["body"]), 66)
        self.assertEqual(predpoved["body"][0], {"cas": "2026-10-18T05:00:00Z", "hodnota": 160.0})
        self.assertEqual(predpoved["jednotka"], "cm")

    def test_zadany_beh_a_prutok(self):
        predpoved = self.json("/api/stanice/294000/predpoved?velicina=Q&pocatek=2026-10-17T07:00:00%2B02:00")
        self.assertEqual(predpoved["pocatek"], "2026-10-17T05:00:00Z")
        self.assertEqual(predpoved["body"][0]["hodnota"], 9.0)

    def test_neexistujici_beh(self):
        self.json("/api/stanice/294000/predpoved?pocatek=2026-10-16T05:00:00Z", kod=404)

    def test_stanice_bez_predpovedi(self):
        predpoved = self.json("/api/stanice/257000/predpoved")
        self.assertEqual((predpoved["pocatek"], predpoved["body"]), (None, []))
        self.json("/api/stanice/294000/predpoved?velicina=T", kod=422)

    def test_seznam_behu(self):
        behy = self.json("/api/stanice/294000/predpovedi")
        self.assertEqual([b["pocatek"] for b in behy], ["2026-10-18T05:00:00Z", "2026-10-17T05:00:00Z"])
        self.assertEqual(behy[0]["hodnot"], 66)
        self.assertEqual(len(self.json("/api/stanice/294000/predpovedi?pocet=1")), 1)
        self.json("/api/stanice/294000/predpovedi?pocet=0", kod=422)


class TestExportu(SPokusnouDatabazi):

    def test_csv_puvodni(self):
        odpoved = self.get("/api/stanice/294000/export?od=2026-10-18T11:00Z&do=2026-10-18T12:00Z&krok=puvodni")
        self.assertTrue(odpoved.headers["content-type"].startswith("text/csv"))
        self.assertEqual(odpoved.headers["content-disposition"],
                         'attachment; filename="294000_H_puvodni_20261018-20261018.csv"')
        radky = list(csv.reader(io.StringIO(odpoved.content.decode("utf-8"))))
        self.assertEqual(radky[0], ["cas_utc", "cas_mistni", "hodnota", "overeno"])
        self.assertEqual(radky[1], ["2026-10-18T11:00:00Z", "2026-10-18T13:00:00+02:00",
                                    str(vodni_stav_a("2026-10-18T11:00:00Z")), "0"])
        self.assertEqual(len(radky), 1 + 7)

    def test_csv_prumery_a_zimni_cas(self):
        odpoved = self.get("/api/stanice/294000/export?od=2025-12-31&do=2026-01-01&krok=den&format=csv")
        radky = list(csv.reader(io.StringIO(odpoved.content.decode("utf-8"))))
        self.assertEqual(radky[0], ["cas_utc", "cas_mistni", "prumer", "min", "max", "overeno"])
        self.assertEqual(radky[1], ["2025-12-31T00:00:00Z", "2025-12-31T01:00:00+01:00", "140.0", "", "", "1"])
        self.assertEqual(radky[2], ["2026-01-01T00:00:00Z", "2026-01-01T01:00:00+01:00", "160.0", "160.0",
                                    "160.0", "0"])

    def test_xlsx(self):
        from openpyxl import load_workbook
        odpoved = self.get("/api/stanice/294000/export?od=2026-10-18T11:00Z&do=2026-10-18T12:00Z"
                           "&krok=puvodni&format=xlsx")
        self.assertEqual(odpoved.headers["content-type"], export.TYP_XLSX)
        kniha = load_workbook(io.BytesIO(odpoved.content))
        self.assertEqual(kniha.sheetnames, ["Data", "Informace"])
        radky = list(kniha["Data"].iter_rows(values_only=True))
        self.assertEqual(radky[0], ("Čas (UTC)", "Čas (místní)", "Hodnota [cm]", "Ověřeno"))
        self.assertEqual(radky[1][:2], (datetime(2026, 10, 18, 11, 0), datetime(2026, 10, 18, 13, 0)))
        self.assertEqual(radky[1][3], "ne")
        self.assertEqual(len(radky), 1 + 7)
        informace = dict(kniha["Informace"].iter_rows(values_only=True))
        self.assertIn("CC BY 4.0", informace["Zdroj dat"])
        self.assertEqual(informace["Stanice"], "Bohumín (294000)")

    def test_chybny_format(self):
        self.get("/api/stanice/294000/export?format=pdf", kod=422)

    def test_chybny_parametr_z_procesu_exportu(self):
        self.assertIn("není datum", self.json("/api/stanice/294000/export?od=zitra", kod=422)["detail"])

    def test_prazdny_export(self):
        odpoved = self.get("/api/stanice/999999/export")
        self.assertEqual(odpoved.headers["content-disposition"], 'attachment; filename="999999_H_puvodni.csv"')
        self.assertEqual(odpoved.content.decode("utf-8"), "cas_utc,cas_mistni,hodnota,overeno\r\n")


class TestCteniDatabaze(unittest.TestCase):
    """Připojení jen pro čtení, chybějící nebo cizí databáze, souběh se zápisem."""

    def setUp(self):
        slozka = tempfile.TemporaryDirectory()
        self.addCleanup(slozka.cleanup)
        self.slozka = slozka.name
        self.databaze = os.path.join(self.slozka, "hydro.sqlite")
        postav_databazi(self.databaze)

    def klient(self, databaze=None):
        return TestClient(api.vytvor_aplikaci(databaze or self.databaze, frontend=None))

    def test_api_databazi_nezmeni(self):
        pred = otisk(self.databaze)
        klient = self.klient()
        for adresa in ("/api/info", "/api/stanice", "/api/stanice/294000", "/api/stanice/294000/rada",
                       "/api/stanice/294000/predpoved", "/api/stanice/294000/export?format=xlsx"):
            self.assertEqual(klient.get(adresa).status_code, 200, adresa)
        self.assertEqual(otisk(self.databaze), pred)

    def test_spojeni_neumi_zapisovat(self):
        spojeni = dotazy.otevri_pro_cteni(self.databaze)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                spojeni.execute("DELETE FROM observation")
        finally:
            spojeni.close()

    def test_chybejici_databaze(self):
        odpoved = self.klient(os.path.join(self.slozka, "neni.sqlite")).get("/api/info")
        self.assertEqual(odpoved.status_code, 503)
        self.assertIn("neexistuje", odpoved.json()["detail"])

    def test_databaze_jine_verze(self):
        spojeni = sqlite3.connect(self.databaze)
        spojeni.execute("PRAGMA user_version = 1")
        spojeni.close()
        odpoved = self.klient().get("/api/stanice")
        self.assertEqual(odpoved.status_code, 503)
        self.assertIn("verze 1", odpoved.json()["detail"])

    def test_soubor_neni_databaze(self):
        cesta = os.path.join(self.slozka, "text.sqlite")
        with open(cesta, "w", encoding="utf-8") as soubor:
            soubor.write("tohle není databáze" * 100)
        self.assertEqual(self.klient(cesta).get("/api/info").status_code, 503)

    def test_cteni_behem_zapisu(self):
        # Stahování drží otevřenou transakci. Ve WAL API nečeká a vidí poslední potvrzený stav;
        # bez WAL by EXCLUSIVE čtení zablokovalo (API by po 10 s vrátilo 503).
        klient = self.klient()
        zapis = sqlite3.connect(self.databaze, timeout=1)
        zapis.execute("BEGIN EXCLUSIVE")
        zapis.execute("INSERT INTO observation VALUES (?, 'H', '2026-10-18T12:10:00Z', 175.0)", (A,))
        zacatek = time.monotonic()
        odpoved = klient.get("/api/info")
        self.assertLess(time.monotonic() - zacatek, 2)
        self.assertEqual(odpoved.json()["posledni_mereni"], NEJNOVEJSI)
        zapis.commit()
        self.assertEqual(klient.get("/api/info").json()["posledni_mereni"], "2026-10-18T12:10:00Z")
        zapis.close()

    def test_jeden_pozadavek_vidi_stale_stejny_stav(self):
        # BEGIN v otevri_pro_cteni: dotazy jednoho požadavku nevidí zápis, který mezitím proběhl
        cteni = dotazy.otevri_pro_cteni(self.databaze)
        try:
            self.assertEqual(dotazy.nejnovejsi_mereni(cteni), NEJNOVEJSI)
            zapis = sqlite3.connect(self.databaze, timeout=1)
            with zapis:
                zapis.execute("INSERT INTO observation VALUES (?, 'H', '2026-10-18T12:10:00Z', 175.0)", (A,))
            zapis.close()
            self.assertEqual(dotazy.nejnovejsi_mereni(cteni), NEJNOVEJSI)
        finally:
            cteni.close()
        nove = dotazy.otevri_pro_cteni(self.databaze)
        try:
            self.assertEqual(dotazy.nejnovejsi_mereni(nove), "2026-10-18T12:10:00Z")
        finally:
            nove.close()


class TestAplikace(unittest.TestCase):

    def setUp(self):
        slozka = tempfile.TemporaryDirectory()
        self.addCleanup(slozka.cleanup)
        self.slozka = slozka.name
        self.databaze = os.path.join(self.slozka, "hydro.sqlite")
        postav_databazi(self.databaze)

    def test_frontend_na_stejne_adrese(self):
        frontend = os.path.join(self.slozka, "frontend")
        os.mkdir(frontend)
        with open(os.path.join(frontend, "index.html"), "w", encoding="utf-8") as soubor:
            soubor.write("<!doctype html><title>Odra</title>")
        klient = TestClient(api.vytvor_aplikaci(self.databaze, frontend=frontend))
        self.assertIn("<title>Odra</title>", klient.get("/").text)
        self.assertEqual(klient.get("/api/info").status_code, 200)

    def test_cors(self):
        klient = TestClient(api.vytvor_aplikaci(self.databaze, frontend=None))
        odpoved = klient.get("/api/info", headers={"Origin": "http://127.0.0.1:5500"})
        self.assertEqual(odpoved.headers["access-control-allow-origin"], "*")

    def test_komprese(self):
        klient = TestClient(api.vytvor_aplikaci(self.databaze, frontend=None))
        odpoved = klient.get("/api/stanice", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(odpoved.headers.get("content-encoding"), "gzip")
        self.assertEqual(len(odpoved.json()["features"]), 7)


if __name__ == "__main__":
    unittest.main()
