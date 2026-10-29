"""
test_parse.py -- automatické testy parseru (backend/pipeline/parse.py).

Spuštění ze složky projektu (private-oder-hydrology):
    python -m unittest -v

Testy nepotřebují internet ani stažené soubory. Vzorky jsou přímo
tady, jako zkrácené výňatky ze skutečných souborů ČHMÚ (data stanice
Bohumín, katalog stanic, číselníky ukazatelů) a z výstupu vymezení
povodí. Když parser změníš, testy ti řeknou, jestli se chová pořád stejně.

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
from backend.pipeline.parse import (ChybaFormatu, druh_souboru, precti, precti_soubor,
                                    precti_vymezeni, rozeber, rozeber_metadata, urci_druh)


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
# Vzorky metadat: číselníky ukazatelů (meta2), katalog stanic a historická
# metadata stanic (meta1). Všechna metadata mají stejný obal, liší se
# hlavičkou a řádky.
# ---------------------------------------------------------------------------

HLAVICKA_KATALOGU = ("objID,DBC,STATION_NAME,STREAM_NAME,GEOGR1,GEOGR2,SPA_TYP,SPAH_DS,SPAH_UNIT,"
                     "DRYH,SPA1H,SPA2H,SPA3H,SPA4H,SPAQ_DS,SPAQ_UNIT,DRYQ,SPA1Q,SPA2Q,SPA3Q,SPA4Q,ISFORECAST")

HLAVICKA_METADAT_STANIC = ("objID,DBC,STATION_NAME,STREAM_NAME,GEOGR1,GEOGR2,SPA_TYP,SPAH_DS,SPAH_UNIT,"
                           "DRYH,SPA1H,SPA2H,SPA3H,SPA4H,SPAQ_DS,SPAQ_UNIT,DRYQ,SPA1Q,SPA2Q,SPA3Q,SPA4Q,"
                           "PLO_STA,HLGP4")


def obal_metadat(header, values, vytvoreno="2026-09-17T23:00:04Z"):
    """Obal metadat ČHMÚ kolem tabulky se zadanou hlavičkou a řádky."""
    return {"zaznamID": "5BB6BE6C88F00FB5E064020820C987EB", "datovyZdrojID": "hydrologie",
            "datovyTokID": "Open.Data.Metadata", "datumVytvoreni": vytvoreno, "verzeDat": "1.0",
            "data": {"type": "DataCollection", "data": {"header": header, "values": values}}}


def vzorek_ciselnik():
    """recent/metadata/meta2-20261009.json, celý soubor (pět ukazatelů sekcí now a recent)."""
    return obal_metadat("TSCON_ID,TSCON_DS,UNIT_ID,UNIT_DS", [
        ["H", "Vodní stav", "CM", "cm"],
        ["H_F", "Modelová předpověď vodního stavu", "CM", "cm"],
        ["Q", "Průtok", "M3_S", "m3/s"],
        ["Q_F", "Modelová předpověď průtoku", "M3_S", "m3/s"],
        ["TH", "Teplota vody", "0C", "°C"],
    ], vytvoreno="2026-10-09T23:00:06Z")


def vzorek_ciselnik_historical():
    """
    historical/metadata/meta2.json (vytvořen 13. 2. 2025), ukazatele
    z našich vzorků dat. Celý soubor jich má 16.
    """
    return obal_metadat("TSCON_ID,TSCON_DS,UNIT_ID,UNIT_DS", [
        ["HD", "Průměrné denní vodní stavy", "CM", "cm"],
        ["HH", "Průměrné hodinové vodní stavy", "CM", "cm"],
        ["QH", "Průměrné hodinové průtoky", "M3_S", "m3/s"],
        ["QM", "Průměrné měsíční průtoky", "M3_S", "m3/s"],
        ["PD", "Průměrné denní koncentrace plavenin", "G_M3", "g/m3"],
        ["TM", "Průměrné měsíční teploty vody", "0C", "°C"],
    ], vytvoreno="2025-02-13T08:10:01Z")


def vzorek_katalog(vytvoreno="2026-09-17T23:00:04Z"):
    """
    recent/metadata/meta1 ze 17. 9. 2026, pět stanic: Bohumín (má
    předpověď), Šance pod nádrží (SPA podle průtoku), Stráž nad Nisou
    (bez limitů), Šumperk náhon (bez názvu toku) a VD Hracholusky.
    """
    return obal_metadat(HLAVICKA_KATALOGU, [
        ["0-203-1-294000", "294000", "Bohumín", "Odra", 49.9211635, 18.3281217, "H", "vodní stav", "CM",
         144, 400, 500, 600, 686, "průtok", "M3_S", 8.36, 288, 510, 896, 1450, 1],
        ["0-203-1-277000", "277000", "Šance pod nádrží", "Ostravice", 49.5143628, 18.413689, "Q", "vodní stav", "CM",
         86, 188, 217, 242, 420, "průtok", "M3_S", 0.26, 30, 50, 70, 267, 0],
        ["0-203-1-317000", "317000", "Stráž nad Nisou", "Černá Nisa", 50.7915933, 15.050222, "H", "vodní stav", "CM",
         None, None, None, None, None, "průtok", "M3_S", None, None, None, None, None, 0],
        ["0-203-1-351000", "351000", "Šumperk náhon", "", 49.9630025, 16.9961709, "H", "vodní stav", "CM",
         None, None, None, None, None, "průtok", "M3_S", None, None, None, None, None, 0],
        ["0-203-1-176100", "176100", "VD Hracholusky", "Mže", 49.7890843, 13.1764887, "H", "vodní stav", "CM",
         56, 200, 250, 300, 476, "průtok", "M3_S", 2.1, 46.4, 66.2, 89.1, 254, 0],
    ], vytvoreno=vytvoreno)


def umely_radek_katalogu(objid, nazev="Umělá stanice", dryh=None):
    """Řádek katalogu pro stanici, kterou si testy vymyslely (X, Y …). Limity jsou prázdné."""
    return [objid, objid, nazev, "Umělý tok", 50.0, 15.0, "H", "vodní stav", "CM",
            dryh, None, None, None, None, "průtok", "M3_S", None, None, None, None, None, 0]


def vzorek_metadata_stanic():
    """
    historical/metadata/meta1.json (vytvořen 6. 2. 2026), dvě stanice.
    Slapany v denním katalogu nejsou (dnes neměří), VD Hracholusky ano.
    Souřadnice a limity se od denního katalogu trochu liší (nález C18).
    """
    return obal_metadat(HLAVICKA_METADAT_STANIC, [
        ["0-203-1-206200", "206200", "Slapany", "Odrava", 50.0285906, 12.3757759, "H", "vodní stav", "CM",
         30, None, None, None, 221, "průtok", "M3_S", 0.53, None, None, None, 88.3, 266.89, "1-13-01-0570"],
        ["0-203-1-176100", "176100", "VD Hracholusky", "Mže", 49.7889966, 13.1764919, "H", "vodní stav", "CM",
         45, 200, 250, 300, 476, "průtok", "M3_S", 2.1, 47.9, 67, 89.5, 254, 1608.25, "1-10-01-1740"],
    ], vytvoreno="2026-02-06T11:07:39Z")


def charakteristika(char_type, header, values, **navic):
    """Jedna položka charList ve tvaru sekce characteristic."""
    return dict(charType=char_type, **navic,
                charData={"type": "DataCollection", "data": {"header": header, "values": values}})


def vzorek_mdq():
    """characteristic/data/hydrological_characteristic/CHAR_MDQ_0-203-1-294000.json (stažen 28. 10. 2026), celý."""
    return {"objID": "0-203-1-294000", "charList": [charakteristika(
        "QM", "m,Q", [[30, 88.6], [60, 58.3], [90, 45.5], [120, 37.3], [150, 31.2], [180, 26.8], [210, 23.1],
                      [240, 19.6], [270, 16.8], [300, 14.2], [330, 11.3], [355, 8.36], [364, 6.55]],
        referencePeriod="1991 - 2020", Pa=795, Qa=41)]}


def vzorek_monq():
    """CHAR_MONQ_0-203-1-294000.json (stažen 28. 10. 2026), celý."""
    return {"objID": "0-203-1-294000", "charList": [
        charakteristika("QM_AVG", "M,Q", [[1, 35.6], [2, 43], [3, 65], [4, 60.7], [5, 50.2], [6, 40], [7, 45.1],
                                          [8, 25.9], [9, 35], [10, 33.7], [11, 29.1], [12, 29]],
                        referencePeriod="1991 - 2020"),
        charakteristika("QM_MAX", "M,Q", [[1, 266], [2, 230], [3, 563], [4, 412], [5, 1020], [6, 455], [7, 1830],
                                          [8, 339], [9, 594], [10, 668], [11, 252], [12, 167]],
                        referencePeriod="1991 - 2020"),
        charakteristika("QM_MIN", "M,Q", [[1, 6.28], [2, 11.8], [3, 12.9], [4, 12.2], [5, 10.4], [6, 7.8],
                                          [7, 6.44], [8, 4.56], [9, 6.54], [10, 6.47], [11, 8.3], [12, 7.7]],
                        referencePeriod="1991 - 2020"),
    ]}


def vzorek_ny():
    """NY_0-203-1-294000.json (stažen 28. 10. 2026), celý. Místo referencePeriod má evalYear."""
    return {"objID": "0-203-1-294000", "charList": [charakteristika(
        "QN", "n,Q", [[1, 336], [2, 493], [5, 738], [10, 950], [20, 1180], [50, 1520], [100, 1810]],
        evalYear=2014)]}


def vzorek_krivka():
    """
    characteristic/data/discharge_rating_curve/RC_0-203-1-294000.json (28. 10. 2026),
    výňatek: soubor má 651 bodů po 1 cm od 100 do 750 cm. Body 400, 500, 600 a 686 cm
    dávají přesně průtoky limitů SPA a Q50 z katalogu stanic.
    """
    return {"objID": "0-203-1-294000", "curveID": "65", "dtFrom": "28.07.2025", "curveData": {
        "type": "DataCollection", "data": {"header": "H,Q", "values": [
            [100, 2.75], [101, 2.8], [102, 2.86], [144, 8.17], [145, 8.58], [400, 288], [500, 510],
            [600, 896], [686, 1450], [750, 2550]]}}}


# Výňatek z data/stanice_povodi_odry.csv: hlavička je celá, řádky dva
# (Budišov nad Budišovkou a Bohumín). Soubor zapsal pandas na Windows:
# na začátku je značka BOM (\ufeff) a řádky končí \r\n.
VYMEZENI_CSV = (
    "\ufeffobjID,DBC,STATION_NAME,STREAM_NAME,GEOGR1,GEOGR2,SPA_TYP,SPAH_DS,SPAH_UNIT,DRYH,SPA1H,SPA2H,"
    "SPA3H,SPA4H,SPAQ_DS,SPAQ_UNIT,DRYQ,SPA1Q,SPA2Q,SPA3Q,SPA4Q,ISFORECAST,index_right,globalid,"
    "OBJECTID,chp_2,a_km2,aa_km2,naz_pov,sub_basin\r\n"
    "0-203-1-247100,247100,Budišov nad Budišovkou,Budišovka,49.793318,17.6309901,H,vodní stav,CM,49.0,"
    "100.0,120.0,140.0,247.0,průtok,M3_S,0.0061,5.61,10.3,14.5,30.3,0,0,"
    "ab60e70c-3f5f-40df-97cf-f448669f1281,16,2-01,1619.62072754,0.0,Odra po Opavu,horni-odra\r\n"
    "0-203-1-294000,294000,Bohumín,Odra,49.9211635,18.3281217,H,vodní stav,CM,144.0,400.0,500.0,600.0,"
    "686.0,průtok,M3_S,8.36,288.0,510.0,896.0,1450.0,1,2,b407fb25-6183-4035-b274-7e1b89d86244,18,2-03,"
    "2087.2011718800004,485.8039856,Ostravice a Odra od Ostravice po Olši a Olše,horni-odra\r\n"
)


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
        zaznamy = rozeber(jedna_rada_recent([{"dt": "2025-01-01T00:00:00Z", "value": 10 ** 15}]))
        self.assertEqual(zaznamy[0]["value"], 10 ** 15)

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
        for radek in ("2025-01-01T00:00:00Z,1", 5, None):   # text, číslo a null místo seznamu
            with self.subTest(radek=radek):
                self.overit_chybu(jedna_rada_historical("DT,VAL", [radek]), "řádek č. 1: nesedí na hlavičku")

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

    def test_cislo_mimo_rozsah_databaze(self):
        # SQLite uloží celé číslo jen do 64 bitů; větší by shodilo zápis celého souboru
        for hodnota in (2 ** 63, -2 ** 63 - 1, 10 ** 30):
            with self.subTest(hodnota=hodnota):
                zaznamy = self.overit_upozorneni(
                    jedna_rada_recent([{"dt": "2025-01-01T00:00:00Z", "value": hodnota}]), "mimo rozsah")
                self.assertIsNone(zaznamy[0]["value"])
        # hraniční hodnoty, které databáze ještě uloží, projdou beze změny
        for hodnota in (2 ** 63 - 1, -2 ** 63):
            zaznamy = rozeber(jedna_rada_recent([{"dt": "2025-01-01T00:00:00Z", "value": hodnota}]))
            self.assertEqual(zaznamy[0]["value"], hodnota)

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

    def test_obri_cislo_v_souboru(self):
        # číslo o pěti tisících číslicích Python odmítne převést (ValueError)
        cesta = self.uloz("obri.json", b'{"objID": "X", "tsList": [], "n": ' + b"1" * 5000 + b"}")
        with self.assertRaises(ChybaFormatu) as zachycena:
            precti_soubor(cesta)
        self.assertIn("není platný JSON", str(zachycena.exception))

    def test_prilis_hluboke_vnoreni(self):
        # sto tisíc vnořených závorek: json.load skončí RecursionError
        cesta = self.uloz("hluboky.json", b"[" * 100000 + b"]" * 100000)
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


# ---------------------------------------------------------------------------
# 6. Metadata: číselník ukazatelů, katalog stanic, metadata stanic
# ---------------------------------------------------------------------------

class TestMetadata(unittest.TestCase):

    def test_druh_souboru_podle_obsahu(self):
        self.assertEqual(urci_druh(vzorek_recent()), "data")
        self.assertEqual(urci_druh(vzorek_mesicni()), "data")
        self.assertEqual(urci_druh(vzorek_ciselnik()), "ciselnik")
        self.assertEqual(urci_druh(vzorek_ciselnik_historical()), "ciselnik")
        self.assertEqual(urci_druh(vzorek_katalog()), "katalog")
        self.assertEqual(urci_druh(vzorek_metadata_stanic()), "metadata_stanic")

    def test_ciselnik(self):
        obsah = rozeber_metadata(vzorek_ciselnik())
        self.assertEqual(obsah["druh"], "ciselnik")
        self.assertEqual(obsah["vytvoreno"], "2026-10-09T23:00:06Z")
        self.assertEqual([u["tscon_id"] for u in obsah["ukazatele"]], ["H", "H_F", "Q", "Q_F", "TH"])
        self.assertEqual(obsah["ukazatele"][4], {"tscon_id": "TH", "name": "Teplota vody",
                                                 "unit_id": "0C", "unit": "°C"})

    def test_katalog_stanice(self):
        obsah = rozeber_metadata(vzorek_katalog())
        self.assertEqual(obsah["druh"], "katalog")
        self.assertEqual(obsah["vytvoreno"], "2026-09-17T23:00:04Z")
        self.assertEqual(len(obsah["stanice"]), 5)
        self.assertEqual(obsah["stanice"][0], {
            "station_id": "0-203-1-294000", "dbc": "294000", "name": "Bohumín", "stream": "Odra",
            "lat": 49.9211635, "lon": 18.3281217, "spa_typ": "H", "has_forecast": 1})

    def test_prazdny_nazev_toku_je_none(self):
        # Šumperk náhon má v katalogu místo názvu toku prázdný text (nález C1)
        sumperk = rozeber_metadata(vzorek_katalog())["stanice"][3]
        self.assertEqual(sumperk["name"], "Šumperk náhon")
        self.assertIsNone(sumperk["stream"])

    def test_katalog_limity(self):
        limity = rozeber_metadata(vzorek_katalog())["limity"]
        self.assertEqual(len(limity), 10)                     # dva řádky na každou z pěti stanic
        self.assertEqual(limity[0], {"station_id": "0-203-1-294000", "quantity": "H", "unit_id": "CM",
                                     "dry": 144, "spa1": 400, "spa2": 500, "spa3": 600, "q50": 686})
        self.assertEqual(limity[1], {"station_id": "0-203-1-294000", "quantity": "Q", "unit_id": "M3_S",
                                     "dry": 8.36, "spa1": 288, "spa2": 510, "spa3": 896, "q50": 1450})

    def test_stanice_bez_limitu_ma_prazdne_radky(self):
        # Stráž nad Nisou nemá v katalogu žádný limit (nález C16), řádky limitů přesto vzniknou
        straz = [l for l in rozeber_metadata(vzorek_katalog())["limity"] if l["station_id"] == "0-203-1-317000"]
        self.assertEqual([l["quantity"] for l in straz], ["H", "Q"])
        for limit in straz:
            self.assertEqual([limit[k] for k in ("dry", "spa1", "spa2", "spa3", "q50")], [None] * 5)

    def test_metadata_stanic(self):
        obsah = rozeber_metadata(vzorek_metadata_stanic())
        self.assertEqual(obsah["druh"], "metadata_stanic")
        self.assertEqual(obsah["vytvoreno"], "2026-02-06T11:07:39Z")
        self.assertEqual(obsah["stanice"], [
            {"station_id": "0-203-1-206200", "area_km2": 266.89, "hlgp4": "1-13-01-0570"},
            {"station_id": "0-203-1-176100", "area_km2": 1608.25, "hlgp4": "1-10-01-1740"},
        ])

    def test_poradi_sloupcu_nehraje_roli(self):
        # sloupce přehodíme v hlavičce i ve všech řádcích stejně; výsledek musí být stejný (nález A2)
        data = vzorek_ciselnik()
        tabulka = data["data"]["data"]
        tabulka["header"] = "UNIT_DS,TSCON_ID,UNIT_ID,TSCON_DS"
        tabulka["values"] = [[r[3], r[0], r[2], r[1]] for r in tabulka["values"]]
        self.assertEqual(rozeber_metadata(data), rozeber_metadata(vzorek_ciselnik()))


class TestChybyMetadat(unittest.TestCase):

    def overit_chybu(self, data, cast_hlasky):
        """rozeber_metadata(data) musí skončit ChybaFormatu, v hlášce musí být cast_hlasky."""
        with self.assertRaises(ChybaFormatu) as zachycena:
            rozeber_metadata(data, zdroj="meta.json")
        self.assertIn(cast_hlasky, str(zachycena.exception))

    def test_metadata_meteorologie(self):
        # stejný obal, ale jiné sloupce: tyhle soubory program nezná a nesmí je zapsat
        data = obal_metadat("OBS_TYPE,WSI,EG_EL_ABBREVIATION,NAME,UN_DESCRIPTION,HEIGHT,SCHEDULE",
                            [["1H", "0-20000-0-11406", "SRA1H", "Srážka-1H", "mm", 1.02, "1H"]])
        self.overit_chybu(data, "neznámý druh metadat")

    def test_neznamy_typ_obalu(self):
        data = vzorek_ciselnik()
        data["data"]["type"] = "Neco"
        self.overit_chybu(data, "metadata mají neznámý typ Neco")

    def test_chybi_sloupec(self):
        data = vzorek_katalog()
        tabulka = data["data"]["data"]
        sloupce = tabulka["header"].split(",")
        i = sloupce.index("SPA1H")
        tabulka["header"] = ",".join(sloupce[:i] + sloupce[i + 1:])             # sloupec SPA1H pryč
        tabulka["values"] = [r[:i] + r[i + 1:] for r in tabulka["values"]]      # i ze všech řádků
        self.overit_chybu(data, "v hlavičce chybí sloupec SPA1H")

    def test_stanice_dvakrat(self):
        data = vzorek_katalog()
        data["data"]["data"]["values"].append(list(data["data"]["data"]["values"][0]))   # Bohumín podruhé
        self.overit_chybu(data, "stanice 0-203-1-294000 je v souboru dvakrát (řádky č. 1 a 6)")

    def test_ukazatel_dvakrat(self):
        data = vzorek_ciselnik()
        data["data"]["data"]["values"].append(["H", "Vodní stav jinak", "MM", "mm"])
        self.overit_chybu(data, "ukazatel H je v souboru dvakrát")

    def test_spatne_datum_vytvoreni(self):
        self.overit_chybu(obal_metadat("TSCON_ID,TSCON_DS,UNIT_ID,UNIT_DS", [], vytvoreno="2026-10-09 23:00:06"),
                          "nemá tvar")

    def test_prazdny_nazev_stanice(self):
        data = vzorek_katalog()
        data["data"]["data"]["values"][0][2] = " "
        self.overit_chybu(data, "stanice 0-203-1-294000: sloupec STATION_NAME má být neprázdný text")

    def test_cislo_stanice_jako_cislo(self):
        # DBC musí zůstat textem, jinak by se ztratily nuly na začátku (nález D4)
        data = vzorek_katalog()
        data["data"]["data"]["values"][0][1] = 294000
        self.overit_chybu(data, "sloupec DBC má být neprázdný text")

    def test_data_nejsou_metadata(self):
        self.overit_chybu(vzorek_recent(), "soubor s daty, ne s metadaty")

    def test_charakteristiky_nejsou_metadata(self):
        self.overit_chybu(vzorek_mdq(), "soubor druhu hydrologické charakteristiky, ne s metadaty")
        self.overit_chybu(vzorek_krivka(), "soubor druhu měrná křivka, ne s metadaty")


class TestUpozorneniMetadat(unittest.TestCase):

    def test_limit_neni_cislo(self):
        data = vzorek_katalog()
        data["data"]["data"]["values"][0][10] = "neuvedeno"                     # SPA1H Bohumína
        with self.assertLogs(parse.log, level="WARNING") as log:
            limity = rozeber_metadata(data)["limity"]
        self.assertIn("stanice 0-203-1-294000, sloupec SPA1H", log.output[0])
        self.assertIsNone(limity[0]["spa1"])

    def test_priznak_predpovedi_neni_0_ani_1(self):
        for hodnota in (2, True, "1"):
            with self.subTest(hodnota=hodnota):
                data = vzorek_katalog()
                data["data"]["data"]["values"][0][21] = hodnota                 # ISFORECAST Bohumína
                with self.assertLogs(parse.log, level="WARNING") as log:
                    stanice = rozeber_metadata(data)["stanice"]
                self.assertIn("ISFORECAST má být 0 nebo 1", log.output[0])
                self.assertIsNone(stanice[0]["has_forecast"])


# ---------------------------------------------------------------------------
# 7. Vymezení povodí (CSV ze skriptu vymez_povodi.py)
# ---------------------------------------------------------------------------

class TestVymezeni(unittest.TestCase):

    def setUp(self):
        self.slozka = tempfile.TemporaryDirectory()
        self.addCleanup(self.slozka.cleanup)

    def uloz(self, text, kodovani="utf-8"):
        """Uloží text do dočasného souboru vymezeni.csv a vrátí jeho cestu."""
        cesta = os.path.join(self.slozka.name, "vymezeni.csv")
        with open(cesta, "w", encoding=kodovani, newline="") as soubor:   # newline="": \r\n zůstane, jak je
            soubor.write(text)
        return cesta

    def overit_chybu(self, cesta, cast_hlasky):
        with self.assertRaises(ChybaFormatu) as zachycena:
            precti_vymezeni(cesta)
        self.assertIn(cast_hlasky, str(zachycena.exception))

    def test_platny_soubor(self):
        self.assertEqual(precti_vymezeni(self.uloz(VYMEZENI_CSV)), [
            {"station_id": "0-203-1-247100", "chp_2": "2-01"},
            {"station_id": "0-203-1-294000", "chp_2": "2-03"},
        ])

    def test_excel_zmenil_cislo_povodi_na_datum(self):
        self.overit_chybu(self.uloz(VYMEZENI_CSV.replace(",2-01,", ",02.01.2026,")),
                          "chp_2 '02.01.2026' nemá tvar")

    def test_excel_ulozil_se_stredniky(self):
        self.overit_chybu(self.uloz(VYMEZENI_CSV.replace(",", ";")), "v hlavičce chybí sloupec objID")

    def test_chybi_sloupec_chp_2(self):
        self.overit_chybu(self.uloz("objID,naz_pov\r\n0-203-1-247100,Odra po Opavu\r\n"),
                          "v hlavičce chybí sloupec chp_2")

    def test_stanice_dvakrat(self):
        druhy_radek = VYMEZENI_CSV.split("\r\n")[1]
        self.overit_chybu(self.uloz(VYMEZENI_CSV + druhy_radek + "\r\n"),
                          "stanice 0-203-1-247100 je v souboru dvakrát (řádky č. 2 a 4)")

    def test_kratky_radek(self):
        self.overit_chybu(self.uloz("objID,chp_2\r\n0-203-1-247100\r\n"), "řádek č. 2: řádek je kratší")

    def test_jine_kodovani(self):
        self.overit_chybu(self.uloz(VYMEZENI_CSV.replace("\ufeff", ""), kodovani="cp1250"),
                          "není v kódování UTF-8")

    def test_prazdny_soubor(self):
        self.overit_chybu(self.uloz(""), "v hlavičce chybí sloupec objID")

    def test_jen_hlavicka(self):
        # zápis by podle takového souboru smazal povodí všem stanicím
        hlavicka = VYMEZENI_CSV.split("\r\n")[0] + "\r\n"
        self.overit_chybu(self.uloz(hlavicka), "neobsahuje žádnou stanici")


# ---------------------------------------------------------------------------
# 8. Čtení souboru libovolného druhu a příkazová řádka s metadaty
# ---------------------------------------------------------------------------

class TestCteniLibovolnehoSouboru(unittest.TestCase):

    def setUp(self):
        self.slozka = tempfile.TemporaryDirectory()
        self.addCleanup(self.slozka.cleanup)

    def uloz_json(self, nazev, data):
        cesta = os.path.join(self.slozka.name, nazev)
        with open(cesta, "w", encoding="utf-8") as soubor:
            json.dump(data, soubor, ensure_ascii=False)   # ensure_ascii=False: diakritika jako v originále
        return cesta

    def uloz_csv(self):
        cesta = os.path.join(self.slozka.name, "stanice_povodi_odry.csv")
        with open(cesta, "w", encoding="utf-8", newline="") as soubor:
            soubor.write(VYMEZENI_CSV)
        return cesta

    def test_druh_kazdeho_souboru(self):
        soubory = {
            "data": self.uloz_json("data.json", vzorek_recent()),
            "ciselnik": self.uloz_json("meta2.json", vzorek_ciselnik()),
            "katalog": self.uloz_json("meta1.json", vzorek_katalog()),
            "metadata_stanic": self.uloz_json("meta1-historical.json", vzorek_metadata_stanic()),
            "vymezeni": self.uloz_csv(),
            "charakteristiky": self.uloz_json("CHAR_MDQ_0-203-1-294000.json", vzorek_mdq()),
            "merna_krivka": self.uloz_json("RC_0-203-1-294000.json", vzorek_krivka()),
        }
        for druh, cesta in soubory.items():
            with self.subTest(druh=druh):
                self.assertEqual(druh_souboru(cesta), druh)
                self.assertEqual(precti(cesta)["druh"], druh)

    def test_precti_vrati_totez_co_rozbor(self):
        self.assertEqual(precti(self.uloz_json("data.json", vzorek_mesicni())),
                         {"druh": "data", "zaznamy": rozeber(vzorek_mesicni())})
        self.assertEqual(precti(self.uloz_json("meta1.json", vzorek_katalog())),
                         rozeber_metadata(vzorek_katalog()))

    def test_precti_soubor_cte_jen_data(self):
        # funkce pro data metadata odmítne, místo aby vrátila prázdný seznam
        with self.assertRaises(ChybaFormatu) as zachycena:
            precti_soubor(self.uloz_json("meta2.json", vzorek_ciselnik()))
        self.assertIn("neznámý tvar souboru", str(zachycena.exception))

    def test_prehled_metadat_z_prikazove_radky(self):
        cesty = [self.uloz_json("meta2.json", vzorek_ciselnik()),
                 self.uloz_json("meta1.json", vzorek_katalog()),
                 self.uloz_json("meta1-historical.json", vzorek_metadata_stanic()),
                 self.uloz_csv(),
                 self.uloz_json("CHAR_MONQ_0-203-1-294000.json", vzorek_monq()),
                 self.uloz_json("RC_0-203-1-294000.json", vzorek_krivka())]
        vystup = io.StringIO()
        with redirect_stdout(vystup):
            kod = parse.main(cesty)
        text = vystup.getvalue()
        self.assertEqual(kod, 0)
        self.assertIn("číselník ukazatelů z 2026-10-09T23:00:06Z: ukazatelů: 5 (H, H_F, Q, Q_F, TH)", text)
        self.assertIn("katalog stanic z 2026-09-17T23:00:04Z: stanic: 5, s předpovědí: 1", text)
        self.assertIn("metadata stanic z 2026-02-06T11:07:39Z: stanic: 2", text)
        self.assertIn("vymezení povodí: stanic: 2 (2-01: 1, 2-03: 1)", text)
        self.assertIn("hydrologické charakteristiky stanice 0-203-1-294000: QM_AVG: 12, QM_MAX: 12, QM_MIN: 12", text)
        self.assertIn("měrná křivka stanice 0-203-1-294000 č. 65, platná od 2025-07-28: bodů: 10, "
                      "vodní stav od 100 do 750 cm", text)

# ---------------------------------------------------------------------------
# 9. Charakteristiky a měrné křivky (sekce characteristic)
# ---------------------------------------------------------------------------

class TestCharakteristiky(unittest.TestCase):

    def overit_chybu(self, data, cast_hlasky):
        """rozeber_charakteristiky(data) musí skončit ChybaFormatu, v hlášce musí být cast_hlasky."""
        with self.assertRaises(ChybaFormatu) as zachycena:
            parse.rozeber_charakteristiky(data, zdroj="CHAR.json")
        self.assertIn(cast_hlasky, str(zachycena.exception))

    def test_druh_souboru_podle_obsahu(self):
        # mají objID jako data, poznají se podle charList a curveData
        for data in (vzorek_mdq(), vzorek_monq(), vzorek_ny()):
            self.assertEqual(urci_druh(data), "charakteristiky")
        self.assertEqual(urci_druh(vzorek_krivka()), "merna_krivka")

    def test_m_denni_prutoky(self):
        obsah = parse.rozeber_charakteristiky(vzorek_mdq())
        self.assertEqual(obsah["druh"], "charakteristiky")
        self.assertEqual(obsah["station_id"], "0-203-1-294000")
        self.assertEqual(obsah["typy"], ["QM", "QA", "PA"])
        self.assertEqual(len(obsah["radky"]), 13 + 2)
        self.assertEqual(obsah["radky"][0], {"station_id": "0-203-1-294000", "char_type": "QM", "param": 30,
                                             "value": 88.6, "period": "1991 - 2020"})
        # Q355 je limit sucha z katalogu stanic (8,36 m3/s)
        self.assertIn({"station_id": "0-203-1-294000", "char_type": "QM", "param": 355, "value": 8.36,
                       "period": "1991 - 2020"}, obsah["radky"])
        self.assertEqual(obsah["radky"][-2:], [
            {"station_id": "0-203-1-294000", "char_type": "QA", "param": 0, "value": 41, "period": "1991 - 2020"},
            {"station_id": "0-203-1-294000", "char_type": "PA", "param": 0, "value": 795, "period": "1991 - 2020"}])

    def test_mesicni_prutoky(self):
        obsah = parse.rozeber_charakteristiky(vzorek_monq())
        self.assertEqual(obsah["typy"], ["QM_AVG", "QM_MAX", "QM_MIN"])
        self.assertEqual(len(obsah["radky"]), 36)
        cervenec = [r["value"] for r in obsah["radky"] if r["param"] == 7]
        self.assertEqual(cervenec, [45.1, 1830, 6.44])                  # průměr, maximum, minimum

    def test_n_lete_prutoky_maji_rok_vyhodnoceni(self):
        obsah = parse.rozeber_charakteristiky(vzorek_ny())
        self.assertEqual(obsah["typy"], ["QN"])
        self.assertEqual([(r["param"], r["value"]) for r in obsah["radky"]],
                         [(1, 336), (2, 493), (5, 738), (10, 950), (20, 1180), (50, 1520), (100, 1810)])
        self.assertEqual({r["period"] for r in obsah["radky"]}, {"2014"})

    def test_bez_qa_a_pa_typy_zustanou(self):
        # zápis pak smaže i staré QA a PA, které už soubor nenese
        data = vzorek_mdq()
        del data["charList"][0]["Pa"], data["charList"][0]["Qa"]
        obsah = parse.rozeber_charakteristiky(data)
        self.assertEqual(obsah["typy"], ["QM", "QA", "PA"])
        self.assertEqual(len(obsah["radky"]), 13)

    def test_bez_obdobi(self):
        data = vzorek_ny()
        del data["charList"][0]["evalYear"]
        self.assertIsNone(parse.rozeber_charakteristiky(data)["radky"][0]["period"])

    def test_neznamy_typ_se_preskoci(self):
        data = vzorek_mdq()
        data["charList"].append(charakteristika("QX", "x,Q", [[1, 2]], referencePeriod="1991 - 2020"))
        with self.assertLogs(parse.log, level="WARNING") as log:
            obsah = parse.rozeber_charakteristiky(data)
        self.assertIn("charakteristika QX: neznámý typ charakteristiky", log.output[0])
        self.assertEqual(obsah["typy"], ["QM", "QA", "PA"])

    def test_jen_neznamy_typ(self):
        data = {"objID": "0-203-1-294000", "charList": [charakteristika("QX", "x,Q", [[1, 2]])]}
        with self.assertLogs(parse.log, level="WARNING"):
            self.overit_chybu(data, "neobsahuje žádnou známou charakteristiku")

    def test_prazdny_seznam(self):
        self.overit_chybu({"objID": "0-203-1-294000", "charList": []}, "neobsahuje žádnou známou charakteristiku")

    def test_hodnota_neni_cislo(self):
        data = vzorek_ny()
        data["charList"][0]["charData"]["data"]["values"][0][1] = "n/a"
        with self.assertLogs(parse.log, level="WARNING") as log:
            obsah = parse.rozeber_charakteristiky(data)
        self.assertIn("charakteristika QN, řádek č. 1, sloupec Q", log.output[0])
        self.assertIsNone(obsah["radky"][0]["value"])

    def test_cele_cislo_zapsane_s_teckou(self):
        data = vzorek_ny()
        data["charList"][0]["charData"]["data"]["values"][0][0] = 1.0
        self.assertEqual(parse.rozeber_charakteristiky(data)["radky"][0]["param"], 1)

    def test_chyby_stavby(self):
        pripady = [
            (lambda d: d["charList"][0]["charData"]["data"].update(header="M,Q"), "hlavička má být m,Q, je M,Q"),
            (lambda d: d["charList"][0]["charData"].update(type="Neco"), "charData má neznámý typ Neco"),
            (lambda d: d["charList"][0]["charData"]["data"]["values"].append([30, 1]),
             "m = 30 je v souboru dvakrát"),
            (lambda d: d["charList"][0]["charData"]["data"]["values"][0].__setitem__(0, "30"),
             "první sloupec má být celé číslo"),
            (lambda d: d["charList"][0]["charData"]["data"]["values"][0].__setitem__(0, 0),
             "první sloupec má být celé číslo od 1 do 10000"),
            (lambda d: d["charList"].append(copy.deepcopy(d["charList"][0])), "charakteristika QM je v souboru dvakrát"),
            (lambda d: d.update(objID=""), "sloupec objID má být neprázdný text"),
            (lambda d: d.update(charList={}), "klíč 'charList' má nečekaný typ dict"),
        ]
        for zmena, hlaska in pripady:
            with self.subTest(hlaska=hlaska):
                data = vzorek_mdq()
                zmena(data)
                self.overit_chybu(data, hlaska)

    def test_mesic_mimo_rozsah(self):
        data = vzorek_monq()
        data["charList"][0]["charData"]["data"]["values"][0][0] = 13
        self.overit_chybu(data, "charakteristika QM_AVG, řádek č. 1: první sloupec má být celé číslo od 1 do 12")


class TestMernaKrivka(unittest.TestCase):

    def overit_chybu(self, data, cast_hlasky):
        with self.assertRaises(ChybaFormatu) as zachycena:
            parse.rozeber_mernou_krivku(data, zdroj="RC.json")
        self.assertIn(cast_hlasky, str(zachycena.exception))

    def test_krivka(self):
        obsah = parse.rozeber_mernou_krivku(vzorek_krivka())
        self.assertEqual({k: v for k, v in obsah.items() if k != "body"}, {
            "druh": "merna_krivka", "station_id": "0-203-1-294000", "curve_id": "65",
            "valid_from": "2025-07-28", "valid_to": None})
        self.assertEqual(len(obsah["body"]), 10)
        self.assertEqual(obsah["body"][0], {"h": 100, "q": 2.75})
        self.assertEqual(obsah["body"][-1], {"h": 750, "q": 2550})

    def test_cislo_krivky_jako_cislo_a_konec_platnosti(self):
        data = vzorek_krivka()
        data["curveID"] = 66
        data["dtTo"] = "31.12.2026"
        obsah = parse.rozeber_mernou_krivku(data)
        self.assertEqual((obsah["curve_id"], obsah["valid_to"]), ("66", "2026-12-31"))

    def test_vadne_datum_platnosti(self):
        for hodnota in ("2025-07-28", "31.02.2025", 20250728):
            with self.subTest(hodnota=hodnota):
                data = vzorek_krivka()
                data["dtFrom"] = hodnota
                with self.assertLogs(parse.log, level="WARNING") as log:
                    obsah = parse.rozeber_mernou_krivku(data)
                self.assertIn("není datum ve tvaru DD.MM.RRRR", log.output[0])
                self.assertIsNone(obsah["valid_from"])

    def test_prazdne_datum_bez_upozorneni(self):
        data = vzorek_krivka()
        data["dtTo"] = ""
        with self.assertNoLogs(parse.log, level="WARNING"):
            self.assertIsNone(parse.rozeber_mernou_krivku(data)["valid_to"])

    def test_opakovany_vodni_stav(self):
        data = vzorek_krivka()
        data["curveData"]["data"]["values"].append([100.0, 2.76])
        with self.assertLogs(parse.log, level="WARNING") as log:
            obsah = parse.rozeber_mernou_krivku(data)
        self.assertIn("opakovaných vodních stavů: 1 (první: 100), platí poslední", log.output[0])
        self.assertEqual(len(obsah["body"]), 11)

    def test_prutok_neni_cislo(self):
        data = vzorek_krivka()
        data["curveData"]["data"]["values"][0][1] = None                   # chybějící průtok bez upozornění
        data["curveData"]["data"]["values"][1][1] = "x"
        with self.assertLogs(parse.log, level="WARNING") as log:
            obsah = parse.rozeber_mernou_krivku(data)
        self.assertEqual(len(log.output), 1)
        self.assertIn("bod č. 2, sloupec Q", log.output[0])
        self.assertEqual([b["q"] for b in obsah["body"][:2]], [None, None])

    def test_chyby_stavby(self):
        pripady = [
            (lambda d: d["curveData"]["data"]["values"][3].__setitem__(0, "144"),
             "bod č. 4: sloupec H má být konečné číslo"),
            (lambda d: d["curveData"]["data"]["values"][3].__setitem__(0, None), "sloupec H má být konečné číslo"),
            (lambda d: d["curveData"]["data"].update(values=[]), "měrná křivka nemá žádný bod"),
            (lambda d: d["curveData"]["data"].update(header="Q,H"), "hlavička má být H,Q, je Q,H"),
            (lambda d: d["curveData"].update(type="Neco"), "curveData má neznámý typ Neco"),
            (lambda d: d.pop("curveID"), "chybí klíč 'curveID'"),
            (lambda d: d.update(curveID=" "), "sloupec curveID má být neprázdný text"),
            (lambda d: d["curveData"]["data"]["values"][0].append(1), "nesedí na hlavičku"),
        ]
        for zmena, hlaska in pripady:
            with self.subTest(hlaska=hlaska):
                data = vzorek_krivka()
                zmena(data)
                self.overit_chybu(data, hlaska)

    def test_precti_soubor_krivku_neprecte(self):
        # funkce jen pro data: soubor křivky není soubor dat
        with self.assertRaises(ChybaFormatu):
            rozeber(vzorek_krivka())