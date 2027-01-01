// Jednoduché browser testy pro čisté JS funkce frontendu (spouští se otevřením /testy.html).
// Časové testy vyžadují zónu Europe/Prague, v jiném pásmu se přeskočí.

import { Analyza, legendaDnu, median, useky } from "./analyza.js";
import { ChybaApi } from "./api.js";
import { _vnitrek as osa, formatCasu } from "./casova-osa.js";
import { jsouStara, posledniMereni } from "./cerstvost.js";
import { Detail, dnyPrekroceni, jeKratkeObdobi, prvniMalym } from "./detail.js";
import * as f from "./format.js";
import { MESICE, MESICE_EN, bodyPredpovedi, caryLimitu, mezeraRady, nazevPredstihu, okrajOsy, polomeryOsamelych, pripojDotyk,
  radyDnu, rozestup, vyberBezPrekryvu } from "./graf.js";
import { ikona } from "./ikony.js";
import { nastavJazyk, prelozStranku } from "./jazyk.js";
import { desetiletiZim, doplnZimy, hydrologickyRok, nazevZimy, prumerDniLedu } from "./led.js";
import { Naseptavac } from "./naseptavac.js";
import { procento, tridaProcent } from "./mapa-povodi.js";
import { hlavaStranky, ramecekStanice } from "./oddily.js";
import { chybaNacteni } from "./ovladani.js";
import { mezeSirkyPanelu, omezSirkuPanelu, pripojSirkuPanelu, pripojStazeniPanelu, sirkaPaneluZTextu } from "./panel.js";
import { POJMY, pojem, polohaVysvetlivky } from "./pojmy.js";
import { predpovediChmuHtml, souhrnPresnosti, tabulkaChmu, tabulkaImgw, vystrahyHtml } from "./predpovedi.js";
import { Prehled } from "./prehled.js";
import { Seznam, proHledani, shodaStanice } from "./seznam.js";
import { Srovnani, casovaOsa, nazvyReky, oknoObdobi, platneMeritko, pridelMista, souhrnRady, srovnejNaOsu, staniceNaRece,
  vMeritku, vzdalenost, vzhledRady } from "./srovnani.js";
import { PORADI, POVODNOVE, STAVY, TENDENCE, kodStavu, znacka } from "./stavy.js";
import { dalPoProudu, hlidejPopisky, popisPritoku, sirkaPritoku, sirkaReky, viditelnostZTextu } from "./zaklad-mapy.js";

const vysledky = [];
function test(nazev, telo) {
  try {
    telo();
    vysledky.push({ nazev, ok: true });
  } catch (chyba) {
    vysledky.push({ nazev, ok: false, zprava: chyba.message });
  }
}
// totéž pro test, který čeká na odpovědi (volá se s await)
async function testCeka(nazev, telo) {
  try {
    await telo();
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

test("začátek dne, týdne (pondělí), měsíce i hodiny při podzimní změně času", () => {
  if (!praha) return;
  rovno(osa.zacatek(cas("2026-10-28T15:20:00Z"), "day"), cas("2026-10-27T23:00:00Z"));
  rovno(osa.zacatek(cas("2026-10-28T15:20:00Z"), "week"), cas("2026-10-25T23:00:00Z"));
  rovno(osa.zacatek(cas("2026-10-28T15:20:00Z"), "month"), cas("2026-09-30T22:00:00Z"));
  rovno(osa.zacatek(cas("2026-10-28T15:20:00Z"), "year"), cas("2025-12-31T23:00:00Z"));
  // druhá výskytná 2. hodina při přechodu ze SELČ na SEČ (01:30 UTC) nesmí skočit zpět na 00:00 UTC
  rovno(osa.zacatek(cas("2026-10-25T01:30:15.500Z"), "hour"), cas("2026-10-25T01:00:00Z"));
  rovno(osa.zacatek(cas("2026-10-25T01:30:15.500Z"), "minute"), cas("2026-10-25T01:30:00Z"));
  rovno(osa.zacatek(cas("2026-10-25T01:30:15.500Z"), "second"), cas("2026-10-25T01:30:15Z"));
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
  rovno(dnyPrekroceni(10, [{ m: 1, q: 10 }]), "přibližně 1 den v roce");
  rovno(dnyPrekroceni(10, [{ m: 2, q: 10 }]), "přibližně 2 dny v roce");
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

    // 4. podržení mimo plochu grafu nezamkne scroll, krátké ťuknutí ukáže bod bez ořezu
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
  rovno(kodStavu("neznamy"), "bez_dat");
  rovno(kodStavu("spa1"), "spa1");
  rovno(html(znacka("neznamy", "imgw")).firstChild.getAttribute("style"), "--barva-stavu: var(--stav-bez-dat)");
  rovno(html(znacka('x" onclick="1', "imgw")).firstChild.classList.contains("bez_dat"), true);
  rovno(ikona("zpet", 'Zpět "hlavní" <x>').includes('aria-label="Zpět &quot;hlavní&quot; &lt;x&gt;"'), true);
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

test("seznam stanic: viditelne() vrací stanice ve stejném seřazeném pořadí jako v DOM", () => {
  const obal = document.createElement("div");
  const seznam = new Seznam(obal, { priVyberu: () => {}, priZmeneFiltru: () => {} });
  seznam.aktualizuj([
    { id: "a", properties: { nazev: "Zábřeh", tok: "Morava", zdroj: "chmu", povodi: "2-01", stav: "normalni", H: 100, Q: null, T: null } },
    { id: "b", properties: { nazev: "Bohumín", tok: "Odra", zdroj: "chmu", povodi: "2-03", stav: "spa2", H: 520, Q: null, T: null } },
    { id: "c", properties: { nazev: "Albrechtice", tok: "Opava", zdroj: "chmu", povodi: "2-02", stav: "normalni", H: 90, Q: null, T: null } },
  ], { stanic: 3, povodi: [{ kod: "2-01", nazev: "Odra" }, { kod: "2-02", nazev: "Opava" }, { kod: "2-03", nazev: "Ostravice" }] });
  rovno(seznam.viditelne().map((p) => p.id), ["b", "c", "a"]);
  rovno([...obal.querySelectorAll(".seznam [data-id]")].map((el) => el.dataset.id), ["b", "c", "a"]);
});

test("viditelnost vrstev: uložené hodnoty, výchozí 70/100/50 % a poškozený záznam", () => {
  const vychozi = { stanice: 70, reka: 100, pritoky: 50 };
  rovno(viditelnostZTextu(null), vychozi);
  rovno(viditelnostZTextu('{"stanice":0,"reka":42,"pritoky":63}'), { stanice: 0, reka: 40, pritoky: 65 });
  // nastavení uložené dřív, než přibyly přítoky
  rovno(viditelnostZTextu('{"stanice":55,"reka":0}'), { stanice: 55, reka: 0, pritoky: 50 });
  rovno(viditelnostZTextu('{"stanice":-20,"reka":250}'), { stanice: 0, reka: 100, pritoky: 50 });
  rovno(viditelnostZTextu('{"stanice":"50","reka":null}'), vychozi);
  rovno(viditelnostZTextu("nesmysl"), vychozi);
  rovno(viditelnostZTextu("[30]"), vychozi);
});

test("šířka řek podle přiblížení mapy, Odra je vždy výrazně silnější", () => {
  rovno([6, 8, 9, 10, 12, 17].map(sirkaReky), [4, 4, 4.5, 5, 6, 6]);
  rovno([6, 8, 9, 10, 11, 17].map(sirkaPritoku), [1.25, 1.25, 1.75, 2.25, 2.75, 2.75]);
});

test("popisky na mapě: při tažení nevyskakují, po posunu zůstane nejvýš jeden pod kurzorem", () => {
  const obal = document.createElement("div");
  const ovladac = document.createElement("div");
  ovladac.className = "leaflet-control";
  document.body.append(obal);
  obal.append(ovladac);

  const posluchaci = new Map();
  const otevrene = new Set();
  let tazeniBezi = false;
  const mapa = {
    _targets: {},
    dragging: { moving: () => tazeniBezi },
    mouseEventToLatLng: ({ clientX, clientY }) => ({ lat: clientY, lng: clientX }),
    on(udalosti, fn) {
      for (const typ of udalosti.split(" ")) (posluchaci.get(typ) ?? posluchaci.set(typ, new Set()).get(typ)).add(fn);
    },
    off(udalosti, fn) {
      for (const typ of udalosti.split(" ")) posluchaci.get(typ)?.delete(fn);
    },
    fire(typ, data = {}) {
      for (const fn of [...(posluchaci.get(typ) ?? [])]) fn(data);
    },
  };

  class Vrstva {
    constructor(id, { sticky = false } = {}) {
      this.id = id;
      this._map = mapa;
      this._el = document.createElement("div");
      this._el.className = "mapa-znacka";
      this._el.tabIndex = 0;
      this._el._leaflet_id = id;
      this._vnitrek = document.createElement("span");
      this._el.append(this._vnitrek);
      obal.append(this._el);
      mapa._targets[id] = this;
      this._tooltip = {
        options: { permanent: false, sticky },
        _source: this,
        close: () => {
          if (!otevrene.delete(this.id)) return;
          mapa.fire("tooltipclose", { tooltip: this._tooltip });
        },
      };
    }
    openTooltip(latlng) {
      this.posledniLatLng = latlng;
      if (otevrene.has(this.id)) return;
      otevrene.add(this.id);
      mapa.fire("tooltipopen", { tooltip: this._tooltip });
    }
  }
  Vrstva.prototype._openTooltip = function () { throw new Error("původní metoda měla být nahrazena"); };

  let podBodem = null;
  const hlidac = hlidejPopisky(mapa, obal, { Layer: Vrstva }, { prvekPodBodem: () => podBodem });
  const a = new Vrstva("a");
  const b = new Vrstva("b");
  const c = new Vrstva("c", { sticky: true });
  const mys = (cil, typ, volby = {}) => {
    const u = Object.assign(new Event(typ, { bubbles: true }), {
      pointerType: "mouse", clientX: 10, clientY: 20, buttons: 0, ...volby,
    });
    cil.dispatchEvent(u);
  };
  try {
    // 1. vždy nejvýš jeden popisek (nový zavře předchozí)
    a._openTooltip({ type: "mouseover", target: a, originalEvent: { buttons: 0 } });
    rovno([...otevrene], ["a"]);
    b._openTooltip({ type: "mouseover", target: b, originalEvent: { buttons: 0 } });
    rovno([...otevrene], ["b"]);

    // 2. při tažení se starý popisek zavře, značka ztratí fokus a najetí na jiné značky nic neodloží na moveend
    b._el.focus();
    mys(b._el, "pointerdown", { buttons: 1 });
    tazeniBezi = true;
    mapa.fire("dragstart");
    rovno([...otevrene], []);
    rovno(document.activeElement === b._el, false);
    a._openTooltip({ type: "mouseover", target: a, originalEvent: { buttons: 1 } });
    b._openTooltip({ type: "mouseover", target: b, originalEvent: { buttons: 1 } });
    rovno([...otevrene], []);
    tazeniBezi = false;
    mys(window, "pointerup", { buttons: 0 });
    // mezi dragend a moveend (setrvačnost) se popisky dál potlačují
    a._openTooltip({ type: "mouseover", target: a, originalEvent: { buttons: 0 } });
    rovno([...otevrene], []);
    // po moveend se otevře jen vrstva skutečně pod kurzorem (tady prázdná mapa -> nic)
    podBodem = obal;
    mapa.fire("moveend");
    rovno([...otevrene], []);

    // 3. po tažení nad stanicí se otevře jen ona, nad ovládacím prvkem nic
    mys(obal, "pointerdown", { buttons: 1 });
    mapa.fire("dragstart");
    mys(window, "pointerup", { buttons: 0 });
    podBodem = a._vnitrek;
    mapa.fire("moveend");
    rovno([...otevrene], ["a"]);

    // 4. pohyb myši na prázdnou mapu nebo ovládací prvek zavře zaseknutý popisek i bez mouseout
    mys(ovladac, "pointermove");
    rovno([...otevrene], []);
    mys(c._el, "pointermove", { clientX: 30, clientY: 40 });
    rovno([...otevrene], ["c"]);
    rovno(c.posledniLatLng, { lat: 40, lng: 30 });
    mys(obal, "pointermove", { buttons: 1 });
    rovno([...otevrene], []);

    // 5. opuštění mapy a kolečko popisek zavřou, dotyk po tažení neotevírá hover popisek
    a._openTooltip({ type: "mouseover", target: a, originalEvent: { buttons: 0 } });
    obal.dispatchEvent(new Event("mouseleave"));
    rovno([...otevrene], []);
    a._openTooltip({ type: "mouseover", target: a, originalEvent: { buttons: 0 } });
    obal.dispatchEvent(new Event("wheel"));
    rovno([...otevrene], []);
    mys(obal, "pointerdown", { pointerType: "touch", buttons: 1 });
    mapa.fire("dragstart");
    podBodem = a._el;
    mapa.fire("moveend");
    rovno([...otevrene], []);

    // 6. klepnutí dotykovým prstem mimo otevřenou vrstvu i metoda zavri() zavřou popisek
    a._openTooltip({ type: "mouseover", target: a, originalEvent: { buttons: 0 } });
    mys(obal, "pointerdown", { pointerType: "touch", buttons: 1 });
    rovno([...otevrene], []);
    a._openTooltip({ type: "mouseover", target: a, originalEvent: { buttons: 0 } });
    hlidac.zavri();
    rovno([...otevrene], []);
  } finally {
    hlidac.znic();
    obal.remove();
  }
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

// Předpovědi a výstrahy IMGW

test("předpověď IMGW v grafu vychází z měření v době vydání", () => {
  const predpoved = { pocatek: "2026-12-23T06:00:00Z", body: [{ cas: "2026-12-24T06:00:00Z", hodnota: 310 }] };
  const mereni = [{ x: cas("2026-12-23T05:50:00Z"), y: 300 }, { x: cas("2026-12-23T06:00:00Z"), y: null },
    { x: cas("2026-12-23T07:00:00Z"), y: 305 }];
  const konec = { x: cas("2026-12-24T06:00:00Z"), y: 310 };
  rovno(bodyPredpovedi(predpoved, mereni, "imgw"), [{ x: cas("2026-12-23T06:00:00Z"), y: 300, pocatek: true }, konec]);
  // bez blízkého měření jen samotná předpověď, stejně jako vždycky u ČHMÚ
  rovno(bodyPredpovedi(predpoved, [{ x: cas("2026-12-22T06:00:00Z"), y: 290 }], "imgw"), [konec]);
  rovno(bodyPredpovedi(predpoved, mereni, "chmu"), [konec]);
});

const prvekStanice = (id, udaje) => ({ id, properties: { zdroj: "imgw", dbc: id, tok: "Odra", ...udaje } });

test("tabulka předpovědí IMGW: jen platné, nejdřív výstražné stavy a pak podle velikosti změny", () => {
  const prvky = [["a", "Słubice", 200], ["b", "Gozdowice", 300], ["c", "Chałupki", 250], ["d", "Nowa Sól", null]].map(([id, nazev, H]) =>
    prvekStanice(id, { nazev, H, cas: H === null ? null : "2026-12-23T10:00:00Z" }));
  const predpoved = (stanice, hodnoty, zdroj = "imgw") => ({ stanice, zdroj, pocatek: "2026-12-23T06:00:00Z",
    body: hodnoty.map(([denMesice, hodnota, stav = "normalni"]) => ({ cas: `2026-12-${denMesice}T06:00:00Z`, hodnota, stav })) });
  const { radky, dny, pocatek } = tabulkaImgw([
    predpoved("a", [[24, 205], [25, 190]]),
    predpoved("b", [[24, 340]]),
    predpoved("c", [[24, 251], [25, 301, "pl_vystrazny"]]),
    predpoved("d", [[23, 100]]),           // bez měření se bere celá předpověď
    predpoved("a", [[24, 1]], "chmu"),     // cizí zdroj
    predpoved("neznama", [[24, 1]]),
  ], prvky);
  rovno(radky.map((r) => [r.prvek.properties.nazev, r.stav, r.zmena]),
    [["Chałupki", "pl_vystrazny", 51], ["Gozdowice", null, 40], ["Słubice", null, -10], ["Nowa Sól", null, 0]]);
  rovno([dny.map((d) => d.slice(8, 10)), pocatek], [["23", "24", "25"], "2026-12-23T06:00:00Z"]);
  // hodnota pro dobu, která už je změřená, v tabulce není
  rovno(tabulkaImgw([predpoved("a", [[23, 199]])], prvky).radky, []);
});

// stanice ČHMÚ s hladinou 100 cm (měření 23. 12. v 10:00) a její předpověď s nejvyšší hodnotou ve 20:00
const cilChmu = (id, udaje) => prvekStanice(id, { zdroj: "chmu", nazev: id, H: 100, cas: "2026-12-23T10:00:00Z", ...udaje });
const predpovedChmu = (stanice, hodnota, { stav = "normalni", cas: kdy = "2026-12-23T20:00:00Z", ...udaje } = {}) => ({
  stanice, zdroj: "chmu", velicina: "H", jednotka: "cm", pocatek: "2026-12-23T06:00:00Z", konec: "2026-12-25T06:00:00Z",
  nejvyssi: { cas: kdy, hodnota, stav }, ...udaje,
});

test("tabulka předpovědí ČHMÚ: nejdřív SPA podle závažnosti, pak vzestupy a průtoky až za hladinami", () => {
  const prvky = [..."abcdefgh"].map((id) => cilChmu(id, id === "e" ? { H: null, Q: 5 } : id === "h" ? { H: null, cas: null } : {}));
  const { platne, radky } = tabulkaChmu([
    predpovedChmu("a", 104),
    predpovedChmu("b", 150, { stav: "spa1" }),
    predpovedChmu("c", 130),
    predpovedChmu("d", 95, { stav: "spa2", cas: "2026-12-23T08:00:00Z" }),   // vrchol už proběhl, SPA ale trvá
    predpovedChmu("e", 80, { velicina: "Q", jednotka: "m3/s" }),
    predpovedChmu("f", 100),                                                  // hladina se nezvedne
    predpovedChmu("g", 140, { cas: "2026-12-23T09:00:00Z", stav: "sucho" }),  // maximum před posledním měřením
    predpovedChmu("h", 200, { konec: "2026-12-23T09:00:00Z" }),               // předpověď skončila před posledním měřením
    predpovedChmu("a", 999, { zdroj: "imgw" }),
    predpovedChmu("neznama", 999),
  ], prvky, "2026-12-23T10:00:00Z");
  rovno(radky.map((r) => [r.prvek.id, r.stav, r.zmena]), [["d", "spa2", null], ["b", "spa1", 50], ["c", null, 30], ["a", null, 4], ["e", null, 75]]);
  rovno(platne.map((r) => r.prvek.id), ["a", "b", "c", "d", "e", "f", "g"]);
  rovno(platne.filter((r) => r.sucho).map((r) => r.prvek.id), ["g"]);
});

test("karta předpovědí ČHMÚ: počet řádků, všechny SPA jsou vidět a věty v obou jazycích", () => {
  const prvky = Array.from({ length: 12 }, (_, i) => cilChmu(`s${i}`));
  const html = (predpovedi, volby = {}) => predpovediChmuHtml(predpovedi, prvky, { radku: 4, rozbaleno: false, obeZeme: true, cip: () => "", ...volby });
  const radku = (text) => text.split("<tr><td").length - 1;
  const vzestupy = prvky.map((p, i) => predpovedChmu(p.id, 101 + i));
  rovno([html(vzestupy), html(vzestupy, { rozbaleno: true }), html(vzestupy.slice(0, 6))].map(radku), [4, 12, 6]);
  rovno(html(vzestupy).includes("Zobrazit všech 12"), true);
  rovno(html(vzestupy).includes("na stanici s11, do 23.\u00a012. o 12\u00a0cm"), true);
  const spa = prvky.map((p, i) => predpovedChmu(p.id, 200, i < 6 ? { stav: "spa1" } : {}));
  rovno(radku(html(spa)), 6);
  rovno(html(spa).includes("předpovězeno na 6 stanicích v Česku"), true);
  rovno([html([]), html(vzestupy.slice(0, 1).map((p) => ({ ...p, nejvyssi: { ...p.nejvyssi, hodnota: 90 } })))].map(radku), [0, 0]);
  nastavJazyk("en");
  try {
    rovno(html(vzestupy).includes("covers 12 stations"), true);
    rovno(html(spa.slice(0, 1)).includes("forecast at 1 station in Czechia"), true);
  } finally { nastavJazyk("cs"); }
});

test("přesnost předpovědí za ústav je vážená počtem porovnání", () => {
  const stanice = [
    { predstih: { 24: { dvojic: 30, abs_chyba: 2, setrvalost: 6 }, 48: { dvojic: 0, abs_chyba: null, setrvalost: null } } },
    { predstih: { 24: { dvojic: 10, abs_chyba: 6, setrvalost: 10 }, 48: { dvojic: 0, abs_chyba: null, setrvalost: null } } },
  ];
  rovno(souhrnPresnosti(stanice, [24, 48]), [{ hodin: 24, dvojic: 40, stanic: 2, chyba: 3, setrvalost: 7 }]);
});

test("výstrahy IMGW: souhrnná věta, sucho bez stupně a zkrácení dlouhého seznamu", () => {
  const vystraha = (udaje) => ({ cislo: "1", druh: "vzestup", stupen: 1, od: "2026-12-24T06:00:00Z", do: "2026-12-25T07:00:00Z", jev: "",
    pravdepodobnost: 80, prubeh: null, oblasti: [{ nazev: "Olza <b>", vojvodstvi: [] }], ...udaje });
  const html = (vystrahy, volby) => vystrahyHtml({ zkontrolovano: "2026-12-24T10:00:00Z", vystrahy }, { ted: cas("2026-12-24T11:00:00Z"), ...volby });
  const sucho = html([vystraha(), vystraha({ druh: "sucho", stupen: null, do: null })]);
  rovno(["1 výstrahu před vzestupem hladin a 1 výstrahu před hydrologickým suchem", "do odvolání", "1. stupeň", "Olza &lt;b&gt;"]
    .map((text) => sucho.includes(text)), [true, true, true, true]);
  rovno(sucho.includes("null"), false);
  const pocetPolozek = (text) => text.split('<li class="vystraha"').length - 1;
  const mnoho = Array.from({ length: 8 }, () => vystraha());
  rovno([pocetPolozek(html(mnoho)), pocetPolozek(html(mnoho, { rozbaleno: true })), pocetPolozek(html(mnoho.slice(0, 6)))], [5, 8, 6]);
  rovno(html([]).includes("žádnou hydrologickou výstrahu"), true);
  rovno(html([], { ted: cas("2026-12-24T15:00:00Z") }).includes("nemusí být aktuální"), true);
  rovno(vystrahyHtml({ zkontrolovano: null, vystrahy: [] }).includes("při příštím stahování"), true);
});

// Rozdělení stránek

test("rámeček stanice má v hlavičce její název, tok, zemi a značku podle stavu", () => {
  const prvek = document.createElement("div");
  prvek.innerHTML = ramecekStanice({ nazev: "Olza <b>", tok: "Odra", zdroj: "imgw", stav: "pl_vystrazny" }, { kod: "stanice", uroven: 4 }, "<p>obsah</p>");
  rovno([prvek.querySelector("h4").textContent, prvek.querySelector(".stanice-nazev p").textContent, prvek.querySelector(".stanice-volby")],
    ["Olza <b>", "Odra · Polsko", null]);
  rovno([...prvek.querySelector(".znacka").classList], ["znacka", "pl_vystrazny", "imgw"]);
  rovno(prvek.firstElementChild.getAttribute("aria-labelledby"), prvek.querySelector("h4").id);
  // stanice z adresy, která v databázi není
  prvek.innerHTML = ramecekStanice({ nazev: "123", stav: "bez_dat" }, { kod: "stanice" }, "");
  rovno([prvek.querySelector("h3").textContent, prvek.querySelector(".stanice-nazev p").textContent, prvek.querySelector(".znacka .ikona") !== null], ["123", "", true]);
});

test("rozcestník stránky má tlačítko ke každému oddílu, chybějící oddíl vybrat nejde", () => {
  const prvek = document.createElement("div");
  prvek.innerHTML = hlavaStranky("Analýza", "popis", [["povodi", "mapa", "Povodí"], ["srovnani", "srovnat", "Srovnání", true]]);
  rovno([...prvek.querySelectorAll("nav button")].map((b) => [b.dataset.oddil, b.textContent.trim(), b.disabled]),
    [["povodi", "Povodí", false], ["srovnani", "Srovnání", true]]);
});

// Vysvětlivky

test("vysvětlivky mají název a text v obou jazycích", () => {
  rovno(Object.entries(POJMY).filter(([, udaje]) => udaje.length !== 4 || udaje.some((text) => !text.trim())), []);
  rovno(pojem("spa", "SPA").includes('data-pojem="spa"'), true);
});

test("vysvětlivka se vejde do okna, u dolního okraje je nad pojmem", () => {
  const okno = { sirka: 400, vyska: 600 }, velikost = { sirka: 300, vyska: 100 };
  rovno(polohaVysvetlivky({ left: 20, top: 50, bottom: 70 }, velikost, okno), { vlevo: 20, shora: 78, nahoru: false });
  rovno(polohaVysvetlivky({ left: 350, top: 550, bottom: 570 }, velikost, okno), { vlevo: 92, shora: 442, nahoru: true });
  // když není místo nahoře ani dole, zůstane aspoň celá v okně
  rovno(polohaVysvetlivky({ left: 20, top: 60, bottom: 80 }, velikost, { sirka: 400, vyska: 160 }), { vlevo: 20, shora: 52, nahoru: false });
});

// Srovnání stanic

const zaokrouhli = (x, mist = 0) => Math.round(x * 10 ** mist) / 10 ** mist;

test("vzdálenost po povrchu Země v kilometrech", () => {
  // Bohumín až Gozdowice, na elipsoidu WGS 84 je to 422,0 km
  rovno(zaokrouhli(vzdalenost([49.9196, 18.328], [52.7631, 14.3167]), 1), 421.3);
  rovno(vzdalenost([50, 17], [50, 17]), 0);
});

test("hraniční řeka se najde pod českým i polským názvem, stanice jdou po proudu", () => {
  rovno([nazvyReky("Olza"), nazvyReky("Olše"), nazvyReky("Odra")], [["Olše", "Olza"], ["Olše", "Olza"], ["Odra"]]);
  const prvky = [
    prvekStanice("I2", { tok: "Olza", km: 40 }), prvekStanice("I1", { tok: "Olza", km: 72 }), prvekStanice("I3", { tok: "Odra", km: 1 }),
    prvekStanice("2", { zdroj: "chmu", tok: "Olše" }), prvekStanice("1", { zdroj: "chmu", tok: "Olše" }),
  ];
  rovno(staniceNaRece(prvky, "Olše").map((p) => p.id), ["1", "2", "I1", "I2"]);
});

test("řada si drží barvu, když se jiná stanice odebere", () => {
  const mista = pridelMista(new Map(), ["a", "b", "c"]);
  rovno([...mista], [["a", 0], ["b", 1], ["c", 2]]);
  rovno([...pridelMista(mista, ["a", "c"])], [["a", 0], ["c", 2]]);
  rovno([...pridelMista(mista, ["a", "c", "d", "e"])], [["a", 0], ["c", 2], ["d", 1], ["e", 3]]);
});

test("barvy řad se nevymýšlejí, od deváté se opakují s čárkováním", () => {
  const vzhledy = Array.from({ length: 32 }, (_, misto) => JSON.stringify(vzhledRady(misto)));
  rovno(new Set(vzhledy).size, 32);
  rovno([vzhledRady(0), vzhledRady(7).barva, vzhledRady(8).barva], [{ barva: "--rada-1", carkovani: [] }, "--rada-8", "--rada-1"]);
  rovno([vzhledRady(8).carkovani.length > 0, vzhledRady(32), vzhledRady(90)],
    [true, { barva: "--rada-dalsi", carkovani: [] }, { barva: "--rada-dalsi", carkovani: [] }]);
});

test("období srovnání: poslední dny včetně toho s posledním měřením, celý rok a neúplný rok", () => {
  rovno(oknoObdobi("30d", "2026-12-24"), { krok: "hodina", od: "2026-11-25", do: "2026-12-24" });
  rovno(oknoObdobi("vse", "2026-12-24"), { krok: "mesic", od: "1800-01-01", do: "2026-12-24" });
  rovno(oknoObdobi("1997", "2026-12-24"), { krok: "den", od: "1997-01-01", do: "1997-12-31" });
  rovno(oknoObdobi("2026", "2026-12-24"), { krok: "den", od: "2026-01-01", do: "2026-12-24" });
});

test("společná osa srovnání a body na ní", () => {
  const dny = casovaOsa("den", cas("2026-02-27T00:00:00Z"), cas("2026-03-02T00:00:00Z"));
  rovno(dny.map((x) => new Date(x).getUTCDate()), [27, 28, 1, 2]);
  rovno(casovaOsa("mesic", cas("2025-11-01T00:00:00Z"), cas("2026-02-01T00:00:00Z")).map((x) => new Date(x).getUTCMonth() + 1), [11, 12, 1, 2]);
  rovno(casovaOsa("hodina", cas("2026-02-27T10:20:00Z"), cas("2026-02-27T12:59:00Z")).length, 3);
  rovno(srovnejNaOsu([{ cas: "2026-02-28T00:00:00Z", hodnota: 0 }, { cas: "2026-03-02T00:00:00Z", hodnota: 5 }], dny), [null, 0, null, 5]);
});

test("souhrn řady a měřítka osy", () => {
  rovno(souhrnRady([null, 4, 2, null, 6]), { pocet: 3, prumer: 4, min: 2, max: 4 });
  rovno(souhrnRady([null, null]), null);
  const udaje = { prumer: 40, plocha: 4000 };
  rovno(["hodnoty", "procenta", "odchylka", "km2"].map((meritko) => vMeritku(50, meritko, udaje)), [50, 125, 10, 12.5]);
  rovno([vMeritku(null, "procenta", udaje), vMeritku(5, "procenta", { prumer: 0 }), vMeritku(5, "km2", { prumer: 1, plocha: null })], [null, null, null]);
  rovno([platneMeritko("Q", "km2"), platneMeritko("H", "km2"), platneMeritko("T", "odchylka")], ["km2", "hodnoty", "hodnoty"]);
});

// místo serveru jen zapíše, na co se web ptá a co z toho zrušil, odpověď nikdy nepřijde
function bezServeru(telo) {
  const puvodni = window.fetch;
  const dotazy = [];
  window.fetch = (adresa, { signal } = {}) => {
    dotazy.push({ stanice: new URL(adresa).pathname.match(/stanice\/([^/]+)\/rada$/)?.[1] ?? null, signal });
    return new Promise(() => {});
  };
  try { telo(() => dotazy.filter((d) => d.stanice).map((d) => `${d.stanice}${d.signal.aborted ? " zrušeno" : ""}`)); }
  finally { window.fetch = puvodni; }
}

const naOdre = ["A", "B", "C"].map((id, i) => ({
  id, geometry: { coordinates: [17 + i, 50] }, properties: { dbc: id, nazev: id, tok: "Odra", zdroj: "chmu", Q: 1 },
}));
const dataAnalyzy = {
  zdroj: "chmu", velicina: "Q", jednotka: "m3/s", veliciny: ["Q"], od: "2026-12-19", do: "2026-12-21", dni: 3,
  pravidla: { min_dnu_mesice: 20, min_dnu_roku: 330, klouzavy_prumer: 10, min_let_v_okne: 7 },
  uplnost: { roky: [{ rok: 2026, dni: 3, overenych: 0, dni_v_roce: 365, probiha: true }], let: 1, chybi: [], neuplne: [] },
  zakladni: { prumer: 2, median: 2, p10: 1, p90: 3, minimum: { hodnota: 1, datum: "2026-12-19" },
    maximum: { hodnota: 3, datum: "2026-12-21" }, dni: 3, overenych: 0 },
  chmu: null, mesice: { rok: 2026, pasmo: "min_max", mesice: [] }, roky: [], extremy: { nejvetsi: [], nejmensi: [] }, dny: null, imgw: null,
};

test("srovnání: další změna během načítání zruší jen dotazy, které už nejsou potřeba", () => bezServeru((dotazy) => {
  const srovnani = new Srovnani({ priZmene: () => {} });
  const zobraz = (nastaveni) => srovnani.zobraz({ prvky: naOdre, info: null, stanice: "A", data: dataAnalyzy, jednotka: "m³/s",
    nastaveni: { srovnani: ["B"], obdobi: "12m", meritko: "hodnoty", log: false, ...nastaveni } });
  zobraz({});
  rovno(dotazy(), ["A", "B"]);
  zobraz({ meritko: "procenta" });
  zobraz({ srovnani: ["B", "C"] });
  rovno(dotazy(), ["A", "B", "C"], "jiné měřítko a přidaná stanice");
  zobraz({ srovnani: ["C"] });
  rovno(dotazy(), ["A", "B zrušeno", "C"], "odebraná stanice");
  zobraz({ srovnani: ["C"], obdobi: "90d" });
  rovno(dotazy(), ["A zrušeno", "B zrušeno", "C zrušeno", "A", "C"], "jiné období");
  srovnani.odpoj();
  rovno(dotazy().filter((d) => !d.endsWith("zrušeno")), [], "odchod ze stránky");
}));

test("analýza: ovládání srovnání funguje i po prvním vykreslení", () => bezServeru((dotazy) => {
  const prvek = document.createElement("div");
  const analyza = new Analyza(prvek, { priZmene: () => {}, priVyberuNaMape: () => {}, priHledani: () => {} });
  analyza.nastavStanice(naOdre, null);
  Object.assign(analyza, { id: "A", data: dataAnalyzy });
  analyza.preloz();   // vykreslí stránku
  rovno(dotazy(), ["A"]);
  prvek.querySelector('button[data-pridej="reka0"]').click();
  rovno(dotazy(), ["A", "B", "C"], "přidaná řeka");
  prvek.querySelector('button[data-meritko="procenta"]').click();
  rovno(prvek.querySelector('button[data-meritko="procenta"]').getAttribute("aria-pressed"), "true", "měřítko");
  rovno(dotazy(), ["A", "B", "C"], "nic se nezrušilo");
}));

// Výpadek serveru a další pokus

const hlasky = (prvek) => [...prvek.querySelectorAll(".chyba-nacteni p")].map((p) => p.textContent);
const zkusZnovu = (prvek) => prvek.querySelector('.chyba-nacteni [data-akce="znovu"]').click();

async function dockej(podminka) {
  for (let i = 0; i < 200 && !podminka(); i++) await new Promise((hotovo) => { setTimeout(hotovo, 10); });
  if (!podminka()) throw new Error("nedočkal se");
}

// falešný server: odpovez(cesta) vrátí data, číslo znamená chybu s tímto kódem, null nikdy neodpoví
async function seServerem(odpovez, telo) {
  const puvodni = window.fetch;
  const dotazy = [];
  window.fetch = async (adresa) => {
    const cesta = new URL(adresa).pathname.split("/api/")[1];
    dotazy.push(cesta);
    const data = odpovez(cesta);
    if (data === null) return new Promise(() => {});
    return typeof data === "number" ? Response.json({ detail: "zkouška" }, { status: data }) : Response.json(data);
  };
  try { await telo(dotazy); } finally { window.fetch = puvodni; }
}

test("hláška o nenačtených datech řekne důvod a nabídne další pokus, u chybného dotazu ne", () => {
  const hlaska = (text, chyba) => {
    const prvek = document.createElement("div");
    prvek.innerHTML = chybaNacteni(text, chyba);
    return [...hlasky(prvek), !!prvek.querySelector("button")];
  };
  rovno(hlaska("Graf se nepodařilo načíst.", new ChybaApi(0)), ["Graf se nepodařilo načíst. Server neodpovídá.", true]);
  rovno(hlaska("Graf se nepodařilo načíst.", new ChybaApi(503, "zamčená databáze")),
    ["Graf se nepodařilo načíst. Data jsou momentálně nedostupná.", true]);
  rovno(hlaska("Graf se nepodařilo načíst.", new TypeError("vnitřní chyba")), ["Graf se nepodařilo načíst.", true]);
  rovno(hlaska("Graf se nepodařilo načíst.", new ChybaApi(422, "od <b> není datum")), ["Graf se nepodařilo načíst. od <b> není datum", false]);
  rovno(hlaska("Stanice v databázi není.", new ChybaApi(404, "neznámá stanice")), ["Stanice v databázi není.", false]);
});

const stanicniDetail = {
  id: "A", dbc: "1", nazev: "Zkušební", tok: "Odra", zdroj: "chmu", povodi: null, povodi_nazev: null, lat: null, lon: null,
  aktualni: { cas: "2026-12-21T12:00:00Z", stav: "normalni", H: 150, Q: null, T: null, tendence: null, zmena_3h: null, posledni: {} },
  veliciny: [{ velicina: "H", jednotka: "cm", od: "2026-12-01T00:00:00Z", do: "2026-12-21T12:00:00Z" }],
  spa_podle: "H", limity: {}, predpovedi: { H: true }, charakteristiky: null, merna_krivka: null, rady: [],
};
const stanicniRada = {
  velicina: "H", jednotka: "cm", krok: "puvodni", od: "2026-12-14T12:00:00Z", do: "2026-12-21T12:00:00Z", zdroje: [],
  body: [{ cas: "2026-12-21T11:50:00Z", hodnota: 149, overeno: false }, { cas: "2026-12-21T12:00:00Z", hodnota: 150, overeno: false }],
};

await testCeka("detail: výpadek při načítání grafu a předpovědi, další pokus, obnova na pozadí a změna období", async () => {
  const chybi = new Set(["stanice/A/rada", "stanice/A/predpoved"]);
  let { cas: mereni } = stanicniDetail.aktualni;
  await seServerem((cesta) => (chybi.has(cesta) ? 503 : cesta.endsWith("/rada") ? stanicniRada
    : cesta.endsWith("/predpoved") ? { pocatek: null, jednotka: "cm", nejvyssi: null, body: [] }
      : { ...stanicniDetail, aktualni: { ...stanicniDetail.aktualni, cas: mereni } }), async (dotazy) => {
    const prvek = document.createElement("div");
    const detail = new Detail(prvek, { priZavreni: () => {}, priZmene: () => {}, priChybe: () => {} });
    const odkazy = () => [...prvek.querySelectorAll(".export a")].map((a) => a.hasAttribute("href") && !a.classList.contains("disabled"));
    try {
      detail.otevri("A");
      await dockej(() => hlasky(prvek).length === 2);
      rovno(hlasky(prvek).map((h) => h.split(".")[0]), ["Předpověď se nepodařilo načíst", "Graf se nepodařilo načíst"]);
      rovno([odkazy(), prvek.querySelector(".graf-legenda").textContent], [[false, false], ""], "bez grafu není co stáhnout");
      chybi.delete("stanice/A/predpoved");
      zkusZnovu(prvek);
      await dockej(() => hlasky(prvek).length === 1 && !prvek.querySelector(".graf-obal .nacitani"));
      rovno(hlasky(prvek), ["Graf se nepodařilo načíst. Data jsou momentálně nedostupná."], "předpověď už je, graf ještě ne");
      chybi.clear();
      dotazy.length = 0;
      zkusZnovu(prvek);
      await dockej(() => odkazy()[0]);
      rovno([dotazy, hlasky(prvek), odkazy(), !!detail.grafRady], [["stanice/A/rada", "stanice/A/predpoved"], [], [true, true], true],
        "znovu jen graf");

      chybi.add("stanice/A/rada").add("stanice/A/predpoved");
      mereni = "2026-12-21T12:10:00Z";
      await detail.obnov();
      rovno([detail.detail.aktualni.cas, hlasky(prvek), odkazy(), !!detail.grafRady], [mereni, [], [true, true], true], "obnova na pozadí nechá předchozí graf");
      prvek.querySelector('[data-obdobi="1r"]').click();
      await dockej(() => hlasky(prvek).length);
      rovno([detail.grafRady, odkazy(), prvek.querySelector(".graf-legenda").textContent], [null, [false, false], ""], "pod novým obdobím starý graf nezůstane");
    } finally {
      detail.zavri();
    }
  });
});

await testCeka("detail: nezdařené stažení řekne proč a tlačítka jdou zase použít", () => seServerem((cesta) => (cesta.endsWith("/export") ? 504
  : cesta.endsWith("/rada") ? stanicniRada : { ...stanicniDetail, predpovedi: {} }), async () => {
  const prvek = document.createElement("div");
  const zpravy = [];
  const detail = new Detail(prvek, { priZavreni: () => {}, priZmene: () => {}, priChybe: (text) => zpravy.push(text) });
  try {
    await detail.otevri("A");
    const klik = new MouseEvent("click", { bubbles: true, cancelable: true });
    prvek.querySelector('.export [data-format="csv"]').dispatchEvent(klik);
    rovno([klik.defaultPrevented, prvek.querySelector(".export").getAttribute("aria-busy")], [true, "true"], "připravuje se");
    await dockej(() => zpravy.length);
    rovno([zpravy, prvek.querySelector(".export").hasAttribute("aria-busy")], [["Soubor se nestihl připravit, zkuste prosím kratší období."], false]);
    const novyPanel = new MouseEvent("click", { bubbles: true, cancelable: true, ctrlKey: true });
    prvek.addEventListener("click", (u) => { rovno(u.defaultPrevented, false, "Ctrl a klik patří prohlížeči"); u.preventDefault(); }, { once: true });
    prvek.querySelector('.export [data-format="csv"]').dispatchEvent(novyPanel);
    rovno(prvek.querySelector(".export").hasAttribute("aria-busy"), false);
  } finally {
    detail.zavri();
  }
}));

await testCeka("přehled a analýza: jedno kliknutí zopakuje všechny nezdařené dotazy", async () => {
  let kod = 503;
  await seServerem(() => kod, async (dotazy) => {
    const prehled = document.createElement("div");
    new Prehled(prehled, { priVyberu: () => {}, priZmene: () => {}, priAnalyze: () => {} }).zobraz({}, [
      { id: "B", geometry: null, properties: { dbc: "294000", nazev: "Bohumín", tok: "Odra", zdroj: "chmu", stav: "normalni" } }]);
    await dockej(() => hlasky(prehled).length === 3);   // výstrahy IMGW se bez polských stanic neukazují
    kod = null;
    const nezdarene = dotazy.splice(0);
    rovno([...nezdarene].sort(), ["predpovedi", "predpovedi/presnost", "stanice/B", "vystrahy"]);
    zkusZnovu(prehled);
    rovno([hlasky(prehled).length, [...dotazy].sort()], [0, [...nezdarene].sort()], "přehled");

    kod = 503;
    dotazy.length = 0;
    const stranka = document.createElement("div");
    stranka.className = "stranka";
    const prvek = stranka.appendChild(document.createElement("div"));
    const analyza = new Analyza(prvek, { priZmene: () => {}, priVyberuNaMape: () => {}, priHledani: () => {} });
    analyza.nastavStanice(naOdre, null);
    analyza.otevri("A");
    await dockej(() => hlasky(prvek).length === 2);
    kod = null;
    dotazy.length = 0;
    zkusZnovu(prvek);
    rovno([hlasky(prvek).length, dotazy], [0, ["analyza/povodi", "stanice/A/analyza"]], "analýza");
  });
});

await testCeka("srovnání: znovu se ptá jen na řady, které se nenačetly", async () => {
  const chybi = new Set(["B"]);
  await seServerem((cesta) => (chybi.has(cesta.split("/")[1]) ? 500 : { body: [{ cas: "2026-12-20T00:00:00Z", hodnota: 1 }] }), async (dotazy) => {
    const srovnani = new Srovnani({ priZmene: () => {} });
    document.body.append(srovnani.prvek);
    try {
      srovnani.zobraz({ prvky: naOdre, info: null, stanice: "A", data: dataAnalyzy, jednotka: "m³/s",
        nastaveni: { srovnani: ["B", "C"], obdobi: "12m", meritko: "hodnoty", log: false } });
      await dockej(() => hlasky(srovnani.prvek).length === 1 && !srovnani.bezi.size);
      rovno(hlasky(srovnani.prvek), ["Nepodařilo se načíst: B. Data jsou momentálně nedostupná."]);
      chybi.clear();
      dotazy.length = 0;
      zkusZnovu(srovnani.prvek);
      await dockej(() => !srovnani.bezi.size);
      rovno([dotazy, hlasky(srovnani.prvek), srovnani.rady.length], [["stanice/B/rada"], [], 3]);
    } finally {
      srovnani.odpoj();
      srovnani.prvek.remove();
    }
  });
});

test("popisky na konci čar se nepřekryjí a zůstanou v grafu", () => {
  rovno(rozestup([10, 12, 80], 16, 8, 100), [10, 26, 80]);
  rovno(rozestup([90, 95, 99], 16, 8, 100), [68, 84, 100]);
  rovno(rozestup([2], 16, 8, 100), [8]);
});

// Boční panel (šířka na desktopu a stažení na mobilu)

test("šířka bočního panelu: meze podle okna a poškozený záznam", () => {
  rovno(mezeSirkyPanelu(1920), { min: 360, max: 860 });
  rovno(mezeSirkyPanelu(1280), { min: 360, max: 832 });
  rovno(mezeSirkyPanelu(900), { min: 360, max: 580 });
  rovno(omezSirkuPanelu(200, 1440), 360);
  rovno(omezSirkuPanelu(1200, 1440), 860);
  rovno(omezSirkuPanelu(640.4, 1440), 640);
  rovno([sirkaPaneluZTextu("480"), sirkaPaneluZTextu("0"), sirkaPaneluZTextu("-10"), sirkaPaneluZTextu("abc"), sirkaPaneluZTextu(null)],
    [480, null, null, null, null]);
});

test("šířka bočního panelu: tažení, meze, pamatování přes schování a obnovení dvojklikem", () => {
  const klic = "test-sirka-panelu";
  localStorage.removeItem(klic);
  const plocha = document.createElement("div");
  const panel = document.createElement("aside");
  panel.style.width = "var(--sirka-panelu, 560px)";
  const oddelovac = document.createElement("div");
  plocha.append(panel, oddelovac);
  document.body.append(plocha);
  let okno = 1440;
  let uzky = false;
  const ovladani = pripojSirkuPanelu(plocha, panel, oddelovac, {
    klic,
    jeUzky: () => uzky,
    sirkaOkna: () => okno,
  });
  const ukazatel = (typ, volby) => oddelovac.dispatchEvent(new PointerEvent(typ, { bubbles: true, pointerId: 1, button: 0, ...volby }));
  try {
    // tažení změní šířku, hlídá meze a uloží ji po puštění
    ukazatel("pointerdown", { clientX: 560 });
    rovno(plocha.classList.contains("meni-sirku"), true);
    ukazatel("pointermove", { clientX: 700 });
    rovno([plocha.style.getPropertyValue("--sirka-panelu"), localStorage.getItem(klic)], ["700px", null]);
    ukazatel("pointermove", { clientX: 1400 });
    rovno(plocha.style.getPropertyValue("--sirka-panelu"), "860px");
    ukazatel("pointermove", { clientX: 720 });
    ukazatel("pointerup", { clientX: 720 });
    rovno([plocha.classList.contains("meni-sirku"), localStorage.getItem(klic)], [false, "720"]);

    // po schování a znovuzobrazení zůstane stejná šířka
    plocha.classList.add("panel-schovany");
    plocha.classList.remove("panel-schovany");
    rovno(plocha.style.getPropertyValue("--sirka-panelu"), "720px");

    // menší okno dočasně zúží panel, ale nepřepíše uloženou volbu; po zvětšení se vrátí
    okno = 900;
    ovladani.pouzij();
    rovno([plocha.style.getPropertyValue("--sirka-panelu"), localStorage.getItem(klic)], ["580px", "720"]);
    okno = 1440;
    ovladani.pouzij();
    rovno(plocha.style.getPropertyValue("--sirka-panelu"), "720px");

    // mobilní zobrazení si bere vlastní centrovanou šířku, po návratu na desktop se vrátí uložená
    uzky = true;
    ovladani.pouzij();
    rovno(plocha.style.getPropertyValue("--sirka-panelu"), "");
    uzky = false;
    ovladani.pouzij();
    rovno(plocha.style.getPropertyValue("--sirka-panelu"), "720px");

    // klávesnice a dvojklik pro návrat na výchozí
    oddelovac.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft" }));
    rovno(plocha.style.getPropertyValue("--sirka-panelu"), "696px");
    oddelovac.dispatchEvent(new KeyboardEvent("keydown", { key: "Home" }));
    rovno(plocha.style.getPropertyValue("--sirka-panelu"), "360px");
    oddelovac.dispatchEvent(new MouseEvent("dblclick"));
    rovno([plocha.style.getPropertyValue("--sirka-panelu"), localStorage.getItem(klic)], ["", null]);
  } finally {
    ovladani.znic();
    plocha.remove();
    localStorage.removeItem(klic);
  }
});

test("mobilní panel: stažení za horní úchyt dolů panel zavře, krátký tah ho vrátí", () => {
  const plocha = document.createElement("div");
  const panel = document.createElement("aside");
  const madlo = document.createElement("div");
  const clona = document.createElement("div");
  panel.append(madlo);
  plocha.append(clona, panel);
  document.body.append(plocha);
  let zavreno = 0;
  let cas = 1000;
  const ovladani = pripojStazeniPanelu(madlo, panel, clona, {
    priZavreni: () => { zavreno += 1; },
    jeUzky: () => true,
    ted: () => cas,
  });
  const tah = (typ, clientY) => madlo.dispatchEvent(new PointerEvent(typ, { bubbles: true, pointerId: 1, pointerType: "touch", clientY }));
  try {
    // krátký pomalý tah dolů panel nezavře a uklidí posun i třídu taha-panel na ploše
    tah("pointerdown", 100);
    rovno(plocha.classList.contains("taha-panel"), true);
    cas += 400;
    tah("pointermove", 130);
    rovno(panel.style.getPropertyValue("--posun-panelu"), "30px");
    tah("pointerup", 130);
    rovno([zavreno, panel.style.getPropertyValue("--posun-panelu"), plocha.classList.contains("taha-panel")], [0, "", false]);

    // ztráta zachycení ukazatele stav také uklidí
    tah("pointerdown", 100);
    tah("pointermove", 140);
    madlo.dispatchEvent(new PointerEvent("lostpointercapture", { bubbles: true, pointerId: 1 }));
    rovno([zavreno, panel.style.getPropertyValue("--posun-panelu"), plocha.classList.contains("taha-panel")], [0, "", false]);

    // dlouhý tah dolů panel zavře
    tah("pointerdown", 100);
    cas += 300;
    tah("pointermove", 240);
    tah("pointerup", 240);
    rovno(zavreno, 1);
  } finally {
    ovladani.znic();
    plocha.remove();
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
