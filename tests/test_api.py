"""Testy webového API (backend/api.py) a čtení z databáze (backend/dotazy.py) přes TestClient."""

import csv
import hashlib
import io
import json
import math
import mimetypes
import os
import re
import sqlite3
import tempfile
import time
import unittest
from concurrent.futures.process import BrokenProcessPool
from datetime import datetime, timedelta, timezone
from unittest import mock

from fastapi.testclient import TestClient

from backend import api, db, dotazy, export
from backend.pipeline import load, parse
from tests.test_imgw import SIENIAWKA, STAZENO, obal_imgw, zaznam_imgw
from tests.test_parse import vzorek_krivka, vzorek_mdq, vzorek_monq, vzorek_ny

A = "0-203-1-294000"  # Bohumín: SPA podle H, předpověď, historická data
B = "0-203-1-277000"  # Šance pod nádrží: SPA podle Q, teplota
C = "0-203-1-247900"  # Odry náhon: bez limitů SPA, jen limit sucha
D = "0-203-1-001000"  # Špindlerův Mlýn: mimo zájmové území
E = "0-203-1-257000"  # Svinov: poslední měření o 36 h starší
F = "0-203-1-999999"  # umělá: bez souřadnic a bez dat
G = "0-203-1-888888"  # umělá: poslední měření přesně 6 h před nejnovějším, výpadek před 3 h
K = "0-203-1-777777"  # umělá: poslední měření 6 h 10 min před nejnovějším

NEJNOVEJSI = "2026-10-18T12:00:00Z"

CH = "IMGW-149180020"  # Chałupki (PL-01): průtok pod SNQ, charakteristiky, ledové jevy, denní data z archivu
SI = "IMGW-150140020"  # Sieniawka (PL-07): poplachový stav, bez charakteristik
PL_NEJNOVEJSI = "2026-10-10T11:30:00Z"  # o 8 dní starší než data ČHMÚ, stáří se hlídá zvlášť po poskytovatelích
# vyjmenované sloupce, aby testy nerozbilo přidání dalších (např. provider)
SLOUPCE_STANICE = "station_id, dbc, name, stream, lat, lon, spa_typ, has_forecast, area_km2, hlgp4, chp_2, source_created"
VLOZ_STANICI = f"INSERT INTO station ({SLOUPCE_STANICE}) VALUES ({', '.join(['?'] * 12)})"


def casy(od: str, do: str, minut: int = 10) -> list[str]:
    cas = datetime.fromisoformat(od[:-1]).replace(tzinfo=timezone.utc)
    konec = datetime.fromisoformat(do[:-1]).replace(tzinfo=timezone.utc)
    vysledek = []
    while cas <= konec:
        vysledek.append(cas.strftime("%Y-%m-%dT%H:%M:%SZ"))
        cas += timedelta(minutes=minut)
    return vysledek


def vodni_stav_a(ts: str) -> float:
    # 150 cm, od 18. 10. 9:00 lineárně roste na 170 cm ve 12:00
    if ts <= "2026-10-18T09:00:00Z":
        return 150.0
    minut = (datetime.fromisoformat(ts[:-1]) - datetime(2026, 10, 18, 9)).total_seconds() / 60
    return 150 + minut / 180 * 20


def postav_databazi(cesta: str) -> None:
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
        spojeni.executemany(VLOZ_STANICI, [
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
            if not "2026-10-18T08:20:00Z" <= ts <= "2026-10-18T09:00:00Z":  # výpadek pro test tendence
                mereni.append((C, "H", ts, 20.0))
        for ts in casy("2026-10-18T00:00:00Z", "2026-10-18T06:00:00Z"):
            if ts not in ("2026-10-18T02:50:00Z", "2026-10-18T03:00:00Z"):  # chybí 3:00, stačí 2:40
                mereni.append((G, "H", ts, 100.0 if ts < "2026-10-18T03:00:00Z" else 118.0))
        for ts in casy("2026-10-18T00:00:00Z", "2026-10-18T05:50:00Z"):
            mereni.append((K, "H", ts, 100.0))
        for ts in casy("2026-10-16T00:00:00Z", "2026-10-17T00:00:00Z"):
            mereni.append((E, "H", ts, 250.0))
        mereni.append((D, "H", "2026-10-18T13:00:00Z", 80.0))  # novější než území, nepočítá se
        # přelom roku: ověřené HD v prosinci (29. 12. NULL doplní provozní H), 31. 12. má přednost ověřené
        for ts in casy("2025-12-01T00:00:00Z", "2025-12-31T00:00:00Z", 24 * 60):
            mereni.append((A, "HD", ts, None if ts.startswith("2025-12-29") else 140.0))
            mereni.append((A, "QD", ts, 5.0))
        for ts in casy("2025-12-29T00:00:00Z", "2025-12-29T23:50:00Z"):
            mereni.append((A, "H", ts, 555.0))
        for ts in casy("2025-12-31T00:00:00Z", "2026-01-05T23:50:00Z"):
            mereni.append((A, "H", ts, 999.0 if ts < "2026-01-01" else 160.0))
        for mesic in range(1, 13):
            mereni.append((A, "QM", f"2025-{mesic:02d}-01T00:00:00Z", float(mesic)))
        for ts in casy("2025-01-01T00:00:00Z", "2025-12-31T00:00:00Z", 24 * 60):
            mereni.append((A, "TD", ts, 8.0))
        mereni.append((A, "HC", "2024-05-01T06:00:00Z", 120.0))
        mereni.append((A, "H", "2026-10-09T12:00:00Z", None))
        spojeni.executemany("INSERT INTO observation VALUES (?, ?, ?, ?)", mereni)

        predpovedi = []
        for pocatek, posun in (("2026-10-17T05:00:00Z", 0.0), ("2026-10-18T05:00:00Z", 10.0)):
            for i, ts in enumerate(casy(pocatek, "2026-10-21T00:00:00Z", 60)[:66]):
                predpovedi.append((A, "H_F", pocatek, ts, 150.0 + i + posun))
                predpovedi.append((A, "Q_F", pocatek, ts, 9.0 + posun))
        for i, ts in enumerate(casy("2026-10-16T05:00:00Z", "2026-10-19T00:00:00Z", 60)[:66]):
            predpovedi.append((K, "H_F", "2026-10-16T05:00:00Z", ts, 250.0 + i))  # dosáhne 315 cm (1. SPA)
        spojeni.executemany("INSERT INTO forecast VALUES (?, ?, ?, ?, ?)", predpovedi)

    # charakteristiky a křivka Bohumína ze vzorků, u stanice C jen N-leté průtoky
    for data in (vzorek_mdq(), vzorek_monq(), vzorek_ny()):
        load.zapis(spojeni, parse.rozeber_charakteristiky(data))
    load.zapis(spojeni, parse.rozeber_mernou_krivku(vzorek_krivka()))
    jen_n_lete = vzorek_ny()
    jen_n_lete["objID"] = C
    load.zapis(spojeni, parse.rozeber_charakteristiky(jen_n_lete))
    spojeni.close()


def pridej_polske(cesta: str) -> None:
    """Dvě polské stanice z API IMGW zařazené do dílčích povodí a k nim údaje z archivu IMGW u Chałupek.

    Půlroční charakteristiky průtoku 1990 až 2020: rok 1990 má jen letní a 2020 jen zimní půlrok, ostatní
    roky minimum 10 (zimní 12, v roce 2000 jen 4) a maximum 150 (v roce 1997 povodeň 1830). Měsíční průtoky
    1991 až 2020 jsou rovné pořadí měsíce v hydrologickém roce (listopad 1, leden 3, říjen 12).
    """
    spojeni = db.pripoj(cesta)
    try:
        load.zapis(spojeni, parse.rozeber_imgw(obal_imgw(zaznam_imgw(), zaznam_imgw(SIENIAWKA, stan_wody="205"))))
        load.zapis_povodi_imgw(spojeni, {CH: "PL-01", SI: "PL-07"})
        obdobi = [(CH, "Q", 1990, 14, 1, 1.0, "1990-08-15", "1990-08-15", 1),
                  (CH, "Q", 1990, 14, 3, 90.0, "1990-05-02", "1990-05-02", 1)]
        for rok in range(1991, 2021):
            obdobi += [(CH, "Q", rok, 13, 1, 4.0 if rok == 2000 else 12.0, f"{rok - 1}-12-01", f"{rok - 1}-12-02", 1),
                       (CH, "Q", rok, 13, 3, 100.0, f"{rok}-03-01 06:00", f"{rok}-03-01 06:00", 1),
                       (CH, "Q", rok, 15, 2, 40.0, None, None, None)]
            if rok < 2020:
                obdobi += [(CH, "Q", rok, 14, 1, 10.0, f"{rok}-08-01", f"{rok}-08-20", 1),
                           (CH, "Q", rok, 14, 3, 1830.0 if rok == 1997 else 150.0, f"{rok}-07-08 06:00",
                            f"{rok}-07-08 06:00", 1)]
            for poradi in range(1, 13):
                obdobi += [(CH, "Q", rok, poradi, 2, float(poradi), None, None, None),
                           (CH, "Q", rok, poradi, 1, poradi - (0.75 if rok == 1995 else 0.5), None, None, None),
                           (CH, "Q", rok, poradi, 3, poradi + (15.0 if rok == 2005 else 10.0), None, None, None)]
                if poradi != 6 or rok < 2010:   # duben vodního stavu má jen 19 let, normály stavu se nevrátí
                    obdobi.append((CH, "H", rok, poradi, 2, 100.0 + poradi, None, None, None))
        jevy = [(CH, "2009-12-20", 3, 3, None, None), (CH, "2009-12-21", 4, 10, 12.0, None),
                (CH, "2009-12-22", 4, 10, 15.0, None), (CH, "2010-01-05", 5, None, None, None),
                (CH, "2010-07-01", None, None, None, "101"), (CH, "2012-02-01", 1, None, None, None),
                (CH, "2012-02-02", 77, None, None, None), (CH, "2014-06-15", None, None, None, "230")]
        mereni = []
        for den in casy("2019-01-01T00:00:00Z", "2020-10-31T00:00:00Z", 24 * 60):
            srpen = "2019-08-01" <= den < "2019-08-11"
            mereni.append((CH, "QD", den, 5.0 if srpen else 20.0))
            mereni.append((CH, "HD", den, {"2019-03-01": 310.0, "2019-03-02": 450.0, "2019-03-03": 420.0,
                                           "2019-03-04": 300.0, "2019-03-05": 299.0}.get(den[:10], 150.0)))
        for den in casy("2026-09-11T06:00:00Z", "2026-10-09T06:00:00Z", 24 * 60):
            mereni.append((CH, "Q", den, 5.0))   # provozní průtok pro přehled povodí, poslední je z API
        with spojeni:
            spojeni.executemany("INSERT INTO period_imgw VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", obdobi)
            spojeni.executemany("INSERT INTO phenomenon_imgw VALUES (?, ?, ?, ?, ?, ?)", jevy)
            spojeni.executemany("INSERT INTO observation VALUES (?, ?, ?, ?)", mereni)
    finally:
        spojeni.close()


def otisk(cesta: str) -> str:
    with open(cesta, "rb") as soubor:
        return hashlib.sha256(soubor.read()).hexdigest()


class SPokusnouDatabazi(unittest.TestCase):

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
        odpoved = self.klient.get(adresa)
        self.assertEqual(odpoved.status_code, kod, odpoved.text)
        return odpoved

    def json(self, adresa: str, kod: int = 200):
        return self.get(adresa, kod).json()


# Čisté funkce bez databáze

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
        self.assertEqual(self.precti("2026-10-18T15:10:00.123Z"), "2026-10-18T15:10:00Z")
        self.assertEqual(self.precti("2026-10-18T15:10:00.5Z"), "2026-10-18T15:10:00Z")

    def test_plus_z_adresy_dorazi_jako_mezera(self):
        self.assertEqual(self.precti("2026-10-18T17:10:00 02:00"), "2026-10-18T15:10:00Z")

    def test_stejne_tvary_na_vsech_verzich_pythonu(self):
        # Python 3.11+ by některé tvary přijal, API je drží jednotně přísně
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

    BOHUMIN = {"H": {"sucho": 144.0, "spa1": 400.0, "spa2": 500.0, "spa3": 600.0, "q50": 686.0},
               "Q": {"sucho": 8.36, "spa1": 288.0, "spa2": 510.0, "spa3": 896.0, "q50": 1450.0}}

    def stav(self, h=None, q=None, spa_typ="H", limity=None):
        return dotazy.urci_stav(spa_typ, self.BOHUMIN if limity is None else limity, h, q)

    def test_stupne_podle_vodniho_stavu(self):
        self.assertEqual(self.stav(h=399.9, q=100), "normalni")
        self.assertEqual(self.stav(h=400, q=100), "spa1")
        self.assertEqual(self.stav(h=500, q=100), "spa2")
        self.assertEqual(self.stav(h=650, q=100), "spa3")
        self.assertEqual(self.stav(h=686, q=100), "extremni")

    def test_extremni_jen_ve_3_spa(self):
        # Fulnek: Q50 (182) je pod 3. SPA (230)
        fulnek = {"H": {"sucho": 10.0, "spa1": 140.0, "spa2": 180.0, "spa3": 230.0, "q50": 182.0}}
        self.assertEqual(self.stav(h=200, limity=fulnek), "spa2")
        self.assertEqual(self.stav(h=230, limity=fulnek), "extremni")

    def test_stupne_podle_prutoku_u_spa_typ_q(self):
        sance = {"H": {"sucho": 30.0}, "Q": {"sucho": 0.26, "spa1": 50.0, "spa2": 80.0, "spa3": 120.0, "q50": 200.0}}
        self.assertEqual(self.stav(h=9999, q=10, spa_typ="Q", limity=sance), "normalni")
        self.assertEqual(self.stav(h=10, q=80, spa_typ="Q", limity=sance), "spa2")

    def test_sucho_podle_prutoku_pod_q355(self):
        self.assertEqual(self.stav(h=150, q=8.35), "sucho")
        self.assertEqual(self.stav(h=150, q=8.36), "normalni")  # ostře pod Q355

    def test_sucho_podle_vodniho_stavu_bez_prutoku(self):
        self.assertEqual(self.stav(h=144), "sucho")
        self.assertEqual(self.stav(h=145), "normalni")

    def test_prutok_ma_u_sucha_prednost(self):
        self.assertEqual(self.stav(h=140, q=9.0), "normalni")

    def test_extremni_podle_prutoku(self):
        sance = {"Q": {"sucho": 0.26, "spa1": 50.0, "spa2": 80.0, "spa3": 120.0, "q50": 200.0}}
        self.assertEqual(self.stav(q=199.9, spa_typ="Q", limity=sance), "spa3")
        self.assertEqual(self.stav(q=200, spa_typ="Q", limity=sance), "extremni")

    def test_zaporny_vodni_stav(self):
        # Zlaté Hory mají limit sucha -3 cm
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
        self.assertEqual(self.stav(h=100, spa_typ="Q", limity=sance), "bez_dat")

    def test_tendence_podle_hpps(self):
        for zmena, ocekavana in ((None, None), (0, "setrvaly"), (15, "setrvaly"), (15.1, "stoupajici"),
                                 (30, "stoupajici"), (30.1, "rychle_stoupajici"), (-10, "setrvaly"),
                                 (-10.1, "klesajici"), (-20, "klesajici"), (-20.1, "rychle_klesajici")):
            with self.subTest(zmena=zmena):
                self.assertEqual(dotazy.urci_tendenci(zmena), ocekavana)


class TestPolskychStavu(unittest.TestCase):

    GOZDOWICE = {"H": {"vystrazny": 440.0, "poplachovy": 500.0}, "Q": {"sucho": 221.8}}

    def stav(self, h=None, q=None, limity=None):
        return dotazy.urci_stav_imgw(self.GOZDOWICE if limity is None else limity, h, q)

    def test_vystrazny_a_poplachovy_vcetne_limitu(self):
        self.assertEqual(self.stav(h=439.9, q=300), "normalni")
        self.assertEqual(self.stav(h=440, q=300), "pl_vystrazny")
        self.assertEqual(self.stav(h=499.9, q=300), "pl_vystrazny")
        self.assertEqual(self.stav(h=500, q=300), "pl_poplachovy")

    def test_sucho_ostre_pod_snq(self):
        self.assertEqual(self.stav(h=200, q=221.8), "normalni")
        self.assertEqual(self.stav(h=200, q=221.7), "sucho")
        self.assertEqual(self.stav(q=100), "sucho")   # bez vodního stavu stačí průtok

    def test_vysoky_stav_ma_prednost_pred_suchem(self):
        self.assertEqual(self.stav(h=450, q=100), "pl_vystrazny")

    def test_jen_jeden_limit(self):
        self.assertEqual(self.stav(h=300, limity={"H": {"vystrazny": None, "poplachovy": 280.0}}), "pl_poplachovy")
        self.assertEqual(self.stav(h=250, limity={"H": {"vystrazny": None, "poplachovy": 280.0}}), "normalni")

    def test_bez_limitu_a_bez_dat(self):
        self.assertEqual(self.stav(h=300, limity={}), "bez_limitu")
        self.assertEqual(self.stav(h=300, q=10, limity={"Q": {"sucho": 5.0}}), "bez_limitu")
        self.assertEqual(self.stav(h=300, q=1, limity={"Q": {"sucho": 5.0}}), "sucho")
        self.assertEqual(self.stav(), "bez_dat")
        self.assertEqual(self.stav(q=300), "bez_dat")   # limity jsou pro vodní stav, ten chybí

    def test_polske_stavy_maji_nazvy(self):
        for kod in ("pl_vystrazny", "pl_poplachovy"):
            self.assertIn(kod, dotazy.STAVY)


# API na pokusné databázi

class TestPrehledu(SPokusnouDatabazi):

    def test_info(self):
        info = self.json("/api/info")
        self.assertEqual(info["posledni_mereni"], NEJNOVEJSI)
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
        e = self.prvky[E]["properties"]
        self.assertEqual((e["cas"], e["H"]), (None, None))

    def test_hranice_stari_dat(self):
        g, k = self.prvky[G]["properties"], self.prvky[K]["properties"]
        self.assertEqual((g["cas"], g["H"]), ("2026-10-18T06:00:00Z", 118.0))  # přesně 6 h: ještě aktuální
        self.assertEqual((k["cas"], k["H"]), (None, None))  # 6 h 10 min: už staré

    def test_tendence(self):
        a = self.prvky[A]["properties"]
        self.assertEqual((a["zmena_3h"], a["tendence"]), (20.0, "stoupajici"))
        self.assertEqual(self.prvky[B]["properties"]["tendence"], "setrvaly")
        self.assertIsNone(self.prvky[E]["properties"]["tendence"])

    def test_tendence_pri_vypadku(self):
        g = self.prvky[G]["properties"]  # 3:00 chybí, bere 2:40 (v toleranci 30 min)
        self.assertEqual((g["zmena_3h"], g["tendence"]), (18.0, "stoupajici"))
        c = self.prvky[C]["properties"]  # 8:20-9:00 chybí, 8:10 už je mimo toleranci
        self.assertEqual((c["zmena_3h"], c["tendence"]), (None, None))

    def test_predpoved(self):
        self.assertTrue(self.prvky[A]["properties"]["predpoved"])
        self.assertFalse(self.prvky[E]["properties"]["predpoved"])  # podle tabulky forecast, ne katalogu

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
        self.assertEqual(rady["QM"]["od"], "2025-01-01T00:00:00Z")
        self.assertEqual(rady["QM"]["do"], "2025-12-01T00:00:00Z")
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
        # 15 dní by jinak bylo po hodinách, ale ty začínají až 31. 12.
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
        # nezakódované + v query stringu přijde jako mezera
        rada = self.rada("od=2026-10-18T13:00:00+02:00&do=2026-10-18T13:30:00+02:00&krok=puvodni")
        self.assertEqual([b["cas"] for b in rada["body"]][:1], ["2026-10-18T11:00:00Z"])
        self.assertEqual(len(rada["body"]), 4)

    def test_mesicni_prutoky(self):
        rada = self.rada("velicina=Q&od=2025-01-01&do=2025-12-31&krok=mesic")
        self.assertEqual([b["hodnota"] for b in rada["body"]], [float(m) for m in range(1, 13)])
        self.assertTrue(all(b["overeno"] for b in rada["body"]))

    def test_vychozi_okno_podle_nejnovejsi_rady(self):
        self.assertEqual(self.rada("velicina=T", stanice="277000")["krok"], "puvodni")
        rada = self.rada("velicina=T")
        self.assertEqual((rada["krok"], rada["od"], rada["do"]),
                         ("den", "2024-12-31T00:00:00Z", "2025-12-31T23:59:59Z"))
        self.assertEqual(len(rada["body"]), 365)
        prazdna = self.rada("velicina=T", stanice="247900")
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
            with self.assertRaises(dotazy.ChybaParametru):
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

    def test_nejvyssi_hodnota_behu(self):
        nejvyssi = self.json("/api/stanice/294000/predpoved")["nejvyssi"]
        self.assertEqual(nejvyssi, {"cas": "2026-10-20T22:00:00Z", "hodnota": 225.0, "stav": "normalni",
                                    "stav_nazev": "Normální stav"})
        # v Bohumíně se SPA vyhlašují podle H, takže u Q se stav neurčuje
        nejvyssi = self.json("/api/stanice/294000/predpoved?velicina=Q")["nejvyssi"]
        self.assertEqual(nejvyssi, {"cas": "2026-10-18T05:00:00Z", "hodnota": 19.0, "stav": None,
                                    "stav_nazev": None})
        nejvyssi = self.json(f"/api/stanice/{K}/predpoved")["nejvyssi"]
        self.assertEqual((nejvyssi["hodnota"], nejvyssi["stav"]), (315.0, "spa1"))
        self.assertIsNone(self.json("/api/stanice/257000/predpoved")["nejvyssi"])

    def test_behy_s_hodnotami(self):
        vysledek = self.json("/api/stanice/294000/behy")
        self.assertEqual([b["pocatek"] for b in vysledek["behy"]], ["2026-10-17T05:00:00Z", "2026-10-18T05:00:00Z"])
        self.assertEqual([len(b["body"]) for b in vysledek["behy"]], [66, 66])
        self.assertEqual(vysledek["behy"][1]["body"][0], {"cas": "2026-10-18T05:00:00Z", "hodnota": 160.0})
        self.assertEqual(vysledek["jednotka"], "cm")
        self.assertEqual([b["pocatek"] for b in self.json("/api/stanice/294000/behy?od=2026-10-18")["behy"]],
                         ["2026-10-18T05:00:00Z"])
        self.assertEqual([b["pocatek"] for b in self.json("/api/stanice/294000/behy?do=2026-10-17")["behy"]],
                         ["2026-10-17T05:00:00Z"])
        self.assertEqual([b["pocatek"] for b in self.json("/api/stanice/294000/behy?pocet=1")["behy"]],
                         ["2026-10-18T05:00:00Z"])
        self.assertEqual(self.json("/api/stanice/257000/behy")["behy"], [])
        self.json("/api/stanice/294000/behy?od=2026-10-19&do=2026-10-18", kod=422)
        self.json("/api/stanice/294000/behy?pocet=101", kod=422)

    def test_presnost(self):
        # Běhy jsou 150 + předstih a 160 + předstih; měření od 9:00 roste na 170 cm ve 12:00.
        presnost = self.json("/api/stanice/294000/presnost")
        self.assertEqual((presnost["behu"], presnost["od"], presnost["do"]),
                         (2, "2026-10-17T05:00:00Z", "2026-10-18T05:00:00Z"))
        self.assertEqual(presnost["jednotka"], "cm")
        predstih = {p["hodin"]: p for p in presnost["predstih"]}
        self.assertEqual(sorted(predstih), list(range(32)))
        self.assertEqual(predstih[0], {"hodin": 0, "dvojic": 2, "chyba": 5.0, "abs_chyba": 5.0, "kv_chyba": 7.07107,
                                       "max_chyba": 10.0, "setrvalost": 0.0, "abs_chyba_setrvalost": 5.0,
                                       "dvojic_setrvalost": 2})
        self.assertEqual(predstih[7], {"hodin": 7, "dvojic": 2, "chyba": 2.0, "abs_chyba": 5.0, "kv_chyba": 5.38516,
                                       "max_chyba": 7.0, "setrvalost": 10.0, "abs_chyba_setrvalost": 5.0,
                                       "dvojic_setrvalost": 2})
        self.assertEqual((predstih[29]["dvojic"], predstih[29]["chyba"]), (1, 22.3333))

    def test_presnost_setrvaly_stav_z_mereni_pred_pocatkem(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as slozka:
            spojeni = db.pripoj(os.path.join(slozka, "hydro.sqlite"))
            try:
                with spojeni:
                    spojeni.executemany("INSERT INTO indicator VALUES (?, ?, 'CM', 'cm', '2026-10-17T23:00:04Z')",
                                        [("H", "Vodní stav"), ("H_F", "Modelová předpověď vodního stavu")])
                    spojeni.execute(VLOZ_STANICI, (A, "294000", "Bohumín", "Odra", 49.9, 18.3, "H", 1, None, None,
                                                   "2-03", "2026-10-17T23:00:04Z"))
                    # 1. běh: v 4:50 naměřeno 100 (5:00 při vydání ještě nebylo známé); 2. běh: předchozí měření je starší než 1 h
                    spojeni.executemany("INSERT INTO observation VALUES (?, 'H', ?, ?)", [
                        (A, "2026-10-10T04:50:00Z", 100.0), (A, "2026-10-10T05:00:00Z", 200.0),
                        (A, "2026-10-10T06:00:00Z", 200.0), (A, "2026-10-11T03:00:00Z", 50.0),
                        (A, "2026-10-11T05:00:00Z", 60.0), (A, "2026-10-11T06:00:00Z", 70.0)])
                    spojeni.executemany("INSERT INTO forecast VALUES (?, 'H_F', ?, ?, ?)", [
                        (A, "2026-10-10T05:00:00Z", "2026-10-10T05:00:00Z", 190.0),
                        (A, "2026-10-10T05:00:00Z", "2026-10-10T06:00:00Z", 210.0),
                        (A, "2026-10-11T05:00:00Z", "2026-10-11T05:00:00Z", 60.0),
                        (A, "2026-10-11T05:00:00Z", "2026-10-11T06:00:00Z", 75.0)])
                presnost = dotazy.presnost(spojeni, A, "H")
            finally:
                spojeni.close()
        self.assertEqual(presnost["behu"], 2)
        self.assertEqual(presnost["predstih"], [
            {"hodin": 0, "dvojic": 2, "chyba": -5.0, "abs_chyba": 5.0, "kv_chyba": 7.07107, "max_chyba": 10.0,
             "setrvalost": 100.0, "abs_chyba_setrvalost": 10.0, "dvojic_setrvalost": 1},
            {"hodin": 1, "dvojic": 2, "chyba": 7.5, "abs_chyba": 7.5, "kv_chyba": 7.90569, "max_chyba": 10.0,
             "setrvalost": 100.0, "abs_chyba_setrvalost": 10.0, "dvojic_setrvalost": 1},
        ])

    def test_presnost_v_okne_a_pro_prutok(self):
        presnost = self.json("/api/stanice/294000/presnost?od=2026-10-18")
        self.assertEqual((presnost["behu"], len(presnost["predstih"])), (1, 8))
        prutok = self.json("/api/stanice/294000/presnost?velicina=Q")
        self.assertEqual((prutok["predstih"][0]["chyba"], prutok["predstih"][0]["setrvalost"]), (5.0, 0.0))
        self.assertEqual(prutok["jednotka"], "m3/s")
        bez = self.json("/api/stanice/257000/presnost")
        self.assertEqual((bez["behu"], bez["od"], bez["predstih"]), (0, None, []))
        self.json("/api/stanice/294000/presnost?velicina=T", kod=422)

    def test_prazdny_parametr_od_nebo_do_odmitne(self):
        self.json("/api/stanice/294000/rada?od=", kod=422)
        self.json("/api/stanice/294000/rada?do=", kod=422)

    def test_krok_puvodni_najde_posledni_provozni_mereni_i_kdyz_denni_je_novejsi(self):
        spojeni = db.pripoj(":memory:")
        self.addCleanup(spojeni.close)
        with spojeni:
            spojeni.executemany("INSERT INTO indicator VALUES (?, ?, 'CM', 'cm', '2026-10-18T00:00:00Z')",
                                [("H", "Vodní stav"), ("HD", "Denní vodní stav")])
            spojeni.execute(VLOZ_STANICI, (A, "294000", "Bohumín", "Odra", 49.9, 18.3, "H", 0, None, None,
                                           "2-03", "2026-10-18T00:00:00Z"))
            spojeni.executemany("INSERT INTO observation VALUES (?, ?, ?, ?)", [
                (A, "H", "2026-09-01T10:00:00Z", 150.0),
                (A, "HD", "2026-10-15T00:00:00Z", 160.0),
            ])
        r = dotazy.rada(spojeni, A, "H", krok="puvodni")
        self.assertEqual([b["hodnota"] for b in r["body"]], [150.0])

    def test_info_posledni_predpoved_bere_i_prutok_a_stara_chmu_zmizi_z_prehledu(self):
        spojeni = db.pripoj(":memory:")
        self.addCleanup(spojeni.close)
        with spojeni:
            spojeni.executemany("INSERT INTO indicator VALUES (?, ?, 'M3_S', 'm3/s', '2026-10-18T00:00:00Z')",
                                [("Q", "Průtok"), ("Q_F", "Předpověď průtoku")])
            spojeni.execute(VLOZ_STANICI, (A, "294000", "Bohumín", "Odra", 49.9, 18.3, "Q", 1, None, None,
                                           "2-03", "2026-10-18T00:00:00Z"))
            spojeni.execute(VLOZ_STANICI, (B, "257000", "Stará", "Odra", 49.8, 18.2, "Q", 1, None, None,
                                           "2-03", "2026-10-18T00:00:00Z"))
            spojeni.execute("INSERT INTO observation VALUES (?, 'Q', '2026-10-18T12:00:00Z', 40.0)", (A,))
            spojeni.executemany("INSERT INTO forecast VALUES (?, 'Q_F', ?, ?, ?)", [
                (A, "2026-10-18T05:00:00Z", "2026-10-19T05:00:00Z", 45.0),
                (B, "2026-09-01T05:00:00Z", "2026-09-02T05:00:00Z", 30.0),
            ])
        self.assertEqual(dotazy.info(spojeni)["posledni_predpoved"], "2026-10-18T05:00:00Z")
        self.assertEqual([p["stanice"] for p in dotazy.prehled_predpovedi(spojeni, zdroj="chmu")], [A])

    def test_rocni_imgw_scita_vyskyty_pri_stejnem_maximu(self):
        spojeni = db.pripoj(":memory:")
        self.addCleanup(spojeni.close)
        with spojeni:
            spojeni.execute(VLOZ_STANICI.replace("VALUES (", "VALUES (").replace(", ?)", ", ?)"),
                            (A, "149180020", "Chałupki", "Odra", 49.9, 18.3, None, 0, None, None, None, "2026-10-18T00:00:00Z"))
            spojeni.executemany("INSERT INTO period_imgw VALUES (?, 'Q', 2020, ?, 3, 50.0, ?, ?, ?)", [
                (A, 13, "2020-02-01", "2020-02-01", 2),
                (A, 14, "2020-07-01", "2020-07-01", 1),
            ])
        self.assertEqual(dotazy.rocni_imgw(spojeni, A, "Q")[2020]["maximum_vyskytu"], 3)


class TestCharakteristik(SPokusnouDatabazi):

    def test_detail_s_charakteristikami(self):
        detail = self.json("/api/stanice/294000")
        ch = detail["charakteristiky"]
        self.assertEqual((ch["prumerny_prutok"], ch["prumerna_srazka"], ch["obdobi"]), (41, 795, "1991 - 2020"))
        self.assertEqual(ch["m_denni"][0], {"m": 30, "q": 88.6})
        self.assertEqual(len(ch["m_denni"]), 13)
        self.assertEqual(ch["mesicni"][6], {"mesic": 7, "prumer": 45.1, "min": 6.44, "max": 1830})
        self.assertEqual(ch["mesicni_obdobi"], "1991 - 2020")
        self.assertEqual(ch["n_lete"][-1], {"n": 100, "q": 1810})
        self.assertEqual(ch["n_lete_vyhodnoceno"], "2014")
        self.assertEqual(detail["merna_krivka"], {"cislo": "65", "platnost_od": "2025-07-28", "platnost_do": None,
                                                  "bodu": 10, "h_od": 100, "h_do": 750})

    def test_jen_nektere_charakteristiky(self):
        detail = self.json(f"/api/stanice/{C}")
        ch = detail["charakteristiky"]
        self.assertEqual((ch["prumerny_prutok"], ch["m_denni"], ch["mesicni"], ch["obdobi"]), (None, [], [], None))
        self.assertEqual(len(ch["n_lete"]), 7)
        self.assertIsNone(detail["merna_krivka"])

    def test_stanice_bez_charakteristik(self):
        detail = self.json("/api/stanice/277000")
        self.assertIsNone(detail["charakteristiky"])
        self.assertIsNone(detail["merna_krivka"])

    def test_merna_krivka(self):
        krivka = self.json("/api/stanice/294000/merna-krivka")
        self.assertEqual((krivka["cislo"], krivka["platnost_od"], krivka["jednotka_h"], krivka["jednotka_q"]),
                         ("65", "2025-07-28", "cm", "m3/s"))
        self.assertEqual(krivka["body"][0], {"h": 100, "q": 2.75})
        self.assertEqual(len(krivka["body"]), 10)
        bez = self.json("/api/stanice/277000/merna-krivka")
        self.assertEqual((bez["cislo"], bez["body"]), (None, []))
        self.json("/api/stanice/123456/merna-krivka", kod=404)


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

    def test_export_bezpecny_nazev_souboru_a_xlsx_bez_vzorcu(self):
        import openpyxl
        stanice = {"dbc": '294/000"x', "nazev": "=SUM(A1:A2)", "tok": "+Odra", "id": A, "povodi": "2-03",
                   "povodi_nazev": "@Ostravice", "zdroj": "chmu"}
        _, _, jmeno = export.vytvor(self.databaze, stanice, "H", "2026-10-18T11:00Z", "2026-10-18T12:00Z",
                                    "puvodni", "csv", 1000, "cs")
        self.assertEqual(jmeno, "294_000_x_H_puvodni_20261018-20261018.csv")
        obsah, _, _ = export.vytvor(self.databaze, stanice, "H", "2026-10-18T11:00Z", "2026-10-18T12:00Z",
                                    "puvodni", "xlsx", 1000, "cs")
        sesit = openpyxl.load_workbook(io.BytesIO(obsah))
        info = sesit["Informace"]
        for radek in (1, 2):
            self.assertEqual(info.cell(radek, 2).data_type, "s")
        self.assertEqual((info.cell(1, 2).value, info.cell(2, 2).value), ('=SUM(A1:A2) (294/000"x)', "+Odra"))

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

    def test_csv_anglicky(self):
        odpoved = self.get("/api/stanice/294000/export?od=2025-12-31&do=2026-01-01&krok=den&jazyk=en")
        radky = list(csv.reader(io.StringIO(odpoved.content.decode("utf-8"))))
        self.assertEqual(radky[0], ["time_utc", "time_local", "mean", "min", "max", "verified"])
        self.assertEqual(radky[1], ["2025-12-31T00:00:00Z", "2025-12-31T01:00:00+01:00", "140.0", "", "", "1"])
        self.assertEqual(odpoved.headers["content-disposition"],
                         'attachment; filename="294000_H_den_20251231-20260101.csv"')

    def test_xlsx_anglicky(self):
        from openpyxl import load_workbook
        odpoved = self.get("/api/stanice/294000/export?od=2026-10-18T11:00Z&do=2026-10-18T12:00Z"
                           "&krok=puvodni&format=xlsx&jazyk=en")
        kniha = load_workbook(io.BytesIO(odpoved.content))
        self.assertEqual(kniha.sheetnames, ["Data", "Information"])
        radky = list(kniha["Data"].iter_rows(values_only=True))
        self.assertEqual(radky[0], ("Time (UTC)", "Time (local)", "Value [cm]", "Verified"))
        self.assertEqual(radky[1][3], "no")
        self.assertEqual(kniha["Data"]["A2"].number_format, "yyyy-mm-dd hh:mm")
        informace = dict(kniha["Information"].iter_rows(values_only=True))
        self.assertEqual(informace["Quantity"], "Water level [cm]")
        self.assertEqual(informace["CHMI series"], "H = Water level (operational, not verified, 7 points)")
        self.assertIn("Czech Hydrometeorological Institute", informace["Data source"])

    def test_chybny_jazyk(self):
        self.get("/api/stanice/294000/export?jazyk=de", kod=422)

    def test_chybny_parametr_z_procesu_exportu(self):
        self.assertIn("není datum", self.json("/api/stanice/294000/export?od=zitra", kod=422)["detail"])

    def test_prazdny_export(self):
        odpoved = self.get("/api/stanice/999999/export")
        self.assertEqual(odpoved.headers["content-disposition"], 'attachment; filename="999999_H_puvodni.csv"')
        self.assertEqual(odpoved.content.decode("utf-8"), "cas_utc,cas_mistni,hodnota,overeno\r\n")

    def test_po_limitu_export_skonci_a_dalsi_uz_jde(self):
        adresa = "/api/stanice/294000/export?od=2026-10-18T11:00Z&do=2026-10-18T12:00Z&krok=puvodni&format="
        for format_souboru in ("csv", "xlsx"):
            with mock.patch.object(api, "LIMIT_EXPORTU_S", -1):   # vyprší hned, i s hrubšími hodinami na Windows
                chyba = self.json(adresa + format_souboru, kod=504)
            self.assertIn("zvolte kratší období", chyba["detail"])
            self.get(adresa + format_souboru)

    def test_limit_prerusi_i_dlouhy_dotaz(self):
        dlouhy = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n LIMIT 50000000) SELECT count(*) FROM n"
        with mock.patch.object(dotazy, "rada", lambda spojeni, *_, **__: spojeni.execute(dlouhy).fetchone()):
            with self.assertRaises(export.VyprselLimit):
                export.vytvor(self.databaze, {"id": A, "dbc": "294000"}, "H", None, None, "puvodni", "csv", 1000,
                              limit_s=0.05)

    def test_jina_chyba_databaze_neni_limit(self):
        with mock.patch.object(dotazy, "rada", lambda spojeni, *_, **__: spojeni.execute("SELECT * FROM neni")):
            with self.assertRaises(sqlite3.OperationalError):
                export.vytvor(self.databaze, {"id": A, "dbc": "294000"}, "H", None, None, "puvodni", "csv", 1000,
                              limit_s=60)

    def test_export_zalozi_novy_proces_kdyz_stary_mezitim_skoncil(self):
        skonceny = mock.Mock(**{"submit.side_effect": BrokenProcessPool()})
        with mock.patch.object(api, "_proces", skonceny):
            self.get("/api/stanice/294000/export?od=2026-10-18T11:00Z&do=2026-10-18T12:00Z&krok=puvodni")
            self.assertIsNot(api._proces, skonceny)
            api._zrus_proces_exportu()


class SPolskymiStanicemi(SPokusnouDatabazi):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        pridej_polske(cls.databaze)


class TestPolskychStanic(SPolskymiStanicemi):

    def setUp(self):
        self.prvky = {p["id"]: p for p in self.json("/api/stanice")["features"]}

    def test_info_za_obe_zeme(self):
        info = self.json("/api/info")
        self.assertEqual((info["posledni_mereni"], info["stanic"]), (NEJNOVEJSI, 7))
        imgw = info["imgw"]
        self.assertEqual((imgw["posledni_mereni"], imgw["stanic"], imgw["obdobi_normalu"]), (PL_NEJNOVEJSI, 2, "1991–2020"))
        self.assertEqual(imgw["povodi"][0], {"kod": "PL-01", "nazev": "Horní Odra po Kladskou Nisu",
                                             "nazev_pl": "Odra do Nysy Kłodzkiej",
                                             "toky": "Odra, Olza, Ruda, Kłodnica, Mała Panew, Osobłoga", "stanic": 1})
        self.assertEqual([p["kod"] for p in imgw["povodi"]], ["PL-01", "PL-07"])
        self.assertEqual(imgw["atribuce"], list(dotazy.ATRIBUCE_IMGW))
        self.assertIn({"kod": "pl_poplachovy", "nazev": "Stan alarmowy – poplachový stav"}, info["stavy"])

    def test_seznam_s_ceskymi_i_polskymi(self):
        self.assertEqual(set(self.prvky), {A, B, C, E, F, G, K, CH, SI})
        ch = self.prvky[CH]
        self.assertEqual(ch["geometry"], {"type": "Point", "coordinates": [18.3278, 49.9219]})
        p = ch["properties"]
        self.assertEqual((p["zdroj"], p["dbc"], p["nazev"], p["povodi"], p["spa_podle"], p["predpoved"]),
                         ("imgw", "149180020", "Chałupki", "PL-01", "H", False))
        self.assertEqual((p["km"], p["nula_vodocetu"]), (725.82, 192.727))
        self.assertEqual(self.prvky[A]["properties"]["zdroj"], "chmu")

    def test_stavy_a_staří_dat_po_poskytovatelich(self):
        # Chałupki: stav pod výstražným, Q 7,89 pod SNQ -> sucho, Sieniawka: 205 cm nad poplachovým (200)
        ch, si = self.prvky[CH]["properties"], self.prvky[SI]["properties"]
        self.assertEqual((ch["stav"], ch["cas"], ch["H"], ch["Q"], ch["T"]), ("sucho", PL_NEJNOVEJSI, 143.0, 7.89, None))
        self.assertEqual((si["stav"], si["stav_nazev"], si["T"]), ("pl_poplachovy", "Stan alarmowy – poplachový stav", 8.4))
        self.assertIsNone(ch["tendence"])
        # data ČHMÚ jsou o 8 dní novější, polské stanice přesto nejsou bez aktuálních dat
        self.assertEqual(self.prvky[A]["properties"]["stav"], "normalni")

    def test_filtr_zeme_a_povodi(self):
        ids = lambda adresa: [p["id"] for p in self.json(adresa)["features"]]  # noqa: E731
        self.assertEqual(ids("/api/stanice?zdroj=imgw"), [CH, SI])
        self.assertEqual(set(ids("/api/stanice?zdroj=chmu")), {A, B, C, E, F, G, K})
        self.assertEqual(ids("/api/stanice?povodi=PL-07"), [SI])
        self.assertEqual(ids("/api/stanice?povodi=PL-07&zdroj=chmu"), [])
        self.assertEqual(ids("/api/stanice?povodi=PL-16"), [])
        for spatne in ("povodi=PL-17", "povodi=PL-1", "povodi=pl-01", "zdroj=dwd"):
            self.json(f"/api/stanice?{spatne}", kod=422)

    def test_detail_podle_cisla_i_identifikatoru(self):
        self.assertEqual(self.json("/api/stanice/149180020")["id"], CH)
        self.assertEqual(self.json("/api/stanice/IMGW-149180020")["dbc"], "149180020")
        self.json("/api/stanice/149180021", kod=404)

    def test_detail_limity_a_udaje_imgw(self):
        d = self.json("/api/stanice/149180020")
        self.assertEqual((d["zdroj"], d["povodi"], d["povodi_nazev"]), ("imgw", "PL-01", "Horní Odra po Kladskou Nisu"))
        self.assertEqual(d["limity"]["H"], {"jednotka": "cm", "vystrazny": 300.0, "poplachovy": 420.0,
                                            "katalog": STAZENO})
        # SNQ: průměr ročních minim 1991-2019 (2020 má jen zimní půlrok), 28 let po 10 a rok 2000 se 4
        self.assertEqual(d["limity"]["Q"], {"jednotka": "m3/s", "sucho": dotazy._zaokrouhli(284 / 29),
                                            "obdobi": "1991–2020", "let": 29})
        self.assertEqual(d["aktualni"]["stav"], "sucho")
        self.assertEqual(d["aktualni"]["posledni"]["Q"], {"cas": PL_NEJNOVEJSI, "hodnota": 7.89})
        i = d["imgw"]
        self.assertEqual((i["km"], i["nula_vodocetu"], i["vystrazny"], i["poplachovy"], i["stazeno"]),
                         (725.82, 192.727, 300.0, 420.0, STAZENO))
        self.assertEqual((i["povodi_pl"], i["jevy"]), ("Odra do Nysy Kłodzkiej",
                                                       {"dni": 8, "od": "2009-12-20", "do": "2014-06-15"}))
        self.assertEqual((i["zdroj"], i["atribuce"]), (dotazy.ZDROJ_DAT_IMGW, list(dotazy.ATRIBUCE_IMGW)))
        self.assertEqual(d["predpovedi"], {"H": None, "Q": None})
        self.assertEqual([v["velicina"] for v in d["veliciny"]], ["H", "Q"])

    def test_sieniawka_bez_charakteristik(self):
        d = self.json("/api/stanice/150140020")
        self.assertIsNone(d["charakteristiky"])
        self.assertNotIn("Q", d["limity"])
        self.assertIsNone(d["imgw"]["jevy"])

    def test_charakteristiky_imgw(self):
        c = self.json("/api/stanice/149180020")["charakteristiky"]
        self.assertEqual((c["zdroj"], c["prumerny_prutok"], c["obdobi"], c["min_let"]), ("imgw", 40.0, "1991–2020", 20))
        q = c["veliciny"]["Q"]
        self.assertEqual((q["od"], q["do"], q["let"]), (1990, 2020, 31))
        # NN a WW z celé řady (i z neúplného roku 1990), SN, SS a SW jen za úplné roky normálového období
        self.assertEqual(q["NN"], {"hodnota": 1.0, "datum": "1990-08-15", "rok": 1990})
        self.assertEqual(q["WW"], {"hodnota": 1830.0, "datum": "1997-07-08 06:00", "rok": 1997})
        self.assertEqual((q["SN"], q["SS"], q["SW"]),
                         (dotazy._zaokrouhli(284 / 29), 40.0, dotazy._zaokrouhli((28 * 150 + 1830) / 29)))
        self.assertEqual(q["let_normalu"], {"SN": 29, "SS": 30, "SW": 29})
        self.assertNotIn("H", c["veliciny"])   # vodní stav má jen měsíční charakteristiky

    def test_mesicni_normaly_imgw(self):
        c = self.json("/api/stanice/149180020")["charakteristiky"]
        self.assertEqual([m["mesic"] for m in c["mesicni"]], list(range(1, 13)))
        # leden je 3. měsíc hydrologického roku: průměr měsíčních průměrů, nejmenší měsíční minimum (1995)
        # a největší měsíční maximum (2005)
        self.assertEqual(c["mesicni"][0], {"mesic": 1, "prumer": 3.0, "min": 2.25, "max": 18.0, "let": 30})
        self.assertEqual(c["mesicni"][10], {"mesic": 11, "prumer": 1.0, "min": 0.25, "max": 16.0, "let": 30})
        self.assertEqual(c["mesicni_obdobi"], "1991–2020")
        self.assertEqual(c["mesicni_h"], [])   # duben má jen 19 let, méně než 20

    def test_ledove_jevy_posledni_zima_s_ledem(self):
        j = self.json("/api/stanice/149180020/ledove-jevy")
        self.assertEqual(j["rok"], 2012)
        self.assertEqual(j["dny"][0], {"den": "2012-02-01", "kod": 1, "nazev": "ledová kaše", "nazev_pl": "śryż",
                                       "skupina": "plovouci", "podil": None, "tloustka": None, "zarustani": None})
        self.assertEqual((j["dny"][1]["nazev"], j["dny"][1]["skupina"]), ("jev s kódem 77", None))
        self.assertEqual([s["kod"] for s in j["skupiny"]], ["plovouci", "brehovy", "pokryvka", "zacpa"])
        self.assertEqual(len(j["kody"]), len(dotazy.KODY_LEDU))
        self.assertEqual(j["zdroj"], dotazy.ZDROJ_DAT_IMGW)

    def test_ledove_jevy_po_zimach(self):
        zimy = {z["rok"]: z for z in self.json("/api/stanice/149180020/ledove-jevy")["zimy"]}
        self.assertEqual(list(zimy), [2010, 2012, 2014])
        self.assertEqual(zimy[2010], {"rok": 2010, "dni_ledu": 4, "dni_zarustani": 1, "plovouci": 0, "brehovy": 1,
                                      "pokryvka": 2, "zacpa": 1, "max_tloustka": 15.0, "prvni": "2009-12-20",
                                      "posledni": "2010-01-05"})
        self.assertEqual((zimy[2012]["dni_ledu"], zimy[2012]["plovouci"]), (2, 1))   # neznámý kód je bez skupiny
        self.assertEqual((zimy[2014]["dni_ledu"], zimy[2014]["dni_zarustani"], zimy[2014]["prvni"]), (0, 1, None))

    def test_ledove_jevy_zvoleneho_roku(self):
        dny = {d["den"]: d for d in self.json("/api/stanice/149180020/ledove-jevy?rok=2010")["dny"]}
        self.assertEqual(list(dny), ["2009-12-20", "2009-12-21", "2009-12-22", "2010-01-05", "2010-07-01"])
        self.assertEqual((dny["2009-12-20"]["podil"], dny["2009-12-21"]["podil"], dny["2009-12-21"]["tloustka"]),
                         (30, 100, 12.0))
        self.assertEqual(dny["2010-07-01"]["kod"], None)
        self.assertEqual(dny["2010-07-01"]["zarustani"], {"kod": "101", "rostliny": [
            {"druh": "ponořené", "stupen": 1, "popis": "do 1/3 průřezu"},
            {"druh": "vynořené", "stupen": 1, "popis": "do 1/3 průřezu"}]})
        self.assertEqual(self.json("/api/stanice/149180020/ledove-jevy?rok=2011")["dny"], [])

    def test_ledove_jevy_chyby_a_ceska_stanice(self):
        self.json("/api/stanice/149180020/ledove-jevy?rok=1899", kod=422)
        self.json("/api/stanice/149180021/ledove-jevy", kod=404)
        j = self.json("/api/stanice/294000/ledove-jevy")
        self.assertEqual((j["rok"], j["zimy"], j["dny"]), (None, [], []))

    def test_analyza_prutoku(self):
        a = self.json("/api/stanice/149180020/analyza?velicina=Q")
        self.assertEqual((a["zdroj"], a["velicina"], a["veliciny"], a["chmu"]), ("imgw", "Q", ["Q", "H"], None))
        rok_2019 = next(r for r in a["uplnost"]["roky"] if r["rok"] == 2019)
        self.assertEqual((rok_2019["dni"], rok_2019["overenych"]), (365, 365))
        d = a["dny"]
        self.assertEqual((d["druh"], d["obdobi_sucha"], d["spa_podle"]), ("imgw", "1991–2020", "H"))
        self.assertEqual(d["limity"], {"vystrazny": None, "poplachovy": None, "sucho": dotazy._zaokrouhli(284 / 29)})
        self.assertEqual(next(r for r in d["roky"] if r["rok"] == 2019),
                         {"rok": 2019, "dni": 365, "sucho": 10, "pl_vystrazny": 0, "pl_poplachovy": 0})

    def test_analyza_rocni_extremy_a_srovnani(self):
        i = self.json("/api/stanice/149180020/analyza?velicina=Q")["imgw"]
        rocni = {r["rok"]: r for r in i["rocni"]}
        self.assertEqual(rocni[1997], {"rok": 1997, "minimum": 10.0, "minimum_od": "1997-08-01", "maximum": 1830.0,
                                       "maximum_od": "1997-07-08 06:00", "maximum_vyskytu": 1, "prumer": 40.0,
                                       "uplny_minimum": True, "uplny_maximum": True})
        self.assertEqual((rocni[1990]["uplny_minimum"], rocni[2020]["uplny_maximum"], rocni[2020]["prumer"]),
                         (False, False, 40.0))
        self.assertEqual(i["charakteristicke"]["WW"]["rok"], 1997)
        s = i["srovnani"]
        self.assertEqual((s["imgw"], s["obdobi"], s["od"], s["do"], s["min_pokryti"]), (40.0, "1991–2020", 1991, 2020, 0.9))
        # denní data jsou jen od 1. 1. 2019 do 31. 10. 2020: 365 + 305 dní z 10 958
        self.assertEqual(s["pokryti"], round(670 / 10958, 4))
        self.assertAlmostEqual(s["z_dat"], (660 * 20 + 10 * 5) / 670, places=3)
        self.assertEqual([z["rok"] for z in i["zimy"]], [2010, 2012, 2014])
        self.assertEqual((i["obdobi_normalu"], i["min_let_normalu"]), ("1991–2020", 20))

    def test_analyza_vodniho_stavu(self):
        a = self.json("/api/stanice/149180020/analyza?velicina=H")
        d = a["dny"]
        self.assertEqual(d["limity"], {"vystrazny": 300.0, "poplachovy": 420.0, "sucho": None})
        # 310 a 300 cm výstražný, 450 a 420 cm poplachový (limity včetně), 299 cm nic
        self.assertEqual(next(r for r in d["roky"] if r["rok"] == 2019),
                         {"rok": 2019, "dni": 365, "sucho": 0, "pl_vystrazny": 2, "pl_poplachovy": 2})
        self.assertIsNone(a["imgw"]["charakteristicke"])   # půlroční charakteristiky stavu v databázi nejsou

    def test_analyza_ceske_stanice_beze_zmen(self):
        a = self.json("/api/stanice/294000/analyza?velicina=Q")
        self.assertEqual((a["zdroj"], a["imgw"]), ("chmu", None))

    def test_povodi_proti_normalu_imgw(self):
        p = self.json("/api/analyza/povodi?zdroj=imgw")
        self.assertEqual((p["zdroj"], p["od"], p["do"], p["obdobi_normalu"]), ("imgw", "2026-09-11", "2026-10-10", "1991–2020"))
        stanice = {s["stanice"]: s for s in p["stanice"]}
        self.assertEqual(list(stanice), [CH, SI])
        ch = stanice[CH]
        self.assertEqual((ch["dbc"], ch["povodi"], ch["dni"]), ("149180020", "PL-01", 30))
        prumer = (29 * 5.0 + 7.89) / 30
        normal = (20 * 11.0 + 10 * 12.0) / 30   # 20 zářijových dní (11. měsíc), 10 říjnových (12. měsíc)
        self.assertAlmostEqual(ch["prumer"], prumer, places=4)
        self.assertAlmostEqual(ch["normal"], normal, places=4)
        self.assertEqual(ch["procent"], round(prumer / normal * 100, 1))
        si = stanice[SI]
        self.assertEqual((si["dni"], si["normal"], si["procent"]), (1, None, None))

    def test_povodi_proti_normalu_ceske_zvlast(self):
        p = self.json("/api/analyza/povodi")
        self.assertEqual(p["zdroj"], "chmu")
        self.assertEqual({s["stanice"] for s in p["stanice"]}, {A, B, C, E, F, G, K})
        self.assertEqual(p["do"], NEJNOVEJSI[:10])
        self.json("/api/analyza/povodi?zdroj=dwd", kod=422)

    def test_export_polske_stanice(self):
        from openpyxl import load_workbook
        odpoved = self.get("/api/stanice/149180020/export?velicina=Q&krok=den&od=2019-08-01&do=2019-08-31&format=xlsx")
        kniha = load_workbook(io.BytesIO(odpoved.content))
        radky = list(kniha["Data"].iter_rows(values_only=True))
        self.assertEqual(len(radky), 1 + 31)
        informace = dict(kniha["Informace"].iter_rows(values_only=True))
        self.assertEqual((informace["Stanice"], informace["Číslo stanice IMGW"]), ("Chałupki (149180020)", "149180020"))
        self.assertNotIn("Identifikátor WIGOS", informace)
        self.assertIn("QD = ", informace["Řady IMGW"])
        self.assertEqual(informace["Zdroj dat"], export.ZDROJ_DAT_IMGW)
        for veta in dotazy.ATRIBUCE_IMGW:
            self.assertIn(veta, informace["Zdroj dat"])

    def test_export_polske_stanice_anglicky_a_csv(self):
        from openpyxl import load_workbook
        odpoved = self.get("/api/stanice/149180020/export?velicina=Q&krok=den&od=2019-08-01&do=2019-08-02"
                           "&format=xlsx&jazyk=en")
        informace = dict(load_workbook(io.BytesIO(odpoved.content))["Information"].iter_rows(values_only=True))
        self.assertEqual(informace["IMGW station code"], "149180020")
        self.assertIn("IMGW series", informace)
        odpoved = self.get("/api/stanice/IMGW-149180020/export?velicina=Q&krok=den&od=2019-08-01&do=2019-08-02")
        self.assertEqual(odpoved.headers["content-disposition"],
                         'attachment; filename="149180020_Q_den_20190801-20190802.csv"')
        radky = list(csv.reader(io.StringIO(odpoved.content.decode("utf-8"))))
        self.assertEqual(radky[1], ["2019-08-01T00:00:00Z", "2019-08-01T02:00:00+02:00", "5.0", "", "", "1"])


class TestCteniDatabaze(unittest.TestCase):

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

    def test_databaze_verze_2_poradi_prevod(self):
        spojeni = sqlite3.connect(self.databaze)
        spojeni.execute("PRAGMA user_version = 2")
        spojeni.close()
        odpoved = self.klient().get("/api/stanice")
        self.assertEqual(odpoved.status_code, 503)
        self.assertIn("python -m backend.db", odpoved.json()["detail"])

    def test_starsi_databaze_poradi_prevod(self):
        for verze in (3, 4):
            with self.subTest(verze=verze):
                spojeni = sqlite3.connect(self.databaze)
                spojeni.execute(f"PRAGMA user_version = {verze}")
                spojeni.close()
                odpoved = self.klient().get("/api/info")
                self.assertEqual(odpoved.status_code, 503)
                self.assertIn(f"má stavbu verze {verze}, program čeká {db.VERZE_STAVBY}. Převede ji příští kolo "
                              "stahování", odpoved.json()["detail"])

    def test_polska_stanice_az_po_zarazeni_do_povodi(self):
        # stanice IMGW mimo seznam (bez dílčího povodí) se nezobrazuje a přehled nemění
        pred = self.klient().get("/api/info").json()
        spojeni = db.pripoj(self.databaze)
        try:
            pozdeji = zaznam_imgw(stan_wody_data_pomiaru="2026-10-19 11:20:00", przeplyw_data="2026-10-19 11:30:00")
            load.zapis(spojeni, parse.rozeber_imgw(obal_imgw(pozdeji, stazeno="2026-10-19T12:05:00Z")))
        finally:
            spojeni.close()
        klient = self.klient()
        self.assertEqual(klient.get("/api/info").json(), pred)
        stanice = {p["id"] for p in klient.get("/api/stanice").json()["features"]}
        self.assertEqual(stanice, {A, B, C, E, F, G, K})

        # po zařazení se objeví, novější polské měření ale nemění čas posledního měření ČHMÚ
        spojeni = db.pripoj(self.databaze)
        try:
            load.zapis_povodi_imgw(spojeni, {CH: "PL-01"})
        finally:
            spojeni.close()
        info = klient.get("/api/info").json()
        self.assertEqual((info["posledni_mereni"], info["stanic"], info["katalog_stanic"]),
                         (pred["posledni_mereni"], pred["stanic"], pred["katalog_stanic"]))
        self.assertEqual((info["imgw"]["stanic"], info["imgw"]["posledni_mereni"]), (1, "2026-10-19T11:30:00Z"))
        stanice = {p["id"] for p in klient.get("/api/stanice").json()["features"]}
        self.assertEqual(stanice, {A, B, C, E, F, G, K, CH})

    def test_jen_polske_stanice(self):
        databaze = os.path.join(self.slozka, "jen_imgw.sqlite")
        spojeni = db.pripoj(databaze)
        try:
            with spojeni:
                spojeni.executemany("INSERT INTO indicator VALUES (?, ?, ?, ?, ?)", [
                    ("H", "Vodní stav", "CM", "cm", STAZENO), ("Q", "Průtok", "M3_S", "m3/s", STAZENO),
                    ("TH", "Teplota vody", "0C", "°C", STAZENO)])
            load.zapis(spojeni, parse.rozeber_imgw(obal_imgw(zaznam_imgw(), zaznam_imgw(SIENIAWKA))))
            load.zapis_povodi_imgw(spojeni, {CH: "PL-01", SI: "PL-07"})
        finally:
            spojeni.close()
        klient = self.klient(databaze)
        info = klient.get("/api/info").json()
        self.assertEqual((info["stanic"], info["posledni_mereni"], info["povodi"]), (0, None, []))
        self.assertEqual((info["imgw"]["stanic"], info["imgw"]["posledni_mereni"]), (2, PL_NEJNOVEJSI))
        prvky = klient.get("/api/stanice").json()["features"]
        self.assertEqual([(p["id"], p["properties"]["stav"]) for p in prvky], [(CH, "normalni"), (SI, "normalni")])
        self.assertEqual(klient.get("/api/analyza/povodi").json()["stanice"], [])
        self.assertEqual(len(klient.get("/api/analyza/povodi?zdroj=imgw").json()["stanice"]), 2)

    def test_soubor_neni_databaze(self):
        cesta = os.path.join(self.slozka, "text.sqlite")
        with open(cesta, "w", encoding="utf-8") as soubor:
            soubor.write("tohle není databáze" * 100)
        self.assertEqual(self.klient(cesta).get("/api/info").status_code, 503)

    def test_cteni_behem_zapisu(self):
        # Ve WAL API nečeká na běžící zápis a čte poslední potvrzený stav.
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
        # BEGIN v otevri_pro_cteni drží konzistentní snapshot pro celý požadavek.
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


# Frontend

PROJEKT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND = os.path.join(PROJEKT, "frontend")


class TestFrontendu(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.slozka = tempfile.TemporaryDirectory()
        databaze = os.path.join(cls.slozka.name, "hydro.sqlite")
        postav_databazi(databaze)
        cls.klient = TestClient(api.vytvor_aplikaci(databaze, frontend=FRONTEND))

    @classmethod
    def tearDownClass(cls):
        cls.slozka.cleanup()

    def test_stranka_i_api_na_jedne_adrese(self):
        stranka = self.klient.get("/")
        self.assertEqual(stranka.status_code, 200)
        self.assertTrue(stranka.headers["content-type"].startswith("text/html"))
        self.assertIn("<title>Hydrologická data povodí Odry</title>", stranka.text)
        self.assertEqual(self.klient.get("/api/info").json()["stanic"], 7)

    def test_typy_souboru(self):
        # Na Windows bývá v registru u .js text/plain; simulujeme a ověříme opravu.
        mimetypes.add_type("text/plain", ".js")
        mimetypes.add_type("text/plain", ".css")
        self.addCleanup(mimetypes.add_type, "text/javascript", ".js")
        self.addCleanup(mimetypes.add_type, "text/css", ".css")
        klient = TestClient(api.vytvor_aplikaci(os.path.join(self.slozka.name, "hydro.sqlite"), frontend=FRONTEND))
        for adresa, typ in (("/js/app.js", "text/javascript"), ("/css/tokens.css", "text/css"),
                            ("/vendor/fonty/roboto-flex-latin-wght-normal.woff2", "font/woff2"),
                            ("/data/povodi.geojson", "application/geo+json")):
            with self.subTest(adresa=adresa):
                odpoved = klient.get(adresa)
                self.assertEqual(odpoved.status_code, 200)
                self.assertTrue(odpoved.headers["content-type"].startswith(typ), odpoved.headers["content-type"])

    def test_soubory_stranky_se_vzdy_overi(self):
        odpoved = self.klient.get("/js/app.js")
        self.assertEqual(odpoved.headers["cache-control"], "no-cache")
        znovu = self.klient.get("/js/app.js", headers={"If-None-Match": odpoved.headers["etag"]})
        self.assertEqual(znovu.status_code, 304)
        self.assertEqual(znovu.headers["cache-control"], "no-cache")
        self.assertEqual(self.klient.get("/").headers["cache-control"], "no-cache")
        self.assertNotIn("cache-control", self.klient.get("/api/info").headers)

    def test_odkazy_vedou_na_existujici_soubory(self):
        odkazy = []
        for stranka in ("index.html", "testy.html"):
            with open(os.path.join(FRONTEND, stranka), encoding="utf-8") as soubor:
                odkazy += [(stranka, o) for o in re.findall(r'(?:href|src)="([^"#][^"]*)"', soubor.read())]
        for slozka, vzor in (("css", r"url\(([^)]+)\)"), ("js", r'from "(\./[^"]+)"')):
            for jmeno in os.listdir(os.path.join(FRONTEND, slozka)):
                with open(os.path.join(FRONTEND, slozka, jmeno), encoding="utf-8") as soubor:
                    odkazy += [(f"{slozka}/{jmeno}", o.strip("\"'")) for o in re.findall(vzor, soubor.read())]
        self.assertGreater(len(odkazy), 30)
        for odkud, odkaz in odkazy:
            if re.match(r"(https?:|data:|mailto:)", odkaz):
                continue
            zaklad = os.path.dirname(os.path.join(FRONTEND, odkud))
            with self.subTest(odkud=odkud, odkaz=odkaz):
                self.assertTrue(os.path.isfile(os.path.normpath(os.path.join(zaklad, odkaz))))

    def test_obrys_povodi(self):
        with open(os.path.join(FRONTEND, "data", "povodi.geojson"), encoding="utf-8") as soubor:
            povodi = json.load(soubor)
        self.assertEqual([p["properties"]["chp_2"] for p in povodi["features"]], ["2-01", "2-02", "2-03", "2-04"])
        self.assertEqual(povodi["features"][0]["properties"]["nazev"], dotazy.POVODI["2-01"])

    def test_linie_odry(self):
        # zvýrazněná Odra na mapě: hlavní tok od pramene po Štětínský záliv a východní rameno u Štětína
        with open(os.path.join(FRONTEND, "data", "odra.geojson"), encoding="utf-8") as soubor:
            reka = json.load(soubor)
        self.assertIn("OpenStreetMap", reka["zdroj"])
        self.assertIn("ODbL", reka["zdroj"])
        self.assertEqual([p["properties"]["cast"] for p in reka["features"]], ["hlavni_tok", "vychodni_rameno"])
        hlavni, rameno = (p["geometry"] for p in reka["features"])
        self.assertEqual((hlavni["type"], rameno["type"]), ("LineString", "MultiLineString"))
        body = hlavni["coordinates"]
        # pramen v Oderských vrších, konec u vstupu do Štětínského zálivu
        self.assertAlmostEqual(body[0][0], 17.520, delta=0.005)
        self.assertAlmostEqual(body[0][1], 49.613, delta=0.005)
        self.assertGreater(body[-1][1], 53.55)
        for lon, lat in body + [b for cast in rameno["coordinates"] for b in cast]:
            self.assertTrue(14.0 < lon < 18.5 and 49.5 < lat < 53.7, (lon, lat))

        def km(a, b):
            # vzdálenost dvou bodů po kouli, na délku řeky stačí
            f1, f2 = math.radians(a[1]), math.radians(b[1])
            h = math.sin((f2 - f1) / 2) ** 2 + math.cos(f1) * math.cos(f2) * math.sin(math.radians(b[0] - a[0]) / 2) ** 2
            return 2 * 6371.0 * math.asin(math.sqrt(h))
        self.assertAlmostEqual(sum(km(a, b) for a, b in zip(body, body[1:])), 853, delta=5)

    def test_pritoky(self):
        # přítoky a jezera na mapě: každý prvek má jednoznačný kód a po proudu z něj vede cesta do Odry nebo do moře
        with open(os.path.join(FRONTEND, "data", "pritoky.geojson"), encoding="utf-8") as soubor:
            vrstva = json.load(soubor)
        self.assertIn("OpenStreetMap", vrstva["zdroj"])
        self.assertIn("ODbL", vrstva["zdroj"])
        toky = {p["properties"]["kod"]: p["properties"] for p in vrstva["features"]}
        self.assertEqual(len(toky), len(vrstva["features"]))
        self.assertFalse({"odra", "more"} & set(toky))
        for kod in toky:
            cesta = [kod]
            while cesta[-1] in toky:
                cesta.append(toky[cesta[-1]]["do"])
                self.assertLessEqual(len(cesta), 12, cesta)
            self.assertIn(cesta[-1], ("odra", "more"), cesta)
        self.assertEqual((toky["prosna"]["do"], toky["varta"]["do"], toky["luzicka-nisa"]["do"]), ("varta", "odra", "odra"))

        typy = {"reka": {"LineString", "MultiLineString"}, "jezero": {"Polygon", "MultiPolygon"}, "zaliv": {"Polygon"}}

        def body(souradnice):
            return [souradnice] if isinstance(souradnice[0], (int, float)) else [b for cast in souradnice for b in body(cast)]
        for prvek in vrstva["features"]:
            with self.subTest(prvek=prvek["properties"]["kod"]):
                self.assertIn(prvek["geometry"]["type"], typy[prvek["properties"]["druh"]])
                self.assertEqual("km" in prvek["properties"], prvek["properties"]["druh"] == "reka")
                for lon, lat in body(prvek["geometry"]["coordinates"]):
                    self.assertTrue(13.8 < lon < 20.0 and 49.3 < lat < 54.1, (lon, lat))

    def test_pritoky_maji_vsechny_toky_se_stanicemi(self):
        # každý tok a jezero ze seznamů stanic musí být v pritoky.geojson (u ČHMÚ tolerance 2 nových toků z katalogu)
        with open(os.path.join(FRONTEND, "data", "pritoky.geojson"), encoding="utf-8") as soubor:
            vlastnosti = [p["properties"] for p in json.load(soubor)["features"]]
        nakreslene = {v[klic].casefold() for v in vlastnosti for klic in ("nazev", "druhy_nazev") if klic in v}
        # Odra s Regalicí mají vlastní vrstvu a stanice Świnoujście leží v ústí Świny
        jinde = {"odra": None, "regalica": None, "zatoka pomorska (ujście świny)": "świna"}
        for seznam, sloupec, novych in (("stanice_povodi_odry.csv", "STREAM_NAME", 2), ("stanice_imgw.csv", "tok", 0)):
            with self.subTest(seznam=seznam):
                with open(os.path.join("data", seznam), encoding="utf-8-sig", newline="") as soubor:
                    toky = {radek[sloupec].casefold() for radek in csv.DictReader(soubor)}
                self.assertGreater(len(toky), 40)
                hledane = {re.sub(r"^jez\.\s*", "jezioro ", jinde.get(tok, tok) or "odra") for tok in toky} - {"odra"}
                self.assertLessEqual(len(hledane - nakreslene), novych, sorted(hledane - nakreslene))
