// Lepidlo stránky: načte data, propojí mapu, seznam a detail, přepíná záložky Mapa, Přehled
// a Analýza, drží vybranou stanici v adrese (#/stanice/294000?velicina=Q&obdobi=30d,
// #/prehled, #/analyza/294000?velicina=H), takže jde poslat odkaz a funguje tlačítko Zpět,
// přepíná jazyk (čeština, angličtina) a světlý a tmavý režim a jednou za pět minut obnoví data.

import { Analyza, VYCHOZI_ANALYZY } from "./analyza.js";
import { api } from "./api.js";
import { Detail, OBDOBI, VYCHOZI } from "./detail.js";
import * as f from "./format.js";
import { prekresliVse } from "./graf.js";
import { ikona } from "./ikony.js";
import { jazyk, nastavJazyk, priZmeneJazyka, t, vychoziJazyk } from "./jazyk.js";
import { Mapa } from "./mapa.js";
import { Naseptavac } from "./naseptavac.js";
import { Prehled } from "./prehled.js";
import { Seznam, proHledani } from "./seznam.js";
import { prevezmiNazvy } from "./stavy.js";

// Jazyk jako první: mapa, seznam a detail ho potřebují už při založení.
nastavJazyk(vychoziJazyk());

const OBNOVA_DAT = 5 * 60e3;                 // ms; nová data přicházejí jednou za hodinu, víc není třeba
const UZKY = window.matchMedia("(max-width: 839px)");

const prvky = {
  panel: document.querySelector(".panel"),
  seznam: document.querySelector("#pohled-seznam"),
  detail: document.querySelector("#pohled-detail"),
  hledani: document.querySelector("#hledani"),
  smazat: document.querySelector("#smazat-hledani"),
  motiv: document.querySelector("#motiv"),
  jazyk: document.querySelector("#jazyk"),
  prepinac: document.querySelector("#prepni-panel"),
  prubeh: document.querySelector(".lista .prubeh"),
  snackbar: document.querySelector(".snackbar"),
  aplikace: document.querySelector(".aplikace"),
  mapa: document.querySelector("#mapa"),
  zalozky: document.querySelector("#zalozky"),
  hledatKruh: document.querySelector("#hledat-kruh"),
  zavritHledani: document.querySelector("#zavrit-hledani"),
  naseptavac: document.querySelector("#naseptavac"),
  sonda: document.querySelector(".sonda-navigace"),
  stranky: { prehled: document.querySelector("#stranka-prehled"), analyza: document.querySelector("#stranka-analyza") },
};

const stav = {
  info: null, prvky: [], posledniObnova: 0, vybrana: null, chybaStartu: null,
  zalozka: "mapa",
  mapaAdresa: "#/",                          // kam vede záložka Mapa (naposledy otevřená stanice)
  analyzaAdresa: null,                       // kam vede záložka Analýza
  zobrazenaMapa: null,                       // adresa, podle které je mapa naposledy vykreslená
  zobrazenaAnalyza: null,
  hledaniOtevrene: false,                    // telefon: pole hledání dole nad klávesnicí
};

// --- Snackbar ---------------------------------------------------------------------

let casovacZpravy = null;
function zprava(text) {
  prvky.snackbar.querySelector("p").textContent = text;
  prvky.snackbar.classList.add("zobrazeny");
  clearTimeout(casovacZpravy);
  casovacZpravy = setTimeout(() => prvky.snackbar.classList.remove("zobrazeny"), 6000);
}
prvky.snackbar.querySelector("button").addEventListener("click", () => prvky.snackbar.classList.remove("zobrazeny"));

// --- Světlý a tmavý režim -----------------------------------------------------------

const MOTIVY = [
  { kod: null, ikona: "automaticky", cs: "Režim podle systému", en: "Theme follows the system" },
  { kod: "svetly", ikona: "svetly", cs: "Světlý režim", en: "Light theme" },
  { kod: "tmavy", ikona: "tmavy", cs: "Tmavý režim", en: "Dark theme" },
];

function nactiMotiv() {
  try { return localStorage.getItem("motiv"); } catch { return null; }   // soukromé okno může úložiště zakázat
}

function nastavMotiv(kod, ulozit = true) {
  if (kod) document.documentElement.dataset.motiv = kod;
  else delete document.documentElement.dataset.motiv;
  if (ulozit) {
    try { kod ? localStorage.setItem("motiv", kod) : localStorage.removeItem("motiv"); } catch { /* nevadí */ }
  }
  popisMotivu();
  prekresliVse();
  mapa?.prebarvi();
}

// Ikona a popisek tlačítka podle zvoleného režimu a jazyka
function popisMotivu() {
  const motiv = MOTIVY.find((m) => m.kod === (document.documentElement.dataset.motiv ?? null)) ?? MOTIVY[0];
  const popis = t(motiv.cs, motiv.en);
  prvky.motiv.innerHTML = ikona(motiv.ikona, popis);
  prvky.motiv.title = `${popis} (${t("klikni pro změnu", "click to change")})`;
}

prvky.motiv.addEventListener("click", () => {
  const index = MOTIVY.findIndex((m) => m.kod === (document.documentElement.dataset.motiv ?? null));
  nastavMotiv(MOTIVY[(index + 1) % MOTIVY.length].kod);
});
window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
  if (!document.documentElement.dataset.motiv) { prekresliVse(); mapa?.prebarvi(); }
});

// --- Jazyk ------------------------------------------------------------------------------

// Přepnutí bez obnovení stránky: co je na stránce napsané, se vypíše znovu (priZmeneJazyka níž).
prvky.jazyk.addEventListener("click", (u) => {
  const tlacitko = u.target.closest("button[data-volba-jazyka]");
  if (!tlacitko || tlacitko.dataset.volbaJazyka === jazyk()) return;
  nastavJazyk(tlacitko.dataset.volbaJazyka, { ulozit: true });
  // odkaz s ?lang= by jinak po obnovení stránky vrátil původní jazyk
  const adresa = new URL(location.href);
  if (adresa.searchParams.has("lang")) {
    adresa.searchParams.set("lang", jazyk());
    history.replaceState(history.state, "", adresa);
  }
});

function popisJazyka() {
  for (const tlacitko of prvky.jazyk.querySelectorAll("button[data-volba-jazyka]")) {
    tlacitko.setAttribute("aria-pressed", String(tlacitko.dataset.volbaJazyka === jazyk()));
  }
}

// --- Spodní list na telefonu ------------------------------------------------------------

// Tři polohy: nízko (jen hlavička), půlka, vysoko. Tah za úchyt, klik na úchyt přepíná.
// Nízko kouká z listu hlavička nad plovoucí lištou záložek (--misto-navigace, aplikace.css).
const POLOHY = { nizko: "calc(100% - 128px - var(--misto-navigace))", pulka: "52%", vysoko: "0px" };
let poloha = "pulka";

function nastavPolohu(nova) {
  poloha = nova;
  prvky.panel.style.setProperty("--posun-listu", POLOHY[nova]);
  aktualizujNavigaci();
}

(function tahListu() {
  const uchyt = prvky.panel.querySelector(".panel-uchyt");
  let start = null;
  uchyt.addEventListener("pointerdown", (u) => {
    start = { y: u.clientY, posun: new DOMMatrix(getComputedStyle(prvky.panel).transform).m42, cas: u.timeStamp };
    uchyt.setPointerCapture(u.pointerId);
    prvky.panel.classList.add("tahne");
  });
  uchyt.addEventListener("pointermove", (u) => {
    if (!start) return;
    const posun = Math.max(0, start.posun + u.clientY - start.y);
    prvky.panel.style.setProperty("--posun-listu", `${posun}px`);
  });
  const konec = (u) => {
    if (!start) return;
    const dy = u.clientY - start.y;
    const rychlost = dy / Math.max(1, u.timeStamp - start.cas);
    prvky.panel.classList.remove("tahne");
    if (Math.abs(dy) < 6) {                  // klik: další poloha
      nastavPolohu({ nizko: "pulka", pulka: "vysoko", vysoko: "nizko" }[poloha]);
    } else {
      const vyska = prvky.panel.getBoundingClientRect().height;
      const cil = start.posun + dy + rychlost * 200;                // švihnutí dojede dál
      const kandidati = { vysoko: 0, pulka: vyska * 0.52, nizko: vyska - 128 - prvky.sonda.offsetHeight };
      nastavPolohu(Object.entries(kandidati).sort((a, b) => Math.abs(a[1] - cil) - Math.abs(b[1] - cil))[0][0]);
    }
    start = null;
  };
  uchyt.addEventListener("pointerup", konec);
  uchyt.addEventListener("pointercancel", konec);
})();

// --- Panel do boku (široký displej) -----------------------------------------------------

// Schovaný panel odjede doleva a zůstane z něj jen úchyt u okraje, mapa je vidět celá.
// Prohlížeč si volbu pamatuje jako režim. Na telefonu je panel spodní list, tam to neplatí.
let panelOtevreny = true;

function nactiPanel() {
  try { return localStorage.getItem("panel") !== "schovany"; } catch { return true; }
}

function nastavPanel(otevreny, { ulozit = true, animovat = true } = {}) {
  panelOtevreny = otevreny;
  const plocha = prvky.panel.parentElement;
  plocha.classList.toggle("bez-animace", !animovat);
  plocha.classList.toggle("panel-schovany", !otevreny);
  nastavOvladatelnost();
  const popis = otevreny ? t("Schovat panel se stanicemi", "Hide the station panel")
                         : t("Zobrazit panel se stanicemi", "Show the station panel");
  prvky.prepinac.innerHTML = ikona(otevreny ? "doleva" : "dalsi", popis);
  prvky.prepinac.title = popis;
  prvky.prepinac.setAttribute("aria-expanded", String(otevreny));
  if (!animovat) {
    void plocha.offsetWidth;                // prohlížeč stav použije hned, bez přejezdu
    requestAnimationFrame(() => plocha.classList.remove("bez-animace"));
  }
  if (ulozit) {
    try { otevreny ? localStorage.removeItem("panel") : localStorage.setItem("panel", "schovany"); } catch { /* nevadí */ }
  }
}

prvky.prepinac.addEventListener("click", () => nastavPanel(!panelOtevreny));

// Kolik pixelů mapy zakrývá panel (aby stanice po přiblížení nebyla pod ním).
function odsazeni() {
  if (UZKY.matches) {
    const obdelnik = prvky.panel.getBoundingClientRect();
    const mapaObdelnik = document.querySelector("#mapa").getBoundingClientRect();
    return { x: 0, y: Math.max(0, mapaObdelnik.bottom - obdelnik.top) };
  }
  // offsetLeft a offsetWidth posun (transform) nezapočítají: dají místo panelu, i když zrovna vyjíždí
  return { x: panelOtevreny ? prvky.panel.offsetLeft + prvky.panel.offsetWidth : 0, y: 0 };
}

// --- Záložky Mapa, Přehled, Analýza ---------------------------------------------------------

const IKONY_ZALOZEK = { mapa: ["mapa", "mapa_plna"], prehled: ["prehled", "prehled_plny"], analyza: ["analyza", "analyza"] };

// Ikony a stav odkazů: vybraná záložka má plnou ikonu (vzor M3) a aria-current="page"
function popisZalozek() {
  for (const odkaz of prvky.zalozky.querySelectorAll("a[data-zalozka]")) {
    const vybrana = odkaz.dataset.zalozka === stav.zalozka;
    odkaz.querySelector("svg")?.remove();
    odkaz.insertAdjacentHTML("afterbegin", ikona(IKONY_ZALOZEK[odkaz.dataset.zalozka][vybrana ? 1 : 0]));
    if (vybrana) odkaz.setAttribute("aria-current", "page");
    else odkaz.removeAttribute("aria-current");
  }
}

// Klik na záložku vrátí tam, kde člověk v záložce skončil (otevřená stanice, analyzovaná stanice)
prvky.zalozky.addEventListener("click", (u) => {
  const odkaz = u.target.closest("a[data-zalozka]");
  if (!odkaz || u.ctrlKey || u.metaKey || u.shiftKey || u.button !== 0) return;   // nová karta: obyčejný odkaz
  u.preventDefault();
  const zalozka = odkaz.dataset.zalozka;
  if (zalozka === stav.zalozka) {                // znovu na tutéž záložku: na začátek stránky
    prvky.stranky[zalozka]?.scrollTo({ top: 0, behavior: "smooth" });
    return;
  }
  const cil = { mapa: stav.mapaAdresa, prehled: "#/prehled", analyza: stav.analyzaAdresa ?? "#/analyza" }[zalozka];
  if (location.hash === cil) podleAdresy();
  else location.hash = cil;
});

// Ukáže stránku záložky. Mapa pod Přehledem a Analýzou zůstává, jen nejde ovládat.
function zobrazZalozku(zalozka) {
  if (zalozka !== stav.zalozka) {
    zavriHledani();
    naseptavac.zavri();
    // text v poli mohl vzniknout v jiné záložce; seznam se vykreslí znovu, jen když se liší
    if (zalozka === "mapa" && proHledani(prvky.hledani.value.trim()) !== seznam.dotaz) seznam.hledej(prvky.hledani.value);
  }
  stav.zalozka = zalozka;
  for (const [jmeno, stranka] of Object.entries(prvky.stranky)) stranka.hidden = jmeno !== zalozka;
  prvky.aplikace.dataset.zalozka = zalozka;
  popisZalozek();
  nastavOvladatelnost();
  aktualizujNavigaci();
}

// Mapa a panel nejdou ovládat (ani Tabem), když jsou pod jinou záložkou nebo je panel schovaný
function nastavOvladatelnost() {
  const naMape = stav.zalozka === "mapa";
  prvky.mapa.inert = !naMape;
  prvky.prepinac.inert = !naMape;
  prvky.panel.inert = !naMape || (!panelOtevreny && !UZKY.matches);
}

// Telefon: plovoucí lišta se schová, když je spodní list vytažený nahoru (čte se detail),
// a když je otevřené hledání, které ji dole nahradí
function aktualizujNavigaci() {
  prvky.aplikace.classList.toggle("nav-skryta", UZKY.matches && stav.zalozka === "mapa" && poloha === "vysoko");
  prvky.aplikace.classList.toggle("hledani-otevrene", stav.hledaniOtevrene);
}

// --- Mapa, seznam, detail ------------------------------------------------------------

const mapa = new Mapa(document.querySelector("#mapa"), { priVyberu: (id) => otevriStanici(id), odsazeni });
mapa.nactiPovodi();

const seznam = new Seznam(prvky.seznam.querySelector(".pohled-obsah"), {
  priVyberu: (id) => otevriStanici(id),
  priZmeneFiltru: (viditelne) => mapa.filtruj(viditelne),
});

const detail = new Detail(prvky.detail.querySelector(".pohled-obsah"), {
  priZavreni: zavriStanici,
  popisZpet: () => {
    const navrat = history.state?.navrat ?? "";
    if (navrat.startsWith("#/prehled")) return t("Zpět na přehled", "Back to the overview");
    if (navrat.startsWith("#/analyza")) return t("Zpět na analýzu", "Back to the analysis");
    return t("Zpět na seznam", "Back to the list");
  },
  priZmene: (nastaveni) => zapisAdresu(stav.vybrana, nastaveni),
  priChybe: zprava,
  priRozsireni: () => {
    const siroky = prvky.panel.classList.toggle("siroky");
    return siroky;
  },
  priAnalyze: (id) => { location.hash = adresaAnalyzy(id, {}); },
});

const prehled = new Prehled(prvky.stranky.prehled.querySelector(".stranka-obsah"), {
  priVyberu: (id) => otevriStanici(id),
});

const analyza = new Analyza(prvky.stranky.analyza.querySelector(".stranka-obsah"), {
  priZmene: (id, nastaveni, { nova }) => {
    const adresa = adresaAnalyzy(id, nastaveni);
    if (nova) {
      location.hash = adresa;
      return;
    }
    history.replaceState(history.state, "", adresa);   // změna veličiny nebo grafu nemá plnit historii prohlížeče
    stav.analyzaAdresa = stav.zobrazenaAnalyza = adresa;
  },
  priVyberuNaMape: (id) => otevriStanici(id),
  priHledani: () => (UZKY.matches ? otevriHledani() : prvky.hledani.focus()),
});

// Návrhy při hledání v Přehledu (otevře stanici na Mapě) a v Analýze (vybere stanici)
const naseptavac = new Naseptavac(prvky.hledani, prvky.naseptavac, {
  priVyberu: (id) => {
    zavriHledani();
    prvky.hledani.value = "";
    prvky.smazat.classList.add("skryte");
    if (stav.zalozka === "analyza") location.hash = adresaAnalyzy(id, { ...analyza.nastaveni, velicina: null });
    else otevriStanici(id);
  },
});

const dbcStanice = (id) => stav.prvky.find((p) => p.id === id)?.properties.dbc ?? id;
const idStanice = (oznaceni) => stav.prvky.find((p) => p.id === oznaceni || p.properties.dbc === oznaceni)?.id ?? oznaceni;

// Stanice otevřená z Přehledu nebo Analýzy si v historii prohlížeče (history.state) pamatuje,
// odkud je: šipka zpět v detailu pak vrátí tam, ne na seznam (zavriStanici). Na telefonu by
// seznam na Mapě po kliknutí v Přehledu nedával smysl.
function otevriStanici(id) {
  const odkud = stav.zalozka === "mapa" ? null : location.hash;
  if (odkud && UZKY.matches) nastavPolohu("vysoko");   // i když je tatáž stanice na Mapě otevřená ve stažené poloze
  location.hash = `#/stanice/${dbcStanice(id)}`;
  if (odkud) history.replaceState({ navrat: odkud }, "", location.href);   // nový záznam už je ten se stanicí
}

function zavriStanici() {
  if (history.state?.navrat) {
    stav.mapaAdresa = "#/";                   // záložka Mapa pak ukáže seznam, detail je zavřený
    history.back();                           // předchozí záznam historie je ta záložka
  } else {
    location.hash = "#/";
  }
}

function adresaAnalyzy(id, nastaveni) {
  const parametry = new URLSearchParams();
  for (const [klic, hodnota] of Object.entries(nastaveni)) {
    if (!(klic in VYCHOZI_ANALYZY) || hodnota === VYCHOZI_ANALYZY[klic] || hodnota === null || hodnota === undefined
        || hodnota === false) continue;
    parametry.set(klic, klic === "srovnani" ? dbcStanice(hodnota) : hodnota === true ? "1" : hodnota);
  }
  const dotaz = parametry.toString();
  return `#/analyza/${encodeURIComponent(dbcStanice(id))}${dotaz ? `?${dotaz}` : ""}`;
}

// --- Adresa ---------------------------------------------------------------------------

function prectiAdresu() {
  const [cesta, dotaz = ""] = location.hash.replace(/^#/, "").split("?");
  const casti = cesta.split("/").filter(Boolean);
  const parametry = new URLSearchParams(dotaz);
  if (casti[0] === "prehled") return { zalozka: "prehled", stanice: null, nastaveni: {} };
  if (casti[0] === "analyza") return { zalozka: "analyza", stanice: casti[1] ? decodeURIComponent(casti[1]) : null,
                                       nastaveni: nastaveniAnalyzy(parametry) };
  const nastaveni = {};
  if (parametry.has("velicina")) nastaveni.velicina = parametry.get("velicina");
  if (OBDOBI[parametry.get("obdobi")] || parametry.get("obdobi") === "vlastni") nastaveni.obdobi = parametry.get("obdobi");
  for (const klic of ["od", "do"]) if (/^\d{4}-\d{2}-\d{2}$/.test(parametry.get(klic) ?? "")) nastaveni[klic] = parametry.get(klic);
  for (const klic of ["predpoved", "limity", "osa", "starsi", "normal"]) {
    if (parametry.has(klic)) nastaveni[klic] = parametry.get(klic) === "1";
  }
  return { zalozka: "mapa", stanice: casti[0] === "stanice" ? decodeURIComponent(casti[1] ?? "") : null, nastaveni };
}

// #/analyza/294000?velicina=H&vyvoj=maximum&srovnani=257000&obdobi=2025&km2=1
function nastaveniAnalyzy(parametry) {
  const n = {};
  if (["H", "Q", "T"].includes(parametry.get("velicina"))) n.velicina = parametry.get("velicina");
  if (["prumer", "maximum", "minimum"].includes(parametry.get("vyvoj"))) n.vyvoj = parametry.get("vyvoj");
  if (parametry.get("srovnani")) n.srovnani = parametry.get("srovnani");
  if (/^(12m|\d{4})$/.test(parametry.get("obdobi") ?? "")) n.obdobi = parametry.get("obdobi");
  if (parametry.get("km2") === "1") n.km2 = true;
  return n;
}

function zapisAdresu(id, nastaveni) {
  const v = stav.prvky.find((p) => p.id === id)?.properties;
  const parametry = new URLSearchParams();
  for (const [klic, hodnota] of Object.entries(nastaveni)) {
    if (hodnota === VYCHOZI[klic] || hodnota === null || hodnota === undefined) continue;
    parametry.set(klic, typeof hodnota === "boolean" ? (hodnota ? "1" : "0") : hodnota);
  }
  const dotaz = parametry.toString();
  // replaceState: změna období nemá plnit historii prohlížeče (Zpět má vrátit stanici, ne každý klik);
  // history.state nese, odkud se stanice otevřela (otevriStanici)
  history.replaceState(history.state, "", `#/stanice/${v?.dbc ?? id}${dotaz ? `?${dotaz}` : ""}`);
  stav.mapaAdresa = stav.zobrazenaMapa = location.hash;
}

async function podleAdresy() {
  const { zalozka, stanice: oznaceni, nastaveni } = prectiAdresu();
  zobrazZalozku(zalozka);
  if (zalozka === "prehled") {
    nastavTitulek(t("Přehled", "Overview"));
    if (stav.info) await prehled.zobraz(stav.info, stav.prvky);
    return;
  }
  if (zalozka === "analyza") {
    stav.analyzaAdresa = location.hash;
    const id = oznaceni ? idStanice(oznaceni) : analyza.vychoziStanice();
    nastavTitulek(`${t("Analýza", "Analysis")}: ${stav.prvky.find((p) => p.id === id)?.properties.nazev ?? id ?? ""}`);
    if (location.hash === stav.zobrazenaAnalyza) return;      // návrat na záložku: zůstala, jak byla
    stav.zobrazenaAnalyza = location.hash;
    if (nastaveni.srovnani) nastaveni.srovnani = idStanice(nastaveni.srovnani);
    if (id) await analyza.otevri(id, nastaveni);
    return;
  }
  stav.mapaAdresa = location.hash || "#/";
  if (stav.mapaAdresa === stav.zobrazenaMapa) {               // návrat ze záložky: nic nového nenačítat
    nastavTitulek(stav.vybrana ? stav.prvky.find((p) => p.id === stav.vybrana)?.properties.nazev ?? stav.vybrana : null);
    detail.aktualizujZpet();                  // tatáž stanice mohla přijít z jiné záložky
    return;
  }
  stav.zobrazenaMapa = stav.mapaAdresa;
  if (!oznaceni) {
    zobrazSeznam();
    return;
  }
  const prvek = stav.prvky.find((p) => p.id === oznaceni || p.properties.dbc === oznaceni);
  const id = prvek?.id ?? oznaceni;
  stav.vybrana = id;
  zavriHledani();                             // telefon: stanice vybraná z výsledků hledání
  prvky.seznam.classList.add("skryte");
  prvky.detail.classList.remove("skryte");
  prvky.detail.scrollTop = 0;
  seznam.vyber(id);
  mapa.zvyrazni(id);
  if (UZKY.matches) {
    nastavPolohu("vysoko");
  } else {
    if (!panelOtevreny) nastavPanel(true);  // detail je v panelu (stanice vybraná na mapě)
    mapa.priblizNa(id);
  }
  nastavTitulek(prvek?.properties.nazev ?? oznaceni);
  await detail.otevri(id, nastaveni);
}

function zobrazSeznam() {
  stav.vybrana = null;
  detail.zavri();
  prvky.panel.classList.remove("siroky");
  prvky.detail.classList.add("skryte");
  prvky.seznam.classList.remove("skryte");
  seznam.vyber(null);
  mapa.zvyrazni(null);
  if (UZKY.matches && poloha === "vysoko") nastavPolohu("pulka");
  nastavTitulek(null);
}

function nastavTitulek(stanice) {
  const nazev = t("Hydrologická data povodí Odry", "Odra Basin Hydrological Data");
  document.title = stanice ? `${stanice} – ${nazev}` : nazev;
}

window.addEventListener("hashchange", podleAdresy);

// --- Hledání ---------------------------------------------------------------------------

// Na Mapě hledání filtruje seznam v panelu, v Přehledu a Analýze nabízí stanice (naseptavac.js).
prvky.hledani.addEventListener("input", () => {
  prvky.smazat.classList.toggle("skryte", !prvky.hledani.value);
  if (stav.zalozka !== "mapa") {
    naseptavac.zobraz(prvky.hledani.value);
    return;
  }
  seznam.hledej(prvky.hledani.value);
  if (stav.vybrana) location.hash = "#/";
  if (UZKY.matches && poloha !== "vysoko" && stav.hledaniOtevrene) nastavPolohu("vysoko");
  if (UZKY.matches && poloha === "nizko") nastavPolohu("pulka");
  if (!panelOtevreny) nastavPanel(true);    // výsledky hledání jsou v panelu
});
prvky.hledani.addEventListener("keydown", (u) => {
  if (naseptavac.klavesa(u)) return;
  if (u.key === "Enter" && stav.zalozka === "mapa") {
    const prvni = seznam.viditelne()[0];
    if (prvni) otevriStanici(prvni.id);
  } else if (u.key === "Escape") {
    if (stav.hledaniOtevrene) {
      zavriHledani();
      return;
    }
    prvky.hledani.value = "";
    prvky.hledani.dispatchEvent(new Event("input"));
  }
});
prvky.hledani.addEventListener("focus", () => {
  if (stav.zalozka !== "mapa" && prvky.hledani.value) naseptavac.zobraz(prvky.hledani.value);
});
prvky.hledani.addEventListener("blur", () => naseptavac.zavri());

// Telefon: kulaté tlačítko vedle záložek otevře pole hledání dole, nad klávesnicí. Na Mapě se
// list vytáhne nahoru, aby byly výsledky vidět nad polem. Zavřením se hledání smaže.
function otevriHledani() {
  stav.hledaniOtevrene = true;
  seznam.seradPodleShody(true);
  aktualizujNavigaci();
  if (stav.zalozka === "mapa") nastavPolohu("vysoko");
  prvky.hledani.focus();                      // hned v obsluze klepnutí, jinak telefon neukáže klávesnici
  if (stav.zalozka !== "mapa" && prvky.hledani.value) naseptavac.zobraz(prvky.hledani.value);
}

function zavriHledani() {
  if (!stav.hledaniOtevrene) return;
  stav.hledaniOtevrene = false;
  seznam.seradPodleShody(false);
  prvky.hledani.value = "";
  prvky.smazat.classList.add("skryte");
  seznam.hledej("");
  naseptavac.zavri();
  prvky.hledani.blur();
  if (stav.zalozka === "mapa" && !stav.vybrana && poloha === "vysoko") nastavPolohu("pulka");
  aktualizujNavigaci();
}

prvky.hledatKruh.addEventListener("click", otevriHledani);
prvky.zavritHledani.addEventListener("click", (u) => {
  u.preventDefault();                         // tlačítko je uvnitř <label>: klik nemá skočit do pole
  zavriHledani();
});

// Výška klávesnice na telefonu: o kolik je vidět méně, než je okno (visualViewport). Pole hledání
// se o ni zvedne (aplikace.css, --klavesnice); funguje v prohlížečích, které při klávesnici
// zmenší celé okno, i v těch, které jen překryjí jeho spodek.
if (window.visualViewport) {
  const klavesnice = () => {
    const v = window.visualViewport;
    const vyska = Math.max(0, Math.round(window.innerHeight - v.height - v.offsetTop));
    document.documentElement.style.setProperty("--klavesnice", `${vyska}px`);
  };
  window.visualViewport.addEventListener("resize", klavesnice);
  window.visualViewport.addEventListener("scroll", klavesnice);
}
prvky.smazat.addEventListener("click", () => {
  prvky.hledani.value = "";
  prvky.hledani.dispatchEvent(new Event("input"));
  prvky.hledani.focus();
});
document.addEventListener("keydown", (u) => {
  if (u.key === "/" && document.activeElement?.tagName !== "INPUT") {
    u.preventDefault();
    prvky.hledani.focus();
  }
});

// --- O platformě -------------------------------------------------------------------------

const dialog = document.querySelector("#o-platforme");
document.querySelector("#otevri-info").addEventListener("click", () => dialog.showModal());
dialog.querySelector("[data-akce=zavrit]").addEventListener("click", () => dialog.close());
dialog.addEventListener("click", (u) => { if (u.target === dialog) dialog.close(); });   // klik vedle dialogu

// --- Načtení a obnova dat -------------------------------------------------------------------

async function nactiData() {
  const [info, stanice] = await Promise.all([api.info(), api.stanice()]);
  stav.info = info;
  stav.prvky = stanice.features;
  stav.posledniObnova = Date.now();
  prevezmiNazvy(info);
  seznam.aktualizuj(stanice.features, info);
  seznam.nastavCerstvost(info);
  mapa.zobrazStanice(stanice.features);
  naseptavac.nastavStanice(stanice.features);
  analyza.nastavStanice(stanice.features, info);
}

async function obnovData() {
  if (document.hidden) return;               // skrytá karta prohlížeče nemusí nic stahovat
  prvky.prubeh.classList.add("aktivni");
  try {
    await nactiData();
    if (stav.vybrana) {
      seznam.vyber(stav.vybrana);
      mapa.zvyrazni(stav.vybrana);
    }
    if (stav.zalozka === "prehled") await prehled.zobraz(stav.info, stav.prvky, { znovu: true });
    else if (stav.zalozka === "analyza") await analyza.obnov();
    await detail.obnov();
  } catch {
    zprava(t("Data se nepodařilo obnovit. Zkusím to znovu za pět minut.",
             "The data could not be refreshed. I will try again in five minutes."));
  } finally {
    prvky.prubeh.classList.remove("aktivni");
  }
}

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && Date.now() - stav.posledniObnova > OBNOVA_DAT) obnovData();
});

function chybaPriStartu(chyba) {
  stav.chybaStartu = chyba;                  // po změně jazyka se karta vypíše znovu
  const obal = document.querySelector(".chyba-cela");
  const souborem = location.protocol === "file:";
  obal.innerHTML = `
    <div class="karta zvyraznena">
      <div class="karta-hlava">${ikona("chyba")}<h3>${t("Data teď nejde načíst", "The data cannot be loaded right now")}</h3></div>
      <p>${souborem ? t("Stránka je otevřená jako soubor z disku. Spusť API a otevři ji přes něj:",
                        "The page is open as a file from the disk. Start the API and open the page through it:")
                    : f.bezpecne(chyba.message)}</p>
      <p>${t("Ve složce projektu (s aktivním", "In the project folder (with")} <code>.venv</code>${t("):", " activated):")}
         <code>python -m backend.api</code>, ${t("pak v prohlížeči", "then in the browser")} <code>http://127.0.0.1:8000</code>.</p>
      <div class="dialog-akce"><button type="button" class="btn btn-filled btn-sm ripple focus-ring-outer">${t("Zkusit znovu", "Try again")}</button></div>
    </div>`;
  obal.classList.remove("skryte");
  obal.querySelector("button").addEventListener("click", () => { obal.classList.add("skryte"); stav.chybaStartu = null; start(); });
}

async function start() {
  prvky.prubeh.classList.add("aktivni");
  try {
    await nactiData();
  } catch (chyba) {
    chybaPriStartu(chyba);
    return;
  } finally {
    prvky.prubeh.classList.remove("aktivni");
  }
  const adresa = prectiAdresu();
  if (adresa.zalozka !== "mapa" || !adresa.stanice) mapa.zobrazVse();
  await podleAdresy();
}

document.querySelector(".znak").addEventListener("click", () => { if (!panelOtevreny) nastavPanel(true); });

// Po změně jazyka: lišta, panel, seznam, mapa a otevřený detail (grafy se založí znovu)
priZmeneJazyka(() => {
  popisJazyka();
  popisMotivu();
  nastavPanel(panelOtevreny, { ulozit: false, animovat: false });
  seznam.preloz();
  mapa.preloz();
  popisZalozek();
  if (stav.zalozka === "prehled") nastavTitulek(t("Přehled", "Overview"));
  else if (stav.zalozka === "analyza") nastavTitulek(`${t("Analýza", "Analysis")}: ${stav.prvky.find((p) => p.id === analyza.id)?.properties.nazev ?? ""}`);
  else nastavTitulek(stav.vybrana ? stav.prvky.find((p) => p.id === stav.vybrana)?.properties.nazev ?? stav.vybrana : null);
  if (stav.chybaStartu) chybaPriStartu(stav.chybaStartu);
  detail.preloz();
  prehled.preloz();
  analyza.preloz();
});

popisJazyka();
popisZalozek();
prvky.hledatKruh.innerHTML = ikona("hledat");
prvky.zavritHledani.innerHTML = ikona("zpet");
nastavMotiv(nactiMotiv(), false);
nastavPolohu(poloha);
nastavPanel(nactiPanel(), { ulozit: false, animovat: false });
UZKY.addEventListener("change", () => {
  mapa.prepocitejVelikost();
  if (!UZKY.matches) zavriHledani();
  nastavPolohu(poloha);
  nastavOvladatelnost();
});
start();
setInterval(obnovData, OBNOVA_DAT);
