"""
test_fetch.py -- automatické testy stahování (backend/pipeline/fetch.py).

Spuštění ze složky projektu, spolu s ostatními testy:
    python -m unittest -v

Testy se neptají skutečného serveru ČHMÚ, ale napodobeného serveru
z tests/server_chmu.py, který běží na tomto počítači. Díky tomu nepotřebují
internet a jde v nich vyvolat i poruchy, které na skutečném serveru
nastanou jen zřídka (chyba serveru, přerušené spojení, vadný obsah).
Soubory ukládají do dočasné složky, která se po testu sama smaže.
"""

import email.utils
import json
import os
import tempfile
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from unittest import mock

from backend.pipeline import fetch
from tests.server_chmu import ServerCHMU, VYCHOZI_CAS
from tests.test_parse import vzorek_now

CESTA = "now/data/0-203-1-294000.json"


class TestSeServerem(unittest.TestCase):
    """
    Společný základ: jeden napodobený server pro celou třídu testů, před
    každým testem prázdný, a dočasná složka pro stažené soubory. Pauzy
    a čekání mezi pokusy jsou vypnuté, aby testy běžely rychle.
    """

    @classmethod
    def setUpClass(cls):
        cls.server = ServerCHMU()
        cls.server.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def setUp(self):
        self.server.soubory.clear()
        self.server.poruchy.clear()
        self.server.dotazy.clear()
        self.server.zabalit = False
        self.server.ignorovat_zmenu = False
        nastaveni = {"ADRESA": self.server.adresa, "PAUZA": 0, "CEKANI_MEZI_POKUSY": (0, 0), "CASOVY_LIMIT": 5}
        for jmeno, hodnota in nastaveni.items():
            zaplata = mock.patch.object(fetch, jmeno, hodnota)   # dočasně změní nastavení modulu
            zaplata.start()
            self.addCleanup(zaplata.stop)
        # Spojení na napodobený server nesmí jít přes proxy, i kdyby ji měl počítač
        # nastavenou (na Windows ji urllib bere i z nastavení systému).
        urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))
        self.addCleanup(urllib.request.install_opener, None)
        # ignore_cleanup_errors: na Windows může soubor chvíli držet antivirus
        slozka = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(slozka.cleanup)
        self.slozka = slozka.name
        self.cil = os.path.join(self.slozka, "now", "0-203-1-294000.json")

    def obsah_na_disku(self, cesta=None):
        with open(cesta or self.cil, encoding="utf-8") as soubor:
            return json.load(soubor)


# ---------------------------------------------------------------------------
# 1. Běžné stažení
# ---------------------------------------------------------------------------

class TestStazeni(TestSeServerem):

    def test_novy_soubor(self):
        self.server.pridej(CESTA, vzorek_now())
        stav = fetch.stahni(fetch.adresa(CESTA), self.cil)
        self.assertEqual(stav, fetch.NOVY)
        self.assertEqual(self.obsah_na_disku(), vzorek_now())
        # soubor na disku má čas změny ze serveru (hlavička Last-Modified)
        self.assertEqual(os.path.getmtime(self.cil), VYCHOZI_CAS.timestamp())

    def test_podruhe_se_server_jen_zepta(self):
        self.server.pridej(CESTA, vzorek_now())
        fetch.stahni(fetch.adresa(CESTA), self.cil)
        stav = fetch.stahni(fetch.adresa(CESTA), self.cil)
        self.assertEqual(stav, fetch.BEZE_ZMENY)
        # druhý dotaz nesl čas souboru na disku a server odpověděl 304
        self.assertEqual(self.server.dotazy[1][1].get("If-Modified-Since"),
                         email.utils.format_datetime(VYCHOZI_CAS, usegmt=True))

    def test_server_bez_304_a_stejny_obsah(self):
        self.server.pridej(CESTA, vzorek_now())
        self.server.ignorovat_zmenu = True               # server posílá celý soubor pokaždé
        fetch.stahni(fetch.adresa(CESTA), self.cil)
        zpracovano = []
        stav = fetch.stahni(fetch.adresa(CESTA), self.cil, zpracuj=zpracovano.append)
        self.assertEqual(stav, fetch.BEZE_ZMENY)
        self.assertEqual(zpracovano, [])                 # stejný obsah se znovu nezpracovává

    def test_zmeneny_soubor(self):
        self.server.pridej(CESTA, vzorek_now())
        fetch.stahni(fetch.adresa(CESTA), self.cil)
        novy = vzorek_now()
        novy["objList"][0]["tsList"][0]["tsData"][0]["value"] = 999
        self.server.pridej(CESTA, novy, cas=datetime(2026, 10, 10, 1, 20, tzinfo=timezone.utc))
        stav = fetch.stahni(fetch.adresa(CESTA), self.cil)
        self.assertEqual(stav, fetch.ZMENENY)
        self.assertEqual(self.obsah_na_disku(), novy)

    def test_soubor_na_serveru_neni(self):
        stav = fetch.stahni(fetch.adresa(CESTA), self.cil)
        self.assertEqual(stav, fetch.CHYBI)
        self.assertFalse(os.path.exists(self.cil))
        self.assertFalse(os.path.exists(os.path.dirname(self.cil)))   # nevznikla ani prázdná složka

    def test_zabaleny_obsah_se_rozbali(self):
        self.server.pridej(CESTA, vzorek_now())
        self.server.zabalit = True
        self.assertEqual(fetch.stahni(fetch.adresa(CESTA), self.cil), fetch.NOVY)
        self.assertEqual(self.obsah_na_disku(), vzorek_now())
        self.assertIn("gzip", self.server.dotazy[0][1].get("Accept-Encoding", ""))

    def test_identifikace_programu(self):
        self.server.pridej(CESTA, vzorek_now())
        fetch.stahni(fetch.adresa(CESTA), self.cil)
        self.assertEqual(self.server.dotazy[0][1].get("User-Agent"), fetch.IDENTIFIKACE)

    def test_cas_z_vypisu_kdyz_chybi_hlavicka(self):
        self.server.pridej(CESTA, vzorek_now())
        cas = datetime(2025, 7, 1, 12, 7, tzinfo=timezone.utc)
        with mock.patch.object(fetch, "_cas_z_hlavicky", return_value=None):   # server bez Last-Modified
            fetch.stahni(fetch.adresa(CESTA), self.cil, cas_na_serveru=cas)
        self.assertEqual(os.path.getmtime(self.cil), cas.timestamp())


# ---------------------------------------------------------------------------
# 2. Zpracování před uložením
# ---------------------------------------------------------------------------

class TestZpracovani(TestSeServerem):

    def test_zpracuje_se_pred_ulozenim(self):
        self.server.pridej(CESTA, vzorek_now())
        videno = []

        def zpracuj(docasny):
            videno.append((docasny, os.path.exists(self.cil)))
            with open(docasny, encoding="utf-8") as soubor:
                videno.append(json.load(soubor))

        fetch.stahni(fetch.adresa(CESTA), self.cil, zpracuj=zpracuj)
        self.assertEqual(videno[0], (self.cil + ".part", False))   # v tu chvíli pravý soubor ještě není
        self.assertEqual(videno[1], vzorek_now())
        self.assertTrue(os.path.exists(self.cil))

    def test_kdyz_zpracovani_selze_soubor_se_neulozi(self):
        self.server.pridej(CESTA, vzorek_now())

        def zpracuj(docasny):
            raise ValueError("zápis do databáze se nepovedl")

        with self.assertRaises(ValueError):
            fetch.stahni(fetch.adresa(CESTA), self.cil, zpracuj=zpracuj)
        self.assertEqual(os.listdir(os.path.dirname(self.cil)), [])   # ani pravý, ani dočasný soubor

    def test_kdyz_zpracovani_selze_stary_soubor_zustane(self):
        self.server.pridej(CESTA, vzorek_now())
        fetch.stahni(fetch.adresa(CESTA), self.cil)
        novy = vzorek_now()
        novy["objList"][0]["tsList"][0]["tsData"][0]["value"] = 999
        self.server.pridej(CESTA, novy, cas=datetime(2026, 10, 10, 1, 20, tzinfo=timezone.utc))

        def zpracuj(docasny):
            raise ValueError("zápis do databáze se nepovedl")

        with self.assertRaises(ValueError):
            fetch.stahni(fetch.adresa(CESTA), self.cil, zpracuj=zpracuj)
        self.assertEqual(self.obsah_na_disku(), vzorek_now())       # pořád starý obsah
        self.assertEqual(os.path.getmtime(self.cil), VYCHOZI_CAS.timestamp())   # i starý čas: příště se stáhne znovu


# ---------------------------------------------------------------------------
# 3. Poruchy
# ---------------------------------------------------------------------------

class TestPoruchy(TestSeServerem):

    def test_chyba_serveru_a_pak_uspech(self):
        self.server.pridej(CESTA, vzorek_now())
        self.server.porucha(CESTA, "500")
        with self.assertLogs(fetch.log, "WARNING") as zaznam:     # pokus, který se nepovedl, je v logu
            self.assertEqual(fetch.stahni(fetch.adresa(CESTA), self.cil), fetch.NOVY)
        self.assertEqual(self.server.pocet_dotazu(CESTA), 2)
        self.assertIn("pokus 1 se nepovedl (server odpověděl 500", zaznam.output[0])

    def test_prerusene_spojeni_a_pak_uspech(self):
        self.server.pridej(CESTA, vzorek_now())
        self.server.porucha(CESTA, "spadni")
        with self.assertLogs(fetch.log, "WARNING"):
            self.assertEqual(fetch.stahni(fetch.adresa(CESTA), self.cil), fetch.NOVY)

    def test_zkracena_odpoved_a_pak_uspech(self):
        self.server.pridej(CESTA, vzorek_now())
        self.server.porucha(CESTA, "zkrat")
        with self.assertLogs(fetch.log, "WARNING"):
            self.assertEqual(fetch.stahni(fetch.adresa(CESTA), self.cil), fetch.NOVY)
        self.assertEqual(self.obsah_na_disku(), vzorek_now())

    def test_rozbity_gzip_a_pak_uspech(self):
        self.server.pridej(CESTA, vzorek_now())
        self.server.porucha(CESTA, "rozbity_gzip")
        with self.assertLogs(fetch.log, "WARNING"):
            self.assertEqual(fetch.stahni(fetch.adresa(CESTA), self.cil), fetch.NOVY)

    def test_trvala_chyba_serveru(self):
        self.server.pridej(CESTA, vzorek_now())
        self.server.porucha(CESTA, "500", "500", "500")
        with self.assertRaises(fetch.ChybaStahovani) as chyba, self.assertLogs(fetch.log, "WARNING") as zaznam:
            fetch.stahni(fetch.adresa(CESTA), self.cil)
        self.assertEqual(len(zaznam.output), fetch.POKUSY - 1)        # po posledním pokusu už se nečeká
        self.assertTrue(chyba.exception.sit)                       # porucha spojení/serveru
        self.assertIn("ani na 3. pokus", str(chyba.exception))
        self.assertEqual(self.server.pocet_dotazu(CESTA), fetch.POKUSY)
        self.assertFalse(os.path.exists(self.cil))

    def test_pristup_odepren_se_neopakuje(self):
        self.server.pridej(CESTA, vzorek_now())
        self.server.porucha(CESTA, "403")
        with self.assertRaises(fetch.ChybaStahovani) as chyba:
            fetch.stahni(fetch.adresa(CESTA), self.cil)
        self.assertFalse(chyba.exception.sit)
        self.assertIn("403", str(chyba.exception))
        self.assertEqual(self.server.pocet_dotazu(CESTA), 1)

    def test_obsah_neni_json(self):
        self.server.pridej(CESTA, vzorek_now())
        self.server.porucha(CESTA, "nejson")
        with self.assertRaises(fetch.ChybaStahovani) as chyba:
            fetch.stahni(fetch.adresa(CESTA), self.cil)
        self.assertIn("není platný JSON", str(chyba.exception))
        self.assertFalse(os.path.exists(os.path.dirname(self.cil)))

    def test_vyprseni_casu(self):
        self.server.pridej(CESTA, vzorek_now())
        self.server.porucha(CESTA, "pomalu", "pomalu")
        with mock.patch.object(fetch, "CASOVY_LIMIT", 0.3), mock.patch.object(fetch, "POKUSY", 2):
            with self.assertRaises(fetch.ChybaStahovani) as chyba, self.assertLogs(fetch.log, "WARNING"):
                fetch.stahni(fetch.adresa(CESTA), self.cil)
        self.assertTrue(chyba.exception.sit)

    def test_server_vubec_neodpovida(self):
        # Počítač serveru nepřijme spojení (na skutečném serveru by to byl výpadek).
        odmitnuto = urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))
        with mock.patch.object(fetch.urllib.request, "urlopen", side_effect=odmitnuto) as urlopen:
            with self.assertRaises(fetch.ChybaStahovani) as chyba, self.assertLogs(fetch.log, "WARNING"):
                fetch.stahni(fetch.adresa(CESTA), self.cil)
        self.assertTrue(chyba.exception.sit)
        self.assertIn("Connection refused", str(chyba.exception))
        self.assertEqual(urlopen.call_count, fetch.POKUSY)

    def test_cekani_podle_serveru(self):
        self.server.pridej(CESTA, vzorek_now())
        self.server.porucha(CESTA, "503")                          # server řekne Retry-After: 7
        with mock.patch.object(fetch.time, "sleep") as spanek, self.assertLogs(fetch.log, "WARNING") as zaznam:
            fetch.stahni(fetch.adresa(CESTA), self.cil)
        self.assertIn(mock.call(7), spanek.call_args_list)
        self.assertIn("další za 7 s", zaznam.output[0])

    def test_divna_hodnota_cekani(self):
        # Retry-After smí být jen celé číslo v sekundách; cokoli jiného se přeskočí.
        for hodnota, cekani in (("7", 7), ("500", 120), ("²", 0), ("Wed, 21 Oct 2026 07:28:00 GMT", 0), ("", 0)):
            self.assertEqual(fetch._pockat_podle_serveru({"Retry-After": hodnota}), cekani, hodnota)
        self.assertEqual(fetch._pockat_podle_serveru(None), 0)

    def test_nahrazeni_souboru_drzeneho_jinym_programem(self):
        # Na Windows os.replace chvíli selhává, když soubor drží třeba antivirus.
        self.server.pridej(CESTA, vzorek_now())
        skutecne = os.replace
        pokusy = []

        def drzeny(zdroj, cil):
            pokusy.append(cil)
            if len(pokusy) < 3:
                raise PermissionError(13, "Přístup byl odepřen")
            skutecne(zdroj, cil)

        with mock.patch.object(fetch.os, "replace", side_effect=drzeny), mock.patch.object(fetch.time, "sleep"):
            self.assertEqual(fetch.stahni(fetch.adresa(CESTA), self.cil), fetch.NOVY)
        self.assertEqual(len(pokusy), 3)
        self.assertEqual(self.obsah_na_disku(), vzorek_now())

    def test_kdyz_soubor_nejde_nahradit_docasny_zmizi(self):
        self.server.pridej(CESTA, vzorek_now())
        with mock.patch.object(fetch.os, "replace", side_effect=PermissionError(13, "Přístup byl odepřen")), \
                mock.patch.object(fetch.time, "sleep"):
            with self.assertRaises(PermissionError):
                fetch.stahni(fetch.adresa(CESTA), self.cil)
        self.assertEqual(os.listdir(os.path.dirname(self.cil)), [])

    def test_pauza_mezi_dotazy(self):
        with mock.patch.object(fetch, "PAUZA", 0.2), mock.patch.object(fetch.time, "sleep") as spanek:
            fetch._posledni_dotaz = fetch.time.monotonic()        # dotaz právě proběhl
            fetch._pockej()
        self.assertEqual(spanek.call_count, 1)
        self.assertGreater(spanek.call_args[0][0], 0.1)            # čekal skoro celou pauzu


# ---------------------------------------------------------------------------
# 4. Výpis složky a jména souborů
# ---------------------------------------------------------------------------

class TestVypisSlozky(TestSeServerem):

    def test_vypis_jako_na_serveru(self):
        self.server.pridej("historical/metadata/meta1.json", {"a": 1},
                           cas=datetime(2026, 2, 6, 11, 8, 39, tzinfo=timezone.utc))
        self.server.pridej("historical/metadata/meta2.json", {"a": 1},
                           cas=datetime(2025, 2, 13, 8, 11, 2, tzinfo=timezone.utc))
        self.server.pridej("historical/metadata/podslozka/x.json", {"a": 1})
        polozky = fetch.vypis_slozky(fetch.adresa("historical", "metadata", ""))
        self.assertEqual(polozky, {
            "meta1.json": datetime(2026, 2, 6, 11, 8, tzinfo=timezone.utc),    # na minuty
            "meta2.json": datetime(2025, 2, 13, 8, 11, tzinfo=timezone.utc),
        })                                                     # bez "../" a bez podsložky

    def test_vypis_v_jinem_tvaru(self):
        # Kdyby server začal výpis psát jinak, jména zůstanou, jen bez času.
        stranka = ('<table><tr><td><a href="meta1.json">meta1.json</a></td><td>2026-02-06 11:08</td></tr>'
                   '<tr><td><a href="nova%20data.json">nova data.json</a></td></tr></table>')
        with mock.patch.object(fetch, "_dotaz", return_value=(200, stranka.encode(), None)):
            polozky = fetch.vypis_slozky("http://kdekoli/")
        self.assertEqual(polozky, {"meta1.json": None, "nova data.json": None})

    def test_slozka_neexistuje(self):
        with self.assertRaises(fetch.ChybaStahovani) as chyba:
            fetch.vypis_slozky(fetch.adresa("neni", ""))
        self.assertIn("404", str(chyba.exception))

    def test_cas_ve_vypisu(self):
        self.assertEqual(fetch._cas_ve_vypisu("   21-May-2026 11:19    32533"),
                         datetime(2026, 5, 21, 11, 19, tzinfo=timezone.utc))
        self.assertIsNone(fetch._cas_ve_vypisu("   31-Feb-2026 11:19"))     # neexistující den
        self.assertIsNone(fetch._cas_ve_vypisu("   21-Mai-2026 11:19"))     # neznámý měsíc
        self.assertIsNone(fetch._cas_ve_vypisu("   -"))

    def test_nejnovejsi_metadata(self):
        polozky = {"meta1-20241021.json": None, "meta1-20261010.json": None, "meta1-20261009.json": None,
                   "meta2-20261009.json": None, "meta3.json": None, "meta1-2026101.json": None}
        self.assertEqual(fetch.nejnovejsi_metadata(polozky),
                         {"meta1": "meta1-20261010.json", "meta2": "meta2-20261009.json"})

    def test_soubory_stanic(self):
        cas = datetime(2025, 7, 1, 12, 7, tzinfo=timezone.utc)
        polozky = {
            "H_0-203-1-294000_DQ_2025.json": cas,
            "H_0-203-1-294000_DQ_1920.json": cas,
            "H_0-203-1-001000_DQ_1919.json": cas,           # cizí stanice
            "H_0-203-1-CB110100_DQ_2020.json": cas,         # písmena v čísle stanice
            "H_SCHEMA_DQ.json": cas,                        # popis sady, ne data
        }
        self.assertEqual(fetch.soubory_stanic(polozky, {"0-203-1-294000", "0-203-1-CB110100"}), [
            ("H_0-203-1-294000_DQ_1920.json", "0-203-1-294000", 1920, cas),
            ("H_0-203-1-294000_DQ_2025.json", "0-203-1-294000", 2025, cas),
            ("H_0-203-1-CB110100_DQ_2020.json", "0-203-1-CB110100", 2020, cas),
        ])

    def test_adresa(self):
        with mock.patch.object(fetch, "ADRESA", "https://opendata.chmi.cz/hydrology/"):
            self.assertEqual(fetch.adresa("now", "data", "0-203-1-294000.json"),
                             "https://opendata.chmi.cz/hydrology/now/data/0-203-1-294000.json")
            self.assertEqual(fetch.adresa("recent", "metadata", ""),
                             "https://opendata.chmi.cz/hydrology/recent/metadata/")


if __name__ == "__main__":
    unittest.main()
