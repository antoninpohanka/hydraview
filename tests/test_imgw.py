"""Testy polských dat IMGW (parse.py, load.py, imgw.py) proti lokálnímu mock serveru.

Vzorky vycházejí z reálných odpovědí API IMGW (Chałupki, Sieniawka),
časy jsou posunuté na 10. 10. 2026 jako v test_run.py.
"""

import copy
import csv
import gzip
import io
import json
import logging
import os
import sqlite3
import tempfile
import unittest
import urllib.request
import zipfile
from contextlib import redirect_stdout
from datetime import datetime, timezone
from unittest import mock

from backend import db
from backend.pipeline import fetch, imgw, load, parse, run
from backend.pipeline.parse import ChybaFormatu, rozeber_imgw, rozeber_metadata
from tests.server_chmu import ServerCHMU
from tests.test_parse import vzorek_ciselnik

CHALUPKI = "149180020"
SIENIAWKA = "150140020"
STAZENO = "2026-10-10T12:05:00Z"
UTC = timezone.utc

ZAZNAMY = {
    CHALUPKI: {
        "id_stacji": CHALUPKI, "stacja": "Chałupki", "rzeka": "Odra", "wojewodztwo": "śląskie",
        "lon": "18.3278", "lat": "49.9219", "rok_zalozenia_stacji": "1891",
        "rzedna_zerawodowskazu": "192.727", "kilometr_biegu_rzeki": "725.82",
        "stan_alarmowy": "420", "stan_ostrzegawczy": "300",
        "stan_wody": "143", "stan_wody_data_pomiaru": "2026-10-10 11:20:00",
        "temperatura_wody": None, "temperatura_wody_data_pomiaru": None,
        "przeplyw": "7.89", "przeplyw_data": "2026-10-10 11:30:00",
        "zjawisko_lodowe": "0", "zjawisko_lodowe_data_pomiaru": "2026-04-23 06:00:00",
        "zjawisko_zarastania": "0", "zjawisko_zarastania_data_pomiaru": "2026-09-02 11:40:00",
    },
    SIENIAWKA: {
        "id_stacji": SIENIAWKA, "stacja": "Sieniawka", "rzeka": "Nysa Łużycka", "wojewodztwo": "dolnośląskie",
        "lon": "14.8369", "lat": "50.8964", "rok_zalozenia_stacji": "1897",
        "rzedna_zerawodowskazu": "225.103", "kilometr_biegu_rzeki": "195.1",
        "stan_alarmowy": "200", "stan_ostrzegawczy": "160",
        "stan_wody": "92", "stan_wody_data_pomiaru": "2026-10-10 11:20:00",
        "temperatura_wody": "8.4", "temperatura_wody_data_pomiaru": "2026-10-10 11:00:00",
        "przeplyw": "11.6", "przeplyw_data": "2026-10-10 11:10:00",
        "zjawisko_lodowe": "1", "zjawisko_lodowe_data_pomiaru": "2025-02-17 10:00:00",
        "zjawisko_zarastania": "200", "zjawisko_zarastania_data_pomiaru": "2026-09-08 10:00:00",
    },
}


DEFINICE_POVODI = os.path.join("data", "povodi_imgw.csv")
CIZI_ZAZNAM = "cizi"
ZAZNAMY[CIZI_ZAZNAM] = dict(ZAZNAMY[CHALUPKI], id_stacji="153140010", stacja="Świnoujście",
                            rzeka="Zatoka Pomorska (ujście Świny)", lat="53.9083", lon="14.2644")


def zaznam_imgw(cislo=CHALUPKI, **zmeny):
    zaznam = copy.deepcopy(ZAZNAMY[cislo])
    zaznam.update(zmeny)
    return zaznam


def obal_imgw(*zaznamy, stazeno=STAZENO, chyby=()):
    return {"zdroj": "IMGW-PIB", "druh": "hydro", "stazeno": stazeno, "adresa": imgw.ADRESA,
            "stanice": list(zaznamy) if zaznamy else [zaznam_imgw()], "chyby": list(chyby)}


def ciselnik(spojeni):
    load.zapis_ciselniku(spojeni, rozeber_metadata(vzorek_ciselnik()))


# Parser

class TestParserIMGW(unittest.TestCase):

    def test_pozna_obal(self):
        self.assertEqual(parse.urci_druh(obal_imgw()), "imgw_hydro")
        self.assertEqual(parse.rozeber_obsah(obal_imgw())["druh"], "imgw_hydro")

    def test_stanice_a_mereni(self):
        obsah = rozeber_imgw(obal_imgw(zaznam_imgw(), zaznam_imgw(SIENIAWKA)))
        self.assertEqual(obsah["stazeno"], STAZENO)
        self.assertEqual(obsah["stanice"][0], {
            "station_id": "IMGW-149180020", "dbc": CHALUPKI, "name": "Chałupki", "stream": "Odra",
            "lat": 49.9219, "lon": 18.3278, "river_km": 725.82, "gauge_zero_m": 192.727,
            "warning_cm": 300.0, "alarm_cm": 420.0})
        self.assertEqual([(m["station_id"], m["tscon_id"], m["unit"], m["ts"], m["value"]) for m in obsah["mereni"]], [
            ("IMGW-149180020", "H", "CM", "2026-10-10T11:20:00Z", 143.0),
            ("IMGW-149180020", "Q", "M3_S", "2026-10-10T11:30:00Z", 7.89),
            ("IMGW-150140020", "H", "CM", "2026-10-10T11:20:00Z", 92.0),
            ("IMGW-150140020", "Q", "M3_S", "2026-10-10T11:10:00Z", 11.6),
            ("IMGW-150140020", "TH", "0C", "2026-10-10T11:00:00Z", 8.4)])

    def test_cisla_jako_cisla(self):
        obsah = rozeber_imgw(obal_imgw(zaznam_imgw(stan_wody=143, przeplyw=7.89, lat=49.9219)))
        self.assertEqual([m["value"] for m in obsah["mereni"]], [143, 7.89])
        self.assertEqual(obsah["stanice"][0]["lat"], 49.9219)

    def test_chybejici_hodnota_se_nezapise(self):
        obsah = rozeber_imgw(obal_imgw(zaznam_imgw(stan_wody=None, stan_wody_data_pomiaru=None,
                                                   stan_alarmowy=None, stan_ostrzegawczy="")))
        self.assertEqual([m["tscon_id"] for m in obsah["mereni"]], ["Q"])
        self.assertEqual((obsah["stanice"][0]["warning_cm"], obsah["stanice"][0]["alarm_cm"]), (None, None))

    def test_hodnota_bez_casu(self):
        with self.assertLogs(parse.log, "WARNING") as zaznam:
            obsah = rozeber_imgw(obal_imgw(zaznam_imgw(przeplyw_data=None)))
        self.assertEqual([m["tscon_id"] for m in obsah["mereni"]], ["H"])
        self.assertIn("przeplyw 7.89 nemá čas měření, nezapíše se", zaznam.output[0])

    def test_nesmyslne_hodnoty(self):
        with self.assertLogs(parse.log, "WARNING") as zaznam:
            obsah = rozeber_imgw(obal_imgw(zaznam_imgw(stan_wody="abc", przeplyw="NaN", lat="49,92")))
        self.assertEqual(obsah["mereni"], [])
        self.assertIsNone(obsah["stanice"][0]["lat"])
        vypis = "\n".join(zaznam.output)
        self.assertIn("stan_wody 'abc' není číslo", vypis)
        self.assertIn("przeplyw: hodnota nan není konečné číslo", vypis)
        self.assertIn("lat '49,92' není číslo", vypis)

    def test_spatny_tvar_casu(self):
        for cas in ("2026-10-10T11:20:00", "2026-10-10 11:20", "2026-10-10 1:20:00", "2026-02-30 10:00:00", 1760095200):
            with self.subTest(cas=cas), self.assertRaises(ChybaFormatu) as zachycena:
                rozeber_imgw(obal_imgw(zaznam_imgw(stan_wody_data_pomiaru=cas)))
            self.assertIn("stanice 149180020, stan_wody_data_pomiaru", str(zachycena.exception))

    def test_cas_imgw(self):
        self.assertEqual(parse.cas_imgw("2026-12-20 13:20:00", "x"), "2026-12-20T13:20:00Z")

    def test_chybejici_klic(self):
        for klic in ("stacja", "przeplyw_data", "stan_alarmowy"):
            zaznam = zaznam_imgw()
            del zaznam[klic]
            with self.subTest(klic=klic), self.assertRaises(ChybaFormatu) as zachycena:
                rozeber_imgw(obal_imgw(zaznam))
            self.assertIn(f"chybí klíč '{klic}'", str(zachycena.exception))

    def test_spatne_cislo_stanice(self):
        for cislo in ("14918002O", "", 149180020):
            with self.subTest(cislo=cislo), self.assertRaises(ChybaFormatu):
                rozeber_imgw(obal_imgw(zaznam_imgw(id_stacji=cislo)))

    def test_stanice_dvakrat(self):
        with self.assertRaises(ChybaFormatu) as zachycena:
            rozeber_imgw(obal_imgw(zaznam_imgw(), zaznam_imgw()))
        self.assertIn("stanice 149180020 je v souboru dvakrát", str(zachycena.exception))

    def test_cas_po_stazeni_varuje(self):
        with self.assertNoLogs(parse.log, "WARNING"):
            rozeber_imgw(obal_imgw(zaznam_imgw(stan_wody_data_pomiaru="2026-10-10 12:15:00")))
        with self.assertLogs(parse.log, "WARNING") as zaznam:
            obsah = rozeber_imgw(obal_imgw(zaznam_imgw(stan_wody_data_pomiaru="2026-10-10 13:20:00")))
        self.assertEqual(len(obsah["mereni"]), 2)
        self.assertIn("hodnot s časem po stažení souboru (2026-10-10T12:05:00Z): 1 (první: 149180020 H "
                      "2026-10-10T13:20:00Z). Časy IMGW se berou jako UTC", zaznam.output[0])

    def test_spatny_obal(self):
        pripady = ((dict(druh="meteo"), "neznámý druh dat IMGW 'meteo'"),
                   (dict(stazeno="2026-10-10 12:05:00"), "nemá tvar RRRR-MM-DDTHH:MM:SSZ"),
                   (dict(stanice={"id_stacji": CHALUPKI}), "klíč 'stanice' má nečekaný typ dict"),
                   (dict(chyby="žádné"), "klíč 'chyby' má nečekaný typ str"))
        for zmena, zprava in pripady:
            with self.subTest(zmena=zmena), self.assertRaises(ChybaFormatu) as zachycena:
                rozeber_imgw(dict(obal_imgw(), **zmena))
            self.assertIn(zprava, str(zachycena.exception))

    def test_prazdny_obal(self):
        data = obal_imgw()
        data["stanice"] = []
        with self.assertLogs(parse.log, "WARNING"):
            obsah = rozeber_imgw(data)
        self.assertEqual((obsah["stanice"], obsah["mereni"]), ([], []))

    def test_komprimovany_soubor(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as slozka:
            cesta = os.path.join(slozka, "20261010T120500Z.json.zip")
            with zipfile.ZipFile(cesta, "w", compression=zipfile.ZIP_DEFLATED) as archiv:
                archiv.writestr("20261010T120500Z.json", json.dumps(obal_imgw(), ensure_ascii=False))
            self.assertEqual(parse.precti(cesta)["stanice"][0]["name"], "Chałupki")
            self.assertEqual(parse.druh_souboru(cesta), "imgw_hydro")
            with open(cesta, "rb") as soubor:
                obsah = soubor.read()
            for jmeno, data in (("zkraceny.json.zip", obsah[:-30]), ("neni_zip.json.zip", b"{}")):
                rozbity = os.path.join(slozka, jmeno)
                with open(rozbity, "wb") as soubor:
                    soubor.write(data)
                with self.subTest(jmeno=jmeno), self.assertRaises(ChybaFormatu) as zachycena:
                    parse.nacti_json(rozbity)
                self.assertIn("komprimovaný soubor je poškozený nebo neúplný", str(zachycena.exception))

    def test_zip_s_vice_soubory_odmitne(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as slozka:
            cesta = os.path.join(slozka, "dva.json.zip")
            with zipfile.ZipFile(cesta, "w") as archiv:
                archiv.writestr("a.json", "{}")
                archiv.writestr("b.json", "{}")
            with self.assertRaises(ChybaFormatu) as zachycena:
                parse.nacti_json(cesta)
            self.assertIn("archiv má obsahovat jeden soubor JSON, obsahuje souborů: 2", str(zachycena.exception))

    # archiv z první verze (do 21. 12. 2026) byl v gzipu, musí jít načíst dál
    def test_starsi_archiv_gzip(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as slozka:
            cesta = os.path.join(slozka, "20261010T120500Z.json.gz")
            with gzip.open(cesta, "wt", encoding="utf-8") as soubor:
                json.dump(obal_imgw(), soubor, ensure_ascii=False)
            self.assertEqual(parse.precti(cesta)["stanice"][0]["name"], "Chałupki")
            with open(cesta, "rb") as soubor:
                obsah = soubor.read()
            for jmeno, data in (("zkraceny.json.gz", obsah[:-20]), ("neni_gzip.json.gz", b"{}")):
                rozbity = os.path.join(slozka, jmeno)
                with open(rozbity, "wb") as soubor:
                    soubor.write(data)
                with self.subTest(jmeno=jmeno), self.assertRaises(ChybaFormatu) as zachycena:
                    parse.nacti_json(rozbity)
                self.assertIn("komprimovaný soubor je poškozený nebo neúplný", str(zachycena.exception))

    def test_metadata_obal_odmitnou(self):
        with self.assertRaises(ChybaFormatu) as zachycena:
            rozeber_metadata(obal_imgw())
        self.assertIn("soubor druhu hydrologická data IMGW, ne s metadaty", str(zachycena.exception))

    def test_prikazova_radka(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as slozka:
            cesta = os.path.join(slozka, "20261010T120500Z.json")
            with open(cesta, "w", encoding="utf-8") as soubor:
                json.dump(obal_imgw(zaznam_imgw(), zaznam_imgw(SIENIAWKA), chyby=[{"id_stacji": "1", "chyba": "x"}]),
                          soubor, ensure_ascii=False)
            vystup = io.StringIO()
            with redirect_stdout(vystup):
                kod = parse.main([cesta])
        self.assertEqual(kod, 0)
        self.assertIn("data IMGW stažená 2026-10-10T12:05:00Z: stanic: 2, měření H: 2, Q: 2, TH: 1, "
                      "stanic s chybou stažení: 1", vystup.getvalue())


# Zápis do databáze

class TestZapisIMGW(unittest.TestCase):

    def setUp(self):
        self.spojeni = db.pripoj(":memory:")
        self.addCleanup(self.spojeni.close)
        ciselnik(self.spojeni)

    def zapis(self, data):
        return load.zapis(self.spojeni, rozeber_imgw(data))

    def radek(self, sql, *parametry):
        return self.spojeni.execute(sql, parametry).fetchone()

    def test_zapis(self):
        hlaseni = self.zapis(obal_imgw(zaznam_imgw(), zaznam_imgw(SIENIAWKA)))
        self.assertEqual(hlaseni, "data IMGW stažená 2026-10-10T12:05:00Z: stanic: 2, měření: 5 (nových: 5)")
        self.assertEqual(self.radek("SELECT * FROM station WHERE station_id = 'IMGW-149180020'"), (
            "IMGW-149180020", CHALUPKI, "Chałupki", "Odra", 49.9219, 18.3278, None, 0, None, None, None,
            STAZENO, "IMGW"))
        # dílčí povodí doplní až krok IMGW podle seznamu stanic
        self.assertEqual(self.radek("SELECT * FROM station_imgw WHERE station_id = 'IMGW-150140020'"),
                         ("IMGW-150140020", 195.1, 225.103, 160.0, 200.0, STAZENO, None))
        self.assertEqual(self.radek("SELECT value FROM observation WHERE station_id = 'IMGW-150140020' "
                                    "AND tscon_id = 'TH' AND ts = '2026-10-10T11:00:00Z'"), (8.4,))
        self.assertEqual(db.pocet_radku(self.spojeni, "station_limit"), 0)

    def test_opakovany_zapis_nic_nezmeni(self):
        self.zapis(obal_imgw())
        pred = db.pocty(self.spojeni)
        self.assertEqual(self.zapis(obal_imgw()), "data IMGW stažená 2026-10-10T12:05:00Z: stanic: 1, měření: 2 "
                                                  "(nových: 0)")
        self.assertEqual(db.pocty(self.spojeni), pred)

    def test_dalsi_stazeni_prida_nove_hodnoty(self):
        self.zapis(obal_imgw())
        hlaseni = self.zapis(obal_imgw(zaznam_imgw(stan_wody="150", stan_wody_data_pomiaru="2026-10-10 12:20:00"),
                                       stazeno="2026-10-10T13:05:00Z"))
        self.assertTrue(hlaseni.endswith("měření: 2 (nových: 1)"), hlaseni)
        self.assertEqual(self.spojeni.execute("SELECT ts, value FROM observation WHERE tscon_id = 'H' ORDER BY ts")
                         .fetchall(), [("2026-10-10T11:20:00Z", 143.0), ("2026-10-10T12:20:00Z", 150.0)])

    def test_starsi_soubor_neprepise_novejsi_udaje(self):
        self.zapis(obal_imgw(zaznam_imgw(stan_alarmowy="450", stacja="Chałupki nowe"), stazeno="2026-10-10T13:05:00Z"))
        self.zapis(obal_imgw(zaznam_imgw(stan_wody_data_pomiaru="2026-10-10 10:20:00")))
        self.assertEqual(self.radek("SELECT alarm_cm, source_created FROM station_imgw"), (450.0, "2026-10-10T13:05:00Z"))
        self.assertEqual(self.radek("SELECT name, source_created FROM station"), ("Chałupki nowe", "2026-10-10T13:05:00Z"))
        # měření ze staršího souboru se ale zapíšou
        self.assertEqual(self.radek("SELECT COUNT(*) FROM observation WHERE tscon_id = 'H'"), (2,))

    def test_bez_ciselniku_se_nezapise(self):
        self.spojeni.execute("DELETE FROM indicator")
        with self.assertRaises(load.NesouladSDatabazi) as zachycena:
            self.zapis(obal_imgw())
        self.assertIn("ukazatel H není v číselníku ukazatelů", str(zachycena.exception))
        self.assertEqual(db.pocet_radku(self.spojeni, "station"), 0)

    def test_stanice_bez_souradnic(self):
        # IMGW u stanic bez souřadnic posílá "0", do databáze patří NULL
        self.zapis(obal_imgw(zaznam_imgw(lat="0", lon="0"), zaznam_imgw(SIENIAWKA, lat="0")))
        self.assertEqual(self.spojeni.execute("SELECT lat, lon FROM station ORDER BY 1").fetchall(),
                         [(None, None), (0.0, 14.8369)])

    def test_dilci_povodi(self):
        self.zapis(obal_imgw(zaznam_imgw(), zaznam_imgw(SIENIAWKA)))
        self.assertEqual(load.zapis_povodi_imgw(self.spojeni, {"IMGW-149180020": "PL-01", "IMGW-150140020": "PL-07",
                                                               "IMGW-153140010": "PL-16"}), 2)
        self.assertEqual(load.zapis_povodi_imgw(self.spojeni, {"IMGW-149180020": "PL-01", "IMGW-150140020": "PL-07"}),
                         0)
        # stanice, která v přiřazení není, povodí ztratí
        self.assertEqual(load.zapis_povodi_imgw(self.spojeni, {"IMGW-149180020": "PL-02"}), 2)
        self.assertEqual(self.spojeni.execute("SELECT station_id, basin FROM station_imgw ORDER BY 1").fetchall(),
                         [("IMGW-149180020", "PL-02"), ("IMGW-150140020", None)])
        # další stažení povodí nesmaže
        self.zapis(obal_imgw(zaznam_imgw(), stazeno="2026-10-10T13:05:00Z"))
        self.assertEqual(self.radek("SELECT basin FROM station_imgw WHERE station_id = 'IMGW-149180020'"), ("PL-02",))

    def test_neprepise_ceskou_stanici(self):
        with self.spojeni:
            self.spojeni.execute("INSERT INTO station (station_id, dbc, name, source_created) "
                                 "VALUES ('IMGW-149180020', '1', 'Česká', '2026-10-09T23:00:04Z')")
        with self.assertRaises(load.NesouladSDatabazi) as zachycena:
            self.zapis(obal_imgw())
        self.assertIn("od jiného zdroje (CHMU)", str(zachycena.exception))
        self.assertEqual(self.radek("SELECT name, provider FROM station"), ("Česká", "CHMU"))
        self.assertEqual(db.pocet_radku(self.spojeni), 0)

    def test_neznamy_provozovatel_databaze_odmitne(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.spojeni.execute("INSERT INTO station (station_id, dbc, name, source_created, provider) "
                                 "VALUES ('X', '1', 'X', '2026-10-09T23:00:04Z', 'DWD')")

    def test_databaze_ze_souboru(self):
        # obal záměrně před číselníkem (seřadí se podle PORADI_DRUHU)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as slozka:
            soubory = []
            for jmeno, data in (("raw/imgw/hydro/2026-10/20261010T120500Z.json.zip", obal_imgw()),
                                ("raw/imgw/hydro/2026-10/20261010T123500Z.json.gz",
                                 obal_imgw(zaznam_imgw(SIENIAWKA), stazeno="2026-10-10T12:35:00Z")),
                                ("raw/imgw/k_zapisu/20261010T130500Z.json",
                                 obal_imgw(zaznam_imgw(SIENIAWKA), stazeno="2026-10-10T13:05:00Z")),
                                ("metadata/meta2-20261009.json", vzorek_ciselnik())):
                cesta = os.path.join(slozka, *jmeno.split("/"))
                os.makedirs(os.path.dirname(cesta), exist_ok=True)
                if cesta.endswith(".zip"):
                    with zipfile.ZipFile(cesta, "w") as archiv:
                        archiv.writestr(os.path.basename(cesta)[:-4], json.dumps(data, ensure_ascii=False))
                else:
                    with (gzip.open if cesta.endswith(".gz") else open)(cesta, "wt", encoding="utf-8") as soubor:
                        json.dump(data, soubor, ensure_ascii=False)
                soubory.append(cesta)
            databaze = os.path.join(slozka, "hydro.sqlite")
            vystup = io.StringIO()
            with redirect_stdout(vystup):
                kod = load.main([os.path.join(slozka, "raw"), soubory[3]], cesta_databaze=databaze)
            text = vystup.getvalue()
            self.assertEqual(kod, 0, text)
            self.assertLess(text.index("číselník ukazatelů z"), text.index("data IMGW stažená"))
            self.assertIn("údaje stanic IMGW: řádků před zápisem: 0, po zápisu: 2", text)
            # dílčí povodí podle seznamu stanic v repozitáři
            self.assertIn("dílčí povodí polských stanic podle seznamu stanic: nastaveno nebo změněno u stanic: 2", text)
            spojeni = db.pripoj(databaze)
            try:
                self.assertEqual(spojeni.execute("SELECT COUNT(*) FROM station WHERE provider = 'IMGW'").fetchone(), (2,))
                self.assertEqual(spojeni.execute("SELECT station_id, basin FROM station_imgw ORDER BY 1").fetchall(),
                                 [("IMGW-149180020", "PL-01"), ("IMGW-150140020", "PL-07")])
            finally:
                spojeni.close()

    def test_databaze_ze_souboru_bez_seznamu_stanic(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as slozka:
            soubory = [os.path.join(slozka, "ciselnik.json"), os.path.join(slozka, "imgw.json")]
            for cesta, data in zip(soubory, (vzorek_ciselnik(), obal_imgw())):
                with open(cesta, "w", encoding="utf-8") as soubor:
                    json.dump(data, soubor, ensure_ascii=False)
            databaze = os.path.join(slozka, "hydro.sqlite")
            with mock.patch.object(imgw, "SEZNAM_STANIC", os.path.join(slozka, "neni.csv")), \
                    redirect_stdout(io.StringIO()) as vystup:
                kod = load.main(soubory, cesta_databaze=databaze)
            # data se zapíšou, jen dílčí povodí chybí a program to ohlásí
            self.assertEqual(kod, 1)
            self.assertIn("CHYBA: dílčí povodí polských stanic se nenastavila", vystup.getvalue())
            self.assertIn("údaje stanic IMGW: řádků před zápisem: 0, po zápisu: 1", vystup.getvalue())


# Seznam stanic

class TestSeznamStanic(unittest.TestCase):

    def setUp(self):
        slozka = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(slozka.cleanup)
        self.cesta = os.path.join(slozka.name, "stanice_imgw.csv")

    def uloz(self, text):
        with open(self.cesta, "w", encoding="utf-8-sig", newline="") as soubor:
            soubor.write(text)

    def test_seznam_v_repozitari(self):
        stanice = imgw.nacti_seznam()
        self.assertGreater(len(stanice), 300)
        self.assertTrue(all(len(cislo) == 9 for cislo in stanice))
        self.assertIn(imgw.ZKUSEBNI_STANICE[0], stanice)
        with open(DEFINICE_POVODI, encoding="utf-8-sig", newline="") as soubor:
            kody = {radek["kod"] for radek in csv.DictReader(soubor)}
        self.assertEqual(set(stanice.values()) - kody, set(), "stanice s neznámým dílčím povodím")
        self.assertEqual((stanice[CHALUPKI], stanice[SIENIAWKA]), ("PL-01", "PL-07"))
        self.assertEqual(stanice["153140010"], "PL-16")   # Świnoujście, ústí do Baltu
        self.assertEqual(stanice["153140080"], "PL-16")   # Widzieńsko, Gowienica ústí do Štětínského zálivu
        self.assertNotIn("152190050", stanice)            # Kwiatkówek na Bzuře (Visla)

    def test_komentare_a_opakovani(self):
        self.uloz("id_stacji,povodi,nazev,tok,poznamka\r\n149180020,PL-01,Chałupki,Odra,\r\n"
                  "#150180030,PL-01,Koźle,Odra,vypnutá\r\n\r\n150140020,PL-07,Sieniawka,Nysa Łużycka,\r\n"
                  "149180020,PL-01,Chałupki,Odra,znovu\r\n")
        with self.assertLogs(imgw.log, "WARNING") as zaznam:
            self.assertEqual(imgw.nacti_seznam(self.cesta), {CHALUPKI: "PL-01", SIENIAWKA: "PL-07"})
        self.assertIn("stanice 149180020 je v seznamu podruhé", zaznam.output[0])

    def test_seznam_bez_povodi(self):
        # seznam z první verze (bez sloupce povodi) jde pořád číst, stanice jen nemají dílčí povodí
        self.uloz("id_stacji,nazev,tok,poznamka\n149180020,Chałupki,Odra,\n150140020,Sieniawka,Nysa Łużycka,\n")
        self.assertEqual(imgw.nacti_seznam(self.cesta), {CHALUPKI: None, SIENIAWKA: None})
        self.uloz("id_stacji,povodi\n149180020, \n")
        self.assertEqual(imgw.nacti_seznam(self.cesta), {CHALUPKI: None})

    def test_spatne_cislo(self):
        self.uloz("id_stacji,nazev\n149180020,Chałupki\n15014002O,Sieniawka\n")
        with self.assertRaises(ChybaFormatu) as zachycena:
            imgw.nacti_seznam(self.cesta)
        self.assertIn("řádek č. 3: id_stacji '15014002O' má být číslo stanice IMGW", str(zachycena.exception))

    def test_excel_se_stredniky(self):
        self.uloz("id_stacji;nazev\n149180020;Chałupki\n")
        with self.assertRaises(ChybaFormatu) as zachycena:
            imgw.nacti_seznam(self.cesta)
        self.assertIn("chybí sloupec id_stacji", str(zachycena.exception))
        self.assertIn("Excel", str(zachycena.exception))


# Stahování celého seznamu, zápis čekajících souborů a dílčí povodí

CIZI = "153140010"   # stanice IMGW, která v testovacím seznamu není (Świnoujście)
POVODI = {CHALUPKI: "PL-01", SIENIAWKA: "PL-07"}


class TestStahovaniIMGW(unittest.TestCase):

    def setUp(self):
        self.server = ServerCHMU(predpona="/api/data/hydro/")
        self.server.start()
        self.addCleanup(self.server.stop)
        for modul, nastaveni in ((fetch, {"PAUZA": 0, "CEKANI_MEZI_POKUSY": (0, 0), "CASOVY_LIMIT": 5}),
                                 (imgw, {"ADRESA": self.server.adresa})):
            for jmeno, hodnota in nastaveni.items():
                zaplata = mock.patch.object(modul, jmeno, hodnota)
                zaplata.start()
                self.addCleanup(zaplata.stop)
        urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))
        self.addCleanup(urllib.request.install_opener, None)
        slozka = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(slozka.cleanup)
        self.koren = os.path.join(slozka.name, "data")
        self.seznam = os.path.join(slozka.name, "stanice_imgw.csv")
        zaplata = mock.patch.object(imgw, "SEZNAM_STANIC", self.seznam)
        zaplata.start()
        self.addCleanup(zaplata.stop)
        self.s = run.slozky(self.koren)
        self.spojeni = db.pripoj(self.s["databaze"])
        self.addCleanup(self.spojeni.close)
        ciselnik(self.spojeni)
        self.prubeh = run.Prubeh(self.spojeni, self.s)
        self.api(zaznam_imgw(CHALUPKI), zaznam_imgw(CIZI_ZAZNAM), zaznam_imgw(SIENIAWKA))
        self.log = io.StringIO()
        vystup = logging.StreamHandler(self.log)
        vystup.setFormatter(run.CeskyFormat("%(oznaceni)s%(message)s"))
        korenovy = logging.getLogger()
        korenovy.addHandler(vystup)
        puvodni_uroven = korenovy.level
        korenovy.setLevel(logging.INFO)
        self.addCleanup(korenovy.setLevel, puvodni_uroven)
        self.addCleanup(korenovy.removeHandler, vystup)

    def api(self, *obsah):
        self.server.pridej("", list(obsah))

    def uloz_seznam(self, *stanice):
        with open(self.seznam, "w", encoding="utf-8") as soubor:
            soubor.write("id_stacji,povodi,nazev\n" + "".join(f"{cislo},{POVODI.get(cislo.lstrip('#'), '')},\n"
                                                              for cislo in stanice))

    def krok(self, *stanice, ted=datetime(2026, 10, 10, 12, 5, 0, tzinfo=UTC), zkouska=False):
        if stanice:
            self.uloz_seznam(*stanice)
        imgw.krok(self.prubeh, zkouska=zkouska, ted=ted)

    def soubory(self, klic):
        vysledek = []
        for koren, _, jmena in os.walk(self.s[klic]):
            vysledek.extend(os.path.relpath(os.path.join(koren, jmeno), self.s[klic]) for jmeno in jmena)
        return sorted(vysledek)

    def archiv(self, jmeno, mesic="2026-10"):
        with zipfile.ZipFile(os.path.join(self.s["imgw_hydro"], mesic, jmeno)) as archiv:
            return json.loads(archiv.read(jmeno.removesuffix(".zip")).decode("utf-8"))

    def nacti(self, *casti):
        with open(os.path.join(*casti), encoding="utf-8") as soubor:
            return json.load(soubor)

    def pocet(self, sql):
        return self.spojeni.execute(sql).fetchone()[0]

    def povodi(self):
        return dict(self.spojeni.execute("SELECT station_id, basin FROM station_imgw").fetchall())

    def zpravy(self):
        return self.log.getvalue()

    def test_stazeni_ulozi_soubor_a_zapise(self):
        self.krok(CHALUPKI, SIENIAWKA)
        self.assertEqual(self.prubeh.chyb, 0, self.zpravy())
        self.assertEqual([cesta for cesta, _ in self.server.dotazy], [""])   # jeden dotaz na celý seznam
        self.assertEqual(self.soubory("imgw_k_zapisu"), [])
        self.assertEqual(self.soubory("imgw_hydro"), [os.path.join("2026-10", "20261010T120500Z.json.zip")])
        self.assertEqual(self.archiv("20261010T120500Z.json.zip"), {
            "zdroj": "IMGW-PIB", "druh": "hydro", "stazeno": "2026-10-10T12:05:00Z", "adresa": self.server.adresa,
            "chyby": [], "stanice": [zaznam_imgw(CHALUPKI), zaznam_imgw(SIENIAWKA)]})
        self.assertEqual(self.pocet("SELECT COUNT(*) FROM station WHERE provider = 'IMGW'"), 2)
        self.assertEqual(self.pocet("SELECT COUNT(*) FROM observation"), 5)
        self.assertEqual(self.povodi(), {"IMGW-149180020": "PL-01", "IMGW-150140020": "PL-07"})
        self.assertIn("IMGW: stanic v seznamu: 2, v odpovědi: 2 (z 3 záznamů)", self.zpravy())
        self.assertIn("IMGW: zapsáno souborů: 1, měření: 5 (nových: 5)", self.zpravy())
        self.assertIn("IMGW: dílčí povodí nastaveno nebo změněno u stanic: 2", self.zpravy())

    def test_archiv_je_komprimovany_a_citelny(self):
        self.krok(CHALUPKI)
        cesta = os.path.join(self.s["imgw_hydro"], "2026-10", "20261010T120500Z.json.zip")
        with zipfile.ZipFile(cesta) as archiv:
            self.assertEqual(archiv.namelist(), ["20261010T120500Z.json"])
            self.assertEqual(archiv.getinfo("20261010T120500Z.json").compress_type, zipfile.ZIP_DEFLATED)
            self.assertIn('"stacja": "Chałupki"', archiv.read("20261010T120500Z.json").decode("utf-8"))
        self.assertEqual(parse.rozeber_obsah(parse.nacti_json(cesta))["stanice"][0]["name"], "Chałupki")

    def test_poradi_podle_seznamu(self):
        self.krok(SIENIAWKA, CHALUPKI)
        self.assertEqual([z["id_stacji"] for z in self.archiv("20261010T120500Z.json.zip")["stanice"]],
                         [SIENIAWKA, CHALUPKI])

    def test_chybejici_stanice_jen_varuje(self):
        self.krok("150189994", CHALUPKI)
        self.assertEqual(self.prubeh.chyb, 0)
        self.assertIn("UPOZORNĚNÍ: IMGW: v odpovědi chybí stanic ze seznamu: 1 (150189994)", self.zpravy())
        obal = self.archiv("20261010T120500Z.json.zip")
        self.assertEqual([z["id_stacji"] for z in obal["stanice"]], [CHALUPKI])
        self.assertEqual(obal["chyby"], [{"id_stacji": "150189994", "chyba": "v odpovědi IMGW chybí"}])

    def test_zadna_stanice_ze_seznamu(self):
        self.krok("150189994", "150189995")
        self.assertEqual(self.prubeh.chyb, 1)
        self.assertIn("v odpovědi (3 záznamů) není žádná stanice ze seznamu", self.zpravy())
        self.assertEqual(self.soubory("imgw_k_zapisu") + self.soubory("imgw_hydro"), [])

    def test_vypadek_serveru(self):
        self.server.porucha("", "500", "500", "500")
        self.krok(CHALUPKI, SIENIAWKA)
        self.assertEqual(self.server.pocet_dotazu(""), fetch.POKUSY)
        self.assertEqual(self.prubeh.chyb, 1)
        self.assertEqual(self.prubeh.za_sebou, 0)   # výpadek IMGW nepočítá do pojistky kola ČHMÚ
        self.assertIn("IMGW: data nejde stáhnout, v tomhle kole polská data chybí", self.zpravy())
        self.assertEqual(self.soubory("imgw_k_zapisu") + self.soubory("imgw_hydro"), [])

    def test_divna_odpoved(self):
        pripady = (("nejson", None, "server poslal obsah, který není platný JSON"),
                   (None, {"status": False, "message": "Nie znaleziono"},
                    "poslal místo pole záznamů stanic objekt s klíči status, message"),
                   (None, [], "poslal prázdný seznam stanic"))
        for porucha, obsah, zprava in pripady:
            with self.subTest(zprava=zprava):
                if porucha:
                    self.server.porucha("", porucha)
                else:
                    self.server.pridej("", obsah)
                self.prubeh.chyb = 0
                self.krok(CHALUPKI)
                self.assertEqual(self.prubeh.chyb, 1)
                self.assertIn(zprava, self.zpravy())
                self.assertEqual(self.soubory("imgw_k_zapisu") + self.soubory("imgw_hydro"), [])

    def test_zmeneny_format_se_ulozi_k_oprave(self):
        # záznamy bez id_stacji: celá odpověď se uloží stranou, zpětně ji stáhnout nejde
        prejmenovane = [{("id" if klic == "id_stacji" else klic): hodnota for klic, hodnota in zaznam_imgw(c).items()}
                        for c in (CHALUPKI, SIENIAWKA)]
        self.api(*prejmenovane)
        self.krok(CHALUPKI)
        self.assertEqual(self.prubeh.chyb, 1)
        self.assertIn("záznamy v odpovědi nemají id_stacji, formát se nejspíš změnil", self.zpravy())
        self.assertEqual(self.soubory("imgw_k_zapisu"), ["20261010T120500Z.json.vadny"])
        self.assertEqual(self.nacti(self.s["imgw_k_zapisu"], "20261010T120500Z.json.vadny")["stanice"], prejmenovane)
        self.assertEqual(self.pocet("SELECT COUNT(*) FROM station"), 0)

    def test_cislo_stanice_jako_cislo_se_ulozi_k_oprave(self):
        # i při změně typu id_stacji na int se odpověď nejdřív uloží a až parser ji odloží jako .vadny
        self.api(zaznam_imgw(id_stacji=int(CHALUPKI)), zaznam_imgw(SIENIAWKA))
        self.krok(CHALUPKI)
        self.assertEqual(self.soubory("imgw_k_zapisu"), ["20261010T120500Z.json.vadny"])
        obal = self.nacti(self.s["imgw_k_zapisu"], "20261010T120500Z.json.vadny")
        self.assertEqual(obal["stanice"], [zaznam_imgw(id_stacji=int(CHALUPKI))])
        self.assertIn("klíč 'id_stacji' má nečekaný typ int", self.zpravy())

    def test_stanice_v_odpovedi_dvakrat(self):
        self.api(zaznam_imgw(CHALUPKI), zaznam_imgw(CHALUPKI, stan_wody="999"), zaznam_imgw(SIENIAWKA))
        self.krok(CHALUPKI)
        self.assertEqual(self.prubeh.chyb, 0)
        self.assertIn("stanice 149180020 je v odpovědi víckrát, platí první záznam", self.zpravy())
        self.assertEqual(self.archiv("20261010T120500Z.json.zip")["stanice"], [zaznam_imgw(CHALUPKI)])

    def test_vadny_soubor_se_odlozi_a_ostatni_zapisou(self):
        os.makedirs(self.s["imgw_k_zapisu"])
        vadny = obal_imgw(zaznam_imgw(stan_wody_data_pomiaru="20. 10. 2026"), stazeno="2026-10-10T11:05:00Z")
        with open(os.path.join(self.s["imgw_k_zapisu"], "20261010T110500Z.json"), "w", encoding="utf-8") as soubor:
            json.dump(vadny, soubor)
        self.krok(SIENIAWKA)
        self.assertEqual(self.soubory("imgw_k_zapisu"), ["20261010T110500Z.json.vadny"])
        self.assertEqual(self.soubory("imgw_hydro"), [os.path.join("2026-10", "20261010T120500Z.json.zip")])
        self.assertEqual(self.prubeh.chyb, 1)
        self.assertIn("odkládám ho s příponou .vadny (po opravě programu ji stačí smazat)", self.zpravy())
        # vadný soubor se v dalším kole znovu nezkouší
        self.prubeh.chyb = 0
        self.assertEqual(imgw.zapis_cekajici(self.prubeh), 0)
        self.assertEqual(self.prubeh.chyb, 0)

    def test_bez_ciselniku_soubor_pocka(self):
        self.spojeni.execute("DELETE FROM indicator")
        self.spojeni.commit()
        self.krok(CHALUPKI)
        self.assertEqual(self.soubory("imgw_k_zapisu"), ["20261010T120500Z.json"])
        self.assertIn("soubor se teď nezapsal, čekající soubory počkají na příští kolo", self.zpravy())
        ciselnik(self.spojeni)
        self.prubeh.chyb = 0
        self.krok(ted=datetime(2026, 10, 10, 13, 5, 0, tzinfo=UTC))
        self.assertEqual(self.prubeh.chyb, 0)
        self.assertEqual(self.soubory("imgw_k_zapisu"), [])
        self.assertEqual(self.soubory("imgw_hydro"), [os.path.join("2026-10", "20261010T120500Z.json.zip"),
                                                      os.path.join("2026-10", "20261010T130500Z.json.zip")])
        self.assertIn("IMGW: zapsáno souborů: 2, měření: 4 (nových: 2)", self.zpravy())
        self.assertEqual(self.povodi(), {"IMGW-149180020": "PL-01"})

    def test_zamcena_databaze_soubor_pocka(self):
        with mock.patch.object(load, "zapis_imgw", side_effect=sqlite3.OperationalError("database is locked")):
            self.krok(CHALUPKI)
        self.assertEqual(self.soubory("imgw_k_zapisu"), ["20261010T120500Z.json"])
        self.assertIn("počkají na příští kolo: database is locked", self.zpravy())

    def test_archiv_nejde_ulozit(self):
        puvodni = fetch.zapis_naraz

        def zapis(cesta, data):
            if os.path.join("imgw", "hydro") in cesta:
                raise PermissionError("soubor drží antivirus")
            return puvodni(cesta, data)

        with mock.patch.object(fetch, "zapis_naraz", side_effect=zapis):
            self.krok(CHALUPKI)
        self.assertIn("soubor je v databázi, ale nejde uložit do archivu", self.zpravy())
        self.assertEqual(self.soubory("imgw_k_zapisu"), ["20261010T120500Z.json"])
        self.prubeh.chyb = 0
        self.assertEqual(imgw.zapis_cekajici(self.prubeh), 1)
        self.assertEqual(self.prubeh.chyb, 0)
        self.assertEqual(self.soubory("imgw_k_zapisu"), [])
        self.assertEqual(self.pocet("SELECT COUNT(*) FROM observation"), 2)

    def test_zapsany_soubor_drzi_antivirus(self):
        puvodni = os.remove
        zamceno = [PermissionError("soubor drží antivirus")] * 2

        def smaz(cesta):
            if zamceno and "k_zapisu" in cesta:
                raise zamceno.pop()
            return puvodni(cesta)

        with mock.patch.object(imgw.os, "remove", side_effect=smaz), mock.patch.object(imgw.time, "sleep"):
            self.krok(CHALUPKI)
        self.assertEqual(self.prubeh.chyb, 0, self.zpravy())
        self.assertEqual(self.soubory("imgw_k_zapisu"), [])
        self.assertEqual(self.soubory("imgw_hydro"), [os.path.join("2026-10", "20261010T120500Z.json.zip")])

    def test_soubor_nejde_ulozit(self):
        with mock.patch.object(fetch, "zapis_naraz", side_effect=OSError(28, "No space left on device")):
            self.krok(CHALUPKI)
        self.assertEqual(self.prubeh.chyb, 1)
        self.assertIn("IMGW: staženou odpověď nejde uložit", self.zpravy())
        self.assertEqual(self.pocet("SELECT COUNT(*) FROM station"), 0)

    def test_neocekavana_chyba_nezastavi_zapis(self):
        os.makedirs(self.s["imgw_k_zapisu"])
        with open(os.path.join(self.s["imgw_k_zapisu"], "20261010T110500Z.json"), "w", encoding="utf-8") as soubor:
            json.dump(obal_imgw(stazeno="2026-10-10T11:35:00Z"), soubor)
        with mock.patch.object(imgw, "vyber_stanice", side_effect=KeyError("chyba v programu")):
            self.krok(CHALUPKI)
        self.assertEqual(self.prubeh.chyb, 1)
        self.assertIn("IMGW: neočekávaná chyba při stahování", self.zpravy())
        self.assertIn("KeyError: 'chyba v programu'", self.zpravy())
        self.assertEqual(self.soubory("imgw_hydro"), [os.path.join("2026-10", "20261010T110500Z.json.zip")])
        self.assertEqual(self.povodi(), {"IMGW-149180020": "PL-01"})

    def test_povodi_podle_seznamu(self):
        self.krok(CHALUPKI, SIENIAWKA)
        # stanice vypnutá znakem # ztratí povodí, změněné povodí se přepíše
        with open(self.seznam, "w", encoding="utf-8") as soubor:
            soubor.write("id_stacji,povodi\n149180020,PL-02\n#150140020,PL-07\n")
        self.vymaz_log()
        self.krok(ted=datetime(2026, 10, 10, 13, 5, 0, tzinfo=UTC))
        self.assertEqual(self.povodi(), {"IMGW-149180020": "PL-02", "IMGW-150140020": None})
        self.assertIn("dílčí povodí nastaveno nebo změněno u stanic: 2", self.zpravy())
        # beze změny seznamu se nic nepřepisuje
        self.vymaz_log()
        self.krok(ted=datetime(2026, 10, 10, 14, 5, 0, tzinfo=UTC))
        self.assertNotIn("dílčí povodí", self.zpravy())

    def test_povodi_i_kdyz_stahovani_selze(self):
        self.krok(CHALUPKI, SIENIAWKA)
        self.server.porucha("", "500", "500", "500")
        with open(self.seznam, "w", encoding="utf-8") as soubor:
            soubor.write("id_stacji,povodi\n149180020,PL-01\n")
        self.krok(ted=datetime(2026, 10, 10, 13, 5, 0, tzinfo=UTC))
        self.assertEqual(self.povodi(), {"IMGW-149180020": "PL-01", "IMGW-150140020": None})

    def test_chybejici_seznam(self):
        self.krok(CHALUPKI, SIENIAWKA)
        os.remove(self.seznam)
        self.server.dotazy.clear()
        self.prubeh.chyb = 0
        imgw.krok(self.prubeh)
        self.assertEqual(self.prubeh.chyb, 0)
        self.assertIn("UPOZORNĚNÍ: IMGW: seznam stanic", self.zpravy())
        self.assertEqual(self.server.dotazy, [])
        # bez seznamu se dílčí povodí v databázi nemění
        self.assertEqual(self.povodi(), {"IMGW-149180020": "PL-01", "IMGW-150140020": "PL-07"})

    def test_vadny_seznam_povodi_nemeni(self):
        self.krok(CHALUPKI, SIENIAWKA)
        with open(self.seznam, "w", encoding="utf-8") as soubor:
            soubor.write("id_stacji;povodi\n149180020;PL-01\n")
        self.prubeh.chyb = 0
        self.krok(ted=datetime(2026, 10, 10, 13, 5, 0, tzinfo=UTC))
        self.assertEqual(self.prubeh.chyb, 1)
        self.assertIn("seznam stanic nejde přečíst, polská data se v tomhle kole nestahují", self.zpravy())
        self.assertEqual(self.povodi(), {"IMGW-149180020": "PL-01", "IMGW-150140020": "PL-07"})

    def test_zkouska_stahne_jen_chalupki(self):
        self.uloz_seznam(CHALUPKI, SIENIAWKA)
        self.krok(zkouska=True)
        self.assertEqual([cesta for cesta, _ in self.server.dotazy], [""])
        self.assertEqual(self.pocet("SELECT COUNT(*) FROM station"), 1)
        self.assertEqual(self.povodi(), {"IMGW-149180020": "PL-01"})

    def test_zkouska_i_bez_seznamu(self):
        self.krok(zkouska=True)
        self.assertEqual(self.prubeh.chyb, 0)
        self.assertEqual(self.povodi(), {"IMGW-149180020": None})

    def vymaz_log(self):
        self.log.seek(0)
        self.log.truncate()


if __name__ == "__main__":
    unittest.main()
