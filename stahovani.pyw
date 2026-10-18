# Spouštěč stahování pro Plánovač úloh ve Windows. Dělá totéž co
# "python -m backend.pipeline.run" ve složce projektu; volby předává dál
# (pythonw.exe stahovani.pyw --historie).
#
# Proč zvláštní soubor:
#  - Plánovač spouští programy v C:\Windows\System32, kde by program nenašel
#    složku data (cesty jsou relativní). Spouštěč se proto nejdřív přesune
#    do složky, ve které sám leží.
#  - Přes pythonw.exe se neotevře okno terminálu. Co se dělo, je v logu
#    data\logs\stahovani-RRRR-MM.log.
#  - Bez terminálu by se ztratila chyba, která nastane dřív, než program
#    otevře svůj log. Ta jde do data\logs\spoustec-chyby.log (soubor vznikne,
#    jen když k tomu dojde).

import os
import runpy
import sys
from datetime import datetime

KOREN = os.path.dirname(os.path.abspath(__file__))


class ChybovyLog:
    # Náhrada sys.stderr, který pythonw.exe nemá. Python u něj používá jen write
    # a flush. Soubor se otevře až při prvním zápisu.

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


if sys.stderr is None:                                # pythonw.exe: terminál není
    sys.stderr = ChybovyLog(os.path.join(KOREN, "data", "logs", "spoustec-chyby.log"))
os.chdir(KOREN)
runpy.run_module("backend.pipeline.run", run_name="__main__", alter_sys=True)
