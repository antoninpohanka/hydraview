"""Testy stahování (backend/pipeline/fetch.py) proti lokálnímu mock serveru ServerCHMU."""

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
    """Sdílený lokální server pro třídu testů, pauzy a čekání mezi pokusy jsou vypnuté."""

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
            zaplata = mock.patch.object(fetch, jmeno, hodnota)
            zaplata.start()
            self.addCleanup(zaplata.stop)
        # Na Windows bere urllib systémovou proxy, pro lokální server ji vypneme.
        urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))
        self.addCleanup(urllib.request.install_opener, None)
        # na Windows může soubor chvíli držet antivirus
        slozka = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(slozka.cleanup)
        self.slozka = slozka.name
        self.cil = os.path.join(self.slozka, "now", "0-203-1-294000.json")

    def obsah_na_disku(self, cesta=None):
        with open(cesta or self.cil, encoding="utf-8") as soubor:
            return json.load(soubor)


# Běžné stažení

class TestStazeni(TestSeServerem):

    def test_novy_soubor(self):
        self.server.pridej(CESTA, vzorek_now())
        stav = fetch.stahni(fetch.adresa(CESTA), self.cil)
        self.assertEqual(stav, fetch.NOVY)
        self.assertEqual(self.obsah_na_disku(), vzorek_now())
        self.assertEqual(os.path.getmtime(self.cil), VYCHOZI_CAS.timestamp())

    def test_podruhe_se_server_jen_zepta(self):
        self.server.pridej(CESTA, vzorek_now())
        fetch.stahni(fetch.adresa(CESTA), self.cil)
        stav = fetch.stahni(fetch.adresa(CESTA), self.cil)
        self.assertEqual(stav, fetch.BEZE_ZMENY)
        self.assertEqual(self.server.dotazy[1][1].get("If-Modified-Since"),
                         email.utils.format_datetime(VYCHOZI_CAS, usegmt=True))

    def test_server_bez_304_a_stejny_obsah(self):
        self.server.pridej(CESTA, vzorek_now())
        self.server.ignorovat_zmenu = True
        fetch.stahni(fetch.adresa(CESTA), self.cil)
        zpracovano = []
        stav = fetch.stahni(fetch.adresa(CESTA), self.cil, zpracuj=zpracovano.append)
        self.assertEqual(stav, fetch.BEZE_ZMENY)
        self.assertEqual(zpracovano, [])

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
        self.assertFalse(os.path.exists(os.path.dirname(self.cil)))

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
        with mock.patch.object(fetch, "_cas_z_hlavicky", return_value=None):
            fetch.stahni(fetch.adresa(CESTA), self.cil, cas_na_serveru=cas)
        self.assertEqual(os.path.getmtime(self.cil), cas.timestamp())


# Zpracování před uložením

class TestZpracovani(TestSeServerem):

    def test_zpracuje_se_pred_ulozenim(self):
        self.server.pridej(CESTA, vzorek_now())
        videno = []

        def zpracuj(docasny):
            videno.append((docasny, os.path.exists(self.cil)))
            with open(docasny, encoding="utf-8") as soubor:
                videno.append(json.load(soubor))

        fetch.stahni(fetch.adresa(CESTA), self.cil, zpracuj=zpracuj)
        self.assertEqual(videno[0], (self.cil + ".part", False))
        self.assertEqual(videno[1], vzorek_now())
        self.assertTrue(os.path.exists(self.cil))

    def test_kdyz_zpracovani_selze_soubor_se_neulozi(self):
        self.server.pridej(CESTA, vzorek_now())

        def zpracuj(docasny):
            raise ValueError("zápis do databáze se nepovedl")

        with self.assertRaises(ValueError):
            fetch.stahni(fetch.adresa(CESTA), self.cil, zpracuj=zpracuj)
        self.assertEqual(os.listdir(os.path.dirname(self.cil)), [])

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
        self.assertEqual(self.obsah_na_disku(), vzorek_now())
        self.assertEqual(os.path.getmtime(self.cil), VYCHOZI_CAS.timestamp())


# Poruchy

class TestPoruchy(TestSeServerem):

    def test_chyba_serveru_a_pak_uspech(self):
        self.server.pridej(CESTA, vzorek_now())
        self.server.porucha(CESTA, "500")
        with self.assertLogs(fetch.log, "WARNING") as zaznam:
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
        self.assertEqual(len(zaznam.output), fetch.POKUSY - 1)
        self.assertTrue(chyba.exception.sit)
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
        odmitnuto = urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))
        with mock.patch.object(fetch.urllib.request, "urlopen", side_effect=odmitnuto) as urlopen:
            with self.assertRaises(fetch.ChybaStahovani) as chyba, self.assertLogs(fetch.log, "WARNING"):
                fetch.stahni(fetch.adresa(CESTA), self.cil)
        self.assertTrue(chyba.exception.sit)
        self.assertIn("Connection refused", str(chyba.exception))
        self.assertEqual(urlopen.call_count, fetch.POKUSY)

    def test_cekani_podle_serveru(self):
        self.server.pridej(CESTA, vzorek_now())
        self.server.porucha(CESTA, "503")  # mock vrací Retry-After: 7
        with mock.patch.object(fetch.time, "sleep") as spanek, self.assertLogs(fetch.log, "WARNING") as zaznam:
            fetch.stahni(fetch.adresa(CESTA), self.cil)
        self.assertIn(mock.call(7), spanek.call_args_list)
        self.assertIn("další za 7 s", zaznam.output[0])

    def test_divna_hodnota_cekani(self):
        # Retry-After bereme jen jako celé číslo v sekundách (max 120)
        for hodnota, cekani in (("7", 7), ("500", 120), ("²", 0), ("Wed, 21 Oct 2026 07:28:00 GMT", 0), ("", 0)):
            self.assertEqual(fetch._pockat_podle_serveru({"Retry-After": hodnota}), cekani, hodnota)
        self.assertEqual(fetch._pockat_podle_serveru(None), 0)

    def test_nahrazeni_souboru_drzeneho_jinym_programem(self):
        # na Windows může os.replace chvíli házet PermissionError (např. antivirus)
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
            fetch._posledni_dotaz = fetch.time.monotonic()
            fetch._pockej()
        self.assertEqual(spanek.call_count, 1)
        self.assertGreater(spanek.call_args[0][0], 0.1)


# Výpis složky a jména souborů

class TestJsonZAdresy(TestSeServerem):

    def test_json_z_adresy(self):
        self.server.pridej("api/149180020", [{"id_stacji": "149180020"}])
        self.assertEqual(fetch.json_z_adresy(fetch.adresa("api/149180020")), [{"id_stacji": "149180020"}])

    def test_adresa_neexistuje(self):
        with self.assertRaises(fetch.ChybaStahovani) as zachycena:
            fetch.json_z_adresy(fetch.adresa("api/150189994"))
        self.assertIn("server odpověděl 404 (adresa neexistuje)", str(zachycena.exception))
        self.assertFalse(zachycena.exception.sit)

    def test_obsah_neni_json(self):
        self.server.pridej("api/149180020", [])
        self.server.porucha("api/149180020", "nejson")
        with self.assertRaises(fetch.ChybaStahovani) as zachycena:
            fetch.json_z_adresy(fetch.adresa("api/149180020"))
        self.assertIn("není platný JSON", str(zachycena.exception))
        self.assertFalse(zachycena.exception.sit)

    def test_vypadek_je_chyba_site(self):
        self.server.pridej("api/149180020", [])
        self.server.porucha("api/149180020", "500", "500", "500")
        with self.assertRaises(fetch.ChybaStahovani) as zachycena, self.assertLogs(fetch.log, "WARNING"):
            fetch.json_z_adresy(fetch.adresa("api/149180020"))
        self.assertTrue(zachycena.exception.sit)


class TestZapisNaraz(unittest.TestCase):

    def setUp(self):
        slozka = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(slozka.cleanup)
        self.cesta = os.path.join(slozka.name, "soubor.json")

    def test_zapis_naraz(self):
        fetch.zapis_naraz(self.cesta, b'{"a": 1}')
        with open(self.cesta, "rb") as soubor:
            self.assertEqual(soubor.read(), b'{"a": 1}')
        self.assertEqual(os.listdir(os.path.dirname(self.cesta)), ["soubor.json"])

    def test_po_chybe_nezustane_part(self):
        with mock.patch.object(fetch, "nahrad_soubor", side_effect=PermissionError("soubor drží antivirus")):
            with self.assertRaises(PermissionError):
                fetch.zapis_naraz(self.cesta, b"{}")
        self.assertEqual(os.listdir(os.path.dirname(self.cesta)), [])


# Soubory ZIP (archiv IMGW)
# místo chybějícího měsíce telemetrie vrací IMGW stránku 404 s kódem 200

STRANKA_404 = (b'<!DOCTYPE HTML PUBLIC "-//IETF//DTD HTML 2.0//EN">\n<html><head>\n<title>404 Not Found</title>\n'
               b'</head><body>\n<h1>Not Found</h1>\n<p>The requested URL /Arch/Telemetria/Hydro/2026/'
               b'Hydro_2026-12.zip was not found on this server.</p>\n</body></html>\n')


class TestStazeniZip(TestSeServerem):

    def setUp(self):
        super().setUp()
        self.cil_zip = os.path.join(self.slozka, "Hydro_2026-11.zip")

    def test_zip_se_ulozi(self):
        obsah = b"PK\x05\x06" + bytes(18)   # prázdný ZIP
        self.server.pridej("Hydro_2026-11.zip", obsah)
        self.assertEqual(fetch.stahni(fetch.adresa("Hydro_2026-11.zip"), self.cil_zip), fetch.NOVY)
        with open(self.cil_zip, "rb") as soubor:
            self.assertEqual(soubor.read(), obsah)

    def test_stranka_404_misto_zipu(self):
        self.server.pridej("Hydro_2026-12.zip", STRANKA_404)
        zpracuj = mock.Mock()
        self.assertEqual(fetch.stahni(fetch.adresa("Hydro_2026-12.zip"), self.cil_zip, zpracuj=zpracuj), fetch.CHYBI)
        zpracuj.assert_not_called()
        self.assertEqual(os.listdir(self.slozka), [])

    def test_jiny_obsah_misto_zipu(self):
        self.server.pridej("Hydro_2026-12.zip", b"<html><body>Server je pretizeny</body></html>")
        with self.assertRaises(fetch.ChybaStahovani) as chyba:
            fetch.stahni(fetch.adresa("Hydro_2026-12.zip"), self.cil_zip)
        self.assertIn("místo souboru ZIP jiný obsah", str(chyba.exception))
        self.assertFalse(chyba.exception.sit)
        self.assertEqual(os.listdir(self.slozka), [])


class TestVypisSlozky(TestSeServerem):

    def test_vypis_jako_na_serveru(self):
        self.server.pridej("historical/metadata/meta1.json", {"a": 1},
                           cas=datetime(2026, 2, 6, 11, 8, 39, tzinfo=timezone.utc))
        self.server.pridej("historical/metadata/meta2.json", {"a": 1},
                           cas=datetime(2025, 2, 13, 8, 11, 2, tzinfo=timezone.utc))
        self.server.pridej("historical/metadata/podslozka/x.json", {"a": 1})
        polozky = fetch.vypis_slozky(fetch.adresa("historical", "metadata", ""))
        self.assertEqual(polozky, {
            "meta1.json": datetime(2026, 2, 6, 11, 8, tzinfo=timezone.utc),
            "meta2.json": datetime(2025, 2, 13, 8, 11, tzinfo=timezone.utc),
        })

    def test_vypis_v_jinem_tvaru(self):
        # jiný HTML formát výpisu: jména se načtou, jen bez času
        stranka = ('<table><tr><td><a href="meta1.json">meta1.json</a></td><td>6. 2. 2026 11:08</td></tr>'
                   '<tr><td><a href="nova%20data.json">nova data.json</a></td></tr></table>')
        with mock.patch.object(fetch, "_dotaz", return_value=(200, stranka.encode(), None)):
            polozky = fetch.vypis_slozky("http://kdekoli/")
        self.assertEqual(polozky, {"meta1.json": None, "nova data.json": None})

    # výpis Apache jako na danepubliczne.imgw.pl: čas RRRR-MM-DD HH:MM v místním čase, nadřazená složka celou cestou
    VYPIS_IMGW = (
        '<tr><td valign="top"><img src="/icons/back.gif" alt="[PARENTDIR]"></td><td><a href="/data/dobowe/">'
        'Parent Directory</a></td><td>&nbsp;</td><td align="right">  - </td><td>&nbsp;</td></tr>\n'
        '<tr><td valign="top"><img src="/icons/folder.gif" alt="[DIR]"></td><td><a href="2025/">2025/</a></td>'
        '<td align="right">2026-08-31 16:03  </td><td align="right">  - </td><td>&nbsp;</td></tr>\n'
        '<tr><td valign="top"><img src="/icons/compressed.gif" alt="[   ]"></td><td><a href="codz_2025.zip">'
        'codz_2025.zip</a></td><td align="right">2026-08-31 16:56  </td><td align="right">1.8M</td></tr>\n'
        '<tr><td><a href="codz_2024.zip">codz_2024.zip</a></td><td align="right">2025-01-15 09:30  </td></tr>\n')

    def test_vypis_imgw_v_mistnim_case(self):
        with mock.patch.object(fetch, "_dotaz", return_value=(200, self.VYPIS_IMGW.encode(), None)):
            polozky = fetch.vypis_slozky("http://kdekoli/", pasmo="Europe/Warsaw")
        # letní čas je UTC+2, zimní UTC+1 (Last-Modified souboru codz_2025.zip je 31 Aug 2026 14:56:09 GMT)
        self.assertEqual(polozky, {"codz_2025.zip": datetime(2026, 8, 31, 14, 56, tzinfo=timezone.utc),
                                   "codz_2024.zip": datetime(2025, 1, 15, 8, 30, tzinfo=timezone.utc)})

    def test_vypis_imgw_i_se_slozkami(self):
        with mock.patch.object(fetch, "_dotaz", return_value=(200, self.VYPIS_IMGW.encode(), None)):
            polozky = fetch.vypis_slozky("http://kdekoli/", pasmo="Europe/Warsaw", slozky=True)
        self.assertEqual(set(polozky), {"2025", "codz_2025.zip", "codz_2024.zip"})
        self.assertEqual(polozky["2025"], datetime(2026, 8, 31, 14, 3, tzinfo=timezone.utc))

    def test_vypis_chmu_se_slozkami_bez_nadrazene(self):
        self.server.pridej("historical/data/daily/H_0-203-1-294000_HD_2025.json", {"a": 1})
        polozky = fetch.vypis_slozky(fetch.adresa("historical", "data", ""), slozky=True)
        self.assertEqual(list(polozky), ["daily"])

    def test_vypis_bez_pasma(self):
        with mock.patch.object(fetch, "ZoneInfo", side_effect=fetch.ZoneInfoNotFoundError("Europe/Warsaw")), \
                mock.patch.object(fetch, "_dotaz", return_value=(200, self.VYPIS_IMGW.encode(), None)):
            with self.assertRaises(fetch.ChybaStahovani) as chyba:
                fetch.vypis_slozky("http://kdekoli/", pasmo="Europe/Warsaw")
        self.assertIn("nainstalujte balíček tzdata", str(chyba.exception))

    def test_slozka_neexistuje(self):
        with self.assertRaises(fetch.ChybaStahovani) as chyba:
            fetch.vypis_slozky(fetch.adresa("neni", ""))
        self.assertIn("404", str(chyba.exception))

    def test_cas_ve_vypisu(self):
        self.assertEqual(fetch._cas_ve_vypisu("   21-May-2026 11:19    32533"),
                         datetime(2026, 5, 21, 11, 19, tzinfo=timezone.utc))
        self.assertEqual(fetch._cas_ve_vypisu("</td><td>2026-05-21 11:19  </td>"),
                         datetime(2026, 5, 21, 11, 19, tzinfo=timezone.utc))
        self.assertIsNone(fetch._cas_ve_vypisu("2026-02-30 11:19"))
        self.assertIsNone(fetch._cas_ve_vypisu("   31-Feb-2026 11:19"))
        self.assertIsNone(fetch._cas_ve_vypisu("   21-Mai-2026 11:19"))
        self.assertIsNone(fetch._cas_ve_vypisu("   -"))

    def test_cas_ve_vypisu_podzimni_zmena_casu(self):
        # 2026-10-25 02:30 ve Varšavě nastává dvakrát (00:30 UTC v SELČ a 01:30 UTC v SEČ)
        cas_vypisu = fetch._cas_ve_vypisu("<td>2026-10-25 02:30</td>", pasmo=fetch.ZoneInfo("Europe/Warsaw"))
        self.assertEqual(cas_vypisu, datetime(2026, 10, 25, 0, 30, tzinfo=timezone.utc))
        os.makedirs(os.path.dirname(self.cil), exist_ok=True)
        for mtime in (datetime(2026, 10, 25, 0, 30, 12, tzinfo=timezone.utc),
                      datetime(2026, 10, 25, 1, 30, 12, tzinfo=timezone.utc)):
            with open(self.cil, "wb") as soubor:
                soubor.write(b"{}")
            os.utime(self.cil, (mtime.timestamp(), mtime.timestamp()))
            self.assertTrue(fetch.je_aktualni(self.cil, cas_vypisu))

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
            "H_0-203-1-001000_DQ_1919.json": cas,
            "H_0-203-1-CB110100_DQ_2020.json": cas,  # písmena v kódu stanice
            "H_SCHEMA_DQ.json": cas,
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
