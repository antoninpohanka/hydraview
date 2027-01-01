# Export časové řady do CSV a XLSX.
# Volá se z api.py v samostatném procesu, aby skládání velkých tabulek neblokovalo server.

import csv
import io
import math
import re
import sqlite3
import time
from datetime import datetime, timezone

from backend import dotazy

ZDROJ_DAT = "Český hydrometeorologický ústav (ČHMÚ), otevřená data, licence CC BY 4.0"
ZDROJ_DAT_IMGW = ("IMGW-PIB, dane publiczne. " + " ".join(dotazy.ATRIBUCE_IMGW))
TYP_CSV = "text/csv; charset=utf-8"
TYP_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
KROKU_MEZI_KONTROLAMI = 100_000       # po kolika krocích SQLite se během dotazu hlídá limit (jednotky ms)

TEXTY = {
    "cs": {
        "csv": ["cas_utc", "cas_mistni", "hodnota", "overeno"],
        "csv_prumery": ["cas_utc", "cas_mistni", "prumer", "min", "max", "overeno"],
        "data": "Data", "informace": "Informace", "format_casu": "d.m.yyyy h:mm",
        "cas_utc": "Čas (UTC)", "cas_mistni": "Čas (místní)", "hodnota": "Hodnota", "prumer": "Průměr",
        "minimum": "Minimum", "maximum": "Maximum", "overeno": "Ověřeno", "ano": "ano", "ne": "ne",
        "overena": "ověřená", "provozni": "provozní, neověřená", "bodu": "bodů {}", "az": "až",
        "stanice": "Stanice", "tok": "Tok", "wigos": "Identifikátor WIGOS", "velicina": "Veličina", "krok": "Krok",
        "obdobi": "Období (UTC)", "rady": "Řady ČHMÚ", "casy": "Časy",
        "cislo_imgw": "Číslo stanice IMGW", "rady_imgw": "Řady IMGW",
        "casy_popis": "Čas průměru je začátek období. Místní čas = Europe/Prague (SEČ/SELČ).",
        "zdroj": "Zdroj dat", "zdroj_popis": ZDROJ_DAT, "vytvoreno": "Vytvořeno (UTC)",
        "kroky": {"puvodni": "původní krok měření (obvykle 10 minut)", "hodina": "hodinové průměry",
                  "den": "denní průměry (den v UTC)", "mesic": "měsíční průměry (měsíc v UTC)"},
    },
    "en": {
        "csv": ["time_utc", "time_local", "value", "verified"],
        "csv_prumery": ["time_utc", "time_local", "mean", "min", "max", "verified"],
        "data": "Data", "informace": "Information", "format_casu": "yyyy-mm-dd hh:mm",
        "cas_utc": "Time (UTC)", "cas_mistni": "Time (local)", "hodnota": "Value", "prumer": "Mean",
        "minimum": "Minimum", "maximum": "Maximum", "overeno": "Verified", "ano": "yes", "ne": "no",
        "overena": "verified", "provozni": "operational, not verified", "bodu": "{} points", "az": "to",
        "stanice": "Station", "tok": "River", "wigos": "WIGOS identifier", "velicina": "Quantity", "krok": "Step",
        "obdobi": "Period (UTC)", "rady": "CHMI series", "casy": "Times",
        "cislo_imgw": "IMGW station code", "rady_imgw": "IMGW series",
        "casy_popis": "The time of a mean is the start of its period. Local time = Europe/Prague (CET/CEST).",
        "zdroj": "Data source",
        "zdroj_popis": "Czech Hydrometeorological Institute (CHMI), open data, licence CC BY 4.0",
        "vytvoreno": "Created (UTC)",
        "kroky": {"puvodni": "original measuring step (usually 10 minutes)", "hodina": "hourly means",
                  "den": "daily means (day in UTC)", "mesic": "monthly means (month in UTC)"},
        # anglické názvy řad (české bereme z databáze)
        "veliciny": {"H": "Water level", "Q": "Discharge", "T": "Water temperature"},
        "nazvy_rad": {"H": "Water level", "Q": "Discharge", "TH": "Water temperature",
                      "HH": "Hourly mean water levels", "HD": "Daily mean water levels",
                      "QH": "Hourly mean discharges", "QD": "Daily mean discharges", "QM": "Monthly mean discharges",
                      "TD": "Daily mean water temperatures", "TM": "Monthly mean water temperatures"},
    },
}


class ChybaExportu(Exception):
    pass


class VyprselLimit(ChybaExportu):
    pass


# limit si hlídá export sám a po vypršení opravdu skončí, jinak by na něj čekaly všechny další exporty
def vytvor(databaze: str, stanice: dict, velicina: str, od, do, krok: str, format_souboru: str,
           max_radku: int, jazyk: str = "cs", limit_s: float = math.inf) -> tuple[bytes, str, str]:
    konec = time.monotonic() + limit_s
    spojeni = dotazy.otevri_pro_cteni(databaze)
    spojeni.set_progress_handler(lambda: time.monotonic() > konec, KROKU_MEZI_KONTROLAMI)
    try:
        vysledek = dotazy.rada(spojeni, stanice["id"], velicina, od, do, krok, max_bodu=max_radku)
    except sqlite3.OperationalError:
        _zkontroluj_limit(konec)   # přerušený dotaz hlásí SQLite jako svoji chybu
        raise
    finally:
        spojeni.close()

    radky = _radky(vysledek, _praha(), konec)
    texty = TEXTY[jazyk]
    if format_souboru == "csv":
        obsah, typ = _csv(vysledek, radky, texty), TYP_CSV
    else:
        obsah, typ = _xlsx(stanice, vysledek, radky, texty), TYP_XLSX

    bezpecne_dbc = re.sub(r"[^0-9A-Za-z._-]", "_", str(stanice["dbc"])) or "stanice"
    jmeno = f"{bezpecne_dbc}_{velicina}_{vysledek['krok']}"
    if vysledek["od"]:
        jmeno += "_" + "-".join(vysledek[k][:10].replace("-", "") for k in ("od", "do"))
    return obsah, typ, f"{jmeno}.{format_souboru}"


# na Windows je pro ZoneInfo potřeba balíček tzdata
def _praha():
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    try:
        return ZoneInfo("Europe/Prague")
    except ZoneInfoNotFoundError:
        raise ChybaExportu("chybí časová pásma pro místní čas: pip install tzdata") from None


def _zkontroluj_limit(konec: float) -> None:
    if time.monotonic() > konec:
        raise VyprselLimit("soubor se nestihl připravit včas, zvolte kratší období nebo delší krok") from None


def _radky(vysledek: dict, praha, konec: float):
    puvodni = vysledek["krok"] == "puvodni"
    for bod in vysledek["body"]:
        _zkontroluj_limit(konec)
        utc = dotazy.z_textu(bod["cas"])
        hodnoty = [bod["hodnota"]] if puvodni else [bod["hodnota"], bod["min"], bod["max"]]
        yield bod["cas"], utc, utc.astimezone(praha), hodnoty, bod["overeno"]


def _csv(vysledek: dict, radky, texty: dict) -> bytes:
    vystup = io.StringIO()
    zapisovac = csv.writer(vystup, lineterminator="\r\n")
    zapisovac.writerow(texty["csv"] if vysledek["krok"] == "puvodni" else texty["csv_prumery"])
    for text_utc, _, mistni, hodnoty, overeno in radky:
        zapisovac.writerow([text_utc, mistni.isoformat(), *hodnoty, int(overeno)])
    return vystup.getvalue().encode("utf-8")


# pro Excel je zvlášť XLSX, v CSV si české nastavení občas plete desetinnou tečku s datem
def _xlsx(stanice: dict, vysledek: dict, radky, texty: dict) -> bytes:
    try:
        from openpyxl import Workbook
        from openpyxl.cell import WriteOnlyCell
    except ImportError:
        raise ChybaExportu("chybí balíček openpyxl: pip install openpyxl") from None

    kniha = Workbook(write_only=True)
    data = kniha.create_sheet(texty["data"])
    for sloupec, sirka in zip("ABCDEF", (19, 19, 14, 12, 12, 9)):
        data.column_dimensions[sloupec].width = sirka
    data.freeze_panes = "A2"
    jednotka = vysledek["jednotka"] or ""
    if vysledek["krok"] == "puvodni":
        hodnoty_nadpis = [f"{texty['hodnota']} [{jednotka}]"]
    else:
        hodnoty_nadpis = [f"{texty['prumer']} [{jednotka}]", texty["minimum"], texty["maximum"]]
    data.append([texty["cas_utc"], texty["cas_mistni"], *hodnoty_nadpis, texty["overeno"]])

    try:
        for _, utc, mistni, hodnoty, overeno in radky:
            casy = []
            for cas in (utc, mistni):
                bunka = WriteOnlyCell(data, value=cas.replace(tzinfo=None))   # Excel nebere timezone
                bunka.number_format = texty["format_casu"]
                casy.append(bunka)
            data.append([*casy, *hodnoty, texty["ano"] if overeno else texty["ne"]])
    except VyprselLimit:
        data.close()   # openpyxl píše list průběžně do dočasného souboru, nedopsaný by na disku zůstal
        data._writer.cleanup()
        raise

    popis = kniha.create_sheet(texty["informace"])
    popis.column_dimensions["A"].width = 20
    popis.column_dimensions["B"].width = 90
    nazvy_rad = texty.get("nazvy_rad", {})
    rady = "; ".join(f"{z['ukazatel']} = {nazvy_rad.get(z['ukazatel'], z['nazev'])} "
                     f"({texty['overena'] if z['overeno'] else texty['provozni']}, {texty['bodu'].format(z['bodu'])})"
                     for z in vysledek["zdroje"])
    velicina = texty.get("veliciny", {}).get(vysledek["velicina"], vysledek["nazev"])
    imgw = stanice.get("zdroj") == "imgw"
    def textova_bunka(hodnota: str):
        # buňky začínající znaky vzorců uložíme explicitně jako prostý text
        if isinstance(hodnota, str) and hodnota[:1] in ("=", "+", "-", "@", "\t", "\r"):
            bunka = WriteOnlyCell(popis, value=hodnota)
            bunka.data_type = "s"
            return bunka
        return hodnota

    for radek in (
        (texty["stanice"], f"{stanice['nazev']} ({stanice['dbc']})"),
        (texty["tok"], stanice["tok"] or ""),
        (texty["cislo_imgw"], stanice["dbc"]) if imgw else (texty["wigos"], stanice["id"]),
        (texty["velicina"], f"{velicina} [{jednotka}]"),
        (texty["krok"], texty["kroky"].get(vysledek["krok"], vysledek["krok"])),
        (texty["obdobi"], f"{vysledek['od'] or ''} {texty['az']} {vysledek['do'] or ''}"),
        (texty["rady_imgw" if imgw else "rady"], rady),
        (texty["casy"], texty["casy_popis"]),
        (texty["zdroj"], ZDROJ_DAT_IMGW if imgw else texty["zdroj_popis"]),
        (texty["vytvoreno"], dotazy.na_text(datetime.now(timezone.utc))),
    ):
        popis.append([textova_bunka(b) for b in radek])

    vystup = io.BytesIO()
    kniha.save(vystup)
    return vystup.getvalue()
