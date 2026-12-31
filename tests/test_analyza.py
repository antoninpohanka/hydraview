"""Testy dlouhodobé analýzy (backend/analyza.py), přehledu předpovědí a jejich API endpointů.

Testovací databáze používá jednoduchá čísla pro snadnou kontrolu z hlavy:
stanice X má denní průtoky za roky 2001, 2003 (půl roku) a 2004, od 1. 1. do 9. 2. 2026
provozní desetiminutová data.
"""

import math
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

from fastapi.testclient import TestClient

from backend import analyza, api, db, dotazy

X = "0-203-1-100000"  # Q: ověřené 2001-2004 + provozní 2026
Y = "0-203-1-100100"  # jen provozní H
Z = "0-203-1-100200"  # mimo zájmové území
DNES = date(2026, 2, 10)
# vyjmenované sloupce, aby testy nerozbilo přidání dalších (např. provider)
SLOUPCE_STANICE = "station_id, dbc, name, stream, lat, lon, spa_typ, has_forecast, area_km2, hlgp4, chp_2, source_created"
VLOZ_STANICI = f"INSERT INTO station ({SLOUPCE_STANICE}) VALUES ({', '.join(['?'] * 12)})"


def dny(od: date, do: date):
    den = od
    while den <= do:
        yield den
        den += timedelta(days=1)


def ts(den: date, hodina: int = 0, minuta: int = 0) -> str:
    return f"{den.isoformat()}T{hodina:02d}:{minuta:02d}:00Z"


def denni_hodnota_x(den: date) -> float | None:
    zvlastni = {date(2001, 3, 10): 100.0, date(2001, 3, 11): 160.0, date(2001, 8, 1): 1.0,
                date(2004, 7, 1): 60.0}
    if den in zvlastni:
        return zvlastni[den]
    if den.year == 2001:
        return 10.0
    if den.year == 2003 and den <= date(2003, 6, 30):
        return 20.0
    if den.year == 2004:
        return 30.0
    return None


def postav_databazi(cesta: str) -> None:
    spojeni = db.pripoj(cesta)
    vytvoreno = "2026-02-09T23:00:00Z"
    with spojeni:
        spojeni.executemany("INSERT INTO indicator VALUES (?, ?, ?, ?, ?)", [
            ("H", "Vodní stav", "CM", "cm", vytvoreno),
            ("Q", "Průtok", "M3_S", "m3/s", vytvoreno),
            ("TH", "Teplota vody", "0C", "°C", vytvoreno),
            ("H_F", "Modelová předpověď vodního stavu", "CM", "cm", vytvoreno),
            ("Q_F", "Modelová předpověď průtoku", "M3_S", "m3/s", vytvoreno),
            ("QD", "Průměrné denní průtoky", "M3_S", "m3/s", vytvoreno),
            ("HD", "Průměrné denní vodní stavy", "CM", "cm", vytvoreno),
        ])
        spojeni.executemany(VLOZ_STANICI, [
            (X, "100000", "Řeka u Mostu", "Řeka", 49.9, 18.3, "Q", 1, 100.0, None, "2-01", vytvoreno),
            (Y, "100100", "Potok", "Potok", 49.8, 18.1, "H", 1, None, None, "2-02", vytvoreno),
            (Z, "100200", "Jinde", "Labe", 50.7, 15.6, "H", 1, None, None, None, vytvoreno),
        ])
        spojeni.executemany("INSERT INTO station_limit VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
            (X, "Q", "M3_S", 2.0, 50.0, 80.0, 120.0, 150.0, vytvoreno),
            (X, "H", "CM", 30.0, None, None, None, None, vytvoreno),
        ])
        mereni = []
        for den in dny(date(2001, 1, 1), date(2004, 12, 31)):
            hodnota = denni_hodnota_x(den)
            if hodnota is not None:
                mereni.append((X, "QD", ts(den), hodnota))
        mereni.append((X, "QD", ts(date(2026, 1, 5)), 7.0))  # ověřená má přednost před provozními
        for den in dny(date(2026, 1, 1), date(2026, 2, 9)):
            for minut in range(0, 24 * 60, 10):
                mereni.append((X, "Q", ts(den, minut // 60, minut % 60), 5.0))
        for den in dny(date(2026, 2, 1), date(2026, 2, 9)):
            mereni.append((Y, "H", ts(den, 12), 40.0))
        spojeni.executemany("INSERT INTO observation VALUES (?, ?, ?, ?)", mereni)

        predpovedi = []
        pocatek = datetime(2026, 2, 9, 11, tzinfo=timezone.utc)
        for i in range(66):
            cas = (pocatek + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M:%SZ")
            pocatek_text = pocatek.strftime("%Y-%m-%dT%H:%M:%SZ")
            predpovedi.append((X, "Q_F", pocatek_text, cas, 90.0 if i == 30 else 5.0))
            predpovedi.append((X, "H_F", pocatek_text, cas, 100.0))
            predpovedi.append((Y, "H_F", pocatek_text, cas, 41.0))
            predpovedi.append((Z, "H_F", pocatek_text, cas, 50.0))
        spojeni.executemany("INSERT INTO forecast VALUES (?, ?, ?, ?, ?)", predpovedi)

        charakteristiky = [(X, "QA", 0, 12.0, "2001 - 2004")]
        charakteristiky += [(X, "QM_AVG", mesic, 4.0 if mesic == 1 else 10.0, "2001 - 2004") for mesic in range(1, 13)]
        spojeni.executemany("INSERT INTO characteristic VALUES (?, ?, ?, ?, ?)", charakteristiky)
    spojeni.close()


class SDatabazi(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.slozka = tempfile.TemporaryDirectory()
        cls.databaze = os.path.join(cls.slozka.name, "hydro.sqlite")
        postav_databazi(cls.databaze)
        cls.spojeni = dotazy.otevri_pro_cteni(cls.databaze)
        cls.x = dotazy.najdi_stanici(cls.spojeni, X)
        cls.a = analyza.analyza_stanice(cls.spojeni, cls.x, "Q", dnes=DNES)

    @classmethod
    def tearDownClass(cls):
        cls.spojeni.close()
        cls.slozka.cleanup()


class TestDenniRady(SDatabazi):

    def test_overena_maji_prednost_a_provozni_se_prumeruji(self):
        rada = {den: (hodnota, overeno) for den, hodnota, overeno in analyza.denni_rada(self.spojeni, X, "Q")}
        self.assertEqual(rada[date(2026, 1, 5)], (7.0, True))
        self.assertEqual(rada[date(2026, 1, 6)], (5.0, False))
        self.assertEqual(len(rada), 365 + 181 + 366 + 40)

    def test_dostupne_veliciny(self):
        self.assertEqual(analyza.dostupne_veliciny(self.spojeni, X), ["Q"])
        self.assertEqual(analyza.dostupne_veliciny(self.spojeni, Y), ["H"])

    def test_bez_velicin_vybere_prutok(self):
        self.assertEqual(analyza.analyza_stanice(self.spojeni, self.x, dnes=DNES)["velicina"], "Q")

    def test_velicina_bez_dat(self):
        a = analyza.analyza_stanice(self.spojeni, self.x, "T", dnes=DNES)
        self.assertEqual(a["dni"], 0)
        for klic in ("uplnost", "zakladni", "chmu", "mesice", "extremy", "dny"):
            self.assertIsNone(a[klic], klic)
        self.assertEqual(a["roky"], [])


class TestUplnosti(SDatabazi):

    def test_roky_od_prvniho_do_posledniho(self):
        u = self.a["uplnost"]
        self.assertEqual(u["let"], 26)
        self.assertEqual(u["chybi"], [[2002, 2002], [2005, 2025]])
        self.assertEqual(u["neuplne"], [2003])  # běžící rok 2026 se nepočítá

    def test_bezici_rok(self):
        rok = self.a["uplnost"]["roky"][-1]
        self.assertEqual(rok, {"rok": 2026, "dni": 40, "overenych": 1, "dni_v_roce": 41, "probiha": True})

    def test_prestupny_rok(self):
        r2004 = next(r for r in self.a["uplnost"]["roky"] if r["rok"] == 2004)
        self.assertEqual((r2004["dni"], r2004["dni_v_roce"], r2004["overenych"]), (366, 366, 366))

    def test_useky(self):
        self.assertEqual(analyza._useky([]), [])
        self.assertEqual(analyza._useky([1945, 1946, 1947, 1960, 1962, 1963]), [[1945, 1947], [1960, 1960], [1962, 1963]])


class TestZakladnichCisel(SDatabazi):

    def test_prumer_minimum_maximum(self):
        z = self.a["zakladni"]
        soucet = 362 * 10 + 100 + 160 + 1 + 181 * 20 + 365 * 30 + 60 + 39 * 5 + 7
        self.assertAlmostEqual(z["prumer"], soucet / 952, places=3)
        self.assertEqual(z["minimum"], {"hodnota": 1.0, "datum": "2001-08-01"})
        self.assertEqual(z["maximum"], {"hodnota": 160.0, "datum": "2001-03-11"})
        self.assertEqual((z["dni"], z["overenych"]), (952, 913))
        self.assertEqual(z["median"], 20.0)

    def test_srovnani_s_chmu(self):
        c = self.a["chmu"]
        self.assertEqual((c["chmu"], c["od"], c["do"]), (12.0, 2001, 2004))
        self.assertAlmostEqual(c["pokryti"], (365 + 181 + 366) / 1461, places=4)
        soucet = 362 * 10 + 100 + 160 + 1 + 181 * 20 + 365 * 30 + 60
        self.assertAlmostEqual(c["z_dat"], soucet / 912, places=3)

    def test_srovnani_s_chmu_jen_u_prutoku(self):
        self.assertIsNone(analyza.analyza_stanice(self.spojeni, self.x, "H", dnes=DNES)["chmu"])

    def test_obdobi_bez_let(self):
        self.assertIsNone(analyza._srovnani_s_chmu(self.spojeni, Y, []))


class TestMesicu(SDatabazi):

    def test_letos_jen_mesic_s_dost_dny(self):
        m = self.a["mesice"]
        self.assertEqual(m["rok"], 2026)
        self.assertAlmostEqual(m["mesice"][0]["letos"], (30 * 5 + 7) / 31, places=4)
        self.assertIsNone(m["mesice"][1]["letos"])  # únor má jen 9 dní

    def test_rozpeti_z_ostatnich_let(self):
        m = self.a["mesice"]
        self.assertEqual(m["pasmo"], "min_max")
        leden = m["mesice"][0]
        self.assertEqual((leden["let"], leden["dolni"], leden["median"], leden["horni"]), (3, 10.0, 20.0, 30.0))
        cervenec = m["mesice"][6]
        self.assertEqual(cervenec["let"], 2)  # 2003 končí červnem
        self.assertAlmostEqual(cervenec["horni"], (30 * 30 + 60) / 31, places=4)

    def test_percentily_od_deseti_let(self):
        rada = [(den, float(den.year - 2000), True) for den in dny(date(2001, 1, 1), date(2012, 12, 31))]
        m = analyza._mesice(rada)
        self.assertEqual(m["pasmo"], "p10_p90")
        leden = m["mesice"][0]
        self.assertEqual((leden["let"], leden["median"], leden["dolni"], leden["horni"], leden["letos"]),
                         (11, 6.0, 2.0, 10.0, 12.0))

    # nový rok nemá do 20. ledna žádný měsíční průměr, do té doby se s pásmem srovnává loňský
    def test_zacatkem_ledna_zustava_lonsky_rok(self):
        rada = [(den, 5.0, False) for den in dny(date(2025, 1, 1), date(2027, 1, 19))]
        m = analyza._mesice(rada)
        self.assertEqual((m["rok"], m["mesice"][11]["letos"]), (2026, 5.0))
        m = analyza._mesice(rada + [(date(2027, 1, 20), 5.0, False)])
        self.assertEqual((m["rok"], m["mesice"][0]["letos"], m["mesice"][11]["letos"]), (2027, 5.0, None))
        self.assertEqual(analyza._mesice(rada[:3])["rok"], 2025)   # bez jediného měsíčního průměru


class TestRoku(SDatabazi):

    def test_jen_uplne_roky(self):
        roky = self.a["roky"]
        self.assertEqual([r["rok"] for r in roky], [2001, 2004])
        r2001 = roky[0]
        self.assertAlmostEqual(r2001["prumer"], (362 * 10 + 100 + 160 + 1) / 365, places=4)
        self.assertEqual((r2001["maximum"], r2001["maximum_datum"]), (160.0, "2001-03-11"))
        self.assertEqual((r2001["minimum"], r2001["minimum_datum"]), (1.0, "2001-08-01"))
        self.assertEqual(r2001["klouzavy"], {"prumer": None, "maximum": None, "minimum": None})

    def test_klouzavy_prumer(self):
        rada = [(den, float(den.year - 2000), True) for den in dny(date(2001, 1, 1), date(2012, 12, 31))
                if den.year != 2005]
        roky = {r["rok"]: r["klouzavy"]["prumer"] for r in analyza._roky(rada)}
        self.assertIsNone(roky[2007])  # 2001-2007 bez 2005 = 6 let (< 7)
        self.assertAlmostEqual(roky[2008], (1 + 2 + 3 + 4 + 6 + 7 + 8) / 7, places=4)
        self.assertAlmostEqual(roky[2012], (3 + 4 + 6 + 7 + 8 + 9 + 10 + 11 + 12) / 9, places=4)

    def test_klouzavy_prumer_maxim_a_minim(self):
        rada = [(den, 1.0 + (den.year - 2000) * (den.month == 6), True) for den in dny(date(2001, 1, 1), date(2010, 12, 31))]
        posledni = analyza._roky(rada)[-1]["klouzavy"]
        self.assertEqual((posledni["maximum"], posledni["minimum"]), (6.5, 1.0))


class TestExtremu(SDatabazi):

    def test_nejvetsi_a_nejmensi_po_letech(self):
        e = self.a["extremy"]
        self.assertEqual([(r["rok"], r["hodnota"], r["datum"]) for r in e["nejvetsi"]],
                         [(2001, 160.0, "2001-03-11"), (2004, 60.0, "2004-07-01"), (2003, 20.0, "2003-01-01"),
                          (2026, 7.0, "2026-01-05")])
        self.assertEqual([(r["rok"], r["hodnota"], r["overeno"]) for r in e["nejmensi"]],
                         [(2001, 1.0, True), (2026, 5.0, False), (2003, 20.0, True), (2004, 30.0, True)])

    def test_dny_ve_stavech(self):
        d = self.a["dny"]
        self.assertEqual(d["limity"], {"sucho": 2.0, "spa1": 50.0, "spa2": 80.0, "spa3": 120.0, "q50": 150.0})
        self.assertEqual(d["spa_podle"], "Q")
        roky = {r["rok"]: r for r in d["roky"]}
        self.assertEqual(roky[2001], {"rok": 2001, "dni": 365, "sucho": 1, "spa1": 0, "spa2": 1, "spa3": 0,
                                      "extremni": 1})
        self.assertEqual((roky[2004]["spa1"], roky[2004]["sucho"]), (1, 0))

    def test_sucho_u_vodniho_stavu_vcetne_limitu(self):
        rada = [(date(2020, 1, 1), 30.0, True), (date(2020, 1, 2), 30.1, True)]
        d = analyza._dny_ve_stavech(rada, "H", {"sucho": 30.0}, "H")
        self.assertEqual(d["roky"][0]["sucho"], 1)
        d = analyza._dny_ve_stavech(rada, "Q", {"sucho": 30.0}, "H")
        self.assertEqual(d["roky"][0]["sucho"], 0)  # průtok bere jen ostře pod limitem

    def test_bez_limitu(self):
        self.assertIsNone(analyza._dny_ve_stavech([(date(2020, 1, 1), 1.0, True)], "H", {"spa1": None}, "H"))
        self.assertIsNone(analyza.analyza_stanice(self.spojeni, self.x, "T", dnes=DNES)["dny"])


class TestPolskychUdaju(unittest.TestCase):

    RADA_H = [(date(2020, 1, 1), 299.0, True), (date(2020, 1, 2), 300.0, True), (date(2020, 1, 3), 420.0, True),
              (date(2021, 1, 1), 150.0, True)]

    def test_dny_ve_stavech_podle_vodniho_stavu(self):
        d = analyza._dny_ve_stavech_imgw(self.RADA_H, "H", {"vystrazny": 300.0, "poplachovy": 420.0, "katalog": "k"})
        self.assertEqual((d["druh"], d["spa_podle"], d["katalog"], d["obdobi_sucha"]), ("imgw", "H", "k", None))
        self.assertEqual(d["roky"], [{"rok": 2020, "dni": 3, "sucho": 0, "pl_vystrazny": 1, "pl_poplachovy": 1},
                                     {"rok": 2021, "dni": 1, "sucho": 0, "pl_vystrazny": 0, "pl_poplachovy": 0}])

    def test_sucho_ostre_pod_snq(self):
        rada = [(date(2020, 8, 1), 9.99, True), (date(2020, 8, 2), 10.0, True)]
        d = analyza._dny_ve_stavech_imgw(rada, "Q", {"sucho": 10.0, "obdobi": "1991–2020"})
        self.assertEqual((d["roky"][0]["sucho"], d["obdobi_sucha"]), (1, "1991–2020"))

    def test_bez_limitu_dane_veliciny(self):
        self.assertIsNone(analyza._dny_ve_stavech_imgw(self.RADA_H, "H", {"vystrazny": None, "poplachovy": None}))
        self.assertIsNone(analyza._dny_ve_stavech_imgw(self.RADA_H, "Q", {"vystrazny": 300.0}))

    def test_srovnani_s_imgw_za_normalove_obdobi(self):
        # hydrologický rok 1991 začíná 1. 11. 1990, 31. 10. 2020 je poslední den
        rada = [(date(1990, 10, 31), 1000.0, True), (date(1990, 11, 1), 10.0, True), (date(2020, 10, 31), 20.0, True),
                (date(2020, 11, 1), 1000.0, True)]
        s = analyza._srovnani_s_imgw(rada, {"SS": 16.0})
        self.assertEqual((s["imgw"], s["od"], s["do"], s["z_dat"], s["obdobi"]), (16.0, 1991, 2020, 15.0, "1991–2020"))
        self.assertEqual(s["pokryti"], round(2 / 10958, 4))
        self.assertIsNone(analyza._srovnani_s_imgw(rada, {"SS": None}))
        self.assertIsNone(analyza._srovnani_s_imgw(rada, None))
        self.assertIsNone(analyza._srovnani_s_imgw([], {"SS": 16.0})["z_dat"])


class TestPovodi(SDatabazi):

    def test_procento_dlouhodobeho_prumeru(self):
        p = analyza.povodi_proti_normalu(self.spojeni, 30)
        self.assertEqual((p["od"], p["do"], p["obdobi_normalu"]), ("2026-01-11", "2026-02-09", "2001 - 2004"))
        stanice = {s["stanice"]: s for s in p["stanice"]}
        self.assertEqual(set(stanice), {X, Y})
        x = stanice[X]
        self.assertEqual((x["dni"], x["prumer"]), (30, 5.0))
        self.assertAlmostEqual(x["normal"], (21 * 4 + 9 * 10) / 30, places=4)
        self.assertEqual(x["procent"], round(5.0 / ((21 * 4 + 9 * 10) / 30) * 100, 1))
        self.assertEqual((stanice[Y]["dni"], stanice[Y]["procent"]), (0, None))

    def test_malo_dni(self):
        p = analyza.povodi_proti_normalu(self.spojeni, 7)
        x = next(s for s in p["stanice"] if s["stanice"] == X)
        self.assertEqual((x["dni"], x["procent"]), (7, 50.0))

    def test_srovnani_s_chmu_vraci_min_pokryti_i_pri_neplatnem_obdobi(self):
        for obdobi in ("2020 - 1991", "neznámé"):
            with self.subTest(obdobi=obdobi):
                spojeni = db.pripoj(":memory:")
                self.addCleanup(spojeni.close)
                with spojeni:
                    spojeni.execute("INSERT INTO station (station_id, dbc, name, source_created) "
                                    "VALUES ('S1', '1', 'S', '2026-01-01T00:00:00Z')")
                    spojeni.execute("INSERT INTO characteristic VALUES ('S1', 'QA', 0, 10.0, ?)", (obdobi,))
                self.assertEqual(analyza._srovnani_s_chmu(spojeni, "S1", [])["min_pokryti"], analyza.MIN_POKRYTI_CHMU)

    def test_normaly_imgw_vyzaduji_vsech_12_mesicu(self):
        spojeni = db.pripoj(":memory:")
        self.addCleanup(spojeni.close)
        with spojeni:
            spojeni.execute("INSERT INTO station (station_id, dbc, name, source_created, provider) "
                            "VALUES ('IMGW-1', '1', 'S', '2026-01-01T00:00:00Z', 'IMGW')")
            spojeni.executemany("INSERT INTO period_imgw VALUES ('IMGW-1', 'Q', ?, ?, 2, 10.0, NULL, NULL, NULL)",
                                [(rok, mesic) for rok in range(1991, 2021) for mesic in range(1, 12)])
        self.assertEqual(analyza._normaly_imgw(spojeni), {})

    def test_dostupne_veliciny_vynecha_mesicni_a_prazdne_rady(self):
        spojeni = db.pripoj(":memory:")
        self.addCleanup(spojeni.close)
        with spojeni:
            spojeni.executemany("INSERT INTO indicator VALUES (?, ?, 'U', 'u', '2026-01-01T00:00:00Z')",
                                [("QM", "Měsíční"), ("H", "Stav"), ("QD", "Denní")])
            spojeni.execute("INSERT INTO station (station_id, dbc, name, source_created) "
                            "VALUES ('S1', '1', 'S', '2026-01-01T00:00:00Z')")
            spojeni.executemany("INSERT INTO observation VALUES ('S1', ?, '2026-01-01T00:00:00Z', ?)", [
                ("QM", 10.0), ("H", None), ("QD", 5.0),
            ])
        self.assertEqual(analyza.dostupne_veliciny(spojeni, "S1"), ["Q"])

    def test_povodi_proti_normalu_365_dni_vyzaduje_244_dni_a_pouzije_qd(self):
        spojeni = db.pripoj(":memory:")
        self.addCleanup(spojeni.close)
        with spojeni:
            spojeni.executemany("INSERT INTO indicator VALUES (?, ?, 'M3_S', 'm3/s', '2026-01-01T00:00:00Z')",
                                [("Q", "Průtok"), ("QD", "Denní průtok")])
            spojeni.execute("INSERT INTO station (station_id, dbc, name, chp_2, source_created) "
                            "VALUES ('S1', '1', 'S', '2-01', '2026-01-01T00:00:00Z')")
            spojeni.executemany("INSERT INTO characteristic VALUES ('S1', 'QM_AVG', ?, 10.0, '1991 - 2020')",
                                [(m,) for m in range(1, 13)])
            # 243 dní nestačí pro 365denní okno (ceil(365 * 2 / 3) == 244), 244 dní stačí
            spojeni.execute("INSERT INTO observation VALUES ('S1', 'Q', '2026-02-09T12:00:00Z', 20.0)")
            dny_qd = [date(2025, 2, 10) + timedelta(days=i) for i in range(242)]
            spojeni.executemany("INSERT INTO observation VALUES ('S1', 'QD', ?, 20.0)",
                                [(f"{d.isoformat()}T00:00:00Z",) for d in dny_qd])
        p_malo = analyza.povodi_proti_normalu(spojeni, 365)["stanice"][0]
        self.assertEqual((p_malo["dni"], p_malo["procent"]), (243, None))
        with spojeni:
            spojeni.execute("INSERT INTO observation VALUES ('S1', 'QD', '2025-11-01T00:00:00Z', 20.0)")
        p_dost = analyza.povodi_proti_normalu(spojeni, 365)["stanice"][0]
        self.assertEqual((p_dost["dni"], p_dost["procent"]), (244, 200.0))

    def test_prazdna_databaze(self):
        with tempfile.TemporaryDirectory() as slozka:
            cesta = os.path.join(slozka, "prazdna.sqlite")
            db.pripoj(cesta).close()
            spojeni = dotazy.otevri_pro_cteni(cesta)
            try:
                self.assertEqual(analyza.povodi_proti_normalu(spojeni)["stanice"], [])
            finally:
                spojeni.close()


class TestPrehleduPredpovedi(SDatabazi):

    def test_posledni_beh_vsech_stanic_uzemi(self):
        predpovedi = {p["stanice"]: p for p in dotazy.prehled_predpovedi(self.spojeni)}
        self.assertEqual(set(predpovedi), {X, Y})
        x = predpovedi[X]
        self.assertEqual((x["velicina"], x["pocatek"], x["konec"]), ("Q", "2026-02-09T11:00:00Z", "2026-02-12T04:00:00Z"))
        self.assertEqual((x["nejvyssi"]["hodnota"], x["nejvyssi"]["stav"]), (90.0, "spa2"))
        self.assertEqual((predpovedi[Y]["velicina"], predpovedi[Y]["nejvyssi"]["stav"]), ("H", "bez_limitu"))


class TestAdres(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.slozka = tempfile.TemporaryDirectory()
        cls.databaze = os.path.join(cls.slozka.name, "hydro.sqlite")
        postav_databazi(cls.databaze)
        cls.klient = TestClient(api.vytvor_aplikaci(cls.databaze, frontend=None))

    @classmethod
    def tearDownClass(cls):
        cls.slozka.cleanup()

    def json(self, adresa: str, kod: int = 200):
        odpoved = self.klient.get(adresa)
        self.assertEqual(odpoved.status_code, kod, odpoved.text)
        return odpoved.json()

    def test_analyza_stanice(self):
        a = self.json("/api/stanice/100000/analyza")
        self.assertEqual((a["stanice"], a["velicina"], a["jednotka"], a["veliciny"]), (X, "Q", "m3/s", ["Q"]))
        self.assertEqual(a["dni"], 952)
        self.assertTrue(math.isclose(a["chmu"]["chmu"], 12.0))

    def test_analyza_velicina_a_chyby(self):
        self.assertEqual(self.json("/api/stanice/100100/analyza?velicina=H")["dni"], 9)
        self.json("/api/stanice/100000/analyza?velicina=X", kod=422)
        self.json("/api/stanice/123456/analyza", kod=404)

    def test_povodi(self):
        p = self.json("/api/analyza/povodi")
        self.assertEqual(len(p["stanice"]), 2)
        self.assertEqual(self.json("/api/analyza/povodi?dni=7")["od"], "2026-02-03")
        self.json("/api/analyza/povodi?dni=0", kod=422)

    def test_predpovedi(self):
        self.assertEqual({p["stanice"] for p in self.json("/api/predpovedi")}, {X, Y})
