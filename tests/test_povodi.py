"""Testy prostorového určení povodí (backend/pipeline/povodi.py).

Používají malou syntetickou vrstvu rozvodnic v EPSG:3035 (aby se ověřil i převod CRS).
Bez nainstalovaného geopandas se testy přeskočí.
"""

import importlib.util
import io
import os
import sqlite3
import tempfile
import unittest
import warnings
from contextlib import redirect_stdout
from unittest import mock

from backend import db
from backend.pipeline import load, povodi
from backend.pipeline.parse import rozeber_imgw, rozeber_metadata
from tests.test_imgw import obal_imgw
from tests.test_parse import vzorek_ciselnik, vzorek_katalog

BOHUMIN = "0-203-1-294000"
SANCE = "0-203-1-277000"
STRAZ = "0-203-1-317000"
SUMPERK = "0-203-1-351000"
HRACHOLUSKY = "0-203-1-176100"

# (chp_2, název, a_km2, obdélník: lon od-do, lat od-do)
POLYGONY = [
    ("2-01", "Odra po Opavu", 1619.62072754, (17.4, 17.9, 49.6, 50.0)),
    ("2-03", "Ostravice a Odra od Ostravice po Olši a Olše", 2087.2011718800004, (18.1, 18.6, 49.4, 50.0)),
    ("2-04", "Lužická Nisa", None, (14.9, 15.3, 50.7, 51.0)),
    ("1-10", "Berounka", 8855.0, (13.0, 13.4, 49.6, 50.0)),
]


def stanice(objid, lat, lon):
    return {"station_id": objid, "lat": lat, "lon": lon}


@unittest.skipUnless(importlib.util.find_spec("geopandas"), "chybí knihovna geopandas")
class TestPovodi(unittest.TestCase):

    def setUp(self):
        import geopandas as gpd
        from shapely.geometry import box

        slozka = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(slozka.cleanup)
        self.slozka = slozka.name
        self.vrstva = os.path.join(self.slozka, "rozvodnice.geojson")
        vrstva = gpd.GeoDataFrame(
            {"OBJECTID": list(range(15, 15 + len(POLYGONY))), "chp_2": [p[0] for p in POLYGONY],
             "naz_pov": [p[1] for p in POLYGONY], "a_km2": [p[2] for p in POLYGONY]},
            geometry=[box(p[3][0], p[3][2], p[3][1], p[3][3]) for p in POLYGONY], crs="EPSG:4326")
        vrstva.to_crs("EPSG:3035").to_file(self.vrstva, driver="GeoJSON")

    def test_stanice_uvnitr_a_mimo(self):
        vysledek = povodi.v_povodi([stanice(BOHUMIN, 49.9211635, 18.3281217),
                                    stanice(SUMPERK, 49.9630025, 16.9961709),  # Morava
                                    stanice(HRACHOLUSKY, 49.7890843, 13.1764887),  # 1-10, ne Odra
                                    stanice("bez souřadnic", None, None)], self.vrstva)
        self.assertEqual(list(vysledek), [BOHUMIN])
        self.assertEqual(vysledek[BOHUMIN], {"index_right": 1, "OBJECTID": 16, "chp_2": "2-03",
                                             "naz_pov": "Ostravice a Odra od Ostravice po Olši a Olše",
                                             "a_km2": 2087.2011718800004})

    def test_hodnoty_jsou_obycejne_typy_pythonu(self):
        udaje = povodi.v_povodi([stanice(STRAZ, 50.7915933, 15.050222)], self.vrstva)[STRAZ]
        self.assertEqual({k: type(v) for k, v in udaje.items()},
                         {"index_right": int, "OBJECTID": int, "chp_2": str, "naz_pov": str, "a_km2": type(None)})

    def test_prohozena_sirka_a_delka_nic_nenajde(self):
        self.assertEqual(povodi.v_povodi([stanice(BOHUMIN, 18.3281217, 49.9211635)], self.vrstva), {})

    def test_varovani_knihovny_jde_do_logu(self):
        # pod pythonw by warnings jinak padaly do stderr spouštěče
        import geopandas as gpd

        puvodni = gpd.read_file

        def cteni_s_varovanim(*argumenty, **volby):
            warnings.warn("vrstva má neobvyklou stavbu")
            return puvodni(*argumenty, **volby)

        with mock.patch.object(gpd, "read_file", side_effect=cteni_s_varovanim), \
                self.assertLogs(povodi.log, "WARNING") as zaznam:
            vysledek = povodi.v_povodi([stanice(BOHUMIN, 49.9211635, 18.3281217)], self.vrstva)
        self.assertEqual(list(vysledek), [BOHUMIN])
        self.assertIn("vrstva má neobvyklou stavbu", zaznam.output[0])

    def test_vrstva_bez_cisla_povodi(self):
        import geopandas as gpd
        from shapely.geometry import box

        jina = os.path.join(self.slozka, "jina.geojson")
        gpd.GeoDataFrame({"nazev": ["Odra"]}, geometry=[box(18, 49, 19, 50)], crs="EPSG:4326").to_file(jina)
        with self.assertRaises(ValueError) as zachycena:
            povodi.v_povodi([stanice(BOHUMIN, 49.9211635, 18.3281217)], jina)
        self.assertIn("nemá sloupec chp_2", str(zachycena.exception))

    def test_rucni_kontrola(self):
        databaze = os.path.join(self.slozka, "hydro.sqlite")
        spojeni = db.pripoj(databaze)
        try:
            load.zapis_katalogu(spojeni, rozeber_metadata(vzorek_katalog()))
            # Hracholusky schválně ve špatném povodí, kontrola je má nahlásit
            load.zapis_vymezeni(spojeni, [{"station_id": BOHUMIN, "chp_2": "2-03"},
                                          {"station_id": HRACHOLUSKY, "chp_2": "2-02"}])
        finally:
            spojeni.close()
        vystup = io.StringIO()
        with redirect_stdout(vystup):
            kod = povodi.main(databaze, self.vrstva)
        text = vystup.getvalue()
        self.assertEqual(kod, 0)
        self.assertIn("Stanice nejnovějšího katalogu mimo vymezení: 3, z nich v povodí Odry: 2", text)
        self.assertIn(f"  {SANCE} Šance pod nádrží (Ostravice): 2-03 Ostravice a Odra od Ostravice po Olši a Olše", text)
        self.assertIn(f"  {STRAZ} Stráž nad Nisou (Černá Nisa): 2-04 Lužická Nisa", text)
        self.assertIn("Stanice ve vymezení: 2, podle souřadnic jinde než ve svém povodí: 1", text)
        self.assertIn(f"  {HRACHOLUSKY} VD Hracholusky (Mže): ve vymezení 2-02, podle souřadnic mimo povodí Odry", text)

    def test_rucni_kontrola_bez_databaze(self):
        vystup = io.StringIO()
        with redirect_stdout(vystup):
            kod = povodi.main(os.path.join(self.slozka, "neni.sqlite"), self.vrstva)
        self.assertEqual(kod, 1)
        self.assertIn("neexistuje", vystup.getvalue())


class TestStaniceMimoVymezeni(unittest.TestCase):
    # jen dotaz do databáze, geopandas není potřeba

    def setUp(self):
        self.spojeni = db.pripoj(":memory:")
        self.addCleanup(self.spojeni.close)
        load.zapis_ciselniku(self.spojeni, rozeber_metadata(vzorek_ciselnik()))
        load.zapis_katalogu(self.spojeni, rozeber_metadata(vzorek_katalog()))
        load.zapis_vymezeni(self.spojeni, [{"station_id": BOHUMIN, "chp_2": "2-03"}])

    def test_polske_stanice_nezakryji_ceske(self):
        # stanice IMGW nemají povodí a čas stažení mají pozdější než katalog
        load.zapis(self.spojeni, rozeber_imgw(obal_imgw()))
        self.assertEqual([s["station_id"] for s in povodi.stanice_mimo_vymezeni(self.spojeni)],
                         [HRACHOLUSKY, SANCE, STRAZ, SUMPERK])
        self.assertEqual([s["station_id"] for s in povodi._radky(self.spojeni, povodi.SQL_VE_VYMEZENI)], [BOHUMIN])

    def test_rucni_kontrola_stare_databaze(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as slozka:
            databaze = os.path.join(slozka, "hydro.sqlite")
            db.pripoj(databaze).close()
            stara = sqlite3.connect(databaze)
            stara.execute("PRAGMA user_version = 3")
            stara.close()
            vrstva = os.path.join(slozka, "rozvodnice.geojson")
            with open(vrstva, "w", encoding="utf-8") as soubor:
                soubor.write('{"type": "FeatureCollection", "features": []}')
            vystup = io.StringIO()
            with redirect_stdout(vystup):
                kod = povodi.main(databaze, vrstva)
        self.assertEqual(kod, 1)
        self.assertIn(f"má stavbu verze 3, program čeká {db.VERZE_STAVBY}. Převeďte ji příkazem python -m backend.db",
                      vystup.getvalue())


class TestPopis(unittest.TestCase):

    def test_popis_stanice(self):
        self.assertEqual(povodi.popis({"station_id": BOHUMIN, "name": "Bohumín", "stream": "Odra"}),
                         f"{BOHUMIN} Bohumín (Odra)")
        self.assertEqual(povodi.popis({"station_id": "0-203-1-351000", "name": "Šumperk náhon", "stream": None}),
                         "0-203-1-351000 Šumperk náhon")


if __name__ == "__main__":
    unittest.main()
