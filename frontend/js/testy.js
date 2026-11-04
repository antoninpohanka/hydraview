// Testy funkcí frontendu, které nepotřebují server: časová osa a osa y grafu, zápis čísel
// a časů, dny překročení průtoku, angličtina, pomocné funkce Analýzy a našeptávač hledání.
// Spuštění: v prohlížeči stránka /testy.html
// (při běžícím API). Časové testy počítají s pásmem Europe/Prague (SEČ a SELČ), v jiném
// se přeskočí.

import { median, procento, tridaProcent, useky } from "./analyza.js";
import { _vnitrek as osa, formatCasu } from "./casova-osa.js";
import { dnyPrekroceni, prvniMalym } from "./detail.js";
import * as f from "./format.js";
import { MESICE, MESICE_EN, caryLimitu, nazevPredstihu, okrajOsy } from "./graf.js";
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
  if (a !== b) throw new Error(`${popis} čekal jsem ${b}, je ${a}`);
}

const praha = Intl.DateTimeFormat().resolvedOptions().timeZone === "Europe/Prague";
const cas = (text) => new Date(text).getTime();

// --- časová osa ---------------------------------------------------------------

test("hodina je vždy 60 minut, i přes změnu času", () => {
  rovno(osa.pridej(cas("2026-10-25T00:30:00Z"), 1, "hour"), cas("2026-10-25T01:30:00Z"));
});

test("přičtení dne a měsíce v místním čase", () => {
  if (!praha) return;
  // 24. 10. 12:00 SELČ + 1 den = 25. 10. 12:00 SEČ: v UTC je to 25 hodin
  rovno(osa.pridej(cas("2026-10-24T10:00:00Z"), 1, "day"), cas("2026-10-25T11:00:00Z"));
  rovno(osa.pridej(cas("2026-01-15T11:00:00Z"), 1, "month"), cas("2026-02-15T11:00:00Z"));
});

test("začátek dne, týdne (pondělí) a měsíce", () => {
  if (!praha) return;
  rovno(osa.zacatek(cas("2026-10-28T15:20:00Z"), "day"), cas("2026-10-27T23:00:00Z"));
  rovno(osa.zacatek(cas("2026-10-28T15:20:00Z"), "week"), cas("2026-10-25T23:00:00Z"));      // pondělí 26. 10.
  rovno(osa.zacatek(cas("2026-10-28T15:20:00Z"), "month"), cas("2026-09-30T22:00:00Z"));     // 1. 10. SELČ
  rovno(osa.zacatek(cas("2026-10-28T15:20:00Z"), "year"), cas("2025-12-31T23:00:00Z"));
});

test("rozdíl počítá jen celé jednotky", () => {
  rovno(osa.rozdil(cas("2026-10-18T12:00:00Z"), cas("2026-10-18T09:30:00Z"), "hour"), 2);
  if (!praha) return;
  rovno(osa.rozdil(cas("2026-10-26T11:00:00Z"), cas("2026-10-24T10:00:00Z"), "day"), 2);  // přes změnu času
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

// --- zápis čísel a časů ------------------------------------------------------------

test("čísla podle veličiny", () => {
  rovno(f.cislo(170, "H"), "170");
  rovno(f.cislo(145.25, "H"), "145,3");
  rovno(f.cislo(1520, "Q"), "1\u00a0520");                 // mezera mezi tisíci je nezlomitelná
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

// --- dny překročení (M-denní průtoky Bohumína) ------------------------------------------

const BOHUMIN = [[30, 88.6], [60, 58.3], [90, 45.5], [120, 37.3], [150, 31.2], [180, 26.8], [210, 23.1],
                 [240, 19.6], [270, 16.8], [300, 14.2], [330, 11.3], [355, 8.36], [364, 6.55]]
  .map(([m, q]) => ({ m, q }));

test("dny překročení mezi M-denními průtoky", () => {
  rovno(dnyPrekroceni(26.8, BOHUMIN), "asi 180 dní v roce");
  rovno(dnyPrekroceni(9.0, BOHUMIN), "asi 350 dní v roce");      // 330 + (11,3 − 9) / (11,3 − 8,36) × 25
  rovno(dnyPrekroceni(100, BOHUMIN), "méně než 30 dní v roce");
  rovno(dnyPrekroceni(5, BOHUMIN), "více než 364 dní v roce");
  rovno(dnyPrekroceni(5, []), null);
});

// --- grafy -----------------------------------------------------------------------------

test("osa y: okraj nahoře i dole, průtok ne pod nulu", () => {
  const prutok = { min: 0.5, max: 50.5 };
  okrajOsy(prutok, "Q");                                      // okraj 3 % z 50 = 1,5
  rovno([prutok.min, prutok.max], [0, 52]);
  const stav = { min: -4, max: 46 };
  okrajOsy(stav, "H");                                        // vodní stav pod nulou být může
  rovno([stav.min, stav.max], [-5.5, 47.5]);
  const prazdna = { min: null, max: null };
  okrajOsy(prazdna, "Q");
  rovno([prazdna.min, prazdna.max], [null, null]);
});

test("celé názvy měsíců a předstih předpovědi slovy", () => {
  rovno(MESICE.length, 12);
  rovno([MESICE[0], MESICE[6], MESICE[11]], ["leden", "červenec", "prosinec"]);
  rovno(nazevPredstihu(0), "Začátek předpovědi");
  rovno(nazevPredstihu(1), "Na 1 hodinu dopředu");
  rovno(nazevPredstihu(3), "Na 3 hodiny dopředu");
  rovno(nazevPredstihu(24), "Na 24 hodin dopředu");
});

test("název stavu uprostřed věty: zkratka SPA zůstane velkými", () => {
  rovno(prvniMalym("2. SPA – pohotovost"), "2. SPA – pohotovost");
  rovno(prvniMalym("Normální stav"), "normální stav");
});

// --- angličtina --------------------------------------------------------------------------

// Test v angličtině; jazyk se vrátí na češtinu, i když test neprojde.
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
  rovno(nazevPredstihu(0), "Start of the forecast");
  rovno(nazevPredstihu(1), "1 hour ahead");
  rovno(nazevPredstihu(24), "24 hours ahead");
  rovno(dnyPrekroceni(26.8, BOHUMIN), "about 180 days a year");
  rovno(dnyPrekroceni(100, BOHUMIN), "less than 30 days a year");
});

anglicky("anglicky: stavy, tendence, veličiny, povodí, limity v grafu", () => {
  rovno(STAVY.spa2.nazev, "Flood level 2 – alert");
  rovno(TENDENCE.setrvaly.nazev, "steady");
  rovno(f.nazevVeliciny("Q"), "Discharge");
  rovno(f.nazevPovodi("2-01", "Odra po Opavu"), "Odra down to the Opava");
  rovno(f.nazevUkazatele("HD", "Průměrné denní vodní stavy"), "Daily mean water levels");
  rovno(f.nazevUkazatele("XY", "Neznámý ukazatel"), "Neznámý ukazatel");     // neznámý zůstane česky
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

// --- záložka Analýza a hledání --------------------------------------------------------------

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
    n.zobraz("op");                          // název začíná dotazem, pak tok (podle názvu)
    rovno([...seznam.querySelectorAll("li[data-id]")].map((li) => li.dataset.id), ["2", "3", "1"]);
    rovno([pole.getAttribute("aria-expanded"), pole.getAttribute("aria-activedescendant")], ["true", "navrh-0"]);
    n.klavesa(new KeyboardEvent("keydown", { key: "ArrowDown" }));
    n.klavesa(new KeyboardEvent("keydown", { key: "ArrowDown" }));
    n.klavesa(new KeyboardEvent("keydown", { key: "ArrowDown" }));     // za posledním zase první
    n.klavesa(new KeyboardEvent("keydown", { key: "ArrowDown" }));
    n.klavesa(new KeyboardEvent("keydown", { key: "Enter" }));
    rovno([vybrano, seznam.hidden, pole.getAttribute("aria-expanded")], ["3", true, "false"]);
    n.zobraz("bohu");                         // bez diakritiky
    rovno(seznam.querySelector("li[data-id]").dataset.id, "4");
    n.zobraz("xyz");
    rovno(seznam.querySelectorAll("li[data-id]").length, 0);
  } finally {
    pole.remove();
    seznam.remove();
  }
});

// --- výsledek ---------------------------------------------------------------------------

const chyby = vysledky.filter((v) => !v.ok);
window.vysledekTestu = { testu: vysledky.length, chyb: chyby.length, chyby };
document.querySelector("#vysledek").innerHTML = `
  <h1>${chyby.length ? `Neprošlo: ${chyby.length} z ${vysledky.length}` : `Vše v pořádku: ${vysledky.length} testů`}</h1>
  ${praha ? "" : "<p>Prohlížeč není v pásmu Europe/Prague, časové testy se přeskočily.</p>"}
  <ul>${vysledky.map((v) => `<li class="${v.ok ? "ok" : "chyba"}">${v.ok ? "✓" : "✗"} ${f.bezpecne(v.nazev)}
    ${v.ok ? "" : `<br><small>${f.bezpecne(v.zprava)}</small>`}</li>`).join("")}</ul>`;
