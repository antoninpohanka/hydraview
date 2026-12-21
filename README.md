# HydraView — Hydrologická data povodí Odry

Webová platforma pro stahování, ukládání, analýzu a vizualizaci hydrologických dat české části povodí řeky Odry.
Semestrální práce, VUT FEKT, 2026 — Antonín Pohanka (vedoucí: Ing. Matěj Ištvánek, Ph.D.).

Platforma stahuje otevřená data Českého hydrometeorologického ústavu (ČHMÚ) pro hydrologické stanice v povodí Odry (83 stanic podle výchozího vymezení ze 17. 9. 2026, aktuálně 84; případné nové stanice v povodí program při aktualizaci katalogu sám připíše do `data/stanice_povodi_odry.csv`), ukládá je do lokální databáze SQLite a zobrazuje je ve webovém rozhraní ve třech záložkách:

- **Mapa** — interaktivní mapa stanic obarvených podle aktuálního stavu (normální stav, sucho, 1.–3. SPA, extrémní povodeň), detail stanice s grafy vodního stavu, průtoku a teploty vody, předpovědi ČHMÚ včetně vyhodnocení jejich přesnosti, dlouhodobé hydrologické charakteristiky, měrné křivky a export řad do CSV a XLSX.
- **Přehled** — stav celého povodí (souhrn stavů, stoupající profily, výhled předpovědí a graf závěrového profilu Bohumín, kde Odra opouští Česko).
- **Analýza** — dlouhodobé denní a měsíční řady (úplnost dat, sezónnost, meziroční vývoj, povodně a sucha, srovnání stanic a aktuální průtok v povodí proti dlouhodobému normálu).

Kromě toho platforma stahuje aktuální data 326 polských stanic IMGW z celého polského povodí Odry od české hranice po ústí do Baltu, včetně Varty, Noteće a ostatních přítoků (vodní stav, průtok a teplota vody), do stejné databáze. Polské stanice jsou rozdělené do 16 dílčích povodí podle vrstvy HydroBASINS. Ve webovém rozhraní se zatím nezobrazují, podrobnosti jsou v oddílu [Polská data IMGW](#polská-data-imgw).

```text
opendata.chmi.cz ──────┐
                       ├──▶ stahování (backend/pipeline) ──▶ data/hydro.sqlite ──▶ API (backend/api.py) ──▶ web (frontend)
danepubliczne.imgw.pl ─┘
```

Zdroj dat: Český hydrometeorologický ústav (ČHMÚ), [opendata.chmi.cz](https://opendata.chmi.cz/hydrology/), licence [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/deed.cs).

Zdroj polských dat: Instytut Meteorologii i Gospodarki Wodnej – Państwowy Instytut Badawczy (IMGW-PIB), [danepubliczne.imgw.pl](https://danepubliczne.imgw.pl/). Źródłem pochodzenia danych jest Instytut Meteorologii i Gospodarki Wodnej – Państwowy Instytut Badawczy. Dane Instytutu Meteorologii i Gospodarki Wodnej – Państwowego Instytutu Badawczego zostały przetworzone.

Dílčí povodí polských stanic vycházejí z databáze HydroBASINS (HydroSHEDS v1, © World Wildlife Fund, Inc.), povinné uvedení zdroje je v oddílu [Knihovny, licence a podklady](#knihovny-licence-a-podklady).

Kód platformy je volně k použití pod [licencí MIT](#licence).

## Požadavky

- **Python 3.10 nebo novější** (vyzkoušeno 3.10–3.14; přesné verze knihoven v `requirements-lock.txt` vyžadují Python 3.12+), ke stažení na [python.org](https://www.python.org/downloads/).
- **Git** pro stažení repozitáře (případně lze repozitář stáhnout z GitHubu jako ZIP).
- **Webový prohlížeč** pro otevření platformy (Firefox, Chrome, Edge).
- **Připojení k internetu** pro stahování dat z ČHMÚ a IMGW a načítání mapového podkladu OpenStreetMap.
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

Testy (565 testů) nevyžadují připojení k internetu ani stažená data a na konci vypíšou `OK`. Testy prostorového vymezení povodí vyžadují knihovnu `geopandas`, bez ní jsou automaticky přeskočeny (`OK (skipped=…)`).

Testy klientského JavaScriptu lze po spuštění serveru (krok 5) otevřít v prohlížeči na adrese `http://127.0.0.1:8000/testy.html`.

### 4. Data

Složka `data` obsahuje v repozitáři pouze podklady pro vymezení povodí, tedy české `data/rozvodnice.geojson` a `data/stanice_povodi_odry.csv` a polské `data/stanice_imgw.csv`, `data/povodi_imgw.csv` a `data/stanice_imgw_rucne.csv`. Databáze `data/hydro.sqlite` a stažené soubory z ČHMÚ v Gitu nejsou, protože mají stovky MB až jednotky GB a dají se kdykoli znovu stáhnout. Stažené soubory IMGW (`data/raw/imgw`) v Gitu také nejsou, ale znovu stáhnout nejdou, proto je při přenosu na jiný počítač potřeba zkopírovat i je.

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
- **Zkušební běh stahování bez plnění hlavní databáze:** `python -m backend.pipeline.run --zkouska` stáhne jen jednu stanici (Bohumín) za poslední dva dny a z IMGW polskou stanici Chałupki těsně pod ní, obojí do oddělené složky `data-zkouska/`.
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

Hodinová úloha stahuje i polská data IMGW. IMGW ale zveřejňuje nové vodní stavy po 30 minutách a průtoky po 20 minutách, takže samotné hodinové kolo zachytí jen asi polovinu vodních stavů a třetinu průtoků. Pro úplnou polskou řadu je proto vhodné přidat druhou úlohu, která každých 10 minut stáhne jen data IMGW (trvá asi 2 sekundy). Obě úlohy používají stejný zámek, takže do databáze nikdy nezapisují současně. Desetiminutová úloha začíná v celých desítkách minut, aby se nepotkala s hodinovým kolem v :35.

```powershell
schtasks /Create /TN "HydraView IMGW" /SC MINUTE /MO 10 /ST 00:00 /TR "<cesta k projektu>\.venv\Scripts\pythonw.exe <cesta k projektu>\stahovani.pyw --jen-imgw" /F
```

**Linux / macOS (`cron`):**

```cron
35 * * * * cd /cesta/k/hydraview && .venv/bin/python -m backend.pipeline.run
*/10 * * * * cd /cesta/k/hydraview && .venv/bin/python -m backend.pipeline.run --jen-imgw
```

Druhý řádek je desetiminutová úloha pro data IMGW.

## Polská data IMGW

Každé kolo stahování na konci stáhne jedním dotazem celý seznam hydrologických stanic z veřejného API IMGW-PIB ([danepubliczne.imgw.pl](https://danepubliczne.imgw.pl/), asi 0,5 MB) a ponechá z něj stanice ze souboru `data/stanice_imgw.csv`, tedy 326 stanic z polské části povodí Odry. U každé uloží vodní stav, průtok a teplotu vody, pokud je IMGW posílá. Program ze seznamu čte sloupce `id_stacji` a `povodi`, ostatní sloupce jsou pro čtenáře. Stanici lze dočasně vypnout znakem `#` na začátku řádku.

API vrací jen poslední hodnoty a starší data zpětně nevydá. Co se nestáhne, chybí napořád. Proto se odpovědi nejdřív uloží do souboru a teprve potom se zapíšou do databáze.

```text
data/raw/imgw/
├── k_zapisu/          stažené soubory, které ještě nejsou v databázi (zapíše je příští kolo)
└── hydro/RRRR-MM/     soubory zapsané do databáze, komprimované do ZIP (archiv, .json.zip)
```

- Soubor, který nejde přečíst (například po změně formátu API), dostane příponu `.vadny` a zůstane ve složce `k_zapisu`, takže data se neztratí. Po opravě programu stačí příponu smazat a příští kolo soubor zapíše.
- Archivní soubor `.json.zip` otevře Průzkumník Windows dvojklikem a uvnitř je původní JSON. Archivy `.json.gz` z první verze program čte dál.
- Do souboru se ukládají jen stanice ze seznamu (asi 210 kB, po kompresi asi 20 kB). Stanice přidaná do seznamu později má tedy data až od svého přidání.
- Polské stanice jsou ve stejné tabulce `station` jako české (sloupec `provider` s hodnotou `IMGW`, ID ve tvaru `IMGW-149180020`) a jejich měření ve stejné tabulce `observation` s ukazateli H, Q a TH. Polské limity (stan ostrzegawczy a stan alarmowy) a dílčí povodí (sloupec `basin` s kódy PL-01 až PL-16) jsou v tabulce `station_imgw`, české SPA a povodí II. řádu zůstávají beze změny.
- Časy v API nemají časové pásmo a program je bere jako UTC. Odpovídá tomu i série stažení z 20. 12. 2026, ve které se hodnoty s časem 21:50 objevily mezi 22:05 a 22:10 UTC. Kdyby IMGW posílal místní čas, upozorní na to varování v logu.
- Nové vodní stavy IMGW zveřejňuje po 30 minutách (měřené v :20 a :50 UTC) a průtoky po 20 minutách, vždy asi o 15 až 20 minut později. Proto je pro úplnou řadu potřeba desetiminutová úloha z oddílu 6.
- Ne všechny stanice posílají aktuální data. Při stažení 21. 12. 2026 mělo aktuální vodní stav 308 z 326 stanic. Jezera bez souřadnic posílala jen teplotu vody z konce září a několik stanic na tocích mělo poslední hodnotu starou dny až měsíce. Stahování to nevadí, stejná hodnota se uloží jen jednou.
- Výpadek IMGW nezdrží ani nepřeruší stahování ČHMÚ a výpadek ČHMÚ nezastaví stahování IMGW.
- Přepínač `--bez-imgw` polská data vynechá, `--jen-imgw` stáhne jen je (pro desetiminutovou úlohu z oddílu 6).
- Polskou část databáze lze kdykoli postavit znovu ze stažených souborů příkazem `python -m backend.pipeline.load data/raw/imgw/hydro`. Dílčí povodí se přitom nastaví podle aktuálního seznamu stanic.

### Výběr stanic a dílčí povodí

Seznam `data/stanice_imgw.csv` vytváří skript `vymez_povodi_imgw.py`. Vezme celý seznam stanic IMGW, ponechá stanice uvnitř povodí Odry podle vrstvy HydroBASINS a každé přiřadí jedno z 16 dílčích povodí, od PL-01 (Horní Odra po Kladskou Nisu) po PL-16 (Ústí Odry do Baltu). Dílčí povodí jsou definovaná v souboru `data/povodi_imgw.csv` jako skupiny jednotek HydroBASINS úrovně 7 a jejich kódy a názvy jde kdykoli upravit. Výjimky, které HydroBASINS sám nevyřeší, jsou v souboru `data/stanice_imgw_rucne.csv`. Jde o ústí do Baltu (Štětínský záliv, Svina a Dziwna), o stanice, u kterých IMGW neuvádí souřadnice, a o Bzuru, kterou HydroBASINS na plochém rozvodí počítá k Wartě, ačkoli patří k Visle.

Skript stačí spustit, když IMGW přidá nebo zruší stanice nebo když se mají změnit dílčí povodí. Potřebuje knihovnu `geopandas` a vrstvu HydroBASINS v1c pro Evropu, kterou je potřeba jednou stáhnout ručně.

1. Stáhněte balík [`hybas_eu_lev01-12_v1c.zip`](https://data.hydrosheds.org/file/hydrobasins/standard/hybas_eu_lev01-12_v1c.zip) (asi 360 MB, standardní verze HydroBASINS pro Evropu, popis na [hydrosheds.org](https://www.hydrosheds.org/products/hydrobasins)).
2. Z balíku rozbalte do složky `data/hydrobasins/` čtyři soubory úrovně 7, tedy `hybas_eu_lev07_v1c.shp`, `.shx`, `.dbf` a `.prj`.
3. Spusťte `python vymez_povodi_imgw.py --nanecisto` a prohlédněte si výpis. Bez přepínače skript výsledek zapíše do `data/stanice_imgw.csv`.

Stanice blíž než 1 km od hranice dílčího povodí skript vypíše ke kontrole. Stanici vypnutou znakem `#` nechá vypnutou a poznámky ve sloupci `poznamka` zachová. Obrysy dílčích povodí pro vlastní kontrolu uloží do `data/obrysy_povodi_imgw.geojson`. Vrstva HydroBASINS ani obrysy z ní odvozené v Gitu nejsou (složka `data` je v `.gitignore` až na podklady vymezení), protože licence HydroSHEDS nedovoluje šířit polygony samostatně. V repozitáři je jen seznam stanic s kódy dílčích povodí.

## Přehled příkazů

| Příkaz | Popis |
|---|---|
| `python -m backend.api` | Spuštění webového serveru a REST API (`--host`, `--port`, `--databaze`) |
| `python -m backend.pipeline.run` | Jedno kolo stahování z ČHMÚ a IMGW (`--od`, `--historie`, `--hodinova`, `--zkouska`, `--podrobne`, `--bez-imgw`, `--jen-imgw`) |
| `python -m backend.pipeline.load <cesta>` | Ruční import JSON/CSV souborů ČHMÚ a souborů IMGW do databáze |
| `python -m backend.db` | Výpis přehledu tabulek a obsahu SQLite databáze |
| `python -m backend.pipeline.povodi` | Kontrola polohy stanic vůči vrstvě rozvodnic povodí Odry |
| `python -m unittest` | Spuštění automatických testů backendu |
| `python vymez_povodi.py` | Jednorázové vymezení stanic povodí (`--inspect` pro náhled vstupů) |
| `python vymez_povodi_imgw.py` | Výběr polských stanic IMGW v povodí Odry a jejich dílčí povodí podle HydroBASINS (`--nanecisto`, `--seznam`) |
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
│       ├── fetch.py               HTTP stahování souborů ze serveru ČHMÚ a z API IMGW (retry, atomický zápis)
│       ├── parse.py               parsování a validace souborů ČHMÚ (JSON/CSV) a souborů IMGW
│       ├── load.py                zápis naparsovaných dat a metadat do SQLite
│       ├── run.py                 orchestrace jednoho kola stahování
│       ├── imgw.py                stahování polských stanic IMGW (soubory k zápisu, zápis, archiv)
│       └── povodi.py              prostorové určení příslušnosti stanic k povodí Odry
├── frontend/
│   ├── index.html                 hlavní stránka aplikace (HTML/CSS/ES moduly bez build kroku)
│   ├── testy.html                 testy čistých JS funkcí v prohlížeči
│   ├── css/                       styly aplikace, komponent a barevných tokenů
│   ├── js/                        aplikační logika, mapa, grafy, přehled, analýza, překlad CZ/EN
│   ├── data/povodi.geojson        zjednodušené obrysy povodí II. řádu pro mapu
│   └── vendor/                    lokálně přiložené knihovny třetích stran včetně licencí
├── tests/                         jednotkové a integrační testy backendu včetně lokálního mock serveru ČHMÚ a IMGW
├── data/
│   ├── rozvodnice.geojson         vrstva rozvodnic povodí Odry (ČHMÚ)
│   ├── stanice_povodi_odry.csv    seznam stanic povodí Odry pro stahovací pipeline
│   ├── stanice_imgw.csv           seznam stahovaných polských stanic IMGW s dílčími povodími (vytváří vymez_povodi_imgw.py)
│   ├── povodi_imgw.csv            16 dílčích povodí polské části jako skupiny jednotek HydroBASINS
│   └── stanice_imgw_rucne.csv     ruční opravy výběru polských stanic (ústí do Baltu, stanice bez souřadnic)
├── data-input/
│   └── meta1.json                 katalog stanic ČHMÚ ze 17. 9. 2026 použitý pro výchozí vymezení
├── analysis/
│   └── overeni_kap_7.py           pomocný skript pro ověření čísel z kapitoly 7 textu práce
├── vymez_povodi.py                jednorázové prostorové vymezení stanic povodí
├── vymez_povodi_imgw.py           výběr polských stanic IMGW a jejich dílčí povodí podle HydroBASINS
├── obrys_povodi.py                generování zjednodušeného obrysu povodí pro mapu
├── stahovani.pyw                  spouštěč stahování bez okna konzole pro Plánovač úloh Windows
├── requirements.txt               seznam přímých Python závislostí
├── requirements-lock.txt          přesné otestované verze všech balíčků (Python 3.12+)
└── LICENSE                        text licence MIT
```

## Knihovny, licence a podklady

- **Python:** FastAPI, uvicorn, openpyxl, tzdata, geopandas a pyogrio (prostorové vymezení a kontrola nových stanic), httpx2 (testy API).
- **Frontend:** Leaflet 1.9.4 (BSD-2), Chart.js 4.5.1 (MIT), tokeny a komponenty Material 3 z `@material/web` 2.5.0 (Apache 2.0), ikony Material Symbols (Apache 2.0), písmo Roboto Flex (SIL OFL 1.1). Texty licencí jsou uloženy u příslušných knihoven ve složce `frontend/vendor/`.
- **Data a mapové podklady:** hydrologická data a vrstva rozvodnic ČHMÚ (CC BY 4.0); hydrologická data polských stanic IMGW-PIB (podle podmínek IMGW s uvedením zdroje, viz začátek README); dílčí povodí polských stanic podle HydroBASINS (licence HydroSHEDS, viz níže); mapový podklad © OpenStreetMap contributors (ODbL).

**HydroBASINS.** Dílčí povodí polských stanic jsou určená podle databáze HydroBASINS v1c (Lehner, B., Grill, G. (2013): Global river hydrography and network routing: baseline data and new approaches to study the world's large river systems. *Hydrological Processes* 27(15), 2171–2186, [doi:10.1002/hyp.9740](https://doi.org/10.1002/hyp.9740)), která je součástí HydroSHEDS v1 (Lehner, B., Verdin, K., Jarvis, A. (2008): New global hydrography derived from spaceborne elevation data. *Eos, Transactions* 89(10), 93–94). Licence HydroSHEDS vyžaduje toto uvedení zdroje:

> This product HydraView incorporates data from the HydroSHEDS version 1 database which is © World Wildlife Fund, Inc. (2006-2022) and has been used herein under license. WWF has not evaluated the data as altered and incorporated within HydraView, and therefore gives no warranty regarding its accuracy, completeness, currency or suitability for any particular purpose. Portions of the HydroSHEDS v1 database incorporate data which are the intellectual property rights of © USGS (2006-2008), NASA (2000-2005), ESRI (1992-1998), CIAT (2004-2006), UNEP-WCMC (1993), WWF (2004), Commonwealth of Australia (2007), and Her Royal Majesty and the British Crown and are used under license. The HydroSHEDS v1 database and more information are available at https://www.hydrosheds.org.

<details>
<summary>Poznámka k údržbě <code>requirements-lock.txt</code></summary>

Při aktualizaci závislostí na Windows PowerShellu uložte výpis balíčků s ASCII kódováním (obyčejné přesměrování `>` ve starším Windows PowerShellu vytváří UTF-16, se kterým Git pracuje jako s binárním souborem):

```powershell
python -m pip freeze | Set-Content -Encoding ascii requirements-lock.txt
```

</details>

## Licence

Zdrojový kód platformy je šířen pod licencí MIT, jejíž plné znění je v souboru [`LICENSE`](LICENSE). Program tedy může kdokoli zdarma stáhnout, provozovat, upravovat i šířit dál, pokud u kódu ponechá jméno autora a text licence. Program se poskytuje tak, jak je, bez jakékoli záruky.

Licence MIT se vztahuje jen na vlastní kód tohoto repozitáře. Knihovny třetích stran ve složce `frontend/vendor/` mají vlastní licence uvedené v oddílu výše. Data ČHMÚ v repozitáři (vrstva rozvodnic, katalog stanic a z nich odvozené soubory vymezení a obrysu povodí) zůstávají pod licencí CC BY 4.0. Kódy dílčích povodí polských stanic jsou odvozené z HydroBASINS a platí pro ně podmínky HydroSHEDS uvedené výše.

---