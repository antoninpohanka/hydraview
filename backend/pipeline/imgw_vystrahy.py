# Hydrologické výstrahy IMGW pro povodí Odry (stahování z API, ukládání do ZIP jen při změně).
# Platnost výstrah se pozná podle warning_imgw.last_seen a source_check (IMGW je může zrušit předčasně).

import io
import json
import logging
import os
import zipfile
from datetime import datetime

from backend.pipeline import fetch, load, parse

log = logging.getLogger(__name__)

ADRESA = "https://danepubliczne.imgw.pl/api/data/warningshydro"
PRIPONA = ".json.zip"


def _je_prazdna_odpoved(odpoved) -> bool:
    return (isinstance(odpoved, dict) and odpoved.get("status") is False
            and "no products were found" in str(odpoved.get("message") or "").lower())


def krok(prubeh, ted: datetime) -> None:
    try:
        odpoved = fetch.json_z_adresy(ADRESA, pri_404=True)
    except fetch.ChybaStahovani as chyba:
        prubeh.chyba(f"IMGW výstrahy nejdou stáhnout, zkusí se to v příštím kole: {chyba}")
        return
    if _je_prazdna_odpoved(odpoved):
        # když v Polsku neplatí žádná výstraha, API IMGW posílá 404/200 s {"status": false, "message": "No products were found"}
        odpoved = []
    elif not isinstance(odpoved, list):
        # prázdný seznam je v pořádku (žádná výstraha neplatí), jiný obsah nejde vyložit
        prubeh.chyba(f"IMGW výstrahy: {ADRESA} poslal místo seznamu výstrah {str(odpoved)[:200]}")
        return
    obal = {"zdroj": parse.ZDROJ_IMGW, "druh": "vystrahy", "stazeno": f"{ted:%Y-%m-%dT%H:%M:%SZ}", "adresa": ADRESA,
            "vystrahy": odpoved}
    slozka = prubeh.s["imgw_vystrahy"]
    zmena = _posledni_ulozene(slozka) != odpoved
    cesta = os.path.join(slozka, f"{ted:%Y-%m}", f"{ted:%Y%m%dT%H%M%SZ}{PRIPONA}")
    try:
        hlaseni = load.zapis(prubeh.spojeni, parse.rozeber_obsah(obal, zdroj=ADRESA))
    except parse.ChybaFormatu as chyba:
        prubeh.chyba(f"IMGW výstrahy se nezapsaly: {chyba}")
        return
    if zmena:
        _uloz(cesta, obal)
        log.info("IMGW výstrahy: %s", hlaseni)


def _uloz(cesta: str, obal: dict) -> None:
    vystup = io.BytesIO()
    with zipfile.ZipFile(vystup, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archiv:
        archiv.writestr(os.path.basename(cesta).removesuffix(".zip"), json.dumps(obal, ensure_ascii=False))
    os.makedirs(os.path.dirname(cesta), exist_ok=True)
    fetch.zapis_naraz(cesta, vystup.getvalue())


# výstrahy z posledního uloženého souboru podle časového jména, nebo None
def _posledni_ulozene(slozka: str) -> list | None:
    for mesic in sorted(_podslozky(slozka), reverse=True):
        jmena = sorted(jmeno for jmeno in os.listdir(os.path.join(slozka, mesic)) if jmeno.endswith(PRIPONA))
        if jmena:
            try:
                return parse.nacti_json(os.path.join(slozka, mesic, jmena[-1])).get("vystrahy")
            except (OSError, parse.ChybaFormatu, AttributeError):
                return None   # poškozený soubor, odpověď se uloží znovu
    return None


def _podslozky(slozka: str) -> list[str]:
    if not os.path.isdir(slozka):
        return []
    return [jmeno for jmeno in os.listdir(slozka) if os.path.isdir(os.path.join(slozka, jmeno))]
