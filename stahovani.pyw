r"""
stahovani.pyw -- spouštěč stahování pro Plánovač úloh ve Windows.

Dělá totéž co příkaz  python -m backend.pipeline.run  napsaný ve složce
projektu. Zvláštní soubor je potřeba ze tří důvodů:

  1. Plánovač úloh spouští programy ve složce C:\Windows\System32. Tam by
     program nenašel složku data (cesty k datům jsou relativní, vůči složce,
     ve které program běží). Spouštěč se proto nejdřív přesune do složky
     projektu, té, ve které sám leží. Balíček backend Python najde i bez
     toho: složku spuštěného souboru prohledává vždy.
  2. Přípona .pyw: když ho spustí pythonw.exe, neotevře se černé okno
     terminálu. Stahování tak každou hodinu nevyskočí přes rozdělanou
     práci. Co se dělo, je v logu data\logs\stahovani-RRRR-MM.log.
  3. Bez okna terminálu by se ztratila chyba, která nastane dřív, než
     program otevře svůj log (třeba chybějící soubor programu). Takovou
     chybu spouštěč zapíše do data\logs\spoustec-chyby.log. Ten soubor
     vznikne, jen když se něco takového stane.

Volby se předávají dál, třeba:  pythonw.exe stahovani.pyw --historie
"""

import os
import runpy     # spustí modul tak, jako by byl spuštěný přes "python -m"
import sys
from datetime import datetime

KOREN = os.path.dirname(os.path.abspath(__file__))   # složka, ve které tenhle soubor leží


class ChybovyLog:
    """
    Náhrada za chybový výstup (sys.stderr), který pythonw.exe nemá. Umí jen
    to, co Python u chybového výstupu používá: write a flush. Soubor otevře
    až při prvním zápisu a nahoru napíše čas.
    """

    def __init__(self, cesta):
        self.cesta = cesta
        self.soubor = None

    def write(self, text):
        if self.soubor is None:
            os.makedirs(os.path.dirname(self.cesta), exist_ok=True)
            self.soubor = open(self.cesta, "a", encoding="utf-8")
            self.soubor.write(f"--- {datetime.now():%Y-%m-%d %H:%M:%S} ---\n")
        self.soubor.write(text)
        self.soubor.flush()
        return len(text)

    def flush(self):
        if self.soubor is not None:
            self.soubor.flush()


if sys.stderr is None:                                # spuštěno přes pythonw.exe: terminál není
    sys.stderr = ChybovyLog(os.path.join(KOREN, "data", "logs", "spoustec-chyby.log"))
os.chdir(KOREN)                                       # relativní cesty (data\...) teď vedou do projektu
runpy.run_module("backend.pipeline.run", run_name="__main__", alter_sys=True)
