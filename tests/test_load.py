"""
test_load.py -- automatické testy databáze (backend/db.py) a zápisu
do ní (backend/pipeline/load.py).

Spuštění ze složky projektu, spolu s ostatními testy:
    python -m unittest -v

Testy nesahají na skutečnou databázi data/hydro.sqlite. Používají
databázi v paměti (":memory:") nebo dočasný soubor, který se po testu
sám smaže. Vzorky souborů berou z test_parse.py, aby parser i zápis
pracovaly se stejnými daty.
"""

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
from backend.pipeline.parse import rozeber, rozeber_metadata
from tests.test_parse import (VYMEZENI_CSV, obal_metadat, umely_radek_katalogu, vzorek_ciselnik,
                              vzorek_ciselnik_historical, vzorek_katalog, vzorek_mesicni,
                              vzorek_metadata_stanic, vzorek_recent, HLAVICKA_KATALOGU)

# Jednotky ukazatelů, jak je uvádí číselník. Pomocná funkce zaznam() podle
# nich dá záznamu správnou jednotku, aby prošel kontrolou jednotek.
JEDNOTKY = {"H": "CM", "H_F": "CM", "Q": "M3_S", "Q_F": "M3_S", "QM": "M3_S", "TM": "0C"}


def zaznam(ts="2025-01-01T00:00:00Z", value=1.5, tscon_id="H", station_id="X", unit=None):
    """Jeden záznam ve tvaru, jaký vrací parser. Bez argumentů dá vždy stejný."""
    return {"station_id": station_id, "tscon_id": tscon_id, "unit": unit or JEDNOTKY[tscon_id],
            "ts": ts, "value": value}


def beh_predpovedi(den, hodina, hodnota, pocet=4, tscon_id="H_F", station_id="X"):
    """
    Záznamy jednoho běhu předpovědi: `pocet` hodinových hodnot počínaje
    zadaným dnem (např. "2026-09-29") a hodinou. Všechny mají stejnou hodnotu.
    """
    return [zaznam(ts=f"{den}T{hodina + i:02d}:00:00Z", value=hodnota, tscon_id=tscon_id, station_id=station_id)
            for i in range(pocet)]


def katalog(*radky, vytvoreno="2026-09-17T23:00:04Z"):
    """Katalog stanic se zadanými řádky, rovnou přečtený parserem."""
    return rozeber_metadata(obal_metadat(HLAVICKA_KATALOGU, list(radky), vytvoreno=vytvoreno))


def priprav(spojeni):
    """
    Zapíše do prázdné databáze oba číselníky a katalog s pěti skutečnými
    stanicemi a dvěma umělými (X a Y). Teprve pak jde zapisovat data.
    """
    load.zapis_ciselniku(spojeni, rozeber_metadata(vzorek_ciselnik()))
    load.zapis_ciselniku(spojeni, rozeber_metadata(vzorek_ciselnik_historical()))
    data = vzorek_katalog()
    data["data"]["data"]["values"] += [umely_radek_katalogu("X"), umely_radek_katalogu("Y")]
    load.zapis_katalogu(spojeni, rozeber_metadata(data))


class TestSDatabaziVPameti(unittest.TestCase):
    """Společný základ: před každým testem nová databáze v paměti s číselníky a stanicemi."""

    def setUp(self):
        self.spojeni = db.pripoj(":memory:")
        self.addCleanup(self.spojeni.close)       # po testu spojení zavřít
        priprav(self.spojeni)

    def mereni(self, podminka="1 = 1"):
        """Řádky tabulky observation jako seznam n-tic, seřazené podle klíče."""
        return self.spojeni.execute(
            f"SELECT station_id, tscon_id, ts, value FROM observation WHERE {podminka} "
            "ORDER BY station_id, tscon_id, ts").fetchall()

    def predpovedi(self, podminka="1 = 1"):
        """Řádky tabulky forecast jako seznam n-tic, seřazené podle klíče."""
        return self.spojeni.execute(
            f"SELECT station_id, tscon_id, origin_ts, ts, value FROM forecast WHERE {podminka} "
            "ORDER BY station_id, tscon_id, origin_ts, ts").fetchall()

    def stanice(self, station_id, sloupce="*"):
        """Jeden řádek tabulky station."""
        return self.spojeni.execute(f"SELECT {sloupce} FROM station WHERE station_id = ?", (station_id,)).fetchone()

    def limit(self, station_id, quantity):
        """Řádek limitů stanice pro danou veličinu: (dry, spa1, spa2, spa3, q50, source_created)."""
        return self.spojeni.execute(
            "SELECT dry, spa1, spa2, spa3, q50, source_created FROM station_limit "
            "WHERE station_id = ? AND quantity = ?", (station_id, quantity)).fetchone()


# ---------------------------------------------------------------------------
# 1. Měření
# ---------------------------------------------------------------------------

class TestZapisMereni(TestSDatabaziVPameti):

    def test_zapis_mesicniho_souboru(self):
        vysledek = load.zapis_zaznamy(self.spojeni, rozeber(vzorek_mesicni()))
        self.assertEqual(vysledek, (24, 0))                       # 24 měření, žádná předpověď
        self.assertEqual(db.pocet_radku(self.spojeni), 24)
        self.assertEqual(self.mereni()[0], ("0-203-1-294000", "QM", "2025-01-01T00:00:00Z", 37.7581))

    def test_opakovany_zapis_nic_nezdvoji(self):
        zaznamy = rozeber(vzorek_mesicni())
        load.zapis_zaznamy(self.spojeni, zaznamy)
        load.zapis_zaznamy(self.spojeni, zaznamy)                 # tentýž soubor podruhé
        self.assertEqual(db.pocet_radku(self.spojeni), 24)        # pořád 24, ne 48

    def test_opravena_hodnota_se_prepise(self):
        load.zapis_zaznamy(self.spojeni, [zaznam(value=1.5)])
        load.zapis_zaznamy(self.spojeni, [zaznam(value=2.5)])     # stejný klíč, jiná hodnota
        self.assertEqual(self.mereni(), [("X", "H", "2025-01-01T00:00:00Z", 2.5)])

    def test_chybejici_hodnota_je_null(self):
        load.zapis_zaznamy(self.spojeni, [zaznam(value=None)])
        self.assertEqual(len(self.mereni("value IS NULL")), 1)    # NULL, ne nula
        self.assertEqual(len(self.mereni("value = 0")), 0)

    def test_hodnota_se_muze_zmenit_na_chybejici(self):
        load.zapis_zaznamy(self.spojeni, [zaznam(value=1.5)])
        load.zapis_zaznamy(self.spojeni, [zaznam(value=None)])
        self.assertIsNone(self.mereni()[0][3])

    def test_cele_cislo_se_ulozi_jako_desetinne(self):
        load.zapis_zaznamy(self.spojeni, [zaznam(value=147)])
        typ = self.spojeni.execute("SELECT typeof(value) FROM observation").fetchone()[0]
        self.assertEqual(typ, "real")                             # sloupec je REAL, 147 se uloží jako 147.0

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
        del vadny["ts"]                     # záznam bez času: příkaz SQL nedostane :ts a skončí chybou
        davka = [zaznam(ts="2025-01-01T00:00:00Z"), zaznam(ts="2025-01-01T00:10:00Z"), vadny]
        with self.assertRaises(sqlite3.Error):
            load.zapis_zaznamy(self.spojeni, davka)
        self.assertEqual(db.pocet_radku(self.spojeni), 0)         # transakce se vrátila celá

    def test_prehled(self):
        data = vzorek_mesicni()
        data["tsList"][1]["tsData"]["data"]["values"][0][1] = None   # leden u řady TM bez hodnoty
        load.zapis_zaznamy(self.spojeni, rozeber(data))
        self.assertEqual(db.prehled(self.spojeni), [
            ("0-203-1-294000", "QM", 12, 0, "2025-01-01T00:00:00Z", "2025-12-01T00:00:00Z"),
            ("0-203-1-294000", "TM", 12, 1, "2025-01-01T00:00:00Z", "2025-12-01T00:00:00Z"),
        ])


# ---------------------------------------------------------------------------
# 2. Předpovědi
# ---------------------------------------------------------------------------

class TestZapisPredpovedi(TestSDatabaziVPameti):

    def test_predpoved_dostane_pocatek(self):
        # vzorek recent má 3 hodnoty H, 2 hodnoty H_F a 1 hodnotu Q
        vysledek = load.zapis_zaznamy(self.spojeni, rozeber(vzorek_recent()))
        self.assertEqual(vysledek, (4, 2))
        self.assertEqual(self.predpovedi(), [                     # obě hodnoty mají počátek = první čas řady
            ("0-203-1-294000", "H_F", "2026-09-29T11:00:00Z", "2026-09-29T11:00:00Z", 145.0),
            ("0-203-1-294000", "H_F", "2026-09-29T11:00:00Z", "2026-10-02T04:00:00Z", 144.0),
        ])

    def test_mereni_a_predpovedi_jdou_do_svych_tabulek(self):
        load.zapis_zaznamy(self.spojeni, rozeber(vzorek_recent()))
        self.assertEqual(self.mereni("tscon_id LIKE '%!_F' ESCAPE '!'"), [])          # v měření žádná předpověď
        self.assertEqual(self.predpovedi("tscon_id NOT LIKE '%!_F' ESCAPE '!'"), [])   # v předpovědích žádné měření

    def test_dva_behy_se_neprepisou(self):
        # dva soubory = dvě volání. Běh z 29. 9. od 11:00 a běh z 29. 9. od 13:00 se překrývají ve 13:00 a 14:00.
        load.zapis_zaznamy(self.spojeni, beh_predpovedi("2026-09-29", 11, hodnota=145))
        load.zapis_zaznamy(self.spojeni, beh_predpovedi("2026-09-29", 13, hodnota=150))
        self.assertEqual(db.pocet_radku(self.spojeni, "forecast"), 8)                # 4 + 4, nic se nepřepsalo
        pro_13 = self.predpovedi("ts = '2026-09-29T13:00:00Z'")
        self.assertEqual([(r[2], r[4]) for r in pro_13], [                           # pro 13:00 dvě různé předpovědi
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
        load.zapis_zaznamy(self.spojeni, beh_predpovedi("2026-09-29", 11, hodnota=146))   # stejný počátek
        self.assertEqual([r[4] for r in self.predpovedi()], [146.0] * 4)

    def test_pocatek_je_nejmensi_cas_i_kdyz_zaznamy_nejsou_serazene(self):
        beh = beh_predpovedi("2026-09-29", 11, hodnota=145)
        load.zapis_zaznamy(self.spojeni, list(reversed(beh)))     # od nejpozdějšího k nejranějšímu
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
        self.assertEqual(zaznamy, puvodni)                        # žádný záznam nedostal klíč origin_ts

    def test_chybejici_hodnota_predpovedi_je_null(self):
        load.zapis_zaznamy(self.spojeni, [zaznam(tscon_id="H_F", value=None)])
        self.assertEqual(len(self.predpovedi("value IS NULL")), 1)

    def test_chyba_v_predpovedi_vrati_zpet_i_mereni(self):
        vadna = zaznam(tscon_id="H_F")
        del vadna["value"]                  # předpověď bez hodnoty: příkaz SQL nedostane :value a skončí chybou
        with self.assertRaises(sqlite3.Error):
            load.zapis_zaznamy(self.spojeni, [zaznam(tscon_id="H"), vadna])
        self.assertEqual(db.pocet_radku(self.spojeni, "observation"), 0)   # měření z téhož souboru se také vrátilo
        self.assertEqual(db.pocet_radku(self.spojeni, "forecast"), 0)

    def test_prehled_predpovedi(self):
        load.zapis_zaznamy(self.spojeni, beh_predpovedi("2026-09-29", 11, hodnota=145))
        load.zapis_zaznamy(self.spojeni, beh_predpovedi("2026-09-30", 11, hodnota=146))
        self.assertEqual(db.prehled_predpovedi(self.spojeni), [
            ("X", "H_F", 2, 8, "2026-09-29T11:00:00Z", "2026-09-30T11:00:00Z"),   # 2 běhy, 8 hodnot
        ])

    def test_predpoved_jde_porovnat_se_skutecnosti(self):
        # K tomuhle tabulka forecast slouží: jedním dotazem spojit předpověď
        # s tím, co se pak opravdu naměřilo, a zjistit, na kolik hodin dopředu byla.
        load.zapis_zaznamy(self.spojeni, [zaznam(ts="2026-09-29T14:00:00Z", value=150, tscon_id="H")])
        load.zapis_zaznamy(self.spojeni, beh_predpovedi("2026-09-29", 11, hodnota=145))   # předpověď z 11:00
        load.zapis_zaznamy(self.spojeni, beh_predpovedi("2026-09-29", 13, hodnota=149))   # předpověď z 13:00
        radky = self.spojeni.execute("""
            SELECT ROUND((julianday(f.ts) - julianday(f.origin_ts)) * 24),   -- na kolik hodin dopředu
                   f.value - o.value                                         -- chyba předpovědi
            FROM forecast AS f
            JOIN observation AS o
              ON o.station_id = f.station_id AND o.ts = f.ts AND o.tscon_id = 'H'
            WHERE f.tscon_id = 'H_F'
            ORDER BY f.origin_ts
        """).fetchall()
        self.assertEqual(radky, [(3.0, -5.0), (1.0, -1.0)])       # tři hodiny předem chyba -5 cm, hodinu předem -1 cm


# ---------------------------------------------------------------------------
# 3. Kontroly dat proti databázi: stanice, ukazatel, jednotka
# ---------------------------------------------------------------------------

class TestKontrolyDat(TestSDatabaziVPameti):

    def overit_odmitnuti(self, zaznamy, cast_hlasky):
        """zapis_zaznamy musí skončit NesouladSDatabazi s danou hláškou a nic nezapsat."""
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
        # kdyby ČHMÚ přešlo na milimetry, hodnoty by byly desetkrát větší a nic jiného by to nepoznalo
        self.overit_odmitnuti([zaznam(unit="MM")], "řada H má jednotku MM, číselník uvádí CM")

    def test_vsechny_problemy_najednou(self):
        with self.assertRaises(load.NesouladSDatabazi) as zachycena:
            load.zapis_zaznamy(self.spojeni, [zaznam(station_id="Z"), zaznam(tscon_id="Q", unit="CM")])
        hlaska = str(zachycena.exception)
        self.assertIn("stanice Z není v tabulce stanic", hlaska)
        self.assertIn("řada Q má jednotku CM, číselník uvádí M3_S", hlaska)

    def test_cizi_klic_hlida_i_primy_zapis(self):
        # pojistka pod kontrolou v load.py: i přímý příkaz SQL databáze odmítne
        with self.assertRaises(sqlite3.IntegrityError):
            self.spojeni.execute("INSERT INTO observation VALUES ('Z', 'H', '2025-01-01T00:00:00Z', 1.0)")
        with self.assertRaises(sqlite3.IntegrityError):
            self.spojeni.execute("INSERT INTO forecast VALUES ('X', 'XX', '2025-01-01T00:00:00Z', "
                                 "'2025-01-01T00:00:00Z', 1.0)")
        with self.assertRaises(sqlite3.IntegrityError):
            self.spojeni.execute("INSERT INTO station_limit (station_id, quantity, source_created) "
                                 "VALUES ('Z', 'H', '2026-09-17T23:00:04Z')")


# ---------------------------------------------------------------------------
# 4. Číselník ukazatelů
# ---------------------------------------------------------------------------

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
        self.assertEqual(db.pocet_radku(self.spojeni, "indicator"), 11)    # 5 + 6, kódy se neopakují

    def test_opakovany_zapis_nic_nezdvoji(self):
        obsah = rozeber_metadata(vzorek_ciselnik())
        load.zapis_ciselniku(self.spojeni, obsah)
        load.zapis_ciselniku(self.spojeni, obsah)
        self.assertEqual(db.pocet_radku(self.spojeni, "indicator"), 5)

    def test_starsi_ciselnik_neprepise_novejsi(self):
        load.zapis_ciselniku(self.spojeni, rozeber_metadata(vzorek_ciselnik()))      # z 9. 10. 2026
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


# ---------------------------------------------------------------------------
# 5. Katalog stanic, limity, metadata stanic a vymezení povodí
# ---------------------------------------------------------------------------

class TestStaniceALimity(TestSDatabaziVPameti):

    def test_stanice_z_katalogu(self):
        self.assertEqual(db.pocet_radku(self.spojeni, "station"), 7)          # 5 skutečných + X a Y
        self.assertEqual(self.stanice("0-203-1-294000"), (
            "0-203-1-294000", "294000", "Bohumín", "Odra", 49.9211635, 18.3281217, "H", 1,
            None, None, None, "2026-09-17T23:00:04Z"))                       # plocha, HLGP4 a povodí zatím nejsou

    def test_limity_z_katalogu(self):
        self.assertEqual(db.pocet_radku(self.spojeni, "station_limit"), 14)   # dva řádky na stanici
        self.assertEqual(self.limit("0-203-1-294000", "H"), (144.0, 400.0, 500.0, 600.0, 686.0, "2026-09-17T23:00:04Z"))
        self.assertEqual(self.limit("0-203-1-277000", "Q"), (0.26, 30.0, 50.0, 70.0, 267.0, "2026-09-17T23:00:04Z"))
        self.assertEqual(self.limit("0-203-1-317000", "H")[:5], (None,) * 5)  # Stráž nad Nisou limity nemá

    def test_limity_podle_kterych_se_vyhlasuje_spa(self):
        # Ukázka dotazu pro mapu: u každé stanice limity té veličiny, podle které se vyhlašují SPA (C10)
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
        self.assertEqual(load.zapis_katalogu(self.spojeni, obsah), 5)         # stejné datum: přepíše se
        self.assertEqual(db.pocet_radku(self.spojeni, "station"), 7)
        self.assertEqual(db.pocet_radku(self.spojeni, "station_limit"), 14)

    def test_katalog_se_stejnym_datem_prepise(self):
        # tentýž den znovu stažený katalog (ČHMÚ ho mohl opravit) přepíše jméno i limity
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
        self.assertEqual(load.zapis_katalogu(self.spojeni, stary), 1)           # zapsala se jen nová stanice W
        self.assertEqual(self.stanice("X", "name, source_created"), ("Umělá stanice", "2026-09-17T23:00:04Z"))
        self.assertIsNone(self.limit("X", "H")[0])                              # limit sucha zůstal z novějšího
        self.assertEqual(self.stanice("W", "name"), ("Umělá stanice",))

    def test_novejsi_katalog_prepise_i_prazdnym_limitem(self):
        load.zapis_katalogu(self.spojeni, katalog(umely_radek_katalogu("X", dryh=10), vytvoreno="2026-09-24T23:00:04Z"))
        self.assertEqual(self.limit("X", "H")[0], 10.0)
        load.zapis_katalogu(self.spojeni, katalog(umely_radek_katalogu("X"), vytvoreno="2026-10-01T23:00:04Z"))
        self.assertIsNone(self.limit("X", "H")[0])                              # limit v katalogu zmizel

    def test_stanice_mimo_novy_katalog_nezmizi(self):
        # stanice mohla přestat měřit, ale její data k ní patří dál
        load.zapis_katalogu(self.spojeni, katalog(umely_radek_katalogu("Y"), vytvoreno="2026-10-01T23:00:04Z"))
        self.assertEqual(db.pocet_radku(self.spojeni, "station"), 7)

    def test_metadata_stanic_doplni_jen_znamou_stanici(self):
        vysledek = load.zapis_metadat_stanic(self.spojeni, rozeber_metadata(vzorek_metadata_stanic()))
        self.assertEqual(vysledek, (1, 1))                                      # VD Hracholusky ano, Slapany ne
        self.assertEqual(self.stanice("0-203-1-176100", "area_km2, hlgp4"), (1608.25, "1-10-01-1740"))
        self.assertIsNone(self.stanice("0-203-1-206200"))                        # Slapany se nezaložily
        # jméno, souřadnice a limity zůstaly z denního katalogu, ne z historických metadat (C18)
        self.assertEqual(self.stanice("0-203-1-176100", "lat, source_created"), (49.7890843, "2026-09-17T23:00:04Z"))
        self.assertEqual(self.limit("0-203-1-176100", "H")[0], 56.0)

    def test_vymezeni_povodi(self):
        vysledek = load.zapis_vymezeni(self.spojeni, [{"station_id": "X", "chp_2": "2-01"},
                                                      {"station_id": "0-203-1-294000", "chp_2": "2-03"}])
        self.assertEqual(vysledek, {"2-01": 1, "2-03": 1})
        self.assertEqual(self.stanice("0-203-1-294000", "chp_2"), ("2-03",))
        self.assertIsNone(self.stanice("Y", "chp_2")[0])                         # stanice mimo vymezení

    def test_nove_vymezeni_smaze_stare(self):
        load.zapis_vymezeni(self.spojeni, [{"station_id": "X", "chp_2": "2-01"}, {"station_id": "Y", "chp_2": "2-02"}])
        load.zapis_vymezeni(self.spojeni, [{"station_id": "X", "chp_2": "2-01"}])
        self.assertIsNone(self.stanice("Y", "chp_2")[0])                         # Y už do vymezení nepatří

    def test_vymezeni_s_neznamou_stanici_nezapise_nic(self):
        load.zapis_vymezeni(self.spojeni, [{"station_id": "X", "chp_2": "2-01"}])
        with self.assertRaises(load.NesouladSDatabazi) as zachycena:
            load.zapis_vymezeni(self.spojeni, [{"station_id": "Y", "chp_2": "2-02"},
                                               {"station_id": "0-203-1-247100", "chp_2": "2-01"}])
        self.assertIn("stanic, které nejsou v tabulce stanic: 1 (první: 0-203-1-247100)", str(zachycena.exception))
        self.assertEqual(self.stanice("X", "chp_2"), ("2-01",))                  # staré vymezení zůstalo celé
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


# ---------------------------------------------------------------------------
# 6. Stavba databáze a její verze
# ---------------------------------------------------------------------------

class TestStavbaDatabaze(unittest.TestCase):

    def setUp(self):
        # ignore_cleanup_errors: na Windows může soubor chvíli držet antivirus
        slozka = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(slozka.cleanup)                           # po testu dočasnou složku smazat
        self.slozka = slozka.name
        self.databaze = os.path.join(self.slozka, "nova", "hydro.sqlite")   # složka "nova" zatím neexistuje

    def stara_databaze(self, prikazy, verze):
        """Vyrobí soubor databáze se zadanými příkazy SQL a číslem stavby."""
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
        self.assertEqual(db.pocty(spojeni), {"indicator": 0, "station": 0, "station_limit": 0,
                                             "observation": 0, "forecast": 0})

    def test_databaze_vznikne_i_se_slozkou(self):
        db.pripoj(self.databaze).close()
        self.assertTrue(os.path.isfile(self.databaze))

    def test_rezim_wal(self):
        # Čtení a zápis se navzájem neblokují (režim WAL), databáze si režim pamatuje.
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
        ctenar.execute("SELECT * FROM indicator").fetchone()      # rozečtený výsledek drží čtení otevřené
        spojeni = db.pripoj(self.databaze)                        # otevření nic nezapisuje, nečeká
        self.addCleanup(spojeni.close)
        load.zapis_ciselniku(spojeni, rozeber_metadata(vzorek_ciselnik_historical()))   # zápis také projde
        self.assertEqual(db.pocty(spojeni)["indicator"], 11)

    def test_otevreni_databazi_nezmeni(self):
        # Otevření existující databáze do ní nic nezapisuje (třeba přehled python -m backend.db).
        db.pripoj(self.databaze).close()
        with open(self.databaze, "rb") as soubor:
            pred = soubor.read()
        db.pripoj(self.databaze).close()
        with open(self.databaze, "rb") as soubor:
            self.assertEqual(soubor.read(), pred)

    def test_nova_databaze_si_pamatuje_cislo_stavby(self):
        db.pripoj(self.databaze).close()
        spojeni = sqlite3.connect(self.databaze)                  # otevřít napřímo, bez db.pripoj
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
        spojeni = db.pripoj(self.databaze)                        # pripoj() podruhé data nesmaže
        self.addCleanup(spojeni.close)
        self.assertEqual(db.pocet_radku(spojeni, "observation"), 4)
        self.assertEqual(db.pocet_radku(spojeni, "forecast"), 2)
        self.assertEqual(db.pocet_radku(spojeni, "station"), 7)

    def test_databaze_z_prvni_verze_se_odmitne(self):
        # tabulka, jak vypadala v první verzi programu (číslo stavby se tehdy nezapisovalo: 0)
        self.stara_databaze(["CREATE TABLE observation (station_id TEXT, tscon_id TEXT, issued_at TEXT, ts TEXT, value REAL)",
                             "INSERT INTO observation VALUES ('X', 'H', '', '2025-01-01T00:00:00Z', 1.5)"], verze=0)
        with self.assertRaises(db.StaraDatabaze) as zachycena:
            db.pripoj(self.databaze)
        self.assertIn("má stavbu verze 0, program čeká verzi 2", str(zachycena.exception))
        self.assertIn("Smaž ten soubor", str(zachycena.exception))

        kontrola = sqlite3.connect(self.databaze)                 # na starý soubor se nesáhlo
        self.addCleanup(kontrola.close)
        self.assertEqual(kontrola.execute("SELECT COUNT(*) FROM observation").fetchone()[0], 1)
        self.assertEqual(kontrola.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE name = 'station'").fetchone()[0], 0)

    def test_databaze_z_druhe_verze_se_odmitne(self):
        # verze 1: jen observation a forecast, bez stanic a ukazatelů
        self.stara_databaze(["CREATE TABLE observation (station_id TEXT, tscon_id TEXT, ts TEXT, value REAL)",
                             "CREATE TABLE forecast (station_id TEXT, tscon_id TEXT, origin_ts TEXT, ts TEXT, value REAL)"],
                            verze=1)
        with self.assertRaises(db.StaraDatabaze) as zachycena:
            db.pripoj(self.databaze)
        self.assertIn("má stavbu verze 1, program čeká verzi 2", str(zachycena.exception))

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


# ---------------------------------------------------------------------------
# 7. Spuštění z příkazové řádky
# ---------------------------------------------------------------------------

class TestPrikazovaRadka(unittest.TestCase):

    def setUp(self):
        slozka = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)   # viz TestStavbaDatabaze
        self.addCleanup(slozka.cleanup)
        self.slozka = slozka.name
        self.databaze = os.path.join(self.slozka, "hydro.sqlite")

    def uloz_json(self, nazev, data) -> str:
        """Uloží data jako JSON do dočasné složky a vrátí cestu k souboru. Složky po cestě založí."""
        cesta = os.path.join(self.slozka, nazev)
        os.makedirs(os.path.dirname(cesta), exist_ok=True)
        with open(cesta, "w", encoding="utf-8") as soubor:
            json.dump(data, soubor, ensure_ascii=False)
        return cesta

    def uloz_metadata(self) -> list[str]:
        """Uloží oba číselníky a katalog stanic. Vrátí jejich cesty."""
        return [self.uloz_json(os.path.join("metadata", "meta2-20261009.json"), vzorek_ciselnik()),
                self.uloz_json(os.path.join("metadata", "historical", "meta2.json"), vzorek_ciselnik_historical()),
                self.uloz_json(os.path.join("metadata", "meta1-20260917.json"), vzorek_katalog())]

    def spust(self, argumenty):
        """Spustí load.main() nad dočasnou databází a vrátí (návratový kód, vypsaný text)."""
        vystup = io.StringIO()
        with redirect_stdout(vystup):
            kod = load.main(argumenty, cesta_databaze=self.databaze)
        return kod, vystup.getvalue()

    def pocty_v_souboru(self):
        """Vrátí počty řádků všech tabulek v dočasné databázi."""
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
        kod, text = self.spust(soubory)                           # druhý běh se stejnými soubory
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
        # data a vymezení jsou zadané první, katalog a číselníky až za nimi
        kod, text = self.spust([data, vymezeni, historicka] + list(reversed(self.uloz_metadata())))
        self.assertEqual(kod, 1)                                  # vymezení obsahuje stanici, která v katalogu není
        poradi = [text.index(kus) for kus in ("číselník ukazatelů z", "katalog stanic z", "metadata stanic z",
                                               "vymezení se nezapsalo", "zapsáno měření: 4")]
        self.assertEqual(poradi, sorted(poradi))                  # hlášení jdou v pořadí zápisu
        self.assertIn("doplněno stanic: 1, přeskočeno (nejsou v tabulce stanic): 1", text)
        self.assertIn("(první: 0-203-1-247100)", text)            # Budišov v katalogu vzorku chybí

    def test_slozka_i_vzor_s_hvezdickou(self):
        self.uloz_metadata()
        self.uloz_json(os.path.join("raw", "20260929_0-203-1-294000.json"), vzorek_recent())
        self.uloz_json(os.path.join("raw", "H_0-203-1-294000_MQ_2025.json"), vzorek_mesicni())
        with open(os.path.join(self.slozka, "metadata", "poznamky.txt"), "w", encoding="utf-8") as soubor:
            soubor.write("tenhle soubor program ve složce přeskočí, není to .json ani .csv")
        kod, text = self.spust([os.path.join(self.slozka, "metadata"), os.path.join(self.slozka, "raw", "2026*.json")])
        self.assertEqual(kod, 0)
        self.assertEqual(text.count("zapsáno měření"), 1)          # vzoru 2026*.json odpovídá jen soubor recent
        self.assertNotIn("poznamky.txt", text)
        self.assertEqual(self.pocty_v_souboru()["indicator"], 11)  # složka metadata i s podsložkou historical
        # soubory ve složce jsou seřazené podle cesty: .../historical/meta2.json je před .../meta2-20261009.json
        self.assertLess(text.index("číselník ukazatelů z 2025-02-13"), text.index("číselník ukazatelů z 2026-10-09"))

    def test_soubor_zadany_dvakrat_se_zapise_jednou(self):
        data = self.uloz_json(os.path.join("raw", "recent.json"), vzorek_recent())
        jinak = os.path.join(self.slozka, ".", "raw", "recent.json")      # tentýž soubor, jinak zapsaný
        kod, text = self.spust(self.uloz_metadata() + [data, jinak, os.path.join(self.slozka, "raw")])
        self.assertEqual(kod, 0)
        self.assertEqual(text.count("zapsáno měření"), 1)          # jmenovitě, jinak zapsaný a ve složce

    def test_vzor_bez_shody(self):
        kod, text = self.spust(self.uloz_metadata() + [os.path.join(self.slozka, "nic*.json")])
        self.assertEqual(kod, 1)
        self.assertIn("nic*.json", text)
        self.assertIn("soubor nejde otevřít", text)

    def test_vzor_ktery_odpovida_slozce(self):
        self.uloz_metadata()
        kod, text = self.spust([os.path.join(self.slozka, "meta*")])  # odpovídá složce metadata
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
        self.assertIn("není žádný soubor .json ani .csv", text)

    def test_stara_databaze_se_ohlasi_srozumitelne(self):
        stara = sqlite3.connect(self.databaze)
        stara.execute("CREATE TABLE observation (station_id TEXT)")
        stara.commit()
        stara.close()
        kod, text = self.spust([self.uloz_json("mesicni.json", vzorek_mesicni())])
        self.assertEqual(kod, 1)
        self.assertIn("Smaž ten soubor", text)

    def test_prehled_prazdne_databaze(self):
        vystup = io.StringIO()
        with redirect_stdout(vystup):
            kod = db.main(self.databaze)
        self.assertEqual(kod, 0)
        self.assertIn("stanice (tabulka station), stanic: 0 (načti katalog stanic)", vystup.getvalue())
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