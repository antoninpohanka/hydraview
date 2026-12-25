# HydraView — Hydrologická data povodí Odry

Webová platforma pro stahování, ukládání, analýzu a vizualizaci hydrologických dat povodí řeky Odry, české části od ČHMÚ a polské od IMGW-PIB.
Semestrální práce, VUT FEKT, 2026 — Antonín Pohanka (vedoucí: Ing. Matěj Ištvánek, Ph.D.).

Platforma stahuje otevřená data Českého hydrometeorologického ústavu (ČHMÚ) pro hydrologické stanice v povodí Odry (83 stanic podle výchozího vymezení ze 17. 9. 2026, aktuálně 84; případné nové stanice v povodí program při aktualizaci katalogu sám připíše do `data/stanice_povodi_odry.csv`), ukládá je do lokální databáze SQLite a zobrazuje je ve webovém rozhraní ve třech záložkách:

- **Mapa** — interaktivní mapa českých i polských stanic obarvených podle aktuálního stavu (u českých stanic normální stav, sucho, 1.–3. SPA a extrémní povodeň, u polských výstražný a poplachový stav IMGW a sucho), detail stanice s grafy vodního stavu, průtoku a teploty vody, předpovědi ČHMÚ a IMGW včetně vyhodnocení jejich přesnosti, dlouhodobé hydrologické charakteristiky, měrné křivky, ledové jevy polských stanic a export řad do CSV a XLSX.
- **Přehled** — stav celého povodí, nebo jen jeho české či polské části (souhrn stavů, stoupající profily, výhled předpovědí ČHMÚ a IMGW, hydrologické výstrahy IMGW, přesnost předpovědí obou ústavů a grafy dvou závěrových profilů, Bohumína, kde Odra opouští Česko, a Gozdowic pod soutokem s Vartou).
- **Analýza** — dlouhodobé denní a měsíční řady (úplnost dat, sezónnost, meziroční vývoj, povodně a sucha), srovnání libovolného počtu stanic v jednom grafu a aktuální průtok v celém povodí proti dlouhodobému normálu na mapě s řekami a s pokusnou interpolací mezi stanicemi, u polských stanic navíc kulminace a minima z charakteristik IMGW a ledové jevy po zimách.

Polská data stahuje platforma z 327 stanic IMGW z celého polského povodí Odry od české hranice po ústí do Baltu, včetně Varty, Noteće a ostatních přítoků, do stejné databáze. Kromě aktuálních dat (vodní stav, průtok a teplota vody) umí z archivu IMGW doplnit starší denní ověřená data od roku 1951, desetiminutová data od roku 2008, ledové jevy a měsíční a půlroční charakteristiky, vše po hydrologických letech. K tomu čte z denního komunikátu IMGW předpovědi vodního stavu na jeden až tři dny a stahuje platné hydrologické výstrahy. Polské stanice jsou rozdělené do 16 dílčích povodí podle vrstvy HydroBASINS, podrobnosti jsou v oddílu [Polská data IMGW](#polská-data-imgw).

```text
opendata.chmi.cz ──────┐
                       ├──▶ stahování (backend/pipeline) ──▶ data/hydro.sqlite ──▶ API (backend/api.py) ──▶ web (frontend)
danepubliczne.imgw.pl ─┘
```

Zdroj dat: Český hydrometeorologický ústav (ČHMÚ), [opendata.chmi.cz](https://opendata.chmi.cz/hydrology/), licence [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/deed.cs).

Zdroj polských dat: Instytut Meteorologii i Gospodarki Wodnej – Państwowy Instytut Badawczy (IMGW-PIB), [danepubliczne.imgw.pl](https://danepubliczne.imgw.pl/). Źródłem pochodzenia danych jest Instytut Meteorologii i Gospodarki Wodnej – Państwowy Instytut Badawczy. Dane Instytutu Meteorologii i Gospodarki Wodnej – Państwowego Instytutu Badawczego zostały przetworzone.

Dílčí povodí polských stanic vycházejí z databáze HydroBASINS (HydroSHEDS v1, © World Wildlife Fund, Inc.), povinné uvedení zdroje je v oddílu [Knihovny, licence a podklady](#knihovny-licence-a-podklady).

Linie Odry, jejích přítoků a jezer na mapě pocházejí z OpenStreetMap (© přispěvatelé OpenStreetMap, licence [ODbL](https://opendatacommons.org/licenses/odbl/1-0/)), podrobnosti jsou v oddílu [Odra, přítoky a viditelnost vrstev](#odra-přítoky-a-viditelnost-vrstev).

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

Testy (737 testů) nevyžadují připojení k internetu ani stažená data a na konci vypíšou `OK`. Testy prostorového vymezení povodí vyžadují knihovnu `geopandas`, bez ní jsou automaticky přeskočeny (`OK (skipped=…)`).

Testy klientského JavaScriptu (71 testů) lze po spuštění serveru (krok 5) otevřít v prohlížeči na adrese `http://127.0.0.1:8000/testy.html`.

### 4. Data

Složka `data` obsahuje v repozitáři pouze podklady pro vymezení povodí, tedy české `data/rozvodnice.geojson` a `data/stanice_povodi_odry.csv` a polské `data/stanice_imgw.csv`, `data/povodi_imgw.csv` a `data/stanice_imgw_rucne.csv`. Databáze `data/hydro.sqlite` a stažené soubory z ČHMÚ v Gitu nejsou, protože mají stovky MB až jednotky GB a dají se kdykoli znovu stáhnout. Stažené soubory IMGW (`data/raw/imgw`) v Gitu také nejsou. Soubory z API (`data/raw/imgw/hydro` a `data/raw/imgw/vystrahy`) ale znovu stáhnout nejdou, proto je při přenosu na jiný počítač potřeba zkopírovat i je. Archiv IMGW (`data/raw/imgw/archiv`) a denní komunikáty (`data/raw/imgw/komunikaty`) jde stáhnout znovu.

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
- **Poznámka k předpovědím:** starší ranní běhy předpovědí ČHMÚ zpětně nearchivuje, takže po novém stažení budou k dispozici až běhy zachycené od prvního spuštění. Předpovědi IMGW zpětně stáhnout jde, viz [Předpovědi a výstrahy IMGW](#předpovědi-a-výstrahy-imgw). Kdyby seznam `data/stanice_povodi_odry.csv` chyběl, lze jej znovu vytvořit příkazem `python vymez_povodi.py`.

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

Každé kolo stahování na konci stáhne jedním dotazem celý seznam hydrologických stanic z veřejného API IMGW-PIB ([danepubliczne.imgw.pl](https://danepubliczne.imgw.pl/), asi 0,5 MB) a ponechá z něj stanice ze souboru `data/stanice_imgw.csv`, tedy 327 stanic z polské části povodí Odry. U každé uloží vodní stav, průtok a teplotu vody, pokud je IMGW posílá. Program ze seznamu čte sloupce `id_stacji` a `povodi`, ostatní sloupce jsou pro čtenáře. Stanici lze dočasně vypnout znakem `#` na začátku řádku.

API vrací jen poslední hodnoty a starší data zpětně nevydá. Co se nestáhne, chybí napořád. Proto se odpovědi nejdřív uloží do souboru a teprve potom se zapíšou do databáze.

```text
data/raw/imgw/
├── k_zapisu/            stažené soubory, které ještě nejsou v databázi (zapíše je příští kolo)
├── hydro/RRRR-MM/       soubory zapsané do databáze, komprimované do ZIP (archiv, .json.zip)
├── komunikaty/RRRR-MM/  denní hydrologické komunikáty s předpověďmi (PDF, asi 0,2 MB na den)
└── vystrahy/RRRR-MM/    hydrologické výstrahy, nový soubor jen při změně (.json.zip)
```

- Soubor, který nejde přečíst (například po změně formátu API), dostane příponu `.vadny` a zůstane ve složce `k_zapisu`, takže data se neztratí. Po opravě programu stačí příponu smazat a příští kolo soubor zapíše.
- Archivní soubor `.json.zip` otevře Průzkumník Windows dvojklikem a uvnitř je původní JSON. Archivy `.json.gz` z první verze program čte dál.
- Do souboru se ukládají jen stanice ze seznamu (asi 210 kB, po kompresi asi 20 kB). Stanice přidaná do seznamu později má tedy data až od svého přidání.
- Polské stanice jsou ve stejné tabulce `station` jako české (sloupec `provider` s hodnotou `IMGW`, ID ve tvaru `IMGW-149180020`) a jejich měření ve stejné tabulce `observation` s ukazateli H, Q a TH. Polské limity (stan ostrzegawczy a stan alarmowy) a dílčí povodí (sloupec `basin` s kódy PL-01 až PL-16) jsou v tabulce `station_imgw`, české SPA a povodí II. řádu zůstávají beze změny.
- Časy v API ani v archivu IMGW nemají časové pásmo a jsou v UTC. Ověřeno 21. 12. 2026 čtyřmi způsoby. Telemetrie má v den přechodu na letní čas (29. 3. 2026) všech 144 desetiminutových hodnot včetně 02:00 až 02:50 a v den návratu (25. 10. 2026) žádný čas dvakrát. Vodní stav v Chałupkách stoupal 20. 11. 2026 ve stejných časech jako v Bohumíně kousek nad nimi, jehož časy ČHMÚ uvádí v UTC. Hodnoty z API mají stejné časy jako tytéž hodnoty v archivu telemetrie. Denní vodní stavy z archivu jsou od roku 2010 průměrem telemetrie za den v UTC (shoda v 99 % dní, za den v místním čase jen v 81 %). Kdyby IMGW někdy posílal místní čas, upozorní na to varování v logu.
- Nové vodní stavy IMGW zveřejňuje po 30 minutách (měřené v :20 a :50 UTC) a průtoky po 20 minutách, vždy asi o 15 až 20 minut později. Proto je pro úplnou řadu potřeba desetiminutová úloha z oddílu 6.
- Ne všechny stanice posílají aktuální data. Při stažení 21. 12. 2026 mělo aktuální vodní stav 308 z 326 stanic. Jezera bez souřadnic posílala jen teplotu vody z konce září a několik stanic na tocích mělo poslední hodnotu starou dny až měsíce. Stahování to nevadí, stejná hodnota se uloží jen jednou.
- Výpadek IMGW nezdrží ani nepřeruší stahování ČHMÚ a výpadek ČHMÚ nezastaví stahování IMGW.
- Přepínač `--bez-imgw` polská data vynechá, `--jen-imgw` stáhne jen je (pro desetiminutovou úlohu z oddílu 6).
- Polskou část databáze lze kdykoli postavit znovu ze stažených souborů příkazem `python -m backend.pipeline.load data/raw/imgw`, včetně archivu z následujícího oddílu. Dílčí povodí se přitom nastaví podle aktuálního seznamu stanic.

### Starší data z archivu IMGW

API vrací jen poslední hodnoty, starší data ale IMGW zveřejňuje se zpožděním ve svém archivu. Program z něj umí stáhnout roční archiv a telemetrii, obojí po hydrologických letech (hydrologický rok 2025 trvá od 1. 11. 2024 do 31. 10. 2025).

- **Roční archiv** (`--imgw-denni`) od hydrologického roku 1951. IMGW ho vydává celý rok najednou asi 10 měsíců po jeho konci (rok 2025 vyšel 31. 8. 2026). Obsahuje tři druhy dat.
  - Denní ověřená data se do databáze zapíšou jako ukazatele HD, QD a TD, tedy stejně jako denní řady ČHMÚ.
  - Ledové jevy a zarůstání koryta po dnech (tabulka `phenomenon_imgw`). Web z nich kreslí kalendář zimy v detailu stanice a souhrn po zimách v analýze.
  - Měsíční, půlroční a roční charakteristiky vodního stavu, průtoku a teploty vody, tedy minimum, průměr a maximum (tabulka `period_imgw`). Půlroční extrémy jsou okamžité hodnoty i s časem výskytu, zachytí tedy i vrchol povodňové vlny, který denní průměr nezachytí. Z charakteristik se počítají dlouhodobé hodnoty NN až WW, měsíční normály a mez sucha SNQ za hydrologické roky 1991–2020.
- **Desetiminutová data z telemetrie** (`--imgw-telemetrie`) od ledna 2008. Jsou to stejné neověřené provozní hodnoty jako v API, jen úplné (API dává vodní stav jen po 30 minutách) a i za dobu, kdy stahování neběželo. Zapíšou se jako H, Q a TH k hodnotám z API. IMGW vydává každý měsíc asi dva týdny po jeho konci.

Co denní hodnota znamená, IMGW nepopisuje. Porovnání s telemetrií z let 2008 až 2025 (21. 12. 2026) ukázalo tohle.

- Vodní stav je od hydrologického roku 2010 (od 1. 11. 2009) u automatických stanic průměrem za den v UTC, shoda v 96 až 99 % dní. Do roku 2009 a u stanic jen s pozorovatelem je to ranní odečet v 6:00 UTC. U automatických stanic se do roku 2009 od čidla liší o centimetry, nejspíš jde o odečet z vodočtu. V řadě je tedy na začátku hydrologického roku 2010 změna metodiky.
- Průtok IMGW při ověřování často přepočítá, s průměrem provozních průtoků z telemetrie se denní průtok na 1 % shoduje jen ve 38 až 96 % dní podle roku.
- Teplota vody je ranní odečet v 6:00 UTC, ne denní průměr jako u ČHMÚ (v letech 2008 až 2020 shoda ve 100 % dní).
- Pořadí sloupců vodního stavu, průtoku a teploty sedí ve všech čtyřech podobách souborů, prohozené sloupce by se shodovaly v 0 % dní.

```bash
# denní data za hydrologické roky 1991 až 2025 a telemetrie za letošní hydrologický rok 2027:
python -m backend.pipeline.run --jen-imgw --imgw-denni 1991-2025 --imgw-telemetrie 2027
```

Zadat jde jeden rok (`2025`) nebo rozsah (`1991-2025`). Bez `--jen-imgw` proběhne před archivem i běžné kolo ČHMÚ. Roky a měsíce, které IMGW ještě nevydal, program jen vypíše.

```text
data/raw/imgw/archiv/
├── denni/RRRR/          denní data (codz_RRRR.zip, starší roky po měsících codz_RRRR_MM.zip) a ledové jevy (zjaw_RRRR.zip)
├── mesicni/RRRR/        měsíční charakteristiky (mies_RRRR.zip)
├── polrocni/RRRR/       půlroční a roční charakteristiky (polr_H_RRRR.zip, polr_Q_RRRR.zip, polr_T_RRRR.zip)
├── telemetrie/RRRR/     původní měsíční soubory telemetrie (Hydro_RRRR-MM.zip)
└── komunikaty/RRRR/     měsíční archivy denních komunikátů s předpověďmi (codzienny_RRRR-MM.tar)
```

- RRRR ve jménu složky je hydrologický rok, listopad a prosinec 2026 jsou tedy ve složce `2027`.
- Soubor se uloží až po zápisu do databáze, takže soubor na disku znamená data v databázi. Přerušené stahování stačí spustit znovu stejným příkazem.
- Opakované spuštění denních dat stáhne jen soubory, které IMGW mezitím opravil (opravy vypisuje v souboru `lista_zmian_hydro.txt` na svém serveru). Měsíc telemetrie se stahuje jen jednou, novější verzi program stáhne po smazání souboru z disku.
- Do databáze se zapisují jen stanice ze seznamu `data/stanice_imgw.csv`, které už v databázi jsou (zakládá je stahování z API). Soubory IMGW obsahují všechny polské stanice, stanice přidaná do seznamu později se tedy dá doplnit ručním importem ze souborů na disku.
- Když IMGW denní hodnotu dodatečně stáhne (v novější verzi souboru chybí), program ji smaže i z databáze.
- Denní ukazatele HD, QD a TD jsou v historickém číselníku ČHMÚ. Když v databázi chybí, program ho stáhne sám.
- Velikost a doba stažení podle zkoušky z 21. 12. 2026 na 327 stanicích. Denní data všech let 1951 až 2025 mají na disku asi 120 MB (867 souborů), v databázi zaberou asi 0,5 GB (9,6 milionu hodnot) a stáhnou se asi za 15 minut. Ledové jevy a charakteristiky za stejné roky přidají 375 souborů (asi 30 MB), v databázi asi 60 MB (250 tisíc dní s jevem u 283 stanic a 1,1 milionu hodnot charakteristik u 322 stanic) a stáhnou se asi za 6 minut. Měsíc telemetrie má asi 17 MB, v databázi zabere asi 125 MB (2,4 milionu hodnot) a stáhne se asi za 15 sekund. Celý hydrologický rok telemetrie tedy zabere asi 1,5 GB, proto se stahuje jen za zadané roky.
- Pokrytí stanic ze seznamu se během let mění. Průtok je v denních datech od roku 1951 (65 stanic, od roku 1975 asi 190), vodní stav až od roku 1981 (236 stanic, předtím jen 1 až 4 stanice) a teplota vody od roku 1984 (68 stanic, v posledních letech jen asi 20). Za rok 2025 má denní data 318 stanic, telemetrii asi 315.
- **Průběžné doplňování ročního archivu.** Když je na disku roční archiv, hodinové kolo jednou za den zkontroluje jeho poslední rok (IMGW soubory občas vydá znovu opravené) a od června zkouší stáhnout další rok, jakmile ho IMGW vydá. Vypíná se konstantou `DOPLNOVAT_ROCNI` v `backend/pipeline/imgw_archiv.py`.
- **Průběžné doplňování telemetrie.** Když je na disku telemetrie z posledního roku, hodinové kolo samo stáhne každý další měsíc, jakmile ho IMGW vydá (zkouší od 10. dne následujícího měsíce, nejvýš jeden měsíc za kolo). Stačí tedy jednou stáhnout telemetrii za letošní hydrologický rok a mezery v datech z API se od té doby doplňují samy. Vypíná se konstantou `DOPLNOVAT_TELEMETRII` v `backend/pipeline/imgw_archiv.py`.
- Během dlouhého stahování archivu program každých 10 minut stáhne i aktuální data z API, aby se neztratila.
- Starší telemetrie (do roku 2021) obsahuje i kontrolní odečty pozorovatelů v nepravidelných časech, ty se nečtou. Teplotu vody od pozorovatele program zapíše jako TH, při shodném čase platí automatické čidlo.
- Archiv je volně ke stažení stejně jako API, před dalším použitím dat si ale přečtěte podmínky IMGW (Regulamin) na [danepubliczne.imgw.pl](https://danepubliczne.imgw.pl/). Zdroj je potřeba uvádět vždy, viz začátek README.

### Předpovědi a výstrahy IMGW

Hodinové předpovědi z hydrologických modelů, jaké dává ČHMÚ, IMGW v otevřených datech nemá. Předpovídá ale vodní stav v denním hydrologickém komunikátu (Codzienny Komunikat Hydrologiczny Kraju), který vychází každý den dopoledne jako PDF. Program z něj přečte tabulku povodí Odry a předpovědi uloží do stejné tabulky `forecast` jako předpovědi ČHMÚ (ukazatel H_F). Web je ukazuje v Přehledu, v grafu vodního stavu stanice a ve vyhodnocení přesnosti.

- **Stanice.** Tabulka povodí Odry má 32 stanic. V pracovní dny má předpověď kolem dvanácti z nich, a to na Odře od Głogówa po Štětín a na Wartě. O víkendech a svátcích ji mívá jen jedna. Na horní Odře (Chałupki, Racibórz Miedonia) ji IMGW zveřejňuje jen za povodní.
- **Obsah.** Předpověď je jedna hodnota vodního stavu na den, vždy pro 6:00 UTC, na jeden až tři dny dopředu. Předpověď průtoku v komunikátu není.
- **Stahování.** Program hledá nový komunikát při stahování IMGW od 8:00 UTC, nejvýš jednou za hodinu. IMGW nechává na serveru posledních sedm dní. Dny, které stahování zmeškalo, program doplní z měsíčního archivu, kde se objeví asi po osmi dnech.
- **Čtení PDF.** Čísla se ke sloupcům tabulky přiřazují podle polohy na stránce (knihovna pypdf). Čtení je vyzkoušené na všech 2 140 komunikátech od 30. 1. 2021 do 23. 12. 2026, ze kterých vyšlo 47 780 předpovězených hodnot. Stanici, kterou program v tabulce nezná, ohlásí varováním v logu.
- **Přesnost.** Porovnání se stavy, které uvádějí pozdější komunikáty, je v následující tabulce. Setrvalost je nejjednodušší možná předpověď, tedy že se hladina nezmění.

| Předstih | Počet porovnání | Průměrná absolutní chyba IMGW | Chyba setrvalosti |
|---|---|---|---|
| 1 den | 18 542 | 2,8 cm | 6,0 cm |
| 2 dny | 16 897 | 4,2 cm | 8,6 cm |
| 3 dny | 11 244 | 4,4 cm | 8,7 cm |

Starší předpovědi jde stáhnout z archivu, který začíná 30. 1. 2021. Za všechny roky je to 72 měsíčních souborů (asi 480 MB) a jejich čtení trvá asi 3 minuty.

```bash
# předpovědi IMGW za hydrologické roky 2021 až 2027:
python -m backend.pipeline.run --jen-imgw --imgw-predpovedi 2021-2027
```

Hydrologické výstrahy posílá IMGW přes API a program je stahuje v každém kole. Do tabulky `warning_imgw` zapisuje jen výstrahy pro povodí Odry, tedy před prudkým vzestupem hladin, před překročením výstražného nebo poplachového stavu a před hydrologickým suchem. API vrací vždy jen výstrahy, které právě platí. Když výstraha z odpovědi zmizí, web ji přestane ukazovat, i kdyby měla platit déle.

### Výběr stanic a dílčí povodí

Seznam `data/stanice_imgw.csv` vytváří skript `vymez_povodi_imgw.py`. Vezme celý seznam stanic IMGW, ponechá stanice uvnitř povodí Odry podle vrstvy HydroBASINS a každé přiřadí jedno z 16 dílčích povodí, od PL-01 (Horní Odra po Kladskou Nisu) po PL-16 (Ústí Odry do Baltu). Dílčí povodí jsou definovaná v souboru `data/povodi_imgw.csv` jako skupiny jednotek HydroBASINS úrovně 7 a jejich kódy a názvy jde kdykoli upravit. Výjimky, které HydroBASINS sám nevyřeší, jsou v souboru `data/stanice_imgw_rucne.csv`. Jde o ústí do Baltu (Štětínský záliv, Svina a Dziwna), o stanice, u kterých IMGW neuvádí souřadnice, a o Bzuru, kterou HydroBASINS na plochém rozvodí počítá k Wartě, ačkoli patří k Visle.

Skript stačí spustit, když IMGW přidá nebo zruší stanice nebo když se mají změnit dílčí povodí. Potřebuje knihovnu `geopandas` a vrstvu HydroBASINS v1c pro Evropu, kterou je potřeba jednou stáhnout ručně.

1. Stáhněte balík [`hybas_eu_lev01-12_v1c.zip`](https://data.hydrosheds.org/file/hydrobasins/standard/hybas_eu_lev01-12_v1c.zip) (asi 360 MB, standardní verze HydroBASINS pro Evropu, popis na [hydrosheds.org](https://www.hydrosheds.org/products/hydrobasins)).
2. Z balíku rozbalte do složky `data/hydrobasins/` čtyři soubory úrovně 7, tedy `hybas_eu_lev07_v1c.shp`, `.shx`, `.dbf` a `.prj`.
3. Spusťte `python vymez_povodi_imgw.py --nanecisto` a prohlédněte si výpis. Bez přepínače skript výsledek zapíše do `data/stanice_imgw.csv`.

Stanice blíž než 1 km od hranice dílčího povodí skript vypíše ke kontrole. Stanici vypnutou znakem `#` nechá vypnutou a poznámky ve sloupci `poznamka` zachová. Obrysy dílčích povodí pro vlastní kontrolu uloží do `data/obrysy_povodi_imgw.geojson` a zjednodušené obrysy pro web do `frontend/data/povodi_imgw.geojson` (viz další oddíl). Vrstva HydroBASINS ani obrysy z ní odvozené v Gitu nejsou (složka `data` je v `.gitignore` až na podklady vymezení a obrysy pro web jsou v `.gitignore` výslovně), protože licence HydroSHEDS nedovoluje šířit polygony samostatně. V repozitáři je jen seznam stanic s kódy dílčích povodí.

### Zobrazení na webu

Polské stanice se zobrazují spolu s českými ve všech třech záložkách. Každá stanice se hodnotí podle limitů svého poskytovatele, české a polské stavy proto nejsou přímo srovnatelné. Na mapě i v seznamech mají české stanice kulatou a polské čtvercovou značku.

- **Stavy polských stanic.** Výstražný stav (stan ostrzegawczy) a poplachový stav (stan alarmowy) se určují z vodního stavu a limitů, které posílá API IMGW. Sucho znamená průtok pod SNQ, tedy pod průměrem ročních minim průtoku za hydrologické roky 1991–2020 z půlročních charakteristik IMGW. SNQ se počítá jen z aspoň 20 úplných let, podle zkoušky z 21. 12. 2026 ho má 187 stanic. IMGW vydává výstrahu před hydrologickým suchem až po nejméně 10 dnech pod SNQ, web ukazuje okamžitý stav. Stáří dat se hlídá zvlášť za ČHMÚ a za IMGW, výpadek jednoho poskytovatele tedy nezešedí stanice druhého.
- **Mapa.** Filtr podle země a podle dílčích povodí PL-01 až PL-16 vedle českých povodí II. řádu, legenda po zemích a hledání v polských názvech i bez diakritiky („glogow“ najde Głogów). Detail polské stanice ukazuje grafy jako u české stanice, charakteristické stavy a průtoky IMGW, měsíční normály, kalendář ledových jevů jednotlivých zim a povinné uvedení zdroje. Několik stanic, většinou jezerních (21. 12. 2026 jich bylo deset), IMGW uvádí bez souřadnic. Jsou proto jen v seznamu a legenda mapy je počítá zvlášť.
- **Přehled.** Přepínač Celé povodí, Česko a Polsko vybere, čí stanice, předpovědi a výstrahy karty ukazují (třeba adresa `#/prehled?uzemi=imgw` otevře rovnou Polsko). Předpovědi IMGW jsou v tabulce po dnech i se změnou proti poslednímu měření a první jsou stanice, kde má hladina dosáhnout výstražného nebo poplachového stavu. Předpovědi ČHMÚ jsou po hodinách, tabulka vedle proto ukazuje nejvyšší očekávanou hodnotu a kdy nastane. Karta s přesností ukazuje průměrnou chybu předpovědí ČHMÚ a IMGW za poslední rok vedle chyby setrvalosti. Druhý závěrový profil jsou Gozdowice na dolní Odře pod Vartou, poslední stanice na Odře s měřeným průtokem.
- **Analýza.** Průtok za poslední den, týden nebo měsíc proti normálu na mapě celého povodí se stejným přepínačem území. Polské normály jsou průměry měsíčních průtoků IMGW za 1991–2020. Ve srovnání stanic se hraniční řeky hledají pod českým i polským názvem (Olše a Olza). U polské stanice navíc kulminace a minima z půlročních charakteristik, výskyt výstražného a poplachového stavu nebo sucha po letech a ledové jevy po zimách a desetiletích.

Obrysy polských dílčích povodí pro mapu se kvůli licenci HydroSHEDS nešíří a vytvoříte si je jednou sami. Mapa funguje i bez nich, jen bez hranic polských povodí.

```bash
python vymez_povodi_imgw.py --jen-obrysy
```

Skript k tomu potřebuje vrstvu HydroBASINS z předchozího oddílu a seznam stanic nemění. Zjednodušené obrysy (asi 130 kB) zapíše do `frontend/data/povodi_imgw.geojson` a českou část povodí z nich odečte podle `frontend/data/povodi.geojson`, aby se česká a polská povodí nepřekrývala. Ústí Odry (PL-16) v HydroBASINS vlastní jednotky nemá, obrys proto nemá. Obrysy se obnoví i při každém běhu `python vymez_povodi_imgw.py` bez `--nanecisto`.

## Ovládání webu

- **Rozdělení stránek.** Přehled a Analýza mají oddíly s nadpisem a tlačítka v hlavičce stránky na ně skočí. Co platí pro celé povodí nebo jeho část, je v modrých kartách spojených do jednoho celku. Co platí pro jednu stanici, je v zeleném rámečku s jejím názvem. V Přehledu jsou to Bohumín a Gozdowice, v Analýze vybraná stanice i se srovnáním. Hlavička rámečku v Analýze zůstává nahoře i při posouvání a veličina přepnutá v ní platí pro všechny karty rámečku. Oddíly a rámečky vytváří soubor `frontend/js/oddily.js`.
- **Vysvětlivky.** Pojmy s tečkovaným podtržením (třeba vodní stav, SNQ nebo percentil) mají krátkou vysvětlivku. Ukáže se po najetí myší, po ťuknutí na telefonu nebo klávesou Enter. Texty jsou česky a anglicky v souboru `frontend/js/pojmy.js` a další pojem stačí přidat tam.
- **Čtení z grafu.** Místo, pro které platí hodnoty v bublině, označuje v grafu svislá přerušovaná čára, která se pohybuje s kurzorem. Na telefonu ji ukáže ťuknutí nebo přidržení prstu.
- **Srovnání stanic.** V Analýze jde do jednoho grafu přidat kolik stanic je potřeba, hledáním, nebo tlačítkem najednou celou řeku či nejbližší stanici. Tabulka pod grafem je zároveň legenda. Řadu v ní jde skrýt, odebrat nebo najetím zvýraznit a hodnoty v tabulce odpovídají místu, na které v grafu ukazuje kurzor. Období je posledních 30 nebo 90 dní, 12 měsíců, 10 let, celá řada nebo kterýkoli rok. Osa může být v m³/s, v procentech průměru stanice nebo v l/s na km² povodí (jen u stanic, u kterých je plocha povodí známá), u vodního stavu v centimetrech nebo jako odchylka od průměru, a u průtoku i logaritmická. Stanice a nastavení jsou v adrese stránky, srovnání jde tedy uložit do záložek nebo poslat.

## Odra, přítoky a viditelnost vrstev

Na mapě je silnou čarou zvýrazněný celý tok Odry od pramene v Oderských vrších po vstup do Štětínského zálivu (853 km) a u Štětína i východní rameno Odra Wschodnia s Regalicí, na kterém leží stanice Gryfino a Regalica Szczecin. Tenčí a světlejší čarou jsou zakreslené řeky a potoky, na kterých leží ostatní stanice. Je vidět, proč stanice zabírají velkou část Polska a proč jsou i u Liberce, odkud voda teče Lužickou Nisou do Odry. Dohromady je to 192 toků v délce skoro 10 000 km od pramene po ústí, 119 jezer a nádrží, kterými řeky protékají nebo na kterých leží stanice, a Štětínský záliv. Toky dlouhé aspoň 100 km (Varta, Noteć, Bobr, Lužická Nisa a dalších 16) mají čáru o něco silnější.

Tok pod myší se zvýrazní a popisek ukáže jeho jméno a cestu vody až do Odry nebo do moře, třeba Smědá (Witka) → Lužická Nisa → Odra. Kliknutí na řeku nebo jezero vybere povodí, které leží pod nimi. Obrysy povodí jsou šedé, aby se s řekami nepletly.

Panel **Viditelnost vrstev** vpravo nahoře má posuvník pro stanice, pro Odru a pro přítoky s jezery od 0 do 100 % po pěti procentech, takže jde zobrazit jen řeky, jen stanice nebo cokoli mezi tím. Na 0 % se vrstva skryje úplně a její čáry nebo značky pak nejdou najet myší, značky stanic ani vybrat klávesnicí. Stanice otevřená v detailu zůstává vidět vždy. Nastavení si pamatuje prohlížeč (klíč `viditelnost-vrstev` v `localStorage`). Na počítači je panel otevřený jako legenda, na telefonu se otevírá tlačítkem s ikonou vrstev.

Stejné řeky, přítoky, jezera a stanice má i mapa v Analýze, jen značky stanic jsou na ní obarvené podle průtoku proti normálu. Obě mapy sdílejí kód v souboru `frontend/js/zaklad-mapy.js`. Panel na mapě v Analýze má navíc posuvník pro interpolaci mezi stanicemi (viz [další oddíl](#interpolace-mezi-stanicemi)) a jeho nastavení se ukládá zvlášť (klíč `viditelnost-vrstev-analyza`).

Odra je v souboru `frontend/data/odra.geojson` (130 kB), přítoky a jezera v `frontend/data/pritoky.geojson` (1,9 MB, server ho posílá zkomprimovaný na 0,6 MB). Oba soubory vznikly jednorázově 22. a 23. 12. 2026 z OpenStreetMap přes otevřená data Overture Maps (vydání 2026-12-16.0, téma base, typ water). Tok se poskládal z úseků se jménem řeky, mezery bez jména a cesty přes jezera se doplnily podle vodní sítě. Odra je zjednodušená s tolerancí 2 m, přítoky 10 m. U každého přítoku soubor uvádí, kam se vlévá (vlastnost `do`) a jak je dlouhý (`km`).

Linie jsou zkontrolované proti stanicím. Ze 400 stanic se souřadnicemi jich 390 leží do 100 m od svého toku nebo jezera. Zbylých deset stojí u široké Odry a Regalice, u soutoků (Santok, Kostrzyn, Rybnik Stodoły) a v ústích do Baltu, nejdál Bielinek (632 m). U 282 polských stanic se porovnala i vzdálenost od ústí změřená po linii s kilometráží, kterou uvádí IMGW. Medián rozdílu je 0,14 km a největší rozdíl 3,5 km (horní Bobr). Když ČHMÚ nebo IMGW přidá stanici na řece, která v souboru ještě není, stačí do něj připsat další prvek se stejnými vlastnostmi. Testy hlídají, že cesty po proudu navazují a že na mapě nechybí toky ze seznamů stanic.

Oba soubory jsou odvozené databáze z OpenStreetMap, a proto pro ně platí licence ODbL 1.0, ne MIT. Uvedení zdroje je přímo v souborech, v dialogu O platformě a v atribuci mapy (odkaz na OpenStreetMap). Když některý soubor chybí, mapa funguje dál, jen bez dané vrstvy a jejího posuvníku.

## Interpolace mezi stanicemi

Mapa v Analýze umí vybarvit i místa mezi stanicemi. Je to pokus a výsledek je odhad, ne měření. Vrstvu jde posuvníkem zeslabit nebo úplně skrýt.

- **Co se interpoluje.** Průtok v procentech dlouhodobého průměru, tedy stejné číslo, podle kterého jsou obarvené značky stanic. Průtok v m³/s se mezi stanicemi interpolovat nedá, protože závisí hlavně na velikosti řeky. O kilometr vedle Odry se stovkami m³/s může téct potok, který má desetinu m³/s.
- **Jak se počítá.** Metodou inverzních vzdáleností (IDW). Odhad je vážený průměr logaritmů poměrů všech stanic a váha stanice ve vzdálenosti d kilometrů je 1 / (d² + 5²). Díky logaritmům je polovina normálu od normálu stejně daleko jako jeho dvojnásobek. Poměry mimo 10 až 1 000 % se na tyto meze zkrátí, aby jedna nádrž nepřebila celé okolí.
- **Kam barva sahá.** Jen dovnitř povodí a jen tam, kde je dost blízko stanice. Od 35 km k nejbližší stanici barva slábne a v 60 km končí. Bez polských obrysů, které si každý vytváří sám, se drží do 25 km od stanic.
- **Přesnost.** Vyzkoušená na měsíčních průtocích 187 stanic IMGW z let 1991–2025 (418 měsíců, 76 516 hodnot) tak, že se každá stanice vynechala a odhadla z ostatních. Chyby jsou v procentních bodech. Pod mapou je stejná zkouška spočítaná z dat, která mapa zrovna ukazuje.

| Odhad | Medián chyby | Průměrná absolutní chyba |
|---|---|---|
| průměr všech stanic | 19,5 | 30,4 |
| hodnota nejbližší stanice | 17,4 | 27,8 |
| IDW použitá na webu | 14,4 | 22,6 |
| IDW s větší váhou stanic na stejné řece (jen zkouška, na webu není) | 11,3 | 19,3 |

Interpolace podle vzdálenosti se nejvíc plete na velkých řekách, které určuje voda z celého povodí nad stanicí, ne počasí v okolí. U 19 stanic s průměrným průtokem aspoň 50 m³/s by větší váha stanic na stejné řece snížila medián chyby z 12,0 na 4,4 bodu.

## Souřadnice a mapové zobrazení

Všechny podklady jsou v zeměpisných souřadnicích WGS 84 (EPSG:4326), tedy stanice ČHMÚ i IMGW, rozvodnice, obrysy povodí, řeky i jezera. Do roviny mapy je převádí až knihovna Leaflet při kreslení, a to do projekce Web Mercator (EPSG:3857), ve které jsou i dlaždice OpenStreetMap. Všechny vrstvy projdou stejným převodem, a proto na sebe sedí.

- **Mercator a Web Mercator nejsou totéž.** Web Mercator počítá s koulí, i když do něj vstupují šířky měřené na elipsoidu WGS 84, kdežto Mercatorovo zobrazení (EPSG:3395) počítá s elipsoidem. Kdyby se obě projekce spletly, posunuly by se body v povodí Odry na mapě o 33 až 35 km severojižně, ve skutečnosti asi o 21 km.
- **V rovině mapy se neměří.** Web Mercator natahuje délky, na 49,5° severní šířky 1,54krát a na 54° 1,70krát. Vzdálenosti mezi stanicemi se proto počítají po povrchu Země, skript pro polská povodí měří v projekci EPSG:3035 a měřítko na mapě platí pro její střed.
- **Obrázek přes mapu.** Interpolace je obrázek, který mapa natáhne mezi severní a jižní okraj povodí. Jeho řádky jsou pravidelné v rovině Web Mercatoru. Kdyby byly pravidelné ve stupních, posunul by se střed povodí asi o 6 km.
- **S-JTSK.** Česká data bývají i v Křovákově zobrazení (EPSG:5514), data ČHMÚ použitá tady ale ne. Kdyby taková vrstva přibyla, je potřeba ji nejdřív převést do WGS 84.

Že nikde posun nevzniká, je vidět na řekách. Pocházejí z jiného zdroje než stanice, a přesto 390 ze 400 stanic leží do 100 m od svého toku. Převod do Web Mercatoru hlídají testy v `testy.html` proti hodnotám knihovny PROJ.

## Přehled příkazů

| Příkaz | Popis |
|---|---|
| `python -m backend.api` | Spuštění webového serveru a REST API (`--host`, `--port`, `--databaze`) |
| `python -m backend.pipeline.run` | Jedno kolo stahování z ČHMÚ a IMGW (`--od`, `--historie`, `--hodinova`, `--zkouska`, `--podrobne`, `--bez-imgw`, `--jen-imgw`, `--imgw-denni`, `--imgw-telemetrie`, `--imgw-predpovedi`) |
| `python -m backend.pipeline.load <cesta>` | Ruční import JSON/CSV souborů ČHMÚ a souborů IMGW včetně archivu do databáze |
| `python -m backend.db` | Výpis přehledu tabulek a obsahu SQLite databáze |
| `python -m backend.pipeline.povodi` | Kontrola polohy stanic vůči vrstvě rozvodnic povodí Odry |
| `python -m unittest` | Spuštění automatických testů backendu |
| `python vymez_povodi.py` | Jednorázové vymezení stanic povodí (`--inspect` pro náhled vstupů) |
| `python vymez_povodi_imgw.py` | Výběr polských stanic IMGW v povodí Odry a jejich dílčí povodí podle HydroBASINS (`--nanecisto`, `--seznam`), obrysy polských povodí pro mapu (`--jen-obrysy`) |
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
│       ├── fetch.py               HTTP stahování souborů ze serveru ČHMÚ, z API a z archivu IMGW (retry, atomický zápis)
│       ├── parse.py               parsování a validace souborů ČHMÚ (JSON/CSV) a souborů IMGW
│       ├── load.py                zápis naparsovaných dat a metadat do SQLite
│       ├── run.py                 orchestrace jednoho kola stahování
│       ├── imgw.py                stahování polských stanic IMGW (soubory k zápisu, zápis, archiv)
│       ├── imgw_archiv.py         starší data IMGW z archivu po hydrologických letech (denní data, telemetrie)
│       ├── imgw_komunikat.py      předpovědi vodních stavů z denního komunikátu IMGW (PDF) a jejich archiv
│       ├── imgw_vystrahy.py       hydrologické výstrahy IMGW pro povodí Odry
│       └── povodi.py              prostorové určení příslušnosti stanic k povodí Odry
├── frontend/
│   ├── index.html                 hlavní stránka aplikace (HTML/CSS/ES moduly bez build kroku)
│   ├── testy.html                 testy čistých JS funkcí v prohlížeči
│   ├── css/                       styly aplikace, komponent a barevných tokenů
│   ├── js/                        aplikační logika, mapa, grafy, přehled, analýza, překlad CZ/EN
│   ├── data/povodi.geojson        zjednodušené obrysy povodí II. řádu pro mapu
│   ├── data/povodi_imgw.geojson   obrysy polských dílčích povodí, vytváří se lokálně (vymez_povodi_imgw.py --jen-obrysy, není v Gitu)
│   ├── data/odra.geojson          linie Odry z OpenStreetMap pro zvýraznění na mapě (licence ODbL)
│   ├── data/pritoky.geojson       přítoky Odry a jezera z OpenStreetMap (licence ODbL)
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

- **Python:** FastAPI, uvicorn, openpyxl, tzdata, pypdf (denní komunikát IMGW v PDF), geopandas a pyogrio (prostorové vymezení a kontrola nových stanic), httpx2 (testy API).
- **Frontend:** Leaflet 1.9.4 (BSD-2), Chart.js 4.5.1 (MIT), tokeny a komponenty Material 3 z `@material/web` 2.5.0 (Apache 2.0), ikony Material Symbols (Apache 2.0), písmo Roboto Flex (SIL OFL 1.1). Texty licencí jsou uloženy u příslušných knihoven ve složce `frontend/vendor/`.
- **Data a mapové podklady:** hydrologická data a vrstva rozvodnic ČHMÚ (CC BY 4.0); hydrologická data polských stanic IMGW-PIB (podle podmínek IMGW s uvedením zdroje, viz začátek README); dílčí povodí polských stanic podle HydroBASINS (licence HydroSHEDS, viz níže); mapový podklad, linie Odry a přítoků a obrysy jezer © OpenStreetMap contributors (ODbL), linie a obrysy získané přes Overture Maps Foundation.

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

Licence MIT se vztahuje jen na vlastní kód tohoto repozitáře. Knihovny třetích stran ve složce `frontend/vendor/` mají vlastní licence uvedené v oddílu výše. Data ČHMÚ v repozitáři (vrstva rozvodnic, katalog stanic a z nich odvozené soubory vymezení a obrysu povodí) zůstávají pod licencí CC BY 4.0. Kódy dílčích povodí polských stanic jsou odvozené z HydroBASINS a platí pro ně podmínky HydroSHEDS uvedené výše. Totéž platí pro obrysy polských povodí, které si každý vytváří lokálně. Linie řek a obrysy jezer (`frontend/data/odra.geojson` a `frontend/data/pritoky.geojson`) jsou odvozené z OpenStreetMap a jsou k dispozici pod licencí [Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/1-0/), © přispěvatelé OpenStreetMap.

---