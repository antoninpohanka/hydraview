// Lepidlo stránky: načte data, propojí mapu, seznam a detail, drží vybranou stanici
// v adrese (#/stanice/294000?velicina=Q&obdobi=30d), takže jde poslat odkaz a funguje
// tlačítko Zpět, přepíná jazyk (čeština, angličtina) a světlý a tmavý režim a jednou
// za pět minut obnoví data.

import { api } from "./api.js";
import { Detail, OBDOBI, VYCHOZI } from "./detail.js";
import * as f from "./format.js";
import { prekresliVse } from "./graf.js";
import { ikona } from "./ikony.js";
import { jazyk, nastavJazyk, priZmeneJazyka, t, vychoziJazyk } from "./jazyk.js";
import { Mapa } from "./mapa.js";
import { Seznam } from "./seznam.js";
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
};

const stav = { info: null, prvky: [], posledniObnova: 0, vybrana: null, chybaStartu: null };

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
    history.replaceState(null, "", adresa);
  }
});

function popisJazyka() {
  for (const tlacitko of prvky.jazyk.querySelectorAll("button[data-volba-jazyka]")) {
    tlacitko.setAttribute("aria-pressed", String(tlacitko.dataset.volbaJazyka === jazyk()));
  }
}

// --- Spodní list na telefonu ------------------------------------------------------------

// Tři polohy: nízko (jen hlavička), půlka, vysoko. Tah za úchyt, klik na úchyt přepíná.
const POLOHY = { nizko: "calc(100% - 128px)", pulka: "52%", vysoko: "0px" };
let poloha = "pulka";

function nastavPolohu(nova) {
  poloha = nova;
  prvky.panel.style.setProperty("--posun-listu", POLOHY[nova]);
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
      const kandidati = { vysoko: 0, pulka: vyska * 0.52, nizko: vyska - 128 };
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
  prvky.panel.inert = !otevreny && !UZKY.matches;      // schovaný panel nejde ovládat ani klávesnicí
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

// --- Mapa, seznam, detail ------------------------------------------------------------

const mapa = new Mapa(document.querySelector("#mapa"), { priVyberu: (id) => otevriStanici(id), odsazeni });
mapa.nactiPovodi();

const seznam = new Seznam(prvky.seznam.querySelector(".pohled-obsah"), {
  priVyberu: (id) => otevriStanici(id),
  priZmeneFiltru: (viditelne) => mapa.filtruj(viditelne),
});

const detail = new Detail(prvky.detail.querySelector(".pohled-obsah"), {
  priZavreni: () => { location.hash = "#/"; },
  priZmene: (nastaveni) => zapisAdresu(stav.vybrana, nastaveni),
  priChybe: zprava,
  priRozsireni: () => {
    const siroky = prvky.panel.classList.toggle("siroky");
    return siroky;
  },
});

function otevriStanici(id) {
  const v = stav.prvky.find((p) => p.id === id)?.properties;
  location.hash = `#/stanice/${v?.dbc ?? id}`;
}

// --- Adresa ---------------------------------------------------------------------------

function prectiAdresu() {
  const [cesta, dotaz = ""] = location.hash.replace(/^#/, "").split("?");
  const casti = cesta.split("/").filter(Boolean);
  const parametry = new URLSearchParams(dotaz);
  const nastaveni = {};
  if (parametry.has("velicina")) nastaveni.velicina = parametry.get("velicina");
  if (OBDOBI[parametry.get("obdobi")] || parametry.get("obdobi") === "vlastni") nastaveni.obdobi = parametry.get("obdobi");
  for (const klic of ["od", "do"]) if (/^\d{4}-\d{2}-\d{2}$/.test(parametry.get(klic) ?? "")) nastaveni[klic] = parametry.get(klic);
  for (const klic of ["predpoved", "limity", "osa", "starsi", "normal"]) {
    if (parametry.has(klic)) nastaveni[klic] = parametry.get(klic) === "1";
  }
  return { stanice: casti[0] === "stanice" ? decodeURIComponent(casti[1] ?? "") : null, nastaveni };
}

function zapisAdresu(id, nastaveni) {
  const v = stav.prvky.find((p) => p.id === id)?.properties;
  const parametry = new URLSearchParams();
  for (const [klic, hodnota] of Object.entries(nastaveni)) {
    if (hodnota === VYCHOZI[klic] || hodnota === null || hodnota === undefined) continue;
    parametry.set(klic, typeof hodnota === "boolean" ? (hodnota ? "1" : "0") : hodnota);
  }
  const dotaz = parametry.toString();
  // replaceState: změna období nemá plnit historii prohlížeče (Zpět má vrátit stanici, ne každý klik)
  history.replaceState(null, "", `#/stanice/${v?.dbc ?? id}${dotaz ? `?${dotaz}` : ""}`);
}

async function podleAdresy() {
  const { stanice: oznaceni, nastaveni } = prectiAdresu();
  if (!oznaceni) {
    zobrazSeznam();
    return;
  }
  const prvek = stav.prvky.find((p) => p.id === oznaceni || p.properties.dbc === oznaceni);
  const id = prvek?.id ?? oznaceni;
  stav.vybrana = id;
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

prvky.hledani.addEventListener("input", () => {
  seznam.hledej(prvky.hledani.value);
  prvky.smazat.classList.toggle("skryte", !prvky.hledani.value);
  if (stav.vybrana) location.hash = "#/";
  if (UZKY.matches && poloha === "nizko") nastavPolohu("pulka");
  if (!panelOtevreny) nastavPanel(true);    // výsledky hledání jsou v panelu
});
prvky.hledani.addEventListener("keydown", (u) => {
  if (u.key === "Enter") {
    const prvni = seznam.viditelne()[0];
    if (prvni) otevriStanici(prvni.id);
  } else if (u.key === "Escape") {
    prvky.hledani.value = "";
    prvky.hledani.dispatchEvent(new Event("input"));
  }
});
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
  if (!prectiAdresu().stanice) mapa.zobrazVse();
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
  nastavTitulek(stav.vybrana ? stav.prvky.find((p) => p.id === stav.vybrana)?.properties.nazev ?? stav.vybrana : null);
  if (stav.chybaStartu) chybaPriStartu(stav.chybaStartu);
  detail.preloz();
});

popisJazyka();
nastavMotiv(nactiMotiv(), false);
nastavPolohu(poloha);
nastavPanel(nactiPanel(), { ulozit: false, animovat: false });
UZKY.addEventListener("change", () => {
  mapa.prepocitejVelikost();
  nastavPolohu(poloha);
  prvky.panel.inert = !panelOtevreny && !UZKY.matches;
});
start();
setInterval(obnovData, OBNOVA_DAT);
