// Jednoduché browser testy pro čisté JS funkce frontendu (spouští se otevřením /testy.html).
// Časové testy vyžadují zónu Europe/Prague, v jiném pásmu se přeskočí.

import { median, procento, tridaProcent, useky } from "./analyza.js";
import { _vnitrek as osa, formatCasu } from "./casova-osa.js";
import { dnyPrekroceni, jeKratkeObdobi, prvniMalym } from "./detail.js";
import * as f from "./format.js";
import { MESICE, MESICE_EN, caryLimitu, nazevPredstihu, okrajOsy, pripojDotyk, vyberBezPrekryvu } from "./graf.js";
import { nastavJazyk, prelozStranku } from "./jazyk.js";
import { Naseptavac } from "./naseptavac.js";
import { STAVY, TENDENCE } from "./stavy.js";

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
  rovno(procento(131.4), "131 %");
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

// Výpis výsledků

const chyby = vysledky.filter((v) => !v.ok);
window.vysledekTestu = { testu: vysledky.length, chyb: chyby.length, chyby };
document.querySelector("#vysledek").innerHTML = `
  <h1>${chyby.length ? `Neprošlo: ${chyby.length} z ${vysledky.length}` : `Vše v pořádku: ${vysledky.length} testů`}</h1>
  ${praha ? "" : "<p>Prohlížeč není v pásmu Europe/Prague, časové testy se přeskočily.</p>"}
  <ul>${vysledky.map((v) => `<li class="${v.ok ? "ok" : "chyba"}">${v.ok ? "✓" : "✗"} ${f.bezpecne(v.nazev)}
    ${v.ok ? "" : `<br><small>${f.bezpecne(v.zprava)}</small>`}</li>`).join("")}</ul>`;
