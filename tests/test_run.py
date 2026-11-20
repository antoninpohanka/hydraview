"""
test_run.py -- automatické testy celého kola stahování (backend/pipeline/run.py).

Spuštění ze složky projektu, spolu s ostatními testy:
    python -m unittest -v

Každý test pustí kolo proti napodobenému serveru ČHMÚ (tests/server_chmu.py)
do dočasné složky, která hraje roli složky data. Na serveru jsou dvě stanice
z vymezení (Bohumín a Budišov nad Budišovkou, jako v souboru s vymezením)
a pár cizích. Testy kontrolují, co se stáhlo, co je v databázi a co se
stane při poruchách. Čas kola („teď“) si nastavují samy, aby výsledek
nezávisel na tom, kdy se testy pouštějí.
"""

import csv
import io
import json
import logging
import os
import runpy
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from backend import db
from backend.pipeline import fetch, load, parse, run
from tests.server_chmu import ServerCHMU
from tests.test_parse import (VYMEZENI_CSV, obal_metadat, umely_radek_katalogu, vzorek_ciselnik,
                              vzorek_ciselnik_historical, vzorek_denni, vzorek_katalog, vzorek_krivka,
                              vzorek_mdq, vzorek_mesicni, vzorek_monq, vzorek_ny, HLAVICKA_METADAT_STANIC)

BOHUMIN = "0-203-1-294000"
BUDISOV = "0-203-1-247100"
SANCE = "0-203-1-277000"           # Šance pod nádrží: v katalogu vzorku je, ve vymezení testů ne
NOVA = "0-203-1-299000"            # umělá stanice, která přibude v katalogu z 10. 10.
TED = datetime(2026, 10, 10, 12, 0, tzinfo=timezone.utc)   # „teď“ většiny testů: sobota 10. 10. 2026 v poledne UTC
UTC = timezone.utc
CHARAKTERISTIKY = "characteristic/data/hydrological_characteristic/"
KRIVKY = "characteristic/data/discharge_rating_curve/"
CAS_KRIVKY = datetime(2026, 10, 10, 2, 17, 4, tzinfo=timezone.utc)   # křivky ČHMÚ přegeneruje každou noc


def katalog_se_stanicemi(vytvoreno="2026-10-09T23:00:04Z"):
    """Katalog stanic: pět stanic ze vzorku (mezi nimi Bohumín) a Budišov nad Budišovkou."""
    data = vzorek_katalog(vytvoreno=vytvoreno)
    data["data"]["data"]["values"].append(umely_radek_katalogu(BUDISOV, "Budišov nad Budišovkou"))
    return data


def ciselnik_recent(vytvoreno="2026-10-09T23:00:06Z"):
    data = vzorek_ciselnik()
    data["datumVytvoreni"] = vytvoreno
    return data


def metadata_stanic_historical():
    """historical/metadata/meta1.json: Bohumín (je v katalogu) a Slapany (v katalogu nejsou)."""
    return obal_metadat(HLAVICKA_METADAT_STANIC, [
        [BOHUMIN, "294000", "Bohumín", "Odra", 49.92, 18.33, "H", "vodní stav", "CM",
         144, 400, 500, 600, 686, "průtok", "M3_S", 8.36, 288, 510, 896, 1450, 4662.0, "2-03-02-0110"],
        ["0-203-1-206200", "206200", "Slapany", "Odrava", 50.03, 12.38, "H", "vodní stav", "CM",
         30, None, None, None, 221, "průtok", "M3_S", 0.53, None, None, None, 88.3, 266.89, "1-13-01-0570"],
    ], vytvoreno="2026-02-06T11:07:39Z")


def soubor_now(objid, den="2026-10-10", predpoved_od=None, hodnota=145, tscon_id="H"):
    """
    Soubor now: šest desetiminutových hodnot od půlnoci a případně předpověď
    (H_F, Q_F) se čtyřmi hodinovými hodnotami od času predpoved_od.
    """
    rady = [{"tsConID": tscon_id, "unit": "CM", "tsData": [
        {"dt": f"{den}T00:{m:02d}:00Z", "value": hodnota} for m in range(0, 60, 10)]}]
    if predpoved_od:
        start = datetime.fromisoformat(predpoved_od.replace("Z", "+00:00"))
        for kod, jednotka, h in (("H_F", "CM", 144), ("Q_F", "M3_S", 7.4)):
            rady.append({"tsConID": kod, "unit": jednotka, "tsData": [
                {"dt": (start + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M:%SZ"), "value": h} for i in range(4)]})
    return {"objList": [{"objID": objid, "tsList": rady}]}


def soubor_recent(objid, den):
    """Soubor recent za den (RRRR-MM-DD): 144 desetiminutových hodnot H a jeden běh předpovědi."""
    hodnoty = [{"dt": f"{den}T{i // 6:02d}:{i % 6 * 10:02d}:00Z", "value": 140 + i % 3} for i in range(144)]
    predpoved = [{"dt": f"{den}T{11 + i:02d}:00:00Z", "value": 141} for i in range(4)]
    return {"objList": [{"objID": objid, "tsList": [
        {"tsConID": "H", "unit": "CM", "tsData": hodnoty},
        {"tsConID": "H_F", "unit": "CM", "tsData": predpoved}]}]}


def denni_historicky(objid, rok):
    """Denní historický soubor: tři dny řady HD a PD (ze vzorku), přepsané na zadanou stanici a rok."""
    data = vzorek_denni()
    data["objID"] = objid
    for rada in data["tsList"]:
        for radek in rada["tsData"]["data"]["values"]:
            radek[0] = f"{rok}{radek[0][4:]}"
    return data


def hodinovy_historicky(objid, rok):
    """Hodinový historický soubor (historical/data/hourly): dvě hodiny řad HH a QH."""
    def rada(kod, jednotka, hodnoty):
        return {"tsConID": kod, "unit": jednotka, "tsData": {"type": "DataCollection", "data": {
            "header": "DT,VAL", "values": [[f"{rok}-01-01T{i:02d}:00:00Z", h] for i, h in enumerate(hodnoty)]}}}
    return {"objID": objid, "tsList": [rada("HH", "CM", [150, 151]), rada("QH", "M3_S", [9.1, 9.3])]}


class TestKola(unittest.TestCase):
    """
    Společný základ: napodobený server s metadaty a daty a dočasná složka
    dat se souborem vymezení (Budišov a Bohumín). Pauzy a čekání mezi
    pokusy jsou vypnuté. Testy mezi sebou nesdílejí nic.
    """

    def setUp(self):
        self.server = ServerCHMU()
        self.server.start()
        self.addCleanup(self.server.stop)
        nastaveni = {"ADRESA": self.server.adresa, "PAUZA": 0, "CEKANI_MEZI_POKUSY": (0, 0), "CASOVY_LIMIT": 5}
        for jmeno, hodnota in nastaveni.items():
            zaplata = mock.patch.object(fetch, jmeno, hodnota)
            zaplata.start()
            self.addCleanup(zaplata.stop)
        # Spojení na napodobený server nesmí jít přes proxy, i kdyby ji měl počítač
        # nastavenou (na Windows ji urllib bere i z nastavení systému).
        urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))
        self.addCleanup(urllib.request.install_opener, None)
        # ignore_cleanup_errors: na Windows může soubor chvíli držet antivirus
        slozka = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(slozka.cleanup)
        self.koren = os.path.join(slozka.name, "data")
        os.makedirs(self.koren)
        with open(os.path.join(self.koren, run.VYMEZENI), "w", encoding="utf-8", newline="") as soubor:
            soubor.write(VYMEZENI_CSV)
        self.naplnit_server()
        # Zprávy kola (logging) se zachytí, aby šly kontrolovat a nepsaly se do terminálu.
        self.log = io.StringIO()
        vystup = logging.StreamHandler(self.log)
        vystup.setFormatter(run.CeskyFormat("%(oznaceni)s%(message)s"))
        korenovy = logging.getLogger()
        korenovy.addHandler(vystup)
        puvodni_uroven = korenovy.level
        korenovy.setLevel(logging.INFO)
        self.addCleanup(korenovy.setLevel, puvodni_uroven)
        self.addCleanup(korenovy.removeHandler, vystup)

    def naplnit_server(self):
        s = self.server
        cas_metadat = datetime(2026, 10, 9, 23, 1, 7, tzinfo=UTC)
        s.pridej("recent/metadata/meta1-20261008.json", katalog_se_stanicemi("2026-10-08T23:00:04Z"),
                 cas=datetime(2026, 10, 8, 23, 1, 5, tzinfo=UTC))
        s.pridej("recent/metadata/meta1-20261009.json", katalog_se_stanicemi(), cas=cas_metadat)
        s.pridej("recent/metadata/meta2-20261009.json", ciselnik_recent(), cas=cas_metadat)
        s.pridej(f"now/data/{BOHUMIN}.json", soubor_now(BOHUMIN, predpoved_od="2026-10-10T05:00:00Z"),
                 cas=datetime(2026, 10, 10, 11, 40, 2, tzinfo=UTC))
        s.pridej(f"now/data/{BUDISOV}.json", soubor_now(BUDISOV), cas=datetime(2026, 10, 10, 11, 40, 2, tzinfo=UTC))
        s.pridej("now/data/0-203-1-001000.json", soubor_now("0-203-1-001000"))          # cizí stanice
        for den in ("2026-10-07", "2026-10-08", "2026-10-09"):
            kratce = den.replace("-", "")
            s.pridej(f"recent/data/{kratce}_{BOHUMIN}.json", soubor_recent(BOHUMIN, den))
            if den != "2026-10-08":                    # Budišov 8. 10. na serveru nemá
                s.pridej(f"recent/data/{kratce}_{BUDISOV}.json", soubor_recent(BUDISOV, den))
        cas_hist = datetime(2025, 7, 1, 12, 7, 33, tzinfo=UTC)
        s.pridej("historical/metadata/meta2.json", vzorek_ciselnik_historical(),
                 cas=datetime(2025, 2, 13, 8, 11, 2, tzinfo=UTC))
        s.pridej("historical/metadata/meta1.json", metadata_stanic_historical(),
                 cas=datetime(2026, 2, 6, 11, 8, 1, tzinfo=UTC))
        for rok in (1920, 2024, 2025):
            s.pridej(f"historical/data/daily/H_{BOHUMIN}_DQ_{rok}.json", denni_historicky(BOHUMIN, rok), cas=cas_hist)
        s.pridej("historical/data/daily/H_0-203-1-001000_DQ_1919.json", denni_historicky("0-203-1-001000", 1919),
                 cas=cas_hist)                          # cizí stanice
        s.pridej(f"historical/data/monthly/H_{BOHUMIN}_MQ_2025.json", vzorek_mesicni(), cas=cas_hist)
        # charakteristiky a křivka Bohumína; Budišov je nemá, cizí stanice ano
        cas_char = datetime(2026, 5, 13, 7, 51, 3, tzinfo=UTC)
        for jmeno, data in (("CHAR_MDQ", vzorek_mdq()), ("CHAR_MONQ", vzorek_monq()), ("NY", vzorek_ny())):
            s.pridej(f"{CHARAKTERISTIKY}{jmeno}_{BOHUMIN}.json", data, cas=cas_char)
        cizi = vzorek_mdq()
        cizi["objID"] = "0-203-1-001000"
        s.pridej(f"{CHARAKTERISTIKY}CHAR_MDQ_0-203-1-001000.json", cizi, cas=cas_char)
        s.pridej(f"{KRIVKY}RC_{BOHUMIN}.json", vzorek_krivka(), cas=CAS_KRIVKY)

    # --- pomocné funkce --------------------------------------------------------

    def kolo(self, **volby):
        volby.setdefault("ted", TED)
        volby.setdefault("recent_od", date(2026, 10, 7))
        return run.kolo(self.koren, **volby)

    def dotaz(self, sql, *parametry):
        spojeni = sqlite3.connect(os.path.join(self.koren, "hydro.sqlite"))
        try:
            return spojeni.execute(sql, parametry).fetchall()
        finally:
            spojeni.close()

    def pocty(self):
        spojeni = db.pripoj(os.path.join(self.koren, "hydro.sqlite"))
        try:
            return db.pocty(spojeni)
        finally:
            spojeni.close()

    def existuje(self, *casti):
        return os.path.exists(os.path.join(self.koren, *casti))

    def zpravy(self):
        return self.log.getvalue()

    def vymaz_zpravy(self):
        self.log.truncate(0)
        self.log.seek(0)

    def cely_stav(self):
        with open(os.path.join(self.koren, "stav-stahovani.txt"), encoding="utf-8") as soubor:
            return json.load(soubor)

    def stav(self):
        """Do kterého dne je recent prošlý."""
        return self.cely_stav()["recent_do"]

    def k_doplneni(self):
        """Soubory recent, které se nepovedly a zkusí se znovu."""
        return self.cely_stav()["k_doplneni"]

    def dotazy_recent(self):
        return [c for c, _ in self.server.dotazy if c.startswith("recent/data/")]


# ---------------------------------------------------------------------------
# 1. Běžný provoz
# ---------------------------------------------------------------------------

class TestBeznyProvoz(TestKola):

    def test_prvni_kolo(self):
        self.assertEqual(self.kolo(), 0)
        # metadata: jen nejnovější katalog a číselník
        self.assertTrue(self.existuje("metadata", "meta1-20261009.json"))
        self.assertTrue(self.existuje("metadata", "meta2-20261009.json"))
        self.assertFalse(self.existuje("metadata", "meta1-20261008.json"))
        # vymezení se načetlo samo, stahují se jen dvě stanice z vymezení
        self.assertEqual(self.dotaz("SELECT station_id, chp_2 FROM station WHERE chp_2 IS NOT NULL ORDER BY 1"),
                         [(BUDISOV, "2-01"), (BOHUMIN, "2-03")])
        self.assertTrue(self.existuje("raw", "now", f"{BOHUMIN}.json"))
        self.assertTrue(self.existuje("raw", "now", f"{BUDISOV}.json"))
        self.assertFalse(self.existuje("raw", "now", "0-203-1-001000.json"))
        # recent: 7.–9. 10., Budišovu jeden den chybí
        self.assertTrue(self.existuje("raw", "recent", "2026-10", f"20261009_{BUDISOV}.json"))
        self.assertFalse(self.existuje("raw", "recent", "2026-10", f"20261008_{BUDISOV}.json"))
        self.assertEqual(len(os.listdir(os.path.join(self.koren, "raw", "recent", "2026-10"))), 5)
        # databáze: now (2 x 6 hodnot) + recent (5 souborů po 144 hodnotách)
        self.assertEqual(self.pocty()["observation"], 2 * 6 + 5 * 144)
        # předpovědi: běh z now (2 řady po 4 hodnotách) a z každého souboru recent jeden
        self.assertEqual(self.dotaz("SELECT COUNT(DISTINCT origin_ts) FROM forecast WHERE station_id = ?", BOHUMIN),
                         [(4,)])
        self.assertTrue(self.existuje("raw", "now", "predpovedi", f"20261010T0500Z_{BOHUMIN}.json"))
        self.assertEqual(self.stav(), "2026-10-09")               # recent hotový do včerejška
        self.assertIn("recent 2026-10-08: na serveru není: 1, nový: 1", self.zpravy())
        self.assertIn("now: nový: 2, nových běhů předpovědi: 1", self.zpravy())
        with run.Zamek(os.path.join(self.koren, "stahovani.lock")):   # zámek je zase volný
            pass

    def test_druhe_kolo_nic_nepridá(self):
        self.kolo()
        pred = self.pocty()
        self.server.dotazy.clear()
        self.vymaz_zpravy()
        self.assertEqual(self.kolo(recent_od=None), 0)
        self.assertEqual(self.pocty(), pred)
        # metadata jsou aktuální, výpis složky se nestahuje
        self.assertEqual(self.server.pocet_dotazu("recent/metadata/"), 0)
        # now: server odpověděl „nezměněno“
        self.assertIn("now: beze změny: 2", self.zpravy())
        # recent: od 7. 10. (stav 9. 10. minus dva dny); znovu se ptá jen na soubor, který chyběl
        self.assertEqual(self.dotazy_recent(), [f"recent/data/20261008_{BUDISOV}.json"])
        self.assertNotIn("recent 2026-10-08", self.zpravy())     # chybějící soubor se hlásil už minule

    def test_novy_beh_predpovedi(self):
        self.kolo()
        self.server.pridej(f"now/data/{BOHUMIN}.json", soubor_now(BOHUMIN, predpoved_od="2026-10-10T11:00:00Z"),
                           cas=datetime(2026, 10, 10, 12, 40, 2, tzinfo=UTC))
        self.assertEqual(self.kolo(ted=TED + timedelta(hours=1)), 0)
        archiv = sorted(os.listdir(os.path.join(self.koren, "raw", "now", "predpovedi")))
        self.assertEqual(archiv, [f"20261010T0500Z_{BOHUMIN}.json", f"20261010T1100Z_{BOHUMIN}.json"])
        pocatky = self.dotaz("SELECT DISTINCT origin_ts FROM forecast WHERE station_id = ? AND origin_ts LIKE "
                             "'2026-10-10%' ORDER BY 1", BOHUMIN)
        self.assertEqual(pocatky, [("2026-10-10T05:00:00Z",), ("2026-10-10T11:00:00Z",)])   # oba běhy zůstaly

    def test_novejsi_metadata_dalsi_den(self):
        self.kolo()
        cas = datetime(2026, 10, 10, 23, 1, 9, tzinfo=UTC)
        self.server.pridej("recent/metadata/meta1-20261010.json", katalog_se_stanicemi("2026-10-10T23:00:04Z"), cas=cas)
        self.server.pridej("recent/metadata/meta2-20261010.json", ciselnik_recent("2026-10-10T23:00:06Z"), cas=cas)
        self.server.dotazy.clear()
        self.kolo(ted=datetime(2026, 10, 10, 23, 0, tzinfo=UTC))      # ve 23:00 se nový ještě nečeká
        self.assertEqual(self.server.pocet_dotazu("recent/metadata/"), 0)
        self.kolo(ted=datetime(2026, 10, 10, 23, 10, tzinfo=UTC))     # ve 23:10 už ano
        self.assertTrue(self.existuje("metadata", "meta1-20261010.json"))
        self.assertEqual(self.dotaz("SELECT MAX(source_created) FROM station"), [("2026-10-10T23:00:04Z",)])

    def test_prvni_kolo_od_zacatku_roku(self):
        # Bez souboru stavu a bez --od se recent prochází od 1. 1. Je 3. 1. v 0:10 UTC:
        # 1. 1. na serveru je, 2. 1. ještě ne (vychází ve 0:20).
        self.server.pridej(f"recent/data/20260101_{BOHUMIN}.json", soubor_recent(BOHUMIN, "2026-01-01"))
        noc = datetime(2026, 1, 3, 0, 10, tzinfo=UTC)
        self.assertEqual(self.kolo(ted=noc, recent_od=None), 0)
        self.assertEqual(self.dotazy_recent()[0], f"recent/data/20260101_{BUDISOV}.json")
        self.assertEqual(len(self.dotazy_recent()), 4)            # 2 dny x 2 stanice, nic dvakrát
        self.assertEqual(self.stav(), "2026-01-01")
        self.assertIn("recent: prošlé do 2026-01-01; z pozdějších dnů zatím na disku nic není", self.zpravy())
        self.server.pridej(f"recent/data/20260102_{BOHUMIN}.json", soubor_recent(BOHUMIN, "2026-01-02"))
        self.assertEqual(self.kolo(ted=noc + timedelta(hours=1), recent_od=None), 0)
        self.assertEqual(self.stav(), "2026-01-02")

    def test_nepovedeny_soubor_se_doplni_v_dalsim_kole(self):
        # Soubor se nepovede (server třikrát odpoví 500): kolo jde dál, soubor
        # přibude mezi soubory k doplnění a další kolo ho stáhne.
        self.server.porucha(f"recent/data/20261007_{BUDISOV}.json", "500", "500", "500")
        self.assertEqual(self.kolo(), 1)
        self.assertEqual(self.stav(), "2026-10-09")                # ostatní dny prošly
        self.assertEqual(self.k_doplneni(), {f"20261007_{BUDISOV}.json":
                                             {"chyba": "chyba", "dni": 1, "naposledy": "2026-10-10"}})
        self.assertIn("recent: k doplnění zůstává souborů: 1", self.zpravy())
        self.server.dotazy.clear()
        self.assertEqual(self.kolo(recent_od=None), 0)
        self.assertNotIn(f"recent/data/20260101_{BUDISOV}.json", self.dotazy_recent())
        self.assertTrue(self.existuje("raw", "recent", "2026-10", f"20261007_{BUDISOV}.json"))
        self.assertEqual(self.k_doplneni(), {})
        self.assertEqual(self.stav(), "2026-10-09")

    def test_nezverejneny_den_posune_stav_jen_pred_nej(self):
        for objid in (BOHUMIN, BUDISOV):                          # 9. 10. zatím na serveru není
            self.server.odeber(f"recent/data/20261009_{objid}.json")
        self.assertEqual(self.kolo(), 0)                          # nezveřejněný den není chyba
        self.assertEqual(self.stav(), "2026-10-08")
        self.assertIn("recent: prošlé do 2026-10-08; z pozdějších dnů zatím na disku nic není", self.zpravy())
        self.server.pridej(f"recent/data/20261009_{BOHUMIN}.json", soubor_recent(BOHUMIN, "2026-10-09"))
        self.assertEqual(self.kolo(recent_od=None), 0)
        self.assertEqual(self.stav(), "2026-10-09")

    def test_den_ktery_na_serveru_chybi_se_preskoci(self):
        self.server.odeber(f"recent/data/20261008_{BOHUMIN}.json")   # 8. 10. nemá nikdo, 9. 10. ano
        self.assertEqual(self.kolo(), 0)
        self.assertEqual(self.stav(), "2026-10-09")
        self.assertIn("UPOZORNĚNÍ: recent 2026-10-08: na serveru není soubor ani jedné stanice z vymezení, den chybí",
                      self.zpravy())
        # Den se hlásí jednou, ne v každém dalším kole (ani když přibude další den).
        self.vymaz_zpravy()
        self.assertEqual(self.kolo(recent_od=None), 0)
        self.server.pridej(f"recent/data/20261010_{BOHUMIN}.json", soubor_recent(BOHUMIN, "2026-10-10"))
        self.assertEqual(self.kolo(ted=TED + timedelta(days=1), recent_od=None), 0)
        self.assertEqual(self.stav(), "2026-10-10")
        self.assertNotIn("den chybí", self.zpravy())

    def test_od_neprekroci_ulozeny_stav(self):
        self.kolo()                                                # stav 9. 10.
        for den in ("2026-10-10", "2026-10-11", "2026-10-12"):
            self.server.pridej(f"recent/data/{den.replace('-', '')}_{BOHUMIN}.json", soubor_recent(BOHUMIN, den))
        self.server.dotazy.clear()
        # --od pozdější než stav nesmí přeskočit dny mezi nimi
        self.assertEqual(self.kolo(ted=datetime(2026, 10, 13, 12, 0, tzinfo=UTC), recent_od=date(2026, 10, 12)), 0)
        self.assertIn(f"recent/data/20261010_{BOHUMIN}.json", self.dotazy_recent())
        self.assertIn(f"recent/data/20261011_{BOHUMIN}.json", self.dotazy_recent())
        self.assertEqual(self.stav(), "2026-10-12")

    def test_chyba_pri_doplnovani_se_doplni_pozdeji(self):
        # Doplňování starších dní (--od): soubor, který se nepovede, se zkouší
        # v dalších kolech sám, bez nového --od.
        self.kolo()                                                # stav 9. 10.
        self.server.pridej(f"recent/data/20261005_{BOHUMIN}.json", soubor_recent(BOHUMIN, "2026-10-05"))
        self.server.porucha(f"recent/data/20261005_{BOHUMIN}.json", "500", "500", "500")
        self.assertEqual(self.kolo(recent_od=date(2026, 10, 5)), 1)
        self.assertEqual(self.stav(), "2026-10-09")
        self.assertEqual(list(self.k_doplneni()), [f"20261005_{BOHUMIN}.json"])
        self.vymaz_zpravy()
        self.assertEqual(self.kolo(recent_od=None), 0)             # server už je v pořádku
        self.assertTrue(self.existuje("raw", "recent", "2026-10", f"20261005_{BOHUMIN}.json"))
        self.assertIn(f"recent: doplněn soubor 20261005_{BOHUMIN}.json", self.zpravy())
        self.assertEqual(self.k_doplneni(), {})

    def test_prosly_den_se_nevraci(self):
        # recent_do jde jen dopředu, i když soubory z disku zmizí (třeba je někdo smazal).
        self.kolo()                                                # stav 9. 10.
        for den in ("20261008", "20261009"):
            for objid in (BOHUMIN, BUDISOV):
                self.server.odeber(f"recent/data/{den}_{objid}.json")
                cesta = os.path.join(self.koren, "raw", "recent", "2026-10", f"{den}_{objid}.json")
                if os.path.exists(cesta):
                    os.remove(cesta)
        self.assertEqual(self.kolo(recent_od=None), 0)
        self.assertEqual(self.stav(), "2026-10-09")

    def test_od_v_budoucnu_nic_neposune(self):
        self.assertEqual(self.kolo(recent_od=date(2026, 12, 1)), 0)
        self.assertEqual(self.dotazy_recent(), [])
        self.assertFalse(self.existuje("stav-stahovani.txt"))

    def test_now_i_uprostred_dlouheho_kola(self):
        with mock.patch.object(run, "NOW_ZNOVU_PO", 0):           # „dlouhé kolo“: now znovu před každým dnem
            self.assertEqual(self.kolo(), 0)
        # krok now, pak před každým ze tří dnů recent a před každým ze čtyř souborů charakteristik
        self.assertEqual(self.zpravy().count("now:"), 1 + 3 + 4)

    def test_cteni_neblokuje_zapis(self):
        self.kolo()
        ctenar = sqlite3.connect(os.path.join(self.koren, "hydro.sqlite"))
        self.addCleanup(ctenar.close)
        ctenar.execute("BEGIN")
        kurzor = ctenar.execute("SELECT * FROM observation")
        kurzor.fetchone()                                         # rozečtený výsledek, jako v jiném programu
        self.server.pridej(f"now/data/{BUDISOV}.json", soubor_now(BUDISOV, den="2026-10-11"),
                           cas=datetime(2026, 10, 11, 0, 40, tzinfo=UTC))
        zacatek = time.monotonic()
        self.assertEqual(self.kolo(ted=TED + timedelta(hours=13)), 0)
        self.assertLess(time.monotonic() - zacatek, 10)           # nečekal na čtenáře
        self.assertEqual(self.dotaz("SELECT COUNT(*) FROM observation WHERE ts LIKE '2026-10-11%'"), [(6,)])

    def test_konec_kola_ulozi_do_hlavniho_souboru(self):
        # Databázi má otevřenou jiný program (třeba API), proto se soubor
        # -wal při zavření nepřenese sám. Hlavní soubor má být i tak úplný.
        self.kolo()
        cesta = os.path.join(self.koren, "hydro.sqlite")
        ctenar = sqlite3.connect(cesta)
        self.addCleanup(ctenar.close)
        ctenar.execute("SELECT COUNT(*) FROM station").fetchone()
        self.server.pridej(f"now/data/{BUDISOV}.json", soubor_now(BUDISOV, den="2026-10-11"),
                           cas=datetime(2026, 10, 11, 0, 40, tzinfo=UTC))
        self.assertEqual(self.kolo(ted=TED + timedelta(hours=13)), 0)
        kopie = os.path.join(self.koren, "kopie.sqlite")            # jen hlavní soubor, bez -wal
        with open(cesta, "rb") as zdroj, open(kopie, "wb") as cil:
            cil.write(zdroj.read())
        spojeni = sqlite3.connect(kopie)
        try:
            pocet = spojeni.execute("SELECT COUNT(*) FROM observation WHERE ts LIKE '2026-10-11%'").fetchone()
        finally:
            spojeni.close()
        self.assertEqual(pocet, (6,))

    def test_log_do_souboru(self):
        with redirect_stdout(io.StringIO()):                      # výpis do terminálu tu není potřeba
            vystupy = run.nastav_log(os.path.join(self.koren, "logs"))
        try:
            self.kolo()
        finally:
            for vystup in vystupy:
                logging.getLogger().removeHandler(vystup)
                vystup.close()
        soubory = os.listdir(os.path.join(self.koren, "logs"))
        self.assertEqual(len(soubory), 1)
        with open(os.path.join(self.koren, "logs", soubory[0]), encoding="utf-8") as soubor:
            obsah = soubor.read()
        self.assertIn("kolo stahování: složka", obsah)
        self.assertIn("kolo skončilo za", obsah)

    def test_log_bez_terminalu(self):
        with mock.patch.object(sys, "stdout", None):              # tak běží pythonw z Plánovače úloh
            vystupy = run.nastav_log(os.path.join(self.koren, "logs"))
        try:
            self.assertEqual([type(v) for v in vystupy], [logging.FileHandler])
        finally:
            for vystup in vystupy:
                logging.getLogger().removeHandler(vystup)
                vystup.close()


# ---------------------------------------------------------------------------
# 2. Poruchy a chyby
# ---------------------------------------------------------------------------

class TestPoruchy(TestKola):

    def test_soubor_ktery_se_nestahne(self):
        self.server.porucha(f"recent/data/20261009_{BUDISOV}.json", "500", "500", "500")
        self.assertEqual(self.kolo(), 1)
        self.assertFalse(self.existuje("raw", "recent", "2026-10", f"20261009_{BUDISOV}.json"))
        self.assertEqual(list(self.k_doplneni()), [f"20261009_{BUDISOV}.json"])
        # příští kolo (server už je v pořádku) soubor dostahuje
        self.assertEqual(self.kolo(recent_od=None), 0)
        self.assertTrue(self.existuje("raw", "recent", "2026-10", f"20261009_{BUDISOV}.json"))
        self.assertEqual(self.k_doplneni(), {})
        self.assertEqual(self.stav(), "2026-10-09")

    def test_vadny_soubor_se_neulozi_a_zkusi_se_znovu(self):
        vadny = soubor_recent(BOHUMIN, "2026-10-09")
        del vadny["objList"][0]["tsList"][0]["tsData"]            # řadě chybí hodnoty
        self.server.pridej(f"recent/data/20261009_{BOHUMIN}.json", vadny)
        self.assertEqual(self.kolo(), 1)
        self.assertIn("soubor se stáhl, ale nezapsal", self.zpravy())
        self.assertFalse(self.existuje("raw", "recent", "2026-10", f"20261009_{BOHUMIN}.json"))
        self.server.pridej(f"recent/data/20261009_{BOHUMIN}.json", soubor_recent(BOHUMIN, "2026-10-09"))
        self.assertEqual(self.kolo(recent_od=None), 0)
        self.assertTrue(self.existuje("raw", "recent", "2026-10", f"20261009_{BOHUMIN}.json"))

    def test_neznamy_ukazatel_se_nezapise(self):
        self.server.pridej(f"now/data/{BUDISOV}.json", soubor_now(BUDISOV, tscon_id="XX"))
        self.assertEqual(self.kolo(), 1)
        self.assertIn("ukazatel XX není v číselníku", self.zpravy())
        self.assertFalse(self.existuje("raw", "now", f"{BUDISOV}.json"))

    def test_nepovedena_kopie_predpovedi_po_sobe_uklidi(self):
        # Kopii souboru now s předpovědí nejde přejmenovat (drží ji jiný program):
        # po dočasném souboru nesmí nic zůstat a soubor now se příště stáhne znovu.
        puvodni = fetch.nahrad_soubor

        def nahrad(zdroj, cil):
            if os.sep + "predpovedi" + os.sep in cil:
                raise PermissionError("soubor drží jiný program")
            return puvodni(zdroj, cil)

        with mock.patch.object(fetch, "nahrad_soubor", side_effect=nahrad):
            self.assertEqual(self.kolo(), 1)
        self.assertIn("chyba při zápisu: soubor drží jiný program", self.zpravy())
        zbyle = [jmeno for _, _, jmena in os.walk(self.koren) for jmeno in jmena if jmeno.endswith(".part")]
        self.assertEqual(zbyle, [])
        self.assertFalse(self.existuje("raw", "now", f"{BOHUMIN}.json"))
        self.assertEqual(self.kolo(), 0)
        self.assertTrue(self.existuje("raw", "now", "predpovedi", f"20261010T0500Z_{BOHUMIN}.json"))

    def test_server_nedostupny(self):
        self.kolo()                                                 # databáze a metadata už jsou
        vypadek = fetch.ChybaStahovani("server neodpovídá", sit=True)
        with mock.patch.object(fetch, "_dotaz", side_effect=vypadek) as dotaz:
            kod = self.kolo(ted=TED + timedelta(days=1), recent_od=None)
        self.assertEqual(kod, 1)
        self.assertIn(f"{run.NEPOVEDLO_ZA_SEBOU} souborů za sebou se nepodařilo", self.zpravy())
        # Po pěti nepovedených souborech za sebou kolo skončilo, dál se na server neptá:
        # výpis metadat, now dvou stanic a dva soubory recent.
        self.assertEqual(dotaz.call_count, run.NEPOVEDLO_ZA_SEBOU)
        self.assertEqual(self.stav(), "2026-10-09")                # stav zůstal

    def test_odmitnute_soubory_kolo_nezastavi(self):
        # Server odpovídá, ale soubory odmítá (403). Je to odpověď, ne výpadek spojení:
        # každý soubor je vadný a kolo jde dál (pojistka chyb za sebou se nespustí).
        self.kolo()
        odmitnuto = fetch.ChybaStahovani("server odpověděl 403 Forbidden")
        with mock.patch.object(fetch, "_dotaz", side_effect=odmitnuto) as dotaz, \
                mock.patch.object(run, "NEPOVEDLO_ZA_SEBOU", 1):    # i jediná započítaná chyba by kolo ukončila
            self.assertEqual(self.kolo(ted=TED + timedelta(days=1), recent_od=None), 1)
        self.assertNotIn("za sebou se nepodařilo", self.zpravy())
        self.assertIn("now: vadný: 2", self.zpravy())
        # výpis metadat, now dvou stanic, recent: Budišov 8. 10. a obě stanice 10. 10.
        self.assertEqual(dotaz.call_count, 6)
        self.assertEqual(self.stav(), "2026-10-09")
        self.assertEqual(sorted(self.k_doplneni()), [f"20261008_{BUDISOV}.json", f"20261010_{BUDISOV}.json",
                                                    f"20261010_{BOHUMIN}.json"])
        # Server je zase v pořádku. Ty soubory na něm ale nejsou: ze seznamu se vyřadí.
        self.vymaz_zpravy()
        self.assertEqual(self.kolo(ted=TED + timedelta(days=1, hours=1), recent_od=None), 0)
        self.assertEqual(self.k_doplneni(), {})
        self.assertIn(f"recent: soubor 20261008_{BUDISOV}.json už na serveru není", self.zpravy())

    def test_trvale_vadne_soubory_nezastavi_stahovani(self):
        # Pět dní za sebou má Budišov na serveru soubor, který není JSON. Ostatní
        # data se musí stahovat dál, i když jsou ty soubory v okně pořád za sebou.
        for den in ("20261003", "20261004", "20261005", "20261006", "20261007"):
            self.server.pridej(f"recent/data/{den}_{BUDISOV}.json", "<html>chyba exportu</html>")
        with mock.patch.object(run, "NEPOVEDLO_ZA_SEBOU", 2):
            self.assertEqual(self.kolo(recent_od=date(2026, 10, 3)), 1)
            self.assertNotIn("za sebou se nepodařilo", self.zpravy())
            self.assertTrue(self.existuje("raw", "recent", "2026-10", f"20261009_{BOHUMIN}.json"))
            self.assertEqual(self.stav(), "2026-10-09")
            self.assertEqual(len(self.k_doplneni()), 5)
            self.server.pridej(f"recent/data/20261010_{BOHUMIN}.json", soubor_recent(BOHUMIN, "2026-10-10"))
            self.assertEqual(self.kolo(ted=TED + timedelta(days=1), recent_od=None), 1)
        self.assertTrue(self.existuje("raw", "recent", "2026-10", f"20261010_{BOHUMIN}.json"))

    def test_vadny_soubor_se_po_case_vzda(self):
        # Vadný soubor se zkouší v CEKAT_NA_OPRAVU různých dnech (víc kol v jednom dni
        # se počítá jednou), pak to program vzdá a ohlásí to i s návodem.
        vadny = soubor_recent(BUDISOV, "2026-10-07")
        del vadny["objList"][0]["tsList"][0]["tsData"]
        self.server.pridej(f"recent/data/20261007_{BUDISOV}.json", vadny)
        jmeno = f"20261007_{BUDISOV}.json"
        self.assertEqual(self.kolo(), 1)
        self.assertEqual(self.kolo(ted=TED + timedelta(hours=1), recent_od=None), 1)      # týž den
        self.assertEqual(self.k_doplneni()[jmeno]["dni"], 1)
        for posun in range(1, run.CEKAT_NA_OPRAVU):               # dalších šest dní, každý den nový soubor
            den = (TED + timedelta(days=posun - 1)).date()
            self.server.pridej(f"recent/data/{den:%Y%m%d}_{BOHUMIN}.json", soubor_recent(BOHUMIN, den.isoformat()))
            self.vymaz_zpravy()
            self.assertEqual(self.kolo(ted=TED + timedelta(days=posun), recent_od=None), 1)
        self.assertIn(f"recent: soubor {jmeno} se nepovedl ani v {run.CEKAT_NA_OPRAVU} různých dnech",
                      self.zpravy())
        self.assertIn("python -m backend.pipeline.run --od 2026-10-07", self.zpravy())
        self.assertEqual(self.k_doplneni(), {})
        self.assertEqual(self.stav(), "2026-10-15")
        # Další kolo už soubor nezkouší: bez chyb.
        self.vymaz_zpravy()
        self.server.dotazy.clear()
        self.assertEqual(self.kolo(ted=TED + timedelta(days=run.CEKAT_NA_OPRAVU), recent_od=None), 0)
        self.assertNotIn(f"recent/data/{jmeno}", self.dotazy_recent())

    def test_trvala_chyba_spojeni_nezdrzi_nove_dny(self):
        # Pět souborů Budišova odpovídá pořád 500. Pojistka chyb za sebou může
        # ukončit kolo, ale až po nových dnech: ty se stáhnou v každém kole.
        for den in ("20261003", "20261004", "20261005", "20261006", "20261007"):
            self.server.porucha(f"recent/data/{den}_{BUDISOV}.json", *["500"] * 300)
        self.assertEqual(self.kolo(recent_od=date(2026, 10, 3)), 1)
        self.assertEqual(len(self.k_doplneni()), 5)
        for posun in (1, 2):
            den = (TED + timedelta(days=posun - 1)).date()
            self.server.pridej(f"recent/data/{den:%Y%m%d}_{BOHUMIN}.json", soubor_recent(BOHUMIN, den.isoformat()))
            self.vymaz_zpravy()
            self.assertEqual(self.kolo(ted=TED + timedelta(days=posun), recent_od=None), 1)
            self.assertIn("5 souborů za sebou se nepodařilo", self.zpravy())       # pojistka v kroku 4
            self.assertTrue(self.existuje("raw", "recent", "2026-10", f"{den:%Y%m%d}_{BOHUMIN}.json"))
            self.assertEqual(self.stav(), den.isoformat())
            self.assertEqual(self.k_doplneni()[f"20261007_{BUDISOV}.json"]["dni"], 1 + posun)

    def test_vadne_soubory_pri_vypadku_se_nezapocitaji(self):
        # Všechny soubory posledních dnů jsou vadné (třeba stránka údržby místo dat):
        # krok se vynechá a nepovedené soubory kontroly se mezi soubory k doplnění nezapíšou.
        self.kolo()                                                # stav 9. 10.
        for den in ("20261010", "20261011", "20261012"):
            for objid in (BOHUMIN, BUDISOV):
                self.server.pridej(f"recent/data/{den}_{objid}.json", "<html>údržba</html>")
        self.server.dotazy.clear()
        self.assertEqual(self.kolo(ted=TED + timedelta(days=3), recent_od=None), 1)
        self.assertIn("nejde získat ani jeden použitelný soubor (vadný: 6)", self.zpravy())
        self.assertEqual(len(self.dotazy_recent()), 6)
        self.assertEqual(self.k_doplneni(), {})
        self.assertEqual(self.stav(), "2026-10-09")

    def test_vypadek_v_prvnim_kole_s_od(self):
        # První kolo s --od narazí na výpadek: stav se přesto uloží, takže další kolo
        # (už bez --od) začne u zadaného dne, ne od 1. 1.
        for cesta in [c for c in self.server.soubory if c.startswith("recent/data/")]:
            self.server.odeber(cesta)
        self.assertEqual(self.kolo(), 1)
        self.assertEqual(self.stav(), "2026-10-06")
        self.server.dotazy.clear()
        self.kolo(recent_od=None)
        self.assertFalse([c for c in self.dotazy_recent() if "/2026010" in c])

    def test_dny_bez_behu_pocitace_se_nepocitaji(self):
        # Nepovedený soubor a pak dva týdny vypnutý počítač: po zapnutí se soubor
        # zkusí znovu (počítají se dny, kdy se zkoušel, ne dny v kalendáři).
        self.server.porucha(f"recent/data/20261007_{BUDISOV}.json", "500", "500", "500")
        self.assertEqual(self.kolo(), 1)
        for den in (date(2026, 10, 10) + timedelta(days=i) for i in range(14)):
            self.server.pridej(f"recent/data/{den:%Y%m%d}_{BOHUMIN}.json", soubor_recent(BOHUMIN, den.isoformat()))
        self.assertEqual(self.kolo(ted=TED + timedelta(days=14), recent_od=None), 0)
        self.assertTrue(self.existuje("raw", "recent", "2026-10", f"20261007_{BUDISOV}.json"))
        self.assertEqual(self.k_doplneni(), {})
        self.assertEqual(self.stav(), "2026-10-23")

    def test_kontrola_serveru_zkousi_i_soubory_k_doplneni(self):
        # Poslední dny jsou celé mezi soubory k doplnění (třeba vadný export, který
        # ČHMÚ opravilo). Kontrola serveru je musí zkusit, jinak by recent stál navždy.
        vadne = {}
        for den in ("2026-10-08", "2026-10-09"):
            for objid in (BOHUMIN, BUDISOV):
                vadny = soubor_recent(objid, den)
                del vadny["objList"][0]["tsList"][0]["tsData"]
                vadne[f"recent/data/{den.replace('-', '')}_{objid}.json"] = vadny
        for cesta, obsah in vadne.items():
            self.server.pridej(cesta, obsah)
        self.assertEqual(self.kolo(), 1)
        self.assertEqual(self.stav(), "2026-10-07")
        self.assertEqual(len(self.k_doplneni()), 4)
        for cesta in vadne:                                        # ČHMÚ soubory opravilo
            jmeno = cesta.rsplit("/", 1)[1]
            objid = jmeno[9:-5]
            self.server.pridej(cesta, soubor_recent(objid, f"{jmeno[:4]}-{jmeno[4:6]}-{jmeno[6:8]}"))
        self.assertEqual(self.kolo(ted=TED + timedelta(days=1), recent_od=None), 0)
        self.assertEqual(self.k_doplneni(), {})
        self.assertEqual(self.stav(), "2026-10-09")

    def test_kontrola_serveru_zkousi_soubory_k_doplneni_az_nakonec(self):
        # Pět souborů posledních dnů odpovídá pořád 500. V prvním kole pojistka ukončí
        # kolo už při kontrole serveru; soubory ale přibudou mezi soubory k doplnění
        # (i ten poslední), takže druhé kolo zkusí nejdřív jiné a dny okna projde.
        for den in ("20261007", "20261008", "20261009"):
            for objid in (BUDISOV, BOHUMIN):
                if (den, objid) != ("20261009", BOHUMIN):
                    self.server.pridej(f"recent/data/{den}_{objid}.json", soubor_recent(objid, f"{den[:4]}-{den[4:6]}-{den[6:]}"))
                    self.server.porucha(f"recent/data/{den}_{objid}.json", *["500"] * 300)
        self.assertEqual(self.kolo(), 1)
        self.assertIn("5 souborů za sebou se nepodařilo", self.zpravy())
        self.assertEqual(len(self.k_doplneni()), 5)
        self.assertEqual(self.kolo(ted=TED + timedelta(hours=1), recent_od=None), 1)
        self.assertTrue(self.existuje("raw", "recent", "2026-10", f"20261009_{BOHUMIN}.json"))
        self.assertEqual(self.stav(), "2026-10-09")

    def test_poskozeny_soubor_stavu(self):
        self.kolo()
        for obsah in ('{"recent_do": "9. 10. 2026", "k_doplneni": {}}',
                      '{"recent_do": "2026-10-09", "k_doplneni": {"../x.json": '
                      '{"dni": 1, "naposledy": "2026-10-10", "chyba": "vadný"}}}'):
            with open(os.path.join(self.koren, "stav-stahovani.txt"), "w", encoding="utf-8") as soubor:
                soubor.write(obsah)
            self.server.dotazy.clear()
            self.vymaz_zpravy()
            self.assertEqual(self.kolo(recent_od=None), 2)
            self.assertIn("nejde přečíst", self.zpravy())
            self.assertEqual(self.server.dotazy, [])               # kolo vůbec nezačalo

    def test_vypadek_recent(self):
        # Server běží, ale soubory recent nevydává (všude 404). Když nemá soubor
        # ani za jeden ze tří posledních dnů, krok recent se vynechá a okno dní
        # se nezvětšuje: každé kolo jen pár dotazů.
        self.kolo()                                                # stav 9. 10.
        for cesta in [c for c in self.server.soubory if c.startswith("recent/data/")]:
            self.server.odeber(cesta)
        for posun in (3, 4):
            self.server.dotazy.clear()
            self.vymaz_zpravy()
            self.assertEqual(self.kolo(ted=TED + timedelta(days=posun), recent_od=None), 1)
            self.assertIn("nejde získat ani jeden použitelný soubor (na serveru není: 6)", self.zpravy())
            self.assertIn("krok recent se v tomhle kole vynechá", self.zpravy())
            self.assertEqual(len(self.dotazy_recent()), 6)        # 3 dny kontroly x 2 stanice
            self.assertEqual(self.stav(), "2026-10-09")
        # Server je zase v pořádku: dny výpadku se dostahují.
        for den in ("2026-10-10", "2026-10-11", "2026-10-12", "2026-10-13"):
            self.server.pridej(f"recent/data/{den.replace('-', '')}_{BOHUMIN}.json", soubor_recent(BOHUMIN, den))
        self.assertEqual(self.kolo(ted=TED + timedelta(days=4), recent_od=None), 0)
        self.assertEqual(self.stav(), "2026-10-13")
        self.assertTrue(self.existuje("raw", "recent", "2026-10", f"20261010_{BOHUMIN}.json"))

    def test_chybejici_den_pred_nezverejnenym_neni_vypadek(self):
        # 8. 10. ČHMÚ nevydalo vůbec, 9. 10. ještě nevyšlo (kolo je 10. 10. ve 0:10 UTC).
        # Kontrola serveru najde 7. 10., takže to výpadek není.
        for objid in (BOHUMIN, BUDISOV):
            for den in ("20261008", "20261009"):
                self.server.odeber(f"recent/data/{den}_{objid}.json")
        self.assertEqual(self.kolo(ted=datetime(2026, 10, 10, 0, 10, tzinfo=UTC)), 0)
        self.assertNotIn("použitelný soubor", self.zpravy())
        self.assertEqual(self.stav(), "2026-10-07")

    def test_vadne_soubory_nejsou_vypadek(self):
        # Soubory na serveru jsou, jen nejdou zapsat: to není výpadek, chyby se hlásí u souborů.
        self.kolo()                                                # stav 9. 10.
        for den in ("2026-10-10", "2026-10-11"):
            vadny = soubor_recent(BOHUMIN, den)
            del vadny["objList"][0]["tsList"][0]["tsData"]
            self.server.pridej(f"recent/data/{den.replace('-', '')}_{BOHUMIN}.json", vadny)
        self.vymaz_zpravy()
        self.assertEqual(self.kolo(ted=TED + timedelta(days=2), recent_od=None), 1)
        self.assertNotIn("použitelný soubor", self.zpravy())
        self.assertEqual(self.zpravy().count("soubor se stáhl, ale nezapsal"), 2)
        self.assertEqual(len(self.k_doplneni()), 2)

    def test_obsahove_chyby_kolo_nezastavi(self):
        # Soubory, které přišly, ale nejdou zapsat, se mezi chyby za sebou nepočítají.
        for objid in (BUDISOV, BOHUMIN):
            self.server.pridej(f"now/data/{objid}.json", soubor_now(objid, tscon_id="XX"))
        with mock.patch.object(run, "NEPOVEDLO_ZA_SEBOU", 2):
            self.assertEqual(self.kolo(), 1)
        self.assertNotIn("za sebou se nepodařilo", self.zpravy())
        self.assertIn("now: vadný: 2", self.zpravy())
        self.assertTrue(self.existuje("raw", "recent", "2026-10", f"20261009_{BOHUMIN}.json"))   # recent šel dál

    def test_neocekavana_chyba_souboru(self):
        # Chyba v programu u souborů jedné stanice: ostatní stanice jdou dál. Výpis,
        # kde v programu chyba nastala, je v logu jen jednou, další chyby jedním řádkem.
        puvodni = run.load.zapis

        def zapis(spojeni, obsah):
            if obsah.get("druh") == "data" and obsah["zaznamy"][0]["station_id"] == BUDISOV:
                raise KeyError("chyba v programu")
            return puvodni(spojeni, obsah)

        with mock.patch.object(run.load, "zapis", side_effect=zapis):
            self.assertEqual(self.kolo(), 1)
        self.assertEqual(self.zpravy().count("Traceback"), 1)
        self.assertIn("KeyError: 'chyba v programu'", self.zpravy())
        self.assertIn("neočekávaná chyba při zpracování souboru: KeyError('chyba v programu')", self.zpravy())
        self.assertFalse(self.existuje("raw", "now", f"{BUDISOV}.json"))
        self.assertTrue(self.existuje("raw", "recent", "2026-10", f"20261009_{BOHUMIN}.json"))

    def test_neocekavana_chyba_vsude(self):
        # Chyba v programu u všech souborů dat: kolo projde, každý soubor je chyba v logu.
        puvodni = run.load.zapis

        def zapis(spojeni, obsah):
            if obsah.get("druh") == "data":
                raise RuntimeError("chyba v programu")
            return puvodni(spojeni, obsah)

        with mock.patch.object(run.load, "zapis", side_effect=zapis), \
                mock.patch.object(run, "NEPOVEDLO_ZA_SEBOU", 2):
            self.assertEqual(self.kolo(), 1)
        self.assertNotIn("za sebou se nepodařilo", self.zpravy())
        self.assertEqual(self.zpravy().count("Traceback"), 1)
        self.assertIn("now: vadný: 2", self.zpravy())
        self.assertEqual(self.stav(), "2026-10-06")                # nic hotového, příště od 7. 10. znovu

    def test_chyba_databaze_ukonci_kolo(self):
        # Databáze, do které nejde psát (zamčená, poškozená), se týká všech souborů.
        self.kolo()
        for objid in (BUDISOV, BOHUMIN):                           # na serveru jsou nové soubory now
            self.server.pridej(f"now/data/{objid}.json", soubor_now(objid, den="2026-10-11"),
                               cas=datetime(2026, 10, 11, 0, 40, tzinfo=UTC))
        self.server.dotazy.clear()
        zamceno = sqlite3.OperationalError("database is locked")
        with mock.patch.object(run, "NEPOVEDLO_ZA_SEBOU", 2), \
                mock.patch.object(run.load, "zapis", side_effect=zamceno):
            self.assertEqual(self.kolo(ted=TED + timedelta(hours=13), recent_od=None), 1)
        self.assertIn("chyba při zápisu: database is locked", self.zpravy())
        self.assertIn("2 souborů za sebou se nepodařilo", self.zpravy())
        self.assertEqual(self.dotazy_recent(), [])                 # skončilo už u now

    def test_ojedinele_chyby_kolo_nezastavi(self):
        # Mezi dvěma nepovedenými soubory je povedený, takže se nesčítají.
        for den in ("20261007", "20261009"):
            self.server.porucha(f"recent/data/{den}_{BUDISOV}.json", "500", "500", "500")
        with mock.patch.object(run, "NEPOVEDLO_ZA_SEBOU", 2):
            self.assertEqual(self.kolo(), 1)
        self.assertNotIn("za sebou", self.zpravy())
        self.assertTrue(self.existuje("raw", "recent", "2026-10", f"20261009_{BOHUMIN}.json"))

    def test_chyba_vypisu_metadat_nezastavi_data(self):
        self.kolo()                                                 # databáze s vymezením už je
        self.server.pridej(f"recent/data/20261010_{BOHUMIN}.json", soubor_recent(BOHUMIN, "2026-10-10"))
        self.server.porucha("recent/metadata/", "403")              # výpis metadat nejde stáhnout
        self.vymaz_zpravy()
        self.assertEqual(self.kolo(ted=datetime(2026, 10, 11, 6, 0, tzinfo=UTC), recent_od=None), 1)
        self.assertIn("recent/metadata/: server odpověděl 403", self.zpravy())
        self.assertIn("now: beze změny: 2", self.zpravy())         # data se stahovala dál
        self.assertTrue(self.existuje("raw", "recent", "2026-10", f"20261010_{BOHUMIN}.json"))

    def test_zamek_brani_druhemu_kolu(self):
        with run.Zamek(os.path.join(self.koren, "stahovani.lock")):   # jiné kolo právě běží
            self.assertEqual(self.kolo(), 2)
        self.assertIn("UPOZORNĚNÍ: jiné kolo stahování právě běží", self.zpravy())
        self.assertEqual(self.server.dotazy, [])                   # na server se neptal

    def test_zbyly_soubor_zamku_nevadi(self):
        # Soubor po kole, které spadlo: systém zámek uvolnil, soubor zůstal.
        with open(os.path.join(self.koren, "stahovani.lock"), "w") as soubor:
            soubor.write("kolo, které spadlo\n")
        self.assertEqual(self.kolo(), 0)

    def test_stara_databaze(self):
        spojeni = sqlite3.connect(os.path.join(self.koren, "hydro.sqlite"))
        spojeni.execute("CREATE TABLE observation (station_id TEXT, ts TEXT, value REAL)")   # stavba verze 0
        spojeni.close()
        self.assertEqual(self.kolo(), 2)
        self.assertIn("program čeká verzi 3", self.zpravy())
        self.assertEqual(self.server.dotazy, [])

    def test_bez_vymezeni(self):
        os.remove(os.path.join(self.koren, run.VYMEZENI))
        self.assertEqual(self.kolo(), 2)
        self.assertIn("Bez vymezení program neví, které stanice stahovat", self.zpravy())

    def test_vymezeni_nejde_zapsat(self):
        with open(os.path.join(self.koren, run.VYMEZENI), "a", encoding="utf-8", newline="") as soubor:
            soubor.write(VYMEZENI_CSV.splitlines()[2].replace("0-203-1-294000", "0-203-1-999999") + "\r\n")
        self.assertEqual(self.kolo(), 2)                             # stanice 999999 v katalogu není
        self.assertIn("se nepodařilo zapsat", self.zpravy())
        self.assertIn("python -m backend.pipeline.load data-input", self.zpravy())

    def test_prazdna_databaze_se_stazenymi_soubory(self):
        self.kolo()
        os.remove(os.path.join(self.koren, "hydro.sqlite"))       # databáze smazaná, soubory zůstaly
        self.server.dotazy.clear()
        self.assertEqual(self.kolo(ted=TED + timedelta(days=1), recent_od=None), 2)
        self.assertIn("neexistuje, ale ve složce", self.zpravy())
        self.assertIn(f"python -m backend.pipeline.load data-input {self.koren}", self.zpravy())
        self.assertEqual(self.server.dotazy, [])                   # nic nestahoval
        self.assertFalse(self.existuje("hydro.sqlite"))            # a databázi nezaložil

    def test_zkouska_se_smazanou_databazi(self):
        # Ve zkušebním provozu neradí load.py (ten zapisuje do ostré databáze), ale smazat složku.
        self.kolo(zkouska=True, recent_od=None)
        os.remove(os.path.join(self.koren, "hydro.sqlite"))
        self.assertEqual(self.kolo(zkouska=True, recent_od=None), 2)
        self.assertIn(f"Smažte celou zkušební složku {self.koren}", self.zpravy())
        self.assertNotIn("backend.pipeline.load", self.zpravy())

    def test_smazana_databaze_se_stazenymi_metadaty(self):
        # Zůstala jen metadata: číselník na disku by se znovu nestáhl a v nové databázi by chyběl.
        self.kolo(historie=True)
        os.remove(os.path.join(self.koren, "hydro.sqlite"))
        for slozka in ("raw", "logs"):
            if self.existuje(slozka):
                shutil.rmtree(os.path.join(self.koren, slozka))
        self.assertEqual(self.kolo(historie=True, recent_od=None), 2)
        self.assertIn(f"ve složce {os.path.join(self.koren, 'metadata')}", self.zpravy())

    def test_prazdna_tabulka_stanic(self):
        # Katalog na disku je (metadata se tedy nestahují), v databázi ale není.
        db.pripoj(os.path.join(self.koren, "hydro.sqlite")).close()    # prázdná databáze
        os.makedirs(os.path.join(self.koren, "metadata"))
        for jmeno in ("meta1-20261009.json", "meta2-20261009.json"):
            with open(os.path.join(self.koren, "metadata", jmeno), "w", encoding="utf-8") as soubor:
                json.dump(katalog_se_stanicemi() if jmeno.startswith("meta1") else ciselnik_recent(), soubor)
        self.assertEqual(self.kolo(), 2)
        self.assertIn("tabulka stanic je prázdná", self.zpravy())

    def test_chyba_databaze_uprostred_kola(self):
        # Databáze se pokazí až během kola: je to chyba kola (1), ne „kolo nemohlo začít“ (2).
        poskozena = sqlite3.DatabaseError("database disk image is malformed")
        with mock.patch.object(run, "stanice_z_databaze", side_effect=poskozena):
            self.assertEqual(self.kolo(), 1)
        self.assertIn("chyba databáze, kolo končí: database disk image is malformed", self.zpravy())
        with run.Zamek(os.path.join(self.koren, "stahovani.lock")):   # zámek je zase volný
            pass


# ---------------------------------------------------------------------------
# 3. Historická data a zkušební provoz
# ---------------------------------------------------------------------------

class TestHistorieAZkouska(TestKola):

    def test_historie(self):
        self.assertEqual(self.kolo(historie=True), 0)
        denni = sorted(os.listdir(os.path.join(self.koren, "raw", "historical", "daily")))
        self.assertEqual(denni, [f"H_{BOHUMIN}_DQ_{rok}.json" for rok in (1920, 2024, 2025)])   # cizí stanice ne
        self.assertTrue(self.existuje("raw", "historical", "monthly", f"H_{BOHUMIN}_MQ_2025.json"))
        self.assertTrue(self.existuje("metadata", "historical", "meta2.json"))
        self.assertEqual(self.dotaz("SELECT area_km2, hlgp4 FROM station WHERE station_id = ?", BOHUMIN),
                         [(4662.0, "2-03-02-0110")])
        self.assertEqual(self.dotaz("SELECT COUNT(*) FROM observation WHERE tscon_id IN ('HD', 'PD')"), [(18,)])
        self.assertEqual(self.dotaz("SELECT COUNT(*) FROM observation WHERE tscon_id IN ('QM', 'TM')"), [(24,)])

    def test_databaze_jde_postavit_znovu_ze_souboru(self):
        # README radí databázi postavit znovu ze složky dat (python -m backend.pipeline.load):
        # musí to projít bez chyby a vyjít stejně (stav, log ani zámek tomu nevadí).
        self.kolo(historie=True)
        self.server.pridej(f"now/data/{BOHUMIN}.json", soubor_now(BOHUMIN, predpoved_od="2026-10-10T11:00:00Z"),
                           cas=datetime(2026, 10, 10, 12, 40, 2, tzinfo=UTC))
        self.kolo(ted=TED + timedelta(hours=1), recent_od=None)     # druhý běh předpovědi jen v archivu
        nova = os.path.join(os.path.dirname(self.koren), "obnova.sqlite")
        with redirect_stdout(io.StringIO()) as vypis:
            kod = load.main([self.koren], cesta_databaze=nova)
        self.assertEqual(kod, 0, vypis.getvalue())
        spojeni = db.pripoj(nova)
        try:
            self.assertEqual(db.pocty(spojeni), self.pocty())
        finally:
            spojeni.close()

    def test_historie_podruhe_jen_zmenene(self):
        self.kolo(historie=True)
        self.server.dotazy.clear()
        self.assertEqual(self.kolo(historie=True, recent_od=None), 0)
        self.assertFalse([c for c, _ in self.server.dotazy if c.startswith("historical/data/daily/H_")])
        self.assertIn("historical daily: souborů stanic z vymezení na serveru: 3; už staženo: 3", self.zpravy())
        # ČHMÚ soubor za rok 2025 přegeneruje: změní se čas i obsah
        novy = denni_historicky(BOHUMIN, 2025)
        novy["tsList"][0]["tsData"]["data"]["values"][0][1] = 999
        self.server.pridej(f"historical/data/daily/H_{BOHUMIN}_DQ_2025.json", novy,
                           cas=datetime(2026, 5, 21, 11, 19, 4, tzinfo=UTC))
        self.server.dotazy.clear()
        self.kolo(historie=True, recent_od=None)
        self.assertEqual([c for c, _ in self.server.dotazy if c.startswith("historical/data/daily/H_")],
                         [f"historical/data/daily/H_{BOHUMIN}_DQ_2025.json"])
        self.assertEqual(self.dotaz("SELECT value FROM observation WHERE tscon_id = 'HD' AND ts = "
                                    "'2025-01-01T00:00:00Z'"), [(999,)])

    def test_zkouska(self):
        self.assertEqual(self.kolo(zkouska=True, recent_od=None), 0)
        self.assertEqual(sorted(os.listdir(os.path.join(self.koren, "raw", "now"))), [f"{BOHUMIN}.json", "predpovedi"])
        self.assertEqual(sorted(os.listdir(os.path.join(self.koren, "raw", "recent", "2026-10"))),
                         [f"20261008_{BOHUMIN}.json", f"20261009_{BOHUMIN}.json"])        # dva poslední dny
        self.assertEqual(os.listdir(os.path.join(self.koren, "raw", "historical", "daily")),
                         [f"H_{BOHUMIN}_DQ_2025.json"])                                     # jen poslední rok
        self.assertFalse(self.existuje("stav-stahovani.txt"))
        self.assertIn("ZKUŠEBNÍ PROVOZ", self.zpravy())
        self.assertTrue(self.existuje("raw", "characteristic", "discharge_rating_curve", f"RC_{BOHUMIN}.json"))
        self.assertFalse(self.existuje("raw", "historical", "hourly"))


# ---------------------------------------------------------------------------
# 3a. Charakteristiky, měrné křivky a hodinová data
# ---------------------------------------------------------------------------

class TestCharakteristiky(TestKola):

    def dotazy_charakteristik(self):
        return [c for c, _ in self.server.dotazy if c.startswith("characteristic/")]

    def novy_den(self, krivka=None):
        """Na server přidá katalog a číselník z 10. 10. a znovu vygenerovanou křivku. Vrátí čas dalšího kola."""
        cas = datetime(2026, 10, 10, 23, 1, 9, tzinfo=UTC)
        self.server.pridej("recent/metadata/meta1-20261010.json", katalog_se_stanicemi("2026-10-10T23:00:04Z"), cas=cas)
        self.server.pridej("recent/metadata/meta2-20261010.json", ciselnik_recent("2026-10-10T23:00:06Z"), cas=cas)
        self.server.pridej(f"{KRIVKY}RC_{BOHUMIN}.json", krivka or vzorek_krivka(), cas=CAS_KRIVKY + timedelta(days=1))
        self.server.dotazy.clear()
        self.vymaz_zpravy()
        return datetime(2026, 10, 10, 23, 10, tzinfo=UTC)

    def test_prvni_kolo_stahne_charakteristiky(self):
        self.assertEqual(self.kolo(), 0)
        slozka = os.path.join(self.koren, "raw", "characteristic", "hydrological_characteristic")
        self.assertEqual(sorted(os.listdir(slozka)), [f"CHAR_MDQ_{BOHUMIN}.json", f"CHAR_MONQ_{BOHUMIN}.json",
                                                      f"NY_{BOHUMIN}.json"])      # cizí stanice ne
        self.assertTrue(self.existuje("raw", "characteristic", "discharge_rating_curve", f"RC_{BOHUMIN}.json"))
        self.assertEqual(self.dotaz("SELECT COUNT(*) FROM characteristic WHERE station_id = ?", BOHUMIN), [(58,)])
        self.assertEqual(self.dotaz("SELECT COUNT(*), MIN(curve_id) FROM rating_curve"), [(10, "65")])
        self.assertIn("charakteristiky hydrological_characteristic: souborů stanic z vymezení na serveru: 3; nový: 3",
                      self.zpravy())
        self.assertIn("charakteristiky discharge_rating_curve: souborů stanic z vymezení na serveru: 1; nový: 1",
                      self.zpravy())

    def test_bez_noveho_katalogu_se_nekontroluji(self):
        self.kolo()
        self.server.dotazy.clear()
        self.assertEqual(self.kolo(ted=TED + timedelta(hours=1), recent_od=None), 0)
        self.assertEqual(self.dotazy_charakteristik(), [])

    def test_s_novym_katalogem_se_zkontroluji(self):
        self.kolo()
        ted = self.novy_den()                                       # křivka se stejným obsahem
        self.assertEqual(self.kolo(ted=ted, recent_od=None), 0)
        self.assertEqual(self.dotazy_charakteristik(), [CHARAKTERISTIKY, KRIVKY, f"{KRIVKY}RC_{BOHUMIN}.json"])
        self.assertIn("charakteristiky hydrological_characteristic: souborů stanic z vymezení na serveru: 3; "
                      "už staženo: 3", self.zpravy())
        self.assertIn("charakteristiky discharge_rating_curve: souborů stanic z vymezení na serveru: 1; "
                      "beze změny: 1", self.zpravy())
        # křivka má čas nového souboru, další kontrola ji tedy nestáhne znovu
        self.server.dotazy.clear()
        self.kolo(historie=True, ted=ted + timedelta(hours=1), recent_od=None)
        self.assertEqual(self.dotazy_charakteristik(), [CHARAKTERISTIKY, KRIVKY])

    def test_nova_krivka(self):
        self.kolo()
        nova = vzorek_krivka()
        nova["curveID"] = "66"
        nova["dtFrom"] = "01.10.2026"
        nova["curveData"]["data"]["values"][0] = [100, 2.7]
        ted = self.novy_den(krivka=nova)
        self.assertEqual(self.kolo(ted=ted, recent_od=None), 0)
        self.assertEqual(self.dotaz("SELECT DISTINCT curve_id, valid_from FROM rating_curve"), [("66", "2026-10-01")])
        self.assertEqual(self.dotaz("SELECT q FROM rating_curve WHERE h = 100"), [(2.7,)])
        self.assertIn(f"charakteristiky: měrná křivka stanice {BOHUMIN} č. 66: zapsáno bodů: 10 "
                      "(nahradila křivku č. 65)", self.zpravy())

    def test_nepovedeny_vypis_se_zkusi_v_dalsim_kole(self):
        self.server.porucha(CHARAKTERISTIKY, "403")
        self.assertEqual(self.kolo(), 1)
        self.assertIn("CHYBA: charakteristiky hydrological_characteristic: ", self.zpravy())
        self.assertTrue(self.existuje("raw", "characteristic", "discharge_rating_curve", f"RC_{BOHUMIN}.json"))
        # bez nového katalogu, ale složka sady je prázdná: zkusí se hned v dalším kole
        self.server.dotazy.clear()
        self.assertEqual(self.kolo(ted=TED + timedelta(hours=1), recent_od=None), 0)
        self.assertIn(CHARAKTERISTIKY, self.dotazy_charakteristik())
        self.assertNotIn(f"{KRIVKY}RC_{BOHUMIN}.json", self.dotazy_charakteristik())   # křivka už je aktuální
        self.assertEqual(self.dotaz("SELECT COUNT(*) FROM characteristic"), [(58,)])

    def test_vadna_krivka_nezastavi_ostatni(self):
        vadna = vzorek_krivka()
        vadna["curveData"]["data"]["values"] = []
        self.server.pridej(f"{KRIVKY}RC_{BOHUMIN}.json", vadna, cas=CAS_KRIVKY)
        self.assertEqual(self.kolo(), 1)
        self.assertIn("měrná křivka nemá žádný bod", self.zpravy())
        self.assertFalse(self.existuje("raw", "characteristic", "discharge_rating_curve", f"RC_{BOHUMIN}.json"))
        self.assertEqual(self.dotaz("SELECT COUNT(*) FROM characteristic"), [(58,)])
        self.assertEqual(self.dotaz("SELECT COUNT(*) FROM rating_curve"), [(0,)])

    def test_smazana_databaze_se_stazenymi_charakteristikami(self):
        self.kolo()
        os.remove(os.path.join(self.koren, "hydro.sqlite"))
        for slozka in (("raw", "now"), ("raw", "recent"), ("metadata",)):
            shutil.rmtree(os.path.join(self.koren, *slozka))
        self.assertEqual(self.kolo(ted=TED + timedelta(days=1), recent_od=None), 2)
        self.assertIn(f"ve složce {os.path.join(self.koren, 'raw', 'characteristic')}", self.zpravy())

    def test_hodinova_data_jen_s_volbou(self):
        self.server.pridej(f"historical/data/hourly/H_{BOHUMIN}_HQ_2025.json", hodinovy_historicky(BOHUMIN, 2025),
                           cas=datetime(2026, 5, 21, 11, 30, 4, tzinfo=UTC))
        self.assertEqual(self.kolo(historie=True), 0)
        self.assertFalse(self.existuje("raw", "historical", "hourly"))
        self.assertEqual(self.kolo(historie=True, hodinova=True, recent_od=None), 0)
        self.assertTrue(self.existuje("raw", "historical", "hourly", f"H_{BOHUMIN}_HQ_2025.json"))
        self.assertEqual(self.dotaz("SELECT tscon_id, COUNT(*) FROM observation WHERE tscon_id IN ('HH', 'QH') "
                                    "GROUP BY tscon_id ORDER BY tscon_id"), [("HH", 2), ("QH", 2)])
        self.assertIn("historical hourly: souborů stanic z vymezení na serveru: 1; nový: 1", self.zpravy())

    def test_zkouska_hodinova_data_nestahuje(self):
        # příkazová řádka tu kombinaci nepustí, kolo() ji ale musí zvládnout samo
        self.server.pridej(f"historical/data/hourly/H_{BOHUMIN}_HQ_2025.json", hodinovy_historicky(BOHUMIN, 2025),
                           cas=datetime(2026, 5, 21, 11, 30, 4, tzinfo=UTC))
        self.assertEqual(self.kolo(zkouska=True, hodinova=True, recent_od=None), 0)
        self.assertFalse(self.existuje("raw", "historical", "hourly"))


# ---------------------------------------------------------------------------
# 3b. Nové stanice v katalogu
# ---------------------------------------------------------------------------

# Polygon povodí 2-03 z vrstvy rozvodnic, jak ho vrací povodi.v_povodi (údaje jako u Bohumína ve VYMEZENI_CSV).
OSTRAVICE = {"index_right": 2, "globalid": "b407fb25-6183-4035-b274-7e1b89d86244", "OBJECTID": 18, "chp_2": "2-03",
             "a_km2": 2087.2011718800004, "aa_km2": 485.8039856,
             "naz_pov": "Ostravice a Odra od Ostravice po Olši a Olše", "sub_basin": "horni-odra"}


class TestNoveStanice(TestKola):
    """
    Kontrola nových stanic po novém katalogu (run.pridej_nove_stanice). Skutečnou vrstvu
    rozvodnic a geopandas tu nahrazuje napodobená funkce povodi.v_povodi: stanice ze slovníku
    self.v_povodi „leží v povodí“, ostatní ne. Samotnou geometrii zkouší test_povodi.py.
    """

    def setUp(self):
        super().setUp()
        with open(os.path.join(self.koren, run.ROZVODNICE), "w", encoding="utf-8") as soubor:
            soubor.write('{"type": "FeatureCollection", "features": []}')
        self.v_povodi = {}
        zaplata = mock.patch.object(run.povodi, "v_povodi", side_effect=self.napodobene_v_povodi)
        self.kontrola = zaplata.start()
        self.addCleanup(zaplata.stop)
        self.vymezeni = os.path.join(self.koren, run.VYMEZENI)

    def napodobene_v_povodi(self, stanice, vrstva):
        return {s["station_id"]: dict(self.v_povodi[s["station_id"]]) for s in stanice
                if s["station_id"] in self.v_povodi and s["lat"] is not None}

    def novy_katalog(self, *radky, den=date(2026, 10, 10)):
        """Na server přidá katalog a číselník ze dne den se stanicemi navíc. Vrátí čas kola, které je stáhne."""
        katalog = katalog_se_stanicemi(f"{den}T23:00:04Z")
        katalog["data"]["data"]["values"].extend(radky)
        cas = datetime(den.year, den.month, den.day, 23, 1, 9, tzinfo=UTC)
        self.server.pridej(f"recent/metadata/meta1-{den:%Y%m%d}.json", katalog, cas=cas)
        self.server.pridej(f"recent/metadata/meta2-{den:%Y%m%d}.json", ciselnik_recent(f"{den}T23:00:06Z"), cas=cas)
        self.server.dotazy.clear()
        self.vymaz_zpravy()
        return datetime(den.year, den.month, den.day, 23, 10, tzinfo=UTC)

    def obsah_vymezeni(self):
        with open(self.vymezeni, "rb") as soubor:
            return soubor.read()

    def chp_2(self, objid):
        return self.dotaz("SELECT chp_2 FROM station WHERE station_id = ?", objid)[0][0]

    def test_nova_stanice_v_povodi_se_prida_a_stahuje(self):
        self.assertEqual(self.kolo(), 0)                           # databáze s katalogem z 9. 10.
        self.server.pridej(f"now/data/{NOVA}.json", soubor_now(NOVA))
        self.server.pridej(f"recent/data/20261009_{NOVA}.json", soubor_recent(NOVA, "2026-10-09"))
        self.server.pridej(f"recent/data/20260105_{NOVA}.json", soubor_recent(NOVA, "2026-01-05"))
        self.v_povodi[NOVA] = OSTRAVICE
        ted = self.novy_katalog(umely_radek_katalogu(NOVA, "Nová stanice"))
        self.assertEqual(self.kolo(ted=ted, recent_od=None), 0)

        # vymezení: původní obsah beze změny (i BOM a konce řádků \r\n), nová stanice na konci
        obsah = self.obsah_vymezeni()
        self.assertTrue(obsah.startswith(VYMEZENI_CSV.encode("utf-8")))
        self.assertTrue(obsah.endswith(b"\r\n"))
        self.assertEqual(parse.precti_vymezeni(self.vymezeni)[-1], {"station_id": NOVA, "chp_2": "2-03"})
        with open(self.vymezeni, encoding="utf-8-sig", newline="") as soubor:
            radek = list(csv.DictReader(soubor))[-1]
        self.assertEqual([radek[s] for s in ("objID", "STATION_NAME", "GEOGR1", "GEOGR2", "ISFORECAST", "index_right",
                                             "naz_pov", "DRYH")],
                         [NOVA, "Nová stanice", "50.0", "15.0", "0", "2", OSTRAVICE["naz_pov"], ""])
        # databáze a stahování: now, okno recent i letošek před ním
        self.assertEqual(self.chp_2(NOVA), "2-03")
        self.assertTrue(self.existuje("raw", "now", f"{NOVA}.json"))
        self.assertTrue(self.existuje("raw", "recent", "2026-10", f"20261009_{NOVA}.json"))
        self.assertTrue(self.existuje("raw", "recent", "2026-01", f"20260105_{NOVA}.json"))
        self.assertIn(f"UPOZORNĚNÍ: nová stanice {NOVA} Nová stanice (Umělý tok) leží v povodí Odry (2-03 "
                      f"{OSTRAVICE['naz_pov']}) a ve vymezení nebyla: přidána do {self.vymezeni}", self.zpravy())
        self.assertIn("vymezení povodí: stanic: 3 (2-01: 1, 2-03: 2)", self.zpravy())
        self.assertIn("stanic ke stažení: 3", self.zpravy())
        # 1. 1. až 6. 10. (okno je 7.–9. 10.): 279 dní, na serveru je jen 5. 1.
        self.assertIn(f"recent, nová stanice {NOVA}, 2026-01-01 až 2026-10-06: na serveru není: 278, nový: 1",
                      self.zpravy())
        # Další kolo: stanice se stahuje dál, kontrola ani dostahování se neopakují.
        self.server.dotazy.clear()
        self.vymaz_zpravy()
        self.assertEqual(self.kolo(ted=ted + timedelta(hours=1), recent_od=None), 0)
        self.assertEqual(self.kontrola.call_count, 2)
        self.assertEqual(self.server.pocet_dotazu(f"now/data/{NOVA}.json"), 1)
        self.assertNotIn(f"recent/data/20260106_{NOVA}.json", self.dotazy_recent())

    def test_nova_stanice_mimo_povodi_jen_v_logu(self):
        self.kolo()
        pred = self.obsah_vymezeni()
        ted = self.novy_katalog(umely_radek_katalogu(NOVA, "Staré Město pod Landštejnem"))
        self.assertEqual(self.kolo(ted=ted, recent_od=None), 0)
        self.assertIn(f"katalog: nová stanice {NOVA} Staré Město pod Landštejnem (Umělý tok) leží mimo povodí Odry, "
                      "nestahuje se", self.zpravy())
        self.assertIn("kontrola nových stanic: ze stanic katalogu mimo vymezení (5) neleží v povodí Odry žádná",
                      self.zpravy())
        self.assertEqual(self.obsah_vymezeni(), pred)
        self.assertIsNone(self.chp_2(NOVA))
        self.assertEqual(self.server.pocet_dotazu(f"now/data/{NOVA}.json"), 0)

    def test_prvni_katalog_nehlasi_vsechny_stanice_jako_nove(self):
        self.assertEqual(self.kolo(), 0)                           # do prázdné databáze
        self.assertNotIn("nová stanice", self.zpravy())
        self.assertIn("ze stanic katalogu mimo vymezení (4) neleží v povodí Odry žádná", self.zpravy())

    def test_stanice_ktera_ve_vymezeni_chybela_se_prida(self):
        # Šance je v katalogu od začátku (třeba jí ČHMÚ opravilo souřadnice): přidá se, jen ne jako „nová“.
        self.v_povodi[SANCE] = OSTRAVICE
        self.assertEqual(self.kolo(), 0)
        self.assertEqual(self.chp_2(SANCE), "2-03")
        self.assertIn(f"UPOZORNĚNÍ: stanice {SANCE} Šance pod nádrží (Ostravice) leží v povodí Odry", self.zpravy())
        self.assertIn(f"now/data/{SANCE}.json", [c for c, _ in self.server.dotazy])

    def test_radek_ktery_uz_ve_vymezeni_je_se_nezdvoji(self):
        # Minule se soubor zapsal, ale databáze ne: tentokrát se jen zapíše databáze.
        self.kolo()
        radek = VYMEZENI_CSV.splitlines()[2].replace(BOHUMIN, SANCE)
        with open(self.vymezeni, "a", encoding="utf-8", newline="") as soubor:
            soubor.write(radek + "\r\n")
        pred = self.obsah_vymezeni()
        self.v_povodi[SANCE] = OSTRAVICE
        self.assertEqual(self.kolo(ted=self.novy_katalog(), recent_od=None), 0)
        self.assertEqual(self.obsah_vymezeni(), pred)
        self.assertEqual(self.chp_2(SANCE), "2-03")

    def test_vymezeni_nejde_zapsat(self):
        # Soubor vymezení drží jiný program (třeba Excel): nic se nepřidá, další katalog to zkusí znovu.
        self.kolo()
        self.v_povodi[NOVA] = OSTRAVICE
        ted = self.novy_katalog(umely_radek_katalogu(NOVA))
        puvodni = run._zapis_naraz

        def zapis(cesta, data):
            if cesta.endswith(run.VYMEZENI):
                raise PermissionError("soubor drží jiný program")
            return puvodni(cesta, data)

        pred = self.obsah_vymezeni()
        with mock.patch.object(run, "_zapis_naraz", side_effect=zapis):
            self.assertEqual(self.kolo(ted=ted, recent_od=None), 1)
        self.assertIn(f"se nepodařilo přidat stanice v povodí Odry ({NOVA}): soubor drží jiný program", self.zpravy())
        self.assertEqual(self.obsah_vymezeni(), pred)
        self.assertIsNone(self.chp_2(NOVA))
        self.assertIn("now: beze změny: 2", self.zpravy())           # data se stahovala dál
        ted = self.novy_katalog(umely_radek_katalogu(NOVA), den=date(2026, 10, 11))
        self.assertEqual(self.kolo(ted=ted, recent_od=None), 0)
        self.assertEqual(self.chp_2(NOVA), "2-03")
        self.assertIn(f"UPOZORNĚNÍ: stanice {NOVA} Umělá stanice (Umělý tok) leží v povodí Odry", self.zpravy())

    def test_vypnute_pridavani_jen_hlasi(self):
        self.v_povodi[SANCE] = OSTRAVICE
        pred = self.obsah_vymezeni()
        with mock.patch.object(run, "PRIDAVAT_NOVE_STANICE", False):
            self.assertEqual(self.kolo(), 0)
        self.assertIn(f"UPOZORNĚNÍ: stanice {SANCE} Šance pod nádrží (Ostravice) leží v povodí Odry (2-03) a není "
                      "ve vymezení; samo přidávání je vypnuté", self.zpravy())
        self.assertEqual(self.obsah_vymezeni(), pred)
        self.assertIsNone(self.chp_2(SANCE))

    def test_podezrele_mnoho_novych_stanic(self):
        self.kolo()
        nove = [f"0-203-1-29900{i}" for i in range(run.NEJVIC_NOVYCH_STANIC + 1)]
        self.v_povodi.update({objid: OSTRAVICE for objid in nove})
        pred = self.obsah_vymezeni()
        ted = self.novy_katalog(*[umely_radek_katalogu(objid) for objid in nove])
        self.assertEqual(self.kolo(ted=ted, recent_od=None), 1)
        self.assertIn(f"CHYBA: kontrola nových stanic: v povodí Odry by přibylo stanic: {len(nove)}", self.zpravy())
        self.assertEqual(self.obsah_vymezeni(), pred)
        self.assertEqual(self.dotaz("SELECT COUNT(*) FROM station WHERE chp_2 IS NOT NULL"), [(2,)])

    def test_bez_vrstvy_jen_upozorneni(self):
        self.kolo()
        os.remove(os.path.join(self.koren, run.ROZVODNICE))
        ted = self.novy_katalog(umely_radek_katalogu(NOVA))
        self.assertEqual(self.kolo(ted=ted, recent_od=None), 0)
        self.assertIn("UPOZORNĚNÍ: kontrola nových stanic se vynechala: vrstva rozvodnic", self.zpravy())
        self.assertIn(f"UPOZORNĚNÍ: katalog: nová stanice {NOVA} Umělá stanice (Umělý tok); jestli leží v povodí "
                      "Odry, teď nejde ověřit", self.zpravy())
        self.assertEqual(self.kontrola.call_count, 1)              # jen v prvním kole

    def test_bez_geopandas_jen_upozorneni(self):
        self.kontrola.side_effect = ModuleNotFoundError("No module named 'geopandas'")
        self.assertEqual(self.kolo(), 0)
        self.assertIn("UPOZORNĚNÍ: kontrola nových stanic se vynechala: chybí knihovna geopandas", self.zpravy())
        self.assertIn("python -m pip install -r requirements.txt", self.zpravy())

    def test_chyba_kontroly_kolo_nezastavi(self):
        self.kontrola.side_effect = ValueError("vrstva nemá sloupec chp_2")
        self.assertEqual(self.kolo(), 1)
        self.assertIn("CHYBA: kontrola nových stanic se nepovedla", self.zpravy())
        self.assertIn("ValueError: vrstva nemá sloupec chp_2", self.zpravy())      # i s výpisem, kde nastala
        self.assertTrue(self.existuje("raw", "recent", "2026-10", f"20261009_{BOHUMIN}.json"))

    def test_chyba_v_programu_pri_pridavani_kolo_nezastavi(self):
        self.v_povodi[SANCE] = OSTRAVICE
        with mock.patch.object(run, "_pripis_do_vymezeni", side_effect=TypeError("chyba v programu")):
            self.assertEqual(self.kolo(), 1)
        self.assertIn("CHYBA: kontrola nových stanic: neočekávaná chyba", self.zpravy())
        self.assertIn("TypeError: chyba v programu", self.zpravy())
        self.assertIn("now: nový: 2", self.zpravy())
        self.assertIsNone(self.chp_2(SANCE))

    def test_bez_noveho_katalogu_ani_ve_zkousce_se_nekontroluje(self):
        self.kolo()
        self.kolo(ted=TED + timedelta(hours=1), recent_od=None)
        self.assertEqual(self.kontrola.call_count, 1)
        self.kolo(zkouska=True, recent_od=None, ted=TED + timedelta(days=1))
        self.assertEqual(self.kontrola.call_count, 1)

    def test_pri_vypadku_recent_se_nedostahuje(self):
        self.kolo()
        self.v_povodi[NOVA] = OSTRAVICE
        for cesta in [c for c in self.server.soubory if c.startswith("recent/data/")]:
            self.server.odeber(cesta)                              # recent nevydává nic
        ted = self.novy_katalog(umely_radek_katalogu(NOVA), den=date(2026, 10, 13))   # dny 10.–12. 10. nejsou
        self.assertEqual(self.kolo(ted=ted, recent_od=None), 1)
        self.assertIn("krok recent se v tomhle kole vynechá", self.zpravy())
        self.assertIn(f"recent: letošní data nových stanic ({NOVA}) se nedostahovala; dostahujte je: "
                      "python -m backend.pipeline.run --od 2026-01-01", self.zpravy())
        self.assertNotIn(f"recent/data/20260101_{NOVA}.json", self.dotazy_recent())

    def test_prerusene_dostahovani(self):
        # Pojistka ukončí kolo při dostahování letoška: v logu je, odkud pokračovat.
        self.kolo()
        self.v_povodi[NOVA] = OSTRAVICE
        for den in ("20260101", "20260102"):
            self.server.pridej(f"recent/data/{den}_{NOVA}.json", soubor_recent(NOVA, f"{den[:4]}-{den[4:6]}-{den[6:]}"))
            self.server.porucha(f"recent/data/{den}_{NOVA}.json", "500", "500", "500")
        ted = self.novy_katalog(umely_radek_katalogu(NOVA))
        with mock.patch.object(run, "NEPOVEDLO_ZA_SEBOU", 2):
            self.assertEqual(self.kolo(ted=ted, recent_od=None), 1)
        self.assertIn(f"dostahování nové stanice {NOVA} se přerušilo u dne 2026-01-02; zbytek dostahujte: "
                      "python -m backend.pipeline.run --od 2026-01-02", self.zpravy())
        self.assertEqual(sorted(self.k_doplneni()), [f"20260101_{NOVA}.json", f"20260102_{NOVA}.json"])
        self.assertEqual(self.chp_2(NOVA), "2-03")                 # stanice ve vymezení zůstala


# ---------------------------------------------------------------------------
# 4. Příkazová řádka a spouštěč pro Plánovač úloh
# ---------------------------------------------------------------------------

class TestPrikazovaRadka(TestKola):

    def test_zkouska_z_prikazove_radky(self):
        koren = os.path.join(os.path.dirname(self.koren), "data-zkouska")
        with mock.patch.object(run, "SLOZKA_ZKOUSKY", koren), \
                mock.patch.object(run, "datetime", wraps=datetime) as hodiny:
            hodiny.now.return_value = TED                       # „teď“ i pro kolo spuštěné přes main
            vypis = io.StringIO()
            with redirect_stdout(vypis):
                kod = run.main(["--zkouska"])
        self.assertEqual(kod, 0)
        self.assertIn("předpovědi (tabulka forecast)", vypis.getvalue())   # na konci přehled databáze
        self.assertTrue(os.path.exists(os.path.join(koren, "hydro.sqlite")))
        self.assertTrue(os.listdir(os.path.join(koren, "logs")))

    def test_spatne_datum(self):
        with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", io.StringIO()) as chyby:
            with self.assertRaises(SystemExit) as konec:
                run.main(["--od", "10.10.2026"])
        self.assertEqual(konec.exception.code, 2)
        self.assertIn("RRRR-MM-DD", chyby.getvalue())

    def test_od_mimo_recent(self):
        # Sekce recent má jen letošní rok a nejvýš včerejšek (TED je 10. 10.).
        for od in ("2025-12-31", "2026-10-10"):
            with mock.patch.object(run, "datetime", wraps=datetime) as hodiny, redirect_stdout(io.StringIO()), \
                    mock.patch("sys.stderr", io.StringIO()) as chyby:
                hodiny.now.return_value = TED
                with self.assertRaises(SystemExit) as konec:
                    run.main(["--od", od])
            self.assertEqual(konec.exception.code, 2)
            self.assertIn("sekce recent má jen dny od 2026-01-01 do včerejška (2026-10-09)", chyby.getvalue())

    def test_od_neplatne_jinak(self):
        pripady = ((["--od", "2026-10-01", "--zkouska"], TED, "nejde použít se --zkouska"),
                   (["--od", "2026-12-31"], datetime(2027, 1, 1, 8, 0, tzinfo=UTC), "je 1. ledna"))
        for argumenty, ted, zprava in pripady:
            with mock.patch.object(run, "datetime", wraps=datetime) as hodiny, redirect_stdout(io.StringIO()), \
                    mock.patch("sys.stderr", io.StringIO()) as chyby:
                hodiny.now.return_value = ted
                with self.assertRaises(SystemExit) as konec:
                    run.main(argumenty)
            self.assertEqual(konec.exception.code, 2)
            self.assertIn(zprava, chyby.getvalue())

    def test_hodinova_jen_s_historii(self):
        pripady = ((["--hodinova"], "--hodinova jde jen spolu se --historie"),
                   (["--historie", "--hodinova", "--zkouska"], "--hodinova nejde použít se --zkouska"))
        for argumenty, zprava in pripady:
            with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", io.StringIO()) as chyby:
                with self.assertRaises(SystemExit) as konec:
                    run.main(argumenty)
            self.assertEqual(konec.exception.code, 2)
            self.assertIn(zprava, chyby.getvalue())

    def test_od_z_prikazove_radky(self):
        with mock.patch.object(run, "SLOZKA_DAT", self.koren), \
                mock.patch.object(run, "datetime", wraps=datetime) as hodiny, redirect_stdout(io.StringIO()):
            hodiny.now.return_value = TED
            self.assertEqual(run.main(["--od", "2026-10-07"]), 0)
        self.assertIn(f"recent/data/20261007_{BUDISOV}.json", self.dotazy_recent())   # od 7. 10.
        self.assertNotIn(f"recent/data/20261006_{BUDISOV}.json", self.dotazy_recent())
        self.assertEqual(self.stav(), "2026-10-09")

    def test_neocekavana_chyba_skonci_v_logu(self):
        with mock.patch.object(run, "SLOZKA_DAT", self.koren), \
                mock.patch.object(run, "kolo", side_effect=RuntimeError("chyba v programu")):
            with redirect_stdout(io.StringIO()):
                kod = run.main([])
        self.assertEqual(kod, 1)
        logy = os.listdir(os.path.join(self.koren, "logs"))
        with open(os.path.join(self.koren, "logs", logy[0]), encoding="utf-8") as soubor:
            obsah = soubor.read()
        self.assertIn("neočekávaná chyba", obsah)
        self.assertIn("RuntimeError: chyba v programu", obsah)            # i s výpisem, kde nastala

    def test_spoustec_se_presune_do_projektu(self):
        projekt = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with mock.patch("os.chdir") as presun, mock.patch("runpy.run_module") as spust:
            runpy.run_path(os.path.join(projekt, "stahovani.pyw"))       # provede kód spouštěče
        presun.assert_called_once_with(projekt)
        spust.assert_called_once_with("backend.pipeline.run", run_name="__main__", alter_sys=True)

    def test_spoustec_bez_terminalu_zapise_chybu(self):
        # pythonw nemá chybový výstup; chyba před otevřením logu musí skončit v souboru.
        projekt = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        kopie = os.path.join(os.path.dirname(self.koren), "stahovani.pyw")     # spouštěč v dočasné složce
        with open(os.path.join(projekt, "stahovani.pyw"), encoding="utf-8") as zdroj, \
                open(kopie, "w", encoding="utf-8") as cil:
            cil.write(zdroj.read())

        def chyba_pri_spusteni(*argumenty, **volby):
            sys.stderr.write("ModuleNotFoundError: No module named 'backend'\n")

        puvodni = sys.stderr
        try:
            sys.stderr = None
            with mock.patch("os.chdir"), mock.patch("runpy.run_module", side_effect=chyba_pri_spusteni):
                runpy.run_path(kopie)
            vystup = sys.stderr
        finally:
            sys.stderr = puvodni
        if vystup.soubor is not None:
            vystup.soubor.close()
        with open(os.path.join(self.koren, "logs", "spoustec-chyby.log"), encoding="utf-8") as soubor:
            obsah = soubor.read()
        self.assertTrue(obsah.startswith("--- "))                        # nahoře čas
        self.assertIn("No module named 'backend'", obsah)

    def test_spoustec_pro_planovac(self):
        # Spouštěč se má sám přesunout do složky projektu, ať ho spustí odkudkoli.
        projekt = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        prostredi = dict(os.environ, PYTHONIOENCODING="utf-8")    # výpis v UTF-8 i na Windows
        vysledek = subprocess.run([sys.executable, os.path.join(projekt, "stahovani.pyw"), "--help"],
                                  cwd=tempfile.gettempdir(), capture_output=True, text=True, encoding="utf-8",
                                  env=prostredi)
        self.assertEqual(vysledek.returncode, 0, vysledek.stderr)
        self.assertIn("Stáhne nová data ČHMÚ", vysledek.stdout)


if __name__ == "__main__":
    unittest.main()
