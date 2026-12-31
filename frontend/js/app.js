// Vstupní bod frontendu: načítání dat, hash routing (#/, #/prehled, #/analyza, #/stanice/...),
// propojení komponent, přepínání jazyka/motivu a periodická obnova dat.

import { Analyza, DNY_POVODI, VYCHOZI_ANALYZY } from "./analyza.js";
import { api } from "./api.js";
import { Detail, OBDOBI, VYCHOZI } from "./detail.js";
import { prekresliVse } from "./graf.js";
import { ikona } from "./ikony.js";
import { jazyk, nastavJazyk, priZmeneJazyka, t, vychoziJazyk } from "./jazyk.js";
import { Mapa } from "./mapa.js";
import { Naseptavac } from "./naseptavac.js";
import { pripojSirkuPanelu, pripojStazeniPanelu } from "./panel.js";
import { zapniVysvetlivky } from "./pojmy.js";
import { Prehled } from "./prehled.js";
import { Seznam, proHledani } from "./seznam.js";
import { MERITKA, OBDOBI_SROVNANI } from "./srovnani.js";
import { prevezmiNazvy } from "./stavy.js";

nastavJazyk(vychoziJazyk());

const OBNOVA_DAT = 5 * 60e3;   // 5 min
const UZKY = window.matchMedia("(max-width: 839px)");

const prvky = {
  panel: document.querySelector(".panel"),
  clona: document.querySelector("#panel-clona"),
  listaMobil: document.querySelector("#panel-lista-mobil"),
  zavritPanel: document.querySelector("#zavrit-panel"),
  oddelovac: document.querySelector("#sirka-panelu"),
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
  stranky: { prehled: document.querySelector("#stranka-prehled"), analyza: document.querySelector("#stranka-analyza") },
};

const stav = {
  info: null, prvky: [], posledniObnova: 0, vybrana: null, chybaStartu: null,
  zalozka: "mapa",
  mapaAdresa: "#/",
  prehledAdresa: "#/prehled",
  analyzaAdresa: null,
  zobrazenaMapa: null,
  zobrazenaAnalyza: null,
  naStanici: false,   // analýzu otevřít rovnou u stanice
  hledaniOtevrene: false,
};

// Snackbar

let casovacZpravy = null;
function zprava(text) {
  prvky.snackbar.querySelector("p").textContent = text;
  prvky.snackbar.classList.add("zobrazeny");
  clearTimeout(casovacZpravy);
  casovacZpravy = setTimeout(() => prvky.snackbar.classList.remove("zobrazeny"), 6000);
}
prvky.snackbar.querySelector("button").addEventListener("click", () => prvky.snackbar.classList.remove("zobrazeny"));

// Světlý / tmavý režim

const MOTIVY = [
  { kod: null, ikona: "automaticky", cs: "Režim podle systému", en: "Theme follows the system" },
  { kod: "svetly", ikona: "svetly", cs: "Světlý režim", en: "Light theme" },
  { kod: "tmavy", ikona: "tmavy", cs: "Tmavý režim", en: "Dark theme" },
];

function nactiMotiv() {
  try { return localStorage.getItem("motiv"); } catch { return null; }
}

function nastavMotiv(kod, ulozit = true) {
  if (kod) document.documentElement.dataset.motiv = kod;
  else delete document.documentElement.dataset.motiv;
  if (ulozit) {
    try { kod ? localStorage.setItem("motiv", kod) : localStorage.removeItem("motiv"); } catch { /* ignorovat */ }
  }
  popisMotivu();
  prebarviVse();
}

// plátna grafů a obrysy povodí se při změně motivu samy nepřekreslí
function prebarviVse() {
  prekresliVse();
  mapa.prebarvi();
  analyza.prebarvi();
}

function popisMotivu() {
  const motiv = MOTIVY.find((m) => m.kod === (document.documentElement.dataset.motiv ?? null)) ?? MOTIVY[0];
  const popis = t(motiv.cs, motiv.en);
  prvky.motiv.innerHTML = ikona(motiv.ikona, popis);
  prvky.motiv.title = `${popis} (${t("kliknutím změníte", "click to change")})`;
}

prvky.motiv.addEventListener("click", () => {
  const index = MOTIVY.findIndex((m) => m.kod === (document.documentElement.dataset.motiv ?? null));
  nastavMotiv(MOTIVY[(index + 1) % MOTIVY.length].kod);
});
window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
  if (!document.documentElement.dataset.motiv) prebarviVse();
});

// Přepínač jazyka

prvky.jazyk.addEventListener("click", (u) => {
  const tlacitko = u.target.closest("button[data-volba-jazyka]");
  if (!tlacitko || tlacitko.dataset.volbaJazyka === jazyk()) return;
  nastavJazyk(tlacitko.dataset.volbaJazyka, { ulozit: true });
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

// Boční panel se stanicemi

let panelOtevreny = true;

function nactiPanel() {
  try { return localStorage.getItem("panel") !== "schovany"; } catch { return true; }
}

function popisPanelu() {
  const zavrit = t("Skrýt panel se stanicemi", "Hide station panel");
  prvky.zavritPanel.innerHTML = ikona("zavrit", zavrit);
  prvky.zavritPanel.title = zavrit;
  const sirka = t("Šířka bočního panelu", "Side panel width");
  prvky.oddelovac.setAttribute("aria-label", sirka);
  prvky.oddelovac.title = t("Tažením změňte šířku panelu (dvojklik vrátí výchozí)",
    "Drag to resize the panel (double-click to reset)");
}

function nastavPanel(otevreny, { ulozit = true, animovat = true } = {}) {
  panelOtevreny = otevreny;
  if (otevreny && UZKY.matches) mapa.zavriPopisek();
  const plocha = prvky.panel.parentElement;
  plocha.classList.toggle("bez-animace", !animovat);
  plocha.classList.toggle("panel-schovany", !otevreny);
  nastavOvladatelnost();
  const zavrit = t("Skrýt panel se stanicemi", "Hide station panel");
  const zobrazit = t("Zobrazit panel se stanicemi", "Show station panel");
  if (UZKY.matches) {
    prvky.prepinac.innerHTML = `${ikona("seznam")}<span>${t("Stanice", "Stations")}</span>`;
    prvky.prepinac.title = zobrazit;
  } else {
    prvky.prepinac.innerHTML = ikona(otevreny ? "doleva" : "dalsi", otevreny ? zavrit : zobrazit);
    prvky.prepinac.title = otevreny ? zavrit : zobrazit;
  }
  prvky.prepinac.setAttribute("aria-expanded", String(otevreny));
  if (!animovat) {
    void plocha.offsetWidth;   // vynutit reflow, ať se změna projeví bez animace
    requestAnimationFrame(() => plocha.classList.remove("bez-animace"));
  }
  if (ulozit && !UZKY.matches) {
    try { otevreny ? localStorage.removeItem("panel") : localStorage.setItem("panel", "schovany"); } catch { /* ignorovat */ }
  }
}

prvky.prepinac.addEventListener("click", () => nastavPanel(!panelOtevreny));
prvky.zavritPanel.addEventListener("click", () => nastavPanel(false));
prvky.clona.addEventListener("click", () => { if (UZKY.matches && panelOtevreny) nastavPanel(false); });

const sirkaPanelu = pripojSirkuPanelu(prvky.panel.parentElement, prvky.panel, prvky.oddelovac, {
  jeUzky: () => UZKY.matches,
});
pripojStazeniPanelu(prvky.listaMobil, prvky.panel, prvky.clona, {
  priZavreni: () => nastavPanel(false),
  jeUzky: () => UZKY.matches,
});

function odsazeni() {
  if (UZKY.matches) return { x: 0, y: 0 };
  return { x: panelOtevreny ? prvky.panel.offsetLeft + prvky.panel.offsetWidth : 0, y: 0 };
}

// Záložky a navigace

const IKONY_ZALOZEK = { mapa: ["mapa", "mapa_plna"], prehled: ["prehled", "prehled_plny"], analyza: ["analyza", "analyza"] };

function popisZalozek() {
  for (const odkaz of prvky.zalozky.querySelectorAll("a[data-zalozka]")) {
    const vybrana = odkaz.dataset.zalozka === stav.zalozka;
    odkaz.querySelector("svg")?.remove();
    odkaz.insertAdjacentHTML("afterbegin", ikona(IKONY_ZALOZEK[odkaz.dataset.zalozka][vybrana ? 1 : 0]));
    if (vybrana) odkaz.setAttribute("aria-current", "page");
    else odkaz.removeAttribute("aria-current");
  }
}

prvky.zalozky.addEventListener("click", (u) => {
  const odkaz = u.target.closest("a[data-zalozka]");
  if (!odkaz || u.ctrlKey || u.metaKey || u.shiftKey || u.button !== 0) return;
  u.preventDefault();
  const zalozka = odkaz.dataset.zalozka;
  if (zalozka === stav.zalozka) {
    prvky.stranky[zalozka]?.scrollTo({ top: 0, behavior: "smooth" });
    return;
  }
  const cil = { mapa: stav.mapaAdresa, prehled: stav.prehledAdresa, analyza: stav.analyzaAdresa ?? "#/analyza" }[zalozka];
  if (location.hash === cil) podleAdresy();
  else location.hash = cil;
});

function zobrazZalozku(zalozka) {
  if (zalozka !== stav.zalozka) {
    zavriHledani({ zHistorie: true });
    naseptavac.zavri();
    if (zalozka === "mapa" && proHledani(prvky.hledani.value.trim()) !== seznam.dotaz) seznam.hledej(prvky.hledani.value);
  }
  stav.zalozka = zalozka;
  for (const [jmeno, stranka] of Object.entries(prvky.stranky)) stranka.hidden = jmeno !== zalozka;
  prvky.aplikace.dataset.zalozka = zalozka;
  popisZalozek();
  nastavOvladatelnost();
  aktualizujNavigaci();
}

// zakrytá mapa ani schovaný panel nesmí jít ovládat klávesnicí
function nastavOvladatelnost() {
  const naMape = stav.zalozka === "mapa";
  const siroky = prvky.panel.classList.contains("siroky");
  prvky.mapa.inert = !naMape || (UZKY.matches && (panelOtevreny || stav.hledaniOtevrene));
  prvky.prepinac.inert = !naMape || (UZKY.matches ? panelOtevreny : siroky);
  prvky.oddelovac.inert = !naMape || UZKY.matches || !panelOtevreny || siroky;
  prvky.panel.inert = !naMape || (!panelOtevreny && !stav.hledaniOtevrene);
}

function aktualizujNavigaci() {
  prvky.aplikace.classList.toggle("hledani-otevrene", stav.hledaniOtevrene);
}

// Instance komponent

const mapa = new Mapa(document.querySelector("#mapa"), {
  priVyberu: (id) => otevriStanici(id),
  priVyberuPovodi: (kod) => {
    seznam.vyberPovodi(kod);
    if (stav.vybrana) location.hash = "#/";
    if (!panelOtevreny && !UZKY.matches) nastavPanel(true);
  },
  odsazeni,
});
mapa.nactiPovodi();
mapa.nactiVodu();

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
    nastavOvladatelnost();
    return siroky;
  },
  priAnalyze: otevriAnalyzu,
});

const prehled = new Prehled(prvky.stranky.prehled.querySelector(".stranka-obsah"), {
  priVyberu: (id) => otevriStanici(id),
  priZmene: (uzemi) => {
    history.replaceState(history.state, "", uzemi === "vse" ? "#/prehled" : `#/prehled?uzemi=${uzemi}`);
    stav.prehledAdresa = location.hash;
  },
  priAnalyze: otevriAnalyzu,
});

const analyza = new Analyza(prvky.stranky.analyza.querySelector(".stranka-obsah"), {
  priZmene: (id, nastaveni, { nova }) => {
    const adresa = adresaAnalyzy(id, nastaveni);
    if (nova) {
      location.hash = adresa;
      return;
    }
    history.replaceState(history.state, "", adresa);
    stav.analyzaAdresa = stav.zobrazenaAnalyza = adresa;
  },
  priVyberuNaMape: (id) => otevriStanici(id),
  priHledani: () => (UZKY.matches ? otevriHledani() : prvky.hledani.focus()),
});

const naseptavac = new Naseptavac(prvky.hledani, prvky.naseptavac, {
  priVyberu: (id) => {
    const zHledani = stav.hledaniOtevrene || Boolean(history.state?.hledani);
    zavriHledani({ zHistorie: true });
    prvky.hledani.value = "";
    prvky.smazat.classList.add("skryte");
    if (stav.zalozka === "analyza") {
      const cil = adresaAnalyzy(id, { ...analyza.nastaveni, velicina: null });
      if (zHledani) {
        history.replaceState(null, "", cil);
        podleAdresy();
      } else {
        location.hash = cil;
      }
    } else {
      otevriStanici(id, { zHledani });
    }
  },
});

const dbcStanice = (id) => stav.prvky.find((p) => p.id === id)?.properties.dbc ?? id;
const idStanice = (oznaceni) => stav.prvky.find((p) => p.id === oznaceni || p.properties.dbc === oznaceni)?.id ?? oznaceni;

// při otevření z Přehledu/Analýzy ukládáme původní hash do history.state pro návrat
function otevriStanici(id, { zHledani = stav.hledaniOtevrene || Boolean(history.state?.hledani) } = {}) {
  const odkud = stav.zalozka === "mapa" ? null : location.hash;
  zavriHledani({ zHistorie: true });
  if (odkud && !panelOtevreny) nastavPanel(true);
  const cil = `#/stanice/${dbcStanice(id)}`;
  if (zHledani) {
    history.replaceState(odkud ? { navrat: odkud } : null, "", cil);
    podleAdresy();
  } else {
    location.hash = cil;
    if (odkud) history.replaceState({ navrat: odkud }, "", location.href);
  }
}

function zavriStanici() {
  if (history.state?.navrat) {
    zobrazSeznam();
    stav.mapaAdresa = stav.zobrazenaMapa = "#/";
    history.back();
  } else {
    location.hash = "#/";
  }
}

// tlačítko Analýza v detailu a v Přehledu
function otevriAnalyzu(id) {
  stav.naStanici = true;
  location.hash = adresaAnalyzy(id, {});
}

function adresaAnalyzy(id, nastaveni) {
  const parametry = new URLSearchParams();
  for (const [klic, hodnota] of Object.entries(nastaveni)) {
    if (!(klic in VYCHOZI_ANALYZY) || hodnota === VYCHOZI_ANALYZY[klic] || hodnota === null || hodnota === undefined
      || hodnota === false || hodnota.length === 0) continue;
    parametry.set(klic, klic === "srovnani" ? hodnota.map(dbcStanice).join(",") : hodnota === true ? "1" : hodnota);
  }
  const dotaz = parametry.toString().replaceAll("%2C", ",");
  return `#/analyza/${encodeURIComponent(dbcStanice(id))}${dotaz ? `?${dotaz}` : ""}`;
}

// Hash routing

function dekoduj(text) {
  try { return decodeURIComponent(text); } catch { return text; }
}

function jePlatneDatum(text) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(text ?? "")) return false;
  const [rok, mesic, den] = text.split("-").map(Number);
  if (rok < 1800 || rok > 2200 || mesic < 1 || mesic > 12 || den < 1 || den > 31) return false;
  const d = new Date(Date.UTC(rok, mesic - 1, den));
  return d.getUTCFullYear() === rok && d.getUTCMonth() === mesic - 1 && d.getUTCDate() === den;
}

function prectiAdresu() {
  const [cesta, dotaz = ""] = location.hash.replace(/^#/, "").split("?");
  const casti = cesta.split("/").filter(Boolean);
  const parametry = new URLSearchParams(dotaz);
  if (casti[0] === "prehled") {
    const uzemi = parametry.get("uzemi");
    return { zalozka: "prehled", stanice: null, nastaveni: { uzemi: ["chmu", "imgw"].includes(uzemi) ? uzemi : "vse" } };
  }
  if (casti[0] === "analyza") return {
    zalozka: "analyza", stanice: casti[1] ? dekoduj(casti[1]) : null,
    nastaveni: nastaveniAnalyzy(parametry)
  };
  const nastaveni = {};
  if (parametry.has("velicina")) nastaveni.velicina = parametry.get("velicina");
  if (OBDOBI[parametry.get("obdobi")] || parametry.get("obdobi") === "vlastni") nastaveni.obdobi = parametry.get("obdobi");
  for (const klic of ["od", "do"]) if (jePlatneDatum(parametry.get(klic))) nastaveni[klic] = parametry.get(klic);
  for (const klic of ["predpoved", "limity", "osa", "starsi", "normal"]) {
    if (parametry.has(klic)) nastaveni[klic] = parametry.get(klic) === "1";
  }
  return { zalozka: "mapa", stanice: casti[0] === "stanice" ? dekoduj(casti[1] ?? "") : null, nastaveni };
}

function nastaveniAnalyzy(parametry) {
  const n = {};
  if (["H", "Q", "T"].includes(parametry.get("velicina"))) n.velicina = parametry.get("velicina");
  if (["prumer", "maximum", "minimum"].includes(parametry.get("vyvoj"))) n.vyvoj = parametry.get("vyvoj");
  if (parametry.get("srovnani")) n.srovnani = parametry.get("srovnani").split(",").filter(Boolean);
  const obdobi = parametry.get("obdobi") ?? "";
  if (Object.hasOwn(OBDOBI_SROVNANI, obdobi) || (/^\d{4}$/.test(obdobi) && Number(obdobi) >= 1800 && Number(obdobi) <= 2200)) {
    n.obdobi = obdobi;
  }
  if (MERITKA.Q.includes(parametry.get("meritko")) || MERITKA.H.includes(parametry.get("meritko"))) n.meritko = parametry.get("meritko");
  else if (parametry.get("km2") === "1") n.meritko = "km2";   // odkazy ze starší verze
  if (parametry.get("log") === "1") n.log = true;
  if (["chmu", "imgw"].includes(parametry.get("uzemi"))) n.uzemi = parametry.get("uzemi");
  if (DNY_POVODI[parametry.get("dny")]) n.dny = parametry.get("dny");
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
  // replaceState, aby změna období/veličiny neplnila historii prohlížeče
  history.replaceState(history.state, "", `#/stanice/${v?.dbc ?? id}${dotaz ? `?${dotaz}` : ""}`);
  stav.mapaAdresa = stav.zobrazenaMapa = location.hash;
}

function titulekAnalyzy(id) {
  const nazev = stav.prvky.find((p) => p.id === id)?.properties.nazev ?? id;
  return nazev ? `${t("Analýza", "Analysis")}: ${nazev}` : t("Analýza", "Analysis");
}

async function podleAdresy() {
  const { zalozka, stanice: oznaceni, nastaveni } = prectiAdresu();
  const { naStanici } = stav;
  stav.naStanici = false;
  zobrazZalozku(zalozka);
  if (!stav.info) return;
  if (zalozka === "prehled") {
    nastavTitulek(t("Přehled", "Overview"));
    stav.prehledAdresa = location.hash;
    await prehled.zobraz(stav.info, stav.prvky, nastaveni);
    return;
  }
  if (zalozka === "analyza") {
    stav.analyzaAdresa = location.hash;
    const id = oznaceni ? idStanice(oznaceni) : analyza.vychoziStanice();
    nastavTitulek(titulekAnalyzy(id));
    if (location.hash === stav.zobrazenaAnalyza) {
      if (naStanici) analyza.ukazStanici();
      return;
    }
    if (nastaveni.srovnani) nastaveni.srovnani = nastaveni.srovnani.map(idStanice);
    if (id) {
      stav.zobrazenaAnalyza = location.hash;
      await analyza.otevri(id, nastaveni, { naStanici });
    }
    return;
  }
  stav.mapaAdresa = location.hash || "#/";
  if (stav.mapaAdresa === stav.zobrazenaMapa) {
    nastavTitulek(stav.vybrana ? stav.prvky.find((p) => p.id === stav.vybrana)?.properties.nazev ?? stav.vybrana : null);
    detail.aktualizujZpet();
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
  zavriHledani({ zHistorie: true });
  prvky.seznam.classList.add("skryte");
  prvky.detail.classList.remove("skryte");
  prvky.detail.scrollTop = 0;
  seznam.vyber(id);
  mapa.zvyrazni(id);
  if (!panelOtevreny) nastavPanel(true);
  if (UZKY.matches) mapa.ukazStanici(id);
  else mapa.priblizNa(id);
  nastavTitulek(prvek?.properties.nazev ?? oznaceni);
  await detail.otevri(id, nastaveni);
}

function zobrazSeznam() {
  stav.vybrana = null;
  detail.zavri();
  prvky.panel.classList.remove("siroky");
  nastavOvladatelnost();
  prvky.detail.classList.add("skryte");
  prvky.seznam.classList.remove("skryte");
  seznam.vyber(null);
  mapa.zvyrazni(null);
  nastavTitulek(null);
}

function nastavTitulek(stanice) {
  const nazev = t("Hydrologická data povodí Odry", "Odra Basin Hydrological Data");
  document.title = stanice ? `${stanice} · ${nazev}` : nazev;
}

window.addEventListener("hashchange", podleAdresy);
window.addEventListener("popstate", () => {
  if (stav.hledaniOtevrene && !history.state?.hledani) {
    zavriHledani({ zHistorie: true });
  } else if (!stav.hledaniOtevrene && history.state?.hledani) {
    if (UZKY.matches) otevriHledani({ zHistorie: true });
    else {
      const { hledani: _, ...zbytek } = history.state;
      history.replaceState(Object.keys(zbytek).length ? zbytek : null, "", location.href);
    }
  }
});

// Vyhledávání

prvky.hledani.addEventListener("input", () => {
  prvky.smazat.classList.toggle("skryte", !prvky.hledani.value);
  if (stav.zalozka !== "mapa") {
    naseptavac.zobraz(prvky.hledani.value);
    return;
  }
  seznam.hledej(prvky.hledani.value);
  if (stav.vybrana && !stav.hledaniOtevrene) location.hash = "#/";
  if (!panelOtevreny && !UZKY.matches) nastavPanel(true);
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

function otevriHledani({ zHistorie = false } = {}) {
  if (!stav.hledaniOtevrene) {
    stav.hledaniOtevrene = true;
    if (!zHistorie) {
      const { hledani: _, ...zaklad } = history.state ?? {};
      history.pushState({ ...zaklad, hledani: true }, "", location.href);
    }
  }
  seznam.seradPodleShody(true);
  aktualizujNavigaci();
  nastavOvladatelnost();
  prvky.hledani.focus();   // musí být synchronně v click handleru kvůli mobilní klávesnici
  if (stav.zalozka !== "mapa" && prvky.hledani.value) naseptavac.zobraz(prvky.hledani.value);
}

function zavriHledani({ zHistorie = false } = {}) {
  if (!stav.hledaniOtevrene) return;
  stav.hledaniOtevrene = false;
  seznam.seradPodleShody(false);
  prvky.hledani.value = "";
  prvky.smazat.classList.add("skryte");
  seznam.hledej("");
  naseptavac.zavri();
  prvky.hledani.blur();
  aktualizujNavigaci();
  nastavOvladatelnost();
  if (!zHistorie && history.state?.hledani) history.back();
}

prvky.hledatKruh.addEventListener("click", () => otevriHledani());
prvky.zavritHledani.addEventListener("click", () => zavriHledani());
document.querySelector(".hledani").addEventListener("click", (u) => {
  if (!u.target.closest("button, input")) prvky.hledani.focus();
});

// sledování výšky virtuální klávesnice na mobilu pro posun vyhledávacího pole (při přiblížení stránky 0)
if (window.visualViewport) {
  const klavesnice = () => {
    const v = window.visualViewport;
    const vyska = v.scale > 1.01 ? 0 : Math.max(0, Math.round(window.innerHeight - v.height - v.offsetTop));
    document.documentElement.style.setProperty("--klavesnice", `${vyska}px`);
  };
  window.visualViewport.addEventListener("resize", klavesnice);
  window.visualViewport.addEventListener("scroll", klavesnice);
}
// zakázat přibližování stránky dvěma prsty mimo mapy (iOS Safari ignoruje user-scalable=no)
const mimoMapu = (u) => !u.target?.closest?.(".leaflet-container");
document.addEventListener("gesturestart", (u) => { if (mimoMapu(u)) u.preventDefault(); }, { passive: false });
document.addEventListener("gesturechange", (u) => { if (mimoMapu(u)) u.preventDefault(); }, { passive: false });
document.addEventListener("touchmove", (u) => { if (u.touches.length > 1 && mimoMapu(u)) u.preventDefault(); }, { passive: false });

prvky.smazat.addEventListener("click", () => {
  prvky.hledani.value = "";
  prvky.hledani.dispatchEvent(new Event("input"));
  prvky.hledani.focus();
});
document.addEventListener("keydown", (u) => {
  const aktivni = document.activeElement;
  const veVstupu = aktivni?.matches?.("input, textarea, select") || aktivni?.isContentEditable;
  if (u.key === "/" && !veVstupu && !dialog.open) {
    u.preventDefault();
    if (UZKY.matches) otevriHledani();
    else prvky.hledani.focus();
  } else if (u.key === "Escape" && UZKY.matches && panelOtevreny && !stav.hledaniOtevrene
    && stav.zalozka === "mapa" && !dialog.open) {
    nastavPanel(false);
  }
});

// Dialog O platformě

const dialog = document.querySelector("#o-platforme");
document.querySelector("#otevri-info").addEventListener("click", () => dialog.showModal());
dialog.querySelector("[data-akce=zavrit]").addEventListener("click", () => dialog.close());
dialog.addEventListener("click", (u) => { if (u.target === dialog) dialog.close(); });

// Načítání a periodická obnova dat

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

let nacitaSe = false;

async function obnovData() {
  if (document.hidden || nacitaSe) return;
  if (stav.chybaStartu || !stav.info) {
    document.querySelector(".chyba-cela").classList.add("skryte");
    stav.chybaStartu = null;
    await start();
    return;
  }
  nacitaSe = true;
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
    zprava(t("Obnovení dat se nezdařilo. Další pokus proběhne za 5 minut.",
      "Failed to refresh data. The next attempt will occur in 5 minutes."));
  } finally {
    nacitaSe = false;
    prvky.prubeh.classList.remove("aktivni");
  }
}

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && Date.now() - stav.posledniObnova > OBNOVA_DAT) obnovData();
});

function chybaPriStartu(chyba) {
  stav.chybaStartu = chyba;
  const obal = document.querySelector(".chyba-cela");
  obal.innerHTML = `
    <div class="karta zvyraznena">
      <div class="karta-hlava">${ikona("chyba")}<h3>${t("Data jsou momentálně nedostupná", "Data currently unavailable")}</h3></div>
      <p>${t("Hydrologická data nejsou v tuto chvíli dostupná nebo se nepodařilo navázat spojení se serverem. Zkuste prosím požadavek zopakovat později.",
    "Hydrological data are currently unavailable or the connection to the server could not be established. Please try again later.")}</p>
      <div class="dialog-akce"><button type="button" class="btn btn-filled btn-sm ripple focus-ring-outer">${t("Zkusit znovu", "Try again")}</button></div>
    </div>`;
  obal.classList.remove("skryte");
  obal.querySelector("button").addEventListener("click", () => { obal.classList.add("skryte"); stav.chybaStartu = null; start(); });
}

async function start() {
  if (nacitaSe) return;
  nacitaSe = true;
  prvky.prubeh.classList.add("aktivni");
  try {
    await nactiData();
  } catch (chyba) {
    chybaPriStartu(chyba);
    return;
  } finally {
    nacitaSe = false;
    prvky.prubeh.classList.remove("aktivni");
  }
  const adresa = prectiAdresu();
  if (adresa.zalozka !== "mapa" || !adresa.stanice) mapa.zobrazVse();
  await podleAdresy();
}

document.querySelector(".znak").addEventListener("click", () => { if (!panelOtevreny && !UZKY.matches) nastavPanel(true); });

priZmeneJazyka(() => {
  popisJazyka();
  popisMotivu();
  popisPanelu();
  nastavPanel(panelOtevreny, { ulozit: false, animovat: false });
  seznam.preloz();
  mapa.preloz();
  popisZalozek();
  if (stav.zalozka === "prehled") nastavTitulek(t("Přehled", "Overview"));
  else if (stav.zalozka === "analyza") nastavTitulek(titulekAnalyzy(analyza.id));
  else nastavTitulek(stav.vybrana ? stav.prvky.find((p) => p.id === stav.vybrana)?.properties.nazev ?? stav.vybrana : null);
  if (stav.chybaStartu) chybaPriStartu(stav.chybaStartu);
  detail.preloz();
  prehled.preloz();
  analyza.preloz();
});

nastavTitulek(null);
popisJazyka();
popisZalozek();
popisPanelu();
zapniVysvetlivky();
prvky.hledatKruh.innerHTML = ikona("hledat");
prvky.zavritHledani.innerHTML = ikona("zpet");
nastavMotiv(nactiMotiv(), false);
nastavPanel(UZKY.matches ? false : nactiPanel(), { ulozit: false, animovat: false });
UZKY.addEventListener("change", () => {
  mapa.prepocitejVelikost();
  sirkaPanelu.pouzij();
  if (!UZKY.matches) zavriHledani();
  nastavPanel(UZKY.matches ? Boolean(stav.vybrana) : nactiPanel(), { ulozit: false, animovat: false });
});
start();
setInterval(obnovData, OBNOVA_DAT);