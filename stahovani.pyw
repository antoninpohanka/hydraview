# Spouštěč stahování pro Plánovač úloh na Windows (přes pythonw.exe bez okna konzole).
# Přepne pracovní adresář do složky projektu a spustí backend.pipeline.run.

import os
import runpy
import sys
from datetime import datetime

KOREN = os.path.dirname(os.path.abspath(__file__))


# Náhrada za chybějící stderr pod pythonw.exe, aby se neztratily chyby ještě před otevřením logu.
class ChybovyLog:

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


if sys.stderr is None:
    sys.stderr = ChybovyLog(os.path.join(KOREN, "data", "logs", "spoustec-chyby.log"))
os.chdir(KOREN)
runpy.run_module("backend.pipeline.run", run_name="__main__", alter_sys=True)
