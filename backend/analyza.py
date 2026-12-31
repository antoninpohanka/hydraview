# Dlouhodobá statistická analýza stanic a povodí pro záložku Analýza.
# Vychází z denní řady (ověřené denní průměry ČHMÚ nebo denní data z archivu IMGW, kde chybí, doplněné
# z hodinových a provozních dat). U polských stanic přidává roční extrémy a ledové jevy z charakteristik IMGW.

import math
import re
from datetime import date, datetime, timedelta, timezone
from statistics import median, quantiles

from backend import dotazy

# neúplné měsíce a roky nebereme do průměrů, aby nezkreslovaly
MIN_DNU_MESICE = 20
MIN_DNU_ROKU = 330
KLOUZAVY_PRUMER = 10          # let
MIN_LET_V_OKNE = 7            # kolik úplných let musí v okně být
NEJ = 10                      # počet let v žebříčcích extrémů
MIN_LET_PRO_PERCENTILY = 10   # pod 10 let se místo p10-p90 používá min-max
MIN_POKRYTI_CHMU = 0.9        # min. pokrytí období pro srovnání s Qa z ČHMÚ (i s SSQ z IMGW)

DNI_POVODI = 30


def denni_rada(spojeni, stanice_id: str, velicina: str) -> list[tuple[date, float, bool]]:
    # ověřená denní řada (QD/HD/TD) má přednost; hodinové a 10min řady dotazujeme jen v chybějících úsecích
    body = {}
    for kod, krok_rady, overeno in dotazy._zdroje(velicina, "den"):
        if krok_rady == "den":
            for ts, hodnota in spojeni.execute("""
                    SELECT ts, value FROM observation
                    WHERE station_id = ? AND tscon_id = ? AND ts >= '1800-01-01T00:00:00Z'
                      AND ts < '2200-01-01T00:00:00Z' AND value IS NOT NULL
                    ORDER BY ts
                    """, (stanice_id, kod)):
                den = date.fromisoformat(ts[:10])
                if den not in body:
                    body[den] = (hodnota, overeno)
            continue
        prvni = spojeni.execute("""
            SELECT ts FROM observation
            WHERE station_id = ? AND tscon_id = ? AND ts >= '1800-01-01T00:00:00Z' AND ts < '2200-01-01T00:00:00Z'
            ORDER BY ts ASC LIMIT 1
        """, (stanice_id, kod)).fetchone()
        if prvni is None:
            continue
        posledni = spojeni.execute("""
            SELECT ts FROM observation
            WHERE station_id = ? AND tscon_id = ? AND ts >= '1800-01-01T00:00:00Z' AND ts < '2200-01-01T00:00:00Z'
            ORDER BY ts DESC LIMIT 1
        """, (stanice_id, kod)).fetchone()
        for od_useku, do_useku in _chybejici_useky(date.fromisoformat(prvni[0][:10]),
                                                   date.fromisoformat(posledni[0][:10]), body):
            for den_text, prumer in spojeni.execute("""
                    SELECT substr(ts, 1, 10) AS den, AVG(value) FROM observation
                    WHERE station_id = ? AND tscon_id = ? AND ts >= ? AND ts < ? AND value IS NOT NULL
                    GROUP BY den
                    """, (stanice_id, kod, f"{od_useku.isoformat()}T00:00:00Z",
                          f"{(do_useku + timedelta(days=1)).isoformat()}T00:00:00Z")):
                den = date.fromisoformat(den_text)
                if den not in body and prumer is not None:
                    body[den] = (dotazy._zaokrouhli(prumer), overeno)
    return [(den, hodnota, overeno) for den, (hodnota, overeno) in sorted(body.items())]


# souvislé úseky dnů v [od, do], které ještě nejsou v body (krátké přestávky sloučí kvůli menšímu počtu dotazů)
def _chybejici_useky(od: date, do: date, hotove: dict) -> list[tuple[date, date]]:
    if not hotove:
        return [(od, do)]
    useky = []
    den = od
    konec = timedelta(days=1)
    while den <= do:
        if den not in hotove:
            if useky and (den - useky[-1][1]).days <= 14:
                useky[-1] = (useky[-1][0], den)
            else:
                useky.append((den, den))
        den += konec
    if len(useky) > 32:
        return [(useky[0][0], useky[-1][1])]
    return useky


def dostupne_veliciny(spojeni, stanice_id: str) -> list[str]:
    mozne = []
    for velicina in ("Q", "H", "T"):
        kody = [kod for kod, _, _ in dotazy._zdroje(velicina, "den")]
        if any(spojeni.execute("SELECT 1 FROM observation WHERE station_id = ? AND tscon_id = ? AND value IS NOT NULL LIMIT 1",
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
    imgw = stanice.get("zdroj") == "imgw"

    vysledek = {
        "stanice": stanice["id"],
        "zdroj": "imgw" if imgw else "chmu",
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
        "extremy": None, "dny": None, "imgw": None,
    }
    if imgw:
        vysledek["imgw"] = _udaje_imgw(spojeni, stanice["id"], velicina, rada)
    if not rada:
        return vysledek
    vysledek.update(
        uplnost=_uplnost(rada, dnes),
        zakladni=_zakladni(rada),
        mesice=_mesice(rada),
        roky=_roky(rada),
        extremy=_extremy(rada),
    )
    if imgw:
        vysledek["dny"] = _dny_ve_stavech_imgw(rada, velicina, limity) if limity else None
    else:
        vysledek["chmu"] = _srovnani_s_chmu(spojeni, stanice["id"], rada) if velicina == "Q" else None
        vysledek["dny"] = _dny_ve_stavech(rada, velicina, limity, stanice.get("spa_podle")) if limity else None
    return vysledek


def _z(cislo):
    return dotazy._zaokrouhli(cislo)


# fsum místo statistics.mean (ten je přes zlomky na desítkách tisíc dnů pomalý)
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


# sloučí sousední roky do úseků, např. [1945, 1946, 1947] -> [[1945, 1947]]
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
    nejmensi = min(rada, key=lambda d: d[1])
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


# porovnání spočítaného průměru s dlouhodobým Qa od ČHMÚ za stejné období
def _srovnani_s_chmu(spojeni, stanice_id: str, rada) -> dict | None:
    radek = spojeni.execute("SELECT value, period FROM characteristic WHERE station_id = ? AND char_type = 'QA'",
                            (stanice_id,)).fetchone()
    if radek is None or radek[0] is None:
        return None
    hodnota, obdobi = radek
    roky = re.findall(r"\d{4}", obdobi or "")
    if len(roky) != 2 or int(roky[0]) > int(roky[1]):
        return {"chmu": hodnota, "obdobi": obdobi, "od": None, "do": None, "z_dat": None, "pokryti": None,
                "min_pokryti": MIN_POKRYTI_CHMU}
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


# údaje z charakteristik IMGW pro zvolenou veličinu (roční extrémy, NN až WW, srovnání SS a ledové jevy)
def _udaje_imgw(spojeni, stanice_id: str, velicina: str, rada) -> dict:
    roky = dotazy.rocni_imgw(spojeni, stanice_id, velicina)
    charakteristicke = dotazy._charakteristicke(roky)
    jevy = dotazy.ledove_jevy(spojeni, stanice_id)
    return {
        "rocni": [roky[rok] for rok in sorted(roky)],
        "charakteristicke": charakteristicke,
        "srovnani": _srovnani_s_imgw(rada, charakteristicke),
        "obdobi_normalu": dotazy.OBDOBI_NORMALU,
        "min_let_normalu": dotazy.MIN_LET_NORMALU,
        "zimy": jevy["zimy"],
        "skupiny_ledu": jevy["skupiny"],
    }


# průměr SS za normálové období proti průměru denních dat v DB (1. 11. 1990 až 31. 10. 2020)
def _srovnani_s_imgw(rada, charakteristicke: dict | None) -> dict | None:
    if not charakteristicke or charakteristicke["SS"] is None:
        return None
    od, do = dotazy.NORMAL_OD, dotazy.NORMAL_DO
    zacatek, konec = date(od - 1, 11, 1), date(do, 10, 31)
    v_obdobi = [h for den, h, _ in rada if zacatek <= den <= konec]
    return {
        "imgw": charakteristicke["SS"],
        "obdobi": dotazy.OBDOBI_NORMALU,
        "od": od,
        "do": do,
        "z_dat": _z(mean(v_obdobi)) if v_obdobi else None,
        "pokryti": round(len(v_obdobi) / ((konec - zacatek).days + 1), 4),
        "min_pokryti": MIN_POKRYTI_CHMU,
    }


# měsíční průběh: pásmo z ostatních let vs. poslední rok s aspoň jedním měsíčním průměrem (začátkem ledna tedy loňský)
def _mesice(rada) -> dict:
    po_mesicich = {}
    for den, hodnota, _ in rada:
        po_mesicich.setdefault((den.year, den.month), []).append(hodnota)
    prumery = {klic: mean(h) for klic, h in po_mesicich.items() if len(h) >= MIN_DNU_MESICE}
    rok = max(prumery, default=(rada[-1][0].year, None))[0]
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


# roční průměry a extrémy + 10letý klouzavý průměr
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


# bereme i neúplné roky, povodeň v nich být mohla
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


# počty dní v SPA a suchu podle aktuálních limitů (pravidla jako v dotazy.urci_stav)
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


# počty dní ve výstražném/poplachovém stavu (H) a v suchu pod SNQ (Q), pravidla jako dotazy.urci_stav_imgw
def _dny_ve_stavech_imgw(rada, velicina: str, limity: dict) -> dict | None:
    vystrazny, poplachovy, sucho = limity.get("vystrazny"), limity.get("poplachovy"), limity.get("sucho")
    if velicina == "H" and vystrazny is None and poplachovy is None:
        return None
    if velicina == "Q" and sucho is None:
        return None
    roky = {}
    for den, hodnota, _ in rada:
        rok = roky.setdefault(den.year, {"rok": den.year, "dni": 0, "sucho": 0, "pl_vystrazny": 0,
                                         "pl_poplachovy": 0})
        rok["dni"] += 1
        if velicina == "H":
            if poplachovy is not None and hodnota >= poplachovy:
                rok["pl_poplachovy"] += 1
            elif vystrazny is not None and hodnota >= vystrazny:
                rok["pl_vystrazny"] += 1
        elif hodnota < sucho:
            rok["sucho"] += 1
    return {
        "druh": "imgw",
        "limity": {"vystrazny": vystrazny, "poplachovy": poplachovy, "sucho": sucho},
        "katalog": limity.get("katalog"),
        "obdobi_sucha": limity.get("obdobi"),
        "spa_podle": "H",
        "roky": [roky[r] for r in sorted(roky)],
    }


# průměrný průtok za posledních N dní proti měsíčním normálům (QM_AVG u ČHMÚ, průměr IMGW za normálové období)
# procento vyjde jen u stanic, které mají data aspoň ze dvou třetin těch dní
def povodi_proti_normalu(spojeni, dni: int = DNI_POVODI, zdroj: str = "chmu") -> dict:
    nejnovejsi = dotazy.nejnovejsi_mereni(spojeni, zdroj)
    vysledek = {"zdroj": zdroj, "od": None, "do": None, "dni": dni, "min_dni": math.ceil(dni * 2 / 3),
                "obdobi_normalu": None, "stanice": []}
    if nejnovejsi is None:
        return vysledek
    konec = dotazy.z_textu(nejnovejsi)
    od = konec.date() - timedelta(days=dni - 1)
    vysledek.update(od=od.isoformat(), do=konec.date().isoformat())

    if zdroj == "imgw":
        normaly = _normaly_imgw(spojeni)
        vysledek["obdobi_normalu"] = dotazy.OBDOBI_NORMALU if normaly else None
        stanice = spojeni.execute("""
            SELECT s.station_id, s.dbc, s.name, s.stream, i.basin, s.lat, s.lon
            FROM station s JOIN station_imgw i ON i.station_id = s.station_id
            WHERE i.basin IS NOT NULL ORDER BY i.basin, s.dbc""").fetchall()
    else:
        normaly, obdobi = {}, {}
        for station_id, mesic, hodnota, per in spojeni.execute("""
                SELECT c.station_id, c.param, c.value, c.period FROM characteristic c
                JOIN station s ON s.station_id = c.station_id
                WHERE s.chp_2 IS NOT NULL AND c.char_type = 'QM_AVG'"""):
            normaly.setdefault(station_id, {})[mesic] = hodnota
            obdobi[per] = obdobi.get(per, 0) + 1
        vysledek["obdobi_normalu"] = max(obdobi, key=obdobi.get) if obdobi else None
        stanice = spojeni.execute("""
            SELECT station_id, dbc, name, stream, chp_2, lat, lon FROM station
            WHERE chp_2 IS NOT NULL ORDER BY chp_2, dbc""").fetchall()

    konec_dne = konec.date()
    for station_id, dbc, nazev, tok, povodi, lat, lon in stanice:
        denni = _denni_q_v_okne(spojeni, station_id, od, konec_dne, nejnovejsi)
        mesicni = normaly.get(station_id, {})
        prumer = mean(denni.values()) if denni else None
        normy = [mesicni.get(den.month) for den in denni]
        normal = mean(normy) if denni and all(n is not None for n in normy) else None
        procent = None
        if prumer is not None and normal and len(denni) >= vysledek["min_dni"]:
            procent = round(prumer / normal * 100, 1)
        vysledek["stanice"].append({
            "stanice": station_id, "dbc": dbc, "nazev": nazev, "tok": tok, "povodi": povodi, "lat": lat, "lon": lon,
            "dni": len(denni), "prumer": _z(prumer), "normal": _z(normal), "procent": procent,
        })
    return vysledek


# denní průtoky v okně [od, konec_dne]: přednost má ověřené QD, z QH a provozního Q čteme jen chybějící dny
def _denni_q_v_okne(spojeni, station_id: str, od: date, do: date, nejnovejsi: str) -> dict[date, float]:
    hodnoty = {}
    for ts, hodnota in spojeni.execute("""
            SELECT ts, value FROM observation
            WHERE station_id = ? AND tscon_id = 'QD' AND ts >= ? AND ts <= ? AND value IS NOT NULL
            """, (station_id, f"{od.isoformat()}T00:00:00Z", f"{do.isoformat()}T23:59:59Z")):
        hodnoty[date.fromisoformat(ts[:10])] = hodnota
    for kod in ("QH", "Q"):
        useky = _chybejici_useky(od, do, hodnoty)
        if not useky:
            break
        for u_od, u_do in useky:
            do_text = min(nejnovejsi, f"{u_do.isoformat()}T23:59:59Z")
            for den_text, prumer in spojeni.execute("""
                    SELECT substr(ts, 1, 10) AS den, AVG(value) FROM observation
                    WHERE station_id = ? AND tscon_id = ? AND ts >= ? AND ts <= ? AND value IS NOT NULL
                    GROUP BY den""", (station_id, kod, f"{u_od.isoformat()}T00:00:00Z", do_text)):
                den = date.fromisoformat(den_text)
                if den not in hodnoty and prumer is not None:
                    hodnoty[den] = prumer
    return hodnoty


# měsíční normály průtoku polských stanic {stanice: {kalendářní měsíc: průměr}} z IMGW (všech 12 měsíců >= 20 let)
def _normaly_imgw(spojeni) -> dict:
    normaly = {}
    for station_id, poradi, prumer in spojeni.execute("""
            SELECT station_id, period, AVG(value) FROM period_imgw
            WHERE quantity = 'Q' AND stat = 2 AND period <= 12 AND hydro_year BETWEEN ? AND ?
            GROUP BY station_id, period HAVING COUNT(*) >= ?
            """, (dotazy.NORMAL_OD, dotazy.NORMAL_DO, dotazy.MIN_LET_NORMALU)):
        normaly.setdefault(station_id, {})[dotazy.kalendarni_mesic(poradi)] = prumer
    return {station_id: mesice for station_id, mesice in normaly.items() if len(mesice) == 12}
