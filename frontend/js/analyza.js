// Záložka Analýza: průtok v povodí vůči dlouhodobému normálu, dlouhé řady vybrané stanice a srovnání stanic.

import { api, ChybaApi } from "./api.js";
import * as f from "./format.js";
import { MESICE, MESICE_EN, grafDnu, grafMesicu, grafRoku, grafUplnosti, radyDnu } from "./graf.js";
import { ikona } from "./ikony.js";
import { anglicky, t } from "./jazyk.js";
import { desetiletiZim, doplnZimy, grafZim, legendaLedu, nazevZimy, prumerDniLedu } from "./led.js";
import { MapaPovodi, TRIDY, procento, tridaProcent } from "./mapa-povodi.js";
import { hlavaStranky, oddil, ramecekStanice, skocNaOddil, spojene, tlacitkoHlavicky, ukazOddil, vedleSebe,
  znackaStanice } from "./oddily.js";
import { prepinacUzemi, skupinaTlacitek } from "./ovladani.js";
import { pojem } from "./pojmy.js";
import { Srovnani } from "./srovnani.js";

export const VYCHOZI_ANALYZY = {
  velicina: null, vyvoj: "prumer", uzemi: "vse", dny: "30", srovnani: [], obdobi: "12m", meritko: "hodnoty", log: false,
};
const ZAVER = "294000"; // Bohumín, výchozí když v adrese nic není
const NEZNAMA = { stav: "bez_dat" }; // stanice z adresy, která v databázi není
const VELICINY = ["Q", "H", "T"];

// za kolik posledních dní se průtok v povodí porovnává s normálem
export const DNY_POVODI = {
  1: { cs: "Den", en: "Day", zaObdobi: () => t("za poslední den", "over the last day") },
  7: { cs: "Týden", en: "Week", zaObdobi: () => t("za posledních 7 dní", "over the last 7 days") },
  30: { cs: "Měsíc", en: "Month", zaObdobi: () => t("za posledních 30 dní", "over the last 30 days") },
};
const popisTridy = (trida) => ({
  "velmi-malo": t("< 50\u00a0% dlouhodobého průměru", "< 50% of long-term mean"),
  malo: t("50 až 80\u00a0% dlouhodobého průměru", "50 to 80% of long-term mean"),
  obvykle: t("normální průtok (80 až 120\u00a0%)", "normal discharge (80 to 120%)"),
  vice: t("120 až 200\u00a0% dlouhodobého průměru", "120 to 200% of long-term mean"),
  "mnohem-vice": t("> 200\u00a0% dlouhodobého průměru", "> 200% of long-term mean"),
  "bez-dat": t("chybí data nebo dlouhodobý normál", "missing data or long-term normal"),
})[trida];

const nazevMesice = (mesic, padOd = false) => {
  if (anglicky()) return MESICE_EN[mesic - 1];
  // 6. pád pro věty typu "v lednu"
  return padOd ? ["lednu", "únoru", "březnu", "dubnu", "květnu", "červnu", "červenci", "srpnu", "září", "říjnu",
    "listopadu", "prosinci"][mesic - 1] : MESICE[mesic - 1];
};

// [[1945, 1947], [1960, 1960]] -> "1945–1947, 1960"
export function useky(seznam) {
  return seznam.map(([od, doRoku]) => (od === doRoku ? String(od) : `${od}–${doRoku}`)).join(", ");
}

export function median(hodnoty) {
  const s = [...hodnoty].sort((a, b) => a - b);
  if (!s.length) return null;
  const stred = Math.floor(s.length / 2);
  return s.length % 2 ? s[stred] : (s[stred - 1] + s[stred]) / 2;
}

export class Analyza {
  constructor(prvek, { priZmene, priVyberuNaMape, priHledani }) {
    this.prvek = prvek;
    this.priZmene = priZmene;
    this.priVyberuNaMape = priVyberuNaMape;
    this.priHledani = priHledani;
    this.prvky = [];
    this.info = null;
    this.id = null;
    this.nastaveni = { ...VYCHOZI_ANALYZY };
    this.data = null; // odpověď /analyza (null = načítá se, Error = chyba)
    this.velicinyStanice = [];
    this.povodi = null;   // { chmu, imgw } podle poskytovatelů, null = načítá se, Error = chyba
    this.dnyPovodi = null;   // za kolik dní jsou načtená data povodí
    this.prerusitPovodi = null;
    // karta povodí se překresluje při změně stanice, prvek mapy proto držíme bokem a vracíme zpět
    this.prvekMapy = document.createElement("div");
    this.prvekMapy.className = "mapa-povodi";
    this.prvekMapy.setAttribute("role", "application");
    this.mapaPovodi = null;
    // stejně tak srovnání stanic, ať se při překreslení neztratí graf ani rozepsané hledání
    this.srovnani = new Srovnani({ priZmene: (zmena) => this.#zmen(zmena) });
    this.grafy = [];

    prvek.addEventListener("click", (u) => this.#klik(u));
    // stanice v seznamu vedle mapy se na mapě zvýrazní
    const ukazNaMape = (u) => this.mapaPovodi?.ukaz(u.target.closest(".povodi-seznamy [data-stanice]")?.dataset.stanice ?? null);
    for (const udalost of ["mouseover", "focusin"]) prvek.addEventListener(udalost, ukazNaMape);
  }

  nastavStanice(prvky, info) {
    this.prvky = prvky;
    this.info = info;
  }

  vychoziStanice() {
    return (this.prvky.find((p) => p.properties.dbc === ZAVER) ?? this.prvky[0])?.id ?? null;
  }

  // naStanici = otevřít stránku rovnou u vybrané stanice, ne nahoře u mapy povodí
  async otevri(id, nastaveni = {}, { naStanici = false } = {}) {
    const minule = { id: this.id, ...this.nastaveni };
    this.id = id ?? this.vychoziStanice();
    this.nastaveni = { ...VYCHOZI_ANALYZY, ...nastaveni };
    this.nastaveni.srovnani = [...new Set(this.nastaveni.srovnani)].filter((s) => s !== this.id && this.prvky.some((p) => p.id === s));
    if (minule.id !== this.id) this.velicinyStanice = [];
    const novaData = !this.data || this.data instanceof Error || minule.id !== this.id
      || (this.nastaveni.velicina && this.nastaveni.velicina !== this.data.velicina);
    if (novaData) this.data = null;
    else if (!this.nastaveni.velicina) this.nastaveni.velicina = this.data.velicina;
    this.#vykresli();
    const povodi = this.povodi && !(this.povodi instanceof Error) && this.dnyPovodi === this.nastaveni.dny
      ? null : this.#nactiPovodi();
    // kdo je na stránce níž uvnitř rámečku a vybral jinou stanici (třeba hledáním), uvidí ji také od začátku
    if (naStanici || (minule.id !== this.id && this.#posunVRamecku() > 0)) this.#ukazStanici(povodi);
    await Promise.all([povodi, novaData ? this.#nactiAnalyzu() : null]);
  }

  ukazStanici() {
    ukazOddil(this.prvek, "stanice");
  }

  // o kolik je začátek rámečku stanice nad horním okrajem stránky
  #posunVRamecku() {
    return this.prvek.closest(".stranka").getBoundingClientRect().top - this.prvek.querySelector("#oddil-stanice").getBoundingClientRect().top;
  }

  // karta povodí získá finální výšku až s daty, při aktivním posunu stránky ale uživateli neskáčeme
  async #ukazStanici(povodi) {
    this.ukazStanici();
    const posun = this.prvek.closest(".stranka").scrollTop;
    await povodi;
    if (this.prvek.closest(".stranka").scrollTop === posun) this.ukazStanici();
  }

  preloz() {
    this.mapaPovodi?.preloz();
    if (this.id) this.#vykresli();
  }

  // přepnutí světlého a tmavého režimu (grafy se překreslují samy)
  prebarvi() {
    this.mapaPovodi?.prebarvi();
  }

  // při obnově stačí aktualizovat značku stavu, povodí a srovnání, dlouhé řady se mění po dnech
  async obnov() {
    if (!this.id) return;
    this.prvek.querySelector(".analyza-stanice .stanice-hlava .znacka").outerHTML = znackaStanice(this.#stanice ?? NEZNAMA);
    await Promise.all([this.#nactiPovodi(), this.srovnani.obnov()]);
  }

  // vlastnosti vybrané stanice, undefined = v databázi není
  get #stanice() {
    return this.prvky.find((p) => p.id === this.id)?.properties;
  }

  // Načítání

  // poskytovatelé, jejichž stanice jsou v databázi (bez stanic se chováme jako dřív, jen ČHMÚ)
  #zdroje() {
    const zdroje = ["chmu", "imgw"].filter((z) => this.prvky.some((p) => (p.properties.zdroj ?? "chmu") === z));
    return zdroje.length ? zdroje : ["chmu"];
  }

  async #nactiPovodi() {
    this.prerusitPovodi?.abort();
    const ac = new AbortController();
    this.prerusitPovodi = ac;
    const zdroje = this.#zdroje();
    const dny = this.nastaveni.dny;
    let povodi;
    try {
      const odpovedi = await Promise.all(zdroje.map((z) => api.povodi(dny, z, ac.signal)));
      povodi = Object.fromEntries(zdroje.map((z, i) => [z, odpovedi[i]]));
    } catch (chyba) {
      if (chyba.name === "AbortError" || ac.signal.aborted) return;
      povodi = chyba;
    }
    if (ac.signal.aborted || dny !== this.nastaveni.dny) return;   // mezitím uživatel přepnul období
    this.povodi = povodi;
    this.dnyPovodi = dny;
    this.#vyplnPovodi();
  }

  async #nactiAnalyzu() {
    this.prerusit?.abort();
    this.prerusit = new AbortController();
    const id = this.id;
    try {
      const data = await api.analyza(id, this.nastaveni.velicina, this.prerusit.signal);
      if (id !== this.id) return;
      this.data = data;
      this.velicinyStanice = data.veliciny ?? [];
      this.nastaveni.velicina = data.velicina;
    } catch (chyba) {
      if (chyba.name === "AbortError") return;
      this.data = chyba;
    }
    this.#vykresli();
  }

  // Ovládání

  #klik(u) {
    if (skocNaOddil(this.prvek, u)) return;
    const cil = u.target;
    const stanice = cil.closest("[data-stanice]");
    if (stanice) {
      this.#vyberStanici(stanice.dataset.stanice);
      return;
    }
    const velicina = cil.closest("button[data-velicina]");
    if (velicina) {
      this.#zmenVelicinu(velicina.dataset.velicina);
      return;
    }
    const vyvoj = cil.closest("button[data-vyvoj]");
    if (vyvoj) {
      this.#zmen({ vyvoj: vyvoj.dataset.vyvoj });
      return;
    }
    const uzemi = cil.closest("button[data-uzemi]");
    if (uzemi) {
      this.#zmenPovodi({ uzemi: uzemi.dataset.uzemi });
      this.prvek.querySelector(`button[data-uzemi="${uzemi.dataset.uzemi}"]`)?.focus();
      return;
    }
    const dny = cil.closest("button[data-dny]");
    if (dny) {
      this.#zmenPovodi({ dny: dny.dataset.dny });
      this.prvek.querySelector(`button[data-dny="${dny.dataset.dny}"]`)?.focus();
      return;
    }
    const akce = cil.closest("[data-akce]")?.dataset.akce;
    if (akce === "hledat") this.priHledani();
    else if (akce === "mapa") this.priVyberuNaMape(this.id);
    else if (akce === "znovu-analyza") {
      this.data = null;
      this.#vykresli();
      this.#nactiAnalyzu();
    } else if (akce === "znovu-povodi") {
      this.povodi = null;
      this.#vyplnPovodi();
      this.#nactiPovodi();
    }
  }

  #vyberStanici(id) {
    if (id === this.id) return;
    this.priZmene(id, { ...this.nastaveni, velicina: null, srovnani: this.nastaveni.srovnani.filter((s) => s !== id) }, { nova: true });
  }

  #zmen(zmena) {
    this.nastaveni = { ...this.nastaveni, ...zmena };
    this.priZmene(this.id, this.nastaveni, { nova: false });
    if ("vyvoj" in zmena) this.#vykresliVyvoj();
    else this.#vlozSrovnani();
  }

  // veličina platí pro celý rámeček stanice, při načítání necháváme předchozí karty zašedlé
  #zmenVelicinu(velicina) {
    this.nastaveni = { ...this.nastaveni, velicina };
    this.priZmene(this.id, this.nastaveni, { nova: false });
    for (const b of this.prvek.querySelectorAll("button[data-velicina]")) b.setAttribute("aria-pressed", String(b.dataset.velicina === velicina));
    const nactena = velicina === this.data?.velicina;
    this.prvek.querySelector(".analyza-karty").setAttribute("aria-busy", String(!nactena));
    if (nactena) this.prerusit?.abort();   // uživatel se vrátil, rozdělaný dotaz na jinou veličinu už není potřeba
    else this.#nactiAnalyzu();
  }

  // přepínače nad mapou povodí (stanice pod ní se nemění)
  #zmenPovodi(zmena) {
    this.nastaveni = { ...this.nastaveni, ...zmena };
    this.priZmene(this.id, this.nastaveni, { nova: false });
    this.#vyplnPovodi();
    if (this.dnyPovodi !== this.nastaveni.dny) this.#nactiPovodi();
  }

  // Vykreslení

  #znic() {
    for (const graf of this.grafy) graf.znic();
    this.grafy = [];
  }

  #vykresli() {
    const stranka = this.prvek.closest(".stranka");
    const posun = stranka?.scrollTop;
    this.#znic();
    const aktivni = document.activeElement;
    const vMape = aktivni && this.prvekMapy.contains(aktivni) ? aktivni : null;
    const velicina = aktivni?.dataset?.velicina;
    const zpet = !aktivni || !this.prvek.contains(aktivni) ? null : velicina ? `button[data-velicina="${velicina}"]` : aktivni.id ? `#${aktivni.id}` : null;
    const stanice = this.#stanice;
    const s = stanice ?? { ...NEZNAMA, nazev: this.id ?? "–" };
    const povodi = t("Povodí Odry", "Odra basin");
    this.prvek.innerHTML = `
      ${hlavaStranky(t("Analýza", "Analysis"), t(`Relativní vodnost v povodí Odry, dlouhodobé časové řady vybrané stanice
          a srovnání vybraných profilů.`, `Relative runoff across the Odra basin, long-term time series of a selected station,
          and comparison of gauging profiles.`), [
    ["povodi", "mapa", povodi],
    ["stanice", "analyza", s.nazev],
    ["srovnani", "srovnat", t("Srovnání", "Comparison"), !this.data?.dni],
  ])}
      ${oddil({
    kod: "povodi", nadpis: povodi, ovladani: '<div class="povodi-ovladani"></div>',
    popis: t(`Průtok oproti ${pojem("normal", "dlouhodobému normálu")}`, `Discharge relative to the ${pojem("normal", "long-term normal")}`),
  }, `<section class="karta karta-povodi" aria-label="${t("Průtok v povodí", "Discharge in the basin")}"><div class="obsah"></div></section>`)}
      ${ramecekStanice(s, {
    kod: "stanice", trida: "analyza-stanice", volby: this.#tlacitkaVeliciny(),
    akce: tlacitkoHlavicky("hledat", t("Jiná stanice", "Another station"), 'data-akce="hledat"')
      + (stanice ? tlacitkoHlavicky("mapa", t("Na mapě", "On the map"), 'data-akce="mapa"') : ""),
  }, `<div class="analyza-karty">${this.#obsahStanice()}</div>`)}`;
    this.#vyplnPovodi();
    this.#napojGrafy();
    this.#vlozSrovnani();
    if (posun !== undefined) stranka.scrollTop = posun;
    (vMape ?? (zpet && this.prvek.querySelector(zpet)))?.focus({ preventScroll: true });
  }

  #tlacitkaVeliciny() {
    const d = this.data;
    const mozne = d && !(d instanceof Error) ? d.veliciny : this.velicinyStanice;
    if (mozne.length < 2) return "";
    const vybrana = d && !(d instanceof Error) ? d.velicina : this.nastaveni.velicina;
    return skupinaTlacitek(t("Veličina", "Quantity"), "velicina",
      VELICINY.filter((v) => mozne.includes(v)).map((v) => [v, f.nazevVeliciny(v)]), vybrana);
  }

  // karty vybrané stanice rozdělené do logických oddílů, na konci srovnání
  #obsahStanice() {
    const d = this.data;
    if (d === null) {
      return `<section class="karta analyza-nacitani"><div class="nacitani-blok"><div class="nacitani"></div>
        ${t("Probíhá výpočet z denních dat…", "Computing statistics from daily data…")}</div></section>`;
    }
    if (d instanceof Error) {
      const text = d instanceof ChybaApi && d.kod === 404 ? t("Požadovaná stanice nebyla v databázi nalezena.", "The requested station was not found in the database.")
        : d.message;
      const znovu = !(d instanceof ChybaApi && d.kod === 404)
        ? ` <button type="button" class="btn btn-tonal btn-xs ripple focus-ring-outer" data-akce="znovu-analyza">${t("Zkusit znovu", "Try again")}</button>` : "";
      return `<section class="karta"><div class="upozorneni">${ikona("chyba")}<p>${f.bezpecne(text)}${znovu}</p></div></section>`;
    }
    if (!d.dni) {
      return `<section class="karta"><p class="prazdna-karta">${t(`Pro veličinu ${f.nazevVeliciny(d.velicina).toLowerCase()} nejsou u této stanice k dispozici žádná data.`,
        `No ${f.nazevVeliciny(d.velicina).toLowerCase()} data are available for this station.`)}</p></section>`;
    }
    const cast = (nadpis, ...karty) => `<div class="cast-stanice"><h4>${nadpis}</h4>${spojene(...karty)}</div>`;
    return `
      ${cast(t("Úplnost řady a základní statistiky", "Series completeness and descriptive statistics"), vedleSebe(this.#kartaUplnosti(), this.#kartaCisel()))}
      ${cast(t("Sezónní chod a meziroční vývoj", "Seasonal regime and interannual variability"), this.#kartaMesicu(), this.#kartaVyvoje(), this.#kartaLedu())}
      ${cast(t("Extrémy", "Extremes"), vedleSebe(this.#kartaExtremu("nejvetsi"), this.#kartaExtremu("nejmensi")),
    vedleSebe(this.#kartaExtremuImgw("nejvetsi"), this.#kartaExtremuImgw("nejmensi")), this.#kartaDnu())}
      <div class="cast-stanice" id="oddil-srovnani"><h4 id="nadpis-srovnani" tabindex="-1">${t("Srovnání s dalšími stanicemi",
    "Comparison with other stations")}</h4><div class="misto-srovnani"></div></div>
      ${this.#metoda()}`;
  }

  get #imgw() {
    return this.data?.zdroj === "imgw";
  }

  get #jednotka() {
    return f.jednotka(this.data.jednotka ?? { H: "cm", Q: "m3/s", T: "°C" }[this.data.velicina]);
  }

  #hodnota(cislo) {
    return `${f.cislo(cislo, this.data.velicina)}\u00a0${f.bezpecne(this.#jednotka)}`;   // číslo a jednotku nerozdělí zalomení
  }

  // Povodí

  #vyplnPovodi() {
    const misto = this.prvek.querySelector(".karta-povodi .obsah");
    if (!misto) return;
    misto.setAttribute("aria-busy", String(this.dnyPovodi !== null && this.dnyPovodi !== this.nastaveni.dny));
    const stranka = this.prvek.closest(".stranka");
    const posun = stranka?.scrollTop;
    const p = this.povodi;
    if (p === null) {
      misto.innerHTML = '<div class="nacitani-blok"><div class="nacitani"></div></div>';
      return;
    }
    if (p instanceof Error) {
      misto.innerHTML = `<p class="prazdna-karta">${f.bezpecne(p.message)} <button type="button"
        class="btn btn-tonal btn-xs ripple focus-ring-outer" data-akce="znovu-povodi">${t("Zkusit znovu", "Try again")}</button></p>`;
      return;
    }
    const zdroje = Object.keys(p);
    const uzemi = zdroje.includes(this.nastaveni.uzemi) ? this.nastaveni.uzemi : "vse";
    const vybrane = uzemi === "vse" ? zdroje : [uzemi];
    const obe = vybrane.length > 1;
    // stanice, které průtok vůbec neměří (nemají data ani dlouhodobý průměr), se do vyhodnocení nepočítají
    const stanice = vybrane.flatMap((z) => p[z].stanice.map((s) => ({ ...s, zdroj: z })))
      .filter((s) => s.prumer !== null || s.normal !== null);
    const sDaty = stanice.filter((s) => s.procent !== null);
    this.prvek.querySelector(".povodi-ovladani").innerHTML = `${zdroje.length > 1 ? prepinacUzemi(uzemi) : ""}
      ${skupinaTlacitek(t("Období", "Period"), "dny", Object.entries(DNY_POVODI).map(([kod, d]) => [kod, t(d.cs, d.en)]), this.nastaveni.dny)}`;
    if (!sDaty.length) {
      misto.innerHTML = `<p class="prazdna-karta">${t("Pro vyhodnocení chybí aktuální průtoky nebo dlouhodobé měsíční průměry.",
        "Recent discharge data or long-term monthly means are unavailable for evaluation.")}</p>`;
      return;
    }
    const stanic = (n) => f.pocet(n, ["stanice", "stanice", "stanic"], ["station is", "stations are"]);
    // " v Česku", " v Polsku" nebo " (2 v Česku, 3 v Polsku)", jen když karta ukazuje obě země
    const kde = (vyber) => {
      if (!obe) return "";
      const polskych = vyber.filter((s) => s.zdroj === "imgw").length;
      const ceskych = vyber.length - polskych;
      if (!polskych) return t(" v Česku", " in Czechia");
      if (!ceskych) return t(" v Polsku", " in Poland");
      return t(` (${ceskych} v Česku, ${polskych} v Polsku)`, ` (${ceskych} in Czechia, ${polskych} in Poland)`);
    };
    const malo = sDaty.filter((s) => s.procent < 50);
    const hodne = sDaty.filter((s) => s.procent > 200);
    const veta = [
      this.#vetaMedianu(sDaty, obe, zdroje.length > 1 ? uzemi : "vse"),
      malo.length ? t(`Pod 50\u00a0% dlouhodobého průměru se nachází ${stanic(malo.length)}${kde(malo)}.`,
        `${stanic(malo.length)} below 50% of the long-term mean${kde(malo)}.`) : "",
      hodne.length ? t(`Nad 200\u00a0% dlouhodobého průměru se nachází ${stanic(hodne.length)}${kde(hodne)}.`,
        `${stanic(hodne.length)} above 200% of the long-term mean${kde(hodne)}.`) : "",
    ].filter(Boolean).join(" ");
    const serazene = [...sDaty].sort((a, b) => a.procent - b.procent);
    const polozka = (s) => `<li><button type="button" data-stanice="${f.bezpecne(s.stanice)}" class="trida-${tridaProcent(s.procent)}">
      <span class="tecka${s.zdroj === "imgw" ? " imgw" : ""}"></span><span class="jmeno">${f.bezpecne(s.nazev)} <small>${f.bezpecne(s.tok ?? "")}</small><span
        class="pro-ctecku">, ${f.nazevZeme(s.zdroj)}</span></span>
      <span class="procento">${procento(s.procent)}</span></button></li>`;
    misto.innerHTML = `
      <p class="veta">${veta}</p>
      <div class="povodi-obsah">
        <div class="misto-mapy"></div>
        <div class="povodi-seznamy">
          ${serazene.length <= 8
        ? `<h4>${t("Seřazeno podle relativního průtoku", "Sorted by relative discharge")}</h4><ol>${serazene.map(polozka).join("")}</ol>`
        : `<h4>${t("Nejnižší relativní průtok", "Lowest relative discharge")}</h4><ol>${serazene.slice(0, 4).map(polozka).join("")}</ol>
               <h4>${t("Nejvyšší relativní průtok", "Highest relative discharge")}</h4><ol>${serazene.slice(-4).reverse().map(polozka).join("")}</ol>`}
          <ul class="legenda-trid">${[...TRIDY.map(([, tr]) => tr), "bez-dat"].map((tr) => `
            <li class="trida-${tr}"><span class="tecka${tr === "bez-dat" ? " bez-dat" : ""}"></span>${popisTridy(tr)}</li>`).join("")}</ul>
          <p class="popis t-body-sm">${this.#popisPovodi(p, vybrane)}</p>
        </div>
      </div>`;
    this.#vlozMapu(vybrane);
    if (stranka && posun !== undefined) stranka.scrollTop = posun;
  }

  // mapa ukazuje všechny stanice vybraného území včetně těch bez průtoku, aby šly vybrat k analýze
  #vlozMapu(vybrane) {
    this.prvek.querySelector(".misto-mapy").replaceWith(this.prvekMapy);
    this.prvekMapy.setAttribute("aria-label", t("Mapa povodí s průtokem proti dlouhodobému průměru",
      "Basin map of discharge relative to the long-term mean"));
    this.mapaPovodi ??= new MapaPovodi(this.prvekMapy, { priVyberu: (id) => this.#vyberStanici(id) });
    const udaje = new Map(vybrane.flatMap((z) => this.povodi[z].stanice.map((s) => [s.stanice, s])));
    this.mapaPovodi.zobraz(this.prvky.filter((p) => vybrane.includes(p.properties.zdroj ?? "chmu")).map((p) => ({
      stanice: p.id, nazev: p.properties.nazev, tok: p.properties.tok, zdroj: p.properties.zdroj ?? "chmu",
      lon: p.geometry?.coordinates[0] ?? null, lat: p.geometry?.coordinates[1] ?? null,
      prumer: udaje.get(p.id)?.prumer ?? null, normal: udaje.get(p.id)?.normal ?? null, procent: udaje.get(p.id)?.procent ?? null,
    })), vybrane);
    this.mapaPovodi.vyber(this.id);
  }

  // uzemi: "vse", nebo země vybraná přepínačem (pak mluvíme o její části povodí)
  #vetaMedianu(sDaty, obe, uzemi) {
    const medianPrutoku = `${t(`${pojem("median", "Medián")} relativního průtoku`, `The ${pojem("median", "median")} relative discharge`)} ${
      DNY_POVODI[this.dnyPovodi].zaObdobi()}`;
    if (!obe) {
      const stred = procento(median(sDaty.map((s) => s.procent)));
      const kde = { chmu: t("v české části povodí", "in the Czech part of the basin"), imgw: t("v polské části povodí", "in the Polish part of the basin") }[uzemi]
        ?? t("v povodí", "across the basin");
      return t(`${medianPrutoku} dosahuje ${kde} ${stred} dlouhodobého průměru.`, `${medianPrutoku} ${kde} is ${stred} of the long-term mean.`);
    }
    const [cz, pl] = ["chmu", "imgw"].map((z) => median(sDaty.filter((s) => s.zdroj === z).map((s) => s.procent)));
    if (cz !== null && pl !== null) {
      return t(`${medianPrutoku} dosahuje na českých stanicích ${procento(cz)} a na polských ${procento(pl)} dlouhodobého průměru.`,
        `${medianPrutoku} is ${procento(cz)} of the long-term mean at Czech stations and ${procento(pl)} at Polish stations.`);
    }
    return cz !== null
      ? t(`${medianPrutoku} dosahuje na českých stanicích ${procento(cz)} dlouhodobého průměru.`,
        `${medianPrutoku} at Czech stations is ${procento(cz)} of the long-term mean.`)
      : t(`${medianPrutoku} dosahuje na polských stanicích ${procento(pl)} dlouhodobého průměru.`,
        `${medianPrutoku} at Polish stations is ${procento(pl)} of the long-term mean.`);
  }

  #popisPovodi(p, vybrane) {
    const prvni = vybrane.map((z) => p[z]).find((x) => x?.od && x?.do) ?? p[vybrane[0]];
    const obdobi = (z) => f.bezpecne((p[z]?.obdobi_normalu ?? "").replace(/\s*[-–]\s*/, t(" až ", " to ")));
    const rozsah = `${f.datum(prvni.od)} ${t("až", "to")} ${f.datum(prvni.do)}`;
    const konec = t("Výběrem stanice zobrazíte její podrobnou analýzu níže.", "Select a station to view its detailed analysis below.");
    if (vybrane.length > 1) {
      return t(`Poměr průměrného průtoku v období ${rozsah} k dlouhodobému měsíčnímu průměru pro odpovídající měsíce (100\u00a0% odpovídá normálu).
        U českých stanic jde o normál ČHMÚ za období ${obdobi("chmu")}, u polských o průměr za období ${obdobi("imgw")} spočítaný z měsíčních
        charakteristik IMGW. České stanice mají na mapě kruh, polské čtverec. ${konec}`,
      `Ratio of mean discharge from ${rozsah} to the long-term monthly mean for the corresponding months (100% = normal). Czech stations use the
        CHMI normal for ${obdobi("chmu")}, Polish stations the ${obdobi("imgw")} mean computed from IMGW monthly characteristics. Czech stations
        are shown as circles, Polish stations as squares. ${konec}`);
    }
    if (vybrane[0] === "imgw") {
      return t(`Poměr průměrného průtoku v období ${rozsah} k dlouhodobému měsíčnímu průměru za období ${obdobi("imgw")} spočítanému
        z měsíčních charakteristik IMGW pro odpovídající měsíce (100\u00a0% odpovídá normálu). ${konec}`,
      `Ratio of mean discharge from ${rozsah} to the long-term monthly mean for ${obdobi("imgw")} computed from IMGW monthly characteristics
        over the corresponding months (100% = normal). ${konec}`);
    }
    return t(`Poměr průměrného průtoku v období ${rozsah} k dlouhodobému měsíčnímu normálu ČHMÚ za referenční období ${obdobi("chmu")}
      pro odpovídající měsíce (100\u00a0% odpovídá normálu). ${konec}`,
    `Ratio of mean discharge from ${rozsah} to the CHMI long-term monthly normal for ${obdobi("chmu")} over the corresponding
      months (100% = normal). ${konec}`);
  }

  // Karty stanice

  #kartaUplnosti() {
    const u = this.data.uplnost;
    const overene = u.roky.filter((r) => r.overenych > 0);
    const let_ = f.pocet(u.let, ["rok", "roky", "let"], ["year", "years"]);
    const dni = f.pocet(this.data.dni, ["den", "dny", "dní"], ["day", "days"]);
    const vety = [
      t(`Rozsah denních dat: ${f.datum(this.data.od)} až ${f.datum(this.data.do)} (${let_}, celkem ${dni}).`,
        `Daily data coverage: ${f.datum(this.data.od)} to ${f.datum(this.data.do)} (${let_}, ${dni} total).`),
      u.chybi.length ? t(`Chybějící celé roky: ${useky(u.chybi)}.`, `Missing full years: ${useky(u.chybi)}.`)
        : t("Řada neobsahuje žádné zcela chybějící roky.", "No entire years are missing within the period."),
      u.neuplne.length ? t(`Počet neúplných let (< ${this.data.pravidla.min_dnu_roku} dní): ${u.neuplne.length}.`,
        `Incomplete years (< ${this.data.pravidla.min_dnu_roku} days): ${u.neuplne.length}.`) : "",
      !overene.length ? t("K dispozici jsou zatím pouze provozní (neověřená) data.", "Only operational (unverified) data are currently available.")
        : this.#imgw ? t(`Ověřená denní data z archivu IMGW jsou k dispozici do roku ${overene[overene.length - 1].rok}, navazující období pokrývají provozní měření.`,
          `Verified daily data from the IMGW archive are available up to ${overene[overene.length - 1].rok}. Subsequent values are operational.`)
          : t(`Ověřená data ČHMÚ jsou k dispozici do roku ${overene[overene.length - 1].rok}, navazující období pokrývají provozní měření.`,
            `Verified CHMI data are available up to ${overene[overene.length - 1].rok}. Subsequent values are operational.`),
    ].filter(Boolean).join(" ");
    return `<section class="karta" aria-label="${t("Úplnost časové řady", "Time series completeness")}">
      <div class="karta-hlava">${ikona("kalendar")}<h5>${t("Úplnost časové řady", "Time series completeness")}</h5></div>
      <p class="veta">${vety}</p>
      <div class="maly-graf"><canvas data-graf="uplnost" role="img" aria-label="${t("Počet dní s daty v jednotlivých letech",
      "Number of days with data in each year")}"></canvas></div>
      <div class="graf-legenda t-body-sm"><span><b style="color:var(--md-sys-color-primary)">■</b> ${t("ověřená data", "verified data")}</span>
        <span><b style="color:var(--md-sys-color-tertiary)">■</b> ${pojem("provozni_data", t("provozní data", "operational data"))}</span></div>
    </section>`;
  }

  #kartaCisel() {
    const z = this.data.zakladni;
    const c = this.data.chmu;
    const udaj = (popis, hodnota, pozn = "") => `<div class="udaj"><span>${popis}</span><strong>${hodnota}</strong>${pozn
      ? `<span>${pozn}</span>` : ""}</div>`;
    let chmu = "";
    if (c && c.od) {
      chmu = c.z_dat !== null && c.pokryti >= c.min_pokryti
        ? t(`Dlouhodobý průměrný průtok uváděný ČHMÚ za referenční období ${c.od} až ${c.do} činí ${this.#hodnota(c.chmu)}.
            Průměr vypočtený z denních dat v databázi za totéž období je ${this.#hodnota(c.z_dat)}.`,
          `The long-term mean discharge reported by CHMI for ${c.od} to ${c.do} is ${this.#hodnota(c.chmu)}. The mean
            computed from daily data in the database for the same period is ${this.#hodnota(c.z_dat)}.`)
        : t(`Dlouhodobý průměrný průtok uváděný ČHMÚ za období ${c.od} až ${c.do} činí ${this.#hodnota(c.chmu)}. Databáze
            pro toto období pokrývá pouze ${procento(c.pokryti * 100)} dní, což pro spolehlivé srovnání nestačí.`,
          `The long-term mean discharge reported by CHMI for ${c.od} to ${c.do} is ${this.#hodnota(c.chmu)}. The database
            covers only ${procento(c.pokryti * 100)} of days in this period, which is insufficient for a reliable comparison.`);
    }
    const imgw = this.#srovnaniImgw();
    return `<section class="karta" aria-label="${t("Základní statistické charakteristiky", "Descriptive statistics")}">
      <div class="karta-hlava">${ikona("tabulka")}<h5>${t("Základní statistické charakteristiky", "Descriptive statistics")}</h5></div>
      <div class="dvojice">
        ${udaj(t("Aritmetický průměr", "Arithmetic mean"), this.#hodnota(z.prumer))}
        ${udaj(pojem("median", t("Medián", "Median")), this.#hodnota(z.median))}
        ${udaj(t("Minimum (denní průměr)", "Minimum (daily mean)"), this.#hodnota(z.minimum.hodnota), f.datum(z.minimum.datum))}
        ${udaj(t("Maximum (denní průměr)", "Maximum (daily mean)"), this.#hodnota(z.maximum.hodnota), f.datum(z.maximum.datum))}
      </div>
      ${z.p10 !== null ? `<p class="veta">${t(`Interdecilové rozpětí (${pojem("percentil", "10. až 90. percentil")}): ${this.#hodnota(z.p10)} až ${this.#hodnota(z.p90)}.`,
      `Interdecile range (${pojem("percentil", "10th to 90th percentile")}): ${this.#hodnota(z.p10)} to ${this.#hodnota(z.p90)}.`)}</p>` : ""}
      ${chmu ? `<p class="popis">${chmu}</p>` : ""}
      ${imgw ? `<p class="popis">${imgw}</p>` : ""}
    </section>`;
  }

  // průměr ročních průměrů IMGW za normálové období proti průměru z denních dat v databázi
  #srovnaniImgw() {
    const i = this.data.imgw?.srovnani;
    if (!i || i.imgw === null || i.imgw === undefined) return "";
    const co = {
      Q: t("Průměrný průtok SSQ z ročních průměrů IMGW", "The mean discharge (SSQ) from IMGW annual means"),
      H: t("Průměrný vodní stav SSW z ročních průměrů IMGW", "The mean water level (SSW) from IMGW annual means"),
      T: t("Průměrná teplota vody z ročních průměrů IMGW", "The mean water temperature from IMGW annual means"),
    }[this.data.velicina];
    const obdobi = f.bezpecne((i.obdobi ?? `${i.od}-${i.do}`).replace(/\s*[-–]\s*/, t(" až ", " to ")));
    return i.z_dat !== null && i.pokryti >= i.min_pokryti
      ? t(`${co} za hydrologické roky ${obdobi} činí ${this.#hodnota(i.imgw)}. Průměr vypočtený z denních dat v databázi za totéž období
          je ${this.#hodnota(i.z_dat)}.`,
        `${co} for the hydrological years ${obdobi} is ${this.#hodnota(i.imgw)}. The mean computed from daily data in the database for the
          same period is ${this.#hodnota(i.z_dat)}.`)
      : t(`${co} za hydrologické roky ${obdobi} činí ${this.#hodnota(i.imgw)}. Databáze pro toto období pokrývá pouze
          ${procento(i.pokryti * 100)} dní, což pro spolehlivé srovnání nestačí.`,
        `${co} for the hydrological years ${obdobi} is ${this.#hodnota(i.imgw)}. The database covers only ${procento(i.pokryti * 100)}
          of days in this period, which is insufficient for a reliable comparison.`);
  }

  #kartaMesicu() {
    const m = this.data.mesice;
    const v = this.data.velicina;
    const s = m.mesice.filter((x) => x.median !== null);
    let veta = t("Pro vyhodnocení sezónního chodu není k dispozici dostatek let.", "Insufficient historical years are available to evaluate the seasonal regime.");
    if (s.length) {
      const max = s.reduce((a, b) => (b.median > a.median ? b : a));
      const min = s.reduce((a, b) => (b.median < a.median ? b : a));
      const [vMax, vMin] = [nazevMesice(max.mesic, true), nazevMesice(min.mesic, true)];
      veta = {
        Q: t(`Nejvyšší průměrný průtok nastává zpravidla v ${vMax}, nejnižší v ${vMin}.`, `Mean discharge typically peaks in ${vMax} and reaches its minimum in ${vMin}.`),
        H: t(`Nejvyšší vodní stav nastává zpravidla v ${vMax}, nejnižší v ${vMin}.`, `Water level typically peaks in ${vMax} and reaches its minimum in ${vMin}.`),
        T: t(`Nejvyšší teplota vody nastává zpravidla v ${vMax}, nejnižší v ${vMin}.`, `Water temperature typically peaks in ${vMax} and reaches its minimum in ${vMin}.`),
      }[v];
      const posledni = [...m.mesice].reverse().find((x) => x.letos !== null && x.median !== null);
      if (posledni) {
        const mesic = `${nazevMesice(posledni.mesic)} ${m.rok}`;
        const rozdil = posledni.letos - posledni.median;
        let srovnani;
        if (v === "Q" && posledni.median > 0) {
          srovnani = t(`${procento(posledni.letos / posledni.median * 100)} dlouhodobého mediánu`,
            `${procento(posledni.letos / posledni.median * 100)} of long-term median`);
        } else {
          const o = `${f.cislo(Math.abs(rozdil), v)} ${f.bezpecne(this.#jednotka)}`;
          srovnani = t(`o ${o} ${rozdil >= 0 ? "nad" : "pod"} mediánem`, `${o} ${rozdil >= 0 ? "above" : "below"} median`);
        }
        veta += " " + t(`Průměr za ${mesic} činí ${this.#hodnota(posledni.letos)} oproti dlouhodobému mediánu ${this.#hodnota(posledni.median)} (${srovnani}).`,
          `The mean for ${mesic} is ${this.#hodnota(posledni.letos)} compared with the long-term median of ${this.#hodnota(posledni.median)} (${srovnani}).`);
      }
    }
    const pasmo = m.pasmo === "p10_p90" ? pojem("percentil", t("pásmo 10. až 90. percentilu", "10th to 90th percentile band"))
      : t("rozpětí minima a maxima referenčních let", "min to max range of reference years");
    return `<section class="karta" aria-label="${t("Sezónní chod", "Seasonal regime")}">
      <div class="karta-hlava">${ikona("kalendar")}<h5>${t("Sezónní chod (měsíční průměry)", "Seasonal regime (monthly means)")}</h5></div>
      <p class="veta">${veta}</p>
      <div class="graf-obal"><canvas data-graf="mesice" role="img" aria-label="${t("Měsíční průměry: referenční rozpětí a poslední rok",
      "Monthly means: reference range and latest year")}"></canvas></div>
      <div class="graf-legenda t-body-sm">
        <span><b style="color:hsl(from var(--md-sys-color-primary) h s l / 40%)">■</b> ${pasmo}</span>
        <span><b style="color:var(--md-sys-color-outline)">╍</b> ${t("medián referenčních let", "median of reference years")}</span>
        <span><b style="color:var(--md-sys-color-primary)">━</b> ${m.rok}</span>
      </div>
      <p class="popis t-body-sm">${t(`Měsíční průměry jsou počítány z denních hodnot při minimálním pokrytí ${this.data.pravidla.min_dnu_mesice} dní v daném měsíci.`,
        `Monthly means are calculated from daily values with a minimum coverage of ${this.data.pravidla.min_dnu_mesice} days per month.`)}</p>
    </section>`;
  }

  #kartaVyvoje() {
    const roky = this.data.roky;
    const klic = this.nastaveni.vyvoj;
    const volby = [["prumer", t("Průměr", "Mean")], ["maximum", t("Maximum", "Maximum")], ["minimum", t("Minimum", "Minimum")]];
    const tlacitka = skupinaTlacitek(t("Zobrazená statistika", "Displayed statistic"), "vyvoj", volby, klic);
    let obsah;
    if (roky.length < 2) {
      obsah = `<p class="prazdna-karta">${t(`Pro vyhodnocení meziročního vývoje není k dispozici dostatek úplných let (min. ${this.data.pravidla.min_dnu_roku} dní s daty).`,
        `Insufficient complete years (at least ${this.data.pravidla.min_dnu_roku} days with data) for interannual trend evaluation.`)}</p>`;
    } else {
      obsah = `<p class="veta veta-vyvoje">${this.#vetaVyvoje()}</p>
        <div class="graf-obal"><canvas data-graf="vyvoj" role="img" aria-label="${t("Roční hodnoty a 10letý klouzavý průměr",
        "Annual values and 10-year moving average")}"></canvas></div>
        <div class="graf-legenda t-body-sm legenda-vyvoje"></div>`;
    }
    const pozn = this.data.velicina === "H"
      ? `<p class="popis t-body-sm">${t("Upozornění: dlouhodobé srovnání vodních stavů může být zkresleno změnami morfologie koryta nebo přesunem nuly vodočtu. Pro posouzení dlouhodobých trendů je vhodnější průtok.",
        "Note: long-term comparison of water levels may be affected by river bed changes or gauge zero shifts. Discharge is more reliable for assessing long-term trends.")}</p>` : "";
    return `<section class="karta karta-vyvoje" aria-label="${t("Meziroční vývoj", "Interannual variability")}">
      <div class="karta-hlava">${ikona("graf")}<h5>${t("Meziroční vývoj", "Interannual variability")}</h5></div>
      ${tlacitka}${obsah}
      <p class="popis t-body-sm">${t(`Zahrnuty jsou pouze úplné roky (minimálně ${this.data.pravidla.min_dnu_roku} dní s daty). Křivka představuje
        ${this.data.pravidla.klouzavy_prumer}letý klouzavý průměr (při alespoň ${this.data.pravidla.min_let_v_okne} úplných letech v okně).`,
      `Only complete years (at least ${this.data.pravidla.min_dnu_roku} days with data) are included. The curve shows a
        ${this.data.pravidla.klouzavy_prumer}-year moving average (requiring at least ${this.data.pravidla.min_let_v_okne} complete years per window).`)}</p>
      ${pozn}
    </section>`;
  }

  #vetaVyvoje() {
    const roky = this.data.roky;
    const klic = this.nastaveni.vyvoj;
    const prumer = (r) => r.reduce((s, x) => s + x[klic], 0) / r.length;
    const posledni = roky.filter((r) => r.rok > roky[roky.length - 1].rok - 10);
    const co = {
      prumer: t("ročních průměrů", "of annual means"), maximum: t("ročních maxim", "of annual maxima"),
      minimum: t("ročních minim", "of annual minima")
    }[klic];
    return t(`Průměr ${co} za posledních 10 let (${posledni[0].rok} až ${posledni[posledni.length - 1].rok}, ${posledni.length} úplných)
              činí ${this.#hodnota(prumer(posledni))}. Za celé sledované období (${roky[0].rok} až ${roky[roky.length - 1].rok}) je to ${this.#hodnota(prumer(roky))}.`,
      `The mean ${co} over the last 10 years (${posledni[0].rok} to ${posledni[posledni.length - 1].rok}, ${posledni.length} complete)
              is ${this.#hodnota(prumer(posledni))}, compared with ${this.#hodnota(prumer(roky))} over the entire period (${roky[0].rok} to ${roky[roky.length - 1].rok}).`);
  }

  #kartaExtremu(druh) {
    const v = this.data.velicina;
    const radky = this.data.extremy[druh];
    const nadpis = druh === "nejvetsi"
      ? {
        Q: t("Nejvyšší denní průtoky", "Highest daily discharges"), H: t("Nejvyšší denní vodní stavy", "Highest daily water levels"),
        T: t("Nejvyšší denní teploty vody", "Highest daily water temperatures")
      }[v]
      : {
        Q: t("Nejnižší denní průtoky", "Lowest daily discharges"), H: t("Nejnižší denní vodní stavy", "Lowest daily water levels"),
        T: t("Nejnižší denní teploty vody", "Lowest daily water temperatures")
      }[v];
    const popis = druh === "nejvetsi"
      ? t("Roční maxima denních průměrů seřazená sestupně. Okamžitý kulminační vrchol povodňové vlny bývá vyšší než denní průměr.",
        "Annual maxima of daily means sorted in descending order. Instantaneous flood peaks exceed the corresponding daily means.")
      : t("Roční minima denních průměrů seřazená vzestupně.", "Annual minima of daily means sorted in ascending order.");
    const neuplny = (r) => r.dni < this.data.pravidla.min_dnu_roku
      && !(this.data.uplnost.roky.find((u) => u.rok === r.rok)?.probiha);
    return `<section class="karta" aria-label="${nadpis}">
      <div class="karta-hlava">${ikona(druh === "nejvetsi" ? "povoden" : "sucho")}<h5>${nadpis}</h5></div>
      <div class="tabulka-obal"><table class="tabulka">
        <thead><tr><th>#</th><th class="vlevo">${t("Datum", "Date")}</th><th>${f.bezpecne(this.#jednotka)}</th></tr></thead>
        <tbody>${radky.map((r, i) => `<tr><td>${i + 1}</td><td class="vlevo">${f.datum(r.datum)}${r.overeno ? ""
      : ` <small style="color:var(--md-sys-color-on-surface-variant)">${t("provozní", "operational")}</small>`}${neuplny(r) ? " *" : ""}</td>
          <td>${f.cislo(r.hodnota, v)}</td></tr>`).join("")}</tbody>
      </table></div>
      <p class="popis t-body-sm">${popis}${radky.some(neuplny) ? " " + t("* neúplný rok.", "* incomplete year.") : ""}</p>
    </section>`;
  }

  #kartaDnu() {
    const d = this.data.dny;
    const v = this.data.velicina;
    if (v === "T") return "";
    if (this.#imgw) return this.#kartaDnuImgw();
    if (!d) {
      return `<section class="karta"><div class="karta-hlava">${ikona("povoden")}<h5>${t("Výskyt stupňů povodňové aktivity a sucha",
        "Occurrence of flood levels and drought")}</h5></div><p class="prazdna-karta">${t("Pro tuto veličinu nejsou v katalogu ČHMÚ stanoveny prahové limity.",
          "No threshold limits are defined in the CHMI catalogue for this quantity.")}</p></section>`;
    }
    const roky = d.roky;
    const spa = (r) => r.spa1 + r.spa2 + r.spa3 + r.extremni;
    const nejvicSpa = roky.reduce((a, b) => (spa(b) > spa(a) ? b : a), roky[0]);
    const nejvicSucha = roky.reduce((a, b) => (b.sucho > a.sucho ? b : a), roky[0]);
    const dni = (n) => f.pocet(n, ["den", "dny", "dní"], ["day", "days"]);
    const vety = [
      spa(nejvicSpa) ? t(`Nejvyšší počet dní s dosažením SPA: rok ${nejvicSpa.rok} (${dni(spa(nejvicSpa))}).`,
        `Highest number of days at flood levels: ${nejvicSpa.rok} (${dni(spa(nejvicSpa))}).`)
        : t("Denní průměry ve sledovaném období nedosáhly žádného stupně povodňové aktivity.", "Daily means did not reach any flood level during the observed period."),
      nejvicSucha.sucho ? t(`Nejvyšší počet dní v hydrologickém suchu: rok ${nejvicSucha.rok} (${dni(nejvicSucha.sucho)}).`,
        `Highest number of days in hydrological drought: ${nejvicSucha.rok} (${dni(nejvicSucha.sucho)}).`) : "",
    ].filter(Boolean).join(" ");
    const podle = d.spa_podle && d.spa_podle !== v
      ? t(` Na této stanici se SPA vyhlašují podle ${d.spa_podle === "Q" ? "průtoku" : "vodního stavu"}, zde jsou vyhodnoceny ze zvolené veličiny (${v === "Q" ? "průtok" : "vodní stav"}).`,
        ` Flood levels at this station are officially declared by ${d.spa_podle === "Q" ? "discharge" : "water level"}, here they are evaluated from the selected quantity (${v === "Q" ? "discharge" : "water level"}).`) : "";
    return `<section class="karta" aria-label="${t("Výskyt stupňů povodňové aktivity a sucha", "Occurrence of flood levels and drought")}">
      <div class="karta-hlava">${ikona("povoden")}<h5>${t(`Výskyt ${pojem("spa", "stupňů povodňové aktivity")} a ${pojem("sucho", "sucha")}`,
        `Occurrence of ${pojem("spa", "flood levels")} and ${pojem("sucho", "drought")}`)}</h5></div>
      <p class="veta">${vety}</p>
      <div class="graf-obal"><canvas data-graf="dny" role="img" aria-label="${t("Počet dní ve stupních povodňové aktivity a v suchu v jednotlivých letech",
      "Number of days at flood levels and in drought per year")}"></canvas></div>
      ${legendaDnu(roky, "chmu")}
      <p class="popis t-body-sm">${t(`Vyhodnoceno na základě aktuálně platných limitů z katalogu ČHMÚ a denních průměrů. Vzhledem k historickým úpravám
        limitů a vyhlazení krátkodobých kulminací v denních průměrech jsou hodnoty orientační.`, `Evaluated using current CHMI catalogue limits and daily means.
        Because threshold limits change over time and daily averaging smooths short-term peaks, the counts are indicative.`)}${podle}</p>
    </section>`;
  }

  // polské stanice: pro vodní stav výstražný/poplachový stav IMGW, pro průtok sucho pod SNQ
  #kartaDnuImgw() {
    const d = this.data.dny;
    const v = this.data.velicina;
    const nadpis = v === "Q" ? t("Výskyt hydrologického sucha", "Occurrence of hydrological drought")
      : t("Výskyt výstražného a poplachového stavu", "Occurrence of warning and alarm levels");
    const hlava = `<div class="karta-hlava">${ikona(v === "Q" ? "sucho" : "povoden")}<h5>${v === "Q"
      ? t(`Výskyt ${pojem("sucho", "hydrologického sucha")}`, `Occurrence of ${pojem("sucho", "hydrological drought")}`)
      : t(`Výskyt ${pojem("stavy_pl", "výstražného a poplachového stavu")}`, `Occurrence of ${pojem("stavy_pl", "warning and alarm levels")}`)}</h5></div>`;
    if (!d) {
      const obdobiNormalu = f.bezpecne((this.data.imgw?.obdobi_normalu ?? "1991-2020").replace(/\s*[-–]\s*/, t(" až ", " to ")));
      const proc = v === "Q"
        ? t(`Průměrné roční minimum průtoku SNQ nelze spočítat, z období ${obdobiNormalu}
            chybí alespoň ${this.data.imgw?.min_let_normalu ?? 20} let s půlročními charakteristikami IMGW.`,
          `The mean annual minimum discharge (SNQ) cannot be computed because at least ${this.data.imgw?.min_let_normalu ?? 20} years of IMGW
            half-year characteristics from ${obdobiNormalu} are missing.`)
        : t("IMGW pro tuto stanici nestanovuje výstražný ani poplachový stav.", "IMGW does not define warning or alarm levels for this station.");
      return `<section class="karta">${hlava}<p class="prazdna-karta">${proc}</p></section>`;
    }
    const roky = d.roky;
    const dni = (n) => f.pocet(n, ["den", "dny", "dní"], ["day", "days"]);
    let veta;
    let popis;
    if (v === "Q") {
      const nejvic = roky.reduce((a, b) => (b.sucho > a.sucho ? b : a), roky[0]);
      const roku = roky.filter((r) => r.sucho > 0).length;
      const obdobiSucha = f.bezpecne((d.obdobi_sucha ?? "").replace(/\s*[-–]\s*/, t(" až ", " to ")));
      veta = nejvic.sucho
        ? t(`Průtok klesl pod SNQ v ${f.pocet(roku, ["roce", "letech", "letech"], ["year", "years"])}. Nejvíce dní v suchu bylo v roce ${nejvic.rok} (${dni(nejvic.sucho)}).`,
          `Discharge fell below SNQ in ${f.pocet(roku, ["roce", "letech", "letech"], ["year", "years"])}. The most days in drought were in ${nejvic.rok} (${dni(nejvic.sucho)}).`)
        : t("Denní průměrný průtok ve sledovaném období neklesl pod SNQ.", "The daily mean discharge did not fall below SNQ during the observed period.");
      popis = t(`Sucho znamená denní průměrný průtok pod ${pojem("snq", "SNQ")} (${this.#hodnota(d.limity.sucho)}), tedy pod průměrem ročních minim průtoku
          za období ${obdobiSucha} podle půlročních charakteristik IMGW. IMGW vydává výstrahu před hydrologickým suchem
          až po nejméně 10 dnech pod SNQ, zde je vyhodnocován každý den zvlášť.`,
        `Drought means a daily mean discharge below ${pojem("snq", "SNQ")} (${this.#hodnota(d.limity.sucho)}), the mean of annual minimum discharges over
          ${obdobiSucha} from the IMGW half-year characteristics. IMGW issues a hydrological drought warning only after at least
          10 days below SNQ, here every day is evaluated separately.`);
    } else {
      const zvysene = (r) => r.pl_vystrazny + r.pl_poplachovy;
      const nejvic = roky.reduce((a, b) => (zvysene(b) > zvysene(a) ? b : a), roky[0]);
      veta = zvysene(nejvic)
        ? t(`Nejvyšší počet dní s výstražným nebo poplachovým stavem: rok ${nejvic.rok} (${dni(zvysene(nejvic))}${nejvic.pl_poplachovy
          ? `, z toho ${dni(nejvic.pl_poplachovy)} v poplachovém stavu` : ""}).`,
        `Highest number of days at the warning or alarm level: ${nejvic.rok} (${dni(zvysene(nejvic))}${nejvic.pl_poplachovy
          ? `, of which ${dni(nejvic.pl_poplachovy)} at the alarm level` : ""}).`)
        : t("Denní průměry ve sledovaném období nedosáhly výstražného stavu.", "Daily means did not reach the warning level during the observed period.");
      const limity = [d.limity.vystrazny !== null && t(`výstražný ${f.cislo(d.limity.vystrazny, "H")} cm`, `warning ${f.cislo(d.limity.vystrazny, "H")} cm`),
        d.limity.poplachovy !== null && t(`poplachový ${f.cislo(d.limity.poplachovy, "H")} cm`, `alarm ${f.cislo(d.limity.poplachovy, "H")} cm`)]
        .filter(Boolean).join(", ");
      popis = t(`Vyhodnoceno z denních průměrů vodního stavu a současných limitů z API IMGW (${limity}). Limity se v čase mění a denní průměr
          vyhlazuje krátkodobé kulminace, počty jsou proto orientační.`,
        `Evaluated using daily mean water levels and the current thresholds from the IMGW API (${limity}). Thresholds change over time and
          daily averaging smooths short-term peaks, so the counts are indicative.`);
    }
    return `<section class="karta" aria-label="${nadpis}">
      ${hlava}
      <p class="veta">${veta}</p>
      <div class="graf-obal"><canvas data-graf="dny" role="img" aria-label="${nadpis}"></canvas></div>
      ${legendaDnu(roky, "imgw")}
      <p class="popis t-body-sm">${popis}</p>
    </section>`;
  }

  // roční extrémy hydrologických let z IMGW charakteristik (okamžité hodnoty zachycují kulminace)
  #kartaExtremuImgw(druh) {
    const v = this.data.velicina;
    const klic = druh === "nejvetsi" ? "maximum" : "minimum";
    const roky = (this.data.imgw?.rocni ?? []).filter((r) => r[klic] !== null && r[klic] !== undefined);
    if (!roky.length) return "";
    const serazene = [...roky].sort((a, b) => (druh === "nejvetsi" ? b[klic] - a[klic] : a[klic] - b[klic]) || a.rok - b.rok).slice(0, 10);
    const nadpis = druh === "nejvetsi"
      ? {
        Q: t("Nejvyšší kulminační průtoky (IMGW)", "Highest peak discharges (IMGW)"),
        H: t("Nejvyšší kulminační vodní stavy (IMGW)", "Highest peak water levels (IMGW)"),
        T: t("Nejvyšší teploty vody (IMGW)", "Highest water temperatures (IMGW)"),
      }[v]
      : {
        Q: t("Nejnižší průtoky (IMGW)", "Lowest discharges (IMGW)"), H: t("Nejnižší vodní stavy (IMGW)", "Lowest water levels (IMGW)"),
        T: t("Nejnižší teploty vody (IMGW)", "Lowest water temperatures (IMGW)"),
      }[v];
    const uplny = druh === "nejvetsi" ? "uplny_maximum" : "uplny_minimum";
    const kdy = druh === "nejvetsi" ? "maximum_od" : "minimum_od";
    const vicekrat = (r) => (druh === "nejvetsi" && r.maximum_vyskytu > 1 ? ` <small>(${r.maximum_vyskytu}×)</small>` : "");
    const radky = serazene.map((r, i) => `<tr><td>${i + 1}</td>
      <td class="vlevo">${f.bezpecne(f.datumVyskytu({ datum: r[kdy], rok: r.rok }))}${vicekrat(r)}${r[uplny] ? "" : " *"}</td>
      <td>${f.cislo(r[klic], v)}</td></tr>`).join("");
    const poznamky = [
      druh === "nejvetsi"
        ? t(`Roční maxima ${pojem("hydrologicky_rok", "hydrologických let")} (listopad až říjen) z půlročních charakteristik IMGW. Na rozdíl od denních
          průměrů zachycují i krátkodobý vrchol, tedy ${pojem("kulminace", "kulminaci")} povodňové vlny.`,
        `Annual maxima of ${pojem("hydrologicky_rok", "hydrological years")} (November to October) from the IMGW half-year characteristics. Unlike daily
          means, they capture the short ${pojem("kulminace", "peak")} of a flood wave.`)
        : t(`Roční minima ${pojem("hydrologicky_rok", "hydrologických let")} (listopad až říjen) z půlročních charakteristik IMGW.`,
          `Annual minima of ${pojem("hydrologicky_rok", "hydrological years")} (November to October) from the IMGW half-year characteristics.`),
      serazene.some((r) => druh === "nejvetsi" && r.maximum_vyskytu > 1)
        ? t("Číslo v závorce udává četnost výskytu dané hodnoty v roce, uvedeno je datum prvního výskytu.",
          "The number in brackets indicates how many times the value occurred in that year, with the first date shown.") : "",
      serazene.some((r) => !r[uplny]) ? t("* data jen za jeden půlrok.", "* data for one half-year only.") : "",
    ].filter(Boolean).join(" ");
    return `<section class="karta" aria-label="${nadpis}">
      <div class="karta-hlava">${ikona(druh === "nejvetsi" ? "povoden" : "sucho")}<h5>${nadpis}</h5></div>
      <div class="tabulka-obal"><table class="tabulka">
        <thead><tr><th>#</th><th class="vlevo">${t("Datum", "Date")}</th><th>${f.bezpecne(this.#jednotka)}</th></tr></thead>
        <tbody>${radky}</tbody>
      </table></div>
      <p class="popis t-body-sm">${poznamky}</p>
    </section>`;
  }

  // ledové jevy po zimách a průměry po desetiletích (zimy bez záznamu počítáme jako bez ledu)
  #kartaLedu() {
    const i = this.data.imgw;
    if (!i?.zimy?.some((z) => z.dni_ledu > 0)) return "";
    const overene = this.data.uplnost.roky.filter((r) => r.overenych > 0);
    const zimy = doplnZimy(i.zimy, null, overene.length ? overene[overene.length - 1].rok : null);
    const [prvni, posledni] = [zimy[0].rok, zimy[zimy.length - 1].rok];
    // průměr dní za zimu: celé číslo skloňujeme, desetinné má v češtině 2. pád ("0,2 dne")
    const dni = (n) => {
      const zaokrouhleno = n >= 10 ? Math.round(n) : Math.round(n * 10) / 10;
      return Number.isInteger(zaokrouhleno) ? f.pocet(zaokrouhleno, ["den", "dny", "dní"], ["day", "days"])
        : t(`${f.cislo(zaokrouhleno)} dne`, `${f.cislo(zaokrouhleno)} days`);
    };
    const desetileti = desetiletiZim(prvni, posledni).map(([z, k]) => {
      const vyber = zimy.filter((x) => x.rok >= z && x.rok <= k);
      return { od: z, do: k, prumer: prumerDniLedu(zimy, z, k), sLedem: vyber.filter((x) => x.dni_ledu > 0).length, zim: vyber.length };
    });
    const zaklad = desetileti.find((x) => x.zim >= 5);
    const konec = [...desetileti].reverse().find((x) => x.zim >= 5);
    const srovnani = zaklad && konec && zaklad !== konec
      ? t(`V zimách ${nazevZimy(zaklad.od)} až ${nazevZimy(zaklad.do)} byl led v průměru ${dni(zaklad.prumer)} za zimu,
          v zimách ${nazevZimy(konec.od)} až ${nazevZimy(konec.do)} ${dni(konec.prumer)}.`,
        `In the winters ${nazevZimy(zaklad.od)} to ${nazevZimy(zaklad.do)} there was ice on ${dni(zaklad.prumer)} per winter on average,
          in ${nazevZimy(konec.od)} to ${nazevZimy(konec.do)} on ${dni(konec.prumer)}.`) : "";
    const sLedem = zimy.filter((z) => z.dni_ledu > 0).length;
    return `<section class="karta karta-ledu-analyza" aria-label="${t("Ledové jevy", "Ice phenomena")}">
      <div class="karta-hlava">${ikona("led")}<h5>${t("Ledové jevy v jednotlivých zimách", "Ice phenomena per winter")}</h5></div>
      <p class="veta">${t(`IMGW zaznamenal ledové jevy v ${f.pocet(sLedem, ["zimě", "zimách", "zimách"], ["winter", "winters"])} z ${zimy.length}
        (${nazevZimy(prvni)} až ${nazevZimy(posledni)}).`, `IMGW recorded ice in ${sLedem} of ${zimy.length} winters (${nazevZimy(prvni)} to
        ${nazevZimy(posledni)}).`)} ${srovnani}</p>
      <div class="graf-obal"><canvas data-graf="zimy" role="img" aria-label="${t("Počet dní s ledovými jevy v jednotlivých zimách",
        "Number of days with ice phenomena per winter")}"></canvas></div>
      <div class="graf-legenda t-body-sm">${legendaLedu()}</div>
      <div class="tabulka-obal"><table class="tabulka">
        <thead><tr><th class="vlevo">${t("Zimy", "Winters")}</th><th>${t("Průměr dní s ledem", "Mean days with ice")}</th>
          <th>${t("Zim s ledem", "Winters with ice")}</th></tr></thead>
        <tbody>${desetileti.map((x) => `<tr><td class="vlevo">${nazevZimy(x.od)} ${t("až", "to")} ${nazevZimy(x.do)}</td>
          <td>${f.cislo(Math.round(x.prumer * 10) / 10)}</td><td>${x.sLedem} / ${x.zim}</td></tr>`).join("")}</tbody>
      </table></div>
      <p class="popis t-body-sm">${t(`Rok pod sloupci označuje ${pojem("hydrologicky_rok", "hydrologický rok")}, například zima 2009/10 spadá do roku 2010. Zimy bez záznamu IMGW jsou uvažovány jako zimy bez výskytu ledu. Řada začíná první zimou se záznamem a končí posledním rokem ověřených denních dat. Detailní kalendář jednotlivých zim je dostupný v detailu stanice.`,
      `Years below the bars denote ${pojem("hydrologicky_rok", "hydrological years")}, for example winter 2009/10 belongs to 2010. Winters without an IMGW record are treated as ice-free. The series starts with the first winter on record and ends with the last year of verified daily data. Detailed calendars of individual winters are available in the station detail.`)}</p>
    </section>`;
  }

  #metoda() {
    const p = this.data.pravidla;
    const zdroje = new Set(this.#zdroje());
    if (this.#imgw) zdroje.add("imgw"); else zdroje.add("chmu");
    const castiZdroju = [];
    if (zdroje.has("chmu")) {
      castiZdroju.push(t("Český hydrometeorologický ústav (ČHMÚ), licence CC BY 4.0",
        "Czech Hydrometeorological Institute (CHMI), licence CC BY 4.0"));
    }
    let atribuceImgw = "";
    if (zdroje.has("imgw")) {
      castiZdroju.push(t('Instytut Meteorologii i Gospodarki Wodnej (IMGW-PIB), <a href="https://danepubliczne.imgw.pl/">danepubliczne.imgw.pl</a>',
        'Institute of Meteorology and Water Management (IMGW-PIB), <a href="https://danepubliczne.imgw.pl/">danepubliczne.imgw.pl</a>'));
      const vety = this.info?.imgw?.atribuce?.length ? this.info.imgw.atribuce : [
        "Źródłem pochodzenia danych jest Instytut Meteorologii i Gospodarki Wodnej – Państwowy Instytut Badawczy.",
        "Dane Instytutu Meteorologii i Gospodarki Wodnej – Państwowego Instytutu Badawczego zostały przetworzone.",
      ];
      atribuceImgw = ` <span lang="pl">${vety.map((veta) => f.bezpecne(veta)).join(" ")}</span>`;
    }
    const zdrojText = `${castiZdroju.length > 1 ? t("Zdroje dat", "Data sources") : t("Zdroj dat", "Data source")}: ${castiZdroju.join("; ")}.${atribuceImgw}`;
    if (this.#imgw) {
      return `<p class="zdroj">${t(`Metodika: Veškeré výpočty vycházejí z denních průměrů (UTC). Přednost mají ověřená denní data z archivu IMGW.
        V obdobích bez nich jsou doplněna průměry z provozních měření. Charakteristiky, kulminace a ledové jevy pocházejí z archivu IMGW a jsou
        uvedeny po hydrologických letech (listopad až říjen). Měsíční průměr se vyhodnocuje při alespoň ${p.min_dnu_mesice} dnech s daty,
        roční charakteristiky při alespoň ${p.min_dnu_roku} dnech.`,
      `Methodology: All calculations are based on daily means (UTC). Verified daily data from the IMGW archive take precedence. Missing periods
        are supplemented by daily means of operational measurements. Characteristics, peaks and ice phenomena come from the IMGW archive and are
        given by hydrological years (November to October). Monthly means require at least ${p.min_dnu_mesice} days with data, and annual statistics
        at least ${p.min_dnu_roku} days.`)} ${zdrojText}</p>`;
    }
    return `<p class="zdroj">${t(`Metodika: Veškeré výpočty vycházejí z denních průměrů (UTC). Přednost mají ověřená data ČHMÚ (sekce historical).
      V obdobích bez ověřených dat jsou doplněna průměry z provozních měření. Měsíční průměr se vyhodnocuje při alespoň ${p.min_dnu_mesice} dnech s daty,
      roční charakteristiky při alespoň ${p.min_dnu_roku} dnech.`,
      `Methodology: All calculations are based on daily means (UTC). Verified CHMI data (historical archive) take precedence.
      Missing periods are supplemented by daily means of operational measurements. Monthly means require at least ${p.min_dnu_mesice} days with data,
      and annual statistics at least ${p.min_dnu_roku} days.`)} ${zdrojText}</p>`;
  }

  // místo pro kartu je na stránce jen po vykreslení, při dalších změnách už v ní karta je
  #vlozSrovnani() {
    this.prvek.querySelector(".misto-srovnani")?.replaceWith(this.srovnani.prvek);
    if (!this.prvek.contains(this.srovnani.prvek)) {
      this.srovnani.odpoj();
      return;
    }
    this.srovnani.zobraz({ prvky: this.prvky, info: this.info, stanice: this.id, data: this.data, jednotka: this.#jednotka,
      nastaveni: this.nastaveni });
  }

  // Grafy

  #napojGrafy() {
    const d = this.data;
    if (!d || d instanceof Error || !d.dni) return;
    const platno = (jmeno) => this.prvek.querySelector(`canvas[data-graf="${jmeno}"]`);
    const jednotka = this.#jednotka;
    if (platno("uplnost")) this.grafy.push(grafUplnosti(platno("uplnost"), d.uplnost.roky));
    if (platno("mesice")) {
      this.grafy.push(grafMesicu(platno("mesice"), d.mesice.mesice, {
        velicina: d.velicina, jednotka, rok: d.mesice.rok,
        pasmo: d.mesice.pasmo
      }));
    }
    if (platno("dny")) this.grafy.push(grafDnu(platno("dny"), d.dny.roky, d.dny.druh ?? "chmu"));
    if (platno("zimy")) {
      const overene = d.uplnost.roky.filter((r) => r.overenych > 0);
      this.grafy.push(grafZim(platno("zimy"), doplnZimy(d.imgw.zimy, null, overene.length ? overene[overene.length - 1].rok : null)));
    }
    this.#vykresliVyvoj();
  }

  #vykresliVyvoj() {
    const karta = this.prvek.querySelector(".karta-vyvoje");
    if (!karta) return;
    const klic = this.nastaveni.vyvoj;
    for (const b of karta.querySelectorAll("button[data-vyvoj]")) b.setAttribute("aria-pressed", String(b.dataset.vyvoj === klic));
    const platno = karta.querySelector('canvas[data-graf="vyvoj"]');
    if (!platno) return;
    const veta = karta.querySelector(".veta-vyvoje");
    if (veta) veta.textContent = this.#vetaVyvoje().replace(/\s+/g, " ");
    this.grafVyvoje?.znic();
    this.grafy = this.grafy.filter((g) => g !== this.grafVyvoje);
    this.grafVyvoje = grafRoku(platno, this.data.roky, { velicina: this.data.velicina, jednotka: this.#jednotka, klic });
    this.grafy.push(this.grafVyvoje);
    const barva = { prumer: "hsl(from var(--md-sys-color-primary) h s l / 45%)", maximum: "var(--stav-spa2)", minimum: "var(--stav-sucho)" }[klic];
    const nazev = {
      prumer: t("roční průměr", "annual mean"), maximum: t("roční maximum (denní průměr)", "annual maximum (daily mean)"),
      minimum: t("roční minimum (denní průměr)", "annual minimum (daily mean)")
    }[klic];
    karta.querySelector(".legenda-vyvoje").innerHTML = `<span><b style="color:${barva}">■</b> ${nazev}</span>
      <span><b style="color:var(--md-sys-color-primary)">━</b> ${pojem("klouzavy", t("10letý klouzavý průměr", "10-year moving average"))}</span>`;
  }
}

// legenda jen pro řady s daty a od dvou řad výš (jedna se popíše sama)
export function legendaDnu(roky, druh) {
  const rady = radyDnu(druh).filter(([kod]) => roky.some((r) => r[kod] > 0));
  if (rady.length < 2) return "";
  return `<div class="graf-legenda t-body-sm">${rady.map(([, popis, promenna]) =>
    `<span><b style="color:var(${promenna})">■</b> ${f.bezpecne(popis)}</span>`).join("")}</div>`;
}
