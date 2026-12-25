"""Lokální mock server otevřených dat ČHMÚ pro testy stahování.

Běží v samostatném vlákně na 127.0.0.1 (náhodný port) a napodobuje chování
serveru ČHMÚ: Last-Modified / 304 Not Modified, nginx výpisy složek ("Index of")
a 404. Navíc umožňuje pro konkrétní cesty injektovat chyby (500, 503, 403,
pád spojení, zpoždění, HTML místo JSONu, zkrácený nebo rozbitý gzip).
S předponou /api/data/hydro/ poslouží i jako API IMGW (celý seznam stanic je soubor s cestou "").
"""

import email.utils
import gzip
import http.server
import json
import threading
import time
from datetime import datetime, timezone
from unittest import mock

from backend.pipeline import imgw_komunikat, imgw_vystrahy

MESICE = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
VYCHOZI_CAS = datetime(2026, 10, 10, 0, 20, 7, tzinfo=timezone.utc)


# kolo v testu nestahuje výstrahy a komunikáty IMGW, zkouší je test_imgw_predpovedi.py
def bez_predpovedi_imgw(test) -> None:
    for modul in (imgw_vystrahy, imgw_komunikat):
        zaplata = mock.patch.object(modul, "krok")
        zaplata.start()
        test.addCleanup(zaplata.stop)


class ServerCHMU:

    def __init__(self, predpona: str = "/hydrology/"):
        self.predpona = predpona
        self.soubory = {}  # cesta -> (bytes, mtime)
        self.poruchy = {}  # cesta -> fronta poruch pro další dotazy
        self.dotazy = []   # (cesta, hlavičky)
        self.zabalit = False
        self.ignorovat_zmenu = False
        self.zamek = threading.Lock()
        self._server = None
        self._vlakno = None

    # Obsah

    def pridej(self, cesta: str, obsah, cas: datetime = VYCHOZI_CAS) -> None:
        if isinstance(obsah, (dict, list)):
            obsah = json.dumps(obsah, ensure_ascii=False).encode("utf-8")
        elif isinstance(obsah, str):
            obsah = obsah.encode("utf-8")
        with self.zamek:
            self.soubory[cesta] = (obsah, cas.replace(microsecond=0))

    def odeber(self, cesta: str) -> None:
        with self.zamek:
            self.soubory.pop(cesta, None)

    def porucha(self, cesta: str, *poruchy: str) -> None:
        """Naplánuje poruchy pro další dotazy na cestu: 500, 503, 403, spadni, pomalu, nejson, zkrat, rozbity_gzip."""
        with self.zamek:
            self.poruchy.setdefault(cesta, []).extend(poruchy)

    def pocet_dotazu(self, cesta: str) -> int:
        return sum(1 for c, _ in self.dotazy if c == cesta)

    # Běh serveru

    @property
    def adresa(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}{self.predpona}"

    def start(self) -> None:
        server_chmu = self

        class Obsluha(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                server_chmu._obsluz(self)

            def log_message(self, *args):
                pass

        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, client_address):
                pass  # klient mohl spojení ukončit dřív (test timeoutu)

        self._server = Server(("127.0.0.1", 0), Obsluha)
        self._vlakno = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05},
                                        daemon=True)
        self._vlakno.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._vlakno.join()

    # Obsluha dotazů

    def _obsluz(self, obsluha) -> None:
        cesta = obsluha.path.split("?", 1)[0]
        if not cesta.startswith(self.predpona):
            obsluha.send_error(404)
            return
        cesta = cesta[len(self.predpona):]
        with self.zamek:
            self.dotazy.append((cesta, dict(obsluha.headers)))
            fronta = self.poruchy.get(cesta)
            porucha = fronta.pop(0) if fronta else None
            soubor = self.soubory.get(cesta)
            # soubor přidaný přímo na cestu složky (API IMGW) má přednost před výpisem
            vypis = self._vypis(cesta) if (cesta.endswith("/") or cesta == "") and soubor is None else None

        if porucha in ("500", "503", "403"):
            obsluha.send_response(int(porucha))
            if porucha == "503":
                obsluha.send_header("Retry-After", "7")
            obsluha.send_header("Content-Length", "0")
            obsluha.end_headers()
            return
        if porucha == "spadni":
            obsluha.close_connection = True
            return
        if porucha == "pomalu":
            time.sleep(1.0)
        if porucha == "nejson":
            self._posli(obsluha, b"<html><body>Server je pretizeny</body></html>", None)
            return

        if vypis is not None:
            if vypis is False:
                obsluha.send_error(404)
            else:
                self._posli(obsluha, vypis.encode("utf-8"), None, typ="text/html")
            return
        if soubor is None:
            obsluha.send_error(404)
            return
        obsah, cas = soubor
        hlavicka_casu = email.utils.format_datetime(cas, usegmt=True)
        if obsluha.headers.get("If-Modified-Since") == hlavicka_casu and not self.ignorovat_zmenu:
            obsluha.send_response(304)
            obsluha.end_headers()
            return
        self._posli(obsluha, obsah, hlavicka_casu, zkrat=(porucha == "zkrat"),
                    rozbity_gzip=(porucha == "rozbity_gzip"))

    def _posli(self, obsluha, obsah: bytes, posledni_zmena, typ="application/json",
               zkrat=False, rozbity_gzip=False) -> None:
        zabalit = self.zabalit and "gzip" in obsluha.headers.get("Accept-Encoding", "")
        if zabalit:
            obsah = gzip.compress(obsah)
        obsluha.send_response(200)
        obsluha.send_header("Content-Type", typ)
        if zabalit or rozbity_gzip:
            obsluha.send_header("Content-Encoding", "gzip")
        if posledni_zmena:
            obsluha.send_header("Last-Modified", posledni_zmena)
        obsluha.send_header("Content-Length", str(len(obsah) + (100 if zkrat else 0)))
        obsluha.end_headers()
        obsluha.wfile.write(obsah)

    def _vypis(self, slozka: str):
        # nginx "Index of" výpis složky, False znamená neexistující složka
        soubory, podslozky = {}, {}
        for cesta, (obsah, cas) in self.soubory.items():
            if not cesta.startswith(slozka):
                continue
            zbytek = cesta[len(slozka):]
            if "/" in zbytek:
                jmeno = zbytek.split("/", 1)[0] + "/"
                podslozky[jmeno] = max(cas, podslozky.get(jmeno, cas))
            else:
                soubory[zbytek] = (cas, len(obsah))
        if not soubory and not podslozky:
            return False
        radky = [f'<html>\r\n<head><title>Index of {self.predpona}{slozka}</title></head>\r\n<body>\r\n'
                 f'<h1>Index of {self.predpona}{slozka}</h1><hr><pre><a href="../">../</a>']
        for jmeno, cas in sorted(podslozky.items()):
            radky.append(f'<a href="{jmeno}">{jmeno}</a>{" " * (51 - len(jmeno))}{_cas(cas)}{"-":>20}')
        for jmeno, (cas, velikost) in sorted(soubory.items()):
            radky.append(f'<a href="{jmeno}">{jmeno}</a>{" " * (51 - len(jmeno))}{_cas(cas)}{velikost:>20}')
        return "\r\n".join(radky) + "\r\n</pre><hr></body>\r\n</html>\r\n"


def _cas(cas: datetime) -> str:
    return f"{cas.day:02d}-{MESICE[cas.month - 1]}-{cas.year} {cas.hour:02d}:{cas.minute:02d}"
