# Export časové řady do souboru: CSV pro programy, XLSX pro Excel.
# Spouští ho api.py v samostatném procesu: skládání souboru je náročné na procesor
# a ve vlákně serveru by zdržovalo všechny ostatní požadavky (Python v jednom
# procesu provádí kód vždy jen v jednom vlákně naráz, GIL).

import csv
import io
from datetime import datetime, timezone

from backend import dotazy

ZDROJ_DAT = "Český hydrometeorologický ústav (ČHMÚ), otevřená data, licence CC BY 4.0"
TYP_CSV = "text/csv; charset=utf-8"
TYP_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# Texty souboru v jazyce stránky (parametr jazyk). Hodnoty a časy jsou v obou stejné,
# liší se záhlaví, list s informacemi a v Excelu zápis času.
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
        "casy_popis": "The time of a mean is the start of its period. Local time = Europe/Prague (CET/CEST).",
        "zdroj": "Data source",
        "zdroj_popis": "Czech Hydrometeorological Institute (CHMI), open data, licence CC BY 4.0",
        "vytvoreno": "Created (UTC)",
        "kroky": {"puvodni": "original measuring step (usually 10 minutes)", "hodina": "hourly means",
                  "den": "daily means (day in UTC)", "mesic": "monthly means (month in UTC)"},
        # české názvy veličin a řad jsou z databáze; anglicky jen ty, ze kterých se řada skládá (dotazy.RADY)
        "veliciny": {"H": "Water level", "Q": "Discharge", "T": "Water temperature"},
        "nazvy_rad": {"H": "Water level", "Q": "Discharge", "TH": "Water temperature",
                      "HH": "Hourly mean water levels", "HD": "Daily mean water levels",
                      "QH": "Hourly mean discharges", "QD": "Daily mean discharges", "QM": "Monthly mean discharges",
                      "TD": "Daily mean water temperatures", "TM": "Monthly mean water temperatures"},
    },
}


class ChybaExportu(Exception):
    pass                                       # export nejde vytvořit (chybí balíček); API odpoví 500


# Celý export v pracovním procesu: vlastní spojení s databází, výběr řady stejně jako
# pro graf, složení souboru. Vrací (obsah, typ obsahu, jméno souboru).
def vytvor(databaze: str, stanice: dict, velicina: str, od, do, krok: str, format_souboru: str,
           max_radku: int, jazyk: str = "cs") -> tuple[bytes, str, str]:
    spojeni = dotazy.otevri_pro_cteni(databaze)
    try:
        vysledek = dotazy.rada(spojeni, stanice["id"], velicina, od, do, krok, max_bodu=max_radku)
    finally:
        spojeni.close()

    praha = _praha()
    texty = TEXTY[jazyk]
    if format_souboru == "csv":
        obsah, typ = _csv(vysledek, praha, texty), TYP_CSV
    else:
        obsah, typ = _xlsx(stanice, vysledek, praha, texty), TYP_XLSX

    jmeno = f"{stanice['dbc']}_{velicina}_{vysledek['krok']}"
    if vysledek["od"]:                                  # prázdná řada období nemá
        jmeno += "_" + "-".join(vysledek[k][:10].replace("-", "") for k in ("od", "do"))
    return obsah, typ, f"{jmeno}.{format_souboru}"


# Místní čas do exportu. Windows nemá databázi časových pásem v systému,
# dodává ji balíček tzdata (requirements.txt).
def _praha():
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    try:
        return ZoneInfo("Europe/Prague")
    except ZoneInfoNotFoundError:
        raise ChybaExportu("chybí časová pásma pro místní čas: pip install tzdata") from None


def _radky(vysledek: dict, praha):
    puvodni = vysledek["krok"] == "puvodni"
    for bod in vysledek["body"]:
        utc = dotazy.z_textu(bod["cas"])
        hodnoty = [bod["hodnota"]] if puvodni else [bod["hodnota"], bod["min"], bod["max"]]
        yield bod["cas"], utc, utc.astimezone(praha), hodnoty, bod["overeno"]


def _csv(vysledek: dict, praha, texty: dict) -> bytes:
    vystup = io.StringIO()
    zapisovac = csv.writer(vystup, lineterminator="\r\n")     # konce řádků podle RFC 4180
    zapisovac.writerow(texty["csv"] if vysledek["krok"] == "puvodni" else texty["csv_prumery"])
    for text_utc, _, mistni, hodnoty, overeno in _radky(vysledek, praha):
        zapisovac.writerow([text_utc, mistni.isoformat(), *hodnoty, int(overeno)])   # None -> prázdné pole
    return vystup.getvalue().encode("utf-8")


# Excel s českým nastavením čte v CSV desetinnou tečku jako datum (kvalita-dat D4),
# proto je pro něj zvlášť XLSX: čísla jsou čísla a časy skutečná data.
def _xlsx(stanice: dict, vysledek: dict, praha, texty: dict) -> bytes:
    try:
        from openpyxl import Workbook
        from openpyxl.cell import WriteOnlyCell
    except ImportError:
        raise ChybaExportu("chybí balíček openpyxl: pip install openpyxl") from None

    kniha = Workbook(write_only=True)              # zapisuje řádek po řádku, šetří paměť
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

    for _, utc, mistni, hodnoty, overeno in _radky(vysledek, praha):
        casy = []
        for cas in (utc, mistni):
            bunka = WriteOnlyCell(data, value=cas.replace(tzinfo=None))   # Excel časové pásmo nezná
            bunka.number_format = texty["format_casu"]
            casy.append(bunka)
        data.append([*casy, *hodnoty, texty["ano"] if overeno else texty["ne"]])

    popis = kniha.create_sheet(texty["informace"])
    popis.column_dimensions["A"].width = 20
    popis.column_dimensions["B"].width = 90
    nazvy_rad = texty.get("nazvy_rad", {})
    rady = "; ".join(f"{z['ukazatel']} = {nazvy_rad.get(z['ukazatel'], z['nazev'])} "
                     f"({texty['overena'] if z['overeno'] else texty['provozni']}, {texty['bodu'].format(z['bodu'])})"
                     for z in vysledek["zdroje"])
    velicina = texty.get("veliciny", {}).get(vysledek["velicina"], vysledek["nazev"])
    for radek in (
        (texty["stanice"], f"{stanice['nazev']} ({stanice['dbc']})"),
        (texty["tok"], stanice["tok"] or ""),
        (texty["wigos"], stanice["id"]),
        (texty["velicina"], f"{velicina} [{jednotka}]"),
        (texty["krok"], texty["kroky"].get(vysledek["krok"], vysledek["krok"])),
        (texty["obdobi"], f"{vysledek['od'] or ''} {texty['az']} {vysledek['do'] or ''}"),
        (texty["rady"], rady),
        (texty["casy"], texty["casy_popis"]),
        (texty["zdroj"], texty["zdroj_popis"]),
        (texty["vytvoreno"], dotazy.na_text(datetime.now(timezone.utc))),
    ):
        popis.append(list(radek))

    vystup = io.BytesIO()
    kniha.save(vystup)
    return vystup.getvalue()
