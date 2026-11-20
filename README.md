# Hydrologická data povodí Odry

Webová platforma pro zpracování a vizualizaci hydrologických dat české části povodí řeky Odry.
Semestrální práce, VUT FEKT, 2026 (Antonín Pohanka; vedoucí Ing. Matěj Ištvánek, Ph.D.).

Program stahuje otevřená data Českého hydrometeorologického ústavu (ČHMÚ) pro stanice povodí
(83 podle vymezení ze 17. 9. 2026; stanici, která v povodí přibude později, připíše sám do
seznamu `data/stanice_povodi_odry.csv`), ukládá je do
databáze SQLite a ukazuje je na webové stránce ve třech záložkách. Mapa: stanice obarvené podle
stavu, grafy vodního stavu, průtoku a teploty vody, předpovědi ČHMÚ, dlouhodobé charakteristiky,
měrné křivky a export do CSV a Excelu. Přehled: stav celého povodí na jedné obrazovce. Analýza:
dlouhé řady stanice (úplnost, sezónnost, vývoj po letech, povodně a sucha, srovnání stanic).

```
opendata.chmi.cz ──▶ stahování (backend/pipeline) ──▶ data/hydro.sqlite ──▶ API (backend/api.py) ──▶ stránka (frontend)
```

Data: ČHMÚ, [opendata.chmi.cz](https://opendata.chmi.cz/hydrology/), licence CC BY 4.0.

## Co je potřeba

- **Python 3.10 nebo novější** (vyzkoušeno 3.10 až 3.14; přesné verze knihoven
  z `requirements-lock.txt` potřebují 3.12 nebo novější), z [python.org](https://www.python.org/downloads/).
- **Git**, kvůli stažení repozitáře.
- Prohlížeč (Firefox, Chrome, Edge).
- Internet: stahování z ČHMÚ a podklad mapy (OpenStreetMap).

## Spuštění na novém počítači

Příkazy jsou pro PowerShell ve Windows (v Antigravity: Terminal → New Terminal). Pro Linux a macOS
jsou rozdíly v poznámkách.

### 1. Repozitář

```powershell
git clone https://github.com/antoninpohanka/private-oder-hydrology.git
cd private-oder-hydrology
```

Repozitář je soukromý, Git se při prvním stažení zeptá na přihlášení ke GitHubu.

### 2. Virtuální prostředí a knihovny

Složka `.venv` v repozitáři není a být nemá: obsahuje Python a knihovny sestavené pro jeden
konkrétní počítač (cesty, verze Pythonu, operační systém) a má stovky MB. Na každém počítači se
proto založí nová a knihovny se do ní nainstalují podle seznamu `requirements.txt`:

```powershell
py -m venv .venv                         # nové prázdné prostředí ve složce projektu
.venv\Scripts\Activate.ps1               # zapnout ho (na začátku řádku se objeví (.venv))
python -m pip install -r requirements.txt
```

- Když PowerShell hlásí, že spouštění skriptů je zakázané (*running scripts is disabled*),
  povolte skripty pro svůj účet a zkuste to znovu: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.
- Prostředí se zapíná v každém novém terminálu znovu. Bez zapnutí jde psát rovnou
  `.venv\Scripts\python.exe` místo `python`.
- Linux a macOS: `python3 -m venv .venv` a `source .venv/bin/activate`.

**Stejné verze knihoven jako na původním počítači.** `requirements.txt` říká *které* knihovny,
ne *jaké verze*; nainstalují se nejnovější. Přesný seznam verzí, které fungují, vznikne na
počítači, kde program běží:

```powershell
python -m pip freeze | Set-Content -Encoding ascii requirements-lock.txt
```

Přesměrování `>` by ve Windows PowerShellu uložilo soubor v kódování UTF-16, se kterým git
zachází jako s binárním souborem. `pip freeze` vypíše všechno, co je v `.venv` nainstalované,
i knihovny přidané jen na zkoušku; ty je lepší předtím odinstalovat.

Soubor patří do gitu. Na novém počítači se pak místo `requirements.txt` instaluje
`python -m pip install -r requirements-lock.txt`.

### 3. Kontrola

```powershell
python -m unittest
```

Na konci má být `OK` (počet testů je ve výpisu nad tím). Testy nepotřebují internet ani data.
Testy určení povodí potřebují knihovnu geopandas; bez ní se přeskočí (`OK (skipped=…)`).

### 4. Data

Složka `data` v gitu není: databáze a stažené soubory mají dohromady stovky MB a jdou
kdykoli stáhnout znovu. Dvě možnosti:

**A. Přenést data z původního počítače** (rychlejší, zachová i ranní běhy předpovědí, které
už na serveru ČHMÚ nejsou). Na původním počítači zastavte stahování a API (Plánovač úloh:
`schtasks /Change /TN "Odra stahovani" /DISABLE`, API: Ctrl+C) a zkopírujte celou složku `data`
do nového projektu. Když nic neběží, databáze je celá v souboru `data\hydro.sqlite`.

**B. Stáhnout data znovu** ze serveru ČHMÚ:

```powershell
python -m backend.pipeline.load data-input          # katalog stanic, ze kterého vzniklo vymezení
python -m backend.pipeline.run --od 2026-01-01      # metadata, now a recent od 1. 1.
python -m backend.pipeline.run --historie           # historická data
```

Pro tuhle cestu musí být ve složce `data` výsledek vymezení povodí `stanice_povodi_odry.csv`.
`.gitignore` ho spolu s vrstvou rozvodnic `data\rozvodnice.geojson` do gitu pouští, takže po
stažení repozitáře na místě jsou. Kdyby seznam chyběl, jde ho vytvořit znovu:
`python vymez_povodi.py` (potřebuje `data-input\meta1.json` a vrstvu rozvodnic). Ranní běhy předpovědí z minulých dní se znovu stáhnout nedají.

Obě kola stahování trvají dlouho (historie trvala 16. 10. 2026 na původním počítači 32 minut).
Přerušit je jde kdykoli klávesami Ctrl+C a stejným příkazem pak navázat; co je staženo,
se znovu nestahuje.

### 5. Stránka

```powershell
python -m backend.api
```

V prohlížeči pak otevřete **http://127.0.0.1:8000/**. Dokumentace API je na
http://127.0.0.1:8000/docs. Server se ukončí klávesami Ctrl+C. Stahování a stránka můžou běžet
zároveň.

Stránka je česky; přepínač CZ | EN v liště ji přepne do angličtiny a prohlížeč si volbu
zapamatuje. Odkaz http://127.0.0.1:8000/?lang=en ji otevře anglicky rovnou, volbu neukládá.

### 6. Pravidelné stahování

Plánovač úloh je nastavení Windows, ne součást repozitáře; na novém počítači se úloha zakládá
znovu, s cestami k novému umístění projektu (cesta s mezerami musí být v uvozovkách):

```powershell
schtasks /Create /TN "Odra stahovani" /SC HOURLY /ST 00:35 /TR "<cesta k projektu>\.venv\Scripts\pythonw.exe <cesta k projektu>\stahovani.pyw" /F
```

Takto založenou úlohu Windows spouští jen při napájení ze sítě. Na notebooku, který má stahovat
i na baterii, se to vypíná ve vlastnostech úlohy na kartě Podmínky.

## Struktura

```
backend/
  api.py              webové API (FastAPI) a stránka na jedné adrese
  dotazy.py           čtení z databáze: stanice, stav, řady, předpovědi, charakteristiky
  analyza.py          analýza dlouhých řad a průtok v povodí proti dlouhodobému průměru
  export.py           export řady do CSV a XLSX
  db.py               databáze: tabulky, převod starší stavby, přehled (python -m backend.db)
  pipeline/
    fetch.py          stažení jednoho souboru ze serveru ČHMÚ
    parse.py          soubory ČHMÚ -> záznamy
    load.py           zápis do databáze
    run.py            jedno kolo stahování (python -m backend.pipeline.run)
    povodi.py         které stanice leží v povodí; kontrola nových stanic (python -m backend.pipeline.povodi)
frontend/             stránka: HTML, CSS, JavaScript bez sestavování, knihovny ve vendor/
tests/                testy (python -m unittest); frontend/testy.html testy stránky v prohlížeči
data-input/meta1.json katalog stanic ze 17. 9. 2026, ze kterého vzniklo vymezení
vymez_povodi.py       vymezení povodí (spouští se ručně, jednou; nové stanice pak přidává kolo stahování)
obrys_povodi.py       zjednodušený obrys povodí pro mapu (frontend/data/povodi.geojson)
stahovani.pyw         spouštěč stahování pro Plánovač úloh
analysis/overeni_kap_7.py  ověření čísel z kapitoly 7 textu práce (python analysis\overeni_kap_7.py)
```

## Knihovny a podklady

Python: FastAPI, uvicorn, openpyxl, tzdata, geopandas a pyogrio (vymezení a obrys povodí, kontrola
nových stanic), httpx2 (jen testy). Stránka: Leaflet 1.9.4 (BSD-2), Chart.js 4.5.1 (MIT), součástky
a tokeny Material 3 z @material/web 2.5.0 (Apache 2.0), ikony Material Symbols (Apache 2.0), písmo
Roboto Flex (SIL OFL 1.1); licence jsou u souborů ve `frontend/vendor`. Podklad mapy
© OpenStreetMap contributors (ODbL).

Část kódu vznikla s pomocí generativní AI (Claude, Anthropic); podrobnosti uvádí text práce.
