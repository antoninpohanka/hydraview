"""
test_load.py -- automatické testy databáze (backend/db.py) a zápisu
do ní (backend/pipeline/load.py).

Spuštění ze složky projektu, spolu s ostatními testy:
    python -m unittest -v

Testy nesahají na skutečnou databázi data/hydro.sqlite. Používají
databázi v paměti (":memory:") nebo dočasný soubor, který se po testu
sám smaže.
"""

import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout

from backend import db
from backend.pipeline import load
from backend.pipeline.parse import rozeber
from tests.test_parse import vzorek_mesicni, vzorek_recent   # stejné vzorky dat jako u parseru


def zaznam(ts="2025-01-01T00:00:00Z", value=1.5, tscon_id="H"):
    """Jeden záznam ve tvaru, jaký vrací parser. Bez argumentů dá vždy stejný."""
    return {"station_id": "X", "tscon_id": tscon_id, "unit": "CM", "ts": ts, "value": value}


# ---------------------------------------------------------------------------
# 1. Zápis záznamů do databáze v paměti
# ---------------------------------------------------------------------------

class TestZapis(unittest.TestCase):

    def setUp(self):
        # před každým testem nová prázdná databáze v paměti
        self.spojeni = db.pripoj(":memory:")
        self.addCleanup(self.spojeni.close)       # po testu spojení zavřít

    def radky(self, podminka="1 = 1"):
        """Pomocná metoda: vrátí řádky tabulky jako seznam n-tic, seřazené podle klíče."""
        return self.spojeni.execute(
            f"SELECT station_id, tscon_id, issued_at, ts, value FROM observation WHERE {podminka} "
            "ORDER BY station_id, tscon_id, issued_at, ts").fetchall()

    def test_nova_databaze_je_prazdna(self):
        self.assertEqual(db.pocet_radku(self.spojeni), 0)

    def test_zapis_mesicniho_souboru(self):
        vysledek = load.zapis_zaznamy(self.spojeni, rozeber(vzorek_mesicni()))
        self.assertEqual(vysledek, (24, 0))                       # 24 měření, žádná předpověď
        self.assertEqual(db.pocet_radku(self.spojeni), 24)
        self.assertEqual(self.radky()[0],
                         ("0-203-1-294000", "QM", "", "2025-01-01T00:00:00Z", 37.7581))

    def test_opakovany_zapis_nic_nezdvoji(self):
        zaznamy = rozeber(vzorek_mesicni())
        load.zapis_zaznamy(self.spojeni, zaznamy)
        load.zapis_zaznamy(self.spojeni, zaznamy)                 # tentýž soubor podruhé
        self.assertEqual(db.pocet_radku(self.spojeni), 24)        # pořád 24, ne 48

    def test_opravena_hodnota_se_prepise(self):
        load.zapis_zaznamy(self.spojeni, [zaznam(value=1.5)])
        load.zapis_zaznamy(self.spojeni, [zaznam(value=2.5)])     # stejný klíč, jiná hodnota
        self.assertEqual(self.radky(), [("X", "H", "", "2025-01-01T00:00:00Z", 2.5)])

    def test_chybejici_hodnota_je_null(self):
        load.zapis_zaznamy(self.spojeni, [zaznam(value=None)])
        self.assertEqual(len(self.radky("value IS NULL")), 1)     # NULL, ne nula
        self.assertEqual(len(self.radky("value = 0")), 0)

    def test_hodnota_se_muze_zmenit_na_chybejici(self):
        load.zapis_zaznamy(self.spojeni, [zaznam(value=1.5)])
        load.zapis_zaznamy(self.spojeni, [zaznam(value=None)])
        self.assertIsNone(self.radky()[0][4])

    def test_cele_cislo_se_ulozi_jako_desetinne(self):
        load.zapis_zaznamy(self.spojeni, [zaznam(value=147)])
        typ = self.spojeni.execute("SELECT typeof(value) FROM observation").fetchone()[0]
        self.assertEqual(typ, "real")                             # sloupec je REAL, 147 se uloží jako 147.0

    def test_zaporna_hodnota(self):
        load.zapis_zaznamy(self.spojeni, [zaznam(value=-3)])
        self.assertEqual(self.radky()[0][4], -3.0)

    def test_predpovedi_se_preskakuji(self):
        # vzorek recent má 3 hodnoty H, 2 hodnoty H_F a 1 hodnotu Q
        vysledek = load.zapis_zaznamy(self.spojeni, rozeber(vzorek_recent()))
        self.assertEqual(vysledek, (4, 2))                        # 4 měření zapsána, 2 předpovědi přeskočeny
        self.assertEqual(self.radky("tscon_id LIKE '%!_F' ESCAPE '!'"), [])

    def test_prazdny_seznam(self):
        self.assertEqual(load.zapis_zaznamy(self.spojeni, []), (0, 0))
        self.assertEqual(db.pocet_radku(self.spojeni), 0)

    def test_stejny_cas_u_dvou_ukazatelu_jsou_dva_radky(self):
        load.zapis_zaznamy(self.spojeni, [zaznam(tscon_id="H"), zaznam(tscon_id="Q")])
        self.assertEqual(db.pocet_radku(self.spojeni), 2)

    def test_chyba_uprostred_nezapise_nic(self):
        vadny = zaznam(ts="2025-01-01T00:20:00Z")
        del vadny["ts"]                                           # záznam bez času: databáze ho odmítne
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
# 2. Databáze v souboru a spuštění z příkazové řádky
# ---------------------------------------------------------------------------

class TestSouborAPrikazovaRadka(unittest.TestCase):

    def setUp(self):
        slozka = tempfile.TemporaryDirectory()
        self.addCleanup(slozka.cleanup)                           # po testu dočasnou složku smazat
        self.slozka = slozka.name
        self.databaze = os.path.join(self.slozka, "nova", "hydro.sqlite")   # složka "nova" zatím neexistuje

    def uloz_json(self, nazev, data) -> str:
        """Uloží data jako JSON do dočasné složky a vrátí cestu k souboru."""
        cesta = os.path.join(self.slozka, nazev)
        with open(cesta, "w", encoding="utf-8") as soubor:
            json.dump(data, soubor)
        return cesta

    def spust(self, argumenty):
        """Spustí load.main() nad dočasnou databází a vrátí (návratový kód, vypsaný text)."""
        vystup = io.StringIO()
        with redirect_stdout(vystup):
            kod = load.main(argumenty, cesta_databaze=self.databaze)
        return kod, vystup.getvalue()

    def pocet_v_souboru(self):
        spojeni = db.pripoj(self.databaze)
        try:
            return db.pocet_radku(spojeni)
        finally:
            spojeni.close()

    def test_databaze_vznikne_i_se_slozkou(self):
        spojeni = db.pripoj(self.databaze)
        spojeni.close()
        self.assertTrue(os.path.isfile(self.databaze))

    def test_data_preziji_zavreni_a_nove_otevreni(self):
        spojeni = db.pripoj(self.databaze)
        load.zapis_zaznamy(spojeni, rozeber(vzorek_mesicni()))
        spojeni.close()
        self.assertEqual(self.pocet_v_souboru(), 24)              # pripoj() podruhé data nesmaže

    def test_bez_argumentu(self):
        kod, text = self.spust([])
        self.assertEqual(kod, 2)
        self.assertIn("Použití", text)

    def test_dva_behy_po_sobe(self):
        soubor = self.uloz_json("mesicni.json", vzorek_mesicni())
        kod, text = self.spust([soubor])
        self.assertEqual(kod, 0)
        self.assertIn("zapsáno měření: 24, přeskočeno předpovědí: 0", text)
        self.assertIn("řádků před zápisem: 0, po zápisu: 24", text)
        kod, text = self.spust([soubor])                          # druhý běh se stejným souborem
        self.assertEqual(kod, 0)
        self.assertIn("řádků před zápisem: 24, po zápisu: 24", text)

    def test_vadny_soubor_nezastavi_ostatni(self):
        dobry = self.uloz_json("dobry.json", vzorek_recent())
        spatny = os.path.join(self.slozka, "spatny.json")
        with open(spatny, "w", encoding="utf-8") as soubor:
            soubor.write("{nesmysl")
        kod, text = self.spust([spatny, os.path.join(self.slozka, "neni.json"), dobry])
        self.assertEqual(kod, 1)
        self.assertIn("není platný JSON", text)
        self.assertIn("soubor nejde otevřít", text)
        self.assertIn("zapsáno měření: 4, přeskočeno předpovědí: 2", text)
        self.assertEqual(self.pocet_v_souboru(), 4)

    def test_prehled_z_prikazove_radky(self):
        soubor = self.uloz_json("mesicni.json", vzorek_mesicni())
        self.spust([soubor])
        vystup = io.StringIO()
        with redirect_stdout(vystup):
            db.main(self.databaze)
        self.assertIn("řádků v tabulce observation: 24", vystup.getvalue())
        self.assertIn("0-203-1-294000 QM: hodnot: 12, chybějících: 0, "
                      "od 2025-01-01T00:00:00Z do 2025-12-01T00:00:00Z", vystup.getvalue())
