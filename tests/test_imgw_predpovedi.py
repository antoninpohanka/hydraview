"""Testy předpovědí stavů a hydrologických výstrah IMGW (imgw_komunikat.py, imgw_vystrahy.py) a jejich dotazů v API.

Komunikát se v testu skládá jako malé PDF se stejným uspořádáním tabulky, jaké má skutečný (sloupce zarovnané
vpravo, předpověď pod daty v hlavičce). Skutečné soubory IMGW v repozitáři nejsou.
"""

import io
import json
import logging
import os
import sqlite3
import tarfile
import tempfile
import unittest
import urllib.request
import zipfile
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from backend import db, dotazy
from backend.pipeline import fetch, imgw, imgw_archiv, imgw_komunikat, imgw_vystrahy, load, parse, run
from backend.pipeline.parse import ChybaFormatu
from tests.server_chmu import ServerCHMU
from tests.test_api import SPokusnouDatabazi
from tests.test_imgw import CHALUPKI, obal_imgw, zaznam_imgw
from tests.test_parse import vzorek_ciselnik

UTC = timezone.utc
SLUBICE, GOZDOWICE, SZCZECIN = "152140050", "152140020", "153140050"
DEN = date(2026, 12, 22)
TED = datetime(2026, 12, 23, 12, 5, tzinfo=UTC)
STRANKA_404 = "<!DOCTYPE html><html><head><title>404 Not Found</title></head><body>404 Not Found</body></html>"

# znaky mimo latin-1, které se v PDF kódují přes /Differences
POLSKE = {"Ą": "Aogonek", "Ć": "Cacute", "Ę": "Eogonek", "Ł": "Lslash", "Ń": "Nacute", "Ś": "Sacute", "Ź": "Zacute",
          "Ż": "Zdotaccent", "ą": "aogonek", "ć": "cacute", "ę": "eogonek", "ł": "lslash", "ń": "nacute",
          "ś": "sacute", "ź": "zacute", "ż": "zdotaccent"}
SLOUPCE = (440.0, 468.0, 496.0)      # pravé okraje předpovědí na 1, 2 a 3 dny
STAV, ZMENA, LED = 367.0, 412.0, 560.0
VELIKOST = 5.0


def _polozka(text, x=None, pravy=None, y=0.0):
    if x is None:
        x = pravy - VELIKOST * sum(imgw_komunikat.SIRKY_ZNAKU.get(z, 0.556) for z in text)
    kody = bytes(1 + list(POLSKE).index(z) if z in POLSKE else ord(z) for z in text)
    kody = kody.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
    return b"BT /F1 %.2f Tf 1 0 0 1 %.3f %.3f Tm (%s) Tj ET\n" % (VELIKOST, x, y, kody)


# PDF ze stránek (každá je seznam položek) bez komprese
def pdf(*strany) -> bytes:
    rozdily = " ".join(f"/{jmeno}" for jmeno in POLSKE.values()).encode()
    objekty = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(b"%d 0 R" % (4 + 2 * i)
                                                                       for i in range(len(strany))), len(strany)),
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding << /Type /Encoding "
               b"/BaseEncoding /WinAnsiEncoding /Differences [1 %s] >> >>" % rozdily]
    for i, polozky in enumerate(strany):
        obsah = b"".join(polozky)
        objekty.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> "
                       b"/Contents %d 0 R >>" % (5 + 2 * i))
        objekty.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(obsah), obsah))
    vystup, mista = b"%PDF-1.4\n", []
    for cislo, objekt in enumerate(objekty, start=1):
        mista.append(len(vystup))
        vystup += b"%d 0 obj\n%s\nendobj\n" % (cislo, objekt)
    xref = len(vystup)
    vystup += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objekty) + 1)
    vystup += b"".join(b"%010d 00000 n \n" % misto for misto in mista)
    return vystup + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objekty) + 1, xref)


# stanice: {jméno: (stav, změna, [předpovědi])}
VYCHOZI_STANICE = {
    "CHAŁUPKI": ("153", "1", []),
    "SŁUBICE": ("180", "-2", ["181", "182", "185"]),
    "GOZDOWICE": ("195", "3", ["196", "201"]),
    "SZCZECIN - MOST DŁUGI": ("512", "-11", ["505"]),
}


def komunikat(den=DEN, stanice=None, datum=None, dny=None, nadpis="W DORZECZU ODRY", hodina="na godz. 07:00") -> bytes:
    datum = datum or f"{den:%d.%m.%Y}"
    dny = dny or [f"{den + timedelta(days=i):%d.%m.%Y}" for i in (1, 2, 3)]
    y = 780.0
    polozky = [_polozka(f"STANY WODY NA WYBRANYCH STACJACH HYDROLOGICZNYCH {nadpis}", x=174, y=y),
               _polozka(datum, x=272, y=y - 8), _polozka(f"r. {hodina}", x=302, y=y - 8),
               _polozka("Prognoza stanu na dzień", x=442, y=y - 16),
               _polozka("Stan wody", x=350, y=y - 24), _polozka("[cm]", pravy=STAV, y=y - 32)]
    polozky += [_polozka(text, pravy=okraj, y=y - 40) for text, okraj in zip(dny, SLOUPCE)]
    for i, (jmeno, (stav, zmena, hodnoty)) in enumerate((stanice or VYCHOZI_STANICE).items()):
        radek = y - 50 - 8 * i
        polozky += [_polozka("Odra", x=62, y=radek), _polozka(jmeno, x=99, y=radek + 0.4),
                    _polozka("dolna niskich", x=163, y=radek), _polozka("420", pravy=252, y=radek),
                    _polozka("12.6", pravy=340, y=radek)]
        if stav:
            polozky.append(_polozka(stav, pravy=STAV, y=radek))
        polozky += [_polozka(zmena, pravy=ZMENA, y=radek), _polozka("10", pravy=LED, y=radek)]
        polozky += [_polozka(text, pravy=okraj, y=radek) for text, okraj in zip(hodnoty, SLOUPCE)]
    polozky.append(_polozka("NAPEŁNIENIE ZBIORNIKÓW RETENCYJNYCH", x=62, y=radek - 20))
    polozky += [_polozka(text, x=x, y=radek - 28) for text, x in (("Odra", 62), ("KRAKÓW", 99), ("999", 430))]
    wisla = [_polozka("STANY WODY NA WYBRANYCH STACJACH HYDROLOGICZNYCH W DORZECZU WISŁY", x=174, y=y)]
    return pdf(wisla, polozky)


def tar(soubory: dict) -> bytes:
    vystup = io.BytesIO()
    with tarfile.open(fileobj=vystup, mode="w") as archiv:
        for jmeno, obsah in soubory.items():
            clen = tarfile.TarInfo(jmeno)
            clen.size = len(obsah)
            archiv.addfile(clen, io.BytesIO(obsah))
    return vystup.getvalue()


def jmeno(den=DEN, dodatek="") -> str:
    return f"BIULETYN_CODZIENNY_{den:%Y%m%d}{dodatek}.pdf"


VYSTRAHA_OLZA = {
    "opublikowano": "2026-12-24 15:17:36", "stopień": "1", "data_od": "2026-12-24 15:18:31",
    "data_do": "2026-12-25 08:00:00", "prawdopodobienstwo": "75", "numer": "126",
    "biuro": "Biuro Prognoz Hydrologicznych we Wrocławiu, Wydział Prognoz i Opracowań Hydrologicznych we Wrocławiu",
    "zdarzenie": "Gwałtowne wzrosty stanów wody", "przebieg": "Opady deszczu w zlewni Olzy.", "komentarz": "Brak",
    "obszary": [{"wojewodztwo": "śląskie", "opis": "śląskie, Olza od Cieszyna do ujścia, Gwałtowne wzrosty stanów wody",
                 "kod_zlewni": ["Z_G_SL_114_B"]}]}
VYSTRAHA_SUCHO = {
    "opublikowano": "2026-07-08 08:46:51", "stopień": "-1", "data_od": "2026-07-08 08:47:41",
    "data_do": "9999-12-31 23:59:59", "prawdopodobienstwo": "90", "numer": "28",
    "biuro": "Biuro Prognoz Hydrologicznych we Wrocławiu, Wydział Prognoz i Opracowań Hydrologicznych w Poznaniu",
    "zdarzenie": "Susza hydrologiczna", "przebieg": "Niskie przepływy.", "komentarz": "",
    "obszary": [{"wojewodztwo": "łódzkie", "opis": "łódzkie, Warta górna, susza hydrologiczna",
                 "kod_zlewni": ["R_P_LD_18_B", "Z_P_LD_1828"]},
                {"wojewodztwo": "śląskie", "opis": "śląskie, Warta górna, susza hydrologiczna",
                 "kod_zlewni": ["Z_P_SL_1818"]}]}
VYSTRAHA_WISLA = dict(VYSTRAHA_SUCHO, numer="70", biuro="Biuro Prognoz Hydrologicznych w Krakowie, Wydział w Krakowie",
                      obszary=[{"wojewodztwo": "lubelskie", "opis": "lubelskie, Wieprz, susza hydrologiczna",
                                "kod_zlewni": ["Z_K_LU_24_A", "Z_K_LU_24174"]}])


def obal_vystrah(*vystrahy, stazeno="2026-12-24T15:00:00Z"):
    return {"zdroj": "IMGW-PIB", "druh": "vystrahy", "stazeno": stazeno, "adresa": imgw_vystrahy.ADRESA,
            "vystrahy": list(vystrahy)}


# databáze s číselníkem a třemi stanicemi z komunikátu
def pripoj_se_stanicemi(cesta):
    spojeni = db.pripoj(cesta)
    load.zapis(spojeni, parse.rozeber_metadata(vzorek_ciselnik()))
    load.zapis(spojeni, parse.rozeber_obsah(obal_imgw(*(
        zaznam_imgw(CHALUPKI, id_stacji=cislo, stacja=nazev, stan_ostrzegawczy=limity[0], stan_alarmowy=limity[1])
        for cislo, nazev, limity in ((CHALUPKI, "Chałupki", ("300", "420")), (SLUBICE, "Słubice", ("181", "185")),
                                     (GOZDOWICE, "Gozdowice", (None, None)))))))
    load.zapis_povodi_imgw(spojeni, {parse.PREDPONA_IMGW + cislo: povodi for cislo, povodi in
                                     ((CHALUPKI, "PL-01"), (SLUBICE, "PL-08"), (GOZDOWICE, "PL-08"))})
    return spojeni


class SeSouborem(unittest.TestCase):

    def setUp(self):
        slozka = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(slozka.cleanup)
        self.slozka = slozka.name

    def soubor(self, nazev, obsah: bytes) -> str:
        cesta = os.path.join(self.slozka, nazev)
        with open(cesta, "wb") as soubor:
            soubor.write(obsah)
        return cesta


# Čtení komunikátu

class TestCteniKomunikatu(unittest.TestCase):

    def precti(self, nazev=None, **volby):
        return imgw_komunikat.precti(io.BytesIO(komunikat(**volby)), nazev or jmeno())

    def test_tabulka_povodi_odry(self):
        k = self.precti()
        self.assertEqual(k.den, DEN)
        self.assertEqual(k.stavy, {CHALUPKI: 153.0, SLUBICE: 180.0, GOZDOWICE: 195.0, SZCZECIN: 512.0})
        # denní změna, ledové jevy ani tabulka nádrží se jako předpověď nečtou
        self.assertEqual(k.predpovedi, {
            SLUBICE: {date(2026, 12, 23): 181.0, date(2026, 12, 24): 182.0, date(2026, 12, 25): 185.0},
            GOZDOWICE: {date(2026, 12, 23): 196.0, date(2026, 12, 24): 201.0},
            SZCZECIN: {date(2026, 12, 23): 505.0}})
        self.assertEqual(k.nezname, [])

    def test_predpoved_jen_na_treti_den(self):
        k = self.precti(stanice={"SŁUBICE": ("180", "-2", ["", "", "190"])})
        self.assertEqual(k.predpovedi, {SLUBICE: {date(2026, 12, 25): 190.0}})

    def test_stanice_bez_stavu(self):
        self.assertEqual(self.precti(stanice={"SŁUBICE": ("", "", ["181"])}).stavy, {SLUBICE: None})

    def test_jine_tvary_data(self):
        # skutečné odchylky z komunikátů 5. 6. 2022, 18. 10. 2023 a 27. 10. 2026
        k = self.precti(den=date(2022, 6, 5), datum="5 06 2022", dny=["6 06 2022", "7 06 2022", "8 06 2022"])
        self.assertEqual((k.den, min(k.predpovedi[SLUBICE])), (date(2022, 6, 5), date(2022, 6, 6)))
        k = self.precti(jmeno(date(2023, 10, 18)), den=date(2023, 10, 18), datum="środa, 18 październik 2023")
        self.assertEqual(k.den, date(2023, 10, 18))
        self.assertEqual(self.precti(hodina="na godz 07:00").den, DEN)

    def test_dny_v_hlavicce_nenavazuji(self):
        with self.assertLogs(imgw_komunikat.log, "WARNING") as zpravy:
            k = self.precti(dny=["24.12.2026", "25.12.2026", "26.12.2026"])
        self.assertIn("nenavazují na den komunikátu 2026-12-22", zpravy.output[0])
        self.assertEqual(min(k.predpovedi[SLUBICE]), date(2026, 12, 23))

    def test_hodnota_mimo_rozsah_se_preskoci(self):
        with self.assertLogs(imgw_komunikat.log, "WARNING") as zpravy:
            k = self.precti(stanice={"SŁUBICE": ("180", "0", ["18100", "182"])})
        self.assertIn("mimo rozsah", zpravy.output[0])
        self.assertEqual(k.predpovedi[SLUBICE], {date(2026, 12, 24): 182.0})

    def test_neznama_stanice(self):
        k = self.precti(stanice={"SŁUBICE": ("180", "0", ["181"]), "NOWA STACJA": ("1", "0", ["2"])})
        self.assertEqual((k.nezname, set(k.stavy)), (["NOWA STACJA"], {SLUBICE}))
        with self.assertRaisesRegex(ChybaFormatu, "není žádná známá stanice"):
            self.precti(stanice={"NOWA STACJA": ("1", "0", ["2"])})

    def test_neplatny_soubor(self):
        for obsah, zprava in ((b"%PDF-1.4 poskozeny", "PDF nejde přečíst"), (komunikat(nadpis="NA POMORZU"), "není tabulka"),
                              (komunikat(datum="31.02.2026"), "datum '31.02.2026' neexistuje"),
                              (komunikat(dny=["a", "b", "c"]), "chybí datum komunikátu nebo dny předpovědi")):
            with self.subTest(zprava), self.assertRaisesRegex(ChybaFormatu, zprava):
                logging.disable(logging.CRITICAL)
                self.addCleanup(logging.disable, logging.NOTSET)
                imgw_komunikat.precti(io.BytesIO(obsah), jmeno())

    def test_vsechny_stanice_jsou_v_seznamu_stazeni(self):
        seznam = imgw.nacti_seznam(imgw.SEZNAM_STANIC)
        self.assertEqual([n for n, cislo in imgw_komunikat.STANICE.items() if not seznam.get(cislo)], [])
        self.assertEqual(len(set(imgw_komunikat.STANICE.values())), 32)


# Zápis a ruční import

class TestZapisKomunikatu(SeSouborem):

    def setUp(self):
        super().setUp()
        self.databaze = os.path.join(self.slozka, "hydro.sqlite")
        self.spojeni = pripoj_se_stanicemi(self.databaze)
        self.addCleanup(self.spojeni.close)
        self.stanice = {CHALUPKI, SLUBICE, GOZDOWICE}
        pypdf_log = logging.getLogger("pypdf")      # knihovna by hlásila i soubory, které jsou v testu vadné schválně
        pypdf_log.setLevel(logging.CRITICAL)
        self.addCleanup(pypdf_log.setLevel, logging.NOTSET)

    def predpovedi(self):
        return self.spojeni.execute("SELECT station_id, tscon_id, origin_ts, ts, value FROM forecast ORDER BY 1, 3, 4").fetchall()

    def test_zapis(self):
        hlaseni = imgw_komunikat.zapis_soubor(self.spojeni, self.soubor(jmeno(), komunikat()), self.stanice)
        self.assertEqual(hlaseni, "předpověď stavů u stanic: 2, hodnot: 5")   # Štětín v databázi není
        self.assertEqual(self.predpovedi()[0], ("IMGW-" + GOZDOWICE, "H_F", "2026-12-22T06:00:00Z", "2026-12-23T06:00:00Z", 196.0))
        # počátek předpovědi ČHMÚ je první hodnota, tady den komunikátu, a v 6:00 UTC i v letním čase
        imgw_komunikat.zapis_soubor(self.spojeni, self.soubor(jmeno(date(2026, 7, 1)), komunikat(date(2026, 7, 1))), self.stanice)
        self.assertEqual(self.predpovedi()[0][2:4], ("2026-07-01T06:00:00Z", "2026-07-02T06:00:00Z"))

    def test_novejsi_vydani_nahradi_starsi(self):
        imgw_komunikat.zapis_soubor(self.spojeni, self.soubor(jmeno(), komunikat()), self.stanice)
        oprava = komunikat(stanice={"SŁUBICE": ("180", "0", ["170"]), "GOZDOWICE": ("195", "3", [])})
        imgw_komunikat.zapis_soubor(self.spojeni, self.soubor(jmeno(), oprava), self.stanice)
        self.assertEqual([(r[0], r[3], r[4]) for r in self.predpovedi()], [("IMGW-" + SLUBICE, "2026-12-23T06:00:00Z", 170.0)])

    def test_bez_predpovedi(self):
        cesta = self.soubor(jmeno(), komunikat(stanice={"SŁUBICE": ("180", "0", [])}))
        self.assertEqual(imgw_komunikat.zapis_soubor(self.spojeni, cesta, self.stanice), "bez předpovědi pro povodí Odry")

    def test_archiv_mesice(self):
        obsah = tar({jmeno(dodatek=" aktualizacja"): komunikat(stanice={"SŁUBICE": ("180", "0", ["175"])}),
                     jmeno(): komunikat(), jmeno(date(2026, 12, 20)): komunikat(date(2026, 12, 20), {"SŁUBICE": ("1", "0", [])}),
                     jmeno(date(2026, 12, 21)): b"%PDF-1.4 nic", "TEST_AFD.pdf": b"%PDF-1.4", "slozka/poznamka.txt": b"x"})
        with self.assertLogs("backend.pipeline.imgw_komunikat", "WARNING") as zpravy:
            hlaseni = imgw_komunikat.zapis_soubor(self.spojeni, self.soubor("codzienny_2026-12.tar", obsah), self.stanice)
        self.assertEqual(hlaseni, "komunikátů: 3, z toho s předpovědí pro povodí Odry: 2, hodnot: 6")
        self.assertIn("komunikátů, které nejdou přečíst: 1", zpravy.output[0])
        # opravené vydání se zapsalo až po původním, i když je v archivu první
        self.assertEqual([r[4] for r in self.predpovedi() if SLUBICE in r[0]], [175.0])

    def test_vadny_archiv(self):
        for obsah, zprava in ((b"nic", "poškozený nebo neúplný"), (tar({jmeno(): b"%PDF-1.4 nic"}), "nejde přečíst")):
            with self.subTest(zprava), self.assertRaisesRegex(ChybaFormatu, zprava):
                logging.disable(logging.CRITICAL)
                self.addCleanup(logging.disable, logging.NOTSET)
                imgw_komunikat.zapis_soubor(self.spojeni, self.soubor("codzienny_2026-12.tar", obsah), self.stanice)

    def test_bez_ciselniku(self):
        prazdna = db.pripoj(os.path.join(self.slozka, "prazdna.sqlite"))
        self.addCleanup(prazdna.close)
        with self.assertRaisesRegex(load.NesouladSDatabazi, "H_F"):
            imgw_komunikat.zapis_soubor(prazdna, self.soubor(jmeno(), komunikat()), self.stanice)

    def test_rucni_import_slozky(self):
        self.spojeni.close()
        raw = os.path.join(self.slozka, "raw")
        os.makedirs(raw)
        for nazev, obsah in ((jmeno(), komunikat()), ("codzienny_2026-11.tar", tar({jmeno(date(2026, 11, 3)): komunikat(date(2026, 11, 3))})),
                             ("20261224T150000Z.json", json.dumps(obal_vystrah(VYSTRAHA_OLZA)).encode())):
            with open(os.path.join(raw, nazev), "wb") as soubor:
                soubor.write(obsah)
        seznam = self.soubor("stanice_imgw.csv", f"id_stacji,povodi\n{CHALUPKI},PL-01\n{SLUBICE},PL-08\n{GOZDOWICE},PL-08\n".encode())
        vystup = io.StringIO()
        with mock.patch.object(imgw, "SEZNAM_STANIC", seznam), redirect_stdout(vystup):
            self.assertEqual(load.main([raw], self.databaze), 0, vystup.getvalue())
        self.assertIn("předpověď stavů u stanic: 2, hodnot: 5", vystup.getvalue())
        self.assertIn("komunikátů: 1", vystup.getvalue())
        self.assertIn("výstrahy IMGW: řádků před zápisem: 0, po zápisu: 1", vystup.getvalue())


# Výstrahy

class TestVystrah(SeSouborem):

    def test_vyber_a_prevod(self):
        obsah = parse.rozeber_obsah(obal_vystrah(VYSTRAHA_OLZA, VYSTRAHA_SUCHO, VYSTRAHA_WISLA))
        self.assertEqual((obsah["druh"], obsah["celkem"], [v["number"] for v in obsah["vystrahy"]]),
                         ("imgw_vystrahy", 3, ["126", "28"]))
        olza, sucho = obsah["vystrahy"]
        # místní čas: v prosinci UTC+1, v červenci UTC+2
        self.assertEqual((olza["issued_ts"], olza["valid_to"], olza["level"], olza["probability"]),
                         ("2026-12-24T14:17:36Z", "2026-12-25T07:00:00Z", 1, 75))
        self.assertEqual((sucho["issued_ts"], sucho["valid_to"], sucho["level"]), ("2026-07-08T06:46:51Z", None, -1))
        self.assertIn("v celém Polsku: 3, v povodí Odry: 2", parse.popis_metadat(obsah))

    def test_oblast_bez_kodu_rozhodne_kancelar(self):
        bez_kodu = [{"wojewodztwo": "śląskie", "opis": "śląskie, Odra", "kod_zlewni": None}]
        obsah = parse.rozeber_obsah(obal_vystrah(dict(VYSTRAHA_OLZA, obszary=bez_kodu), dict(VYSTRAHA_WISLA, obszary=bez_kodu)))
        self.assertEqual([v["number"] for v in obsah["vystrahy"]], ["126"])

    def test_vadna_vystraha_se_preskoci(self):
        vadna = {k: v for k, v in VYSTRAHA_OLZA.items() if k != "stopień"}
        with self.assertLogs(parse.log, "WARNING") as zpravy:
            obsah = parse.rozeber_obsah(obal_vystrah(vadna, VYSTRAHA_SUCHO))
        self.assertEqual(len(obsah["vystrahy"]), 1)
        self.assertIn("nejdou přečíst: 1", zpravy.output[0])
        for spatna in (vadna, dict(VYSTRAHA_OLZA, numer=None), dict(VYSTRAHA_OLZA, numer=True),
                       dict(VYSTRAHA_OLZA, **{"stopień": "I"}), dict(VYSTRAHA_OLZA, data_od="zítra"), "text"):
            with self.subTest(spatna), self.assertRaisesRegex(ChybaFormatu, "žádná z výstrah"):
                parse.rozeber_obsah(obal_vystrah(spatna))

    def test_vystraha_bez_konce_platnosti_a_podzimni_zmena_casu(self):
        bez_konce = dict(VYSTRAHA_SUCHO, data_do=None)
        prazdny_konec = dict(VYSTRAHA_SUCHO, numer="29", data_do="")
        # 2026-10-25 02:30 ve Varšavě: konec platnosti bere druhou (zimní) hodinu 01:30 UTC, ne předčasnou 00:30 UTC
        zmena = dict(VYSTRAHA_OLZA, numer="127", opublikowano="2026-10-25 00:10:00",
                     data_od="2026-10-25 00:30:00", data_do="2026-10-25 02:30:00")
        obsah = parse.rozeber_obsah(obal_vystrah(bez_konce, prazdny_konec, zmena))
        podle = {v["number"]: v for v in obsah["vystrahy"]}
        self.assertIsNone(podle["28"]["valid_to"])
        self.assertIsNone(podle["29"]["valid_to"])
        self.assertEqual(podle["127"]["valid_to"], "2026-10-25T01:30:00Z")

    def test_zapis_a_platnost(self):
        spojeni = db.pripoj(os.path.join(self.slozka, "hydro.sqlite"))
        self.addCleanup(spojeni.close)

        def zapis(*vystrahy, stazeno):
            return load.zapis(spojeni, parse.rozeber_obsah(obal_vystrah(*vystrahy, stazeno=stazeno)))

        def platne(ted):
            return [v["cislo"] for v in dotazy.vystrahy(spojeni, ted)["vystrahy"]]

        ted = datetime(2026, 12, 24, 16, 0, tzinfo=UTC)
        self.assertEqual(dotazy.vystrahy(spojeni, ted), {"zkontrolovano": None, "vystrahy": []})
        self.assertIn("pro povodí Odry: 2 (nových: 2), v celém Polsku: 2",
                      zapis(VYSTRAHA_SUCHO, VYSTRAHA_OLZA, stazeno="2026-12-24T15:00:00Z"))
        self.assertIn("(nových: 0)", zapis(VYSTRAHA_SUCHO, VYSTRAHA_OLZA, stazeno="2026-12-24T15:10:00Z"))
        self.assertEqual(platne(ted), ["126", "28"])
        self.assertEqual(platne(ted + timedelta(days=1)), ["28"])          # první skončila platnost
        zapis(VYSTRAHA_SUCHO, stazeno="2026-12-24T15:20:00Z")               # IMGW ji zrušil dřív
        self.assertEqual(platne(ted), ["28"])
        # starší soubor nesmí přepsat ani textové sloupce novějšího záznamu
        zapis(dict(VYSTRAHA_OLZA, przebieg="starší znění"), stazeno="2026-12-24T15:05:00Z")
        self.assertEqual(platne(ted), ["28"])
        self.assertEqual(spojeni.execute("SELECT first_seen, last_seen, course FROM warning_imgw WHERE number = '126'").fetchone(),
                         ("2026-12-24T15:00:00Z", "2026-12-24T15:10:00Z", VYSTRAHA_OLZA["przebieg"]))
        zapis(stazeno="2026-12-24T15:30:00Z")
        self.assertEqual(dotazy.vystrahy(spojeni, ted), {"zkontrolovano": "2026-12-24T15:30:00Z", "vystrahy": []})

    def test_obsah_pro_web(self):
        spojeni = db.pripoj(os.path.join(self.slozka, "hydro.sqlite"))
        self.addCleanup(spojeni.close)
        load.zapis(spojeni, parse.rozeber_obsah(obal_vystrah(VYSTRAHA_OLZA, VYSTRAHA_SUCHO)))
        olza, sucho = dotazy.vystrahy(spojeni, datetime(2026, 12, 24, 16, 0, tzinfo=UTC))["vystrahy"]
        self.assertEqual((olza["druh"], olza["nazev"], olza["stupen"]), ("vzestup", "prudké vzestupy hladin", 1))
        self.assertEqual(olza["oblasti"], [{"nazev": "Olza od Cieszyna do ujścia", "vojvodstvi": ["śląskie"]}])
        self.assertEqual((sucho["druh"], sucho["stupen"], sucho["do"]), ("sucho", None, None))
        self.assertEqual(sucho["oblasti"], [{"nazev": "Warta górna", "vojvodstvi": ["łódzkie", "śląskie"]}])


# Stahování proti místnímu serveru

class SeServerem(SeSouborem):

    def setUp(self):
        super().setUp()
        self.server = ServerCHMU(predpona="/")
        self.server.start()
        self.addCleanup(self.server.stop)
        a = self.server.adresa
        for modul, nastaveni in ((fetch, {"PAUZA": 0, "CEKANI_MEZI_POKUSY": (0, 0), "CASOVY_LIMIT": 5}),
                                 (imgw, {"ADRESA": a + "hydro/"}), (imgw_vystrahy, {"ADRESA": a + "warningshydro"}),
                                 (imgw_komunikat, {"ADRESA": a + "Oper/", "ADRESA_ARCHIVU": a + "Arch/"})):
            for nazev, hodnota in nastaveni.items():
                zaplata = mock.patch.object(modul, nazev, hodnota)
                zaplata.start()
                self.addCleanup(zaplata.stop)
        urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))
        self.addCleanup(urllib.request.install_opener, None)
        self.s = run.slozky(os.path.join(self.slozka, "data"))
        os.makedirs(self.s["koren"])
        seznam = self.soubor("stanice_imgw.csv", f"id_stacji,povodi\n{CHALUPKI},PL-01\n{SLUBICE},PL-08\n{GOZDOWICE},PL-08\n".encode())
        zaplata = mock.patch.object(imgw, "SEZNAM_STANIC", seznam)
        zaplata.start()
        self.addCleanup(zaplata.stop)
        self.spojeni = pripoj_se_stanicemi(self.s["databaze"])
        self.addCleanup(self.spojeni.close)
        self.prubeh = run.Prubeh(self.spojeni, self.s)
        for den in range(1, 32):       # IMGW místo chybějícího komunikátu posílá stránku 404 s kódem 200
            self.server.pridej("Oper/" + jmeno(date(2026, 12, den)), STRANKA_404)

    def vydej(self, *dny):
        for den in dny:
            self.server.pridej("Oper/" + jmeno(den), komunikat(den))

    def pocatky(self):
        return [r[0][:10] for r in self.spojeni.execute("SELECT DISTINCT origin_ts FROM forecast ORDER BY 1")]


class TestStahovaniKomunikatu(SeServerem):

    def test_poslednich_sedm_dni_jednou_za_hodinu(self):
        self.vydej(date(2026, 12, 16), date(2026, 12, 21), date(2026, 12, 22))
        imgw_komunikat.krok(self.prubeh, TED)
        self.assertEqual((self.pocatky(), self.prubeh.chyb), (["2026-12-21", "2026-12-22"], 0))   # 16. 12. už tam není
        self.assertEqual(len(self.server.dotazy), 7)
        self.assertTrue(os.path.exists(os.path.join(self.s["imgw_komunikaty"], "2026-12", jmeno())))
        self.vydej(date(2026, 12, 23))
        imgw_komunikat.krok(self.prubeh, TED + timedelta(minutes=20))
        self.assertEqual(len(self.server.dotazy), 7)
        imgw_komunikat.krok(self.prubeh, TED + timedelta(minutes=60))
        self.assertEqual(self.pocatky(), ["2026-12-21", "2026-12-22", "2026-12-23"])
        self.assertEqual(len(self.server.dotazy), 12)   # jen dny, které ještě nejsou

    def test_dnesni_az_dopoledne(self):
        dny = imgw_komunikat.chybejici_dny(self.s, datetime(2026, 12, 23, 7, 59, tzinfo=UTC))
        self.assertEqual((dny[0], dny[-1]), (date(2026, 12, 17), date(2026, 12, 22)))
        self.assertEqual(imgw_komunikat.chybejici_dny(self.s, TED)[-1], date(2026, 12, 23))

    def test_vadny_komunikat_se_neulozi(self):
        self.server.pridej("Oper/" + jmeno(), b"%PDF-1.4 nic")
        self.server.pridej("Oper/" + jmeno(date(2026, 12, 21)), "Server je pretizeny")
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        imgw_komunikat.krok(self.prubeh, TED)
        self.assertEqual((self.prubeh.chyb, imgw_komunikat.dny_na_disku(self.s)), (2, set()))
        # po chybě se zkusí hned v příštím kole
        self.vydej(DEN, date(2026, 12, 21))
        imgw_komunikat.krok(self.prubeh, TED + timedelta(minutes=10))
        self.assertEqual(self.pocatky(), ["2026-12-21", "2026-12-22"])

    def test_zmeskane_dny_doplni_mesicni_archiv(self):
        self.vydej(date(2026, 12, 1))
        imgw_komunikat.krok(self.prubeh, datetime(2026, 12, 1, 12, 0, tzinfo=UTC))
        self.server.pridej("Arch/2026/codzienny_2026-12.tar", tar({
            jmeno(den): komunikat(den) for den in (date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 14))}))
        imgw_komunikat.krok(self.prubeh, TED)
        self.assertEqual(self.pocatky(), ["2026-12-01", "2026-12-02", "2026-12-14"])
        self.assertTrue(os.path.exists(os.path.join(self.s["imgw_archiv"], "komunikaty", "2027", "codzienny_2026-12.tar")))
        # 3. až 13. 12. v archivu nejsou a pozdější den ano, dál se už nehledají
        self.assertEqual(imgw_komunikat.mesice_k_doplneni(self.s, TED), [])
        # v lednu chybí i konec prosince
        self.assertEqual(imgw_komunikat.mesice_k_doplneni(self.s, datetime(2027, 1, 3, 12, 0, tzinfo=UTC)), [(2026, 12)])
        # když máme jednotlivé PDF až po mezeře za neúplným archivem (tady 14. 12. v taru a 20. 12. jednotlivě), doplní se po 9 dnech
        self.vydej(date(2026, 12, 20))
        imgw_komunikat.krok(self.prubeh, datetime(2026, 12, 20, 12, 0, tzinfo=UTC))
        self.assertEqual(imgw_komunikat.mesice_k_doplneni(self.s, datetime(2026, 12, 28, 12, 0, tzinfo=UTC)), [(2026, 12)])

    def test_bez_knihovny_nebo_ciselniku_se_nic_nestahuje(self):
        with mock.patch.dict("sys.modules", {"pypdf": None}), self.assertLogs(imgw_komunikat.log, "WARNING") as zpravy:
            imgw_komunikat.krok(self.prubeh, TED)
        self.assertIn("chybí knihovna pypdf", zpravy.output[0])
        self.assertEqual((self.server.dotazy, self.prubeh.chyb), ([], 0))
        self.spojeni.execute("DELETE FROM indicator WHERE tscon_id = 'H_F'")
        with self.assertLogs(imgw_komunikat.log, "WARNING") as zpravy:
            imgw_komunikat.krok(self.prubeh, TED)
        self.assertIn("chybí číselník ukazatelů", zpravy.output[0])
        self.assertEqual(self.server.dotazy, [])

    def test_archiv_za_hydrologicke_roky(self):
        self.server.pridej("Arch/2026/codzienny_2026-10.tar", tar({jmeno(date(2026, 10, 31)): komunikat(date(2026, 10, 31))}))
        self.server.pridej("Arch/2026/codzienny_2026-11.tar", tar({jmeno(date(2026, 11, 2)): komunikat(date(2026, 11, 2))}))
        self.server.pridej("Arch/2026/codzienny_2026-12.tar", STRANKA_404)
        hlidac = mock.Mock()
        with self.assertLogs(imgw_komunikat.log, "INFO") as zpravy:
            imgw_komunikat.stahni_archiv(self.prubeh, (2026, 2027), TED, hlidac)
        self.assertEqual((self.pocatky(), self.prubeh.chyb), (["2026-10-31", "2026-11-02"], 0))
        self.assertIn("na serveru není: 12, nový: 2", zpravy.output[-2])
        self.assertIn("na serveru zatím není 2025-11", zpravy.output[-1])
        self.assertEqual(hlidac.kdyz_je_cas.call_count, 14)
        # říjen je na disku celý, listopad (jen do 2. 11.) se zkouší znovu
        self.server.dotazy.clear()
        imgw_komunikat.stahni_archiv(self.prubeh, (2026, 2027), TED, hlidac)
        self.assertNotIn("Arch/2026/codzienny_2026-10.tar", [cesta for cesta, _ in self.server.dotazy])
        self.assertIn("Arch/2026/codzienny_2026-11.tar", [cesta for cesta, _ in self.server.dotazy])


class TestStahovaniVystrah(SeServerem):

    def ulozene(self):
        return sorted(nazev for _, _, jmena in os.walk(self.s["imgw_vystrahy"]) for nazev in jmena)

    def test_soubor_jen_pri_zmene(self):
        self.server.pridej("warningshydro", [VYSTRAHA_OLZA, VYSTRAHA_WISLA])
        for minut in (0, 10, 20):
            imgw_vystrahy.krok(self.prubeh, TED + timedelta(minutes=minut))
        self.assertEqual(self.ulozene(), ["20261223T120500Z.json.zip"])
        self.assertEqual(self.spojeni.execute("SELECT checked_ts FROM source_check").fetchone(), ("2026-12-23T12:25:00Z",))
        cesta = os.path.join(self.s["imgw_vystrahy"], "2026-12", "20261223T120500Z.json.zip")
        with zipfile.ZipFile(cesta) as archiv:
            self.assertEqual(archiv.namelist(), ["20261223T120500Z.json"])
        self.assertEqual(len(parse.nacti_json(cesta)["vystrahy"]), 2)   # uložená je celá odpověď, v databázi jen Odra
        self.assertEqual(self.spojeni.execute("SELECT number FROM warning_imgw").fetchall(), [("126",)])
        self.server.pridej("warningshydro", [])
        imgw_vystrahy.krok(self.prubeh, TED + timedelta(minutes=30))
        self.assertEqual(len(self.ulozene()), 2)
        self.assertEqual((dotazy.vystrahy(self.spojeni, TED)["vystrahy"], self.prubeh.chyb), ([], 0))

    def test_jina_odpoved_nic_nezmeni(self):
        self.server.pridej("warningshydro", [VYSTRAHA_SUCHO])
        imgw_vystrahy.krok(self.prubeh, TED)
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        for odpoved in ({"status": False, "message": "chyba"}, [dict(VYSTRAHA_OLZA, **{"stopień": None})], "neni json"):
            self.server.pridej("warningshydro", odpoved)
            imgw_vystrahy.krok(self.prubeh, TED + timedelta(minutes=10))
        self.assertEqual((self.prubeh.chyb, len(self.ulozene())), (3, 1))
        # poslední úspěšná kontrola platí dál a web podle ní pozná, jak jsou výstrahy staré
        stav = dotazy.vystrahy(self.spojeni, TED)
        self.assertEqual((stav["zkontrolovano"], len(stav["vystrahy"])), ("2026-12-23T12:05:00Z", 1))

    def test_404_bez_vystrah_bere_jako_prazdny_seznam(self):
        self.server.pridej("warningshydro", [VYSTRAHA_SUCHO])
        imgw_vystrahy.krok(self.prubeh, TED)
        telo_404 = json.dumps({"status": False, "message": "No products were found"}).encode("utf-8")
        with mock.patch.object(fetch, "_dotaz", return_value=(404, telo_404, None)):
            imgw_vystrahy.krok(self.prubeh, TED + timedelta(minutes=10))
        self.assertEqual(self.prubeh.chyb, 0)
        stav = dotazy.vystrahy(self.spojeni, TED)
        self.assertEqual((stav["zkontrolovano"], stav["vystrahy"]), ("2026-12-23T12:15:00Z", []))


class TestKolo(SeServerem):

    def setUp(self):
        super().setUp()
        self.spojeni.close()
        self.server.pridej("hydro/", [zaznam_imgw(CHALUPKI, id_stacji=cislo) for cislo in (CHALUPKI, SLUBICE, GOZDOWICE)])
        self.server.pridej("warningshydro", [VYSTRAHA_OLZA])
        zaplata = mock.patch.object(run, "datetime", wraps=datetime)
        hodiny = zaplata.start()
        self.addCleanup(zaplata.stop)
        hodiny.now.side_effect = lambda *_: TED

    def dotaz(self, sql):
        spojeni = sqlite3.connect(self.s["databaze"])
        try:
            return spojeni.execute(sql).fetchall()
        finally:
            spojeni.close()

    def test_kolo_jen_imgw(self):
        self.vydej(DEN)
        self.assertEqual(run.kolo(self.s["koren"], jen_imgw=True, ted=TED), 0)
        self.assertEqual(self.dotaz("SELECT count(*) FROM forecast"), [(5,)])
        self.assertEqual(self.dotaz("SELECT number FROM warning_imgw"), [("126",)])

    def test_chyby_se_neovlivnuji(self):
        self.vydej(DEN)
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        with mock.patch.object(imgw_vystrahy, "krok", side_effect=KeyError("chyba v programu")):
            self.assertEqual(run.kolo(self.s["koren"], jen_imgw=True, ted=TED), 1)
        self.assertEqual(self.dotaz("SELECT count(*) FROM forecast"), [(5,)])

    def test_archiv_predpovedi(self):
        self.server.pridej("Arch/2026/codzienny_2026-11.tar", tar({jmeno(date(2026, 11, 2)): komunikat(date(2026, 11, 2))}))
        with mock.patch.object(imgw_archiv, "krok") as archiv:
            run.kolo(self.s["koren"], jen_imgw=True, imgw_predpovedi=(2027, 2027), ted=TED)
        archiv.assert_not_called()
        self.assertEqual(self.dotaz("SELECT DISTINCT origin_ts FROM forecast"), [("2026-11-02T06:00:00Z",)])

    def test_smazana_databaze(self):
        for slozka, nazev in (("imgw_komunikaty", jmeno()), ("imgw_vystrahy", "20261223T120500Z.json.zip"),
                              ("imgw_archiv", "codzienny_2026-11.tar")):
            with self.subTest(slozka), tempfile.TemporaryDirectory() as koren:
                s = run.slozky(koren)
                os.makedirs(s[slozka])
                open(os.path.join(s[slozka], nazev), "wb").close()
                with self.assertRaisesRegex(run.KoloNemuzeZacit, "už jsou stažená data"):
                    run._zkontroluj_smazanou_databazi(s, zkouska=False)

    def test_volba_prikazove_radky(self):
        with mock.patch.object(run, "kolo", return_value=0) as kolo, mock.patch.object(run, "nastav_log", return_value=[]):
            self.assertEqual(run.main(["--jen-imgw", "--imgw-predpovedi", "2021-2027"]), 0)
        self.assertEqual(kolo.call_args.kwargs["imgw_predpovedi"], (2021, 2027))
        for argumenty, zprava in ((["--imgw-predpovedi", "2020"], "hydrologické roky jdou od 2021"),
                                  (["--imgw-predpovedi", "2026", "--bez-imgw"], "nejdou použít s --bez-imgw"),
                                  (["--imgw-predpovedi", "2026", "--zkouska"], "nejde použít se --zkouska")):
            with self.subTest(argumenty), mock.patch("sys.stderr", new_callable=io.StringIO) as chyby, \
                    self.assertRaises(SystemExit):
                run.main(argumenty)
            self.assertIn(zprava, chyby.getvalue())


# API

class TestApi(SPokusnouDatabazi):
    """Pokusná databáze z test_api.py (předpovědi ČHMÚ do 18. 10. 2026) a k ní polské stanice z komunikátu."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        spojeni = pripoj_se_stanicemi(cls.databaze)
        slubice, gozdowice, chalupki = ("IMGW-" + c for c in (SLUBICE, GOZDOWICE, CHALUPKI))
        mereni, predpovedi = [], []
        for i in range(12):            # stav roste o 10 cm za den, předpověď říká vždy o 4 cm míň
            den = datetime(2026, 10, 8, 6, 0, tzinfo=UTC) + timedelta(days=i)
            mereni += [(slubice, "H", dotazy.na_text(den + timedelta(minutes=m)), 100.0 + 10 * i) for m in (-10, 0)]
            if i < 11:
                predpovedi += [(slubice, "H_F", dotazy.na_text(den), dotazy.na_text(den + timedelta(days=p)), 96.0 + 10 * (i + p))
                               for p in (1, 2, 3)]
        predpovedi += [(gozdowice, "H_F", "2026-10-16T06:00:00Z", "2026-10-17T06:00:00Z", 90.0),
                       (chalupki, "H_F", "2024-09-14T06:00:00Z", "2024-09-15T06:00:00Z", 650.0)]
        with spojeni:
            spojeni.executemany("INSERT OR REPLACE INTO observation VALUES (?, ?, ?, ?)", mereni)
            spojeni.executemany("INSERT INTO forecast VALUES (?, ?, ?, ?, ?)", predpovedi)
        load.zapis(spojeni, parse.rozeber_obsah(obal_vystrah(VYSTRAHA_SUCHO)))
        spojeni.close()

    def test_prehled_predpovedi(self):
        vse = {p["stanice"]: p for p in self.json("/api/predpovedi")}
        slubice = vse["IMGW-" + SLUBICE]
        self.assertEqual((slubice["zdroj"], slubice["velicina"], slubice["pocatek"], slubice["konec"]),
                         ("imgw", "H", "2026-10-18T06:00:00Z", "2026-10-21T06:00:00Z"))
        self.assertEqual([(b["hodnota"], b["stav"]) for b in slubice["body"]],
                         [(206.0, "pl_poplachovy"), (216.0, "pl_poplachovy"), (226.0, "pl_poplachovy")])
        self.assertEqual((slubice["nejvyssi"]["hodnota"], slubice["nejvyssi"]["stav"]), (226.0, "pl_poplachovy"))
        self.assertEqual(vse["IMGW-" + GOZDOWICE]["body"][0]["stav"], "bez_limitu")
        self.assertNotIn("IMGW-" + CHALUPKI, vse)           # poslední předpověď jen za povodně v roce 2024
        self.assertEqual({p["zdroj"] for p in self.json("/api/predpovedi?zdroj=chmu")}, {"chmu"})
        self.assertEqual(len(self.json("/api/predpovedi?zdroj=imgw")), 2)
        self.json("/api/predpovedi?zdroj=dwd", kod=422)

    def test_presnost_uzemi(self):
        p = self.json("/api/predpovedi/presnost")
        self.assertEqual((p["dni"], p["do"], p["jednotka"], p["predstihy"]), (365, "2026-10-18T06:00:00Z", "cm", [24, 48, 72]))
        stanice = {s["stanice"]: s for s in p["stanice"]}
        slubice = stanice["IMGW-" + SLUBICE]
        self.assertEqual(slubice["zdroj"], "imgw")
        self.assertEqual(slubice["predstih"], {
            "24": {"dvojic": 11, "chyba": -4.0, "abs_chyba": 4.0, "setrvalost": 10.0},
            "48": {"dvojic": 10, "chyba": -4.0, "abs_chyba": 4.0, "setrvalost": 20.0},
            "72": {"dvojic": 9, "chyba": -4.0, "abs_chyba": 4.0, "setrvalost": 30.0}})
        # stejný výsledek jako podrobné vyhodnocení u stanice
        podrobne = {r["hodin"]: r for r in self.json(f"/api/stanice/{SLUBICE}/presnost")["predstih"]}
        self.assertEqual((podrobne[48]["dvojic"], podrobne[48]["abs_chyba"], podrobne[48]["setrvalost"]), (10, 4.0, 20.0))
        self.assertNotIn("IMGW-" + CHALUPKI, stanice)
        self.assertEqual(self.json("/api/predpovedi/presnost?dni=7")["od"], "2026-10-11T06:00:00Z")
        self.json("/api/predpovedi/presnost?dni=0", kod=422)

    def test_info_a_detail(self):
        self.assertEqual(self.json("/api/info")["imgw"]["posledni_predpoved"], "2026-10-18T06:00:00Z")
        self.assertEqual(self.json(f"/api/stanice/{SLUBICE}")["predpovedi"], {"H": "2026-10-18T06:00:00Z", "Q": None})
        predpoved = self.json(f"/api/stanice/{CHALUPKI}/predpoved")
        self.assertEqual(predpoved["nazev"], "Předpověď vodního stavu z komunikátu IMGW")
        self.assertEqual((predpoved["nejvyssi"]["hodnota"], predpoved["nejvyssi"]["stav_nazev"]),
                         (650.0, "Stan alarmowy – poplachový stav"))
        self.assertEqual(self.json(f"/api/stanice/{SLUBICE}/behy")["nazev"], "Předpověď vodního stavu z komunikátu IMGW")

    def test_setrvalost_imgw_pouzije_mereni_presne_v_6_utc(self):
        spojeni = pripoj_se_stanicemi(":memory:")
        self.addCleanup(spojeni.close)
        slubice = "IMGW-" + SLUBICE
        with spojeni:
            spojeni.executemany("INSERT INTO observation VALUES (?, 'H', ?, ?)", [
                (slubice, "2026-10-10T06:00:00Z", 200.0),
                (slubice, "2026-10-11T06:00:00Z", 215.0),
            ])
            spojeni.execute("INSERT INTO forecast VALUES (?, 'H_F', ?, ?, ?)",
                            (slubice, "2026-10-10T06:00:00Z", "2026-10-11T06:00:00Z", 210.0))
        p = dotazy.presnost(spojeni, slubice, "H")
        self.assertEqual(p["predstih"][0]["setrvalost"], 15.0)
        self.assertEqual(p["predstih"][0]["abs_chyba_setrvalost"], 5.0)
        u = dotazy.presnost_uzemi(spojeni, dni=30)["stanice"]
        self.assertEqual(u[0]["predstih"]["24"]["setrvalost"], 15.0)

    def test_vystrahy(self):
        v = self.json("/api/vystrahy")
        self.assertEqual((v["zkontrolovano"], [x["nazev"] for x in v["vystrahy"]]), ("2026-12-24T15:00:00Z", ["hydrologické sucho"]))


if __name__ == "__main__":
    unittest.main()
