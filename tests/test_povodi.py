"""
test_povodi.py -- automatické testy určení povodí (backend/pipeline/povodi.py).

Spuštění ze složky projektu, spolu s ostatními testy:
    python -m unittest -v

Testy potřebují knihovnu geopandas (je v requirements.txt). Když chybí, unittest
je přeskočí (ve výpisu „skipped“) a ostatní testy běží dál.

Místo skutečné vrstvy rozvodnic si testy vyrobí malou: obdélníky kolem stanic
ze vzorku katalogu, s čísly povodí II. řádu 2-01, 2-03, 2-04 (Odra) a 1-10
(Labe, Berounka). Vrstvu uloží v souřadnicích EPSG:3035 (metry), aby se
vyzkoušel i převod souřadnic stanic, které jsou ve stupních.
"""

import importlib.util
import io
import os
import tempfile
import unittest
import warnings
from contextlib import redirect_stdout
from unittest import mock

from backend import db
from backend.pipeline import load, povodi
from backend.pipeline.parse import rozeber_metadata
from tests.test_parse import vzorek_katalog

BOHUMIN = "0-203-1-294000"
SANCE = "0-203-1-277000"
STRAZ = "0-203-1-317000"
SUMPERK = "0-203-1-351000"
HRACHOLUSKY = "0-203-1-176100"

# (chp_2, název, a_km2, obdélník: délka od–do, šířka od–do)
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
                                    stanice(SUMPERK, 49.9630025, 16.9961709),       # povodí Moravy
                                    stanice(HRACHOLUSKY, 49.7890843, 13.1764887),   # v polygonu 1-10, to není Odra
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
        # Bohumín s prohozenými souřadnicemi je u Somálska: výsledek je prázdný, ne chyba
        self.assertEqual(povodi.v_povodi([stanice(BOHUMIN, 18.3281217, 49.9211635)], self.vrstva), {})

    def test_varovani_knihovny_jde_do_logu(self):
        # pod pythonw by varování skončilo v souboru chyb spouštěče, proto do logu stahování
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
            # Hracholusky jsou ve vymezení schválně omylem: kontrola je má ukázat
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


class TestPopis(unittest.TestCase):

    def test_popis_stanice(self):
        self.assertEqual(povodi.popis({"station_id": BOHUMIN, "name": "Bohumín", "stream": "Odra"}),
                         f"{BOHUMIN} Bohumín (Odra)")
        self.assertEqual(povodi.popis({"station_id": "0-203-1-351000", "name": "Šumperk náhon", "stream": None}),
                         "0-203-1-351000 Šumperk náhon")


if __name__ == "__main__":
    unittest.main()
