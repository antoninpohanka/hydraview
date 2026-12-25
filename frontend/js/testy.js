// Jednoduché browser testy pro čisté JS funkce frontendu (spouští se otevřením /testy.html).
// Časové testy vyžadují zónu Europe/Prague, v jiném pásmu se přeskočí.

import { legendaDnu, median, procento, tridaProcent, useky } from "./analyza.js";
import { _vnitrek as osa, formatCasu } from "./casova-osa.js";
import { jsouStara, posledniMereni } from "./cerstvost.js";
import { dnyPrekroceni, jeKratkeObdobi, prvniMalym } from "./detail.js";
import * as f from "./format.js";
import { MESICE, MESICE_EN, caryLimitu, mezeraRady, nazevPredstihu, okrajOsy, polomeryOsamelych, pripojDotyk, radyDnu,
  vyberBezPrekryvu } from "./graf.js";
import { nastavJazyk, prelozStranku } from "./jazyk.js";
import { desetiletiZim, doplnZimy, hydrologickyRok, nazevZimy, prumerDniLedu } from "./led.js";
import { Naseptavac } from "./naseptavac.js";
import { dalPoProudu, popisPritoku, sirkaPritoku, sirkaReky, viditelnostZTextu } from "./mapa.js";
import { proHledani, shodaStanice } from "./seznam.js";
import { PORADI, POVODNOVE, STAVY, TENDENCE, znacka } from "./stavy.js";

const vysledky = [];
function test(nazev, telo) {
  try {
    telo();
    vysledky.push({ nazev, ok: true });
  } catch (chyba) {
    vysledky.push({ nazev, ok: false, zprava: chyba.message });
  }
}
function rovno(skutecne, ocekavane, popis = "") {
  const a = JSON.stringify(skutecne), b = JSON.stringify(ocekavane);
  if (a !== b) throw new Error(`${popis} očekáváno ${b}, je ${a}`);
}

const praha = Intl.DateTimeFormat().resolvedOptions().timeZone === "Europe/Prague";
const cas = (text) => new Date(text).getTime();

// Časová osa

test("hodina je vždy 60 minut, i přes změnu času", () => {
  rovno(osa.pridej(cas("2026-10-25T00:30:00Z"), 1, "hour"), cas("2026-10-25T01:30:00Z"));
});

test("přičtení dne a měsíce v místním čase", () => {
  if (!praha) return;
  // přes přechod SELČ -> SEČ je den dlouhý 25 hodin
  rovno(osa.pridej(cas("2026-10-24T10:00:00Z"), 1, "day"), cas("2026-10-25T11:00:00Z"));
  rovno(osa.pridej(cas("2026-01-15T11:00:00Z"), 1, "month"), cas("2026-02-15T11:00:00Z"));
});

test("začátek dne, týdne (pondělí) a měsíce", () => {
  if (!praha) return;
  rovno(osa.zacatek(cas("2026-10-28T15:20:00Z"), "day"), cas("2026-10-27T23:00:00Z"));
  rovno(osa.zacatek(cas("2026-10-28T15:20:00Z"), "week"), cas("2026-10-25T23:00:00Z"));
  rovno(osa.zacatek(cas("2026-10-28T15:20:00Z"), "month"), cas("2026-09-30T22:00:00Z"));
  rovno(osa.zacatek(cas("2026-10-28T15:20:00Z"), "year"), cas("2025-12-31T23:00:00Z"));
});

test("rozdíl počítá jen celé jednotky", () => {
  rovno(osa.rozdil(cas("2026-10-18T12:00:00Z"), cas("2026-10-18T09:30:00Z"), "hour"), 2);
  if (!praha) return;
  rovno(osa.rozdil(cas("2026-10-26T11:00:00Z"), cas("2026-10-24T10:00:00Z"), "day"), 2);
  rovno(osa.rozdil(cas("2026-10-26T09:00:00Z"), cas("2026-10-24T10:00:00Z"), "day"), 1);
  rovno(osa.rozdil(cas("2026-03-14T12:00:00Z"), cas("2026-01-20T12:00:00Z"), "month"), 1);
  rovno(osa.rozdil(cas("2026-01-20T12:00:00Z"), cas("2026-03-14T12:00:00Z"), "month"), -1);
  rovno(osa.rozdil(cas("2027-02-01T00:00:00Z"), cas("2025-03-01T00:00:00Z"), "year"), 1);
});

test("popisky osy česky", () => {
  if (!praha) return;
  rovno(formatCasu(cas("2026-10-18T12:00:00Z"), "hour"), "14:00");
  rovno(formatCasu(cas("2026-10-18T12:00:00Z"), "day"), "18. 10.");
});

// Formátování

test("čísla podle veličiny", () => {
  rovno(f.cislo(170, "H"), "170");
  rovno(f.cislo(145.25, "H"), "145,3");
  rovno(f.cislo(1520, "Q"), "1\u00a0520");
  rovno(f.cislo(9.0412, "Q"), "9,04");
  rovno(f.cislo(0.02346, "Q"), "0,0235");
  rovno(f.cislo(12.5, "T"), "12,5");
  rovno(f.cislo(null, "H"), "–");
});

test("znaménko změny", () => {
  rovno(f.znamenko(20, "H"), "+20");
  rovno(f.znamenko(-2.5, "H"), "−2,5");
  rovno(f.znamenko(0, "H"), "±0");
});

test("časy pro API bez milisekund", () => {
  rovno(f.proApi(new Date("2026-10-18T12:00:00.123Z")), "2026-10-18T12:00:00Z");
});

test("datum bez času se nečte jako půlnoc UTC", () => {
  rovno(f.datum("2025-07-28"), "28. 7. 2025");
});

test("čeština: tvar podle počtu", () => {
  rovno(f.pocetSlovem(1, "stanice", "stanice", "stanic"), "1 stanice");
  rovno(f.pocetSlovem(5, "stanice", "stanice", "stanic"), "5 stanic");
  rovno(f.pocetSlovem(83, "bod", "body", "bodů"), "83 bodů");
});

test("text z dat nemůže vložit značky HTML", () => {
  rovno(f.bezpecne('<img src=x onerror="a">'), "&lt;img src=x onerror=&quot;a&quot;&gt;");
});

test("jednotky", () => {
  rovno(f.jednotka("m3/s"), "m³/s");
  rovno(f.jednotka("cm"), "cm");
});

// Dny překročení (M-denní průtoky Bohumína)

const BOHUMIN = [[30, 88.6], [60, 58.3], [90, 45.5], [120, 37.3], [150, 31.2], [180, 26.8], [210, 23.1],
                 [240, 19.6], [270, 16.8], [300, 14.2], [330, 11.3], [355, 8.36], [364, 6.55]]
  .map(([m, q]) => ({ m, q }));

test("dny překročení mezi M-denními průtoky", () => {
  rovno(dnyPrekroceni(26.8, BOHUMIN), "přibližně 180 dní v roce");
  rovno(dnyPrekroceni(9.0, BOHUMIN), "přibližně 350 dní v roce");
  rovno(dnyPrekroceni(100, BOHUMIN), "méně než 30 dní v roce");
  rovno(dnyPrekroceni(5, BOHUMIN), "více než 364 dní v roce");
  rovno(dnyPrekroceni(5, []), null);
});

// Grafy

test("osa y: okraj nahoře i dole, průtok ne pod nulu", () => {
  const prutok = { min: 0.5, max: 50.5 };
  okrajOsy(prutok, "Q");
  rovno([prutok.min, prutok.max], [0, 52]);
  const stav = { min: -4, max: 46 };
  okrajOsy(stav, "H");
  rovno([stav.min, stav.max], [-5.5, 47.5]);
  const prazdna = { min: null, max: null };
  okrajOsy(prazdna, "Q");
  rovno([prazdna.min, prazdna.max], [null, null]);
});

test("celé názvy měsíců a předstih předpovědi slovy", () => {
  rovno(MESICE.length, 12);
  rovno([MESICE[0], MESICE[6], MESICE[11]], ["leden", "červenec", "prosinec"]);
  rovno(nazevPredstihu(0), "Počátek předpovědi (0 h)");
  rovno(nazevPredstihu(1), "Předstih 1 hodina");
  rovno(nazevPredstihu(3), "Předstih 3 hodiny");
  rovno(nazevPredstihu(24), "Předstih 24 hodin");
});

test("název stavu uprostřed věty: zkratka SPA zůstane velkými", () => {
  rovno(prvniMalym("2. SPA – pohotovost"), "2. SPA – pohotovost");
  rovno(prvniMalym("Normální stav"), "normální stav");
});

test("krátké období pro starší předpovědi (do jednoho měsíce)", () => {
  rovno(jeKratkeObdobi({ obdobi: "3d" }), true);
  rovno(jeKratkeObdobi({ obdobi: "7d" }), true);
  rovno(jeKratkeObdobi({ obdobi: "30d" }), true);
  rovno(jeKratkeObdobi({ obdobi: "1r" }), false);
  rovno(jeKratkeObdobi({ obdobi: "10r" }), false);
  rovno(jeKratkeObdobi({ obdobi: "vse" }), false);
  rovno(jeKratkeObdobi({ obdobi: "vlastni", od: "2026-10-01", do: "2026-10-31" }), true);
  rovno(jeKratkeObdobi({ obdobi: "vlastni", od: "2026-10-01", do: "2026-11-01" }), false);
  rovno(jeKratkeObdobi({ obdobi: "vlastni", od: null, do: null }), false);
});

test("vyřazení překrývajících se popisků na časové ose (přednost major)", () => {
  const nazvy = (p) => p.map((x) => x.id);
  rovno(nazvy(vyberBezPrekryvu([
    { id: "29.10.", major: false, levy: 25, pravy: 65 },
    { id: "listopad 2026", major: true, levy: 30, pravy: 114 },
    { id: "9.11.", major: false, levy: 135, pravy: 165 },
  ], 16)), ["listopad 2026", "9.11."]);
  rovno(nazvy(vyberBezPrekryvu([
    { id: "prosinec 2025", major: false, levy: 12, pravy: 92 },
    { id: "2026", major: true, levy: 64, pravy: 96 },
    { id: "květen 2026", major: false, levy: 160, pravy: 230 },
  ], 16)), ["2026", "květen 2026"]);
  rovno(nazvy(vyberBezPrekryvu([
    { id: "m1", major: true, levy: 10, pravy: 70 },
    { id: "m2", major: true, levy: 60, pravy: 120 },
    { id: "n1", major: false, levy: 100, pravy: 140 },
  ], 12)), ["m1", "n1"]);
  rovno(nazvy(vyberBezPrekryvu([
    { id: "a", major: false, levy: 0, pravy: 50 },
    { id: "b", major: false, levy: 40, pravy: 90 },
    { id: "c", major: false, levy: 70, pravy: 110 },
  ], 12)), ["a", "c"]);
});

test("dotykové ovládání grafu: směrový zámek, podržení, ťuknutí a potlačení myši", () => {
  const platno = document.createElement("canvas");
  const ukazano = [];
  let cas = 1000;
  let naplanovano = null;
  let uvnitrVysledek = true;
  const ovladani = pripojDotyk(platno, {
    ukaz: (x, y, omezit) => ukazano.push([x, y, omezit]),
    uvnitr: () => uvnitrVysledek,
  }, {
    prah: 7,
    drzeni: 200,
    potlaceni: 450,
    ted: () => cas,
    nastavCasovac: (fn) => { naplanovano = fn; return 1; },
    zrusCasovac: () => { naplanovano = null; },
  });
  const dotyk = (typ, body) => {
    const u = Object.assign(new Event(typ, { cancelable: true }), {
      touches: body.map(([clientX, clientY]) => ({ clientX, clientY })),
    });
    platno.dispatchEvent(u);
    return u;
  };
  try {
    // 1. vodorovný tah zamkne scroll i při následném uhnutí nahoru/dolů
    dotyk("touchstart", [[100, 100]]);
    rovno(dotyk("touchmove", [[103, 100]]).defaultPrevented, false);
    rovno(ukazano.length, 0);
    rovno(dotyk("touchmove", [[112, 102]]).defaultPrevented, true);
    rovno(dotyk("touchmove", [[114, 145]]).defaultPrevented, true);
    rovno(ukazano, [[112, 102, true], [114, 145, true]]);
    rovno(naplanovano, null);
    dotyk("touchend", []);
    rovno(ovladani.potlacenaMys(), true);
    cas += 500;
    rovno(ovladani.potlacenaMys(), false);

    // 2. svislý tah nechá stránku scrollovat a nespustí bublinu ani podržení
    ukazano.length = 0;
    dotyk("touchstart", [[100, 100]]);
    rovno(dotyk("touchmove", [[102, 112]]).defaultPrevented, false);
    rovno(dotyk("touchmove", [[140, 118]]).defaultPrevented, false);
    rovno([ukazano.length, naplanovano], [0, null]);
    dotyk("touchend", []);

    // 3. podržení prstu na ploše grafu zamkne scroll i pro svislý tah
    ukazano.length = 0;
    dotyk("touchstart", [[50, 60]]);
    dotyk("touchmove", [[52, 61]]);
    const spustit = naplanovano;
    naplanovano = null;
    spustit();
    rovno(ukazano, [[52, 61, true]]);
    rovno(dotyk("touchmove", [[52, 110]]).defaultPrevented, true);
    rovno(ukazano, [[52, 61, true], [52, 110, true]]);
    const menuPriDotyku = new Event("contextmenu", { cancelable: true });
    platno.dispatchEvent(menuPriDotyku);
    rovno(menuPriDotyku.defaultPrevented, true);
    dotyk("touchend", []);

    // 4. podržení mimo plochu grafu nezamkne scroll; krátké ťuknutí ukáže bod bez ořezu
    ukazano.length = 0;
    uvnitrVysledek = false;
    dotyk("touchstart", [[10, 10]]);
    rovno(naplanovano, null);
    dotyk("touchend", []);
    rovno(ukazano, [[10, 10, false]]);
    uvnitrVysledek = true;

    // 5. touchcancel a druhý prst (pinch-zoom) neotevřou bublinu a nezablokují gesto
    ukazano.length = 0;
    dotyk("touchstart", [[80, 80]]);
    dotyk("touchcancel", []);
    rovno(ukazano.length, 0);
    dotyk("touchstart", [[80, 80]]);
    dotyk("touchstart", [[80, 80], [120, 120]]);
    rovno(dotyk("touchmove", [[85, 80], [130, 120]]).defaultPrevented, false);
    rovno(ukazano.length, 0);

    // 6. pravý klik myší mimo dotyk zůstane povolený
    cas += 500;
    const menuMysi = new Event("contextmenu", { cancelable: true });
    platno.dispatchEvent(menuMysi);
    rovno(menuMysi.defaultPrevented, false);
  } finally {
    ovladani.znic();
  }
});

// Angličtina

function anglicky(nazev, telo) {
  test(nazev, () => {
    nastavJazyk("en");
    try { telo(); } finally { nastavJazyk("cs"); }
  });
}

anglicky("anglicky: čísla s desetinnou tečkou a čárkou mezi tisíci", () => {
  rovno(f.cislo(1520, "Q"), "1,520");
  rovno(f.cislo(9.0412, "Q"), "9.04");
  rovno(f.cislo(145.25, "H"), "145.3");
  rovno(f.znamenko(-2.5, "H"), "−2.5");
});

anglicky("anglicky: datum se zkratkou měsíce", () => {
  rovno(f.datum("2025-07-28"), "28 Jul 2025");
  if (!praha) return;
  rovno(formatCasu(cas("2026-10-18T12:00:00Z"), "day"), "18 Oct");
  rovno(formatCasu(cas("2026-10-18T12:00:00Z"), "hour"), "14:00");
});

anglicky("anglicky: tvar podle počtu, předstih, dny překročení", () => {
  rovno(f.pocet(1, ["stanice", "stanice", "stanic"], ["station", "stations"]), "1 station");
  rovno(f.pocet(83, ["stanice", "stanice", "stanic"], ["station", "stations"]), "83 stations");
  rovno(nazevPredstihu(0), "Forecast origin (0 h)");
  rovno(nazevPredstihu(1), "Lead time: 1 hour");
  rovno(nazevPredstihu(24), "Lead time: 24 hours");
  rovno(dnyPrekroceni(26.8, BOHUMIN), "approx. 180 days a year");
  rovno(dnyPrekroceni(100, BOHUMIN), "less than 30 days a year");
});

anglicky("anglicky: stavy, tendence, veličiny, povodí, limity v grafu", () => {
  rovno(STAVY.spa2.nazev, "Flood level 2 – alert");
  rovno(TENDENCE.setrvaly.nazev, "steady");
  rovno(f.nazevVeliciny("Q"), "Discharge");
  rovno(f.nazevPovodi("2-01", "Odra po Opavu"), "Odra down to the Opava");
  rovno(f.nazevUkazatele("HD", "Průměrné denní vodní stavy"), "Daily mean water levels");
  rovno(f.nazevUkazatele("XY", "Neznámý ukazatel"), "Neznámý ukazatel");
  rovno(caryLimitu({ spa1: 400, sucho: null }, "H").map((c) => c.popis), ["Level 1 400"]);
  rovno(MESICE_EN[6], "July");
});

test("česky po přepnutí zpátky: názvy ze serveru a české tvary", () => {
  nastavJazyk("en");
  nastavJazyk("cs");
  rovno(STAVY.spa2.nazev, "2. SPA – pohotovost");
  rovno(f.cislo(1520, "Q"), "1\u00a0520");
  rovno(f.pocet(5, ["stanice", "stanice", "stanic"], ["station", "stations"]), "5 stanic");
  rovno(document.documentElement.lang, "cs");
});

test("statické texty stránky: data-en a data-en-<atribut>", () => {
  const obal = document.createElement("div");
  obal.innerHTML = '<span data-en="Close">Zavřít</span><input placeholder="Hledat" data-en-placeholder="Search">';
  nastavJazyk("en");
  try {
    prelozStranku(obal);
    rovno([obal.firstChild.textContent, obal.lastChild.placeholder], ["Close", "Search"]);
  } finally {
    nastavJazyk("cs");
  }
  prelozStranku(obal);
  rovno([obal.firstChild.textContent, obal.lastChild.placeholder], ["Zavřít", "Hledat"]);
});

// Analýza a našeptávač

test("analýza: třídy průtoku proti obvyklému", () => {
  rovno([49.9, 50, 79.9, 80, 119.9, 120, 199.9, 200, null].map(tridaProcent),
        ["velmi-malo", "malo", "malo", "obvykle", "obvykle", "vice", "vice", "mnohem-vice", "bez-dat"]);
});

test("analýza: úseky let, medián, procenta", () => {
  rovno(useky([[1945, 1947], [1960, 1960]]), "1945–1947, 1960");
  rovno(useky([]), "");
  rovno([median([3, 1, 2]), median([4, 1, 2, 3]), median([])], [2, 2.5, null]);
  rovno(procento(131.4), "131\u00a0%");
});

anglicky("anglicky: procenta bez mezery", () => {
  rovno(procento(99.6), "100%");
});

test("našeptávač: pořadí návrhů a klávesy", () => {
  const pole = document.createElement("input");
  const seznam = document.createElement("ul");
  document.body.append(pole, seznam);
  let vybrano = null;
  try {
    const n = new Naseptavac(pole, seznam, { priVyberu: (id) => { vybrano = id; } });
    const stanice = (id, nazev, tok) => ({ id, properties: { nazev, tok, dbc: id, stav: "normalni" } });
    n.nastavStanice([stanice("1", "Krnov", "Opava"), stanice("2", "Opava", "Opava"), stanice("3", "Děhylov", "Opava"),
                     stanice("4", "Bohumín", "Odra")]);
    n.zobraz("op");
    rovno([...seznam.querySelectorAll("li[data-id]")].map((li) => li.dataset.id), ["2", "3", "1"]);
    rovno([pole.getAttribute("aria-expanded"), pole.getAttribute("aria-activedescendant")], ["true", "navrh-0"]);
    n.klavesa(new KeyboardEvent("keydown", { key: "ArrowDown" }));
    n.klavesa(new KeyboardEvent("keydown", { key: "ArrowDown" }));
    n.klavesa(new KeyboardEvent("keydown", { key: "ArrowDown" }));
    n.klavesa(new KeyboardEvent("keydown", { key: "ArrowDown" }));
    n.klavesa(new KeyboardEvent("keydown", { key: "Enter" }));
    rovno([vybrano, seznam.hidden, pole.getAttribute("aria-expanded")], ["3", true, "false"]);
    n.zobraz("bohu");
    rovno(seznam.querySelector("li[data-id]").dataset.id, "4");
    n.zobraz("xyz");
    rovno(seznam.querySelectorAll("li[data-id]").length, 0);
  } finally {
    pole.remove();
    seznam.remove();
  }
});

// Polská data (IMGW)

const html = (text) => {
  const obal = document.createElement("div");
  obal.innerHTML = text;
  return obal;
};

test("polské stavy v pořadí závažnosti mezi stupni SPA", () => {
  rovno(PORADI, ["extremni", "spa3", "pl_poplachovy", "spa2", "pl_vystrazny", "spa1", "normalni", "sucho", "bez_limitu",
    "bez_dat"]);
  rovno(POVODNOVE.filter((kod) => STAVY[kod].zdroj === "imgw"), ["pl_poplachovy", "pl_vystrazny"]);
  rovno([STAVY.pl_vystrazny.znak, STAVY.pl_poplachovy.znak], ["O", "A"]);
});

test("značka stanice: polská čtvercová podle zdroje i podle polského stavu", () => {
  const imgw = (kod, zdroj) => html(znacka(kod, zdroj)).firstChild.classList.contains("imgw");
  rovno([imgw("pl_vystrazny"), imgw("pl_poplachovy"), imgw("normalni", "imgw"), imgw("sucho", "imgw"), imgw("bez_dat", "imgw")],
        [true, true, true, true, true]);
  rovno([imgw("normalni", "chmu"), imgw("spa1"), imgw("normalni"), imgw("sucho", "chmu")], [false, false, false, false]);
  rovno(html(znacka("neznamy", "imgw")).firstChild.getAttribute("style"), "--barva-stavu: var(--stav-bez-dat)");
});

test("polská povodí: krátké názvy, kódy, poskytovatel a země", () => {
  rovno([f.kratkyNazevPovodi("PL-01"), f.kratkyNazevPovodi("PL-15"), f.kratkyNazevPovodi("2-01")],
        ["Horní Odra", "Dolní Odra", "Odra"]);
  rovno([f.kratkyNazevPovodi("XY"), f.kratkyNazevPovodi(null)], ["XY", ""]);
  rovno([f.jePolskePovodi("PL-07"), f.jePolskePovodi("2-04"), f.jePolskePovodi(null)], [true, false, false]);
  rovno([f.nazevZdroje("imgw"), f.nazevZdroje("chmu"), f.nazevZeme("imgw"), f.nazevZeme("chmu")],
        ["IMGW-PIB", "ČHMÚ", "Polsko", "Česko"]);
});

test("hledání bez diakritiky i s polským ł", () => {
  rovno([proHledani("Łódź"), proHledani("Głogów"), proHledani("Ścinawa"), proHledani("Nowa Sól"), proHledani(null)],
        ["lodz", "glogow", "scinawa", "nowa sol", ""]);
  const glogow = { nazev: "Głogów", tok: "Odra", dbc: "151150150" };
  rovno([shodaStanice(glogow, proHledani("Glog")), shodaStanice(glogow, proHledani("gów")), shodaStanice(glogow, "odra"),
         shodaStanice(glogow, "15115"), shodaStanice(glogow, "wroclaw")], [0, 1, 2, 3, -1]);
});

test("výskyt extrému IMGW: datum s časem, den, měsíc, jen hydrologický rok", () => {
  rovno(f.datumVyskytu({ datum: "2024-09-15 17:20", rok: 2024 }), "15. 9. 2024");
  rovno(f.datumVyskytu({ datum: "2024-09-15" }), "15. 9. 2024");
  rovno(f.datumVyskytu({ datum: "2010-05", rok: 2010 }), "květen 2010");
  rovno(f.datumVyskytu({ datum: null, rok: 1997 }), "hydrologický rok 1997");
  rovno([f.datumVyskytu({}), f.datumVyskytu(null)], ["", ""]);
});

test("ledové jevy: název zimy a hydrologický rok začínající 1. listopadu", () => {
  rovno([nazevZimy(2010), nazevZimy(2000), nazevZimy(1952)], ["2009/10", "1999/00", "1951/52"]);
  rovno([hydrologickyRok("2009-11-01"), hydrologickyRok("2010-10-31"), hydrologickyRok("2010-11-15T06:00:00Z")],
        [2010, 2010, 2011]);
});

test("ledové jevy: zimy bez záznamu doplněné nulou a průměr dní s ledem", () => {
  const zimy = doplnZimy([{ rok: 2001, dni_ledu: 5 }, { rok: 2004, dni_ledu: 2 }], null, 2005);
  rovno(zimy.map((z) => [z.rok, z.dni_ledu, z.bez_zaznamu ?? false]),
        [[2001, 5, false], [2002, 0, true], [2003, 0, true], [2004, 2, false], [2005, 0, true]]);
  rovno(doplnZimy([{ rok: 2003, dni_ledu: 1 }], 2001, null).map((z) => z.rok), [2001, 2002, 2003]);
  rovno([doplnZimy([], null, null), doplnZimy([], 2000, 2002).length], [[], 3]);
  rovno([prumerDniLedu(zimy, 2001, 2005), prumerDniLedu(zimy, 2004, 2004), prumerDniLedu(zimy, 2010, 2020)], [1.4, 2, null]);
});

test("ledové jevy: desetiletí jako u normálů, krátký okraj řady se připojí k sousednímu", () => {
  rovno(desetiletiZim(1980, 2025), [[1980, 1990], [1991, 2000], [2001, 2010], [2011, 2020], [2021, 2025]]);
  rovno(desetiletiZim(1952, 2023), [[1952, 1960], [1961, 1970], [1971, 1980], [1981, 1990], [1991, 2000], [2001, 2010],
    [2011, 2023]]);
  rovno([desetiletiZim(2015, 2017), desetiletiZim(1990, 1991), desetiletiZim(1991, 2000)],
        [[[2015, 2017]], [[1990, 1991]], [[1991, 2000]]]);
});

test("graf: osamělé body a mezera spojení podle typického kroku řady", () => {
  const body = [0, 10, 100, 110, 300].map((x) => ({ x }));
  rovno(polomeryOsamelych(body, 50), [0, 0, 0, 0, 2.5]);
  rovno(polomeryOsamelych([{ x: 5 }], 50), 3);
  const minuta = 60e3;
  const rada = (krok, pocet = 6) => Array.from({ length: pocet }, (_, i) => ({ x: i * krok * minuta }));
  rovno(mezeraRady(rada(10), "puvodni"), 25 * minuta);
  rovno(mezeraRady(rada(60), "puvodni"), 150 * minuta);
  rovno(mezeraRady(rada(240), "puvodni"), 360 * minuta);
  rovno(mezeraRady(rada(240, 2), "puvodni"), 25 * minuta);
  rovno(mezeraRady(rada(240), "den"), 2.5 * 864e5);
  rovno(mezeraRady([0, 10, 20, 30, 90, 100].map((x) => ({ x: x * minuta })), "puvodni"), 25 * minuta);
});

test("dny ve stavech: řady a legenda jen pro řady s daty", () => {
  rovno(radyDnu("imgw").map(([kod]) => kod), ["sucho", "pl_vystrazny", "pl_poplachovy"]);
  rovno(radyDnu().map(([kod]) => kod), ["sucho", "spa1", "spa2", "spa3", "extremni"]);
  const popisky = (text) => [...html(text).querySelectorAll("span")].map((s) => s.textContent.replace("■", "").trim());
  rovno(popisky(legendaDnu([{ rok: 2020, sucho: 12, pl_vystrazny: 0, pl_poplachovy: 0 },
    { rok: 2021, sucho: 0, pl_vystrazny: 3, pl_poplachovy: 0 }], "imgw")), ["sucho", "výstražný stav"]);
  rovno(legendaDnu([{ rok: 2020, sucho: 12, pl_vystrazny: 0, pl_poplachovy: 0 }], "imgw"), "");
  rovno(popisky(legendaDnu([{ rok: 2020, sucho: 0, spa1: 4, spa2: 1, spa3: 0, extremni: 0 }], "chmu")), ["1. SPA", "2. SPA"]);
});

test("čerstvost dat zvlášť za ČHMÚ a IMGW", () => {
  rovno(posledniMereni({ stanic: 83, posledni_mereni: "A", imgw: { stanic: 327, posledni_mereni: "B" } }),
        [{ zdroj: "chmu", cas: "A" }, { zdroj: "imgw", cas: "B" }]);
  rovno(posledniMereni({ stanic: 0, imgw: { stanic: 12, posledni_mereni: "B" } }), [{ zdroj: "imgw", cas: "B" }]);
  rovno(posledniMereni({ stanic: 83, posledni_mereni: "A", imgw: { stanic: 0 } }), [{ zdroj: "chmu", cas: "A" }]);
  rovno(posledniMereni(null), [{ zdroj: "chmu", cas: null }]);
  const mereni = "2026-12-21T10:00:00Z";
  rovno([jsouStara(mereni, cas("2026-12-21T12:59:00Z")), jsouStara(mereni, cas("2026-12-21T13:01:00Z")), jsouStara(null)],
        [false, true, true]);
});

anglicky("anglicky: polské stavy, povodí, zdroje a výskyt extrému", () => {
  rovno([STAVY.pl_vystrazny.nazev, STAVY.pl_poplachovy.nazev],
        ["Warning level – stan ostrzegawczy", "Alarm level – stan alarmowy"]);
  rovno([f.kratkyNazevPovodi("PL-02"), f.kratkyNazevPovodi("PL-07")], ["Nysa Kłodzka", "Lusatian Neisse"]);
  rovno(f.nazevPovodi("PL-15", "Dolní Odra od Warty po Štětínský záliv"), "Lower Odra from the Warta to the Szczecin Lagoon");
  rovno([f.nazevZdroje("chmu"), f.nazevZeme("imgw")], ["CHMI", "Poland"]);
  rovno([f.datumVyskytu({ datum: "2010-05" }), f.datumVyskytu({ datum: "2024-07-15 17:20" }), f.datumVyskytu({ rok: 1997 })],
        ["May 2010", "15 Jul 2024", "hydrological year 1997"]);
  rovno(radyDnu("imgw").map(([, popis]) => popis), ["drought", "warning level", "alarm level"]);
});

// Mapa: Odra, přítoky a viditelnost vrstev

test("viditelnost vrstev: uložené hodnoty, výchozích 100 % a poškozený záznam", () => {
  const vse = { stanice: 100, reka: 100, pritoky: 100 };
  rovno(viditelnostZTextu(null), vse);
  rovno(viditelnostZTextu('{"stanice":0,"reka":42,"pritoky":63}'), { stanice: 0, reka: 40, pritoky: 65 });
  // nastavení uložené dřív, než přibyly přítoky
  rovno(viditelnostZTextu('{"stanice":55,"reka":0}'), { stanice: 55, reka: 0, pritoky: 100 });
  rovno(viditelnostZTextu('{"stanice":-20,"reka":250}'), { stanice: 0, reka: 100, pritoky: 100 });
  rovno(viditelnostZTextu('{"stanice":"50","reka":null}'), vse);
  rovno(viditelnostZTextu("nesmysl"), vse);
  rovno(viditelnostZTextu("[30]"), vse);
});

test("šířka řek podle přiblížení mapy, Odra je vždy výrazně silnější", () => {
  rovno([6, 8, 9, 10, 12, 17].map(sirkaReky), [4, 4, 4.5, 5, 6, 6]);
  rovno([6, 8, 9, 10, 11, 17].map(sirkaPritoku), [1.25, 1.25, 1.75, 2.25, 2.75, 2.75]);
});

const toky = new Map([
  { kod: "varta", nazev: "Varta", druhy_nazev: "Warta", nazev_en: "Warta", do: "odra" },
  { kod: "prosna", nazev: "Prosna", do: "varta" },
  { kod: "luzicka-nisa", nazev: "Lužická Nisa", druhy_nazev: "Nysa Łużycka", nazev_en: "Lusatian Neisse", do: "odra" },
  { kod: "zaliv", nazev: "Štětínský záliv", nazev_en: "Szczecin Lagoon", do: "more" },
  { kod: "gowienica", nazev: "Gowienica", do: "zaliv" },
].map((tok) => [tok.kod, tok]));

test("cesta přítoku po proudu k Odře nebo k moři", () => {
  rovno(dalPoProudu("prosna", toky), ["Varta", "Odra"]);
  rovno(dalPoProudu("varta", toky), ["Odra"]);
  rovno(dalPoProudu("gowienica", toky), ["Štětínský záliv", "Baltské moře"]);
});

test("popisek přítoku má druhé jméno a cestu po proudu", () => {
  const popis = popisPritoku(toky.get("luzicka-nisa"), toky);
  rovno([popis.includes("<strong>Lužická Nisa</strong> (Nysa Łużycka)"), popis.includes("→ Odra")], [true, true]);
  rovno(popisPritoku(toky.get("prosna"), toky).includes("("), false);
});

anglicky("anglicky: jména přítoků a cesta po proudu", () => {
  rovno(dalPoProudu("prosna", toky), ["Warta", "Odra"]);
  rovno(dalPoProudu("gowienica", toky), ["Szczecin Lagoon", "Baltic Sea"]);
  rovno(popisPritoku(toky.get("luzicka-nisa"), toky).includes("<strong>Lusatian Neisse</strong> (Nysa Łużycka)"), true);
  // stejné jméno se neopakuje v závorce
  rovno(popisPritoku(toky.get("varta"), toky).includes("("), false);
});

test("procenta česky s nezlomitelnou mezerou", () => {
  rovno([f.procenta(0), f.procenta(0.35), f.procenta(1)], ["0\u00a0%", "35\u00a0%", "100\u00a0%"]);
});

anglicky("anglicky: procenta bez mezery", () => {
  rovno([f.procenta(0), f.procenta(0.35)], ["0%", "35%"]);
});

// Výpis výsledků

const chyby = vysledky.filter((v) => !v.ok);
window.vysledekTestu = { testu: vysledky.length, chyb: chyby.length, chyby };
document.querySelector("#vysledek").innerHTML = `
  <h1>${chyby.length ? `Neprošlo: ${chyby.length} z ${vysledky.length}` : `Vše v pořádku: ${vysledky.length} testů`}</h1>
  ${praha ? "" : "<p>Prohlížeč není v pásmu Europe/Prague, časové testy se přeskočily.</p>"}
  <ul>${vysledky.map((v) => `<li class="${v.ok ? "ok" : "chyba"}">${v.ok ? "✓" : "✗"} ${f.bezpecne(v.nazev)}
    ${v.ok ? "" : `<br><small>${f.bezpecne(v.zprava)}</small>`}</li>`).join("")}</ul>`;
