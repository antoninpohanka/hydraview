"""
test_parse.py -- automatické testy parseru (backend/pipeline/parse.py).

Spuštění ze složky projektu (v0.1closed_beta):
    python -m unittest -v

Testy nepotřebují internet ani stažené soubory. Vzorky dat jsou přímo
tady, jako zkrácené výňatky ze skutečných souborů ČHMÚ (stanice Bohumín).
Až budeš psát parser sám, testy ti řeknou, jestli se chová stejně.

Jak unittest funguje: každý test je metoda, jejíž jméno začíná "test_".
unittest je najde sám, spustí jednu po druhé a na konci vypíše, které
prošly (ok) a které ne (FAIL, ERROR). Uvnitř testu "assert…" metody
porovnávají, co parser vrátil, s tím, co vrátit měl.
"""

import copy                               # copy.deepcopy: úplná kopie vnořených dat
import io                                 # io.StringIO: "soubor" v paměti, do kterého jde psát text
import json
import os                                 # os.path.join: skládání cest k souborům
import tempfile                           # dočasná složka, která se po testu sama smaže
import unittest
from contextlib import redirect_stdout    # zachytí, co program vypíše přes print()

from backend.pipeline import parse
from backend.pipeline.parse import ChybaFormatu, precti_soubor, rozeber


# ---------------------------------------------------------------------------
# Vzorky dat: zkrácené výňatky ze skutečných souborů ČHMÚ
# Každý vzorek je funkce, aby každý test dostal vlastní čerstvou kopii
# a nemohl ji změnit ostatním.
# ---------------------------------------------------------------------------

def vzorek_recent():
    """recent/data/20260929_0-203-1-294000.json, z každé řady jen pár hodnot."""
    return {"objList": [{"objID": "0-203-1-294000", "tsList": [
        {"tsConID": "H", "unit": "CM", "tsData": [
            {"dt": "2026-09-29T00:00:00Z", "value": 147},
            {"dt": "2026-09-29T00:10:00Z", "value": 147},
            {"dt": "2026-09-29T04:20:00Z", "value": 146}]},
        {"tsConID": "H_F", "unit": "CM", "tsData": [
            {"dt": "2026-09-29T11:00:00Z", "value": 145},
            {"dt": "2026-10-02T04:00:00Z", "value": 144}]},
        {"tsConID": "Q", "unit": "M3_S", "tsData": [
            {"dt": "2026-09-29T00:00:00Z", "value": 9.46941}]},
    ]}]}


def vzorek_now():
    """now/data/0-203-1-294000.json z 1. 10. 2026, první dvě hodnoty."""
    return {"objList": [{"objID": "0-203-1-294000", "tsList": [
        {"tsConID": "H", "unit": "CM", "tsData": [
            {"dt": "2026-10-01T00:00:00Z", "value": 145},
            {"dt": "2026-10-01T00:10:00Z", "value": 145}]},
    ]}]}


def vzorek_mesicni():
    """historical/data/monthly/H_0-203-1-294000_MQ_2025.json, celý soubor."""
    def rada(kod, jednotka, hodnoty):
        # Pomocná funkce: z 12 hodnot složí řadu ve tvaru DataCollection.
        radky = [[f"2025-{mesic:02d}-01T00:00:00Z", h] for mesic, h in enumerate(hodnoty, start=1)]
        return {"tsConID": kod, "unit": jednotka, "tsData": {
            "type": "DataCollection", "data": {"header": "DT,VAL", "values": radky}}}

    return {"objID": "0-203-1-294000", "tsList": [
        rada("QM", "M3_S", [37.7581, 23.6679, 30.0484, 21.03, 18.24, 20.49,
                            24.9326, 13.8232, 18.697, 30.1226, 38.3933, 27.9032]),
        rada("TM", "0C", [2.871, 2.8286, 7.3484, 12.7, 14.6548, 20.1633,
                          20.6452, 20.4355, 17.5067, 10.9258, 6.8567, 4.5645]),
    ]}


def vzorek_denni():
    """historical/data/daily/H_0-203-1-294000_DQ_2025.json, z řad HD a PD první tři řádky."""
    return {"objID": "0-203-1-294000", "tsList": [
        {"tsConID": "HD", "unit": "CM", "tsData": {"type": "DataCollection", "data": {
            "header": "DT,VAL", "values": [
                ["2025-01-01T00:00:00Z", 181],
                ["2025-01-02T00:00:00Z", 180],
                ["2025-01-03T00:00:00Z", 180]]}}},
        {"tsConID": "PD", "unit": "G_M3", "tsData": {"type": "DataCollection", "data": {
            "header": "DT,VAL", "values": [
                ["2025-01-01T18:00:00Z", 4.2],      # plaveniny mají u části dní čas 18:00
                ["2025-01-02T00:00:00Z", 5],
                ["2025-01-03T00:00:00Z", 5.6]]}}},
    ]}


def jedna_rada_historical(header, values):
    """Soubor historical s jednou řadou QM a zadanou hlavičkou a řádky."""
    return {"objID": "X", "tsList": [{"tsConID": "QM", "unit": "M3_S", "tsData": {
        "type": "DataCollection", "data": {"header": header, "values": values}}}]}


def jedna_rada_recent(body):
    """Soubor recent s jednou řadou H a zadanými body."""
    return {"objList": [{"objID": "X", "tsList": [{"tsConID": "H", "unit": "CM", "tsData": body}]}]}


# ---------------------------------------------------------------------------
# 1. Správné soubory: oba tvary dají stejné záznamy
# ---------------------------------------------------------------------------

class TestTvary(unittest.TestCase):

    def test_recent(self):
        zaznamy = rozeber(vzorek_recent())
        self.assertEqual(len(zaznamy), 6)
        self.assertEqual(zaznamy[0], {"station_id": "0-203-1-294000", "tscon_id": "H", "unit": "CM",
                                      "ts": "2026-09-29T00:00:00Z", "value": 147})
        # pořadí záznamů je stejné jako v souboru
        self.assertEqual([z["tscon_id"] for z in zaznamy], ["H", "H", "H", "H_F", "H_F", "Q"])

    def test_now_ma_stejny_tvar_jako_recent(self):
        zaznamy = rozeber(vzorek_now())
        self.assertEqual(len(zaznamy), 2)
        self.assertEqual(zaznamy[1]["ts"], "2026-10-01T00:10:00Z")

    def test_historical_mesicni(self):
        zaznamy = rozeber(vzorek_mesicni())
        self.assertEqual(len(zaznamy), 24)                      # 2 řady × 12 měsíců
        self.assertEqual(zaznamy[0], {"station_id": "0-203-1-294000", "tscon_id": "QM", "unit": "M3_S",
                                      "ts": "2025-01-01T00:00:00Z", "value": 37.7581})
        self.assertEqual(zaznamy[-1]["tscon_id"], "TM")
        self.assertEqual(zaznamy[-1]["value"], 4.5645)

    def test_historical_denni_cas_zustava_beze_zmeny(self):
        zaznamy = rozeber(vzorek_denni())
        self.assertEqual(len(zaznamy), 6)
        prvni_pd = [z for z in zaznamy if z["tscon_id"] == "PD"][0]
        self.assertEqual(prvni_pd["ts"], "2025-01-01T18:00:00Z")   # 18:00 se nepřepisuje na půlnoc

    def test_oba_tvary_daji_stejne_zaznamy(self):
        recent = jedna_rada_recent([{"dt": "2025-01-01T00:00:00Z", "value": 1.5}])
        historical = {"objID": "X", "tsList": [{"tsConID": "H", "unit": "CM", "tsData": {
            "type": "DataCollection", "data": {"header": "DT,VAL", "values": [["2025-01-01T00:00:00Z", 1.5]]}}}]}
        self.assertEqual(rozeber(recent), rozeber(historical))

    def test_hlavicka_v_jinem_poradi_a_s_mezerami(self):
        zaznamy = rozeber(jedna_rada_historical(" VAL , DT ", [[37.7581, "2025-01-01T00:00:00Z"]]))
        self.assertEqual(zaznamy[0]["ts"], "2025-01-01T00:00:00Z")
        self.assertEqual(zaznamy[0]["value"], 37.7581)

    def test_chybejici_hodnota_je_none_bez_upozorneni(self):
        with self.assertNoLogs(parse.log, level="WARNING"):
            zaznamy = rozeber(jedna_rada_recent([{"dt": "2025-01-01T00:00:00Z", "value": None}]))
        self.assertIsNone(zaznamy[0]["value"])

    def test_zaporny_vodni_stav_projde(self):
        # vodní stav se měří od nuly vodočtu, může být záporný (nález C15)
        zaznamy = rozeber(jedna_rada_recent([{"dt": "2025-01-01T00:00:00Z", "value": -3}]))
        self.assertEqual(zaznamy[0]["value"], -3)

    def test_velke_cele_cislo_projde(self):
        zaznamy = rozeber(jedna_rada_recent([{"dt": "2025-01-01T00:00:00Z", "value": 10 ** 30}]))
        self.assertEqual(zaznamy[0]["value"], 10 ** 30)

    def test_vstupni_data_se_nezmeni(self):
        data = vzorek_recent()
        puvodni = copy.deepcopy(data)
        rozeber(data)
        self.assertEqual(data, puvodni)

    def test_vice_stanic_v_objlist(self):
        data = vzorek_recent()
        data["objList"].append(vzorek_now()["objList"][0])     # druhá stanice ve stejném souboru
        self.assertEqual(len(rozeber(data)), 8)


# ---------------------------------------------------------------------------
# 2. Chyby ve stavbě souboru: parser musí skončit ChybaFormatu s přesným místem
# ---------------------------------------------------------------------------

class TestChybyStavby(unittest.TestCase):

    def overit_chybu(self, data, cast_hlasky):
        """Pomocná metoda: rozeber(data) musí skončit ChybaFormatu, v hlášce musí být cast_hlasky."""
        with self.assertRaises(ChybaFormatu) as zachycena:
            rozeber(data, zdroj="test.json")
        self.assertIn(cast_hlasky, str(zachycena.exception))

    def test_soubor_neni_objekt(self):
        self.overit_chybu([1, 2, 3], "má být objekt JSON")

    def test_neznamy_obal(self):
        self.overit_chybu({"data": {}}, "neznámý tvar souboru")

    def test_objlist_neni_seznam(self):
        self.overit_chybu({"objList": {"objID": "X"}}, "klíč 'objList' má nečekaný typ dict")

    def test_stanice_bez_objid(self):
        self.overit_chybu({"objList": [{"tsList": []}]}, "test.json, stanice č. 1: chybí klíč 'objID'")

    def test_stanice_neni_objekt(self):
        self.overit_chybu({"objList": ["0-203-1-294000"]}, "stanice č. 1: čekal jsem objekt")

    def test_chybi_tslist(self):
        self.overit_chybu({"objID": "X"}, "stanice X: chybí klíč 'tsList'")

    def test_chybi_tsconid(self):
        self.overit_chybu({"objID": "X", "tsList": [{"unit": "CM", "tsData": []}]}, "chybí klíč 'tsConID'")

    def test_chybi_unit(self):
        self.overit_chybu({"objID": "X", "tsList": [{"tsConID": "H", "tsData": []}]},
                          "stanice X, řada H: chybí klíč 'unit'")

    def test_tsdata_neznameho_tvaru(self):
        self.overit_chybu(jedna_rada_recent("nesmysl"), "tsData má neznámý tvar")

    def test_tsdata_neznameho_typu(self):
        self.overit_chybu(jedna_rada_recent({"type": "Neco", "data": {}}), "tsData má neznámý typ Neco")

    def test_datacollection_bez_data(self):
        self.overit_chybu(jedna_rada_recent({"type": "DataCollection"}), "chybí klíč 'data'")

    def test_hlavicka_bez_val(self):
        self.overit_chybu(jedna_rada_historical("DT,HODNOTA", [["2025-01-01T00:00:00Z", 1]]),
                          "chybí sloupec VAL")

    def test_opakovany_nazev_v_hlavicce(self):
        self.overit_chybu(jedna_rada_historical("DT,VAL,VAL", [["2025-01-01T00:00:00Z", 1, 2]]),
                          "opakované názvy sloupců")

    def test_kratky_radek(self):
        self.overit_chybu(jedna_rada_historical("DT,VAL", [["2025-01-01T00:00:00Z"]]),
                          "řádek č. 1: nesedí na hlavičku")

    def test_dlouhy_radek(self):
        self.overit_chybu(jedna_rada_historical("DT,VAL", [["2025-01-01T00:00:00Z", 1, 99]]),
                          "nesedí na hlavičku")

    def test_radek_neni_seznam(self):
        self.overit_chybu(jedna_rada_historical("DT,VAL", ["2025-01-01T00:00:00Z,1"]),
                          "řádek č. 1")

    def test_bod_bez_value(self):
        body = [{"dt": "2025-01-01T00:00:00Z", "value": 1}, {"dt": "2025-01-01T00:10:00Z"}]
        self.overit_chybu(jedna_rada_recent(body), "řada H, bod č. 2: chybí klíč 'value'")

    def test_casy_ve_spatnem_tvaru(self):
        spatne = [
            "2025-01-01T00:00:00",           # chybí Z
            "2025-01-01T00:00:00+01:00",     # časové pásmo místo Z
            "2025-1-1T0:0:0Z",               # chybějící nuly
            "2025-13-01T00:00:00Z",          # 13. měsíc
            "2025-04-31T00:00:00Z",          # 31. duben neexistuje
            "2025-01-01 00:00:00Z",          # mezera místo T
            "2025-01-01T24:00:00Z",          # 24. hodina
            "2025-01-01T23:59:60Z",          # 60. sekunda
            "2025-01-01t00:00:00z",          # malá písmena
            "2025-01-01X00:00:00Z",          # jiné písmeno místo T (fromisoformat by ho jinak propustil)
            " 2025-01-01T00:00:00Z",         # mezera na začátku
            "2025-01-01T00:00:00.5Z",        # zlomky sekundy
        ]
        for cas in spatne:
            with self.subTest(cas=cas):      # subTest: u selhání vypíše, který čas to byl
                self.overit_chybu(jedna_rada_recent([{"dt": cas, "value": 1}]), "nemá tvar")

    def test_cas_neni_text(self):
        self.overit_chybu(jedna_rada_recent([{"dt": 1735689600, "value": 1}]), "čas má být text")


# ---------------------------------------------------------------------------
# 3. Podezřelý obsah: data jdou dál, ale v logu je upozornění
# ---------------------------------------------------------------------------

class TestUpozorneni(unittest.TestCase):

    def overit_upozorneni(self, data, cast_hlasky):
        """Pomocná metoda: rozeber(data) musí zapsat upozornění obsahující cast_hlasky. Vrátí záznamy."""
        with self.assertLogs(parse.log, level="WARNING") as log:
            zaznamy = rozeber(data)
        self.assertTrue(any(cast_hlasky in radek for radek in log.output), log.output)
        return zaznamy

    def test_text_misto_cisla(self):
        zaznamy = self.overit_upozorneni(jedna_rada_recent([{"dt": "2025-01-01T00:00:00Z", "value": "12,5"}]),
                                         "není číslo")
        self.assertIsNone(zaznamy[0]["value"])

    def test_true_misto_cisla(self):
        zaznamy = self.overit_upozorneni(jedna_rada_recent([{"dt": "2025-01-01T00:00:00Z", "value": True}]),
                                         "není číslo")
        self.assertIsNone(zaznamy[0]["value"])

    def test_nan_a_nekonecno(self):
        # json.loads propustí NaN, Infinity i 1e999 (z toho je nekonečno)
        for text in ("NaN", "Infinity", "-Infinity", "1e999"):
            with self.subTest(text=text):
                data = json.loads('{"objID": "X", "tsList": [{"tsConID": "H", "unit": "CM", "tsData": '
                                  '{"type": "DataCollection", "data": {"header": "DT,VAL", '
                                  '"values": [["2025-01-01T00:00:00Z", ' + text + ']]}}}]}')
                zaznamy = self.overit_upozorneni(data, "není konečné číslo")
                self.assertIsNone(zaznamy[0]["value"])

    def test_opakovany_cas(self):
        body = [{"dt": "2025-01-01T00:00:00Z", "value": 1}, {"dt": "2025-01-01T00:00:00Z", "value": 2}]
        zaznamy = self.overit_upozorneni(jedna_rada_recent(body), "opakovaných časů v řadě: 1")
        self.assertEqual(len(zaznamy), 2)                  # data neměníme, jen upozorníme

    def test_sloupec_navic(self):
        zaznamy = self.overit_upozorneni(
            jedna_rada_historical("DT,VAL,POZNAMKA", [["2025-01-01T00:00:00Z", 1, "A"]]), "navíc sloupce")
        self.assertEqual(zaznamy[0]["value"], 1)

    def test_soubor_bez_hodnot(self):
        zaznamy = self.overit_upozorneni({"objList": []}, "žádné hodnoty")
        self.assertEqual(zaznamy, [])


# ---------------------------------------------------------------------------
# 4. Čtení ze souboru na disku
# ---------------------------------------------------------------------------

class TestCteniSouboru(unittest.TestCase):

    def setUp(self):
        # setUp se spustí před každým testem: založí prázdnou dočasnou složku
        self.slozka = tempfile.TemporaryDirectory()
        self.addCleanup(self.slozka.cleanup)               # po testu se složka sama smaže

    def uloz(self, nazev, obsah: bytes) -> str:
        """Uloží bajty do dočasného souboru a vrátí jeho cestu."""
        cesta = os.path.join(self.slozka.name, nazev)
        with open(cesta, "wb") as soubor:                  # "wb" = zápis bajtů, přesně jak jsou
            soubor.write(obsah)
        return cesta

    def test_platny_soubor(self):
        cesta = self.uloz("mesicni.json", json.dumps(vzorek_mesicni()).encode("utf-8"))
        self.assertEqual(precti_soubor(cesta), rozeber(vzorek_mesicni()))

    def test_soubor_s_bom(self):
        cesta = self.uloz("bom.json", b"\xef\xbb\xbf" + json.dumps(vzorek_now()).encode("utf-8"))
        self.assertEqual(len(precti_soubor(cesta)), 2)

    def test_useknuty_soubor(self):
        text = json.dumps(vzorek_recent())
        cesta = self.uloz("useknuty.json", text[: len(text) // 2].encode("utf-8"))
        with self.assertRaises(ChybaFormatu) as zachycena:
            precti_soubor(cesta)
        self.assertIn("není platný JSON", str(zachycena.exception))
        self.assertIn("useknuty.json", str(zachycena.exception))   # hláška říká, který soubor

    def test_html_misto_json(self):
        # tohle se stane, když se místo dat uloží chybová stránka serveru
        cesta = self.uloz("chyba.json", b"<html><body>404 Not Found</body></html>")
        with self.assertRaises(ChybaFormatu):
            precti_soubor(cesta)

    def test_prazdny_soubor(self):
        with self.assertRaises(ChybaFormatu):
            precti_soubor(self.uloz("prazdny.json", b""))

    def test_soubor_v_jinem_kodovani(self):
        # "č" v kódování cp1250 je bajt 0xE8, který v UTF-8 není platný
        cesta = self.uloz("cp1250.json", '{"objID": "č"}'.encode("cp1250"))
        with self.assertRaises(ChybaFormatu):
            precti_soubor(cesta)

    def test_neexistujici_soubor(self):
        with self.assertRaises(FileNotFoundError):
            precti_soubor(os.path.join(self.slozka.name, "neni.json"))

    def test_chyba_ve_stavbe_obsahuje_cestu(self):
        cesta = self.uloz("bez_unit.json", b'{"objID": "X", "tsList": [{"tsConID": "H", "tsData": []}]}')
        with self.assertRaises(ChybaFormatu) as zachycena:
            precti_soubor(cesta)
        self.assertIn("bez_unit.json, stanice X, řada H", str(zachycena.exception))


# ---------------------------------------------------------------------------
# 5. Spuštění z příkazové řádky
# ---------------------------------------------------------------------------

class TestPrikazovaRadka(unittest.TestCase):

    def spust(self, argumenty):
        """Spustí parse.main() a vrátí (návratový kód, vypsaný text)."""
        vystup = io.StringIO()
        with redirect_stdout(vystup):                      # print() půjde do vystup místo terminálu
            kod = parse.main(argumenty)
        return kod, vystup.getvalue()

    def test_bez_argumentu(self):
        kod, text = self.spust([])
        self.assertEqual(kod, 2)
        self.assertIn("Použití", text)

    def test_jeden_dobry_a_dva_spatne_soubory(self):
        with tempfile.TemporaryDirectory() as slozka:      # with: složka se po bloku sama smaže
            dobry = os.path.join(slozka, "dobry.json")
            spatny = os.path.join(slozka, "spatny.json")
            with open(dobry, "w", encoding="utf-8") as soubor:
                json.dump(vzorek_mesicni(), soubor)
            with open(spatny, "w", encoding="utf-8") as soubor:
                soubor.write("{nesmysl")
            kod, text = self.spust([spatny, os.path.join(slozka, "neni.json"), dobry])

        self.assertEqual(kod, 1)                           # některý soubor se nepovedl
        self.assertIn("není platný JSON", text)
        self.assertIn("soubor nejde otevřít", text)
        self.assertIn("celkem záznamů: 24", text)          # dobrý soubor se zpracoval i po chybách
        self.assertIn("QM [M3_S]: hodnot: 12, chybějících: 0, od 2025-01-01T00:00:00Z do 2025-12-01T00:00:00Z",
                      text)
