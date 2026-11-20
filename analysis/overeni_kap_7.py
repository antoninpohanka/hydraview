# Ověření čísel v kapitole 7. Nic nemění, jen čte stažené soubory a vypisuje.
# Spuštění (se zapnutým .venv):             python analysis\overeni_kap_7.py
# Jinou složku projektu jde zadat parametrem: python analysis\overeni_kap_7.py C:\cesta\k\projektu
#
# Čte ověřené denní řady ze složky data/raw/historical/daily,
# charakteristiky ze složky data/raw/characteristic/hydrological_characteristic a limity z nejnovějšího katalogu
# v data/metadata. Co počítá záložka analýza, počítá funkcemi z backend/analyza.py,
# takže čísla vycházejí stejně. Zbytek (srovnání s charakteristikami, korelace, vodní stav při stejném průtoku)
# platforma nemá a je tu napsaný zvlášť.

import glob
import json
import math
import os
import sys
from datetime import date, timedelta
from statistics import median

# Bez parametru je složkou projektu ta nad analysis/, takže nezáleží, odkud se skript spustí.
KOREN = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, KOREN)
from backend import analyza # noqa: E402 (az po nastaveni cesty k projektu)

BOHUMIN, SVINOV = "0-203-1-294000", "0-203-1-257000"
DO_ROKU = 2025 # overena data, uzavrene obdobi
KALENDARNI = (date(1991, 1, 1), date(2020, 12, 31))
HYDROLOGICKE = (date(1990, 11, 1), date(2020, 10, 31))
PLOCHA = {BOHUMIN: 4661.57, SVINOV: 1614.72} # km2, historicka metadata (PLO_STA)

def rada(stanice: str, kod: str = "QD") -> list:
    body = {}
    for soubor in glob.glob(os.path.join(KOREN, "data", "raw", "historical", "daily", f"H_{stanice}_DQ_*.json")):
        with open(soubor, encoding="utf-8") as f:
            for ts in json.load(f)["tsList"]:
                if ts["tsConID"] != kod:
                    continue
                for cas, hodnota in ts["tsData"]["data"]["values"]:
                    den = date.fromisoformat(cas[:10])
                    if hodnota is not None and den.year <= DO_ROKU:
                        body[den] = hodnota

    # stejny tvar jako analyza.denni_rada: (den, hodnota, overeno)
    return [(d, body[d], True) for d in sorted(body)]

def charakteristiky(stanice: str, predpona: str) -> dict:
    cesta = os.path.join(KOREN, "data", "raw", "characteristic", "hydrological_characteristic",
                         f"{predpona}_{stanice}.json")
    with open(cesta, encoding="utf-8") as f:
        return {c["charType"]: c for c in json.load(f)["charList"]}


def limity(stanice: str) -> dict:
    katalog = sorted(glob.glob(os.path.join(KOREN, "data", "metadata", "meta1-*.json")))[-1]
    with open(katalog, encoding="utf-8") as f:
        data = json.load(f)["data"]["data"]
    hlavicka = data["header"].split(",")
    radek = dict(zip(hlavicka, next(r for r in data["values"] if r[0] == stanice)))
    return {"sucho": radek["DRYQ"], "spa1": radek["SPA1Q"], "spa2": radek["SPA2Q"], "spa3": radek["SPA3Q"],
            "q50": radek["SPA4Q"], "sucho_h": radek["DRYH"], "katalog": os.path.basename(katalog)}


def v_obdobi(r: list, obdobi: tuple) -> list:
    return [h for d, h, _ in r if obdobi[0] <= d <= obdobi[1]]


def tri_platne(cislo: float) -> float:
    return float(f"{cislo:.3g}")       # CHMU uvadi charakteristiky na tri platne cislice


# M-denni prutok: dosazeny nebo prekroceny v podilu M / 365,25 dni obdobi
def m_denni(hodnoty: list, m: int) -> float:
    serazene = sorted(hodnoty, reverse=True)
    return serazene[round(m / 365.25 * len(serazene)) - 1]


def korelace(x: list, y: list) -> float:
    mx, my = math.fsum(x) / len(x), math.fsum(y) / len(y)
    sxy = math.fsum((a - mx) * (b - my) for a, b in zip(x, y))
    return sxy / math.sqrt(math.fsum((a - mx) ** 2 for a in x) * math.fsum((b - my) ** 2 for b in y))


def stanice(oznaceni: str, nazev: str) -> list:
    print(f"\n===== {nazev} ({oznaceni}) =====")
    q = rada(oznaceni)
    z = analyza._zakladni(q)
    u = analyza._uplnost(q, date(DO_ROKU, 12, 31))
    print(f"7.1  {q[0][0]} až {q[-1][0]}, dní {z['dni']}, chybí celé roky {u['chybi']}, neúplné {u['neuplne']}")
    print(f"     průměr {z['prumer']}, medián {z['median']}, p10 {z['p10']}, p90 {z['p90']}")
    print(f"     minimum {z['minimum']}, maximum {z['maximum']}")
    for kod, popis in (("HD", "vodní stav"), ("TD", "teplota")):
        r = rada(oznaceni, kod)
        print(f"     {popis}: {r[0][0]} až {r[-1][0]}, dní {len(r)}; základní čísla {analyza._zakladni(r)}")

    # pasmo ze vsech let do DO_ROKU (tak ho v roce 2026 ukazuje platforma): pridany den roku 2026 se nepocita
    mesice = analyza._mesice(q + [(date(DO_ROKU + 1, 1, 1), 0.0, False)])["mesice"]
    print("7.2  měsíce (medián, p10, p90):", [(m["mesic"], m["median"], m["dolni"], m["horni"]) for m in mesice])
    posledni = analyza._mesice(q)
    print(f"     rok {posledni['rok']} proti ostatním:", [(m["mesic"], m["letos"], m["median"], m["dolni"]) for m in posledni["mesice"]])

    roky = analyza._roky(q)
    print("7.3  průměry období:", {f"{a}-{b}": round(analyza.mean(h for d, h, _ in q if a <= d.year <= b), 2)
                                   for a, b in ((1921, 1950), (1951, 1980), (1981, 2010), (1991, 2020), (2016, 2025))})
    for klic in ("prumer", "minimum", "maximum"):
        k = [(r["rok"], r["klouzavy"][klic]) for r in roky if r["klouzavy"][klic] is not None]
        print(f"     klouzavý průměr {klic}: nejmenší {min(k, key=lambda t: t[1])}, největší {max(k, key=lambda t: t[1])}, poslední {k[-1]}")
    print("     roky 2016-2025:", [(r["rok"], r["prumer"]) for r in roky if r["rok"] >= 2016])

    e = analyza._extremy(q)
    print("7.4  největší:", [(r["datum"], r["hodnota"]) for r in e["nejvetsi"]])
    print("     nejmenší:", [(r["datum"], r["hodnota"]) for r in e["nejmensi"]])
    lim = limity(oznaceni)
    dny = analyza._dny_ve_stavech(q, "Q", lim, "H")["roky"]
    soucty = {s: sum(r[s] for r in dny) for s in ("sucho", "spa1", "spa2", "spa3", "extremni")}
    print(f"     limity ({lim['katalog']}): {lim}; dny celkem: {soucty}")
    print("     nejvíc sucha:", [(r["rok"], r["sucho"]) for r in sorted(dny, key=lambda r: -r["sucho"])[:4]])
    print("     roky se 3. SPA nebo extrémní:", [(r["rok"], r["spa3"], r["extremni"]) for r in dny if r["spa3"] or r["extremni"]])
    ref = v_obdobi(q, KALENDARNI)
    pod = sum(1 for h in ref if h < lim["sucho"])
    print(f"     pod limitem sucha 1991-2020: {pod} z {len(ref)} dní, {pod / 30:.1f} dne za rok")

    mdq = charakteristiky(oznaceni, "CHAR_MDQ")["QM"]
    monq = charakteristiky(oznaceni, "CHAR_MONQ")["QM_AVG"]
    print(f"7.6  Qa ČHMÚ {mdq['Qa']} ({mdq['referencePeriod']})")
    for popis, obdobi in (("kalendářní", KALENDARNI), ("hydrologické", HYDROLOGICKE)):
        h = v_obdobi(q, obdobi)
        m = [(m_, chmu, m_denni(h, m_)) for m_, chmu in mdq["charData"]["data"]["values"]]
        mes = [(mes_, chmu, tri_platne(analyza.mean(x for d, x, _ in q if obdobi[0] <= d <= obdobi[1] and d.month == mes_)))
               for mes_, chmu in monq["charData"]["data"]["values"]]
        print(f"     {popis} roky: Qa {analyza.mean(h):.3f}; M-denní shod {sum(a == b for _, a, b in m)}/13, "
              f"rozdíly {[x for x in m if x[1] != x[2]]}")
        print(f"       měsíční shod {sum(a == b for _, a, b in mes)}/12, rozdíly {[x for x in mes if x[1] != x[2]]}")

    hd = {d: h for d, h, _ in rada(oznaceni, "HD")}
    qd = {d: h for d, h, _ in q}
    sucho_h = lim["sucho_h"]
    print(f"     dny v suchu podle vodního stavu (<= {sucho_h} cm): {sum(1 for h in hd.values() if h <= sucho_h)} z {len(hd)}")
    pasmo = (18, 22) if oznaceni == BOHUMIN else (5, 7)
    po_letech = {}
    for d, h in hd.items():
        if d in qd and pasmo[0] <= qd[d] <= pasmo[1]:
            po_letech.setdefault(d.year, []).append(h)
    print(f"     medián vodního stavu při průtoku {pasmo} m3/s:", {r: median(v) for r, v in sorted(po_letech.items())})
    for d in sorted(hd):
        p = d - timedelta(days=1)
        if p in hd and p in qd and d in qd and abs(hd[d] - hd[p]) >= 40 and abs(qd[d] - qd[p]) / max(qd[p], 0.1) < 0.15:
            print(f"     skok vodního stavu {p} -> {d}: {hd[p]} -> {hd[d]} cm při průtoku {qd[p]} -> {qd[d]}")
    return q


def main() -> int:
    b = stanice(BOHUMIN, "Bohumín")
    s = stanice(SVINOV, "Svinov")
    print("\n===== Vztahy mezi stanicemi (7.5) =====")
    qb, qs = {d: h for d, h, _ in b}, {d: h for d, h, _ in s}
    spolecne = sorted(set(qb) & set(qs))
    print(f"společné dny {len(spolecne)} ({spolecne[0]} až {spolecne[-1]})")
    for posun in (-1, 0, 1):
        pary = [(qs[d], qb[d + timedelta(days=posun)]) for d in spolecne if d + timedelta(days=posun) in qb]
        print(f"korelace Svinov(den) a Bohumín(den {posun:+d}): {korelace(*zip(*pary)):.3f}")
    print(f"podíl průměrů Svinov/Bohumín: {math.fsum(qs[d] for d in spolecne) / math.fsum(qb[d] for d in spolecne) * 100:.1f} %, "
          f"podíl ploch {PLOCHA[SVINOV] / PLOCHA[BOHUMIN] * 100:.1f} %")
    roky = sorted({d.year for d in spolecne if d.year >= 1923})
    rozdily = []
    for rok in roky:
        db = max((d for d in qb if d.year == rok), key=qb.get)
        ds = max((d for d in qs if d.year == rok), key=qs.get)
        rozdily.append((db - ds).days)
    print(f"roční maximum ve stejný den: {rozdily.count(0)} z {len(roky)} let, nejvýš o den jinak: {sum(abs(r) <= 1 for r in rozdily)}")
    for den in (date(1997, 7, 8), date(2024, 9, 15), date(1930, 10, 28)):
        print(f"{den}: Svinov {qs[den]}, Bohumín {qb[den]}, podíl {qs[den] / qb[den] * 100:.1f} %")
    return 0


if __name__ == "__main__":
    sys.exit(main())