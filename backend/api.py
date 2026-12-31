# Webové API nad SQLite databází (jen čte, data plní backend/pipeline/run.py).
# Spuštění: python -m backend.api  (dokumentace běží na /docs)

import argparse
import asyncio
import logging
import mimetypes
import multiprocessing
import os
import signal
import sqlite3
import sys
import threading
import weakref
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from backend import analyza, db, dotazy, export

log = logging.getLogger(__name__)

VERZE = "1.4"
MAX_RADKU_EXPORTU = 1_000_000        # limit listu v Excelu je 1 048 576
MAX_SOUBEZNYCH_EXPORTU = 4
LIMIT_EXPORTU_S = 120

POPIS_API = """
Data o vodních stavech, průtocích a teplotě vody na stanicích povodí Odry v Česku (ČHMÚ) a v Polsku (IMGW-PIB).

* Všechny časy jsou v **UTC** (`2026-10-18T15:10:00Z`). Na místní čas je převádí až prohlížeč.
* Českou stanici jde zadat identifikátorem WIGOS (`0-203-1-294000`) i číslem ČHMÚ (`294000`), polskou
  číslem IMGW (`149180020`) nebo identifikátorem `IMGW-149180020`.
* Chybný parametr vrací chybu 422, neznámá stanice 404, nedostupná databáze 503.

Zdroje dat: Český hydrometeorologický ústav (ČHMÚ), licence CC BY 4.0. Źródłem pochodzenia danych jest
Instytut Meteorologii i Gospodarki Wodnej – Państwowy Instytut Badawczy. Dane Instytutu Meteorologii
i Gospodarki Wodnej – Państwowego Instytutu Badawczego zostały przetworzone.
"""

Velicina = Literal["H", "Q", "T"]
VelicinaPredpovedi = Literal["H", "Q"]
Krok = Literal["auto", "puvodni", "hodina", "den", "mesic"]
Zdroj = Literal["chmu", "imgw"]
VZOR_POVODI = r"^(2-0[1-4]|PL-(0[1-9]|1[0-6]))$"

router = APIRouter(prefix="/api")


def spojeni_s_databazi(request: Request):
    spojeni = dotazy.otevri_pro_cteni(request.app.state.databaze)
    try:
        yield spojeni
    finally:
        spojeni.close()


Spojeni = Annotated[sqlite3.Connection, Depends(spojeni_s_databazi)]

OznaceniStanice = Annotated[str, Path(
    description="identifikátor WIGOS (0-203-1-294000), číslo stanice ČHMÚ (294000) nebo IMGW (149180020)")]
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


# Endpointy API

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
            povodi: Annotated[str | None, Query(
                pattern=VZOR_POVODI, description="jen jedno povodí: české II. řádu (2-01 až 2-04) nebo polské "
                                                 "dílčí povodí Odry (PL-01 až PL-16)")] = None,
            zdroj: Annotated[Zdroj | None, Query(
                description="jen stanice ČHMÚ (chmu) nebo IMGW (imgw); bez něj obě")] = None):
    prvky = []
    for s in dotazy.seznam_stanic(spojeni, povodi, zdroj):
        vlastnosti = {k: v for k, v in s.items() if k not in ("lat", "lon", "aktualni")}
        vlastnosti.update(s["aktualni"])
        # GeoJSON bere souřadnice v pořadí [lon, lat]
        geometrie = None
        if s["lat"] is not None and s["lon"] is not None:
            geometrie = {"type": "Point", "coordinates": [s["lon"], s["lat"]]}
        prvky.append({"type": "Feature", "id": s["id"], "geometry": geometrie, "properties": vlastnosti})
    return {"type": "FeatureCollection", "features": prvky}


@router.get("/predpovedi", tags=["přehled"],
            summary="Poslední běh předpovědi ČHMÚ a IMGW u všech stanic území: nejvyšší hodnota a stav")
def predpovedi_uzemi(spojeni: Spojeni, zdroj: Annotated[Zdroj | None, Query(
        description="jen předpovědi ČHMÚ (chmu, po hodinách) nebo IMGW (imgw, jedna hodnota na den, 6:00 UTC), "
                    "bez něj obě")] = None):
    return dotazy.prehled_predpovedi(spojeni, zdroj)


@router.get("/predpovedi/presnost", tags=["přehled"],
            summary="Přesnost předpovědí vodního stavu ČHMÚ a IMGW u všech stanic území, 24, 48 a 72 hodin předem")
def presnost_uzemi(spojeni: Spojeni, dni: Annotated[int, Query(
        ge=7, le=3653, description="kolik dní do posledního běhu předpovědi")] = dotazy.DNI_PRESNOSTI):
    return dotazy.presnost_uzemi(spojeni, dni)


@router.get("/vystrahy", tags=["přehled"],
            summary="Platné hydrologické výstrahy IMGW pro povodí Odry (povodně, prudké vzestupy hladin a sucho)")
def vystrahy(spojeni: Spojeni):
    return dotazy.vystrahy(spojeni, datetime.now(timezone.utc))


@router.get("/analyza/povodi", tags=["analýza"],
            summary="Průtok za posledních N dní proti dlouhodobému měsíčnímu průměru, všechny stanice území")
def analyza_povodi(spojeni: Spojeni, dni: Annotated[int, Query(
        ge=1, le=365, description="kolik dní do posledního měření v území")] = analyza.DNI_POVODI,
        zdroj: Annotated[Zdroj, Query(description="české stanice s normály ČHMÚ (chmu), nebo polské s normály "
                                                  "z měsíčních průměrů IMGW za 1991–2020 (imgw)")] = "chmu"):
    return analyza.povodi_proti_normalu(spojeni, dni, zdroj)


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
            summary="Předpověď ČHMÚ nebo IMGW (bez počátku poslední běh)")
def predpoved(stanice_id: OznaceniStanice, spojeni: Spojeni, velicina: ParametrVelicinaPredpovedi = "H",
              pocatek: Annotated[str | None, Query(
                  description="počátek běhu, např. 2026-10-18T05:00:00Z (u ČHMÚ čas první hodnoty, u IMGW 6:00 UTC "
                              "dne komunikátu)")] = None):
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
            summary="Přesnost předpovědí ČHMÚ nebo IMGW podle předstihu, se srovnáním se setrvalým stavem")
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


@router.get("/stanice/{stanice_id}/ledove-jevy", tags=["data"],
            summary="Ledové jevy a zarůstání koryta polské stanice: souhrn po zimách a dny jednoho roku (IMGW)")
def ledove_jevy(stanice_id: OznaceniStanice, spojeni: Spojeni, rok: Annotated[int | None, Query(
        ge=1900, le=2200, description="hydrologický rok (2025 = 1. 11. 2024 až 31. 10. 2025); bez něj poslední "
                                      "zima s ledem")] = None):
    s = _stanice_nebo_404(spojeni, stanice_id)
    return dotazy.ledove_jevy(spojeni, s["id"], rok)


@router.get("/stanice/{stanice_id}/export", tags=["data"],
            summary="Stažení řady jako CSV (pro programy) nebo XLSX (pro Excel)")
async def export_rady(stanice_id: OznaceniStanice, request: Request,
                      velicina: ParametrVelicina = "H", od: ParametrOd = None, do: ParametrDo = None,
                      krok: ParametrKrok = "auto",
                      format_souboru: Annotated[Literal["csv", "xlsx"], Query(
                          alias="format", description="csv = čárka a desetinná tečka, UTF-8; xlsx = Excel")] = "csv",
                      jazyk: Annotated[Literal["cs", "en"], Query(
                          description="jazyk záhlaví a listu s informacemi (stránka posílá svůj)")] = "cs"):
    # kontrola parametrů a vyhledání stanice bez držení otevřené čtecí transakce po dobu běhu exportu
    od_cas = dotazy.precti_cas(od, "od") if od is not None else None
    do_cas = dotazy.precti_cas(do, "do", konec_dne=True) if do is not None else None
    if od_cas and do_cas and od_cas > do_cas:
        raise dotazy.ChybaParametru("od musí být dřív než do")
    spojeni = dotazy.otevri_pro_cteni(request.app.state.databaze)
    try:
        s = _stanice_nebo_404(spojeni, stanice_id)
    finally:
        spojeni.close()

    async with _semafor_exportu():
        pool, uloha = _odesli_export(export.vytvor, request.app.state.databaze, s, velicina, od, do,
                                     krok, format_souboru, MAX_RADKU_EXPORTU, jazyk)
        try:
            obsah, typ, jmeno = await asyncio.wait_for(asyncio.wrap_future(uloha), timeout=LIMIT_EXPORTU_S)
        except asyncio.TimeoutError:
            uloha.cancel()
            raise HTTPException(status_code=504,
                                detail="export trval příliš dlouho; zvolte kratší období nebo delší krok") from None
        except BrokenProcessPool:
            _zrus_proces_exportu(pool)
            raise HTTPException(status_code=500, detail="proces pro export nejde spustit nebo spadl; API spouštějte "
                                                        "příkazem python -m backend.api a export zkuste znovu") from None
    return Response(content=obsah, media_type=typ,
                    headers={"Content-Disposition": f'attachment; filename="{jmeno}"'})


# Worker pro exporty (vznikne až při prvním exportu, aby se zbytečně nespouštěl při startu)
_proces = None
_zamek_procesu = threading.Lock()
_semafory_exportu: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def _semafor_exportu() -> asyncio.Semaphore:
    smycka = asyncio.get_running_loop()
    semafor = _semafory_exportu.get(smycka)
    if semafor is None:
        semafor = asyncio.Semaphore(MAX_SOUBEZNYCH_EXPORTU)
        _semafory_exportu[smycka] = semafor
    return semafor


def _odesli_export(*args):
    global _proces
    with _zamek_procesu:
        if _proces is None:
            _proces = ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn"),
                                          initializer=_bez_ctrl_c)
        pool = _proces
        return pool, pool.submit(*args)


def _zrus_proces_exportu(jen_pool=None) -> None:
    global _proces
    with _zamek_procesu:
        if _proces is not None and (jen_pool is None or _proces is jen_pool):
            _proces.shutdown(wait=False)
            _proces = None


# worker ignoruje Ctrl+C, ukončení řídí hlavní server
def _bez_ctrl_c() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)


# Sestavení FastAPI aplikace

def _chyba_parametru(request: Request, chyba: Exception) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(chyba)})


def _databaze_nedostupna(request: Request, chyba: Exception) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(chyba)})


def _chyba_databaze(request: Request, chyba: Exception) -> JSONResponse:
    log.error("chyba databáze při %s: %s", request.url.path, chyba)
    return JSONResponse(status_code=503, content={"detail": "databáze je dočasně nedostupná nebo ji nejde přečíst"})


def _chyba_exportu(request: Request, chyba: Exception) -> JSONResponse:
    return JSONResponse(status_code=500, content={"detail": str(chyba)})


def _na_dokumentaci():
    return RedirectResponse("/docs")


@asynccontextmanager
async def _zivotnost(_app: FastAPI):
    try:
        yield
    finally:
        _zrus_proces_exportu()


# no-cache u statických souborů, ať prohlížeč po změně kódu nenačítá staré JS/CSS
class SouboryStranky(StaticFiles):
    def file_response(self, *args, **kwargs) -> Response:
        odpoved = super().file_response(*args, **kwargs)
        odpoved.headers["Cache-Control"] = "no-cache"
        return odpoved


def vytvor_aplikaci(databaze: str = db.VYCHOZI_DATABAZE, frontend: str | None = "frontend") -> FastAPI:
    app = FastAPI(title="Hydrologická data povodí Odry", version=VERZE, description=POPIS_API, lifespan=_zivotnost)
    app.state.databaze = databaze

    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET"],
                       expose_headers=["Content-Disposition"])
    app.add_exception_handler(dotazy.ChybaParametru, _chyba_parametru)
    app.add_exception_handler(dotazy.DatabazeNedostupna, _databaze_nedostupna)
    app.add_exception_handler(sqlite3.Error, _chyba_databaze)
    app.add_exception_handler(export.ChybaExportu, _chyba_exportu)
    app.include_router(router)

    # frontend až za API routerem, jinak by "/" sežralo i /api/...
    if frontend and os.path.isfile(os.path.join(frontend, "index.html")):
        # Windows registry občas vrací pro .js text/plain a ES moduly pak v prohlížeči nejdou
        for typ, pripona in (("text/javascript", ".js"), ("text/css", ".css"), ("font/woff2", ".woff2"),
                             ("application/geo+json", ".geojson")):
            mimetypes.add_type(typ, pripona)
        app.mount("/", SouboryStranky(directory=frontend, html=True), name="frontend")
    else:
        app.add_api_route("/", _na_dokumentaci, include_in_schema=False)
    return app


app = vytvor_aplikaci()


def main(argumenty: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Spustí webové API platformy.")
    parser.add_argument("--databaze", default=db.VYCHOZI_DATABAZE, help="cesta k databázi")
    parser.add_argument("--host", default="127.0.0.1",
                        help="127.0.0.1 = jen tento počítač; 0.0.0.0 = i ostatní v síti")
    parser.add_argument("--port", type=int, default=8000)
    volby = parser.parse_args(argumenty)

    import uvicorn

    if not os.path.isfile(volby.databaze):
        print(f"UPOZORNĚNÍ: databáze {volby.databaze} neexistuje, API bude odpovídat chybou 503.")
    adresa = f"http://{'127.0.0.1' if volby.host == '0.0.0.0' else volby.host}:{volby.port}"
    print(f"stránka: {adresa}/   dokumentace API: {adresa}/docs   ukončení: Ctrl+C")
    uvicorn.run(vytvor_aplikaci(volby.databaze), host=volby.host, port=volby.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
