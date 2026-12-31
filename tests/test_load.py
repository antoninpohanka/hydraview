"""Testy databázového schématu (backend/db.py) a zápisu dat (backend/pipeline/load.py)."""

import copy
import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout

from backend import db
from backend.pipeline import load
from backend.pipeline.parse import (rozeber, rozeber_charakteristiky, rozeber_imgw, rozeber_metadata,
                                    rozeber_mernou_krivku)
from tests.test_imgw import obal_imgw
from tests.test_parse import (VYMEZENI_CSV, obal_metadat, umely_radek_katalogu, vzorek_ciselnik,
                              vzorek_ciselnik_historical, vzorek_katalog, vzorek_krivka, vzorek_mdq,
                              vzorek_mesicni, vzorek_metadata_stanic, vzorek_monq, vzorek_ny, vzorek_recent,
                              HLAVICKA_KATALOGU)

# Výchozí jednotky ukazatelů pro pomocnou funkci zaznam()
JEDNOTKY = {"H": "CM", "H_F": "CM", "Q": "M3_S", "Q_F": "M3_S", "QM": "M3_S", "TM": "0C"}


def zaznam(ts="2025-01-01T00:00:00Z", value=1.5, tscon_id="H", station_id="X", unit=None):
    return {"station_id": station_id, "tscon_id": tscon_id, "unit": unit or JEDNOTKY[tscon_id],
            "ts": ts, "value": value}


def beh_predpovedi(den, hodina, hodnota, pocet=4, tscon_id="H_F", station_id="X"):
    return [zaznam(ts=f"{den}T{hodina + i:02d}:00:00Z", value=hodnota, tscon_id=tscon_id, station_id=station_id)
            for i in range(pocet)]


def katalog(*radky, vytvoreno="2026-09-17T23:00:04Z"):
    return rozeber_metadata(obal_metadat(HLAVICKA_KATALOGU, list(radky), vytvoreno=vytvoreno))


def priprav(spojeni):
    # Zapíše číselníky a katalog (5 stanic ze vzorku + umělé X, Y).
    load.zapis_ciselniku(spojeni, rozeber_metadata(vzorek_ciselnik()))
    load.zapis_ciselniku(spojeni, rozeber_metadata(vzorek_ciselnik_historical()))
    data = vzorek_katalog()
    data["data"]["data"]["values"] += [umely_radek_katalogu("X"), umely_radek_katalogu("Y")]
    load.zapis_katalogu(spojeni, rozeber_metadata(data))


# původní schéma station z verze 3 (před přidáním provider)
STANICE_VERZE_3 = """
CREATE TABLE station (
    station_id      TEXT NOT NULL PRIMARY KEY,
    dbc             TEXT NOT NULL,
    name            TEXT NOT NULL,
    stream          TEXT,
    lat             REAL,
    lon             REAL,
    spa_typ         TEXT,
    has_forecast    INTEGER,
    area_km2        REAL,
    hlgp4           TEXT,
    chp_2           TEXT,
    source_created  TEXT NOT NULL
)"""

STANICE_IMGW_VERZE_4 = """
CREATE TABLE station_imgw (
    station_id      TEXT NOT NULL PRIMARY KEY REFERENCES station (station_id),
    river_km        REAL,                        -- kilometr toku od ústí
    gauge_zero_m    REAL,                        -- nula vodočtu, m n. m. v polském výškovém systému
    warning_cm      REAL,                        -- stan ostrzegawczy (výstražný stav)
    alarm_cm        REAL,                        -- stan alarmowy (poplachový stav)
    source_created  TEXT NOT NULL                -- čas stažení souboru, ze kterého údaje jsou
)"""


class TestSDatabaziVPameti(unittest.TestCase):

    def setUp(self):
        self.spojeni = db.pripoj(":memory:")
        self.addCleanup(self.spojeni.close)
        priprav(self.spojeni)

    def mereni(self, podminka="1 = 1"):
        return self.spojeni.execute(
            f"SELECT station_id, tscon_id, ts, value FROM observation WHERE {podminka} "
            "ORDER BY station_id, tscon_id, ts").fetchall()

    def predpovedi(self, podminka="1 = 1"):
        return self.spojeni.execute(
            f"SELECT station_id, tscon_id, origin_ts, ts, value FROM forecast WHERE {podminka} "
            "ORDER BY station_id, tscon_id, origin_ts, ts").fetchall()

    def stanice(self, station_id, sloupce="*"):
        return self.spojeni.execute(f"SELECT {sloupce} FROM station WHERE station_id = ?", (station_id,)).fetchone()

    def limit(self, station_id, quantity):
        return self.spojeni.execute(
            "SELECT dry, spa1, spa2, spa3, q50, source_created FROM station_limit "
            "WHERE station_id = ? AND quantity = ?", (station_id, quantity)).fetchone()


# Měření

class TestZapisMereni(TestSDatabaziVPameti):

    def test_zapis_mesicniho_souboru(self):
        vysledek = load.zapis_zaznamy(self.spojeni, rozeber(vzorek_mesicni()))
        self.assertEqual(vysledek, (24, 0))
        self.assertEqual(db.pocet_radku(self.spojeni), 24)
        self.assertEqual(self.mereni()[0], ("0-203-1-294000", "QM", "2025-01-01T00:00:00Z", 37.7581))

    def test_opakovany_zapis_nic_nezdvoji(self):
        zaznamy = rozeber(vzorek_mesicni())
        load.zapis_zaznamy(self.spojeni, zaznamy)
        load.zapis_zaznamy(self.spojeni, zaznamy)
        self.assertEqual(db.pocet_radku(self.spojeni), 24)

    def test_opravena_hodnota_se_prepise(self):
        load.zapis_zaznamy(self.spojeni, [zaznam(value=1.5)])
        load.zapis_zaznamy(self.spojeni, [zaznam(value=2.5)])
        self.assertEqual(self.mereni(), [("X", "H", "2025-01-01T00:00:00Z", 2.5)])

    def test_chybejici_hodnota_je_null(self):
        load.zapis_zaznamy(self.spojeni, [zaznam(value=None)])
        self.assertEqual(len(self.mereni("value IS NULL")), 1)
        self.assertEqual(len(self.mereni("value = 0")), 0)

    def test_hodnota_se_muze_zmenit_na_chybejici(self):
        load.zapis_zaznamy(self.spojeni, [zaznam(value=1.5)])
        load.zapis_zaznamy(self.spojeni, [zaznam(value=None)])
        self.assertIsNone(self.mereni()[0][3])

    def test_cele_cislo_se_ulozi_jako_desetinne(self):
        load.zapis_zaznamy(self.spojeni, [zaznam(value=147)])
        typ = self.spojeni.execute("SELECT typeof(value) FROM observation").fetchone()[0]
        self.assertEqual(typ, "real")

    def test_zaporna_hodnota(self):
        load.zapis_zaznamy(self.spojeni, [zaznam(value=-3)])
        self.assertEqual(self.mereni()[0][3], -3.0)

    def test_prazdny_seznam(self):
        self.assertEqual(load.zapis_zaznamy(self.spojeni, []), (0, 0))
        self.assertEqual(db.pocet_radku(self.spojeni), 0)

    def test_stejny_cas_u_dvou_ukazatelu_jsou_dva_radky(self):
        load.zapis_zaznamy(self.spojeni, [zaznam(tscon_id="H"), zaznam(tscon_id="Q")])
        self.assertEqual(db.pocet_radku(self.spojeni), 2)

    def test_chyba_uprostred_nezapise_nic(self):
        vadny = zaznam(ts="2025-01-01T00:20:00Z")
        del vadny["ts"]
        davka = [zaznam(ts="2025-01-01T00:00:00Z"), zaznam(ts="2025-01-01T00:10:00Z"), vadny]
        with self.assertRaises(sqlite3.Error):
            load.zapis_zaznamy(self.spojeni, davka)
        self.assertEqual(db.pocet_radku(self.spojeni), 0)

    def test_prehled(self):
        data = vzorek_mesicni()
        data["tsList"][1]["tsData"]["data"]["values"][0][1] = None
        load.zapis_zaznamy(self.spojeni, rozeber(data))
        self.assertEqual(db.prehled(self.spojeni), [
            ("0-203-1-294000", "QM", 12, 0, "2025-01-01T00:00:00Z", "2025-12-01T00:00:00Z", 13.8232, 38.3933),
            ("0-203-1-294000", "TM", 12, 1, "2025-01-01T00:00:00Z", "2025-12-01T00:00:00Z", 2.8286, 20.6452),
        ])


# Předpovědi

class TestZapisPredpovedi(TestSDatabaziVPameti):

    def test_predpoved_dostane_pocatek(self):
        vysledek = load.zapis_zaznamy(self.spojeni, rozeber(vzorek_recent()))
        self.assertEqual(vysledek, (4, 2))
        self.assertEqual(self.predpovedi(), [
            ("0-203-1-294000", "H_F", "2026-09-29T11:00:00Z", "2026-09-29T11:00:00Z", 145.0),
            ("0-203-1-294000", "H_F", "2026-09-29T11:00:00Z", "2026-10-02T04:00:00Z", 144.0),
        ])

    def test_mereni_a_predpovedi_jdou_do_svych_tabulek(self):
        load.zapis_zaznamy(self.spojeni, rozeber(vzorek_recent()))
        self.assertEqual(self.mereni("tscon_id LIKE '%!_F' ESCAPE '!'"), [])
        self.assertEqual(self.predpovedi("tscon_id NOT LIKE '%!_F' ESCAPE '!'"), [])

    def test_dva_behy_se_neprepisou(self):
        load.zapis_zaznamy(self.spojeni, beh_predpovedi("2026-09-29", 11, hodnota=145))
        load.zapis_zaznamy(self.spojeni, beh_predpovedi("2026-09-29", 13, hodnota=150))
        self.assertEqual(db.pocet_radku(self.spojeni, "forecast"), 8)
        pro_13 = self.predpovedi("ts = '2026-09-29T13:00:00Z'")
        self.assertEqual([(r[2], r[4]) for r in pro_13], [
            ("2026-09-29T11:00:00Z", 145.0),
            ("2026-09-29T13:00:00Z", 150.0),
        ])

    def test_stejny_beh_podruhe_nic_nezdvoji(self):
        beh = beh_predpovedi("2026-09-29", 11, hodnota=145)
        load.zapis_zaznamy(self.spojeni, beh)
        load.zapis_zaznamy(self.spojeni, beh)
        self.assertEqual(db.pocet_radku(self.spojeni, "forecast"), 4)

    def test_opravena_predpoved_se_prepise(self):
        load.zapis_zaznamy(self.spojeni, beh_predpovedi("2026-09-29", 11, hodnota=145))
        load.zapis_zaznamy(self.spojeni, beh_predpovedi("2026-09-29", 11, hodnota=146))
        self.assertEqual([r[4] for r in self.predpovedi()], [146.0] * 4)

    def test_pocatek_je_nejmensi_cas_i_kdyz_zaznamy_nejsou_serazene(self):
        beh = beh_predpovedi("2026-09-29", 11, hodnota=145)
        load.zapis_zaznamy(self.spojeni, list(reversed(beh)))
        self.assertEqual({r[2] for r in self.predpovedi()}, {"2026-09-29T11:00:00Z"})

    def test_pocatek_se_urcuje_pro_kazdou_radu_a_stanici_zvlast(self):
        zaznamy = (beh_predpovedi("2026-09-29", 11, 145, tscon_id="H_F")
                   + beh_predpovedi("2026-09-29", 12, 8.5, tscon_id="Q_F")
                   + beh_predpovedi("2026-09-29", 5, 100, tscon_id="H_F", station_id="Y"))
        load.zapis_zaznamy(self.spojeni, zaznamy)
        pocatky = self.spojeni.execute(
            "SELECT DISTINCT station_id, tscon_id, origin_ts FROM forecast ORDER BY 1, 2").fetchall()
        self.assertEqual(pocatky, [
            ("X", "H_F", "2026-09-29T11:00:00Z"),
            ("X", "Q_F", "2026-09-29T12:00:00Z"),
            ("Y", "H_F", "2026-09-29T05:00:00Z"),
        ])

    def test_vstupni_zaznamy_se_nezmeni(self):
        zaznamy = rozeber(vzorek_recent())
        puvodni = copy.deepcopy(zaznamy)
        load.zapis_zaznamy(self.spojeni, zaznamy)
        self.assertEqual(zaznamy, puvodni)

    def test_chybejici_hodnota_predpovedi_je_null(self):
        load.zapis_zaznamy(self.spojeni, [zaznam(tscon_id="H_F", value=None)])
        self.assertEqual(len(self.predpovedi("value IS NULL")), 1)

    def test_chyba_v_predpovedi_vrati_zpet_i_mereni(self):
        vadna = zaznam(tscon_id="H_F")
        del vadna["value"]
        with self.assertRaises(sqlite3.Error):
            load.zapis_zaznamy(self.spojeni, [zaznam(tscon_id="H"), vadna])
        self.assertEqual(db.pocet_radku(self.spojeni, "observation"), 0)
        self.assertEqual(db.pocet_radku(self.spojeni, "forecast"), 0)

    def test_prehled_predpovedi(self):
        load.zapis_zaznamy(self.spojeni, beh_predpovedi("2026-09-29", 11, hodnota=145))
        load.zapis_zaznamy(self.spojeni, beh_predpovedi("2026-09-30", 11, hodnota=146))
        self.assertEqual(db.prehled_predpovedi(self.spojeni), [
            ("X", "H_F", 2, 8, "2026-09-29T11:00:00Z", "2026-09-30T11:00:00Z", 145.0, 146.0),
        ])

    def test_predpoved_jde_porovnat_se_skutecnosti(self):
        load.zapis_zaznamy(self.spojeni, [zaznam(ts="2026-09-29T14:00:00Z", value=150, tscon_id="H")])
        load.zapis_zaznamy(self.spojeni, beh_predpovedi("2026-09-29", 11, hodnota=145))
        load.zapis_zaznamy(self.spojeni, beh_predpovedi("2026-09-29", 13, hodnota=149))
        radky = self.spojeni.execute("""
            SELECT ROUND((julianday(f.ts) - julianday(f.origin_ts)) * 24),
                   f.value - o.value
            FROM forecast AS f
            JOIN observation AS o
              ON o.station_id = f.station_id AND o.ts = f.ts AND o.tscon_id = 'H'
            WHERE f.tscon_id = 'H_F'
            ORDER BY f.origin_ts
        """).fetchall()
        self.assertEqual(radky, [(3.0, -5.0), (1.0, -1.0)])


# Kontroly dat proti databázi

class TestKontrolyDat(TestSDatabaziVPameti):

    def overit_odmitnuti(self, zaznamy, cast_hlasky):
        with self.assertRaises(load.NesouladSDatabazi) as zachycena:
            load.zapis_zaznamy(self.spojeni, zaznamy)
        self.assertIn(cast_hlasky, str(zachycena.exception))
        self.assertEqual(db.pocet_radku(self.spojeni, "observation"), 0)
        self.assertEqual(db.pocet_radku(self.spojeni, "forecast"), 0)

    def test_stanice_mimo_katalog(self):
        self.overit_odmitnuti([zaznam(), zaznam(station_id="0-203-1-000400")],
                              "stanice 0-203-1-000400 není v tabulce stanic")

    def test_ukazatel_mimo_ciselnik(self):
        self.overit_odmitnuti([zaznam(tscon_id="QK", unit="M3_S")], "ukazatel QK není v číselníku ukazatelů")

    def test_jina_jednotka_nez_v_ciselniku(self):
        self.overit_odmitnuti([zaznam(unit="MM")], "řada H má jednotku MM, číselník uvádí CM")

    def test_vsechny_problemy_najednou(self):
        with self.assertRaises(load.NesouladSDatabazi) as zachycena:
            load.zapis_zaznamy(self.spojeni, [zaznam(station_id="Z"), zaznam(tscon_id="Q", unit="CM")])
        hlaska = str(zachycena.exception)
        self.assertIn("stanice Z není v tabulce stanic", hlaska)
        self.assertIn("řada Q má jednotku CM, číselník uvádí M3_S", hlaska)

    def test_cizi_klic_hlida_i_primy_zapis(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.spojeni.execute("INSERT INTO observation VALUES ('Z', 'H', '2025-01-01T00:00:00Z', 1.0)")
        with self.assertRaises(sqlite3.IntegrityError):
            self.spojeni.execute("INSERT INTO forecast VALUES ('X', 'XX', '2025-01-01T00:00:00Z', "
                                 "'2025-01-01T00:00:00Z', 1.0)")
        with self.assertRaises(sqlite3.IntegrityError):
            self.spojeni.execute("INSERT INTO station_limit (station_id, quantity, source_created) "
                                 "VALUES ('Z', 'H', '2026-09-17T23:00:04Z')")


# Číselník ukazatelů

class TestCiselnik(unittest.TestCase):

    def setUp(self):
        self.spojeni = db.pripoj(":memory:")
        self.addCleanup(self.spojeni.close)

    def ukazatel(self, tscon_id):
        return self.spojeni.execute("SELECT name, unit_id, unit, source_created FROM indicator "
                                    "WHERE tscon_id = ?", (tscon_id,)).fetchone()

    def test_zapis_ciselniku(self):
        self.assertEqual(load.zapis_ciselniku(self.spojeni, rozeber_metadata(vzorek_ciselnik())), 5)
        self.assertEqual(self.ukazatel("Q_F"), ("Modelová předpověď průtoku", "M3_S", "m3/s", "2026-10-09T23:00:06Z"))

    def test_oba_ciselniky_vedle_sebe(self):
        load.zapis_ciselniku(self.spojeni, rozeber_metadata(vzorek_ciselnik()))
        load.zapis_ciselniku(self.spojeni, rozeber_metadata(vzorek_ciselnik_historical()))
        self.assertEqual(db.pocet_radku(self.spojeni, "indicator"), 11)

    def test_opakovany_zapis_nic_nezdvoji(self):
        obsah = rozeber_metadata(vzorek_ciselnik())
        load.zapis_ciselniku(self.spojeni, obsah)
        load.zapis_ciselniku(self.spojeni, obsah)
        self.assertEqual(db.pocet_radku(self.spojeni, "indicator"), 5)

    def test_starsi_ciselnik_neprepise_novejsi(self):
        load.zapis_ciselniku(self.spojeni, rozeber_metadata(vzorek_ciselnik()))
        stary = vzorek_ciselnik()
        stary["datumVytvoreni"] = "2026-09-17T23:00:04Z"
        stary["data"]["data"]["values"][0][1] = "Starý název"
        self.assertEqual(load.zapis_ciselniku(self.spojeni, rozeber_metadata(stary)), 0)
        self.assertEqual(self.ukazatel("H")[0], "Vodní stav")

    def test_novejsi_ciselnik_prepise_starsi(self):
        stary = vzorek_ciselnik()
        stary["datumVytvoreni"] = "2026-09-17T23:00:04Z"
        stary["data"]["data"]["values"][0][1] = "Starý název"
        load.zapis_ciselniku(self.spojeni, rozeber_metadata(stary))
        load.zapis_ciselniku(self.spojeni, rozeber_metadata(vzorek_ciselnik()))
        self.assertEqual(self.ukazatel("H"), ("Vodní stav", "CM", "cm", "2026-10-09T23:00:06Z"))


# Katalog stanic, limity, metadata stanic a vymezení povodí

class TestStaniceALimity(TestSDatabaziVPameti):

    def test_stanice_z_katalogu(self):
        self.assertEqual(db.pocet_radku(self.spojeni, "station"), 7)
        self.assertEqual(self.stanice("0-203-1-294000"), (
            "0-203-1-294000", "294000", "Bohumín", "Odra", 49.9211635, 18.3281217, "H", 1,
            None, None, None, "2026-09-17T23:00:04Z", "CHMU"))

    def test_limity_z_katalogu(self):
        self.assertEqual(db.pocet_radku(self.spojeni, "station_limit"), 14)
        self.assertEqual(self.limit("0-203-1-294000", "H"), (144.0, 400.0, 500.0, 600.0, 686.0, "2026-09-17T23:00:04Z"))
        self.assertEqual(self.limit("0-203-1-277000", "Q"), (0.26, 30.0, 50.0, 70.0, 267.0, "2026-09-17T23:00:04Z"))
        self.assertEqual(self.limit("0-203-1-317000", "H")[:5], (None,) * 5)

    def test_limity_podle_kterych_se_vyhlasuje_spa(self):
        radky = self.spojeni.execute("""
            SELECT s.station_id, l.quantity, l.spa1
            FROM station AS s
            JOIN station_limit AS l ON l.station_id = s.station_id AND l.quantity = s.spa_typ
            WHERE s.station_id IN ('0-203-1-294000', '0-203-1-277000')
            ORDER BY s.station_id
        """).fetchall()
        self.assertEqual(radky, [("0-203-1-277000", "Q", 30.0), ("0-203-1-294000", "H", 400.0)])

    def test_opakovany_zapis_katalogu(self):
        obsah = rozeber_metadata(vzorek_katalog())
        self.assertEqual(load.zapis_katalogu(self.spojeni, obsah), 5)
        self.assertEqual(db.pocet_radku(self.spojeni, "station"), 7)
        self.assertEqual(db.pocet_radku(self.spojeni, "station_limit"), 14)

    def test_katalog_se_stejnym_datem_prepise(self):
        load.zapis_katalogu(self.spojeni, katalog(umely_radek_katalogu("X", nazev="Opravený název", dryh=12)))
        self.assertEqual(self.stanice("X", "name"), ("Opravený název",))
        self.assertEqual(self.limit("X", "H")[0], 12.0)

    def test_hlaseni_u_starsiho_katalogu(self):
        stary = katalog(umely_radek_katalogu("X"), umely_radek_katalogu("W"), vytvoreno="2026-09-10T23:00:04Z")
        hlaseni = load.zapis(self.spojeni, stary)
        self.assertEqual(hlaseni, "katalog stanic z 2026-09-10T23:00:04Z: stanic v souboru: 2, zapsáno: 1 "
                                  "(ostatní mají v databázi údaje z novějšího souboru)")

    def test_starsi_katalog_neprepise_novejsi(self):
        stary = katalog(umely_radek_katalogu("X", nazev="Starý název", dryh=10),
                        umely_radek_katalogu("W"), vytvoreno="2026-09-10T23:00:04Z")
        self.assertEqual(load.zapis_katalogu(self.spojeni, stary), 1)
        self.assertEqual(self.stanice("X", "name, source_created"), ("Umělá stanice", "2026-09-17T23:00:04Z"))
        self.assertIsNone(self.limit("X", "H")[0])
        self.assertEqual(self.stanice("W", "name"), ("Umělá stanice",))

    def test_novejsi_katalog_prepise_i_prazdnym_limitem(self):
        load.zapis_katalogu(self.spojeni, katalog(umely_radek_katalogu("X", dryh=10), vytvoreno="2026-09-24T23:00:04Z"))
        self.assertEqual(self.limit("X", "H")[0], 10.0)
        load.zapis_katalogu(self.spojeni, katalog(umely_radek_katalogu("X"), vytvoreno="2026-10-01T23:00:04Z"))
        self.assertIsNone(self.limit("X", "H")[0])

    def test_stanice_mimo_novy_katalog_nezmizi(self):
        load.zapis_katalogu(self.spojeni, katalog(umely_radek_katalogu("Y"), vytvoreno="2026-10-01T23:00:04Z"))
        self.assertEqual(db.pocet_radku(self.spojeni, "station"), 7)

    def test_metadata_stanic_doplni_jen_znamou_stanici(self):
        vysledek = load.zapis_metadat_stanic(self.spojeni, rozeber_metadata(vzorek_metadata_stanic()))
        self.assertEqual(vysledek, (1, 1))
        self.assertEqual(self.stanice("0-203-1-176100", "area_km2, hlgp4"), (1608.25, "1-10-01-1740"))
        self.assertIsNone(self.stanice("0-203-1-206200"))
        # jméno, souřadnice a limity zůstaly z denního katalogu
        self.assertEqual(self.stanice("0-203-1-176100", "lat, source_created"), (49.7890843, "2026-09-17T23:00:04Z"))
        self.assertEqual(self.limit("0-203-1-176100", "H")[0], 56.0)

    def test_vymezeni_povodi(self):
        vysledek = load.zapis_vymezeni(self.spojeni, [{"station_id": "X", "chp_2": "2-01"},
                                                      {"station_id": "0-203-1-294000", "chp_2": "2-03"}])
        self.assertEqual(vysledek, {"2-01": 1, "2-03": 1})
        self.assertEqual(self.stanice("0-203-1-294000", "chp_2"), ("2-03",))
        self.assertIsNone(self.stanice("Y", "chp_2")[0])

    def test_nove_vymezeni_smaze_stare(self):
        load.zapis_vymezeni(self.spojeni, [{"station_id": "X", "chp_2": "2-01"}, {"station_id": "Y", "chp_2": "2-02"}])
        load.zapis_vymezeni(self.spojeni, [{"station_id": "X", "chp_2": "2-01"}])
        self.assertIsNone(self.stanice("Y", "chp_2")[0])

    def test_vymezeni_s_neznamou_stanici_nezapise_nic(self):
        load.zapis_vymezeni(self.spojeni, [{"station_id": "X", "chp_2": "2-01"}])
        with self.assertRaises(load.NesouladSDatabazi) as zachycena:
            load.zapis_vymezeni(self.spojeni, [{"station_id": "Y", "chp_2": "2-02"},
                                               {"station_id": "0-203-1-247100", "chp_2": "2-01"}])
        self.assertIn("stanic, které nejsou v tabulce stanic: 1 (první: 0-203-1-247100)", str(zachycena.exception))
        self.assertEqual(self.stanice("X", "chp_2"), ("2-01",))
        self.assertIsNone(self.stanice("Y", "chp_2")[0])

    def test_katalog_nesmaze_doplnene_udaje(self):
        load.zapis_metadat_stanic(self.spojeni, rozeber_metadata(vzorek_metadata_stanic()))
        load.zapis_vymezeni(self.spojeni, [{"station_id": "0-203-1-176100", "chp_2": "1-10"}])
        load.zapis_katalogu(self.spojeni, rozeber_metadata(vzorek_katalog(vytvoreno="2026-10-09T23:00:06Z")))
        self.assertEqual(self.stanice("0-203-1-176100", "area_km2, hlgp4, chp_2, source_created"),
                         (1608.25, "1-10-01-1740", "1-10", "2026-10-09T23:00:06Z"))

    def test_prehled_stanic(self):
        load.zapis_vymezeni(self.spojeni, [{"station_id": "X", "chp_2": "2-01"}, {"station_id": "Y", "chp_2": "2-01"},
                                           {"station_id": "0-203-1-294000", "chp_2": "2-03"}])
        self.assertEqual(db.prehled_stanic(self.spojeni),
                         (7, "2026-09-17T23:00:04Z", [("2-01", 2), ("2-03", 1)]))

    def test_prehled_stanic_s_polskymi(self):
        # čas katalogu zůstává z ČHMÚ, i když IMGW má novější stažení
        load.zapis(self.spojeni, rozeber_imgw(obal_imgw()))
        self.assertEqual(db.prehled_stanic(self.spojeni), (8, "2026-09-17T23:00:04Z", []))
        self.assertEqual(db.prehled_imgw(self.spojeni), (1, "2026-10-10T12:05:00Z", [(None, 1)]))
        load.zapis_povodi_imgw(self.spojeni, {"IMGW-149180020": "PL-01"})
        self.assertEqual(db.prehled_imgw(self.spojeni), (1, "2026-10-10T12:05:00Z", [("PL-01", 1)]))


# Charakteristiky a měrné křivky

BOHUMIN = "0-203-1-294000"


class TestCharakteristiky(TestSDatabaziVPameti):

    def charakteristiky(self):
        return self.spojeni.execute(
            "SELECT char_type, param, value, period FROM characteristic ORDER BY char_type, param").fetchall()

    def krivka(self):
        return self.spojeni.execute(
            "SELECT h, q, curve_id, valid_from, valid_to FROM rating_curve ORDER BY h").fetchall()

    def test_zapis_charakteristik(self):
        hlaseni = load.zapis(self.spojeni, rozeber_charakteristiky(vzorek_mdq()))
        self.assertEqual(hlaseni, f"hydrologické charakteristiky stanice {BOHUMIN}: zapsáno hodnot: 15")
        radky = self.charakteristiky()
        self.assertEqual(len(radky), 15)
        self.assertEqual(radky[:2], [("PA", 0, 795.0, "1991 - 2020"), ("QA", 0, 41.0, "1991 - 2020")])
        self.assertIn(("QM", 355, 8.36, "1991 - 2020"), radky)

    def test_soubory_ruznych_typu_se_neprepisuji(self):
        for data in (vzorek_mdq(), vzorek_monq(), vzorek_ny()):
            load.zapis(self.spojeni, rozeber_charakteristiky(data))
        self.assertEqual(len(self.charakteristiky()), 15 + 36 + 7)

    def test_novy_soubor_nahradi_stary(self):
        load.zapis(self.spojeni, rozeber_charakteristiky(vzorek_mdq()))
        load.zapis(self.spojeni, rozeber_charakteristiky(vzorek_ny()))
        data = vzorek_mdq()
        del data["charList"][0]["Pa"]
        data["charList"][0]["charData"]["data"]["values"][0][1] = 90.1
        load.zapis(self.spojeni, rozeber_charakteristiky(data))
        radky = self.charakteristiky()
        self.assertNotIn("PA", [r[0] for r in radky])
        self.assertIn(("QM", 30, 90.1, "1991 - 2020"), radky)
        self.assertEqual(len(radky), 14 + 7)

    def test_opakovany_zapis_nic_nezdvoji(self):
        for _ in range(2):
            load.zapis(self.spojeni, rozeber_charakteristiky(vzorek_monq()))
        self.assertEqual(len(self.charakteristiky()), 36)

    def test_stanice_mimo_katalog(self):
        data = vzorek_ny()
        data["objID"] = "0-203-1-999999"
        with self.assertRaises(load.NesouladSDatabazi) as zachycena:
            load.zapis(self.spojeni, rozeber_charakteristiky(data))
        self.assertIn("stanice 0-203-1-999999 není v tabulce stanic", str(zachycena.exception))
        self.assertEqual(self.charakteristiky(), [])

    def test_merna_krivka(self):
        hlaseni = load.zapis(self.spojeni, rozeber_mernou_krivku(vzorek_krivka()))
        self.assertEqual(hlaseni, f"měrná křivka stanice {BOHUMIN} č. 65: zapsáno bodů: 10")
        radky = self.krivka()
        self.assertEqual(radky[0], (100.0, 2.75, "65", "2025-07-28", None))
        self.assertIn((400.0, 288.0, "65", "2025-07-28", None), radky)

    def test_nova_krivka_nahradi_starou(self):
        load.zapis(self.spojeni, rozeber_mernou_krivku(vzorek_krivka()))
        data = vzorek_krivka()
        data["curveID"] = "66"
        data["dtFrom"] = "01.11.2026"
        data["curveData"]["data"]["values"] = [[90, 2.2], [100, 2.7]]
        hlaseni = load.zapis(self.spojeni, rozeber_mernou_krivku(data))
        self.assertIn("č. 66: zapsáno bodů: 2 (nahradila křivku č. 65)", hlaseni)
        self.assertEqual(self.krivka(), [(90.0, 2.2, "66", "2026-11-01", None), (100.0, 2.7, "66", "2026-11-01", None)])

    def test_tataz_krivka_podruhe(self):
        load.zapis(self.spojeni, rozeber_mernou_krivku(vzorek_krivka()))
        hlaseni = load.zapis(self.spojeni, rozeber_mernou_krivku(vzorek_krivka()))
        self.assertNotIn("nahradila", hlaseni)
        self.assertEqual(len(self.krivka()), 10)

    def test_opakovany_vodni_stav_plati_posledni(self):
        data = vzorek_krivka()
        data["curveData"]["data"]["values"].append([100, 2.9])
        with self.assertLogs("backend.pipeline.parse", level="WARNING"):
            obsah = rozeber_mernou_krivku(data)
        load.zapis(self.spojeni, obsah)
        self.assertEqual(self.krivka()[0][:2], (100.0, 2.9))
        self.assertEqual(len(self.krivka()), 10)

    def test_chyba_pri_zapisu_krivky_necha_starou(self):
        load.zapis(self.spojeni, rozeber_mernou_krivku(vzorek_krivka()))
        vadna = rozeber_mernou_krivku(vzorek_krivka())
        vadna["curve_id"] = "66"
        del vadna["body"][5]["q"]
        with self.assertRaises(sqlite3.Error):
            load.zapis(self.spojeni, vadna)
        self.assertEqual({r[2] for r in self.krivka()}, {"65"})
        self.assertEqual(len(self.krivka()), 10)

    def test_krivka_stanice_mimo_katalog(self):
        data = vzorek_krivka()
        data["objID"] = "0-203-1-999999"
        with self.assertRaises(load.NesouladSDatabazi):
            load.zapis(self.spojeni, rozeber_mernou_krivku(data))

    def test_prehled_charakteristik(self):
        load.zapis(self.spojeni, rozeber_charakteristiky(vzorek_mdq()))
        load.zapis(self.spojeni, rozeber_charakteristiky(vzorek_ny()))
        load.zapis(self.spojeni, rozeber_mernou_krivku(vzorek_krivka()))
        self.assertEqual(db.prehled_charakteristik(self.spojeni), (
            [("PA", 1, 1), ("QA", 1, 1), ("QM", 1, 13), ("QN", 1, 7)],
            (1, 10, "2025-07-28", "2025-07-28")))

    def test_pocatky_a_delky_behu_predpovedi(self):
        load.zapis_zaznamy(self.spojeni, beh_predpovedi("2026-09-29", 11, hodnota=145))
        load.zapis_zaznamy(self.spojeni, beh_predpovedi("2026-09-30", 11, hodnota=146, pocet=3))
        load.zapis_zaznamy(self.spojeni, beh_predpovedi("2026-09-30", 5, hodnota=146, station_id="Y"))
        self.assertEqual(db.pocatky_podle_hodiny(self.spojeni), [("05", 1), ("11", 2)])
        self.assertEqual(db.delky_behu(self.spojeni), [("H_F", 3, 1), ("H_F", 4, 2)])


# Stavba databáze a migrace

class TestStavbaDatabaze(unittest.TestCase):

    def setUp(self):
        # na Windows může soubor chvíli držet antivirus
        slozka = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(slozka.cleanup)
        self.slozka = slozka.name
        self.databaze = os.path.join(self.slozka, "nova", "hydro.sqlite")

    def stara_databaze(self, prikazy, verze):
        os.makedirs(os.path.dirname(self.databaze))
        stara = sqlite3.connect(self.databaze)
        for prikaz in prikazy:
            stara.execute(prikaz)
        stara.execute(f"PRAGMA user_version = {verze}")
        stara.commit()
        stara.close()

    def test_nova_databaze_je_prazdna(self):
        spojeni = db.pripoj(self.databaze)
        self.addCleanup(spojeni.close)
        self.assertEqual(db.pocty(spojeni), {"indicator": 0, "station": 0, "station_limit": 0, "station_imgw": 0,
                                             "observation": 0, "forecast": 0, "characteristic": 0,
                                             "rating_curve": 0, "phenomenon_imgw": 0, "period_imgw": 0,
                                             "warning_imgw": 0})

    def test_databaze_vznikne_i_se_slozkou(self):
        db.pripoj(self.databaze).close()
        self.assertTrue(os.path.isfile(self.databaze))

    def test_rezim_wal(self):
        db.pripoj(self.databaze).close()
        spojeni = sqlite3.connect(self.databaze)
        self.addCleanup(spojeni.close)
        self.assertEqual(spojeni.execute("PRAGMA journal_mode").fetchone()[0], "wal")

    def test_ctenar_neblokuje_otevreni_ani_zapis(self):
        prvni = db.pripoj(self.databaze)
        load.zapis_ciselniku(prvni, rozeber_metadata(vzorek_ciselnik()))
        prvni.close()
        ctenar = sqlite3.connect(self.databaze)
        self.addCleanup(ctenar.close)
        ctenar.execute("BEGIN")
        ctenar.execute("SELECT * FROM indicator").fetchone()
        spojeni = db.pripoj(self.databaze)
        self.addCleanup(spojeni.close)
        load.zapis_ciselniku(spojeni, rozeber_metadata(vzorek_ciselnik_historical()))
        self.assertEqual(db.pocty(spojeni)["indicator"], 11)

    def test_otevreni_databazi_nezmeni(self):
        db.pripoj(self.databaze).close()
        with open(self.databaze, "rb") as soubor:
            pred = soubor.read()
        db.pripoj(self.databaze).close()
        with open(self.databaze, "rb") as soubor:
            self.assertEqual(soubor.read(), pred)

    def test_nova_databaze_si_pamatuje_cislo_stavby(self):
        db.pripoj(self.databaze).close()
        spojeni = sqlite3.connect(self.databaze)
        self.addCleanup(spojeni.close)
        self.assertEqual(spojeni.execute("PRAGMA user_version").fetchone()[0], db.VERZE_STAVBY)

    def test_cizi_klice_jsou_zapnute(self):
        spojeni = db.pripoj(self.databaze)
        self.addCleanup(spojeni.close)
        self.assertEqual(spojeni.execute("PRAGMA foreign_keys").fetchone()[0], 1)

    def test_data_preziji_zavreni_a_nove_otevreni(self):
        spojeni = db.pripoj(self.databaze)
        priprav(spojeni)
        load.zapis_zaznamy(spojeni, rozeber(vzorek_recent()))
        spojeni.close()
        spojeni = db.pripoj(self.databaze)
        self.addCleanup(spojeni.close)
        self.assertEqual(db.pocet_radku(spojeni, "observation"), 4)
        self.assertEqual(db.pocet_radku(spojeni, "forecast"), 2)
        self.assertEqual(db.pocet_radku(spojeni, "station"), 7)

    def test_databaze_z_prvni_verze_se_odmitne(self):
        self.stara_databaze(["CREATE TABLE observation (station_id TEXT, tscon_id TEXT, issued_at TEXT, ts TEXT, value REAL)",
                             "INSERT INTO observation VALUES ('X', 'H', '', '2025-01-01T00:00:00Z', 1.5)"], verze=0)
        with self.assertRaises(db.StaraDatabaze) as zachycena:
            db.pripoj(self.databaze)
        self.assertIn(f"má stavbu verze 0, program čeká verzi {db.VERZE_STAVBY}", str(zachycena.exception))
        self.assertIn("Smažte ten soubor", str(zachycena.exception))

        kontrola = sqlite3.connect(self.databaze)
        self.addCleanup(kontrola.close)
        self.assertEqual(kontrola.execute("SELECT COUNT(*) FROM observation").fetchone()[0], 1)
        self.assertEqual(kontrola.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE name = 'station'").fetchone()[0], 0)

    def test_databaze_z_druhe_verze_se_odmitne(self):
        self.stara_databaze(["CREATE TABLE observation (station_id TEXT, tscon_id TEXT, ts TEXT, value REAL)",
                             "CREATE TABLE forecast (station_id TEXT, tscon_id TEXT, origin_ts TEXT, ts TEXT, value REAL)"],
                            verze=1)
        with self.assertRaises(db.StaraDatabaze) as zachycena:
            db.pripoj(self.databaze)
        self.assertIn(f"má stavbu verze 1, program čeká verzi {db.VERZE_STAVBY}", str(zachycena.exception))

    def test_databaze_z_verze_2_se_prevede(self):
        # verze 2 neměla tabulky characteristic a rating_curve
        stavba_2 = db.SCHEMA.split("-- Dlouhodobé charakteristiky")[0]
        self.assertNotIn("characteristic", stavba_2)
        os.makedirs(os.path.dirname(self.databaze))
        stara = sqlite3.connect(self.databaze)
        stara.executescript(stavba_2)
        stara.execute("INSERT INTO indicator VALUES ('H', 'Vodní stav', 'CM', 'cm', '2026-10-09T23:00:06Z')")
        stara.execute("PRAGMA user_version = 2")
        stara.commit()
        stara.close()

        spojeni = db.pripoj(self.databaze)
        self.assertEqual(spojeni.execute("PRAGMA user_version").fetchone()[0], db.VERZE_STAVBY)
        self.assertEqual(db.pocty(spojeni)["indicator"], 1)
        self.assertEqual(db.pocty(spojeni)["characteristic"], 0)
        self.assertEqual(db.pocty(spojeni)["station_imgw"], 0)
        spojeni.close()
        with open(self.databaze, "rb") as soubor:
            pred = soubor.read()
        db.pripoj(self.databaze).close()
        with open(self.databaze, "rb") as soubor:
            self.assertEqual(soubor.read(), pred)

    def stavba_3(self):
        # přestavba bez DROP COLUMN, starší SQLite (3.45) ho nezvládne na posledním sloupci za komentářem
        db.pripoj(self.databaze).close()
        stara = sqlite3.connect(self.databaze)
        try:
            stara.executescript(f"DROP TABLE station_imgw; DROP TABLE station; {STANICE_VERZE_3};")
            stara.execute("INSERT INTO station (station_id, dbc, name, chp_2, source_created) "
                          "VALUES ('0-203-1-294000', '294000', 'Bohumín', '2-03', '2026-12-19T23:00:04Z')")
            stara.execute("PRAGMA user_version = 3")
            stara.commit()
        except BaseException:
            stara.close()
            raise
        return stara

    def test_databaze_z_verze_3_se_prevede(self):
        self.stavba_3().close()
        spojeni = db.pripoj(self.databaze)
        self.addCleanup(spojeni.close)
        self.assertEqual(spojeni.execute("PRAGMA user_version").fetchone()[0], db.VERZE_STAVBY)
        self.assertEqual(spojeni.execute("SELECT station_id, chp_2, provider FROM station").fetchall(),
                         [("0-203-1-294000", "2-03", "CHMU")])
        self.assertEqual(db.pocty(spojeni)["station_imgw"], 0)
        # převedená databáze má sloupce ve stejném pořadí jako nová
        nova = db.pripoj(":memory:")
        self.addCleanup(nova.close)
        for tabulka in ("station", "station_imgw"):
            self.assertEqual(spojeni.execute(f"PRAGMA table_info({tabulka})").fetchall(),
                             nova.execute(f"PRAGMA table_info({tabulka})").fetchall())

    def test_prevod_jde_dokoncit_i_po_padu(self):
        # simulace pádu uprostřed migrace: sloupec už existuje, ale user_version je pořád 3
        stara = self.stavba_3()
        stara.execute("ALTER TABLE station ADD COLUMN provider TEXT NOT NULL DEFAULT 'CHMU' "
                      "CHECK (provider IN ('CHMU', 'IMGW'))")
        stara.commit()
        stara.close()
        spojeni = db.pripoj(self.databaze)
        self.addCleanup(spojeni.close)
        self.assertEqual(spojeni.execute("PRAGMA user_version").fetchone()[0], db.VERZE_STAVBY)
        self.assertEqual(spojeni.execute("SELECT provider FROM station").fetchall(), [("CHMU",)])

    def stavba_4(self):
        # verze 4 = dnešní stavba s tabulkou station_imgw bez sloupce basin (zase bez DROP COLUMN)
        db.pripoj(self.databaze).close()
        stara = sqlite3.connect(self.databaze)
        try:
            stara.executescript(f"DROP TABLE station_imgw; {STANICE_IMGW_VERZE_4};")
            stara.execute("INSERT INTO station (station_id, dbc, name, stream, source_created, provider) "
                          "VALUES ('IMGW-149180020', '149180020', 'Chałupki', 'Odra', '2026-12-20T15:05:00Z', 'IMGW')")
            stara.execute("INSERT INTO station_imgw VALUES ('IMGW-149180020', 725.82, 192.727, 300, 420, "
                          "'2026-12-20T15:05:00Z')")
            stara.execute("PRAGMA user_version = 4")
            stara.commit()
        except BaseException:
            stara.close()
            raise
        return stara

    def test_databaze_z_verze_4_se_prevede(self):
        self.stavba_4().close()
        spojeni = db.pripoj(self.databaze)
        self.addCleanup(spojeni.close)
        self.assertEqual(spojeni.execute("PRAGMA user_version").fetchone()[0], db.VERZE_STAVBY)
        # údaje zůstanou, dílčí povodí doplní nejbližší kolo stahování IMGW
        self.assertEqual(spojeni.execute("SELECT * FROM station_imgw").fetchall(),
                         [("IMGW-149180020", 725.82, 192.727, 300, 420, "2026-12-20T15:05:00Z", None)])
        nova = db.pripoj(":memory:")
        self.addCleanup(nova.close)
        self.assertEqual(spojeni.execute("PRAGMA table_info(station_imgw)").fetchall(),
                         nova.execute("PRAGMA table_info(station_imgw)").fetchall())
        self.assertEqual(load.zapis_povodi_imgw(spojeni, {"IMGW-149180020": "PL-01"}), 1)

    def test_prevod_z_verze_4_jde_dokoncit_i_po_padu(self):
        # sloupec basin už přidaný, ale verze pořád 4
        stara = self.stavba_4()
        stara.execute("ALTER TABLE station_imgw ADD COLUMN basin TEXT")
        stara.commit()
        stara.close()
        spojeni = db.pripoj(self.databaze)
        self.addCleanup(spojeni.close)
        self.assertEqual(spojeni.execute("PRAGMA user_version").fetchone()[0], db.VERZE_STAVBY)
        self.assertEqual(spojeni.execute("SELECT station_id, basin FROM station_imgw").fetchall(),
                         [("IMGW-149180020", None)])

    def test_databaze_z_verze_5_dostane_tabulky_archivu_imgw(self):
        db.pripoj(self.databaze).close()
        stara = sqlite3.connect(self.databaze)
        stara.executescript("DROP TABLE phenomenon_imgw; DROP TABLE period_imgw; PRAGMA user_version = 5;")
        stara.close()
        spojeni = db.pripoj(self.databaze)
        self.addCleanup(spojeni.close)
        self.assertEqual(spojeni.execute("PRAGMA user_version").fetchone()[0], db.VERZE_STAVBY)
        self.assertEqual(db.pocty(spojeni)["phenomenon_imgw"], 0)
        nova = db.pripoj(":memory:")
        self.addCleanup(nova.close)
        for tabulka in ("phenomenon_imgw", "period_imgw"):
            self.assertEqual(spojeni.execute(f"PRAGMA table_info({tabulka})").fetchall(),
                             nova.execute(f"PRAGMA table_info({tabulka})").fetchall())

    def test_soubor_ktery_neni_databaze(self):
        os.makedirs(os.path.dirname(self.databaze))
        with open(self.databaze, "w", encoding="utf-8") as soubor:
            soubor.write("tohle není databáze, ale obyčejný text, který je dost dlouhý " * 5)
        with self.assertRaises(sqlite3.Error):
            db.pripoj(self.databaze)

    def test_neznama_tabulka(self):
        spojeni = db.pripoj(":memory:")
        self.addCleanup(spojeni.close)
        with self.assertRaises(ValueError):
            db.pocet_radku(spojeni, "observation; DROP TABLE observation")


# Příkazová řádka

class TestPrikazovaRadka(unittest.TestCase):

    def setUp(self):
        slozka = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(slozka.cleanup)
        self.slozka = slozka.name
        self.databaze = os.path.join(self.slozka, "hydro.sqlite")

    def uloz_json(self, nazev, data) -> str:
        cesta = os.path.join(self.slozka, nazev)
        os.makedirs(os.path.dirname(cesta), exist_ok=True)
        with open(cesta, "w", encoding="utf-8") as soubor:
            json.dump(data, soubor, ensure_ascii=False)
        return cesta

    def uloz_metadata(self) -> list[str]:
        return [self.uloz_json(os.path.join("metadata", "meta2-20261009.json"), vzorek_ciselnik()),
                self.uloz_json(os.path.join("metadata", "historical", "meta2.json"), vzorek_ciselnik_historical()),
                self.uloz_json(os.path.join("metadata", "meta1-20260917.json"), vzorek_katalog())]

    def spust(self, argumenty):
        vystup = io.StringIO()
        with redirect_stdout(vystup):
            kod = load.main(argumenty, cesta_databaze=self.databaze)
        return kod, vystup.getvalue()

    def pocty_v_souboru(self):
        spojeni = db.pripoj(self.databaze)
        try:
            return db.pocty(spojeni)
        finally:
            spojeni.close()

    def test_bez_argumentu(self):
        kod, text = self.spust([])
        self.assertEqual(kod, 2)
        self.assertIn("Použití", text)

    def test_dva_behy_programu_po_sobe(self):
        soubory = self.uloz_metadata() + [self.uloz_json("recent.json", vzorek_recent())]
        kod, text = self.spust(soubory)
        self.assertEqual(kod, 0)
        self.assertIn("číselník ukazatelů z 2026-10-09T23:00:06Z: ukazatelů v souboru: 5, zapsáno: 5", text)
        self.assertIn("katalog stanic z 2026-09-17T23:00:04Z: stanic v souboru: 5, zapsáno: 5", text)
        self.assertIn("zapsáno měření: 4, hodnot předpovědi: 2", text)
        self.assertIn("číselník ukazatelů: řádků před zápisem: 0, po zápisu: 11", text)
        self.assertIn("stanice: řádků před zápisem: 0, po zápisu: 5", text)
        self.assertIn("limity: řádků před zápisem: 0, po zápisu: 10", text)
        self.assertIn("měření: řádků před zápisem: 0, po zápisu: 4", text)
        self.assertIn("předpovědi: řádků před zápisem: 0, po zápisu: 2", text)
        kod, text = self.spust(soubory)
        self.assertEqual(kod, 0)
        self.assertIn("stanice: řádků před zápisem: 5, po zápisu: 5", text)
        self.assertIn("měření: řádků před zápisem: 4, po zápisu: 4", text)
        self.assertIn("předpovědi: řádků před zápisem: 2, po zápisu: 2", text)

    def test_poradi_souboru_si_program_urci_sam(self):
        data = self.uloz_json("recent.json", vzorek_recent())
        vymezeni = os.path.join(self.slozka, "stanice_povodi_odry.csv")
        with open(vymezeni, "w", encoding="utf-8", newline="") as soubor:
            soubor.write(VYMEZENI_CSV)
        historicka = self.uloz_json("meta1-historical.json", vzorek_metadata_stanic())
        # data a vymezení záměrně před katalogem a číselníky
        kod, text = self.spust([data, vymezeni, historicka] + list(reversed(self.uloz_metadata())))
        self.assertEqual(kod, 1)  # vymezení má stanici mimo katalog (Budišov)
        poradi = [text.index(kus) for kus in ("číselník ukazatelů z", "katalog stanic z", "metadata stanic z",
                                               "vymezení se nezapsalo", "zapsáno měření: 4")]
        self.assertEqual(poradi, sorted(poradi))
        self.assertIn("doplněno stanic: 1, přeskočeno (nejsou v tabulce stanic): 1", text)
        self.assertIn("(první: 0-203-1-247100)", text)

    def test_slozka_i_vzor_s_hvezdickou(self):
        self.uloz_metadata()
        self.uloz_json(os.path.join("raw", "20260929_0-203-1-294000.json"), vzorek_recent())
        self.uloz_json(os.path.join("raw", "H_0-203-1-294000_MQ_2025.json"), vzorek_mesicni())
        with open(os.path.join(self.slozka, "metadata", "poznamky.txt"), "w", encoding="utf-8") as soubor:
            soubor.write("tenhle soubor program ve složce přeskočí, není to .json ani .csv")
        kod, text = self.spust([os.path.join(self.slozka, "metadata"), os.path.join(self.slozka, "raw", "2026*.json")])
        self.assertEqual(kod, 0)
        self.assertEqual(text.count("zapsáno měření"), 1)
        self.assertNotIn("poznamky.txt", text)
        self.assertEqual(self.pocty_v_souboru()["indicator"], 11)
        self.assertLess(text.index("číselník ukazatelů z 2025-02-13"), text.index("číselník ukazatelů z 2026-10-09"))

    def test_soubor_zadany_dvakrat_se_zapise_jednou(self):
        data = self.uloz_json(os.path.join("raw", "recent.json"), vzorek_recent())
        jinak = os.path.join(self.slozka, ".", "raw", "recent.json")
        kod, text = self.spust(self.uloz_metadata() + [data, jinak, os.path.join(self.slozka, "raw")])
        self.assertEqual(kod, 0)
        self.assertEqual(text.count("zapsáno měření"), 1)

    def test_vzor_bez_shody(self):
        kod, text = self.spust(self.uloz_metadata() + [os.path.join(self.slozka, "nic*.json")])
        self.assertEqual(kod, 1)
        self.assertIn("nic*.json", text)
        self.assertIn("soubor nejde otevřít", text)

    def test_vzor_ktery_odpovida_slozce(self):
        self.uloz_metadata()
        kod, text = self.spust([os.path.join(self.slozka, "meta*")])
        self.assertEqual(kod, 0)
        self.assertEqual(self.pocty_v_souboru()["indicator"], 11)

    def test_dve_vymezeni_v_jednom_behu(self):
        for nazev in ("a.csv", "b.csv"):
            with open(os.path.join(self.slozka, nazev), "w", encoding="utf-8", newline="") as soubor:
                soubor.write("objID,chp_2\r\n0-203-1-294000,2-03\r\n")
        kod, text = self.spust(self.uloz_metadata() + [os.path.join(self.slozka, "a.csv"),
                                                       os.path.join(self.slozka, "b.csv")])
        self.assertEqual(kod, 0)
        self.assertIn("UPOZORNĚNÍ: zadaná vymezení povodí: 2", text)

    def test_vadny_soubor_nezastavi_ostatni(self):
        dobry = self.uloz_json("dobry.json", vzorek_mesicni())
        spatny = os.path.join(self.slozka, "spatny.json")
        with open(spatny, "w", encoding="utf-8") as soubor:
            soubor.write("{nesmysl")
        kod, text = self.spust([spatny, os.path.join(self.slozka, "neni.json"), dobry] + self.uloz_metadata())
        self.assertEqual(kod, 1)
        self.assertIn("není platný JSON", text)
        self.assertIn("soubor nejde otevřít", text)
        self.assertIn("zapsáno měření: 24, hodnot předpovědi: 0", text)
        self.assertEqual(self.pocty_v_souboru()["observation"], 24)

    def test_data_bez_katalogu(self):
        kod, text = self.spust([self.uloz_json("recent.json", vzorek_recent())])
        self.assertEqual(kod, 1)
        self.assertIn("stanice 0-203-1-294000 není v tabulce stanic "
                      "(není v žádném načteném denním katalogu stanic meta1)", text)
        self.assertIn("ukazatel H není v číselníku ukazatelů", text)
        self.assertEqual(self.pocty_v_souboru()["observation"], 0)

    def test_prazdna_slozka(self):
        os.makedirs(os.path.join(self.slozka, "prazdna"))
        kod, text = self.spust([os.path.join(self.slozka, "prazdna")])
        self.assertEqual(kod, 1)
        self.assertIn("není žádný soubor .json, .json.zip, .json.gz, .csv ani soubor archivu IMGW", text)

    # seznamy stanic IMGW leží v data/ vedle českého vymezení, import celé složky je nesmí brát jako vymezení
    def test_seznamy_imgw_ve_slozce_preskoci(self):
        slozka = os.path.join(self.slozka, "data")
        os.makedirs(slozka)
        for jmeno in load.NEIMPORTOVAT + ("hybas_eu_lev01-12_v1c.zip",):
            with open(os.path.join(slozka, jmeno), "w", encoding="utf-8") as soubor:
                soubor.write("id_stacji,povodi\n")
        kod, text = self.spust([slozka])
        self.assertEqual(kod, 1)
        self.assertIn("není žádný soubor", text)
        self.assertEqual(load.rozbal_cesty([os.path.join(slozka, "*")]), [])
        jmenem = os.path.join(slozka, "stanice_imgw.csv")
        self.assertEqual(load.rozbal_cesty([jmenem]), [jmenem])

    def test_stara_databaze_se_ohlasi_srozumitelne(self):
        stara = sqlite3.connect(self.databaze)
        stara.execute("CREATE TABLE observation (station_id TEXT)")
        stara.commit()
        stara.close()
        kod, text = self.spust([self.uloz_json("mesicni.json", vzorek_mesicni())])
        self.assertEqual(kod, 1)
        self.assertIn("Smažte ten soubor", text)

    def test_prehled_prazdne_databaze(self):
        vystup = io.StringIO()
        with redirect_stdout(vystup):
            kod = db.main(self.databaze)
        self.assertEqual(kod, 0)
        self.assertIn("stanice (tabulka station), stanic: 0 (načtěte katalog stanic)", vystup.getvalue())
        self.assertIn("měření (tabulka observation), řádků: 0", vystup.getvalue())

    def test_prehled_z_prikazove_radky(self):
        self.spust(self.uloz_metadata() + [self.uloz_json("recent.json", vzorek_recent())])
        vystup = io.StringIO()
        with redirect_stdout(vystup):
            kod = db.main(self.databaze)
        text = vystup.getvalue()
        self.assertEqual(kod, 0)
        self.assertIn("číselník ukazatelů (tabulka indicator), ukazatelů: 11", text)
        self.assertIn("stanice (tabulka station), stanic: 5, nejnovější katalog: 2026-09-17T23:00:04Z", text)
        self.assertIn("povodí II. řádu: zatím neurčeno", text)
        self.assertIn("limity (tabulka station_limit), řádků: 10", text)
        self.assertIn("měření (tabulka observation), řádků: 4", text)
        self.assertIn("0-203-1-294000 H: hodnot: 3, chybějících: 0, "
                      "od 2026-09-29T00:00:00Z do 2026-09-29T04:20:00Z", text)
        self.assertIn("předpovědi (tabulka forecast), řádků: 2", text)
        self.assertIn("0-203-1-294000 H_F: běhů: 1, hodnot: 2, "
                      "počátky od 2026-09-29T11:00:00Z do 2026-09-29T11:00:00Z", text)

    def test_charakteristiky_z_prikazove_radky(self):
        soubory = [self.uloz_json(os.path.join("raw", "characteristic", "discharge_rating_curve",
                                               "RC_0-203-1-294000.json"), vzorek_krivka()),
                   self.uloz_json(os.path.join("raw", "characteristic", "hydrological_characteristic",
                                               "CHAR_MDQ_0-203-1-294000.json"), vzorek_mdq())]
        kod, text = self.spust(soubory + self.uloz_metadata())
        self.assertEqual(kod, 0)
        self.assertLess(text.index("katalog stanic z"), text.index("hydrologické charakteristiky stanice"))
        self.assertLess(text.index("hydrologické charakteristiky stanice"), text.index("měrná křivka stanice"))
        self.assertIn("charakteristiky: řádků před zápisem: 0, po zápisu: 15", text)
        self.assertIn("měrné křivky: řádků před zápisem: 0, po zápisu: 10", text)
        vystup = io.StringIO()
        with redirect_stdout(vystup):
            db.main(self.databaze)
        prehled = vystup.getvalue()
        self.assertIn("charakteristiky (tabulka characteristic), řádků: 15", prehled)
        self.assertIn("  QM: stanic: 1, hodnot: 13", prehled)
        self.assertIn("měrné křivky (tabulka rating_curve), stanic: 1, bodů: 10, "
                      "začátky platnosti od 2025-07-28 do 2025-07-28", prehled)

    def test_prehled_s_polskymi_stanicemi(self):
        kod, _ = self.spust(self.uloz_metadata() + [self.uloz_json("20261010T120500Z.json", obal_imgw())])
        self.assertEqual(kod, 0)
        vystup = io.StringIO()
        with redirect_stdout(vystup):
            db.main(self.databaze)
        text = vystup.getvalue()
        self.assertIn("stanice (tabulka station), stanic: 6, nejnovější katalog: 2026-09-17T23:00:04Z", text)
        self.assertIn("  z toho polských stanic IMGW: 1, poslední stažení: 2026-10-10T12:05:00Z "
                      "(údaje v tabulce station_imgw: 1)", text)
        self.assertIn("  dílčí povodí polských stanic: PL-01: 1\n", text)
        self.assertIn("IMGW-149180020 H: hodnot: 1, chybějících: 0, od 2026-10-10T11:20:00Z", text)

    def test_prehled_polske_stanice_bez_povodi(self):
        # po převodu z verze 4 mají stanice povodí prázdné, dokud ho nenastaví kolo IMGW
        kod, _ = self.spust(self.uloz_metadata() + [self.uloz_json("20261010T120500Z.json", obal_imgw())])
        self.assertEqual(kod, 0)
        spojeni = sqlite3.connect(self.databaze)
        with spojeni:
            spojeni.execute("UPDATE station_imgw SET basin = NULL")
        spojeni.close()
        vystup = io.StringIO()
        with redirect_stdout(vystup):
            db.main(self.databaze)
        self.assertIn("  dílčí povodí polských stanic: bez povodí: 1\n", vystup.getvalue())

    def test_jen_polske_stanice_bez_katalogu(self):
        soubory = [self.uloz_json("meta2.json", vzorek_ciselnik()), self.uloz_json("imgw.json", obal_imgw())]
        self.assertEqual(self.spust(soubory)[0], 0)
        vystup = io.StringIO()
        with redirect_stdout(vystup):
            db.main(self.databaze)
        self.assertIn("stanic: 1, nejnovější katalog: zatím žádný (načtěte katalog stanic)", vystup.getvalue())

    def test_poradi_obnovy_uprednostni_overena_data_pred_provoznimi(self):
        cesty = [
            os.path.join("data", "raw", "historical", "2025.json"),
            os.path.join("data", "raw", "now", "predpovedi", "2026.json"),
            os.path.join("data", "raw", "recent", "2026.json"),
            os.path.join("data", "raw", "now", "data", "2026.json"),
        ]
        serazene = sorted(cesty, key=load._poradi_dat)
        self.assertEqual(serazene, [
            os.path.join("data", "raw", "now", "predpovedi", "2026.json"),
            os.path.join("data", "raw", "now", "data", "2026.json"),
            os.path.join("data", "raw", "recent", "2026.json"),
            os.path.join("data", "raw", "historical", "2025.json"),
        ])

    def test_prehled_predpovedi_z_prikazove_radky(self):
        self.spust(self.uloz_metadata() + [self.uloz_json("recent.json", vzorek_recent())])
        vystup = io.StringIO()
        with redirect_stdout(vystup):
            db.main(self.databaze)
        text = vystup.getvalue()
        self.assertIn("0-203-1-294000 H: hodnot: 3, chybějících: 0, od 2026-09-29T00:00:00Z do "
                      "2026-09-29T04:20:00Z, hodnoty od 146 do 147", text)
        self.assertIn("počátky od 2026-09-29T11:00:00Z do 2026-09-29T11:00:00Z, hodnoty od 144 do 145", text)
        self.assertIn("počátky běhů podle hodiny (UTC): 11: 1", text)
        self.assertIn("délka běhů H_F: 2 hodnot: 1", text)
        self.assertIn("měrné křivky (tabulka rating_curve), stanic: 0, bodů: 0\n", text)