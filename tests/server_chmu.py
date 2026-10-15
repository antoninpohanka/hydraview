"""
server_chmu.py -- napodobený server otevřených dat ČHMÚ pro testy stahování.

Testy stahování nesmí záviset na internetu ani na tom, co je zrovna na
skutečném serveru. Tenhle malý server běží na tomto počítači (adresa
127.0.0.1, port vybere systém) ve vlastním vlákně a chová se jako server
ČHMÚ v tom, na čem stahování záleží:

  - soubory posílá s hlavičkou Last-Modified,
  - na If-Modified-Since se stejným časem odpoví 304 (nezměněno),
    stejně jako nginx na skutečném serveru,
  - složku (adresa končí lomítkem) vypíše jako stránku "Index of …"
    ve stejném tvaru jako skutečný server,
  - neexistující soubor = 404.

Navíc umí poruchy, aby šlo vyzkoušet, jak se program zachová, když se
něco pokazí: chyba serveru, přerušené spojení, pomalá odpověď, obsah,
který není JSON, zkrácená odpověď.

Použití v testu:
    server = ServerCHMU()
    server.start()
    server.pridej("now/data/0-203-1-294000.json", {...})
    fetch.ADRESA = server.adresa            # program se ptá tohoto serveru
    ...
    server.stop()
"""

import email.utils
import gzip
import http.server
import json
import threading
import time
from datetime import datetime, timezone

MESICE = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
VYCHOZI_CAS = datetime(2026, 10, 10, 0, 20, 7, tzinfo=timezone.utc)


class ServerCHMU:
    """Napodobený server. Soubory i poruchy se nastavují z testu, server je čte při každém dotazu."""

    def __init__(self):
        self.soubory = {}          # "now/data/X.json" -> (bajty, čas změny)
        self.poruchy = {}          # "now/data/X.json" -> seznam poruch pro další dotazy
        self.dotazy = []           # každý dotaz: (cesta, slovník hlaviček)
        self.zabalit = False       # posílat obsah zabalený gzipem (když o to klient požádá)
        self.ignorovat_zmenu = False   # nevšímat si If-Modified-Since (posílat vždy celý soubor)
        self.zamek = threading.Lock()  # server běží v jiném vlákně než test
        self._server = None
        self._vlakno = None

    # --- obsah ---------------------------------------------------------------

    def pridej(self, cesta: str, obsah, cas: datetime = VYCHOZI_CAS) -> None:
        """Přidá nebo nahradí soubor. obsah: slovník (převede se na JSON), text nebo bajty."""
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
        """
        Nastaví poruchy pro příští dotazy na cestu, jednu na dotaz:
          "500", "503", "403"   odpověď s tímto kódem
          "spadni"              spojení se zavře bez odpovědi
          "pomalu"              odpověď přijde až za 1 s
          "nejson"              odpověď 200, ale s obsahem stránky HTML
          "zkrat"               odpověď je kratší, než hlásí Content-Length
          "rozbity_gzip"        hlavička říká gzip, obsah zabalený není
        """
        with self.zamek:
            self.poruchy.setdefault(cesta, []).extend(poruchy)

    def pocet_dotazu(self, cesta: str) -> int:
        """Kolikrát se klient ptal na cestu (bez /hydrology/ na začátku)."""
        return sum(1 for c, _ in self.dotazy if c == cesta)

    # --- běh -----------------------------------------------------------------

    @property
    def adresa(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}/hydrology/"

    def start(self) -> None:
        server_chmu = self

        class Obsluha(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                server_chmu._obsluz(self)

            def log_message(self, *args):        # bez výpisu každého dotazu do terminálu
                pass

        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, client_address):
                pass                               # klient odešel dřív (test na vypršení času)

        self._server = Server(("127.0.0.1", 0), Obsluha)
        # poll_interval: jak často server kontroluje, jestli má skončit (kratší = rychlejší stop)
        self._vlakno = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05},
                                        daemon=True)
        self._vlakno.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._vlakno.join()

    # --- obsluha jednoho dotazu ------------------------------------------------

    def _obsluz(self, obsluha) -> None:
        cesta = obsluha.path.split("?", 1)[0]
        if not cesta.startswith("/hydrology/"):
            obsluha.send_error(404)
            return
        cesta = cesta[len("/hydrology/"):]
        with self.zamek:
            self.dotazy.append((cesta, dict(obsluha.headers)))
            fronta = self.poruchy.get(cesta)
            porucha = fronta.pop(0) if fronta else None
            soubor = self.soubory.get(cesta)
            vypis = self._vypis(cesta) if cesta.endswith("/") or cesta == "" else None

        if porucha in ("500", "503", "403"):
            obsluha.send_response(int(porucha))
            if porucha == "503":
                obsluha.send_header("Retry-After", "7")
            obsluha.send_header("Content-Length", "0")
            obsluha.end_headers()
            return
        if porucha == "spadni":
            obsluha.close_connection = True
            return                                 # bez odpovědi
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
        """Stránka "Index of" pro složku jako na serveru ČHMÚ (nginx). False = složka neexistuje."""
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
        radky = [f'<html>\r\n<head><title>Index of /hydrology/{slozka}</title></head>\r\n<body>\r\n'
                 f'<h1>Index of /hydrology/{slozka}</h1><hr><pre><a href="../">../</a>']
        for jmeno, cas in sorted(podslozky.items()):
            radky.append(f'<a href="{jmeno}">{jmeno}</a>{" " * (51 - len(jmeno))}{_cas(cas)}{"-":>20}')
        for jmeno, (cas, velikost) in sorted(soubory.items()):
            radky.append(f'<a href="{jmeno}">{jmeno}</a>{" " * (51 - len(jmeno))}{_cas(cas)}{velikost:>20}')
        return "\r\n".join(radky) + "\r\n</pre><hr></body>\r\n</html>\r\n"


def _cas(cas: datetime) -> str:
    """Čas ve tvaru výpisu nginx: 06-Feb-2026 11:08."""
    return f"{cas.day:02d}-{MESICE[cas.month - 1]}-{cas.year} {cas.hour:02d}:{cas.minute:02d}"
