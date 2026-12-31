"""Testy archivu IMGW (imgw_archiv.py): hydrologické roky, čtení souborů, zápis do databáze a stahování.

Vzorky napodobují skutečné soubory z danepubliczne.imgw.pl: telemetrii v obou podobách (do roku 2021
s desetinnou čárkou a středníkem na konci, od roku 2022 s tečkou), denní data, ledové jevy a měsíční
charakteristiky ve všech čtyřech podobách, ve kterých je IMGW vydal (do roku 2022, 2023, 2024 a 2025),
a půlroční a roční charakteristiky s různým počtem polí pro výskyt extrému.
"""

import io
import itertools
import json
import logging
import os
import tempfile
import unittest
import urllib.request
import zipfile
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
from unittest import mock
from zoneinfo import ZoneInfo

from backend import db
from backend.pipeline import fetch, imgw, imgw_archiv, load, parse, run
from backend.pipeline.imgw_archiv import Souhrn
from backend.pipeline.parse import ChybaFormatu, rozeber_imgw, rozeber_metadata
from tests.server_chmu import ServerCHMU, bez_predpovedi_imgw
from tests.test_imgw import CHALUPKI, SIENIAWKA, ciselnik, obal_imgw, zaznam_imgw
from tests.test_parse import obal_metadat, vzorek_metadata_stanic

UTC = timezone.utc
VARSAVA = ZoneInfo("Europe/Warsaw")
CIZI = "150190130"   # stanice mimo seznam (Wisła)
STANICE = {CHALUPKI, SIENIAWKA}
TED = datetime(2026, 12, 21, 17, 0, tzinfo=UTC)


def historicky_ciselnik():
    return obal_metadat("TSCON_ID,TSCON_DS,UNIT_ID,UNIT_DS", [
        ["HD", "Průměrné denní vodní stavy", "CM", "cm"],
        ["QD", "Průměrné denní průtoky", "M3_S", "m3/s"],
        ["TD", "Průměrné denní teploty vody", "0C", "°C"],
    ], vytvoreno="2025-02-13T08:10:01Z")


def zip_bajty(soubory: dict) -> bytes:
    vystup = io.BytesIO()
    with zipfile.ZipFile(vystup, "w", compression=zipfile.ZIP_DEFLATED) as archiv:
        for jmeno, obsah in soubory.items():
            archiv.writestr(jmeno, obsah)
    return vystup.getvalue()


def telemetrie(radky: dict, rok=2026, mesic=11) -> bytes:
    return zip_bajty({f"{kod}_{rok}_{mesic:02d}.csv": "".join(radek + "\r\n" for radek in seznam).encode("ascii")
                      for kod, seznam in radky.items()})


# denní soubory v různých formátech IMGW (kódování, oddělovače, uvozovky)

def radek_2022(cislo, rok, poradi, den, h, q, t, kalendarni, nazev="CHAŁUPKI"):
    return f'" {cislo}","{nazev}","Odra (1)","{rok}","{poradi:02d}","{den:02d}",{h},{q},{t},"{kalendarni:02d}"'


def radek_2025(cislo, rok, poradi, den, h, q, t, kalendarni, nazev="CHAŁUPKI"):
    return f'"{cislo}",{nazev},Odra (1),"{rok}","{poradi:02d}","{den:02d}",{h},{q},{t},"{kalendarni:02d}"'


def radek_2024(cislo, rok, poradi, den, h, q, t, kalendarni, nazev="CHAŁUPKI"):
    vnitrek = f'{cislo},{nazev},Odra (1),"{rok}","{poradi:02d}","{den:02d}",{h},{q},{t},"{kalendarni:02d}"'
    return '"' + vnitrek.replace('"', '""') + '"'


def radek_2023(cislo, rok, poradi, den, h, q, t, kalendarni, nazev="CHAŁUPKI"):
    return f"{cislo};{nazev};Odra (1);{rok};{poradi:02d};{den:02d};{h};{q};{t};{kalendarni:02d}"


def denni(jmeno: str, radky: list, kodovani="cp1250", bom=False) -> bytes:
    text = "".join(radek + "\r\n" for radek in radky).encode(kodovani)
    return zip_bajty({jmeno.removesuffix(".zip") + ".csv": (b"\xef\xbb\xbf" if bom else b"") + text})


# ledové jevy (zjaw) pro ročníky <= 2022, 2023, 2024 a 2025 (mies sdílí radek_2022 až radek_2025)

def jev_2022(cislo, rok, poradi, den, tloustka, kod, podil, zarustani):
    return (f'" {cislo}","CHAŁUPKI","Odra (1)","{rok}","{poradi:02d}","{den:02d}",{tloustka},"{kod}","{podil}",'
            f'"{zarustani}"')


def jev_2023(cislo, rok, poradi, den, tloustka, kod, podil, zarustani):
    return f"{cislo};CHAŁUPKI;Odra (1);{rok};{poradi:02d};{den:02d};{tloustka};{kod};{podil};{zarustani}"


def jev_2024(cislo, rok, poradi, den, tloustka, kod, podil, zarustani):
    vnitrek = (f'{cislo},CHAŁUPKI,Odra (1),"{rok}","{poradi:02d}","{den:02d}",{tloustka},"{kod}","{podil}",'
               f'"{zarustani}"')
    return '"' + vnitrek.replace('"', '""') + '"'


def jev_2025(cislo, rok, poradi, den, tloustka, kod, podil, zarustani):
    return ",".join([f'"{cislo}"', "CHAŁUPKI", "Odra (1)", f'"{rok}"', f'"{poradi:02d}"', f'"{den:02d}"', str(tloustka)]
                    + [f'"{pole}"' if pole else "" for pole in (kod, podil, zarustani)])


# půlroční a roční charakteristiky (polr) s různým počtem polí výskytu od/do podle ročníku

def _pole_vyskytu(text, poli, uvozovky):
    casti = text.split(",") if text else []
    casti += [""] * (poli - len(casti))
    return [f'"{cast}"' if uvozovky else cast for cast in casti]


def polr_2022(cislo, rok, obdobi, velicina, extrem, hodnota, od="", do=""):
    return ",".join([f'" {cislo}"', '"CHAŁUPKI"', '"Odra (1)"', f'"{rok}"', f'"{obdobi}"', f'"{velicina}"',
                     f'"{extrem}"', hodnota] + _pole_vyskytu(od, 4, True) + _pole_vyskytu(do, 4, True))


def polr_2023(cislo, rok, obdobi, velicina, extrem, hodnota, od="", do="", poli_do=6):
    return ";".join([cislo, "CHAŁUPKI", "Odra (1)", str(rok), str(obdobi), velicina, str(extrem), hodnota]
                    + _pole_vyskytu(od, 6, False) + _pole_vyskytu(do, poli_do, False))


def polr_2025(cislo, rok, obdobi, velicina, extrem, hodnota, od="", do="", nazev="CHAŁUPKI"):
    vyskyt = _pole_vyskytu(od, 5, False) + _pole_vyskytu(do, 5, False)
    return ",".join([f'"{cislo}"', nazev, "Odra (1)", f'"{rok}"', f'"{obdobi}"', velicina, f'"{extrem}"', hodnota]
                    + [f'"{pole}"' if pole else "" for pole in vyskyt])


HLAVICKA_POLR_2024 = ('"pskdszs","psnzwp","kdnrzk","plrokh","plwskp","plrdzw","plwskex","plwlks","plrkklod","plmcod",'
                      '"pldzod","plggod","plmmod","plrkkldo","plmcdo","pldzdo","plggdo","plmmdo"')


class SeSouborem(unittest.TestCase):

    def setUp(self):
        slozka = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(slozka.cleanup)
        self.slozka = slozka.name

    def uloz(self, jmeno: str, data: bytes) -> str:
        cesta = os.path.join(self.slozka, jmeno)
        with open(cesta, "wb") as soubor:
            soubor.write(data)
        return cesta


# Hydrologické roky a jména souborů

class TestHydrologickeRoky(unittest.TestCase):

    def test_hydrologicky_rok(self):
        self.assertEqual(imgw_archiv.hydrologicky_rok(date(2026, 10, 31)), 2026)
        self.assertEqual(imgw_archiv.hydrologicky_rok(date(2026, 11, 1)), 2027)
        self.assertEqual(imgw_archiv.hydrologicky_rok(date(2026, 12, 21)), 2027)
        self.assertEqual(imgw_archiv.hydrologicky_rok(date(2027, 1, 1)), 2027)

    def test_mesice_roku(self):
        self.assertEqual(imgw_archiv.kalendarni_mesic(2025, 1), (2024, 11))
        self.assertEqual(imgw_archiv.kalendarni_mesic(2025, 2), (2024, 12))
        self.assertEqual(imgw_archiv.kalendarni_mesic(2025, 3), (2025, 1))
        self.assertEqual(imgw_archiv.kalendarni_mesic(2025, 12), (2025, 10))
        self.assertEqual(imgw_archiv.mesice_roku(2025)[:3], [(2024, 11), (2024, 12), (2025, 1)])
        self.assertEqual(len(imgw_archiv.mesice_roku(2025)), 12)
        self.assertEqual(imgw_archiv.popis_roku(2025), "hydrologický rok 2025 (1. 11. 2024 až 31. 10. 2025)")

    def test_roky_z_textu(self):
        self.assertEqual(imgw_archiv.roky("2025"), (2025, 2025))
        self.assertEqual(imgw_archiv.roky("1991-2025"), (1991, 2025))
        self.assertEqual(imgw_archiv.roky(" 1991 - 2025 "), (1991, 2025))
        for spatne in ("25", "2025/2026", "2025-", "dva", "", "2026-2025"):
            with self.subTest(spatne), self.assertRaises(ValueError):
                imgw_archiv.roky(spatne)

    def test_obdobi_souboru(self):
        self.assertEqual(imgw_archiv.obdobi_souboru("codz_2025.zip"), ("2024-11-01T00:00:00Z", "2025-11-01T00:00:00Z"))
        self.assertEqual(imgw_archiv.obdobi_souboru("codz_2022_02.zip"), ("2021-12-01T00:00:00Z", "2022-01-01T00:00:00Z"))
        self.assertEqual(imgw_archiv.obdobi_souboru("Hydro_2026-12.zip"), ("2026-12-01T00:00:00Z", "2027-01-01T00:00:00Z"))
        with self.assertRaises(ChybaFormatu):
            imgw_archiv.obdobi_souboru("codz_2022_13.zip")

    def test_druh_podle_jmena(self):
        self.assertEqual(parse.druh_archivu_imgw("data/raw/imgw/archiv/denni/2025/codz_2025.zip"), "imgw_denni")
        self.assertEqual(parse.druh_archivu_imgw("C:\\data\\codz_2022_01.zip"), "imgw_denni")
        self.assertEqual(parse.druh_archivu_imgw("Hydro_2026-11.zip"), "imgw_telemetrie")
        self.assertEqual(parse.druh_archivu_imgw("zjaw_2025.zip"), "imgw_jevy")
        self.assertEqual(parse.druh_archivu_imgw("MIES_1951.ZIP"), "imgw_mesicni")
        self.assertEqual(parse.druh_archivu_imgw("polr_Q_2025.zip"), "imgw_polrocni")
        for jine in ("zjaw_2025.csv", "polr_X_2025.zip", "polr_2025.zip", "codz_2025.csv", "20261010T120500Z.json.zip",
                     "Hydro_2026-11.zip.part"):
            self.assertIsNone(parse.druh_archivu_imgw(jine), jine)
        self.assertEqual(parse.druh_souboru("Hydro_2026-11.zip"), "imgw_telemetrie")   # soubor se neotevírá
        with self.assertRaises(ChybaFormatu) as chyba:
            parse.precti("codz_2025.zip")
        self.assertIn("python -m backend.pipeline.load", str(chyba.exception))

    def test_slozka_je_hydrologicky_rok(self):
        s = run.slozky("data")
        self.assertEqual(imgw_archiv.cesta_telemetrie(s, 2026, 10),
                         os.path.join("data", "raw", "imgw", "archiv", "telemetrie", "2026", "Hydro_2026-10.zip"))
        self.assertEqual(imgw_archiv.cesta_telemetrie(s, 2026, 11),
                         os.path.join("data", "raw", "imgw", "archiv", "telemetrie", "2027", "Hydro_2026-11.zip"))
        self.assertEqual(imgw_archiv.cesta_denni(s, 2025, "codz_2025.zip"),
                         os.path.join("data", "raw", "imgw", "archiv", "denni", "2025", "codz_2025.zip"))
        self.assertEqual(imgw_archiv.cesta_rocni(s, imgw_archiv.POLROCNI, 2025, "polr_H_2025.zip"),
                         os.path.join("data", "raw", "imgw", "archiv", "polrocni", "2025", "polr_H_2025.zip"))

    def test_rok_rocniho_souboru(self):
        for jmeno, rok in (("codz_2025.zip", 2025), ("codz_2022_01.zip", 2022), ("zjaw_1951.zip", 1951),
                           ("mies_2024.zip", 2024), ("polr_T_2023.zip", 2023), ("Hydro_2026-11.zip", None),
                           ("codz_2022_13.zip", None), ("polr_info.txt", None)):
            self.assertEqual(imgw_archiv.rok_rocniho_souboru(jmeno), rok, jmeno)

    def test_kdy_je_mesic_vydany(self):
        self.assertFalse(imgw_archiv.je_vydany((2026, 11), datetime(2026, 12, 9, 23, 59, tzinfo=UTC)))
        self.assertTrue(imgw_archiv.je_vydany((2026, 11), datetime(2026, 12, 10, tzinfo=UTC)))
        self.assertTrue(imgw_archiv.je_vydany((2026, 12), datetime(2027, 1, 10, tzinfo=UTC)))
        self.assertEqual(imgw_archiv.posledni_skonceny(datetime(2027, 1, 5, tzinfo=UTC)), (2026, 12))
        self.assertEqual(imgw_archiv.posledni_skonceny(TED), (2026, 11))


# Čtení telemetrie

class TestTelemetrie(SeSouborem):

    def precti(self, data: bytes, jmeno="Hydro_2026-11.zip", stanice=STANICE):
        souhrn = Souhrn(jmeno)
        return list(imgw_archiv.mereni_telemetrie(self.uloz(jmeno, data), stanice, souhrn)), souhrn

    def test_novy_tvar(self):
        mereni, souhrn = self.precti(telemetrie({
            "B00020S": [f"{CHALUPKI};B00020S;2026-11-01 00:00;82.0", f"{CHALUPKI};B00020S;2026-11-01 00:10;83.5",
                        f"{CIZI};B00020S;2026-11-01 00:00;120.0"],
            "B00050S": [f"{SIENIAWKA};B00050S;2026-11-30 23:50;11.6"],
            "B00100S": [f"{SIENIAWKA};B00100S;2026-11-01 00:00;9.0"],
        }))
        self.assertEqual(mereni, [
            ("IMGW-149180020", "H", "2026-11-01T00:00:00Z", 82.0),
            ("IMGW-149180020", "H", "2026-11-01T00:10:00Z", 83.5),
            ("IMGW-150140020", "Q", "2026-11-30T23:50:00Z", 11.6),
            ("IMGW-150140020", "TH", "2026-11-01T00:00:00Z", 9.0)])
        self.assertEqual(souhrn.cizich_radku, 1)
        self.assertEqual(dict(souhrn.hodnot), {"H": 2, "Q": 1, "TH": 1})
        self.assertEqual(souhrn.stanice, {"IMGW-149180020", "IMGW-150140020"})

    def test_starsi_tvar_s_carkou_a_strednikem_na_konci(self):
        mereni, souhrn = self.precti(telemetrie({
            "B00014A": [f"{CHALUPKI};B00014A;2008-01-16 10:20;82;"],
            "B00020S": [f"{CHALUPKI};B00020S;2008-01-01 06:00;122;", f"{CHALUPKI};B00020S;2008-01-01 06:10;125,55;"],
            "B00050S": [f"{CHALUPKI};B00050S;2008-01-01 06:00;1,59;"],
            "B00101A": [f"{CHALUPKI};B00101A;2008-01-01 06:00;0,4;"],
        }, rok=2008, mesic=1), jmeno="Hydro_2008-01.zip")
        self.assertEqual(mereni, [
            ("IMGW-149180020", "H", "2008-01-01T06:00:00Z", 122.0),
            ("IMGW-149180020", "H", "2008-01-01T06:10:00Z", 125.55),
            ("IMGW-149180020", "Q", "2008-01-01T06:00:00Z", 1.59),
            ("IMGW-149180020", "TH", "2008-01-01T06:00:00Z", 0.4)])
        # kontrolní odečty pozorovatele se nečtou
        self.assertEqual(set(souhrn.preskocene_kody), {"B00014A"})

    def test_teplota_od_pozorovatele_pred_automatickou(self):
        mereni, _ = self.precti(telemetrie({
            "B00100S": [f"{CHALUPKI};B00100S;2026-11-01 06:00;5.0"],
            "B00101A": [f"{CHALUPKI};B00101A;2026-11-01 06:00;4.0"],
            "B00020S": [f"{CHALUPKI};B00020S;2026-11-01 06:00;82.0"],
        }))
        self.assertEqual([(m[1], m[3]) for m in mereni], [("H", 82.0), ("TH", 4.0), ("TH", 5.0)])

    def test_prazdne_a_necitelne_hodnoty(self):
        with self.assertLogs(imgw_archiv.log, "WARNING") as zaznam:
            mereni, souhrn = self.precti(telemetrie({"B00020S": [
                f"{CHALUPKI};B00020S;2026-11-01 00:00;82.0", f"{CHALUPKI};B00020S;2026-11-01 00:10;",
                f"{CHALUPKI};B00020S;2026-11-01 00:20;---", f"{CHALUPKI};B00020S;2026-11-01 00:30;nan",
                f"{CHALUPKI};B00020S;2026-12-01 00:00;84.0"]}))
            souhrn.varuj()
        self.assertEqual([m[2] for m in mereni], ["2026-11-01T00:00:00Z", "2026-12-01T00:00:00Z"])
        self.assertEqual((souhrn.prazdnych, souhrn.necitelnych, souhrn.mimo_obdobi), (1, 2, 1))
        self.assertIn("hodnot, které nejsou číslo, se přeskočilo: 2 (149180020 2026-11-01T00:20:00Z: '---'",
                      zaznam.output[0])

    def test_bom_na_zacatku(self):
        data = zip_bajty({"B00020S_2026_11.csv": b"\xef\xbb\xbf" + f"{CHALUPKI};B00020S;2026-11-01 00:00;82.0\r\n"
                          .encode("ascii")})
        mereni, _ = self.precti(data)
        self.assertEqual(len(mereni), 1)

    def test_spatny_radek_nase_stanice(self):
        for radek, ocekavano in ((f"{CHALUPKI};B00020S;2026-11-01 00:00", "nemá tvar"),
                                 (f"{CHALUPKI};B00050S;2026-11-01 00:00;5.0", "nemá tvar"),
                                 (f"{CHALUPKI};B00020S;1.11.2026 00:00;82", "nemá tvar RRRR-MM-DD HH:MM"),
                                 (f"{CHALUPKI};B00020S;2026-11-31 00:00;82", "datum 2026-11-31 neexistuje"),
                                 (f"{CHALUPKI};B00020S;2026-11-01 24:00;82", "neexistuje")):
            with self.subTest(radek), self.assertRaises(ChybaFormatu) as chyba:
                self.precti(telemetrie({"B00020S": [radek]}))
            self.assertIn(ocekavano, str(chyba.exception))
            self.assertIn("Hydro_2026-11.zip, B00020S_2026_11.csv, řádek č. 1", str(chyba.exception))

    def test_cizi_stanice_se_nekontroluji(self):
        mereni, souhrn = self.precti(telemetrie({"B00020S": [f"{CIZI};cokoli", "", f"{CHALUPKI};B00020S;2026-11-01 00:00;1"]}))
        self.assertEqual(len(mereni), 1)
        self.assertEqual(souhrn.cizich_radku, 1)

    def test_hlavicka_a_zmenene_sloupce(self):
        mereni, souhrn = self.precti(telemetrie({"B00020S": [
            "Kod stacji;Kod parametru;Data;Wartosc", f"{CHALUPKI};B00020S;2026-11-01 00:00;82.0"]}))
        self.assertEqual((len(mereni), souhrn.cizich_radku), (1, 1))
        # číslo stanice ve druhém sloupci: bez kontroly by se potichu nezapsalo nic
        with self.assertRaises(ChybaFormatu) as chyba:
            self.precti(telemetrie({"B00020S": [f"B00020S;{CHALUPKI};2026-11-01 00:00;82.0",
                                                f"B00020S;{CHALUPKI};2026-11-01 00:10;82.0"]}))
        self.assertIn("B00020S_2026_11.csv, řádek č. 2: první pole 'B00020S' není číslo stanice", str(chyba.exception))

    def test_poskozeny_zip(self):
        data = telemetrie({"B00020S": [f"{CHALUPKI};B00020S;2026-11-01 00:00;82.0"]})
        with self.assertRaises(ChybaFormatu) as chyba:
            self.precti(data[:len(data) // 2])
        self.assertIn("soubor ZIP je poškozený nebo neúplný", str(chyba.exception))

    def test_archiv_bez_znamych_souboru(self):
        with self.assertRaises(ChybaFormatu) as chyba:
            self.precti(zip_bajty({"B00300S_2026_11.csv": b"x"}))
        self.assertIn("není žádný soubor s vodním stavem, průtokem ani teplotou vody", str(chyba.exception))

    def test_spatne_jmeno(self):
        with self.assertRaises(ChybaFormatu):
            self.precti(telemetrie({"B00020S": []}), jmeno="Hydro_2026-13.zip")


# Čtení denních dat

class TestDenni(SeSouborem):

    def precti(self, data: bytes, jmeno="codz_2025.zip", stanice=STANICE):
        souhrn = Souhrn(jmeno)
        return list(imgw_archiv.mereni_denni(self.uloz(jmeno, data), stanice, souhrn)), souhrn

    def test_vsechny_podoby_souboru(self):
        # stejná data ve čtyřech podobách, ve kterých je IMGW vydal
        for radek, kodovani, bom, chybi in ((radek_2022, "cp1250", False, (9999, "99999.999", "99.9")),
                                            (radek_2023, "utf-8", True, (9999, "99999.999", "99.9")),
                                            (radek_2024, "cp1250", False, ("", "", "")),
                                            (radek_2025, "cp1250", False, ("", "", "NULL"))):
            with self.subTest(radek.__name__):
                mereni, souhrn = self.precti(denni("codz_2025.zip", [
                    radek(CHALUPKI, 2025, 1, 1, 165, "21.400", "", 11),
                    radek(CHALUPKI, 2025, 1, 2, *chybi, 11),
                    radek(CIZI, 2025, 1, 1, 120, "1.000", "5.0", 11, nazev="WISŁA"),
                    radek(SIENIAWKA, 2025, 3, 1, "-3", "11.600", "8.4", 1, nazev="SIENIAWKA"),
                ], kodovani=kodovani, bom=bom))
                self.assertEqual(mereni, [
                    ("IMGW-149180020", "HD", "2024-11-01T00:00:00Z", 165.0),
                    ("IMGW-149180020", "QD", "2024-11-01T00:00:00Z", 21.4),
                    ("IMGW-149180020", "TD", "2024-11-01T00:00:00Z", None),
                    ("IMGW-149180020", "HD", "2024-11-02T00:00:00Z", None),
                    ("IMGW-149180020", "QD", "2024-11-02T00:00:00Z", None),
                    ("IMGW-149180020", "TD", "2024-11-02T00:00:00Z", None),
                    ("IMGW-150140020", "HD", "2025-01-01T00:00:00Z", -3.0),
                    ("IMGW-150140020", "QD", "2025-01-01T00:00:00Z", 11.6),
                    ("IMGW-150140020", "TD", "2025-01-01T00:00:00Z", 8.4)])
                self.assertEqual(souhrn.cizich_radku, 1)
                self.assertEqual(souhrn.chybejicich, 4)

    def test_listopad_a_prosinec_jsou_v_predchozim_roce(self):
        mereni, _ = self.precti(denni("codz_2025.zip", [
            radek_2025(CHALUPKI, 2025, 2, 31, 160, "", "", 12),
            radek_2025(CHALUPKI, 2025, 3, 1, 161, "", "", 1),
            radek_2025(CHALUPKI, 2025, 12, 31, 162, "", "", 10)]))
        self.assertEqual([m[2] for m in mereni if m[1] == "HD"],
                         ["2024-12-31T00:00:00Z", "2025-01-01T00:00:00Z", "2025-10-31T00:00:00Z"])

    def test_mesicni_soubor(self):
        mereni, _ = self.precti(denni("codz_2022_02.zip", [radek_2022(CHALUPKI, 2022, 2, 15, 78, "60.100", "99.9", 12)]),
                                jmeno="codz_2022_02.zip")
        self.assertEqual(mereni[0], ("IMGW-149180020", "HD", "2021-12-15T00:00:00Z", 78.0))

    def test_jmeno_s_carkou_bez_uvozovek(self):
        radek = f"{CHALUPKI},CHAŁUPKI, DOLNÍ,Odra (1),2025,03,01,161,7.000,,01"
        mereni, _ = self.precti(denni("codz_2025.zip", [radek]))
        self.assertEqual(mereni[0], ("IMGW-149180020", "HD", "2025-01-01T00:00:00Z", 161.0))

    def test_nesedi_rok_mesic_nebo_kalendarni_mesic(self):
        for jmeno, radek, ocekavano in (
                ("codz_2025.zip", radek_2025(CHALUPKI, 2024, 1, 1, 1, "", "", 11), "hydrologický rok 2024 nesedí"),
                ("codz_2022_01.zip", radek_2022(CHALUPKI, 2022, 2, 1, 1, "", "", 12), "nesedí se jménem souboru"),
                ("codz_2025.zip", radek_2025(CHALUPKI, 2025, 13, 1, 1, "", "", 11), "roku 13 neexistuje"),
                ("codz_2025.zip", radek_2025(CHALUPKI, 2025, 1, 1, 1, "", "", 1), "kalendářní měsíc 1 neodpovídá"),
                ("codz_2025.zip", f'"{CHALUPKI}",CHAŁUPKI,Odra (1),"2025","x","01",165,,,"11"', "není celé číslo"),
                ("codz_2025.zip", f'"{CHALUPKI}",CHAŁUPKI,"2025","01","01",165,21.400,,"11"', "polí místo 10")):
            with self.subTest(ocekavano), self.assertRaises(ChybaFormatu) as chyba:
                self.precti(denni(jmeno, [radek]), jmeno=jmeno)
            self.assertIn(ocekavano, str(chyba.exception))

    def test_neplatny_den_a_opakovani_jen_varuji(self):
        with self.assertLogs(imgw_archiv.log, "WARNING") as zaznam:
            mereni, souhrn = self.precti(denni("codz_2025.zip", [
                radek_2025(CHALUPKI, 2025, 5, 30, 1, "", "", 3),   # 30. 3. existuje
                radek_2025(CHALUPKI, 2025, 4, 30, 1, "", "", 2),   # 30. 2. neexistuje
                radek_2025(CHALUPKI, 2025, 5, 30, 2, "", "", 3)]))
            souhrn.varuj()
        self.assertEqual([m[3] for m in mereni if m[1] == "HD"], [1.0, 2.0])
        self.assertIn("řádků s neexistujícím dnem se přeskočilo: 1 (stanice 149180020, 30. 2. 2025)", zaznam.output[0])
        self.assertIn("stanice a den jsou v souboru víckrát: 1, platí poslední řádek", zaznam.output[1])

    def test_necitelna_hodnota_se_preskoci(self):
        with self.assertLogs(imgw_archiv.log, "WARNING"):
            mereni, souhrn = self.precti(denni("codz_2025.zip", [radek_2025(CHALUPKI, 2025, 1, 1, "abc", "1.5", "inf", 11)]))
            souhrn.varuj()
        self.assertEqual(mereni, [("IMGW-149180020", "QD", "2024-11-01T00:00:00Z", 1.5)])
        self.assertEqual(souhrn.necitelnych, 2)

    def test_hlavicka_a_zmenene_sloupce(self):
        # IMGW v červenci 2026 krátce vydal opravené soubory z roku 1997 s hlavičkou
        for hlavicka in ("PSKDSZS,PSNZWP,KDNRZK,COROKH,COMSCH,CODZIEN,COSTAN,COPRZP,COPTMP,COMSCK",
                         '"Kod stacji","Nazwa stacji","Rzeka"'):
            with self.subTest(hlavicka):
                mereni, souhrn = self.precti(denni("codz_2025.zip", [
                    hlavicka, radek_2025(CHALUPKI, 2025, 1, 1, 165, "", "", 11)]))
                self.assertEqual(mereni[0], ("IMGW-149180020", "HD", "2024-11-01T00:00:00Z", 165.0))
                self.assertEqual(souhrn.cizich_radku, 1)
        with self.assertRaises(ChybaFormatu) as chyba:
            self.precti(denni("codz_2025.zip", [radek_2025(CHALUPKI, 2025, 1, 1, 165, "", "", 11),
                                                f'CHAŁUPKI,"{CHALUPKI}",Odra (1),"2025","01","02",166,,,"11"']))
        self.assertIn("codz_2025.zip, řádek č. 2: první pole 'CHAŁUPKI' není číslo stanice", str(chyba.exception))

    def test_bom_uprostred_souboru_a_ojedinele_vadne_id(self):
        # některé měsíční archivy telemetrie a denních dat mají UTF-8 BOM uprostřed souboru nebo ojedinělý rozbitý řádek
        platne = [radek_2025(CIZI, 2025, 1, (den % 28) + 1, 100, "", "", 11) for den in range(25)]
        radky = [platne[0], "\ufeff" + radek_2025(CHALUPKI, 2025, 1, 2, 165, "21.400", "", 11)] + platne[1:] + [
            'rozbity-radek,CHAŁUPKI,Odra (1),"2025","01","03",166,,,"11"']
        with self.assertLogs(imgw_archiv.log, "WARNING") as zaznam:
            mereni, souhrn = self.precti(denni("codz_2025.zip", radky, kodovani="utf-8"))
            souhrn.varuj()
        self.assertEqual(mereni, [("IMGW-149180020", "HD", "2024-11-02T00:00:00Z", 165.0),
                                  ("IMGW-149180020", "QD", "2024-11-02T00:00:00Z", 21.4),
                                  ("IMGW-149180020", "TD", "2024-11-02T00:00:00Z", None)])
        self.assertEqual(souhrn.vadnych_id, 1)
        self.assertIn("poškozeným číslem stanice", "\n".join(zaznam.output))

    def test_duplicitni_den_s_prazdnym_prvnim_radkem_nesmaze_platnou_hodnotu(self):
        spojeni = db.pripoj(":memory:")
        self.addCleanup(spojeni.close)
        ciselnik(spojeni)
        load.zapis_ciselniku(spojeni, rozeber_metadata(historicky_ciselnik()))
        load.zapis(spojeni, rozeber_imgw(obal_imgw(zaznam_imgw(CHALUPKI))))
        data = denni("codz_2025.zip", [
            radek_2025(CHALUPKI, 2025, 1, 1, 165, "", "", 11),
            radek_2025(CHALUPKI, 2025, 1, 1, 165, "21.400", "", 11),
        ])
        with self.assertLogs(imgw_archiv.log, "WARNING"):
            imgw_archiv.zapis_soubor(spojeni, self.uloz("codz_2025.zip", data), STANICE, jmeno="codz_2025.zip")
        self.assertEqual(spojeni.execute(
            "SELECT tscon_id, value FROM observation WHERE station_id = ? AND ts = '2024-11-01T00:00:00Z' ORDER BY 1",
            ("IMGW-149180020",)).fetchall(), [("HD", 165.0), ("QD", 21.4)])

    def test_archiv_s_vice_soubory(self):
        with self.assertRaises(ChybaFormatu) as chyba:
            self.precti(zip_bajty({"codz_2025.csv": b"", "zjaw_2025.csv": b""}))
        self.assertIn("jeden soubor CSV", str(chyba.exception))


# Čtení ledových jevů, měsíčních, půlročních a ročních charakteristik

class TestJevy(SeSouborem):

    def precti(self, radky, jmeno="zjaw_2025.zip", stanice=STANICE):
        souhrn = Souhrn(jmeno)
        return list(imgw_archiv.jevy(self.uloz(jmeno, denni(jmeno, radky)), stanice, souhrn)), souhrn

    def test_podoby_souboru(self):
        for podoba, radek in (("2022", jev_2022), ("2023", jev_2023), ("2024", jev_2024), ("2025", jev_2025)):
            with self.subTest(podoba):
                rok = int(podoba)
                jevy, souhrn = self.precti([
                    radek(CHALUPKI, rok, 3, 13, 12, "04", "9", ""),     # ledová pokrývka 13. 1., 12 cm, 90 %
                    radek(CHALUPKI, rok, 2, 31, 999, "01", "0", ""),    # 31. 12., tloušťka neměřena, podíl neuveden
                    radek(SIENIAWKA, rok, 9, 5, "", "", "", "010"),     # jen zarůstání (plovoucí rostliny)
                    radek(CIZI, rok, 3, 13, 0, "03", "5", "")], jmeno=f"zjaw_{podoba}.zip")
                self.assertEqual(jevy, [
                    ("IMGW-149180020", f"{rok}-01-13", 4, 9, 12.0, None),
                    ("IMGW-149180020", f"{rok - 1}-12-31", 1, None, None, None),
                    ("IMGW-150140020", f"{rok}-07-05", None, None, None, "010")])
                self.assertEqual(dict(souhrn.hodnot), {"led": 2, "zarůstání": 1})
                self.assertEqual(souhrn.cizich_radku, 1)

    def test_tloustka_podil_a_zarustani(self):
        with self.assertLogs(imgw_archiv.log, "WARNING"):
            jevy, souhrn = self.precti([
                jev_2025(CHALUPKI, 2025, 3, 1, "0", "04", "10", "000"),     # 0 cm = neměřeno, 100 %, bez rostlin
                jev_2025(CHALUPKI, 2025, 3, 2, "12.5", "43", "", "10"),     # kód zarůstání bez úvodní nuly
                jev_2025(CHALUPKI, 2025, 3, 3, "-4", "99", "11", "401"),    # nečitelná tloušťka, podíl i zarůstání
                jev_2025(CHALUPKI, 2025, 3, 4, "", "AB", "", ""),           # nečitelný kód a nic dalšího
                jev_2025(CHALUPKI, 2025, 3, 5, "", "", "", "000")])         # bez jevu i rostlin
            souhrn.varuj()
        self.assertEqual(jevy, [("IMGW-149180020", "2025-01-01", 4, 10, None, None),
                                ("IMGW-149180020", "2025-01-02", 43, None, 12.5, "010"),
                                ("IMGW-149180020", "2025-01-03", 99, None, None, None)])
        self.assertEqual(souhrn.necitelnych, 4)
        self.assertEqual(souhrn.prazdnych, 2)

    def test_neplatny_den_a_spatny_rok(self):
        with self.assertLogs(imgw_archiv.log, "WARNING") as zaznam:
            jevy, souhrn = self.precti([jev_2025(CHALUPKI, 2025, 4, 30, "", "04", "9", "")])   # 30. 2.
            souhrn.varuj()
        self.assertEqual(jevy, [])
        self.assertIn("řádků s neexistujícím dnem se přeskočilo: 1 (stanice 149180020, 30. 2. 2025)", zaznam.output[0])
        with self.assertRaises(ChybaFormatu) as chyba:
            self.precti([jev_2025(CHALUPKI, 2024, 3, 1, "", "04", "9", "")])
        self.assertIn("hydrologický rok 2024 nesedí se jménem souboru (2025)", str(chyba.exception))
        with self.assertRaises(ChybaFormatu) as chyba:
            self.precti([f'"{CHALUPKI}",CHAŁUPKI,"2025","03","01",,"04","9",'])
        self.assertIn("polí místo 10", str(chyba.exception))
        with self.assertRaises(ChybaFormatu):
            self.precti([], jmeno="zjaw_25.zip")


class TestMesicni(SeSouborem):

    def precti(self, radky, jmeno="mies_2025.zip", stanice=STANICE):
        souhrn = Souhrn(jmeno)
        return list(imgw_archiv.mesicni(self.uloz(jmeno, denni(jmeno, radky)), stanice, souhrn)), souhrn

    def test_podoby_souboru(self):
        # do roku 2023 chybějící hodnoty 9999, 99999.999 a 99.9, od roku 2024 prázdné pole nebo NULL
        for podoba, radek, (h, q, t) in (("2022", radek_2022, ("9999", "99999.999", "99.9")),
                                         ("2023", radek_2023, ("9999", "99999.999", "99.9")),
                                         ("2024", radek_2024, ("", "", "")),
                                         ("2025", radek_2025, ("", "NULL", ""))):
            with self.subTest(podoba):
                rok = int(podoba)
                hodnoty, souhrn = self.precti([
                    radek(CHALUPKI, rok, 1, 1, 156, "16.600", t, 11),      # listopad, minimum
                    radek(CHALUPKI, rok, 1, 3, h, "52.900", "8.2", 11),    # listopad, maximum
                    radek(SIENIAWKA, rok, 12, 2, -3, q, "9.5", 10),        # říjen, průměr
                    radek(CIZI, rok, 1, 1, 1, "1.000", "1.0", 11)], jmeno=f"mies_{podoba}.zip")
                self.assertEqual(hodnoty, [
                    ("IMGW-149180020", "H", rok, 1, 1, 156.0, None, None, None),
                    ("IMGW-149180020", "Q", rok, 1, 1, 16.6, None, None, None),
                    ("IMGW-149180020", "Q", rok, 1, 3, 52.9, None, None, None),
                    ("IMGW-149180020", "T", rok, 1, 3, 8.2, None, None, None),
                    ("IMGW-150140020", "H", rok, 12, 2, -3.0, None, None, None),
                    ("IMGW-150140020", "T", rok, 12, 2, 9.5, None, None, None)])
                self.assertEqual(souhrn.chybejicich, 3)
                self.assertEqual(dict(souhrn.hodnot), {"H": 2, "Q": 2, "T": 2})

    def test_nesedici_kalendarni_mesic(self):
        # v roce 2025 měl IMGW u jedné stanice řádky července s kalendářním měsícem srpen, bez hodnot
        with self.assertLogs(imgw_archiv.log, "WARNING") as zaznam:
            hodnoty, souhrn = self.precti([radek_2025(CHALUPKI, 2025, 9, 1, "", "", "", 7),
                                           radek_2025(CHALUPKI, 2025, 9, 1, "", "", "", 8),
                                           radek_2025(CHALUPKI, 2025, 9, 2, 160, "", "", 7)])
            souhrn.varuj()
        self.assertEqual(hodnoty, [("IMGW-149180020", "H", 2025, 9, 2, 160.0, None, None, None)])
        self.assertIn("kalendářní měsíc nesedí s měsícem hydrologického roku, se přeskočilo: 1 (stanice 149180020, "
                      "9. měsíc hydrologického roku a kalendářní měsíc 8)", zaznam.output[0])
        with self.assertRaises(ChybaFormatu) as chyba:
            self.precti([radek_2025(CHALUPKI, 2025, 9, 1, 150, "", "", 8), radek_2025(CHALUPKI, 2025, 9, 2, 160, "", "", 8)])
        self.assertIn("u 2 řádků z 2, sloupce se nejspíš změnily", str(chyba.exception))

    def test_neznamy_ukazatel_extremu(self):
        with self.assertRaises(ChybaFormatu) as chyba:
            self.precti([radek_2025(CHALUPKI, 2025, 1, 4, 150, "", "", 11)])
        self.assertIn("ukazatel extrému 4 není 1, 2 ani 3", str(chyba.exception))


class TestPolrocni(SeSouborem):

    def precti(self, radky, jmeno="polr_H_2025.zip", stanice=STANICE):
        souhrn = Souhrn(jmeno)
        return list(imgw_archiv.polrocni(self.uloz(jmeno, denni(jmeno, radky)), stanice, souhrn)), souhrn

    def test_podoby_souboru(self):
        for podoba, radek, hlavicka in (("2022", polr_2022, []), ("2023", polr_2023, []),
                                        ("2024", polr_2025, [HLAVICKA_POLR_2024]), ("2025", polr_2025, [])):
            with self.subTest(podoba):
                rok = int(podoba)
                vysledek, souhrn = self.precti(hlavicka + [
                    radek(CHALUPKI, rok, 13, "H", 1, "135.000", f"{rok - 1},12,20", f"{rok - 1},12,20"),
                    radek(CHALUPKI, rok, 13, "H", 2, "188.000"),
                    # maximum nastalo dvakrát, IMGW uvádí každý výskyt na zvláštním řádku
                    radek(CHALUPKI, rok, 14, "H", 3, "650.000", f"{rok},05,17,15", f"{rok},05,17,15"),
                    radek(CHALUPKI, rok, 14, "H", 3, "650.000", f"{rok},05,17,18", f"{rok},05,18,02"),
                    radek(CIZI, rok, 13, "H", 1, "10.000", f"{rok},01,01", f"{rok},01,01")], jmeno=f"polr_H_{podoba}.zip")
                self.assertEqual(vysledek, [
                    ("IMGW-149180020", "H", rok, 13, 1, 135.0, f"{rok - 1}-12-20", f"{rok - 1}-12-20", 1),
                    ("IMGW-149180020", "H", rok, 13, 2, 188.0, None, None, None),
                    ("IMGW-149180020", "H", rok, 14, 3, 650.0, f"{rok}-05-17 15:00", f"{rok}-05-18 02:00", 2)])
                self.assertEqual(souhrn.cizich_radku, 1 + len(hlavicka))

    def test_kratke_pole_do_v_roce_2023(self):
        # v roce 2023 má soubor průtoků v poli do 5 polí a soubor teplot jen 3 (rok, měsíc, den)
        for velicina, poli_do in (("Q", 5), ("T", 3)):
            with self.subTest(velicina):
                vysledek, _ = self.precti([polr_2023(CHALUPKI, 2023, 14, velicina, 1, "10.300", "2023,10,24",
                                                     "2023,10,26", poli_do=poli_do)], jmeno=f"polr_{velicina}_2023.zip")
                self.assertEqual(vysledek, [("IMGW-149180020", velicina, 2023, 14, 1, 10.3, "2023-10-24", "2023-10-26", 1)])

    def test_rok_navic_v_roce_1997(self):
        # soubory polr_H_1997 a polr_Q_1997 mají před výskytem navíc sloupec s hydrologickým rokem
        def polr_1997(cislo, obdobi, extrem, hodnota, vyskyt):
            return ",".join([f'"{cislo}"', "CHAŁUPKI", "Odra (1)", '"1997"', f'"{obdobi}"', "H", f'"{extrem}"',
                             hodnota, vyskyt])

        vysledek, souhrn = self.precti([
            polr_1997(CHALUPKI, 13, 1, "139.000", '"1997","1997","02","03",,"1997","02","03",'),
            polr_1997(CHALUPKI, 13, 2, "191.000", '"1997",,,,,,,,'),
            polr_1997(CHALUPKI, 13, 3, "394.000", '"1997","1996","11","15","05","1996","11","15","07"'),
            polr_1997(CHALUPKI, 14, 3, "705.000", '"1997","1997","07","08","12","1997","07","08","15"'),
            polr_1997(SIENIAWKA, 13, 1, "100.000", '"1997",,,,,,,,')], jmeno="polr_H_1997.zip")   # výskyt neuveden
        self.assertEqual(vysledek, [
            ("IMGW-149180020", "H", 1997, 13, 1, 139.0, "1997-02-03", "1997-02-03", 1),
            ("IMGW-149180020", "H", 1997, 13, 2, 191.0, None, None, None),
            ("IMGW-149180020", "H", 1997, 13, 3, 394.0, "1996-11-15 05:00", "1996-11-15 07:00", 1),
            ("IMGW-149180020", "H", 1997, 14, 3, 705.0, "1997-07-08 12:00", "1997-07-08 15:00", 1),
            (f"IMGW-{SIENIAWKA}", "H", 1997, 13, 1, 100.0, None, None, 1)])
        self.assertEqual(souhrn.necitelnych, 0)

    def test_jen_mesic_vyskytu_a_chybejici_hodnota(self):
        vysledek, souhrn = self.precti([
            polr_2025(CHALUPKI, 2025, 14, "H", 1, "113.000", "2025,05", "2025,07"),   # u některých stanic jen měsíce
            polr_2025(CHALUPKI, 2025, 13, "H", 1, ""),                                # chybí (od roku 2024 prázdné)
            polr_2025(CHALUPKI, 2025, 13, "H", 3, "99999.999"),                       # chybí (do roku 2023)
            polr_2025(CHALUPKI, 2025, 15, "H", 2, "208.000")])                        # za celý rok jen průměr
        self.assertEqual(vysledek, [("IMGW-149180020", "H", 2025, 14, 1, 113.0, "2025-05", "2025-07", 1),
                                    ("IMGW-149180020", "H", 2025, 15, 2, 208.0, None, None, None)])
        self.assertEqual(souhrn.chybejicich, 2)

    def test_jmeno_s_carkou_jina_velicina_a_rok(self):
        vysledek, _ = self.precti([polr_2025(CHALUPKI, 2025, 13, "H", 3, "420.000", "2024,11,12,04,00",
                                             "2024,11,12,04,00", nazev="CHAŁUPKI, DOLNÍ")])
        self.assertEqual(vysledek[0][5:], (420.0, "2024-11-12 04:00", "2024-11-12 04:00", 1))
        with self.assertRaises(ChybaFormatu) as chyba:
            self.precti([polr_2025(CHALUPKI, 2025, 13, "Q", 3, "420.000")])
        self.assertIn("v řádku není veličina H", str(chyba.exception))
        with self.assertRaises(ChybaFormatu) as chyba:
            self.precti([polr_2025(CHALUPKI, 2024, 13, "H", 3, "420.000")])
        self.assertIn("hydrologický rok 2024 nesedí se jménem souboru (2025)", str(chyba.exception))

    def test_opakovany_extrem_s_jinou_hodnotou_a_necitelny_vyskyt(self):
        with self.assertLogs(imgw_archiv.log, "WARNING") as zaznam:
            vysledek, souhrn = self.precti([
                polr_2025(CHALUPKI, 2025, 13, "H", 3, "420.000", "2024,11,12", "2024,11,12"),
                polr_2025(CHALUPKI, 2025, 13, "H", 3, "421.000", "2024,11,13", "2024,11,13"),
                polr_2025(CHALUPKI, 2025, 14, "H", 3, "300.000", "2025,02,30", "2025,02,30")])
            souhrn.varuj()
        self.assertEqual(vysledek, [("IMGW-149180020", "H", 2025, 13, 3, 420.0, "2024-11-12", "2024-11-12", 1),
                                    ("IMGW-149180020", "H", 2025, 14, 3, 300.0, None, None, 1)])
        self.assertEqual(souhrn.necitelnych, 2)
        self.assertIn("extrém je v souboru víckrát s různou hodnotou: 1, platí první řádek", "\n".join(zaznam.output))


# Zápis do databáze

class TestZapis(SeSouborem):

    def setUp(self):
        super().setUp()
        self.spojeni = db.pripoj(":memory:")
        self.addCleanup(self.spojeni.close)
        ciselnik(self.spojeni)
        load.zapis_ciselniku(self.spojeni, rozeber_metadata(historicky_ciselnik()))
        load.zapis(self.spojeni, rozeber_imgw(obal_imgw(zaznam_imgw(CHALUPKI), zaznam_imgw(SIENIAWKA))))

    def zapis(self, jmeno, data, stanice=STANICE):
        return imgw_archiv.zapis_soubor(self.spojeni, self.uloz(jmeno + ".part", data), stanice, jmeno=jmeno)

    def hodnoty(self, ukazatel):
        return self.spojeni.execute("SELECT station_id, ts, value FROM observation WHERE tscon_id = ? ORDER BY 1, 2",
                                    (ukazatel,)).fetchall()

    def test_denni_data(self):
        hlaseni = self.zapis("codz_2025.zip", denni("codz_2025.zip", [
            radek_2025(CHALUPKI, 2025, 1, 1, 165, "21.400", "", 11),
            radek_2025(SIENIAWKA, 2025, 1, 1, 92, "", "8.4", 11),
            radek_2025(CIZI, 2025, 1, 1, 120, "1.000", "5.0", 11)]))
        self.assertEqual(hlaseni, "stanic ze seznamu: 2, hodnot: HD 2, QD 1, TD 1 (nových: 4)")
        self.assertEqual(self.hodnoty("HD"), [("IMGW-149180020", "2024-11-01T00:00:00Z", 165.0),
                                              ("IMGW-150140020", "2024-11-01T00:00:00Z", 92.0)])
        # podruhé se nic nového nezapíše
        self.assertEqual(self.zapis("codz_2025.zip", denni("codz_2025.zip", [
            radek_2025(CHALUPKI, 2025, 1, 1, 165, "21.400", "", 11)])),
            "stanic ze seznamu: 1, hodnot: HD 1, QD 1 (nových: 0)")

    def test_hodnota_stazena_imgw_se_smaze(self):
        # 9. měsíc hydrologického roku je červenec
        self.zapis("codz_1997_09.zip", denni("codz_1997_09.zip", [radek_2022(CHALUPKI, 1997, 9, 7, 600, "2100.000", "99.9", 7)]))
        hlaseni = self.zapis("codz_1997_09.zip", denni("codz_1997_09.zip", [radek_2022(CHALUPKI, 1997, 9, 7, 600, "99999.999", "99.9", 7)]))
        self.assertEqual(hlaseni, "stanic ze seznamu: 1, hodnot: HD 1 (nových: 0), hodnot, které IMGW už neuvádí, "
                                  "smazáno: 1")
        self.assertEqual(self.hodnoty("QD"), [])
        self.assertEqual(self.hodnoty("HD"), [("IMGW-149180020", "1997-07-07T00:00:00Z", 600.0)])

    def test_telemetrie_doplni_api(self):
        # API už má hodnotu v 11:20, archiv ji potvrdí a doplní desetiminutové hodnoty mezi
        hlaseni = self.zapis("Hydro_2026-10.zip", telemetrie({"B00020S": [
            f"{CHALUPKI};B00020S;2026-10-10 11:10;142.0", f"{CHALUPKI};B00020S;2026-10-10 11:20;143.0",
            f"{CHALUPKI};B00020S;2026-10-10 11:30;144.0"]}, mesic=10))
        self.assertEqual(hlaseni, "stanic ze seznamu: 1, hodnot: H 3 (nových: 2)")
        self.assertEqual([hodnota for stanice, _, hodnota in self.hodnoty("H") if stanice == "IMGW-149180020"],
                         [142.0, 143.0, 144.0])

    def test_zapisi_se_jen_zadane_stanice(self):
        self.zapis("Hydro_2026-11.zip", telemetrie({"B00020S": [
            f"{CHALUPKI};B00020S;2026-11-01 00:00;82.0", f"{SIENIAWKA};B00020S;2026-11-01 00:00;92.0"]}),
            stanice={SIENIAWKA})
        self.assertEqual(self.hodnoty("H")[-1], ("IMGW-150140020", "2026-11-01T00:00:00Z", 92.0))
        self.assertNotIn(("IMGW-149180020", "2026-11-01T00:00:00Z", 82.0), self.hodnoty("H"))

    def test_bez_dennich_ukazatelu(self):
        self.spojeni.execute("DELETE FROM indicator WHERE tscon_id IN ('QD', 'TD')")
        with self.assertRaises(load.NesouladSDatabazi) as chyba:
            self.zapis("codz_2025.zip", denni("codz_2025.zip", [radek_2025(CHALUPKI, 2025, 1, 1, 165, "", "", 11)]))
        self.assertIn("ukazatel QD není v číselníku ukazatelů; ukazatel TD není v číselníku ukazatelů", str(chyba.exception))
        self.assertIn("historickém číselníku ČHMÚ", str(chyba.exception))
        self.assertEqual(self.hodnoty("HD"), [])

    def jevy(self):
        return self.spojeni.execute("SELECT station_id, day, ice_code, ice_share, ice_cm, overgrowth FROM phenomenon_imgw "
                                    "ORDER BY 1, 2").fetchall()

    def obdobi(self):
        return self.spojeni.execute("SELECT station_id, quantity, hydro_year, period, stat, value, occurred_from, "
                                    "occurrences FROM period_imgw ORDER BY 1, 2, 3, 4, 5").fetchall()

    def test_ledove_jevy(self):
        hlaseni = self.zapis("zjaw_2025.zip", denni("zjaw_2025.zip", [
            jev_2025(CHALUPKI, 2025, 3, 13, 12, "04", "9", ""),
            jev_2025(CHALUPKI, 2025, 3, 14, "", "04", "9", "101"),
            jev_2025(SIENIAWKA, 2025, 9, 5, "", "", "", "010"),
            jev_2025(CIZI, 2025, 3, 13, "", "03", "5", "")]))
        self.assertEqual(hlaseni, "stanic ze seznamu: 2, dní s ledovými jevy: 2, se zarůstáním koryta: 2 (nových: 3)")
        # jiný rok zůstane, opravený soubor nahradí celý rok stanic ze seznamu
        self.zapis("zjaw_2024.zip", denni("zjaw_2024.zip", [jev_2024(CHALUPKI, 2024, 3, 1, "", "01", "2", "000")]))
        hlaseni = self.zapis("zjaw_2025.zip", denni("zjaw_2025.zip", [jev_2025(CHALUPKI, 2025, 3, 13, 15, "04", "9", "")]))
        self.assertEqual(hlaseni, "stanic ze seznamu: 1, dní s ledovými jevy: 1, se zarůstáním koryta: 0 (nových: 0), "
                                  "dní, které IMGW už neuvádí, smazáno: 2")
        self.assertEqual(self.jevy(), [("IMGW-149180020", "2024-01-01", 1, 2, None, None),
                                       ("IMGW-149180020", "2025-01-13", 4, 9, 15.0, None)])

    def test_mesicni_a_polrocni_charakteristiky(self):
        self.assertEqual(self.zapis("mies_2025.zip", denni("mies_2025.zip", [
            radek_2025(CHALUPKI, 2025, 1, 1, 156, "16.600", "", 11),
            radek_2025(CHALUPKI, 2025, 1, 3, 212, "52.900", "", 11)])),
            "stanic ze seznamu: 1, hodnot: H 2, Q 2 (nových: 4)")
        self.assertEqual(self.zapis("polr_H_2025.zip", denni("polr_H_2025.zip", [
            polr_2025(CHALUPKI, 2025, 13, "H", 3, "237.000", "2025,03,15,03,00", "2025,03,15,03,00"),
            polr_2025(CHALUPKI, 2025, 15, "H", 2, "179.000")])),
            "stanic ze seznamu: 1, hodnot: H 2 (nových: 2)")
        self.zapis("polr_Q_2025.zip", denni("polr_Q_2025.zip", [
            polr_2025(CHALUPKI, 2025, 13, "Q", 3, "52.900", "2025,03,15", "2025,03,15")]))
        # opravené půlroční vodní stavy nahradí jen vodní stavy, měsíční hodnoty a průtoky zůstanou
        self.assertEqual(self.zapis("polr_H_2025.zip", denni("polr_H_2025.zip", [
            polr_2025(CHALUPKI, 2025, 13, "H", 3, "238.000", "2025,03,15,03,10", "2025,03,15,03,10")])),
            "stanic ze seznamu: 1, hodnot: H 1 (nových: 0), hodnot, které IMGW už neuvádí, smazáno: 1")
        self.assertEqual(self.obdobi(), [
            ("IMGW-149180020", "H", 2025, 1, 1, 156.0, None, None),
            ("IMGW-149180020", "H", 2025, 1, 3, 212.0, None, None),
            ("IMGW-149180020", "H", 2025, 13, 3, 238.0, "2025-03-15 03:10", 1),
            ("IMGW-149180020", "Q", 2025, 1, 1, 16.6, None, None),
            ("IMGW-149180020", "Q", 2025, 1, 3, 52.9, None, None),
            ("IMGW-149180020", "Q", 2025, 13, 3, 52.9, "2025-03-15", 1)])

    def test_chyba_v_souboru_jevu_nic_nesmaze(self):
        self.zapis("zjaw_2025.zip", denni("zjaw_2025.zip", [jev_2025(CHALUPKI, 2025, 3, 13, 12, "04", "9", "")]))
        with self.assertRaises(ChybaFormatu):
            self.zapis("zjaw_2025.zip", denni("zjaw_2025.zip", [jev_2025(CHALUPKI, 2025, 3, 14, "", "04", "9", ""),
                                                                f'"{CHALUPKI}",CHAŁUPKI,Odra (1),"2025","x","01",,"04","9",']))
        self.assertEqual(self.jevy(), [("IMGW-149180020", "2025-01-13", 4, 9, 12.0, None)])

    def test_chyba_uprostred_souboru_nic_nezapise(self):
        with self.assertRaises(ChybaFormatu):
            self.zapis("Hydro_2026-11.zip", telemetrie({"B00020S": [
                f"{CHALUPKI};B00020S;2026-11-01 00:00;82.0", f"{CHALUPKI};B00020S;spatne"]}))
        self.assertEqual([radek for radek in self.hodnoty("H") if radek[1].startswith("2026-11")], [])


# Stahování proti lokálnímu serveru

def vypis_apache(polozky: dict, nadrazena="/data/") -> str:
    radky = ['<html><body><table>',
             f'<tr><td><a href="{nadrazena}">Parent Directory</a></td><td>&nbsp;</td></tr>']
    for jmeno, cas in sorted(polozky.items()):
        mistni = cas.astimezone(VARSAVA).strftime("%Y-%m-%d %H:%M")
        radky.append(f'<tr><td valign="top"><img src="/icons/compressed.gif" alt="[   ]"></td><td><a href="{jmeno}">'
                     f'{jmeno}</a></td><td align="right">{mistni}  </td><td align="right">1.8M</td></tr>')
    return "\n".join(radky + ["</table></body></html>"])


class SeServerem(unittest.TestCase):

    def setUp(self):
        self.server = ServerCHMU(predpona="/")
        self.server.start()
        self.addCleanup(self.server.stop)
        adresa = self.server.adresa
        for modul, nastaveni in ((fetch, {"PAUZA": 0, "CEKANI_MEZI_POKUSY": (0, 0), "CASOVY_LIMIT": 5,
                                          "ADRESA": adresa + "hydrology/"}),
                                 (imgw, {"ADRESA": adresa + "api/data/hydro/"}),
                                 (imgw_archiv, {"ADRESA_DENNI": adresa + "dobowe/",
                                                "ADRESA_MESICNI": adresa + "miesieczne/",
                                                "ADRESA_POLROCNI": adresa + "polroczne_i_roczne/",
                                                "ADRESA_TELEMETRIE": adresa + "Hydro/"})):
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
        with open(self.seznam, "w", encoding="utf-8") as soubor:
            soubor.write(f"id_stacji,povodi\n{CHALUPKI},PL-01\n{SIENIAWKA},PL-07\n")
        zaplata = mock.patch.object(imgw, "SEZNAM_STANIC", self.seznam)
        zaplata.start()
        self.addCleanup(zaplata.stop)
        self.s = run.slozky(self.koren)
        self.server.pridej("api/data/hydro/", [zaznam_imgw(CHALUPKI), zaznam_imgw(SIENIAWKA)])
        self.archiv = {sekce: {} for sekce in SEKCE}   # sekce -> rok -> {jméno: čas}
        for sekce in SEKCE:
            self.server.pridej(f"{sekce}/", vypis_apache({}))
        self.log = io.StringIO()
        vystup = logging.StreamHandler(self.log)
        vystup.setFormatter(run.CeskyFormat("%(oznaceni)s%(message)s"))
        korenovy = logging.getLogger()
        korenovy.addHandler(vystup)
        puvodni_uroven = korenovy.level
        korenovy.setLevel(logging.INFO)
        self.addCleanup(korenovy.setLevel, puvodni_uroven)
        self.addCleanup(korenovy.removeHandler, vystup)

    def pripoj(self, denni_ukazatele=True):
        self.spojeni = db.pripoj(self.s["databaze"])
        self.addCleanup(self.spojeni.close)
        ciselnik(self.spojeni)
        if denni_ukazatele:
            load.zapis_ciselniku(self.spojeni, rozeber_metadata(historicky_ciselnik()))
        load.zapis(self.spojeni, rozeber_imgw(obal_imgw(zaznam_imgw(CHALUPKI), zaznam_imgw(SIENIAWKA))))
        self.prubeh = run.Prubeh(self.spojeni, self.s)

    def vydej(self, sekce: str, rok: int, jmeno: str, data: bytes, cas: datetime) -> None:
        self.server.pridej(f"{sekce}/{rok}/{jmeno}", data, cas=cas)
        roky = self.archiv[sekce]
        roky.setdefault(rok, {})[jmeno] = cas.replace(second=0, microsecond=0)
        slozky = {f"{r}/": max(soubory.values()) for r, soubory in roky.items()}
        self.server.pridej(f"{sekce}/", vypis_apache(slozky).replace('.zip', ''))
        self.server.pridej(f"{sekce}/{rok}/", vypis_apache(roky[rok], nadrazena=f"/data/{sekce}/"))

    def vydej_denni(self, rok: int, jmeno: str, data: bytes, cas: datetime) -> None:
        self.vydej("dobowe", rok, jmeno, data, cas)

    # celý roční archiv za hydrologický rok 2025: denní data, ledové jevy, měsíční a půlroční charakteristiky
    def vydej_rok_2025(self) -> None:
        self.vydej_denni(2025, "codz_2025.zip", DENNI_2025, CAS_2025)
        self.vydej_denni(2025, "zjaw_2025.zip", JEVY_2025, CAS_2025)
        self.vydej("miesieczne", 2025, "mies_2025.zip", MESICNI_2025, CAS_2025)
        for velicina, data in POLROCNI_2025.items():
            self.vydej("polroczne_i_roczne", 2025, f"polr_{velicina}_2025.zip", data, CAS_2025)

    def soubory(self, *casti):
        vysledek = []
        koren = os.path.join(self.s["imgw_archiv"], *casti)
        for slozka, _, jmena in os.walk(koren):
            vysledek.extend(os.path.relpath(os.path.join(slozka, jmeno), koren) for jmeno in jmena)
        return sorted(vysledek)

    def dotazy(self, predpona):
        return [cesta for cesta, _ in self.server.dotazy if cesta.startswith(predpona)]

    def pocet(self, ukazatel):
        return self.spojeni.execute("SELECT COUNT(*) FROM observation WHERE tscon_id = ?", (ukazatel,)).fetchone()[0]

    def zpravy(self):
        return self.log.getvalue()


SEKCE = ("dobowe", "miesieczne", "polroczne_i_roczne")
CAS_2025 = datetime(2026, 8, 31, 14, 56, 9, tzinfo=UTC)
CAS_2026 = datetime(2027, 8, 30, 10, 12, 0, tzinfo=UTC)
DENNI_2025 = denni("codz_2025.zip", [radek_2025(CHALUPKI, 2025, 1, 1, 165, "21.400", "", 11),
                                     radek_2025(SIENIAWKA, 2025, 12, 31, 92, "11.600", "8.4", 10)])
JEVY_2025 = denni("zjaw_2025.zip", [jev_2025(CHALUPKI, 2025, 3, 13, "", "04", "9", ""),
                                    jev_2025(SIENIAWKA, 2025, 9, 5, "", "", "", "010")])
MESICNI_2025 = denni("mies_2025.zip", [radek_2025(CHALUPKI, 2025, 1, 1, 156, "16.600", "", 11),
                                       radek_2025(SIENIAWKA, 2025, 12, 2, 92, "11.600", "", 10)], kodovani="utf-8")
POLROCNI_2025 = {velicina: denni(f"polr_{velicina}_2025.zip", [polr_2025(CHALUPKI, 2025, 13, velicina, 2, hodnota)])
                 for velicina, hodnota in (("H", "179.000"), ("Q", "20.100"), ("T", "4.500"))}


class TestStahovaniDenni(SeServerem):

    def setUp(self):
        super().setUp()
        self.pripoj()
        self.vydej_rok_2025()
        # rok 2022 je na serveru jen s denními daty a ledovými jevy, ostatní části archivu chybí
        self.vydej_denni(2022, "codz_2022_01.zip", denni("codz_2022_01.zip", [
            radek_2022(CHALUPKI, 2022, 1, 1, 78, "60.100", "99.9", 11)]), datetime(2024, 4, 24, 11, 2, 2, tzinfo=UTC))
        self.vydej_denni(2022, "zjaw_2022.zip", denni("zjaw_2022.zip", [jev_2022(CHALUPKI, 2022, 3, 1, 999, "04", "0", "")]),
                         datetime(2024, 4, 24, 11, 2, 2, tzinfo=UTC))

    def krok(self, od, do):
        imgw_archiv.krok(self.prubeh, denni=(od, do), ted=TED)

    def test_stazeni_a_zapis(self):
        self.krok(2022, 2025)
        self.assertEqual(self.prubeh.chyb, 0, self.zpravy())
        self.assertEqual(self.soubory("denni"), [os.path.join("2022", "codz_2022_01.zip"),
                                                 os.path.join("2022", "zjaw_2022.zip"),
                                                 os.path.join("2025", "codz_2025.zip"),
                                                 os.path.join("2025", "zjaw_2025.zip")])
        self.assertEqual(self.soubory("mesicni"), [os.path.join("2025", "mies_2025.zip")])
        self.assertEqual(self.soubory("polrocni"), [os.path.join("2025", f"polr_{velicina}_2025.zip")
                                                    for velicina in "HQT"])
        cil = os.path.join(self.s["imgw_archiv"], "denni", "2025", "codz_2025.zip")
        self.assertEqual(os.path.getmtime(cil), CAS_2025.timestamp())
        with open(cil, "rb") as soubor:
            self.assertEqual(soubor.read(), DENNI_2025)
        self.assertEqual((self.pocet("HD"), self.pocet("QD"), self.pocet("TD")), (3, 3, 1))
        self.assertEqual(self.spojeni.execute("SELECT COUNT(*) FROM phenomenon_imgw").fetchone(), (3,))
        self.assertEqual(self.spojeni.execute("SELECT quantity, COUNT(*) FROM period_imgw GROUP BY 1").fetchall(),
                         [("H", 3), ("Q", 3), ("T", 1)])
        zpravy = self.zpravy()
        self.assertIn("IMGW denní data codz_2025.zip: stanic ze seznamu: 2, hodnot: HD 2, QD 2, TD 1 (nových: 5)", zpravy)
        self.assertIn("IMGW ledové jevy zjaw_2025.zip: stanic ze seznamu: 2, dní s ledovými jevy: 1, se zarůstáním "
                      "koryta: 1 (nových: 2)", zpravy)
        self.assertIn("IMGW měsíční charakteristiky mies_2025.zip: stanic ze seznamu: 2, hodnot: H 2, Q 2 (nových: 4)",
                      zpravy)
        self.assertIn("IMGW půlroční a roční charakteristiky polr_T_2025.zip: stanic ze seznamu: 1, hodnot: T 1 "
                      "(nových: 1)", zpravy)
        self.assertIn("IMGW roční archiv, hydrologický rok 2025 (1. 11. 2024 až 31. 10. 2025): nový: 6", zpravy)
        self.assertIn("IMGW roční archiv: hydrologické roky 2023 až 2024 na serveru nejsou (poslední vydaný je 2025)",
                      zpravy)
        self.assertIn("IMGW měsíční charakteristiky: hydrologický rok 2022 na serveru zatím není, ostatní části "
                      "archivu ano", zpravy)
        self.assertIn("IMGW roční archiv, roky 2022 až 2025 celkem: nový: 8", zpravy)

    def test_jeden_nevydany_rok(self):
        self.krok(2025, 2026)
        self.assertIn("IMGW roční archiv: hydrologický rok 2026 na serveru není (poslední vydaný je 2025)",
                      self.zpravy())

    def test_podruhe_jen_vypisy_slozek(self):
        self.krok(2025, 2025)
        self.server.dotazy.clear()
        self.krok(2025, 2025)
        self.assertEqual(self.dotazy(""), ["dobowe/", "miesieczne/", "polroczne_i_roczne/",
                                           "dobowe/2025/", "miesieczne/2025/", "polroczne_i_roczne/2025/"])
        self.assertIn("už staženo: 6", self.zpravy())

    def test_chybejici_soubory_jen_varuji(self):
        self.vydej_denni(2026, "codz_2026.zip", denni("codz_2026.zip", []), CAS_2026)
        self.vydej("polroczne_i_roczne", 2026, "polr_H_2026.zip", denni("polr_H_2026.zip", []), CAS_2026)
        self.krok(2026, 2026)
        self.assertEqual(self.prubeh.chyb, 0, self.zpravy())
        self.assertIn("IMGW denní data a ledové jevy, hydrologický rok 2026 (1. 11. 2025 až 31. 10. 2026): ve složce "
                      "na serveru chybí zjaw_2026.zip", self.zpravy())
        self.assertIn("chybí polr_Q_2026.zip, polr_T_2026.zip", self.zpravy())
        self.assertIn("IMGW měsíční charakteristiky: hydrologický rok 2026 na serveru zatím není", self.zpravy())

    def test_slozka_bez_hlavniho_souboru_je_chyba(self):
        self.vydej("miesieczne", 2026, "mies_info.txt", b"", CAS_2026)
        self.vydej_denni(2026, "codz_2026.zip", denni("codz_2026.zip", []), CAS_2026)
        self.krok(2026, 2026)
        self.assertEqual(self.prubeh.chyb, 1)
        self.assertIn("IMGW měsíční charakteristiky, hydrologický rok 2026 (1. 11. 2025 až 31. 10. 2026): ve složce "
                      "na serveru není žádný soubor mies (soubory: mies_info.txt)", self.zpravy())

    def test_zmeneny_soubor_se_stahne_znovu(self):
        self.krok(2025, 2025)
        opraveny = denni("codz_2025.zip", [radek_2025(CHALUPKI, 2025, 1, 1, 166, "21.400", "", 11)])
        self.vydej_denni(2025, "codz_2025.zip", opraveny, datetime(2026, 12, 18, 10, 0, 0, tzinfo=UTC))
        self.krok(2025, 2025)
        self.assertEqual(self.spojeni.execute("SELECT value FROM observation WHERE tscon_id = 'HD' AND "
                                              "station_id = 'IMGW-149180020'").fetchone(), (166.0,))
        self.assertIn("změněný: 1", self.zpravy())

    def test_poskozeny_soubor_se_neulozi(self):
        self.vydej_denni(2025, "codz_2025.zip", DENNI_2025[:200], CAS_2025)
        self.krok(2025, 2025)
        self.assertEqual(self.prubeh.chyb, 1)
        self.assertEqual(self.soubory("denni"), [os.path.join("2025", "zjaw_2025.zip")])
        self.assertIn("soubor se stáhl, ale nezapsal", self.zpravy())
        self.assertEqual(self.pocet("HD"), 0)

    def test_server_nedostupny(self):
        self.server.porucha("dobowe/", "403")
        self.krok(2025, 2025)
        self.assertEqual(self.prubeh.chyb, 1)
        self.assertIn("IMGW denní data a ledové jevy: seznam let nejde stáhnout", self.zpravy())
        # ostatní části archivu se stáhnou
        self.assertEqual(self.soubory("mesicni"), [os.path.join("2025", "mies_2025.zip")])

    def test_bez_dennich_ukazatelu_se_nic_nestahuje(self):
        self.spojeni.execute("DELETE FROM indicator WHERE tscon_id = 'TD'")
        self.krok(2025, 2025)
        self.assertEqual(self.prubeh.chyb, 1)
        self.assertIn("IMGW denní data: ukazatel TD není v číselníku ukazatelů, archiv se nestáhne", self.zpravy())
        self.assertEqual(self.dotazy(""), [])

    def test_v_zkousce_jen_zkusebni_stanice(self):
        imgw_archiv.krok(self.prubeh, denni=(2025, 2025), zkouska=True, ted=TED)
        self.assertEqual(self.spojeni.execute("SELECT DISTINCT station_id FROM observation WHERE tscon_id = 'HD'")
                         .fetchall(), [("IMGW-149180020",)])


TELEMETRIE_11 = telemetrie({"B00020S": [f"{CHALUPKI};B00020S;2026-11-01 00:00;82.0",
                                        f"{SIENIAWKA};B00020S;2026-11-01 00:00;92.0"],
                            "B00050S": [f"{CHALUPKI};B00050S;2026-11-01 00:00;17.3"]})
STRANKA_404 = (b'<!DOCTYPE HTML PUBLIC "-//IETF//DTD HTML 2.0//EN">\n<html><head>\n<title>404 Not Found</title>\n'
               b'</head><body>\n<h1>Not Found</h1>\n</body></html>\n')


class TestStahovaniTelemetrie(SeServerem):

    def setUp(self):
        super().setUp()
        self.pripoj()
        self.server.pridej("Hydro/2026/Hydro_2026-11.zip", TELEMETRIE_11)
        self.server.pridej("Hydro/2026/Hydro_2026-10.zip", telemetrie({"B00020S": [
            f"{CHALUPKI};B00020S;2026-10-31 23:50;81.0"]}, mesic=10))

    def test_hydrologicky_rok(self):
        imgw_archiv.krok(self.prubeh, telemetrie=(2027, 2027), ted=TED)
        self.assertEqual(self.prubeh.chyb, 0, self.zpravy())
        self.assertEqual(self.soubory("telemetrie"), [os.path.join("2027", "Hydro_2026-11.zip")])
        # prosinec ještě neskončil, na pozdější měsíce se program vůbec neptá
        self.assertEqual(self.dotazy("Hydro/"), ["Hydro/2026/Hydro_2026-11.zip"])
        self.assertEqual((self.pocet("H"), self.pocet("Q")), (4, 3))   # 2 + 1 z API
        self.assertIn("IMGW telemetrie Hydro_2026-11.zip: stanic ze seznamu: 2, hodnot: H 2, Q 1 (nových: 3)",
                      self.zpravy())

    def test_mesic_jeste_nevydany(self):
        self.server.pridej("Hydro/2027/Hydro_2027-01.zip", STRANKA_404)
        imgw_archiv.krok(self.prubeh, telemetrie=(2027, 2027), ted=datetime(2027, 2, 3, tzinfo=UTC))
        self.assertEqual(self.prubeh.chyb, 0, self.zpravy())
        self.assertEqual(self.soubory("telemetrie"), [os.path.join("2027", "Hydro_2026-11.zip")])
        self.assertIn("IMGW telemetrie: měsíce 2026-12, 2027-01 IMGW zatím nevydal", self.zpravy())
        self.assertIn("na serveru není: 2, nový: 1", self.zpravy())

    def test_jeden_mesic_jeste_nevydany(self):
        imgw_archiv.krok(self.prubeh, telemetrie=(2027, 2027), ted=datetime(2027, 1, 20, tzinfo=UTC))
        self.assertEqual(self.prubeh.chyb, 0, self.zpravy())
        self.assertIn("IMGW telemetrie: měsíc 2026-12 IMGW zatím nevydal", self.zpravy())

    def test_vice_let_a_uz_stazene(self):
        imgw_archiv.krok(self.prubeh, telemetrie=(2026, 2027), ted=TED)
        self.assertEqual(self.soubory("telemetrie"), [os.path.join("2026", "Hydro_2026-10.zip"),
                                                      os.path.join("2027", "Hydro_2026-11.zip")])
        self.assertIn("IMGW telemetrie: měsíců ke stažení: 13", self.zpravy())
        self.server.dotazy.clear()
        imgw_archiv.krok(self.prubeh, telemetrie=(2027, 2027), ted=TED)
        self.assertEqual(self.dotazy("Hydro/"), [])

    def test_pred_rokem_2008_se_nestahuje(self):
        imgw_archiv.krok(self.prubeh, telemetrie=(2008, 2008), ted=TED)
        self.assertEqual(self.dotazy("Hydro/")[0], "Hydro/2008/Hydro_2008-01.zip")
        self.assertEqual(len(self.dotazy("Hydro/")), 10)

    def test_poskozeny_mesic(self):
        self.server.pridej("Hydro/2026/Hydro_2026-11.zip", TELEMETRIE_11[:300])
        imgw_archiv.krok(self.prubeh, telemetrie=(2027, 2027), ted=TED)
        self.assertEqual(self.prubeh.chyb, 1)
        self.assertEqual(self.soubory("telemetrie"), [])
        self.assertIn("vadný: 1", self.zpravy())

    def test_api_se_mezitim_stahuje(self):
        # hodiny jen pro imgw_archiv (globální time.monotonic potřebuje lokální server)
        hodiny = mock.Mock()
        hodiny.monotonic.side_effect = itertools.count(0, 300)   # každý dotaz na čas je o 5 minut později
        with mock.patch.object(imgw_archiv, "time", hodiny), mock.patch.object(imgw_archiv.imgw, "krok") as krok_api:
            imgw_archiv.krok(self.prubeh, telemetrie=(2026, 2026), ted=TED)
        # 12 měsíců, API vždy po 10 minutách od posledního stažení
        self.assertEqual(krok_api.call_count, 6)
        self.assertIn("mezitím stahuji aktuální data z API", self.zpravy())


class TestDoplnovaniTelemetrie(SeServerem):

    def setUp(self):
        super().setUp()
        self.pripoj()
        self.server.pridej("Hydro/2026/Hydro_2026-11.zip", TELEMETRIE_11)

    def na_disk(self, rok, mesic):
        cesta = imgw_archiv.cesta_telemetrie(self.s, rok, mesic)
        os.makedirs(os.path.dirname(cesta), exist_ok=True)
        with open(cesta, "wb") as soubor:
            soubor.write(b"")

    def test_bez_telemetrie_na_disku_nic(self):
        self.assertIsNone(imgw_archiv.doplnuj_telemetrii(self.prubeh, TED))
        self.assertEqual(self.server.dotazy, [])

    def test_navaze_dalsim_mesicem(self):
        self.na_disk(2026, 10)
        self.assertEqual(imgw_archiv.doplnuj_telemetrii(self.prubeh, TED), fetch.NOVY)
        self.assertEqual(self.soubory("telemetrie"), [os.path.join("2026", "Hydro_2026-10.zip"),
                                                      os.path.join("2027", "Hydro_2026-11.zip")])
        self.assertEqual(self.pocet("Q"), 3)
        # další měsíc (prosinec) ještě neskončil
        self.server.dotazy.clear()
        self.assertIsNone(imgw_archiv.doplnuj_telemetrii(self.prubeh, TED))
        self.assertEqual(self.server.dotazy, [])

    def test_pred_desatym_dnem_se_neptá(self):
        self.na_disk(2026, 10)
        self.assertIsNone(imgw_archiv.doplnuj_telemetrii(self.prubeh, datetime(2026, 12, 9, 12, tzinfo=UTC)))
        self.assertEqual(self.server.dotazy, [])

    def test_jeden_mesic_za_kolo_a_preskoci_chybejici(self):
        self.na_disk(2026, 8)
        self.server.pridej("Hydro/2026/Hydro_2026-10.zip", telemetrie({"B00020S": [
            f"{CHALUPKI};B00020S;2026-10-31 23:50;81.0"]}, mesic=10))
        # září na serveru chybí, stáhne se říjen, listopad až v dalším kole
        self.assertEqual(imgw_archiv.doplnuj_telemetrii(self.prubeh, TED), fetch.NOVY)
        self.assertEqual(self.dotazy("Hydro/"), ["Hydro/2026/Hydro_2026-09.zip", "Hydro/2026/Hydro_2026-10.zip"])
        self.assertEqual(imgw_archiv.doplnuj_telemetrii(self.prubeh, TED), fetch.NOVY)
        self.assertEqual(self.dotazy("Hydro/")[-1], "Hydro/2026/Hydro_2026-11.zip")

    def test_stara_rada_se_neprodluzuje(self):
        self.na_disk(2025, 10)
        self.assertIsNone(imgw_archiv.doplnuj_telemetrii(self.prubeh, TED))
        self.assertEqual(self.server.dotazy, [])

    def test_vypnute(self):
        self.na_disk(2026, 10)
        with mock.patch.object(imgw_archiv, "DOPLNOVAT_TELEMETRII", False):
            self.assertIsNone(imgw_archiv.doplnuj_telemetrii(self.prubeh, TED))
        self.assertEqual(self.server.dotazy, [])


class TestDoplnovaniRocnihoArchivu(SeServerem):

    def setUp(self):
        super().setUp()
        self.pripoj()
        self.vydej_rok_2025()
        self.znacka = os.path.join(self.s["imgw_archiv"], imgw_archiv.SOUBOR_KONTROLY)

    # denní data roku na disku tak, jak by je stáhla volba --imgw-denni (s časem ze serveru)
    def na_disk(self, rok, data=DENNI_2025, cas=CAS_2025):
        cesta = imgw_archiv.cesta_denni(self.s, rok, f"codz_{rok}.zip")
        os.makedirs(os.path.dirname(cesta), exist_ok=True)
        with open(cesta, "wb") as soubor:
            soubor.write(data)
        os.utime(cesta, (cas.timestamp(), cas.timestamp()))

    def test_bez_archivu_na_disku_nic(self):
        self.assertFalse(imgw_archiv.doplnuj_rocni(self.prubeh, TED))
        self.assertEqual(self.server.dotazy, [])

    def test_doplni_posledni_rok_jednou_za_den(self):
        self.na_disk(2025)   # stažený dřív, než program uměl ledové jevy a charakteristiky
        self.assertTrue(imgw_archiv.doplnuj_rocni(self.prubeh, TED))
        self.assertEqual(self.prubeh.chyb, 0, self.zpravy())
        self.assertEqual(self.soubory("denni"), [os.path.join("2025", "codz_2025.zip"),
                                                 os.path.join("2025", "zjaw_2025.zip")])
        self.assertEqual(len(self.soubory("polrocni")), 3)
        self.assertIn("IMGW roční archiv, hydrologický rok 2025 (1. 11. 2024 až 31. 10. 2025): nový: 5, už staženo: 1",
                      self.zpravy())
        with open(self.znacka, encoding="ascii") as soubor:
            self.assertEqual(soubor.read(), "2026-12-21T17:00:00Z\n")
        self.server.dotazy.clear()
        self.assertFalse(imgw_archiv.doplnuj_rocni(self.prubeh, TED + timedelta(hours=22)))
        self.assertEqual(self.server.dotazy, [])
        self.assertTrue(imgw_archiv.doplnuj_rocni(self.prubeh, TED + timedelta(hours=23)))
        self.assertEqual(self.dotazy(""), ["dobowe/", "miesieczne/", "polroczne_i_roczne/",
                                           "dobowe/2025/", "miesieczne/2025/", "polroczne_i_roczne/2025/"])

    def test_dalsi_rok_od_cervna(self):
        self.na_disk(2025)
        self.vydej_denni(2026, "codz_2026.zip", denni("codz_2026.zip", [radek_2025(CHALUPKI, 2026, 1, 1, 170, "", "", 11)]),
                         CAS_2026)
        self.assertTrue(imgw_archiv.doplnuj_rocni(self.prubeh, datetime(2027, 5, 31, 12, tzinfo=UTC)))
        self.assertNotIn("dobowe/2026/", self.dotazy(""))
        self.assertTrue(imgw_archiv.doplnuj_rocni(self.prubeh, datetime(2027, 6, 1, 12, tzinfo=UTC)))
        self.assertIn(os.path.join("2026", "codz_2026.zip"), self.soubory("denni"))
        self.assertEqual(self.prubeh.chyb, 0, self.zpravy())

    def test_stara_rada_se_neprodluzuje(self):
        self.na_disk(2020)
        self.assertFalse(imgw_archiv.doplnuj_rocni(self.prubeh, TED))
        self.assertEqual(self.server.dotazy, [])

    def test_vypnute(self):
        self.na_disk(2025)
        with mock.patch.object(imgw_archiv, "DOPLNOVAT_ROCNI", False):
            self.assertFalse(imgw_archiv.doplnuj_rocni(self.prubeh, TED))
        self.assertEqual(self.server.dotazy, [])

    def test_po_chybe_se_zkusi_v_dalsim_kole(self):
        self.na_disk(2025)
        self.server.porucha("miesieczne/", "403")
        self.assertTrue(imgw_archiv.doplnuj_rocni(self.prubeh, TED))
        self.assertEqual(self.prubeh.chyb, 1)
        self.assertFalse(os.path.exists(self.znacka))
        self.server.dotazy.clear()
        self.assertTrue(imgw_archiv.doplnuj_rocni(self.prubeh, TED + timedelta(hours=1)))
        self.assertIn("miesieczne/", self.dotazy(""))

    def test_necitelna_znacka_se_prepise(self):
        self.na_disk(2025)
        os.makedirs(os.path.dirname(self.znacka), exist_ok=True)
        with open(self.znacka, "w", encoding="utf-8") as soubor:
            soubor.write("včera")
        self.assertTrue(imgw_archiv.doplnuj_rocni(self.prubeh, TED))
        # značka z budoucnosti (posunuté hodiny) kontrolu nezablokuje
        with open(self.znacka, "w", encoding="ascii") as soubor:
            soubor.write("2030-01-01T00:00:00Z\n")
        self.assertTrue(imgw_archiv.doplnuj_rocni(self.prubeh, TED))


# Celé kolo a příkazová řádka

class TestKolo(SeServerem):

    def setUp(self):
        super().setUp()
        bez_predpovedi_imgw(self)
        self.vydej_denni(2025, "codz_2025.zip", DENNI_2025, CAS_2025)
        self.server.pridej("Hydro/2026/Hydro_2026-11.zip", TELEMETRIE_11)
        self.server.pridej("hydrology/historical/metadata/meta2.json", historicky_ciselnik(),
                           cas=datetime(2025, 2, 13, 8, 11, 2, tzinfo=UTC))
        self.server.pridej("hydrology/historical/metadata/meta1.json", vzorek_metadata_stanic(),
                           cas=datetime(2026, 2, 6, 11, 8, 1, tzinfo=UTC))

    def test_jen_imgw_s_archivem_v_nove_databazi(self):
        # nová databáze: číselník ČHMÚ (H, Q, TH) je, denní ukazatele ani stanice IMGW ještě ne
        spojeni = db.pripoj(self.s["databaze"])
        ciselnik(spojeni)
        spojeni.close()
        kod = run.kolo(self.koren, jen_imgw=True, imgw_denni=(2025, 2025), imgw_telemetrie=(2027, 2027), ted=TED)
        self.assertEqual(kod, 0, self.zpravy())
        self.assertIn("stahuji historický číselník ČHMÚ", self.zpravy())
        spojeni = db.pripoj(self.s["databaze"])
        self.addCleanup(spojeni.close)
        pocty = dict(spojeni.execute("SELECT tscon_id, COUNT(*) FROM observation GROUP BY tscon_id").fetchall())
        self.assertEqual(pocty, {"H": 4, "Q": 3, "TH": 1, "HD": 2, "QD": 2, "TD": 1})
        self.assertTrue(os.path.exists(os.path.join(self.s["metadata_hist"], "meta2.json")))
        self.assertIn("databáze, měření: +13\n", self.zpravy())

    def test_hodinove_kolo_doplnuje_telemetrii_a_rocni_archiv(self):
        with mock.patch.object(run, "_kolo"), mock.patch.object(run.imgw, "krok"), \
                mock.patch.object(run.imgw_archiv, "doplnuj_telemetrii") as telemetrie_, \
                mock.patch.object(run.imgw_archiv, "doplnuj_rocni") as rocni:
            run.kolo(self.koren, ted=TED)
            run.kolo(self.koren, jen_imgw=True, ted=TED)
            run.kolo(self.koren, zkouska=True, ted=TED)
            run.kolo(self.koren, bez_imgw=True, ted=TED)
            run.kolo(self.koren, imgw_telemetrie=(2027, 2027), ted=TED)
        self.assertEqual(telemetrie_.call_count, 1)
        self.assertEqual(rocni.call_count, 1)

    def test_chyba_doplnovani_neshodi_kolo(self):
        with mock.patch.object(run, "_kolo"), mock.patch.object(run.imgw, "krok"), \
                mock.patch.object(run.imgw_archiv, "doplnuj_telemetrii", side_effect=KeyError("chyba v programu")), \
                mock.patch.object(run.imgw_archiv, "doplnuj_rocni", side_effect=KeyError("chyba v programu")):
            self.assertEqual(run.kolo(self.koren, ted=TED), 1)
        self.assertIn("IMGW telemetrie: neočekávaná chyba při průběžném doplňování", self.zpravy())
        self.assertIn("IMGW roční archiv: neočekávaná chyba při průběžném doplňování", self.zpravy())

    def test_smazana_databaze_s_archivem_na_disku(self):
        cesta = imgw_archiv.cesta_denni(self.s, 2025, "codz_2025.zip")
        os.makedirs(os.path.dirname(cesta))
        with open(cesta, "wb") as soubor:
            soubor.write(DENNI_2025)
        self.assertEqual(run.kolo(self.koren, jen_imgw=True, ted=TED), 2)
        self.assertIn("už jsou stažená data", self.zpravy())


class TestPrikazovaRadka(unittest.TestCase):

    def chyba(self, *argumenty):
        with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", new_callable=io.StringIO) as chyby, \
                self.assertRaises(SystemExit) as konec:
            run.main(list(argumenty))
        self.assertEqual(konec.exception.code, 2)
        return chyby.getvalue()

    def test_spatne_roky(self):
        self.assertIn("--imgw-denni: 'dva' není hydrologický rok", self.chyba("--imgw-denni", "dva"))
        self.assertIn("hydrologické roky jdou od 1951 do", self.chyba("--imgw-denni", "1950-2025"))
        self.assertIn("--imgw-telemetrie: hydrologické roky jdou od 2008", self.chyba("--imgw-telemetrie", "2007"))
        self.assertIn("začíná pozdějším rokem", self.chyba("--imgw-telemetrie", "2025-2020"))
        letos = imgw_archiv.hydrologicky_rok(datetime.now(UTC).date())
        self.assertIn(f"do {letos}", self.chyba("--imgw-denni", str(letos + 1)))

    def test_s_bez_imgw(self):
        self.assertIn("nejdou použít s --bez-imgw", self.chyba("--bez-imgw", "--imgw-denni", "2025"))

    def test_predani_do_kola(self):
        with mock.patch.object(run, "kolo", return_value=0) as kolo, mock.patch.object(run, "nastav_log", return_value=[]):
            self.assertEqual(run.main(["--jen-imgw", "--imgw-denni", "1991-2025", "--imgw-telemetrie", "2026"]), 0)
        self.assertEqual(kolo.call_args.kwargs["imgw_denni"], (1991, 2025))
        self.assertEqual(kolo.call_args.kwargs["imgw_telemetrie"], (2026, 2026))
        self.assertTrue(kolo.call_args.kwargs["jen_imgw"])


# Ruční import (load) včetně souborů archivu

class TestImport(SeServerem):

    def setUp(self):
        super().setUp()
        archiv = self.s["imgw_archiv"]
        self.soubory_archivu = {
            os.path.join(archiv, "denni", "2025", "codz_2025.zip"): DENNI_2025,
            os.path.join(archiv, "denni", "2025", "zjaw_2025.zip"): JEVY_2025,
            os.path.join(archiv, "mesicni", "2025", "mies_2025.zip"): MESICNI_2025,
            os.path.join(archiv, "polrocni", "2025", "polr_Q_2025.zip"): POLROCNI_2025["Q"],
            os.path.join(archiv, "telemetrie", "2027", "Hydro_2026-11.zip"): TELEMETRIE_11,
        }
        for cesta, data in self.soubory_archivu.items():
            os.makedirs(os.path.dirname(cesta), exist_ok=True)
            with open(cesta, "wb") as soubor:
                soubor.write(data)
        os.makedirs(os.path.join(self.s["imgw_hydro"], "2026-10"))
        api = os.path.join(self.s["imgw_hydro"], "2026-10", "20261010T120500Z.json")
        with open(api, "w", encoding="utf-8") as soubor:
            json.dump(obal_imgw(zaznam_imgw(CHALUPKI), zaznam_imgw(SIENIAWKA)), soubor, ensure_ascii=False)
        imgw.archivuj(api, api + ".zip")
        self.cesta_db = os.path.join(self.koren, "obnova.sqlite")
        spojeni = db.pripoj(self.cesta_db)
        ciselnik(spojeni)
        load.zapis_ciselniku(spojeni, rozeber_metadata(historicky_ciselnik()))
        spojeni.close()

    def spust(self, *cesty):
        vystup = io.StringIO()
        with redirect_stdout(vystup):
            kod = load.main(list(cesty), self.cesta_db)
        return kod, vystup.getvalue()

    def test_obnova_celeho_imgw(self):
        kod, text = self.spust(os.path.join(self.koren, "raw", "imgw"))
        self.assertEqual(kod, 0, text)
        # nejdřív soubory z API (zakládají stanice), pak denní data, telemetrie, ledové jevy a charakteristiky
        poradi = [os.path.basename(radek) for radek in text.splitlines() if not radek.startswith(" ")]
        self.assertEqual(poradi[:6], ["20261010T120500Z.json.zip", "codz_2025.zip", "Hydro_2026-11.zip", "zjaw_2025.zip",
                                      "mies_2025.zip", "polr_Q_2025.zip"])
        self.assertIn("stanic ze seznamu: 2, hodnot: HD 2, QD 2, TD 1 (nových: 5)", text)
        self.assertIn("stanic ze seznamu: 2, hodnot: H 2, Q 1 (nových: 3)", text)
        self.assertIn("stanic ze seznamu: 2, dní s ledovými jevy: 1, se zarůstáním koryta: 1 (nových: 2)", text)
        self.assertIn("stanic ze seznamu: 2, hodnot: H 2, Q 2 (nových: 4)", text)
        self.assertIn("stanic ze seznamu: 1, hodnot: Q 1 (nových: 1)", text)
        self.assertIn("ledové jevy a zarůstání IMGW: řádků před zápisem: 0, po zápisu: 2", text)

    def test_archiv_bez_stanic_v_databazi(self):
        kod, text = self.spust(*self.soubory_archivu)
        self.assertEqual(kod, 1)
        self.assertEqual(text.count("v databázi není žádná stanice ze seznamu stanic IMGW"), 5)

    def test_archiv_bez_seznamu_stanic(self):
        os.remove(self.seznam)
        kod, text = self.spust(os.path.join(self.koren, "raw", "imgw"))
        self.assertEqual(kod, 1)
        self.assertIn("archiv IMGW nejde zapsat", text)


if __name__ == "__main__":
    unittest.main()
