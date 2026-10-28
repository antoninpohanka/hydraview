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

POPIS_KROKU = {
    "puvodni": "původní krok měření (obvykle 10 minut)",
    "hodina": "hodinové průměry",
    "den": "denní průměry (den v UTC)",
    "mesic": "měsíční průměry (měsíc v UTC)",
}


class ChybaExportu(Exception):
    pass                                       # export nejde vytvořit (chybí balíček); API odpoví 500


# Celý export v pracovním procesu: vlastní spojení s databází, výběr řady stejně jako
# pro graf, složení souboru. Vrací (obsah, typ obsahu, jméno souboru).
def vytvor(databaze: str, stanice: dict, velicina: str, od, do, krok: str, format_souboru: str,
           max_radku: int) -> tuple[bytes, str, str]:
    spojeni = dotazy.otevri_pro_cteni(databaze)
    try:
        vysledek = dotazy.rada(spojeni, stanice["id"], velicina, od, do, krok, max_bodu=max_radku)
    finally:
        spojeni.close()

    praha = _praha()
    if format_souboru == "csv":
        obsah, typ = _csv(vysledek, praha), TYP_CSV
    else:
        obsah, typ = _xlsx(stanice, vysledek, praha), TYP_XLSX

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


def _csv(vysledek: dict, praha) -> bytes:
    vystup = io.StringIO()
    zapisovac = csv.writer(vystup, lineterminator="\r\n")     # konce řádků podle RFC 4180
    if vysledek["krok"] == "puvodni":
        zapisovac.writerow(["cas_utc", "cas_mistni", "hodnota", "overeno"])
    else:
        zapisovac.writerow(["cas_utc", "cas_mistni", "prumer", "min", "max", "overeno"])
    for text_utc, _, mistni, hodnoty, overeno in _radky(vysledek, praha):
        zapisovac.writerow([text_utc, mistni.isoformat(), *hodnoty, int(overeno)])   # None -> prázdné pole
    return vystup.getvalue().encode("utf-8")


# Excel s českým nastavením čte v CSV desetinnou tečku jako datum (kvalita-dat D4),
# proto je pro něj zvlášť XLSX: čísla jsou čísla a časy skutečná data.
def _xlsx(stanice: dict, vysledek: dict, praha) -> bytes:
    try:
        from openpyxl import Workbook
        from openpyxl.cell import WriteOnlyCell
    except ImportError:
        raise ChybaExportu("chybí balíček openpyxl: pip install openpyxl") from None

    kniha = Workbook(write_only=True)              # zapisuje řádek po řádku, šetří paměť
    data = kniha.create_sheet("Data")
    for sloupec, sirka in zip("ABCDEF", (19, 19, 14, 12, 12, 9)):
        data.column_dimensions[sloupec].width = sirka
    data.freeze_panes = "A2"
    jednotka = vysledek["jednotka"] or ""
    if vysledek["krok"] == "puvodni":
        hodnoty_nadpis = [f"Hodnota [{jednotka}]"]
    else:
        hodnoty_nadpis = [f"Průměr [{jednotka}]", "Minimum", "Maximum"]
    data.append(["Čas (UTC)", "Čas (místní)", *hodnoty_nadpis, "Ověřeno"])

    for _, utc, mistni, hodnoty, overeno in _radky(vysledek, praha):
        casy = []
        for cas in (utc, mistni):
            bunka = WriteOnlyCell(data, value=cas.replace(tzinfo=None))   # Excel časové pásmo nezná
            bunka.number_format = "d.m.yyyy h:mm"
            casy.append(bunka)
        data.append([*casy, *hodnoty, "ano" if overeno else "ne"])

    popis = kniha.create_sheet("Informace")
    popis.column_dimensions["A"].width = 20
    popis.column_dimensions["B"].width = 90
    rady = "; ".join(f"{z['ukazatel']} = {z['nazev']} ({'ověřená' if z['overeno'] else 'provozní, neověřená'}, "
                     f"bodů {z['bodu']})" for z in vysledek["zdroje"])
    for radek in (
        ("Stanice", f"{stanice['nazev']} ({stanice['dbc']})"),
        ("Tok", stanice["tok"] or ""),
        ("Identifikátor WIGOS", stanice["id"]),
        ("Veličina", f"{vysledek['nazev']} [{jednotka}]"),
        ("Krok", POPIS_KROKU.get(vysledek["krok"], vysledek["krok"])),
        ("Období (UTC)", f"{vysledek['od'] or ''} až {vysledek['do'] or ''}"),
        ("Řady ČHMÚ", rady),
        ("Časy", "Čas průměru je začátek období. Místní čas = Europe/Prague (SEČ/SELČ)."),
        ("Zdroj dat", ZDROJ_DAT),
        ("Vytvořeno (UTC)", dotazy.na_text(datetime.now(timezone.utc))),
    ):
        popis.append(list(radek))

    vystup = io.BytesIO()
    kniha.save(vystup)
    return vystup.getvalue()
