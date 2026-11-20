# Analýza dlouhých řad pro záložku Analýza: úplnost dat, základní čísla, rok v měsících,
# vývoj po letech, největší povodně a sucha, dny ve stupních povodňové aktivity a v suchu
# a srovnání posledních dní s dlouhodobým průměrem v celém povodí. Jen čte.
#
# Všechno stojí na denní řadě stanice (denni_rada): ověřené denní průměry ČHMÚ mají přednost,
# kde chybí, průměr z ověřených hodinových, jinak z provozních desetiminutových dat. Je to
# stejný výběr jako v grafu s krokem den (dotazy.rada). Den je den v UTC.

import math
import re
from datetime import date, datetime, timedelta, timezone
from statistics import median, quantiles

from backend import dotazy

# Měsíc nebo rok s malým počtem dní by průměrem zkreslil srovnání (třeba jen zimní měsíce
# roku, kdy stanice začala měřit), proto se počítají jen dost úplné.
MIN_DNU_MESICE = 20
MIN_DNU_ROKU = 330
KLOUZAVY_PRUMER = 10          # let
MIN_LET_V_OKNE = 7            # klouzavý průměr jen z aspoň tolika úplných let z deseti
NEJ = 10                      # kolik let v tabulkách největších a nejmenších hodnot
MIN_LET_PRO_PERCENTILY = 10   # s méně roky je pásmo od nejmenší po největší hodnotu
MAX_DNU = 400 * 366           # pojistka pro dotazy._nacti_body, víc dní žádná stanice nemá
MIN_POKRYTI_CHMU = 0.9        # srovnání s průměrem ČHMÚ, jen když data pokrývají 90 % dní jeho období

DNI_POVODI = 30
MIN_DNU_POVODI = 20


def denni_rada(spojeni, stanice_id: str, velicina: str) -> list[tuple[date, float, bool]]:
    # _nacti_body je z dotazy.py: tentýž výběr řad jako pro graf, jen přes celou historii
    zacatek = datetime(1800, 1, 1, tzinfo=timezone.utc)
    konec = datetime(2200, 1, 1, tzinfo=timezone.utc)
    body, _ = dotazy._nacti_body(spojeni, stanice_id, velicina, "den", zacatek, konec, MAX_DNU)
    return [(date.fromisoformat(b["cas"][:10]), b["hodnota"], b["overeno"]) for b in body if b["hodnota"] is not None]


def dostupne_veliciny(spojeni, stanice_id: str) -> list[str]:
    mozne = []
    for velicina in ("Q", "H", "T"):
        kody = [kod for kod, (v, _, _) in dotazy.RADY.items() if v == velicina]
        if any(spojeni.execute("SELECT 1 FROM observation WHERE station_id = ? AND tscon_id = ? LIMIT 1",
                               (stanice_id, kod)).fetchone() for kod in kody):
            mozne.append(velicina)
    return mozne


def analyza_stanice(spojeni, stanice: dict, velicina: str | None = None, dnes: date | None = None) -> dict:
    dnes = dnes or datetime.now(timezone.utc).date()
    veliciny = dostupne_veliciny(spojeni, stanice["id"])
    if velicina is None:
        velicina = veliciny[0] if veliciny else "H"
    rada = denni_rada(spojeni, stanice["id"], velicina)
    limity = dotazy._limity(spojeni, stanice["id"]).get(stanice["id"], {}).get(velicina)

    vysledek = {
        "stanice": stanice["id"],
        "velicina": velicina,
        "nazev": dotazy.VELICINY[velicina],
        "jednotka": dotazy._jednotky(spojeni).get(dotazy.PROVOZNI[velicina]),
        "veliciny": veliciny,
        "dnes": dnes.isoformat(),
        "od": rada[0][0].isoformat() if rada else None,
        "do": rada[-1][0].isoformat() if rada else None,
        "dni": len(rada),
        "pravidla": {"min_dnu_mesice": MIN_DNU_MESICE, "min_dnu_roku": MIN_DNU_ROKU,
                     "klouzavy_prumer": KLOUZAVY_PRUMER, "min_let_v_okne": MIN_LET_V_OKNE},
        "uplnost": None, "zakladni": None, "chmu": None, "mesice": None, "roky": [],
        "extremy": None, "dny": None,
    }
    if not rada:
        return vysledek
    vysledek.update(
        uplnost=_uplnost(rada, dnes),
        zakladni=_zakladni(rada),
        chmu=_srovnani_s_chmu(spojeni, stanice["id"], rada) if velicina == "Q" else None,
        mesice=_mesice(rada),
        roky=_roky(rada),
        extremy=_extremy(rada),
        dny=_dny_ve_stavech(rada, velicina, limity, stanice.get("spa_podle")) if limity else None,
    )
    return vysledek


def _z(cislo):
    return dotazy._zaokrouhli(cislo)


# statistics.mean počítá přesnými zlomky a na desítkách tisíc dní je znatelně pomalý;
# fsum sčítá desetinná čísla bez hromadění zaokrouhlovací chyby a stačí.
def mean(hodnoty) -> float:
    hodnoty = list(hodnoty)
    return math.fsum(hodnoty) / len(hodnoty)


def _po_letech(rada) -> dict[int, list]:
    roky = {}
    for den, hodnota, overeno in rada:
        roky.setdefault(den.year, []).append((den, hodnota, overeno))
    return roky


def _dni_v_roce(rok: int) -> int:
    return (date(rok + 1, 1, 1) - date(rok, 1, 1)).days


# Kolik dní má každý rok od prvního do posledního data, a které roky chybí celé nebo z části.
def _uplnost(rada, dnes: date) -> dict:
    po_letech = _po_letech(rada)
    prvni, posledni = rada[0][0].year, rada[-1][0].year
    roky = []
    for rok in range(prvni, posledni + 1):
        dny = po_letech.get(rok, [])
        probiha = rok == dnes.year
        roky.append({
            "rok": rok,
            "dni": len(dny),
            "overenych": sum(1 for _, _, overeno in dny if overeno),
            "dni_v_roce": (dnes - date(rok, 1, 1)).days + 1 if probiha else _dni_v_roce(rok),
            "probiha": probiha,
        })
    chybi = _useky([r["rok"] for r in roky if r["dni"] == 0])
    neuplne = [r["rok"] for r in roky if 0 < r["dni"] < MIN_DNU_ROKU and not r["probiha"]]
    return {"roky": roky, "let": len(roky), "chybi": chybi, "neuplne": neuplne}


# [1945, 1946, 1947, 1960] -> [[1945, 1947], [1960, 1960]]
def _useky(roky: list[int]) -> list[list[int]]:
    useky = []
    for rok in roky:
        if useky and rok == useky[-1][1] + 1:
            useky[-1][1] = rok
        else:
            useky.append([rok, rok])
    return useky


def _zakladni(rada) -> dict:
    hodnoty = [h for _, h, _ in rada]
    nejmensi = min(rada, key=lambda d: d[1])          # při shodě první (nejstarší) den
    nejvetsi = max(rada, key=lambda d: d[1])
    desetiny = quantiles(hodnoty, n=10, method="inclusive") if len(hodnoty) >= 10 else None
    return {
        "prumer": _z(mean(hodnoty)),
        "median": _z(median(hodnoty)),
        "p10": _z(desetiny[0]) if desetiny else None,
        "p90": _z(desetiny[-1]) if desetiny else None,
        "minimum": {"hodnota": nejmensi[1], "datum": nejmensi[0].isoformat()},
        "maximum": {"hodnota": nejvetsi[1], "datum": nejvetsi[0].isoformat()},
        "dni": len(hodnoty),
        "overenych": sum(1 for _, _, overeno in rada if overeno),
    }


# Dlouhodobý průměrný průtok Qa podle ČHMÚ proti průměru ze stažených denních dat za stejné
# referenční období (třeba 1991 - 2020). Kontrola, že data i výpočet sedí.
def _srovnani_s_chmu(spojeni, stanice_id: str, rada) -> dict | None:
    radek = spojeni.execute("SELECT value, period FROM characteristic WHERE station_id = ? AND char_type = 'QA'",
                            (stanice_id,)).fetchone()
    if radek is None or radek[0] is None:
        return None
    hodnota, obdobi = radek
    roky = re.findall(r"\d{4}", obdobi or "")
    if len(roky) != 2:
        return {"chmu": hodnota, "obdobi": obdobi, "od": None, "do": None, "z_dat": None, "pokryti": None}
    od, do = int(roky[0]), int(roky[1])
    v_obdobi = [h for den, h, _ in rada if od <= den.year <= do]
    dni_obdobi = (date(do + 1, 1, 1) - date(od, 1, 1)).days
    return {
        "chmu": hodnota,
        "obdobi": obdobi,
        "od": od,
        "do": do,
        "z_dat": _z(mean(v_obdobi)) if v_obdobi else None,
        "pokryti": round(len(v_obdobi) / dni_obdobi, 4),
        "min_pokryti": MIN_POKRYTI_CHMU,
    }


# Rok v měsících: obvyklé rozpětí měsíčních průměrů (z ostatních let) a poslední rok řady.
def _mesice(rada) -> dict:
    po_mesicich = {}
    for den, hodnota, _ in rada:
        po_mesicich.setdefault((den.year, den.month), []).append(hodnota)
    prumery = {klic: mean(h) for klic, h in po_mesicich.items() if len(h) >= MIN_DNU_MESICE}
    rok = rada[-1][0].year
    mesice = []
    for mesic in range(1, 13):
        hodnoty = sorted(p for (r, m), p in prumery.items() if m == mesic and r != rok)
        mesice.append({"mesic": mesic, "let": len(hodnoty), "hodnoty": hodnoty, "letos": _z(prumery.get((rok, mesic)))})
    percentily = all(m["let"] >= MIN_LET_PRO_PERCENTILY for m in mesice)
    for m in mesice:
        hodnoty = m.pop("hodnoty")
        if not hodnoty:
            m.update(median=None, dolni=None, horni=None)
        elif percentily:
            desetiny = quantiles(hodnoty, n=10, method="inclusive")
            m.update(median=_z(median(hodnoty)), dolni=_z(desetiny[0]), horni=_z(desetiny[-1]))
        else:
            m.update(median=_z(median(hodnoty)), dolni=_z(hodnoty[0]), horni=_z(hodnoty[-1]))
    return {"rok": rok, "pasmo": "p10_p90" if percentily else "min_max", "mesice": mesice}


# Roční průměr, maximum a minimum denních průměrů po letech (jen dost úplné roky) a u každého
# klouzavý průměr za posledních 10 let: vyhladí výkyvy jednotlivých let, takže je vidět vývoj.
def _roky(rada) -> list[dict]:
    roky = []
    for rok, dny in sorted(_po_letech(rada).items()):
        if len(dny) < MIN_DNU_ROKU:
            continue
        nejvetsi = max(dny, key=lambda d: d[1])
        nejmensi = min(dny, key=lambda d: d[1])
        roky.append({
            "rok": rok,
            "dni": len(dny),
            "prumer": _z(mean(h for _, h, _ in dny)),
            "maximum": nejvetsi[1], "maximum_datum": nejvetsi[0].isoformat(),
            "minimum": nejmensi[1], "minimum_datum": nejmensi[0].isoformat(),
        })
    podle_roku = {r["rok"]: r for r in roky}
    for r in roky:
        okno = [podle_roku[rok] for rok in range(r["rok"] - KLOUZAVY_PRUMER + 1, r["rok"] + 1) if rok in podle_roku]
        r["klouzavy"] = {klic: _z(mean(o[klic] for o in okno)) if len(okno) >= MIN_LET_V_OKNE else None
                         for klic in ("prumer", "maximum", "minimum")}
    return roky


# Největší a nejmenší denní průměr každého roku, seřazené: největší povodně a nejsušší roky.
# Tady se berou všechny roky s daty, i neúplné: i v nich se povodeň mohla stát.
def _extremy(rada) -> dict:
    nejvetsi, nejmensi = [], []
    for rok, dny in _po_letech(rada).items():
        vrchol = max(dny, key=lambda d: d[1])
        dno = min(dny, key=lambda d: d[1])
        nejvetsi.append({"rok": rok, "datum": vrchol[0].isoformat(), "hodnota": vrchol[1], "overeno": vrchol[2],
                         "dni": len(dny)})
        nejmensi.append({"rok": rok, "datum": dno[0].isoformat(), "hodnota": dno[1], "overeno": dno[2], "dni": len(dny)})
    nejvetsi.sort(key=lambda r: (-r["hodnota"], r["rok"]))
    nejmensi.sort(key=lambda r: (r["hodnota"], r["rok"]))
    return {"nejvetsi": nejvetsi[:NEJ], "nejmensi": nejmensi[:NEJ]}


# Kolik dní v roce byl denní průměr ve stupni povodňové aktivity nebo v suchu, podle dnešních
# limitů z katalogu. Stejná pravidla jako dotazy.urci_stav: stupeň od dosažení limitu, extrémní
# povodeň = 3. SPA a zároveň Q50, sucho u průtoku pod limitem, u vodního stavu nejvýš na něm.
def _dny_ve_stavech(rada, velicina: str, limity: dict, spa_podle: str | None) -> dict | None:
    stupne = [limity.get("spa1"), limity.get("spa2"), limity.get("spa3")]
    sucho, q50 = limity.get("sucho"), limity.get("q50")
    if all(s is None for s in stupne) and sucho is None:
        return None
    roky = {}
    for den, hodnota, _ in rada:
        rok = roky.setdefault(den.year, {"rok": den.year, "dni": 0, "sucho": 0, "spa1": 0, "spa2": 0,
                                         "spa3": 0, "extremni": 0})
        rok["dni"] += 1
        stupen = max((i for i, limit in enumerate(stupne, start=1) if limit is not None and hodnota >= limit), default=0)
        if stupen == 3 and q50 is not None and hodnota >= q50:
            rok["extremni"] += 1
        elif stupen:
            rok[f"spa{stupen}"] += 1
        elif sucho is not None and (hodnota < sucho if velicina == "Q" else hodnota <= sucho):
            rok["sucho"] += 1
    return {
        "limity": {k: limity.get(k) for k in ("sucho", "spa1", "spa2", "spa3", "q50")},
        "katalog": limity.get("katalog"),
        "spa_podle": spa_podle,
        "roky": [roky[r] for r in sorted(roky)],
    }


# Celé povodí: průměrný průtok za posledních 30 dní proti dlouhodobému průměru ČHMÚ pro tytéž
# měsíce (charakteristika QM_AVG, referenční období 1991 - 2020). Každý den má stejnou váhu:
# průměr denních průměrů a průměr měsíčních normálů těch dní.
def povodi_proti_normalu(spojeni, dni: int = DNI_POVODI) -> dict:
    nejnovejsi = dotazy.nejnovejsi_mereni(spojeni)
    vysledek = {"od": None, "do": None, "dni": dni, "min_dni": min(MIN_DNU_POVODI, dni), "obdobi_normalu": None,
                "stanice": []}
    if nejnovejsi is None:
        return vysledek
    konec = dotazy.z_textu(nejnovejsi)
    od = konec.date() - timedelta(days=dni - 1)
    vysledek.update(od=od.isoformat(), do=konec.date().isoformat())

    normaly, obdobi = {}, {}
    for station_id, mesic, hodnota, per in spojeni.execute("""
            SELECT c.station_id, c.param, c.value, c.period FROM characteristic c
            JOIN station s ON s.station_id = c.station_id
            WHERE s.chp_2 IS NOT NULL AND c.char_type = 'QM_AVG'"""):
        normaly.setdefault(station_id, {})[mesic] = hodnota
        obdobi[per] = obdobi.get(per, 0) + 1
    vysledek["obdobi_normalu"] = max(obdobi, key=obdobi.get) if obdobi else None

    for station_id, dbc, nazev, tok, povodi, lat, lon in spojeni.execute("""
            SELECT station_id, dbc, name, stream, chp_2, lat, lon FROM station
            WHERE chp_2 IS NOT NULL ORDER BY chp_2, dbc""").fetchall():
        denni = spojeni.execute("""
            SELECT substr(ts, 1, 10) AS den, AVG(value) FROM observation
            WHERE station_id = ? AND tscon_id = 'Q' AND ts >= ? AND ts <= ? AND value IS NOT NULL
            GROUP BY den""", (station_id, f"{od.isoformat()}T00:00:00Z", nejnovejsi)).fetchall()
        mesicni = normaly.get(station_id, {})
        prumer = mean(h for _, h in denni) if denni else None
        normy = [mesicni.get(int(den[5:7])) for den, _ in denni]
        normal = mean(normy) if denni and all(n is not None for n in normy) else None
        procent = None
        if prumer is not None and normal and len(denni) >= vysledek["min_dni"]:
            procent = round(prumer / normal * 100, 1)
        vysledek["stanice"].append({
            "stanice": station_id, "dbc": dbc, "nazev": nazev, "tok": tok, "povodi": povodi, "lat": lat, "lon": lon,
            "dni": len(denni), "prumer": _z(prumer), "normal": _z(normal), "procent": procent,
        })
    return vysledek
