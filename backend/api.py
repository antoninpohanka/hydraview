# Webové API platformy: posílá prohlížeči data z databáze (mapa, grafy, export).
# Databázi jen čte, plní ji stahování (backend/pipeline/run.py).
#
# Spuštění ze složky projektu:  python -m backend.api
# Dokumentace, ve které jde všechno vyzkoušet: http://127.0.0.1:8000/docs

import argparse
import mimetypes
import multiprocessing
import os
import signal
import sqlite3
import sys
import threading
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from backend import analyza, db, dotazy, export

VERZE = "1.2"
MAX_RADKU_EXPORTU = 1_000_000        # list Excelu unese 1 048 576 řádků

POPIS_API = """
Data o vodních stavech, průtocích a teplotě vody na stanicích české části povodí Odry.

* Všechny časy jsou v **UTC** (`2026-10-18T15:10:00Z`). Na místní čas je převádí až prohlížeč.
* Stanici jde zadat identifikátorem WIGOS (`0-203-1-294000`) i číslem ČHMÚ (`294000`).
* Chybný parametr vrací chybu 422, neznámá stanice 404, nedostupná databáze 503.

Zdroj dat: Český hydrometeorologický ústav (ČHMÚ), licence CC BY 4.0.
"""

Velicina = Literal["H", "Q", "T"]
VelicinaPredpovedi = Literal["H", "Q"]
Krok = Literal["auto", "puvodni", "hodina", "den", "mesic"]
Povodi = Literal["2-01", "2-02", "2-03", "2-04"]

router = APIRouter(prefix="/api")


# Spojení s databází pro jeden požadavek. FastAPI funkci zavolá před funkcí adresy
# (Depends níž), předá jí spojení a po odeslání odpovědi ho tady zavře.
def spojeni_s_databazi(request: Request):
    spojeni = dotazy.otevri_pro_cteni(request.app.state.databaze)
    try:
        yield spojeni
    finally:
        spojeni.close()


Spojeni = Annotated[sqlite3.Connection, Depends(spojeni_s_databazi)]

# Parametry, které se opakují u více adres.
OznaceniStanice = Annotated[str, Path(
    description="identifikátor WIGOS (0-203-1-294000) nebo číslo stanice ČHMÚ (294000)")]
ParametrOd = Annotated[str | None, Query(
    description="začátek včetně: 2026-10-11, 2026-10-11T12:00 nebo 2026-10-11T12:00:00Z "
                "(bez posunu = UTC; posun +02:00 v adrese jako %2B02:00). Chybí-li, výchozí "
                "délka před koncem: týden u desetiminutových dat, u řad jen s průměry delší.")]
ParametrDo = Annotated[str | None, Query(
    description="konec včetně; samotné datum znamená celý ten den. Chybí-li, poslední hodnota.")]
ParametrKrok = Annotated[Krok, Query(
    description="auto = podle délky období (do 10 dní puvodni, do 90 dní hodina, do 5 let den, "
                "jinak mesic); když hrubší krok začíná v období dřív (třeba přes Nový rok), "
                "vezme hrubší. puvodni = jak bylo měřeno.")]
ParametrVelicina = Annotated[Velicina, Query(
    description="H = vodní stav (cm), Q = průtok (m3/s), T = teplota vody (°C)")]
ParametrVelicinaPredpovedi = Annotated[VelicinaPredpovedi, Query(
    description="H = vodní stav (cm), Q = průtok (m3/s)")]


def _stanice_nebo_404(spojeni, oznaceni: str) -> dict:
    stanice = dotazy.najdi_stanici(spojeni, oznaceni)
    if stanice is None:
        raise HTTPException(status_code=404, detail=f"stanice {oznaceni} v databázi není")
    return stanice


# ---------------------------------------------------------------------------
# Adresy
# ---------------------------------------------------------------------------

@router.get("/info", tags=["přehled"], summary="Stav dat a číselníky pro web")
def info(spojeni: Spojeni):
    vysledek = dotazy.info(spojeni)
    vysledek.update(
        verze_api=VERZE,
        zdroj_dat=export.ZDROJ_DAT,
        cas_serveru=dotazy.na_text(datetime.now(timezone.utc)),
    )
    return vysledek


@router.get("/ukazatele", tags=["přehled"], summary="Číselník ukazatelů ČHMÚ v databázi")
def ukazatele(spojeni: Spojeni):
    return dotazy.ukazatele(spojeni)


@router.get("/stanice", tags=["stanice"],
            summary="Stanice zájmového území s aktuálním stavem (GeoJSON pro mapu)")
def stanice(spojeni: Spojeni,
            povodi: Annotated[Povodi | None, Query(description="jen jedno povodí II. řádu")] = None):
    prvky = []
    for s in dotazy.seznam_stanic(spojeni, povodi):
        vlastnosti = {k: v for k, v in s.items() if k not in ("lat", "lon", "aktualni")}
        vlastnosti.update(s["aktualni"])
        # GeoJSON píše souřadnice v pořadí délka, šířka (RFC 7946)
        geometrie = None
        if s["lat"] is not None and s["lon"] is not None:
            geometrie = {"type": "Point", "coordinates": [s["lon"], s["lat"]]}
        prvky.append({"type": "Feature", "id": s["id"], "geometry": geometrie, "properties": vlastnosti})
    return {"type": "FeatureCollection", "features": prvky}


@router.get("/predpovedi", tags=["přehled"],
            summary="Poslední běh předpovědi ČHMÚ u všech stanic území: nejvyšší hodnota a stav")
def predpovedi_uzemi(spojeni: Spojeni):
    return dotazy.prehled_predpovedi(spojeni)


@router.get("/analyza/povodi", tags=["analýza"],
            summary="Průtok za posledních N dní proti dlouhodobému průměru ČHMÚ, všechny stanice území")
def analyza_povodi(spojeni: Spojeni, dni: Annotated[int, Query(
        ge=7, le=365, description="kolik dní do posledního měření v území")] = analyza.DNI_POVODI):
    return analyza.povodi_proti_normalu(spojeni, dni)


@router.get("/stanice/{stanice_id}", tags=["stanice"],
            summary="Detail stanice: limity, aktuální stav, dostupné řady")
def detail_stanice(stanice_id: OznaceniStanice, spojeni: Spojeni):
    detail = dotazy.detail_stanice(spojeni, stanice_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"stanice {stanice_id} v databázi není")
    return detail


@router.get("/stanice/{stanice_id}/rada", tags=["data"], summary="Časová řada pro graf")
def rada(stanice_id: OznaceniStanice, spojeni: Spojeni, velicina: ParametrVelicina = "H",
         od: ParametrOd = None, do: ParametrDo = None, krok: ParametrKrok = "auto"):
    s = _stanice_nebo_404(spojeni, stanice_id)
    return dotazy.rada(spojeni, s["id"], velicina, od, do, krok)


@router.get("/stanice/{stanice_id}/predpoved", tags=["data"],
            summary="Předpověď ČHMÚ (bez počátku poslední běh)")
def predpoved(stanice_id: OznaceniStanice, spojeni: Spojeni, velicina: ParametrVelicinaPredpovedi = "H",
              pocatek: Annotated[str | None, Query(
                  description="počátek běhu (čas jeho první hodnoty), např. 2026-10-18T05:00:00Z")] = None):
    s = _stanice_nebo_404(spojeni, stanice_id)
    vysledek = dotazy.predpoved(spojeni, s["id"], velicina, pocatek)
    if vysledek is None:
        raise HTTPException(status_code=404, detail=f"běh předpovědi s počátkem {pocatek} u stanice není")
    return vysledek


@router.get("/stanice/{stanice_id}/predpovedi", tags=["data"],
            summary="Seznam běhů předpovědi, nejnovější první")
def predpovedi(stanice_id: OznaceniStanice, spojeni: Spojeni, velicina: ParametrVelicinaPredpovedi = "H",
               pocet: Annotated[int, Query(ge=1, le=1000, description="kolik běhů nejvýš")] = 50):
    s = _stanice_nebo_404(spojeni, stanice_id)
    return dotazy.pocatky_predpovedi(spojeni, s["id"], velicina, pocet)


@router.get("/stanice/{stanice_id}/behy", tags=["data"],
            summary="Víc běhů předpovědi i s hodnotami (srovnání v grafu)")
def behy(stanice_id: OznaceniStanice, spojeni: Spojeni, velicina: ParametrVelicinaPredpovedi = "H",
         od: Annotated[str | None, Query(description="nejstarší počátek běhu, včetně")] = None,
         do: Annotated[str | None, Query(description="nejnovější počátek běhu, včetně; "
                                                     "samotné datum = celý den")] = None,
         pocet: Annotated[int, Query(ge=1, le=100, description="nejvýš tolik nejnovějších běhů z okna")] = 20):
    s = _stanice_nebo_404(spojeni, stanice_id)
    return dotazy.behy(spojeni, s["id"], velicina, od, do, pocet)


@router.get("/stanice/{stanice_id}/presnost", tags=["data"],
            summary="Přesnost předpovědí ČHMÚ podle předstihu, se srovnáním se setrvalým stavem")
def presnost(stanice_id: OznaceniStanice, spojeni: Spojeni, velicina: ParametrVelicinaPredpovedi = "H",
             od: Annotated[str | None, Query(description="jen běhy s počátkem od, včetně")] = None,
             do: Annotated[str | None, Query(description="jen běhy s počátkem do, včetně")] = None):
    s = _stanice_nebo_404(spojeni, stanice_id)
    return dotazy.presnost(spojeni, s["id"], velicina, od, do)


@router.get("/stanice/{stanice_id}/merna-krivka", tags=["stanice"],
            summary="Platná měrná křivka stanice (vodní stav -> průtok)")
def merna_krivka(stanice_id: OznaceniStanice, spojeni: Spojeni):
    s = _stanice_nebo_404(spojeni, stanice_id)
    return dotazy.merna_krivka(spojeni, s["id"])


@router.get("/stanice/{stanice_id}/analyza", tags=["analýza"],
            summary="Dlouhodobá analýza stanice z denních průměrů: úplnost, čísla, měsíce, roky, extrémy")
def analyza_stanice(stanice_id: OznaceniStanice, spojeni: Spojeni, velicina: Annotated[Velicina | None, Query(
        description="H, Q nebo T; bez ní průtok, když ho stanice má, jinak vodní stav")] = None):
    s = _stanice_nebo_404(spojeni, stanice_id)
    return analyza.analyza_stanice(spojeni, s, velicina)


@router.get("/stanice/{stanice_id}/export", tags=["data"],
            summary="Stažení řady jako CSV (pro programy) nebo XLSX (pro Excel)")
def export_rady(stanice_id: OznaceniStanice, request: Request, spojeni: Spojeni,
                velicina: ParametrVelicina = "H", od: ParametrOd = None, do: ParametrDo = None,
                krok: ParametrKrok = "auto",
                format_souboru: Annotated[Literal["csv", "xlsx"], Query(
                    alias="format", description="csv = čárka a desetinná tečka, UTF-8; xlsx = Excel")] = "csv",
                jazyk: Annotated[Literal["cs", "en"], Query(
                    description="jazyk záhlaví a listu s informacemi (stránka posílá svůj)")] = "cs"):
    s = _stanice_nebo_404(spojeni, stanice_id)
    try:
        uloha = _proces_exportu().submit(export.vytvor, request.app.state.databaze, s, velicina, od, do,
                                         krok, format_souboru, MAX_RADKU_EXPORTU, jazyk)
        obsah, typ, jmeno = uloha.result()      # vlákno čeká, procesor pracuje v druhém procesu
    except BrokenProcessPool:
        _zrus_proces_exportu()
        raise HTTPException(status_code=500, detail="proces pro export nejde spustit nebo spadl; API spouštějte "
                                                    "příkazem python -m backend.api a export zkuste znovu") from None
    return Response(content=obsah, media_type=typ,
                    headers={"Content-Disposition": f'attachment; filename="{jmeno}"'})


# ---------------------------------------------------------------------------
# Proces pro export
# ---------------------------------------------------------------------------

# Jeden pracovní proces stačí, víc exportů naráz čeká ve frontě. Vzniká až s prvním
# exportem a skončí s programem. „spawn“ = nový čistý Python (jinak to na Windows ani nejde).
_proces = None
_zamek_procesu = threading.Lock()


def _proces_exportu() -> ProcessPoolExecutor:
    global _proces
    with _zamek_procesu:                       # dva první exporty naráz nesmí založit dva procesy
        if _proces is None:
            _proces = ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn"),
                                          initializer=_bez_ctrl_c)
        return _proces


def _zrus_proces_exportu() -> None:
    global _proces
    with _zamek_procesu:
        if _proces is not None:
            _proces.shutdown(wait=False)
            _proces = None


# Ctrl+C v terminálu dostane i pracovní proces. Ukončení řídí server, proces jen
# počká, až ho server zavře (jinak by vypsal zbytečnou chybu KeyboardInterrupt).
def _bez_ctrl_c() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)


# ---------------------------------------------------------------------------
# Aplikace
# ---------------------------------------------------------------------------

def _chyba_parametru(request: Request, chyba: Exception) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(chyba)})


def _databaze_nedostupna(request: Request, chyba: Exception) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(chyba)})


def _chyba_exportu(request: Request, chyba: Exception) -> JSONResponse:
    return JSONResponse(status_code=500, content={"detail": str(chyba)})


def _na_dokumentaci():
    return RedirectResponse("/docs")


# Soubory stránky s hlavičkou Cache-Control: no-cache: prohlížeč se před každým použitím zeptá,
# jestli se soubor nezměnil (nezměněný = krátká odpověď 304). Bez ní by po nahrání nové verze
# mohl ještě den používat staré skripty z mezipaměti, třeba napůl staré a napůl nové.
class SouboryStranky(StaticFiles):
    def file_response(self, *args, **kwargs) -> Response:
        odpoved = super().file_response(*args, **kwargs)
        odpoved.headers["Cache-Control"] = "no-cache"
        return odpoved


# Aplikace jako funkce: testy si vytvoří vlastní s pokusnou databází.
def vytvor_aplikaci(databaze: str = db.VYCHOZI_DATABAZE, frontend: str | None = "frontend") -> FastAPI:
    app = FastAPI(title="Hydrologická data povodí Odry", version=VERZE, description=POPIS_API)
    app.state.databaze = databaze

    app.add_middleware(GZipMiddleware, minimum_size=1000)     # větší odpovědi komprimovat
    # Stránka spuštěná odjinud (jiný port, soubor z disku) smí API číst. Data jsou veřejná
    # a API jen čte, proto stačí povolit GET z libovolného původu.
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET"],
                       expose_headers=["Content-Disposition"])
    app.add_exception_handler(dotazy.ChybaParametru, _chyba_parametru)
    app.add_exception_handler(dotazy.DatabazeNedostupna, _databaze_nedostupna)
    app.add_exception_handler(export.ChybaExportu, _chyba_exportu)
    app.include_router(router)

    # Stránka (složka frontend) běží na stejné adrese jako API. Musí být až za adresami API,
    # jinak by „/“ zachytilo i je.
    if frontend and os.path.isfile(os.path.join(frontend, "index.html")):
        # Windows bere typy souborů z registru, kde u .js bývá text/plain; moduly JavaScriptu
        # s takovým typem prohlížeč odmítne spustit. Proto typy souborů stránky napevno.
        for typ, pripona in (("text/javascript", ".js"), ("text/css", ".css"), ("font/woff2", ".woff2"),
                             ("application/geo+json", ".geojson")):
            mimetypes.add_type(typ, pripona)
        app.mount("/", SouboryStranky(directory=frontend, html=True), name="frontend")
    else:
        app.add_api_route("/", _na_dokumentaci, include_in_schema=False)
    return app


app = vytvor_aplikaci()        # pro spuštění přes „uvicorn backend.api:app“


def main(argumenty: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Spustí webové API platformy.")
    parser.add_argument("--databaze", default=db.VYCHOZI_DATABAZE, help="cesta k databázi")
    parser.add_argument("--host", default="127.0.0.1",
                        help="127.0.0.1 = jen tento počítač; 0.0.0.0 = i ostatní v síti")
    parser.add_argument("--port", type=int, default=8000)
    volby = parser.parse_args(argumenty)

    import uvicorn                                 # server; testy ho nepotřebují

    if not os.path.isfile(volby.databaze):
        print(f"UPOZORNĚNÍ: databáze {volby.databaze} neexistuje, API bude odpovídat chybou 503.")
    adresa = f"http://{'127.0.0.1' if volby.host == '0.0.0.0' else volby.host}:{volby.port}"
    print(f"stránka: {adresa}/   dokumentace API: {adresa}/docs   ukončení: Ctrl+C")
    uvicorn.run(vytvor_aplikaci(volby.databaze), host=volby.host, port=volby.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
