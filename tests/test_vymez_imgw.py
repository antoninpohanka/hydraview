"""Testy vymezení polských stanic IMGW (vymez_povodi_imgw.py).

Prostorové testy používají malou syntetickou vrstvu ve stylu HydroBASINS (sloupec PFAF_ID)
uloženou jako shapefile v EPSG:3035, aby se ověřil i převod souřadnic. Bez geopandas se přeskočí.
"""

import importlib.util
import io
import json
import tempfile
import unittest
import warnings
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import vymez_povodi_imgw as vymez
from backend.pipeline import fetch, imgw

MA_GEOPANDAS = importlib.util.find_spec("geopandas") is not None

# PL-02 je vyčleněné z PL-01 delším začátkem PFAF_ID, PL-03 se plní jen ručně
DEFINICE_CSV = ("kod,nazev,hydrobasins\n"
                "PL-01,Horní Odra,242229\n"
                "PL-02,Vyčleněný přítok,2422292\n"
                "PL-03,Ústí,\n")

RUCNE_CSV = ("id_stacji,povodi,stacja,rzeka,duvod\n"
             "152190050,-,Kwiatkówek,Bzura,patří k Visle\n"
             "153140010,PL-03,Świnoujście,Świna,ústí Sviny\n"
             "151150220,PL-01,Nowa sól,Odra,\n"
             "# 150000001,PL-01,komentář,,\n"
             "999999999,PL-01,Neexistuje,,\n")

# (PFAF_ID, délka od-do, šířka od-do)
JEDNOTKY = [
    (2422291, (18.0, 18.5, 49.8, 50.2)),
    (2422292, (18.5, 19.0, 49.8, 50.2)),
    (2422100, (14.3, 14.6, 53.0, 53.4)),   # v povodí Odry, ale v žádném dílčím povodí
    (2421001, (14.0, 14.5, 53.5, 54.0)),   # mimo povodí Odry
]

CHALUPKI = "149180020"
KRZYZANOWICE = "149180010"
TURAWA = "150180020"
PRITOK = "150170070"
U_HRANICE = "150180999"
SWINOUJSCIE = "153140010"
KWIATKOWEK = "152190050"
NOWA_SOL = "151150220"
BEZ_POLOHY = "153000001"
DALEKO = "154000001"
BEZ_POVODI = "153140030"


def zaznam(cislo, nazev, tok, km, lat, lon):
    return {"id_stacji": cislo, "stacja": nazev, "rzeka": tok, "kilometr_biegu_rzeki": km, "lat": lat, "lon": lon,
            "stan_wody": "100"}


SEZNAM_IMGW = [
    zaznam(CHALUPKI, "Chałupki", "Odra", "725.82", "49.95", "18.25"),
    zaznam(KRZYZANOWICE, "Krzyżanowice", "Odra", "713.04", "50.0", "18.3"),
    zaznam(TURAWA, "Turawa", "Mała Panew", "20", "50.1", "18.1"),
    zaznam(PRITOK, "Přítok", "Biała", "10", "50.0", "18.75"),
    zaznam(U_HRANICE, "U hranice", "Ruda", "5", "50.195", "18.25"),   # ~550 m od severního okraje PL-01
    zaznam(SWINOUJSCIE, "Świnoujście", "Świna", None, "53.9", "14.26"),
    zaznam(KWIATKOWEK, "Kwiatkówek", "Bzura", "70", "49.9", "18.4"),
    zaznam(NOWA_SOL, "Nowa sól", "Odra", None, "0", "0"),
    zaznam(BEZ_POLOHY, "Bez polohy", "Jez. Neznámé", None, None, None),
    zaznam(DALEKO, "Daleko", "Pisa", "3", "54.5", "22.0"),
    zaznam(BEZ_POVODI, "Bez povodí", "Ina", "1", "53.2", "14.45"),
]


class SeSouboryTest(unittest.TestCase):

    def setUp(self):
        slozka = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(slozka.cleanup)
        self.slozka = Path(slozka.name)

    def soubor(self, jmeno: str, obsah: str) -> Path:
        cesta = self.slozka / jmeno
        cesta.write_text(obsah, encoding="utf-8")
        return cesta

    def definice(self, obsah: str = DEFINICE_CSV) -> list[dict]:
        return vymez.nacti_definice(self.soubor("povodi.csv", obsah))


# Dílčí povodí a ruční opravy

class TestDefinice(SeSouboryTest):

    def test_definice_v_repozitari(self):
        definice = vymez.nacti_definice(vymez.DEFINICE)
        self.assertEqual([d["kod"] for d in definice], [f"PL-{i:02d}" for i in range(1, 17)])
        self.assertEqual(definice[15]["predpony"], [])   # ústí do Baltu jen ručně
        self.assertEqual(definice[7]["predpony"], ["242223", "242221"])
        self.assertTrue(all(p.startswith(vymez.ODRA) for d in definice for p in d["predpony"]))

    def test_nejdelsi_spolecny_zacatek(self):
        definice = self.definice()
        self.assertEqual(vymez.povodi_jednotky("2422291", definice), "PL-01")
        self.assertEqual(vymez.povodi_jednotky("2422292", definice), "PL-02")
        self.assertEqual(vymez.povodi_jednotky("24222921", definice), "PL-02")
        self.assertIsNone(vymez.povodi_jednotky("2422100", definice))

    def test_chybne_definice(self):
        pripady = (
            ("kod,nazev,hydrobasins\nP-1,Odra,242229\n", "má mít tvar PL-01"),
            ("kod,nazev,hydrobasins\nPL-01,Odra,242229\nPL-01,Nisa,242228\n", "je v souboru podruhé"),
            ("kod,nazev,hydrobasins\nPL-01,Odra,2421\n", "z povodí Odry"),
            ("kod,nazev,hydrobasins\nPL-01,Odra,24222x\n", "z povodí Odry"),
            ("kod,nazev,hydrobasins\nPL-01,Odra,242229\nPL-02,Nisa,242229\n", "už patří do povodí PL-01"),
            ("kod,nazev,hydrobasins\nPL-01,,242229\n", "nemá název"),
            ("kod,nazev,hydrobasins\n", "není žádné povodí"),
            ("kod;nazev;hydrobasins\nPL-01;Odra;242229\n", "v hlavičce chybí sloupec kod"),
        )
        for obsah, zprava in pripady:
            with self.subTest(obsah=obsah), self.assertRaises(vymez.ChybaVstupu) as zachycena:
                self.definice(obsah)
            self.assertIn(zprava, str(zachycena.exception))

    def test_soubor_neexistuje_nebo_neni_utf8(self):
        with self.assertRaises(vymez.ChybaVstupu) as zachycena:
            vymez.nacti_definice(self.slozka / "neni.csv")
        self.assertIn("neexistuje", str(zachycena.exception))
        cesta = self.slozka / "cp1250.csv"
        cesta.write_bytes("kod,nazev,hydrobasins\nPL-01,Horní Odra,242229\n".encode("cp1250"))
        with self.assertRaises(vymez.ChybaVstupu) as zachycena:
            vymez.nacti_definice(cesta)
        self.assertIn("není v kódování UTF-8", str(zachycena.exception))


class TestRucneOpravy(SeSouboryTest):

    def test_opravy_v_repozitari(self):
        definice = vymez.nacti_definice(vymez.DEFINICE)
        rucne = vymez.nacti_rucne(vymez.RUCNE, definice)
        self.assertIsNone(rucne[KWIATKOWEK]["povodi"])           # Bzura patří k Visle
        self.assertEqual(rucne[SWINOUJSCIE]["povodi"], "PL-16")
        self.assertTrue(all(oprava["duvod"] for oprava in rucne.values()))

    def test_opravy(self):
        rucne = vymez.nacti_rucne(self.soubor("rucne.csv", RUCNE_CSV), self.definice())
        self.assertEqual(rucne, {KWIATKOWEK: {"povodi": None, "duvod": "patří k Visle"},
                                 SWINOUJSCIE: {"povodi": "PL-03", "duvod": "ústí Sviny"},
                                 NOWA_SOL: {"povodi": "PL-01", "duvod": ""},
                                 "999999999": {"povodi": "PL-01", "duvod": ""}})

    def test_chybne_opravy(self):
        pripady = (("id_stacji,povodi\n152190050,PL-99\n", "není v"),
                   ("id_stacji,povodi\n15219005O,PL-01\n", "má být číslo stanice IMGW"),
                   ("id_stacji,povodi\n152190050,-\n152190050,PL-01\n", "je v souboru podruhé"),
                   ("id_stacji\n152190050\n", "chybí sloupec povodi"))
        for obsah, zprava in pripady:
            with self.subTest(obsah=obsah), self.assertRaises(vymez.ChybaVstupu) as zachycena:
                vymez.nacti_rucne(self.soubor("rucne.csv", obsah), self.definice())
            self.assertIn(zprava, str(zachycena.exception))


# Seznam stanic IMGW

class TestSeznamIMGW(SeSouboryTest):

    def test_souradnice(self):
        self.assertEqual(vymez.souradnice("49.9219", "18.3278"), (49.9219, 18.3278))
        self.assertEqual(vymez.souradnice(49.9219, 18.3278), (49.9219, 18.3278))
        for lat, lon in (("0", "0"), (0, 0), (None, "18.3"), ("", ""), ("abc", "18.3"), ("95", "18.3"),
                         ("49.9", "190"), ("nan", "18.3"), (True, 18.3)):
            with self.subTest(lat=lat, lon=lon):
                self.assertEqual(vymez.souradnice(lat, lon), (None, None))

    def test_ze_souboru(self):
        seznam = SEZNAM_IMGW[:2] + [dict(SEZNAM_IMGW[0], stacja="Druhý záznam")]
        cesta = self.soubor("hydro.json", json.dumps(seznam))
        with redirect_stdout(io.StringIO()) as vystup:
            stanice = vymez.nacti_stanice(str(cesta))
        self.assertEqual(stanice, [
            {"id": CHALUPKI, "nazev": "Chałupki", "tok": "Odra", "km": 725.82, "lat": 49.95, "lon": 18.25},
            {"id": KRZYZANOWICE, "nazev": "Krzyżanowice", "tok": "Odra", "km": 713.04, "lat": 50.0, "lon": 18.3}])
        self.assertIn(f"stanice {CHALUPKI} je v seznamu IMGW podruhé", vystup.getvalue())

    def test_z_api(self):
        with mock.patch.object(fetch, "json_z_adresy", return_value=SEZNAM_IMGW[:1]) as dotaz:
            self.assertEqual([s["id"] for s in vymez.nacti_stanice()], [CHALUPKI])
        dotaz.assert_called_once_with(imgw.ADRESA)
        with mock.patch.object(fetch, "json_z_adresy", side_effect=fetch.ChybaStahovani("server neodpovídá")), \
                self.assertRaises(vymez.ChybaVstupu) as zachycena:
            vymez.nacti_stanice()
        self.assertIn("seznam stanic IMGW nejde stáhnout: server neodpovídá", str(zachycena.exception))

    def test_divny_seznam(self):
        pripady = (("{nejson", "nejde přečíst jako JSON"),
                   ('{"id_stacji": "1"}', "má být pole záznamů"),
                   ('[{"stacja": "bez čísla"}]', "nemá id_stacji"))
        for obsah, zprava in pripady:
            with self.subTest(obsah=obsah), self.assertRaises(vymez.ChybaVstupu) as zachycena:
                vymez.nacti_stanice(str(self.soubor("hydro.json", obsah)))
            self.assertIn(zprava, str(zachycena.exception))


# Sestavení a porovnání seznamu (bez geopandas)

def stanice_ze_seznamu():
    with redirect_stdout(io.StringIO()):
        return [{"id": z["id_stacji"], "nazev": z["stacja"], "tok": z["rzeka"],
                 "km": vymez._cislo(z["kilometr_biegu_rzeki"]), **dict(zip(("lat", "lon"),
                                                                       vymez.souradnice(z["lat"], z["lon"])))}
                for z in SEZNAM_IMGW]


def prirazeni(*dvojice):
    return {cislo: {"pfaf": "2422291", "povodi": povodi, "hranice_m": 5000} for cislo, povodi in dvojice}


class TestSestaveni(SeSouboryTest):

    def test_poradi_a_opravy(self):
        definice = self.definice()
        rucne = vymez.nacti_rucne(self.soubor("rucne.csv", RUCNE_CSV), definice)
        radky = vymez.sestav(stanice_ze_seznamu(),
                             prirazeni((CHALUPKI, "PL-01"), (KRZYZANOWICE, "PL-01"), (TURAWA, "PL-01"),
                                       (PRITOK, "PL-02"), (KWIATKOWEK, "PL-01"), (BEZ_POVODI, None)),
                             rucne, definice, vypnute={KRZYZANOWICE},
                             poznamky={CHALUPKI: "zkušební stanice", SWINOUJSCIE: "stará poznámka"})
        # povodí podle pořadí v definicích, pak tok, kilometr od pramene k ústí (bez kilometru na konec)
        self.assertEqual([(r["id_stacji"], r["povodi"], r["poznamka"]) for r in radky], [
            (TURAWA, "PL-01", ""),
            (CHALUPKI, "PL-01", "zkušební stanice"),
            ("#" + KRZYZANOWICE, "PL-01", ""),
            (NOWA_SOL, "PL-01", ""),
            (PRITOK, "PL-02", ""),
            (SWINOUJSCIE, "PL-03", "ústí Sviny")])   # důvod ruční opravy má přednost

    def test_dosavadni_seznam(self):
        cesta = self.soubor("stanice.csv", "\ufeffid_stacji,nazev,tok,poznamka\n"
                                          f"{CHALUPKI},Chałupki,Odra,zkušební stanice\n"
                                          f"#{KRZYZANOWICE},Krzyżanowice,Odra,\n"
                                          "# komentář,,,\n"
                                          "150000000,Zrušená,Odra,\n")
        povodi, vypnute, poznamky = vymez.nacti_dosavadni(cesta)
        self.assertEqual(povodi, {CHALUPKI: None, KRZYZANOWICE: None, "150000000": None})
        self.assertEqual(vypnute, {KRZYZANOWICE})
        self.assertEqual(poznamky, {CHALUPKI: "zkušební stanice"})
        self.assertEqual(vymez.nacti_dosavadni(self.slozka / "neni.csv"), ({}, set(), {}))

    def test_porovnani(self):
        radky = [{"id_stacji": CHALUPKI, "povodi": "PL-01"}, {"id_stacji": "#" + KRZYZANOWICE, "povodi": "PL-01"},
                 {"id_stacji": PRITOK, "povodi": "PL-02"}, {"id_stacji": TURAWA, "povodi": "PL-01"}]
        dosavadni = {CHALUPKI: None, KRZYZANOWICE: "PL-01", PRITOK: "PL-01", "150000000": "PL-01"}
        self.assertEqual(vymez.porovnej(dosavadni, radky), ([TURAWA], ["150000000"], [(PRITOK, "PL-01", "PL-02")]))

    def test_csv(self):
        obsah = vymez.jako_csv([{"id_stacji": CHALUPKI, "povodi": "PL-01", "nazev": "Chałupki", "tok": "Odra",
                                 "poznamka": "pod Bohumínem, zkušební", "km": 725.82}])
        self.assertEqual(obsah.decode("utf-8"), "\ufeffid_stacji,povodi,nazev,tok,poznamka\n"
                                                f'{CHALUPKI},PL-01,Chałupki,Odra,"pod Bohumínem, zkušební"\n')
        # výstup přečte stahování
        cesta = self.slozka / "stanice.csv"
        cesta.write_bytes(obsah)
        self.assertEqual(imgw.nacti_seznam(str(cesta)), {CHALUPKI: "PL-01"})


# Prostorová část a celý běh

@unittest.skipUnless(MA_GEOPANDAS, "chybí knihovna geopandas")
class TestHydroBASINS(SeSouboryTest):

    def setUp(self):
        super().setUp()
        self.vrstva = self.uloz_vrstvu(JEDNOTKY)

    def uloz_vrstvu(self, jednotky, jmeno="hybas.shp", crs="EPSG:4326", **sloupce):
        import geopandas as gpd
        from shapely.geometry import box

        data = sloupce or {"PFAF_ID": [pfaf for pfaf, _ in jednotky]}
        vrstva = gpd.GeoDataFrame(data, geometry=[box(o[0], o[2], o[1], o[3]) for _, o in jednotky], crs=crs)
        cesta = self.slozka / jmeno
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")   # pyogrio varuje u vrstvy bez souřadnicového systému
            (vrstva.to_crs("EPSG:3035") if crs else vrstva).to_file(cesta)
        return cesta

    def test_jednotky_povodi_odry(self):
        jednotky = vymez.nacti_jednotky(self.vrstva)
        self.assertEqual(sorted(jednotky["pfaf"]), ["2422100", "2422291", "2422292"])
        self.assertEqual(jednotky.crs.to_epsg(), 4326)
        self.assertEqual(vymez.zkontroluj_pokryti(jednotky, self.definice()),
                         ["jednotky HydroBASINS bez dílčího povodí (stanice v nich se nevyberou): 2422100"])
        definice = self.definice(DEFINICE_CSV.replace("PL-03,Ústí,", "PL-03,Ústí,2422999"))
        self.assertIn("jednotka 2422999 (PL-03) ve vrstvě není. Má vrstva aspoň úroveň 7?",
                      vymez.zkontroluj_pokryti(jednotky, definice))

    def test_spatna_vrstva(self):
        pripady = ((self.slozka / "neni.shp", "stáhnout ručně"),
                   (self.uloz_vrstvu(JEDNOTKY[:1], "bez_pfaf.shp", nazev=["Odra"]), "nemá sloupec PFAF_ID"),
                   (self.uloz_vrstvu(JEDNOTKY[:1], "bez_crs.shp", crs=None), "nemá určený souřadnicový systém"),
                   (self.uloz_vrstvu(JEDNOTKY[3:], "jen_visla.shp"), "není povodí Odry"))
        for cesta, zprava in pripady:
            with self.subTest(cesta=cesta.name), self.assertRaises(vymez.ChybaVstupu) as zachycena:
                vymez.nacti_jednotky(cesta)
            self.assertIn(zprava, str(zachycena.exception))

    def test_prirazeni(self):
        definice = self.definice()
        vysledek = vymez.prirad(stanice_ze_seznamu(), vymez.nacti_jednotky(self.vrstva), definice)
        self.assertEqual({cislo: udaje["povodi"] for cislo, udaje in vysledek.items()},
                         {CHALUPKI: "PL-01", KRZYZANOWICE: "PL-01", TURAWA: "PL-01", U_HRANICE: "PL-01",
                          KWIATKOWEK: "PL-01", PRITOK: "PL-02", BEZ_POVODI: None})
        self.assertEqual(vysledek[PRITOK]["pfaf"], "2422292")
        self.assertTrue(450 < vysledek[U_HRANICE]["hranice_m"] < 650, vysledek[U_HRANICE])
        self.assertGreater(vysledek[CHALUPKI]["hranice_m"], 15000)
        self.assertIsNone(vysledek[BEZ_POVODI]["hranice_m"])

    def test_obrysy(self):
        obrysy = vymez.obrysy_geojson(vymez.nacti_jednotky(self.vrstva), self.definice())
        self.assertEqual([p["properties"] for p in obrysy["features"]],
                         [{"kod": "PL-01", "nazev": "Horní Odra"}, {"kod": "PL-02", "nazev": "Vyčleněný přítok"}])
        self.assertIn("HydroBASINS", obrysy["zdroj"])
        self.assertIn("nešířit", obrysy["zdroj"])

    def ceska_povodi(self, *obdelniky):
        from shapely.geometry import box, mapping

        prvky = [{"type": "Feature", "properties": {"chp_2": f"2-0{i}"}, "geometry": mapping(box(*o))}
                 for i, o in enumerate(obdelniky, start=1)]
        return self.soubor("povodi.geojson", json.dumps({"type": "FeatureCollection", "features": prvky}))

    def test_obrysy_mapy(self):
        from shapely.geometry import shape

        definice = self.definice(DEFINICE_CSV.replace("kod,nazev,hydrobasins", "kod,nazev,hydrobasins,nazev_pl")
                                 .replace("PL-01,Horní Odra,242229", "PL-01,Horní Odra,242229,Górna Odra"))
        # české povodí zabere jižní pás PL-01 a z PL-02 nechá jen pruh široký asi 110 m, ten se zahodí
        ceska = vymez.nacti_ceska_povodi(self.ceska_povodi((18.0, 49.8, 18.5, 49.95), (18.5, 49.8, 19.0, 50.199)))
        obrysy = vymez.obrysy_mapy(vymez.nacti_jednotky(self.vrstva), definice, ceska)
        self.assertEqual([p["properties"] for p in obrysy["features"]],
                         [{"kod": "PL-01", "nazev": "Horní Odra", "nazev_pl": "Górna Odra"}])
        zapad, jih, vychod, sever = shape(obrysy["features"][0]["geometry"]).bounds
        self.assertAlmostEqual(jih, 49.95, delta=0.002)
        self.assertAlmostEqual(sever, 50.2, delta=0.002)
        self.assertAlmostEqual(zapad, 18.0, delta=0.002)
        self.assertIn("HydroBASINS", obrysy["zdroj"])
        self.assertIn("nešířit", obrysy["zdroj"])

        # bez českých povodí zůstanou obě dílčí povodí celá
        obrysy = vymez.obrysy_mapy(vymez.nacti_jednotky(self.vrstva), definice, None)
        self.assertEqual([p["properties"]["kod"] for p in obrysy["features"]], ["PL-01", "PL-02"])
        self.assertAlmostEqual(shape(obrysy["features"][0]["geometry"]).bounds[1], 49.8, delta=0.002)
        self.assertIsNone(vymez.nacti_ceska_povodi(self.slozka / "neni.geojson"))

    # celý běh skriptu s dočasnými soubory

    def spust(self, *volby, definice=DEFINICE_CSV):
        # obrysy pro web a česká povodí vždy v dočasné složce, ať test nepíše do frontend/data
        argumenty = ["--seznam", str(self.seznam), "--hydrobasins", str(self.vrstva), "--vystup", str(self.vystup),
                     "--obrysy", str(self.slozka / "obrysy.geojson"), "--obrysy-mapy", str(self.slozka / "mapa.geojson"),
                     "--ceska-povodi", str(self.ceska_povodi((18.0, 49.8, 18.5, 49.95))), *volby]
        with mock.patch.object(vymez, "DEFINICE", self.soubor("povodi.csv", definice)), \
                mock.patch.object(vymez, "RUCNE", self.soubor("rucne.csv", RUCNE_CSV)), \
                redirect_stdout(io.StringIO()) as vystup:
            kod = vymez.main(argumenty)
        return kod, vystup.getvalue()

    def priprav_beh(self):
        self.seznam = self.soubor("hydro.json", json.dumps(SEZNAM_IMGW, ensure_ascii=False))
        self.vystup = self.soubor("stanice_imgw.csv", "id_stacji,nazev,tok,poznamka\n"
                                                      f"{CHALUPKI},Chałupki,Odra,zkušební stanice\n"
                                                      f"#{KRZYZANOWICE},Krzyżanowice,Odra,\n"
                                                      "150000000,Zrušená,Odra,\n")

    def test_cely_beh(self):
        self.priprav_beh()
        kod, text = self.spust()
        self.assertEqual(kod, 0, text)
        self.assertIn("VYBRÁNO: 7 stanic (podle HydroBASINS 6, ručně přidáno 2, ručně vyřazeno 1)", text)
        self.assertIn("  PL-01 Horní Odra: 5\n  PL-02 Vyčleněný přítok: 1\n  PL-03 Ústí: 1", text)
        self.assertIn("! jednotky HydroBASINS bez dílčího povodí (stanice v nich se nevyberou): 2422100", text)
        self.assertIn("! Stanice z ručních oprav, které v seznamu IMGW nejsou: 999999999", text)
        self.assertRegex(text, rf"Ke kontrole .*\n  PL-01 {U_HRANICE} U hranice \(Ruda\): \d+ m\n")
        self.assertIn(f"Bez souřadnic a bez ruční opravy, nevybrány (1): {BEZ_POLOHY} Bez polohy (Jez. Neznámé)",
                      text)
        self.assertIn("Oproti dosavadnímu seznamu: přibylo 5, ubylo 1, jiné povodí 0", text)
        self.assertIn("  - 150000000 (v seznamu IMGW už není)", text)
        self.assertEqual(self.vystup.read_text(encoding="utf-8-sig").splitlines(), [
            "id_stacji,povodi,nazev,tok,poznamka",
            f"{TURAWA},PL-01,Turawa,Mała Panew,",
            f"{CHALUPKI},PL-01,Chałupki,Odra,zkušební stanice",
            f"#{KRZYZANOWICE},PL-01,Krzyżanowice,Odra,",
            f"{NOWA_SOL},PL-01,Nowa sól,Odra,",
            f"{U_HRANICE},PL-01,U hranice,Ruda,",
            f"{PRITOK},PL-02,Přítok,Biała,",
            f"{SWINOUJSCIE},PL-03,Świnoujście,Świna,ústí Sviny"])
        obrysy = json.loads((self.slozka / "obrysy.geojson").read_text(encoding="utf-8"))
        self.assertEqual(len(obrysy["features"]), 2)
        mapa = json.loads((self.slozka / "mapa.geojson").read_text(encoding="utf-8"))
        self.assertEqual([p["properties"]["kod"] for p in mapa["features"]], ["PL-01", "PL-02"])
        self.assertIn("Obrysy dílčích povodí pro web: ", text)

        # podruhé beze změny, pak se jednotka 2422292 vrátí do PL-01
        kod, text = self.spust()
        self.assertIn("Oproti dosavadnímu seznamu: přibylo 0, ubylo 0, jiné povodí 0", text)
        kod, text = self.spust(definice=DEFINICE_CSV.replace("2422292", ""))
        self.assertEqual(kod, 0, text)
        self.assertIn(f"  ~ {PRITOK} Přítok: PL-02 -> PL-01", text)

    def test_nanecisto(self):
        self.priprav_beh()
        pred = self.vystup.read_bytes()
        kod, text = self.spust("--nanecisto")
        self.assertEqual(kod, 0, text)
        self.assertIn("Nanečisto, nic se nezapsalo.", text)
        self.assertEqual(self.vystup.read_bytes(), pred)
        self.assertFalse((self.slozka / "obrysy.geojson").exists())
        self.assertFalse((self.slozka / "mapa.geojson").exists())

    def test_jen_obrysy(self):
        self.priprav_beh()
        pred = self.vystup.read_bytes()
        self.seznam = self.slozka / "neni.json"   # seznam stanic se nečte
        kod, text = self.spust("--jen-obrysy")
        self.assertEqual(kod, 0, text)
        self.assertEqual(self.vystup.read_bytes(), pred)
        self.assertTrue((self.slozka / "obrysy.geojson").exists())
        mapa = json.loads((self.slozka / "mapa.geojson").read_text(encoding="utf-8"))
        self.assertEqual(len(mapa["features"]), 2)
        self.assertNotIn("VYBRÁNO", text)

        # chybějící česká povodí jen ohlásí, obrysy se zapíšou celé
        argumenty = ["--jen-obrysy", "--hydrobasins", str(self.vrstva), "--obrysy", str(self.slozka / "o2.geojson"),
                     "--obrysy-mapy", str(self.slozka / "m2.geojson"), "--ceska-povodi", str(self.slozka / "neni.geojson")]
        with mock.patch.object(vymez, "DEFINICE", self.soubor("povodi.csv", DEFINICE_CSV)), \
                redirect_stdout(io.StringIO()) as vystup:
            self.assertEqual(vymez.main(argumenty), 0)
        self.assertIn("chybí, obrysy pro web budou i přes českou část povodí", vystup.getvalue())
        self.assertTrue((self.slozka / "m2.geojson").exists())

        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as chyby, self.assertRaises(SystemExit):
            vymez.main(["--jen-obrysy", "--nanecisto"])
        self.assertIn("nejde použít zároveň", chyby.getvalue())

    def test_zadna_stanice(self):
        self.priprav_beh()
        self.seznam = self.soubor("hydro.json", json.dumps([SEZNAM_IMGW[9]]))
        pred = self.vystup.read_bytes()
        kod, text = self.spust()
        self.assertEqual(kod, 1)
        self.assertIn("Nevybrala se ŽÁDNÁ stanice", text)
        self.assertEqual(self.vystup.read_bytes(), pred)

    def test_chyba_vstupu(self):
        self.priprav_beh()
        kod, text = self.spust(definice="kod,nazev,hydrobasins\nPL-1,Odra,242229\n")
        self.assertEqual(kod, 1)
        self.assertIn("CHYBA: ", text)
        self.assertIn("má mít tvar PL-01", text)


if __name__ == "__main__":
    unittest.main()
