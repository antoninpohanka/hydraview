# HydraView — Hydrologická data povodí Odry

Webová platforma pro stahování, ukládání, analýzu a vizualizaci hydrologických dat české části povodí řeky Odry.
Semestrální práce, VUT FEKT, 2026 — Antonín Pohanka (vedoucí: Ing. Matěj Ištvánek, Ph.D.).

Platforma stahuje otevřená data Českého hydrometeorologického ústavu (ČHMÚ) pro hydrologické stanice v povodí Odry (83 stanic podle výchozího vymezení ze 17. 9. 2026, aktuálně 84; případné nové stanice v povodí program při aktualizaci katalogu sám připíše do `data/stanice_povodi_odry.csv`), ukládá je do lokální databáze SQLite a zobrazuje je ve webovém rozhraní ve třech záložkách:

- **Mapa** — interaktivní mapa stanic obarvených podle aktuálního stavu (normální stav, sucho, 1.–3. SPA, extrémní povodeň), detail stanice s grafy vodního stavu, průtoku a teploty vody, předpovědi ČHMÚ včetně vyhodnocení jejich přesnosti, dlouhodobé hydrologické charakteristiky, měrné křivky a export řad do CSV a XLSX.
- **Přehled** — stav celého povodí (souhrn stavů, stoupající profily, výhled předpovědí a graf závěrového profilu Bohumín, kde Odra opouští Česko).
- **Analýza** — dlouhodobé denní a měsíční řady (úplnost dat, sezónnost, meziroční vývoj, povodně a sucha, srovnání stanic a aktuální průtok v povodí proti dlouhodobému normálu).

```text
opendata.chmi.cz ──▶ stahování (backend/pipeline) ──▶ data/hydro.sqlite ──▶ API (backend/api.py) ──▶ web (frontend)
```

Zdroj dat: Český hydrometeorologický ústav (ČHMÚ), [opendata.chmi.cz](https://opendata.chmi.cz/hydrology/), licence [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/deed.cs).

Kód platformy je volně k použití pod [licencí MIT](#licence).

## Požadavky

- **Python 3.10 nebo novější** (vyzkoušeno 3.10–3.14; přesné verze knihoven v `requirements-lock.txt` vyžadují Python 3.12+), ke stažení na [python.org](https://www.python.org/downloads/).
- **Git** pro stažení repozitáře (případně lze repozitář stáhnout z GitHubu jako ZIP).
- **Webový prohlížeč** pro otevření platformy (Firefox, Chrome, Edge).
- **Připojení k internetu** pro stahování dat z ČHMÚ a načítání mapového podkladu OpenStreetMap.
- **Místo na disku**: pro aktuální rok a denní/měsíční historii stačí nižší stovky MB, při volitelném stažení hodinových historických dat (`--hodinova`) naroste složka `data` v tuto chvíli přibližně na 3–4 GB.

## Spuštění na novém počítači

### 1. Stažení repozitáře

```bash
git clone https://github.com/antoninpohanka/hydraview.git
cd hydraview
```

### 2. Virtuální prostředí a instalace závislostí

Složka `.venv` v repozitáři záměrně není — obsahuje soubory vázané na konkrétní operační systém a verzi Pythonu. Na novém počítači vytvořte nové prostředí a nainstalujte závislosti z `requirements.txt`:

**Windows (PowerShell):**

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

- V případě, pokud PowerShell hlásí, že spouštění skriptů je zakázané (*running scripts is disabled*), povolte lokální skripty pro svůj účet a aktivaci opakujte:
  ```powershell
  Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
  ```
- Virtuální prostředí je potřeba aktivovat v každém novém terminálu (případně lze místo `python` volat přímo `.venv\Scripts\python.exe`).

**Linux / macOS:**

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

> **Přesně otestované verze knihoven:** na Pythonu 3.12 a novějším lze místo `requirements.txt` nainstalovat uzamčenou sadu balíčků příkazem `python -m pip install -r requirements-lock.txt`.

### 3. Ověření instalace (testy)

```bash
python -m unittest
```

Testy (450 testů) nevyžadují připojení k internetu ani stažená data a na konci vypíšou `OK`. Testy prostorového vymezení povodí vyžadují knihovnu `geopandas`, bez ní jsou automaticky přeskočeny (`OK (skipped=…)`).

Testy klientského JavaScriptu lze po spuštění serveru (krok 5) otevřít v prohlížeči na adrese `http://127.0.0.1:8000/testy.html`.

### 4. Data

Složka `data` obsahuje v repozitáři pouze podklady pro vymezení povodí (`data/rozvodnice.geojson` a `data/stanice_povodi_odry.csv`). Databáze `data/hydro.sqlite` a stažené soubory z ČHMÚ v Gitu nejsou, protože mají stovky MB až jednotky GB a dají se kdykoli znovu stáhnout.

#### Možnost A — Stáhnout data ze serveru ČHMÚ (nová instalace)

Nejdříve načtěte výchozí katalog stanic ze 17. 9. 2026:

```bash
python -m backend.pipeline.load data-input
```

Poté spusťte stahování dat:

```bash
# 1) Metadata, aktuální data (now), charakteristiky, měrné křivky a provozní řady (recent) od 1. 1. aktuálního roku:
python -m backend.pipeline.run

# 2) Historické denní a měsíční řady pro záložku Analýza (první běh trvá cca 30 minut):
python -m backend.pipeline.run --historie
```

- **Rychlé zprovoznění celého povodí (za ~2–3 minuty):** nechcete-li při prvním vyzkoušení stahovat celý letošní rok sekce `recent`, zadejte nedávné datum z aktuálního roku, např. `python -m backend.pipeline.run --od 2026-11-25`. Zbytek roku i historii lze kdykoli dostahovat později.
- **Zkušební běh stahování bez plnění hlavní databáze:** `python -m backend.pipeline.run --zkouska` stáhne jen jednu stanici (Bohumín) za poslední dva dny do oddělené složky `data-zkouska/`.
- **Přerušení a navázání:** stahování lze kdykoli bezpečně zastavit klávesami `Ctrl+C` a stejným příkazem později navázat — již stažené soubory se znovu nestahují, ale přeskakují.
- **Volitelná hodinová historie:** přepínač `--hodinova` (pouze spolu s `--historie`) stáhne i ověřené hodinové řady. Výrazně prodlouží první běh a zvětší data na 3–4 GB (pro provoz aplikace a záložku Analýza není nutný).
- **Poznámka k předpovědím:** starší ranní běhy předpovědí ČHMÚ zpětně nearchivuje, takže po novém stažení budou k dispozici až běhy zachycené od prvního spuštění. Kdyby seznam `data/stanice_povodi_odry.csv` chyběl, lze jej znovu vytvořit příkazem `python vymez_povodi.py`.

#### Možnost B — Přenést hotovou složku `data` z jiného počítače

Rychlejší varianta, která zachová i dříve zachycené běhy předpovědí. Na původním počítači zastavte stahování i server API (`Ctrl+C`, případně dočasně vypněte naplánovanou úlohu) a zkopírujte celou složku `data` do nového projektu. Když žádný proces neběží, celá databáze je uložena v souboru `data/hydro.sqlite`.

### 5. Spuštění webové aplikace

```bash
python -m backend.api
```

V prohlížeči otevřete:

- **Webová aplikace:** http://127.0.0.1:8000/
- **Dokumentace API (OpenAPI):** http://127.0.0.1:8000/docs
- **Testy frontendu:** http://127.0.0.1:8000/testy.html

Server ukončíte klávesami `Ctrl+C`. Stahování (`backend.pipeline.run`) a webový server mohou běžet zároveň (SQLite používá režim WAL).

- Volitelné parametry serveru: `--port <číslo>` (výchozí `8000`), `--host 0.0.0.0` (zpřístupnění v lokální síti), `--databaze <cesta>`.
- Přepínač **CZ | EN** v horní liště přepne rozhraní do angličtiny a volbu uloží do prohlížeče; odkaz http://127.0.0.1:8000/?lang=en otevře stránku rovnou anglicky bez uložení.

### 6. Pravidelné stahování (volitelné)

**Windows (Plánovač úloh):**

Plánovač úloh je nastavení operačního systému, na novém počítači se úloha zakládá znovu s cestou ke složce projektu (cesty obsahující mezery je nutné obalit uvozovkami):

```powershell
schtasks /Create /TN "HydraView stahovani" /SC HOURLY /ST 00:35 /TR "<cesta k projektu>\.venv\Scripts\pythonw.exe <cesta k projektu>\stahovani.pyw" /F
```

- Skript `stahovani.pyw` spouští stahování přes `pythonw.exe` bez vyskakujícího okna konzole.
- Takto založenou úlohu Windows spouští pouze při napájení ze sítě. (Na notebooku, který má stahovat i na baterii, tuto volbu vypněte ve vlastnostech úlohy na kartě *Podmínky*).
- Dočasné pozastavení úlohy (např. před kopírováním databáze): `schtasks /Change /TN "HydraView stahovani" /DISABLE`.

**Linux / macOS (`cron`):**

```cron
35 * * * * cd /cesta/k/hydraview && .venv/bin/python -m backend.pipeline.run
```

## Přehled příkazů

| Příkaz | Popis |
|---|---|
| `python -m backend.api` | Spuštění webového serveru a REST API (`--host`, `--port`, `--databaze`) |
| `python -m backend.pipeline.run` | Jedno kolo stahování z ČHMÚ (`--od`, `--historie`, `--hodinova`, `--zkouska`, `--podrobne`) |
| `python -m backend.pipeline.load <cesta>` | Ruční import JSON/CSV souborů ČHMÚ do databáze |
| `python -m backend.db` | Výpis přehledu tabulek a obsahu SQLite databáze |
| `python -m backend.pipeline.povodi` | Kontrola polohy stanic vůči vrstvě rozvodnic povodí Odry |
| `python -m unittest` | Spuštění automatických testů backendu |
| `python vymez_povodi.py` | Jednorázové vymezení stanic povodí (`--inspect` pro náhled vstupů) |
| `python obrys_povodi.py` | Vygenerování zjednodušeného obrysu povodí pro mapu (`frontend/data/povodi.geojson`) |
| `python analysis/overeni_kap_7.py` | Ověření hodnot z kapitoly 7 textu práce (vyžaduje stažená historická data) |

## Struktura repozitáře

```text
hydraview/
├── backend/
│   ├── api.py                     webové API (FastAPI) a servírování frontendu na jedné adrese
│   ├── dotazy.py                  čtecí dotazy nad databází: stanice, řady, předpovědi, charakteristiky
│   ├── analyza.py                 dlouhodobá statistická analýza stanic a povodí proti normálu
│   ├── export.py                  export časových řad do CSV a XLSX
│   ├── db.py                      schéma SQLite databáze, migrace a přehled obsahu
│   └── pipeline/
│       ├── fetch.py               HTTP stahování souborů ze serveru ČHMÚ (retry, atomický zápis)
│       ├── parse.py               parsování a validace souborů ČHMÚ (JSON/CSV)
│       ├── load.py                zápis naparsovaných dat a metadat do SQLite
│       ├── run.py                 orchestrace jednoho kola stahování
│       └── povodi.py              prostorové určení příslušnosti stanic k povodí Odry
├── frontend/
│   ├── index.html                 hlavní stránka aplikace (HTML/CSS/ES moduly bez build kroku)
│   ├── testy.html                 testy čistých JS funkcí v prohlížeči
│   ├── css/                       styly aplikace, komponent a barevných tokenů
│   ├── js/                        aplikační logika, mapa, grafy, přehled, analýza, překlad CZ/EN
│   ├── data/povodi.geojson        zjednodušené obrysy povodí II. řádu pro mapu
│   └── vendor/                    lokálně přiložené knihovny třetích stran včetně licencí
├── tests/                         jednotkové a integrační testy backendu včetně lokálního mock serveru ČHMÚ
├── data/
│   ├── rozvodnice.geojson         vrstva rozvodnic povodí Odry (ČHMÚ)
│   └── stanice_povodi_odry.csv    seznam stanic povodí Odry pro stahovací pipeline
├── data-input/
│   └── meta1.json                 katalog stanic ČHMÚ ze 17. 9. 2026 použitý pro výchozí vymezení
├── analysis/
│   └── overeni_kap_7.py           pomocný skript pro ověření čísel z kapitoly 7 textu práce
├── vymez_povodi.py                jednorázové prostorové vymezení stanic povodí
├── obrys_povodi.py                generování zjednodušeného obrysu povodí pro mapu
├── stahovani.pyw                  spouštěč stahování bez okna konzole pro Plánovač úloh Windows
├── requirements.txt               seznam přímých Python závislostí
├── requirements-lock.txt          přesné otestované verze všech balíčků (Python 3.12+)
└── LICENSE                        text licence MIT
```

## Knihovny, licence a podklady

- **Python:** FastAPI, uvicorn, openpyxl, tzdata, geopandas a pyogrio (prostorové vymezení a kontrola nových stanic), httpx2 (testy API).
- **Frontend:** Leaflet 1.9.4 (BSD-2), Chart.js 4.5.1 (MIT), tokeny a komponenty Material 3 z `@material/web` 2.5.0 (Apache 2.0), ikony Material Symbols (Apache 2.0), písmo Roboto Flex (SIL OFL 1.1). Texty licencí jsou uloženy u příslušných knihoven ve složce `frontend/vendor/`.
- **Data a mapové podklady:** hydrologická data a vrstva rozvodnic ČHMÚ (CC BY 4.0); mapový podklad © OpenStreetMap contributors (ODbL).

<details>
<summary>Poznámka k údržbě <code>requirements-lock.txt</code></summary>

Při aktualizaci závislostí na Windows PowerShellu uložte výpis balíčků s ASCII kódováním (obyčejné přesměrování `>` ve starším Windows PowerShellu vytváří UTF-16, se kterým Git pracuje jako s binárním souborem):

```powershell
python -m pip freeze | Set-Content -Encoding ascii requirements-lock.txt
```

</details>

## Licence

Zdrojový kód platformy je šířen pod licencí MIT, jejíž plné znění je v souboru [`LICENSE`](LICENSE). Program tedy může kdokoli zdarma stáhnout, provozovat, upravovat i šířit dál, pokud u kódu ponechá jméno autora a text licence. Program se poskytuje tak, jak je, bez jakékoli záruky.

Licence MIT se vztahuje jen na vlastní kód tohoto repozitáře. Knihovny třetích stran ve složce `frontend/vendor/` mají vlastní licence uvedené v oddílu výše. Data ČHMÚ v repozitáři (vrstva rozvodnic, katalog stanic a z nich odvozené soubory vymezení a obrysu povodí) zůstávají pod licencí CC BY 4.0.

---