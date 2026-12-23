// Záložka Analýza: dlouhodobá data stanice (úplnost, měsíce, roky, extrémy, SPA/sucho, u polských stanic
// i charakteristiky a ledové jevy IMGW, srovnání) a přehled aktuálního průtoku v povodí v Česku i v Polsku.

import { api, ChybaApi } from "./api.js";
import * as f from "./format.js";
import { MESICE, MESICE_EN, grafDnu, grafMesicu, grafRoku, grafSrovnani, grafUplnosti, radyDnu } from "./graf.js";
import { ikona } from "./ikony.js";
import { anglicky, locale, t } from "./jazyk.js";
import { desetiletiZim, doplnZimy, grafZim, legendaLedu, nazevZimy, prumerDniLedu } from "./led.js";

export const VYCHOZI_ANALYZY = { velicina: null, vyvoj: "prumer", srovnani: null, obdobi: "12m", km2: false };
const ZAVER = "294000"; // Bohumín, výchozí když v adrese nic není
const VELICINY = ["Q", "H", "T"];

// Třídy průtoku proti dlouhodobému průměru (100 % = obvyklý)
const TRIDY = [[50, "velmi-malo"], [80, "malo"], [120, "obvykle"], [200, "vice"], [Infinity, "mnohem-vice"]];
export function tridaProcent(procent) {
  if (procent === null || procent === undefined) return "bez-dat";
  return TRIDY.find(([mez]) => procent < mez)[1];
}
const popisTridy = (trida) => ({
  "velmi-malo": t("< 50\u00a0% dlouhodobého průměru", "< 50% of long-term mean"),
  malo: t("50–80\u00a0% dlouhodobého průměru", "50–80% of long-term mean"),
  obvykle: t("normální průtok (80–120\u00a0%)", "normal discharge (80–120%)"),
  vice: t("120–200\u00a0% dlouhodobého průměru", "120–200% of long-term mean"),
  "mnohem-vice": t("> 200\u00a0% dlouhodobého průměru", "> 200% of long-term mean"),
  "bez-dat": t("chybí data nebo dlouhodobý průměr", "missing data or long-term mean"),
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

export function procento(cislo) {
  const n = f.cislo(Math.round(cislo), null);
  return t(`${n}\u00a0%`, `${n}%`);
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
    this.povodi = null;   // { chmu, imgw } podle poskytovatelů, null = načítá se, Error = chyba
    this.obrysy = null;   // { chmu, imgw } obrysy povodí pro SVG mapu (polské jen když existuje vygenerovaný soubor)
    this.uzemi = "vse";   // co ukazuje karta povodí: "vse", "chmu" nebo "imgw"
    this.srovnani = null; // { klic, serie } nebo { klic, chyba }
    this.grafy = [];
    this.grafSrovnani = null;

    prvek.addEventListener("click", (u) => this.#klik(u));
    prvek.addEventListener("keydown", (u) => {
      const bod = u.target.closest(".stanice-bod");
      if (bod && (u.key === "Enter" || u.key === " ")) {
        u.preventDefault();
        this.#vyberStanici(bod.dataset.stanice);
      }
    });
    prvek.addEventListener("change", (u) => {
      if (u.target.matches("[data-pole=srovnani]")) this.#zmen({ srovnani: u.target.value || null });
      else if (u.target.matches("[data-pole=obdobi]")) this.#zmen({ obdobi: u.target.value });
      else if (u.target.matches("[data-pole=km2]")) this.#zmen({ km2: u.target.checked });
    });
  }

  nastavStanice(prvky, info) {
    this.prvky = prvky;
    this.info = info;
  }

  vychoziStanice() {
    return (this.prvky.find((p) => p.properties.dbc === ZAVER) ?? this.prvky[0])?.id ?? null;
  }

  async otevri(id, nastaveni = {}) {
    const minule = { id: this.id, ...this.nastaveni };
    this.id = id ?? this.vychoziStanice();
    this.nastaveni = { ...VYCHOZI_ANALYZY, ...nastaveni };
    const novaData = !this.data || minule.id !== this.id || (this.nastaveni.velicina && this.nastaveni.velicina !== this.data.velicina);
    if (novaData) this.data = null;
    this.#vykresli();
    await Promise.all([this.povodi ? null : this.#nactiPovodi(), novaData ? this.#nactiAnalyzu() : this.#nactiSrovnani()]);
  }

  preloz() {
    if (this.id) this.#vykresli();
  }

  // Při periodické obnově stačí přenačíst povodí, dlouhé řady se mění jen po dnech.
  async obnov() {
    if (!this.id) return;
    await this.#nactiPovodi();
  }

  // Načítání

  // poskytovatelé, jejichž stanice jsou v databázi (bez stanic se chováme jako dřív, jen ČHMÚ)
  #zdroje() {
    const zdroje = ["chmu", "imgw"].filter((z) => this.prvky.some((p) => (p.properties.zdroj ?? "chmu") === z));
    return zdroje.length ? zdroje : ["chmu"];
  }

  async #nactiPovodi() {
    const zdroje = this.#zdroje();
    try {
      const [obrysy, ...odpovedi] = await Promise.all([this.obrysy ?? nactiObrysy(), ...zdroje.map((z) => api.povodi(30, z))]);
      this.obrysy = obrysy;
      this.povodi = Object.fromEntries(zdroje.map((z, i) => [z, odpovedi[i]]));
    } catch (chyba) {
      this.povodi = chyba;
    }
    this.#vyplnPovodi();
  }

  async #nactiAnalyzu(posun) {
    this.prerusit?.abort();
    this.prerusit = new AbortController();
    const id = this.id;
    try {
      const data = await api.analyza(id, this.nastaveni.velicina, this.prerusit.signal);
      if (id !== this.id) return;
      this.data = data;
      this.nastaveni.velicina = data.velicina;
    } catch (chyba) {
      if (chyba.name === "AbortError") return;
      this.data = chyba;
    }
    this.#vykresli({ posun });
    await this.#nactiSrovnani();
  }

  async #nactiSrovnani() {
    const n = this.nastaveni;
    if (!n.srovnani || !(this.data && !(this.data instanceof Error) && this.data.dni)) {
      this.srovnani = null;
      this.#vyplnSrovnani();
      return;
    }
    const { od, do: doDne } = this.#obdobiSrovnani();
    const klic = `${this.id}|${n.srovnani}|${this.data.velicina}|${od}|${doDne}`;
    if (this.srovnani?.klic === klic) {
      this.#vyplnSrovnani();
      return;
    }
    this.srovnani = null;
    this.#vyplnSrovnani();
    try {
      const parametry = { velicina: this.data.velicina, krok: "den", od, do: doDne };
      const serie = await Promise.all([this.id, n.srovnani].map((id) => api.rada(id, parametry)));
      this.srovnani = { klic, serie };
    } catch (chyba) {
      this.srovnani = { klic, chyba };
    }
    this.#vyplnSrovnani();
  }

  #obdobiSrovnani() {
    const n = this.nastaveni;
    if (/^\d{4}$/.test(n.obdobi)) return { od: `${n.obdobi}-01-01`, do: `${n.obdobi}-12-31` };
    const konec = new Date(`${this.data.do}T12:00:00Z`);
    const zacatek = new Date(konec.getTime() - 364 * 864e5);
    return { od: zacatek.toISOString().slice(0, 10), do: this.data.do };
  }

  // Ovládání

  #klik(u) {
    const cil = u.target;
    const stanice = cil.closest("[data-stanice]");
    if (stanice) {
      this.#vyberStanici(stanice.dataset.stanice);
      return;
    }
    const velicina = cil.closest("button[data-velicina]");
    if (velicina) {
      this.#zmen({ velicina: velicina.dataset.velicina });
      return;
    }
    const vyvoj = cil.closest("button[data-vyvoj]");
    if (vyvoj) {
      this.#zmen({ vyvoj: vyvoj.dataset.vyvoj });
      return;
    }
    const uzemi = cil.closest("button[data-uzemi]");
    if (uzemi) {
      this.uzemi = uzemi.dataset.uzemi;
      this.#vyplnPovodi();
      this.prvek.querySelector(`button[data-uzemi="${this.uzemi}"]`)?.focus();
      return;
    }
    const akce = cil.closest("[data-akce]")?.dataset.akce;
    if (akce === "hledat") this.priHledani();
    else if (akce === "mapa") this.priVyberuNaMape(this.id);
  }

  #vyberStanici(id) {
    if (id === this.id) return;
    this.priZmene(id, { ...this.nastaveni, velicina: null, srovnani: this.nastaveni.srovnani === id ? null : this.nastaveni.srovnani },
      { nova: true });
  }

  #zmen(zmena) {
    const n = { ...this.nastaveni, ...zmena };
    this.priZmene(this.id, n, { nova: false });
    const jinaVelicina = zmena.velicina && zmena.velicina !== this.data?.velicina;
    this.nastaveni = n;
    if (jinaVelicina) {
      const posun = this.prvek.closest(".stranka")?.scrollTop;
      const minVyskaKaret = this.prvek.querySelector(".analyza-karty")?.offsetHeight ?? 0;
      this.data = null;
      this.srovnani = null;
      this.#vykresli({ posun, minVyskaKaret });
      this.#nactiAnalyzu(posun);
    } else if ("vyvoj" in zmena) {
      this.#vykresliVyvoj();
    } else {
      this.#nactiSrovnani();
    }
  }

  // Vykreslení

  #znic() {
    for (const graf of this.grafy) graf.znic();
    this.grafy = [];
    this.grafSrovnani?.znic();
    this.grafSrovnani = null;
  }

  #vykresli({ posun, minVyskaKaret = 0 } = {}) {
    const stranka = this.prvek.closest(".stranka");
    if (posun === undefined) posun = stranka?.scrollTop;
    this.#znic();
    const s = this.prvky.find((p) => p.id === this.id)?.properties;
    const nazev = s ? s.nazev : this.id;
    const stylKaret = minVyskaKaret ? ` style="min-height:${minVyskaKaret}px"` : "";
    this.prvek.innerHTML = `
      <div class="stranka-hlava">
        <h2>${t("Analýza", "Analysis")}</h2>
        <p>${t("Analýza dlouhodobých hydrologických řad: úplnost měření, základní statistické charakteristiky, sezónní chod, meziroční vývoj a výskyt extrémů.",
      "Analysis of long-term hydrological series: data completeness, descriptive statistics, seasonal regime, interannual variability, and extremes.")}</p>
      </div>
      <section class="karta siroka karta-povodi" aria-label="${t("Průtok v povodí", "Discharge in the basin")}">
        <div class="karta-hlava">${ikona("vlny")}<h3>${t("Průtok v povodí za posledních 30 dní oproti dlouhodobému normálu",
        "Basin discharge over the last 30 days relative to the long-term normal")}</h3></div>
        <div class="obsah"></div>
      </section>
      <div class="vyber-stanice">
        <span class="popisek">${t("Stanice", "Station")}</span>
        <button type="button" class="stanice-tlacitko ripple focus-ring-outer" data-akce="hledat"
                title="${t("Vybrat jinou stanici", "Choose another station")}">${ikona("hledat")}
          <span>${f.bezpecne(nazev ?? "–")}${s?.tok ? ` <small>${f.bezpecne(s.tok)}</small>` : ""}</span></button>
        ${this.#tlacitkaVeliciny()}
        <span class="mezera"></span>
        <button type="button" class="btn btn-text btn-sm ripple focus-ring-outer" data-akce="mapa">${ikona("mapa")}${t("Na mapě", "On the map")}</button>
      </div>
      <div class="mrizka analyza-karty"${stylKaret}>${this.#karty()}</div>`;
    this.#vyplnPovodi();
    this.#napojGrafy();
    this.#vyplnSrovnani();
    if (stranka && posun !== undefined) stranka.scrollTop = posun;
  }

  #tlacitkaVeliciny() {
    const d = this.data;
    const mozne = d && !(d instanceof Error) ? d.veliciny : [];
    if (mozne.length < 2) return "";
    return `<div class="skupina mala" role="group" aria-label="${t("Veličina", "Quantity")}">
      ${VELICINY.filter((v) => mozne.includes(v)).map((v) => `<button type="button" data-velicina="${v}"
        aria-pressed="${v === d.velicina}">${f.bezpecne(f.nazevVeliciny(v))}</button>`).join("")}</div>`;
  }

  #karty() {
    const d = this.data;
    if (d === null) {
      return `<section class="karta siroka analyza-nacitani"><div class="nacitani-blok"><div class="nacitani"></div>
        ${t("Probíhá výpočet z denních dat…", "Computing statistics from daily data…")}</div></section>`;
    }
    if (d instanceof Error) {
      const text = d instanceof ChybaApi && d.kod === 404 ? t("Požadovaná stanice nebyla v databázi nalezena.", "The requested station was not found in the database.")
        : d.message;
      return `<section class="karta siroka"><div class="upozorneni">${ikona("chyba")}<p>${f.bezpecne(text)}</p></div></section>`;
    }
    if (!d.dni) {
      return `<section class="karta siroka"><p class="prazdna-karta">${t(`Pro veličinu ${f.nazevVeliciny(d.velicina).toLowerCase()} nejsou u této stanice k dispozici žádná data.`,
        `No ${f.nazevVeliciny(d.velicina).toLowerCase()} data are available for this station.`)}</p></section>`;
    }
    return [this.#kartaUplnosti(), this.#kartaCisel(), this.#kartaMesicu(), this.#kartaVyvoje(),
    this.#kartaExtremu("nejvetsi"), this.#kartaExtremu("nejmensi"), this.#kartaExtremuImgw("nejvetsi"),
    this.#kartaExtremuImgw("nejmensi"), this.#kartaDnu(), this.#kartaLedu(), this.#kartaSrovnani(), this.#metoda()].join("");
  }

  get #imgw() {
    return this.data?.zdroj === "imgw";
  }

  get #jednotka() {
    return f.jednotka(this.data.jednotka ?? { H: "cm", Q: "m3/s", T: "°C" }[this.data.velicina]);
  }

  #hodnota(cislo) {
    return `${f.cislo(cislo, this.data.velicina)}\u00a0${this.#jednotka}`;   // číslo a jednotku nerozdělí zalomení
  }

  // Povodí

  #vyplnPovodi() {
    const misto = this.prvek.querySelector(".karta-povodi .obsah");
    if (!misto) return;
    const stranka = this.prvek.closest(".stranka");
    const posun = stranka?.scrollTop;
    const p = this.povodi;
    if (p === null) {
      misto.innerHTML = '<div class="nacitani-blok"><div class="nacitani"></div></div>';
      return;
    }
    if (p instanceof Error) {
      misto.innerHTML = `<p class="prazdna-karta">${f.bezpecne(p.message)}</p>`;
      return;
    }
    const zdroje = Object.keys(p);
    if (this.uzemi !== "vse" && !zdroje.includes(this.uzemi)) this.uzemi = "vse";
    const vybrane = this.uzemi === "vse" ? zdroje : [this.uzemi];
    const obe = vybrane.length > 1;
    // stanice, které průtok vůbec neměří (nemají data ani dlouhodobý průměr), do karty nepatří
    const stanice = vybrane.flatMap((z) => p[z].stanice.map((s) => ({ ...s, zdroj: z })))
      .filter((s) => s.prumer !== null || s.normal !== null);
    const sDaty = stanice.filter((s) => s.procent !== null);
    const prepinac = zdroje.length > 1 ? `<div class="skupina mala" role="group" aria-label="${t("Území", "Area")}">
      ${[["vse", t("Celé povodí", "Whole basin")], ["chmu", t("Česko", "Czechia")], ["imgw", t("Polsko", "Poland")]]
        .map(([kod, popis]) => `<button type="button" data-uzemi="${kod}" aria-pressed="${kod === this.uzemi}">${popis}</button>`)
        .join("")}</div>` : "";
    if (!sDaty.length) {
      misto.innerHTML = `${prepinac}<p class="prazdna-karta">${t("Pro vyhodnocení chybí aktuální průtoky nebo dlouhodobé měsíční průměry.",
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
      this.#vetaMedianu(sDaty, obe, zdroje.length > 1 ? this.uzemi : "vse"),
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
      ${prepinac}
      <p class="veta">${veta}</p>
      <div class="povodi-obsah">
        <div class="mapa-povodi${obe ? " cele" : ""}">${this.#svgPovodi(stanice, vybrane)}</div>
        <div class="povodi-seznamy">
          ${serazene.length <= 8
        ? `<h4>${t("Seřazeno podle relativního průtoku", "Sorted by relative discharge")}</h4><ol>${serazene.map(polozka).join("")}</ol>`
        : `<h4>${t("Nejnižší relativní průtok", "Lowest relative discharge")}</h4><ol>${serazene.slice(0, 4).map(polozka).join("")}</ol>
               <h4>${t("Nejvyšší relativní průtok", "Highest relative discharge")}</h4><ol>${serazene.slice(-4).reverse().map(polozka).join("")}</ol>`}
          <ul class="legenda-trid">${[...TRIDY.map(([, tr]) => tr), "bez-dat"].map((tr) => `
            <li class="trida-${tr}"><span class="tecka${tr === "bez-dat" ? " bez-dat" : ""}"></span>${popisTridy(tr)}</li>`).join("")}</ul>
        </div>
      </div>
      <p class="popis t-body-sm">${this.#popisPovodi(p, vybrane)}</p>`;
    if (stranka && posun !== undefined) stranka.scrollTop = posun;
  }

  // uzemi: "vse", nebo země vybraná přepínačem (pak mluvíme o její části povodí)
  #vetaMedianu(sDaty, obe, uzemi) {
    if (!obe) {
      const stred = procento(median(sDaty.map((s) => s.procent)));
      if (uzemi === "chmu") {
        return t(`Medián relativního průtoku v české části povodí dosahuje ${stred} dlouhodobého průměru.`,
          `The median relative discharge in the Czech part of the basin is ${stred} of the long-term mean.`);
      }
      if (uzemi === "imgw") {
        return t(`Medián relativního průtoku v polské části povodí dosahuje ${stred} dlouhodobého průměru.`,
          `The median relative discharge in the Polish part of the basin is ${stred} of the long-term mean.`);
      }
      return t(`Medián relativního průtoku v povodí dosahuje ${stred} dlouhodobého průměru.`,
        `The median relative discharge across the basin is ${stred} of the long-term mean.`);
    }
    const [cz, pl] = ["chmu", "imgw"].map((z) => median(sDaty.filter((s) => s.zdroj === z).map((s) => s.procent)));
    if (cz !== null && pl !== null) {
      return t(`Medián relativního průtoku dosahuje na českých stanicích ${procento(cz)} a na polských ${procento(pl)} dlouhodobého průměru.`,
        `The median relative discharge is ${procento(cz)} of the long-term mean at Czech stations and ${procento(pl)} at Polish stations.`);
    }
    return cz !== null
      ? t(`Medián relativního průtoku na českých stanicích dosahuje ${procento(cz)} dlouhodobého průměru.`,
        `The median relative discharge at Czech stations is ${procento(cz)} of the long-term mean.`)
      : t(`Medián relativního průtoku na polských stanicích dosahuje ${procento(pl)} dlouhodobého průměru.`,
        `The median relative discharge at Polish stations is ${procento(pl)} of the long-term mean.`);
  }

  #popisPovodi(p, vybrane) {
    const prvni = p[vybrane[0]];
    const obdobi = (z) => f.bezpecne((p[z]?.obdobi_normalu ?? "").replace(/\s*-\s*/, "–"));
    const rozsah = `${f.datum(prvni.od)}–${f.datum(prvni.do)}`;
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

  // Zjednodušená SVG mapa bez podkladu; délku krátíme cos(šířky), jinak by bylo území roztažené.
  // České stanice jsou kruhy, polské čtverce (stejně jako na hlavní mapě).
  #svgPovodi(stanice, zdroje) {
    const body = stanice.filter((s) => s.lat !== null && s.lon !== null);
    const obrysy = zdroje.flatMap((z) => this.obrysy?.[z]?.features ?? []).flatMap((prvek) => {
      const g = prvek.geometry;
      return g?.type === "Polygon" ? [g.coordinates] : g?.type === "MultiPolygon" ? g.coordinates : [];
    });
    const vse = [...obrysy.flat(2), ...body.map((s) => [s.lon, s.lat])];
    if (!vse.length) return "";
    const lon = vse.map((b) => b[0]), lat = vse.map((b) => b[1]);
    const [zapad, vychod, jih, sever] = [Math.min(...lon), Math.max(...lon), Math.min(...lat), Math.max(...lat)];
    const kos = Math.cos(((jih + sever) / 2) * Math.PI / 180);
    const sirka = 600, okraj = 12;
    const meritko = (sirka - 2 * okraj) / Math.max(1e-6, (vychod - zapad) * kos);
    const vyska = Math.round((sever - jih) * meritko + 2 * okraj);
    const bod = ([x, y]) => [(x - zapad) * kos * meritko + okraj, (sever - y) * meritko + okraj];
    const xy = (souradnice) => bod(souradnice).map((c) => c.toFixed(1)).join(",");
    const cesty = obrysy.map((polygon) => polygon.map((kruh) => `M${kruh.map(xy).join("L")}Z`).join("")).join("");
    // na mapě celého povodí je stanic víc a jsou blíž u sebe, proto menší značky
    const polomer = zdroje.length > 1 ? 5 : 7;
    const poradi = [...body].sort((a, b) => (a.procent === null) - (b.procent === null)); // bez dat dospod
    const body_svg = poradi.reverse().map((s) => {
      const [x, y] = bod([s.lon, s.lat]);
      const trida = tridaProcent(s.procent);
      const vybrana = s.stanice === this.id;
      const r = vybrana ? polomer + 2 : polomer;
      const text = s.procent === null ? `${s.nazev}: ${t("bez dat", "no data")}`
        : `${s.nazev}: ${procento(s.procent)} ${t("dlouhodobého průměru", "of long-term mean")}`;
      const atributy = `class="stanice-bod trida-${trida}${trida === "bez-dat" ? " bez-dat" : ""}${vybrana ? " vybrana" : ""}"
        tabindex="0" role="button" data-stanice="${f.bezpecne(s.stanice)}" aria-label="${f.bezpecne(text)}"`;
      if (s.zdroj === "imgw") {
        const strana = 1.8 * r;
        return `<rect ${atributy} x="${(x - strana / 2).toFixed(1)}" y="${(y - strana / 2).toFixed(1)}" width="${strana.toFixed(1)}"
          height="${strana.toFixed(1)}" rx="${(strana * 0.26).toFixed(1)}"><title>${f.bezpecne(text)}</title></rect>`;
      }
      return `<circle ${atributy} cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${r}"><title>${f.bezpecne(text)}</title></circle>`;
    }).join("");
    return `<svg viewBox="0 0 ${sirka} ${vyska}" role="group" aria-label="${t("Mapa stanic povodí", "Map of the basin stations")}">
      ${cesty ? `<path class="obrys" fill-rule="evenodd" d="${cesty}"/>` : ""}${body_svg}</svg>`;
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
          `Verified daily data from the IMGW archive are available up to ${overene[overene.length - 1].rok}; subsequent values are operational.`)
          : t(`Ověřená data ČHMÚ jsou k dispozici do roku ${overene[overene.length - 1].rok}, navazující období pokrývají provozní měření.`,
            `Verified CHMI data are available up to ${overene[overene.length - 1].rok}; subsequent values are operational.`),
    ].filter(Boolean).join(" ");
    return `<section class="karta" aria-label="${t("Úplnost časové řady", "Time series completeness")}">
      <div class="karta-hlava">${ikona("kalendar")}<h3>${t("Úplnost časové řady", "Time series completeness")}</h3></div>
      <p class="veta">${vety}</p>
      <div class="maly-graf"><canvas data-graf="uplnost" role="img" aria-label="${t("Počet dní s daty v jednotlivých letech",
      "Number of days with data in each year")}"></canvas></div>
      <div class="graf-legenda t-body-sm"><span><b style="color:var(--md-sys-color-primary)">■</b> ${t("ověřená data", "verified data")}</span>
        <span><b style="color:var(--md-sys-color-tertiary)">■</b> ${t("provozní data", "operational data")}</span></div>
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
        ? t(`Dlouhodobý průměrný průtok uváděný ČHMÚ za referenční období ${c.od}–${c.do} činí ${this.#hodnota(c.chmu)};
            průměr vypočtený z denních dat v databázi za totéž období je ${this.#hodnota(c.z_dat)}.`,
          `The long-term mean discharge reported by CHMI for ${c.od}–${c.do} is ${this.#hodnota(c.chmu)}; the mean
            computed from daily data in the database for the same period is ${this.#hodnota(c.z_dat)}.`)
        : t(`Dlouhodobý průměrný průtok uváděný ČHMÚ za období ${c.od}–${c.do} činí ${this.#hodnota(c.chmu)}. Databáze
            pro toto období pokrývá pouze ${procento(c.pokryti * 100)} dní, což pro spolehlivé srovnání nestačí.`,
          `The long-term mean discharge reported by CHMI for ${c.od}–${c.do} is ${this.#hodnota(c.chmu)}. The database
            covers only ${procento(c.pokryti * 100)} of days in this period, which is insufficient for a reliable comparison.`);
    }
    const imgw = this.#srovnaniImgw();
    return `<section class="karta" aria-label="${t("Základní statistické charakteristiky", "Descriptive statistics")}">
      <div class="karta-hlava">${ikona("tabulka")}<h3>${t("Základní statistické charakteristiky", "Descriptive statistics")}</h3></div>
      <div class="dvojice">
        ${udaj(t("Aritmetický průměr", "Arithmetic mean"), this.#hodnota(z.prumer))}
        ${udaj(t("Medián", "Median"), this.#hodnota(z.median))}
        ${udaj(t("Minimum (denní průměr)", "Minimum (daily mean)"), this.#hodnota(z.minimum.hodnota), f.datum(z.minimum.datum))}
        ${udaj(t("Maximum (denní průměr)", "Maximum (daily mean)"), this.#hodnota(z.maximum.hodnota), f.datum(z.maximum.datum))}
      </div>
      ${z.p10 !== null ? `<p class="veta">${t(`Interdecilové rozpětí (10. až 90. percentil): ${this.#hodnota(z.p10)} až ${this.#hodnota(z.p90)}.`,
      `Interdecile range (10th to 90th percentile): ${this.#hodnota(z.p10)} to ${this.#hodnota(z.p90)}.`)}</p>` : ""}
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
    const obdobi = f.bezpecne(i.obdobi ?? `${i.od}–${i.do}`);
    return i.z_dat !== null && i.pokryti >= i.min_pokryti
      ? t(`${co} za hydrologické roky ${obdobi} činí ${this.#hodnota(i.imgw)}; průměr vypočtený z denních dat v databázi za totéž období
          je ${this.#hodnota(i.z_dat)}.`,
        `${co} for the hydrological years ${obdobi} is ${this.#hodnota(i.imgw)}; the mean computed from daily data in the database for the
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
        if (v === "Q") {
          srovnani = t(`${procento(posledni.letos / posledni.median * 100)} dlouhodobého mediánu`,
            `${procento(posledni.letos / posledni.median * 100)} of long-term median`);
        } else {
          const o = `${f.cislo(Math.abs(rozdil), v)} ${this.#jednotka}`;
          srovnani = t(`o ${o} ${rozdil >= 0 ? "nad" : "pod"} mediánem`, `${o} ${rozdil >= 0 ? "above" : "below"} median`);
        }
        veta += " " + t(`Průměr za ${mesic} činí ${this.#hodnota(posledni.letos)} oproti dlouhodobému mediánu ${this.#hodnota(posledni.median)} (${srovnani}).`,
          `The mean for ${mesic} is ${this.#hodnota(posledni.letos)} compared with the long-term median of ${this.#hodnota(posledni.median)} (${srovnani}).`);
      }
    }
    const pasmo = m.pasmo === "p10_p90" ? t("pásmo 10.–90. percentilu", "10th–90th percentile band")
      : t("rozpětí min–max referenčních let", "min–max range of reference years");
    return `<section class="karta siroka" aria-label="${t("Sezónní chod", "Seasonal regime")}">
      <div class="karta-hlava">${ikona("kalendar")}<h3>${t("Sezónní chod (měsíční průměry)", "Seasonal regime (monthly means)")}</h3></div>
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
    const tlacitka = `<div class="skupina mala" role="group" aria-label="${t("Zobrazená statistika", "Displayed statistic")}">
      ${volby.map(([kod, popis]) => `<button type="button" data-vyvoj="${kod}" aria-pressed="${kod === klic}">${popis}</button>`).join("")}</div>`;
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
      ? `<p class="popis t-body-sm">${t("Upozornění: dlouhodobé srovnání vodních stavů může být zkresleno změnami morfologie koryta nebo přesunem nuly vodočtu; pro posouzení dlouhodobých trendů je vhodnější průtok.",
        "Note: long-term comparison of water levels may be affected by river bed changes or gauge zero shifts; discharge is more reliable for assessing long-term trends.")}</p>` : "";
    return `<section class="karta siroka karta-vyvoje" aria-label="${t("Meziroční vývoj", "Interannual variability")}">
      <div class="karta-hlava">${ikona("graf")}<h3>${t("Meziroční vývoj", "Interannual variability")}</h3></div>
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
    return t(`Průměr ${co} za posledních 10 let (${posledni[0].rok}–${posledni[posledni.length - 1].rok}, ${posledni.length} úplných)
              činí ${this.#hodnota(prumer(posledni))}; za celé sledované období (${roky[0].rok}–${roky[roky.length - 1].rok}) je to ${this.#hodnota(prumer(roky))}.`,
      `The mean ${co} over the last 10 years (${posledni[0].rok}–${posledni[posledni.length - 1].rok}, ${posledni.length} complete)
              is ${this.#hodnota(prumer(posledni))}, compared with ${this.#hodnota(prumer(roky))} over the entire period (${roky[0].rok}–${roky[roky.length - 1].rok}).`);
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
    return `<section class="karta" aria-label="${nadpis}">
      <div class="karta-hlava">${ikona(druh === "nejvetsi" ? "povoden" : "sucho")}<h3>${nadpis}</h3></div>
      <div class="tabulka-obal"><table class="tabulka">
        <thead><tr><th>#</th><th class="vlevo">${t("Datum", "Date")}</th><th>${f.bezpecne(this.#jednotka)}</th></tr></thead>
        <tbody>${radky.map((r, i) => `<tr><td>${i + 1}</td><td class="vlevo">${f.datum(r.datum)}${r.overeno ? ""
      : ` <small style="color:var(--md-sys-color-on-surface-variant)">${t("provozní", "operational")}</small>`}${r.dni < this.data.pravidla.min_dnu_roku
        && !(this.data.uplnost.roky.find((u) => u.rok === r.rok)?.probiha) ? " *" : ""}</td>
          <td>${f.cislo(r.hodnota, v)}</td></tr>`).join("")}</tbody>
      </table></div>
      <p class="popis t-body-sm">${popis}${radky.some((r) => r.dni < this.data.pravidla.min_dnu_roku) ? " " + t("* neúplný rok.", "* incomplete year.") : ""}</p>
    </section>`;
  }

  #kartaDnu() {
    const d = this.data.dny;
    const v = this.data.velicina;
    if (v === "T") return "";
    if (this.#imgw) return this.#kartaDnuImgw();
    if (!d) {
      return `<section class="karta siroka"><div class="karta-hlava">${ikona("povoden")}<h3>${t("Výskyt stupňů povodňové aktivity a sucha",
        "Occurrence of flood levels and drought")}</h3></div><p class="prazdna-karta">${t("Pro tuto veličinu nejsou v katalogu ČHMÚ stanoveny prahové limity.",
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
      ? t(` Na této stanici se SPA vyhlašují podle ${d.spa_podle === "Q" ? "průtoku" : "vodního stavu"}; zde jsou vyhodnoceny ze zvolené veličiny (${v === "Q" ? "průtok" : "vodní stav"}).`,
        ` Flood levels at this station are officially declared by ${d.spa_podle === "Q" ? "discharge" : "water level"}; here they are evaluated from the selected quantity (${v === "Q" ? "discharge" : "water level"}).`) : "";
    return `<section class="karta siroka" aria-label="${t("Výskyt stupňů povodňové aktivity a sucha", "Occurrence of flood levels and drought")}">
      <div class="karta-hlava">${ikona("povoden")}<h3>${t("Výskyt stupňů povodňové aktivity a sucha", "Occurrence of flood levels and drought")}</h3></div>
      <p class="veta">${vety}</p>
      <div class="graf-obal"><canvas data-graf="dny" role="img" aria-label="${t("Počet dní ve stupních povodňové aktivity a v suchu v jednotlivých letech",
      "Number of days at flood levels and in drought per year")}"></canvas></div>
      ${legendaDnu(roky, "chmu")}
      <p class="popis t-body-sm">${t(`Vyhodnoceno na základě aktuálně platných limitů z katalogu ČHMÚ a denních průměrů. Vzhledem k historickým úpravám
        limitů a vyhlazení krátkodobých kulminací v denních průměrech jsou hodnoty orientační.`, `Evaluated using current CHMI catalogue limits and daily means.
        Because threshold limits change over time and daily averaging smooths short-term peaks, the counts are indicative.`)}${podle}</p>
    </section>`;
  }

  // Polské stanice: u vodního stavu výstražný a poplachový stav IMGW, u průtoku sucho pod SNQ (jiné limity IMGW nemá).
  #kartaDnuImgw() {
    const d = this.data.dny;
    const v = this.data.velicina;
    const nadpis = v === "Q" ? t("Výskyt hydrologického sucha", "Occurrence of hydrological drought")
      : t("Výskyt výstražného a poplachového stavu", "Occurrence of warning and alarm levels");
    const hlava = `<div class="karta-hlava">${ikona(v === "Q" ? "sucho" : "povoden")}<h3>${nadpis}</h3></div>`;
    if (!d) {
      const proc = v === "Q"
        ? t(`Průměrné roční minimum průtoku SNQ nelze spočítat, z období ${f.bezpecne(this.data.imgw?.obdobi_normalu ?? "1991–2020")}
            chybí aspoň ${this.data.imgw?.min_let_normalu ?? 20} let s půlročními charakteristikami IMGW.`,
          `The mean annual minimum discharge (SNQ) cannot be computed because at least ${this.data.imgw?.min_let_normalu ?? 20} years of IMGW
            half-year characteristics from ${f.bezpecne(this.data.imgw?.obdobi_normalu ?? "1991–2020")} are missing.`)
        : t("IMGW u této stanice neuvádí výstražný ani poplachový stav.", "IMGW gives no warning or alarm level for this station.");
      return `<section class="karta siroka">${hlava}<p class="prazdna-karta">${proc}</p></section>`;
    }
    const roky = d.roky;
    const dni = (n) => f.pocet(n, ["den", "dny", "dní"], ["day", "days"]);
    let veta;
    let popis;
    if (v === "Q") {
      const nejvic = roky.reduce((a, b) => (b.sucho > a.sucho ? b : a), roky[0]);
      const roku = roky.filter((r) => r.sucho > 0).length;
      veta = nejvic.sucho
        ? t(`Průtok klesl pod SNQ v ${f.pocet(roku, ["roce", "letech", "letech"], ["year", "years"])}. Nejvíce dní v suchu bylo v roce ${nejvic.rok} (${dni(nejvic.sucho)}).`,
          `Discharge fell below SNQ in ${f.pocet(roku, ["roce", "letech", "letech"], ["year", "years"])}. The most days in drought were in ${nejvic.rok} (${dni(nejvic.sucho)}).`)
        : t("Denní průměrný průtok ve sledovaném období neklesl pod SNQ.", "The daily mean discharge did not fall below SNQ during the observed period.");
      popis = t(`Sucho znamená denní průměrný průtok pod SNQ (${this.#hodnota(d.limity.sucho)}), tedy pod průměrem ročních minim průtoku
          za období ${f.bezpecne(d.obdobi_sucha ?? "")} podle půlročních charakteristik IMGW. IMGW vydává výstrahu před hydrologickým suchem
          až po nejméně 10 dnech pod SNQ, zde se počítá každý den zvlášť.`,
        `Drought means a daily mean discharge below SNQ (${this.#hodnota(d.limity.sucho)}), the mean of annual minimum discharges over
          ${f.bezpecne(d.obdobi_sucha ?? "")} from the IMGW half-year characteristics. IMGW issues a hydrological drought warning only after at least
          10 days below SNQ, here every day is counted separately.`);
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
    return `<section class="karta siroka" aria-label="${nadpis}">
      ${hlava}
      <p class="veta">${veta}</p>
      <div class="graf-obal"><canvas data-graf="dny" role="img" aria-label="${nadpis}"></canvas></div>
      ${legendaDnu(roky, "imgw")}
      <p class="popis t-body-sm">${popis}</p>
    </section>`;
  }

  // Roční extrémy hydrologických let podle charakteristik IMGW. Jde o okamžité hodnoty, proto zachycují i vrchol
  // povodňové vlny, který denní průměr vyhladí.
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
        ? t("Roční maxima hydrologických let (listopad až říjen) z půlročních charakteristik IMGW. Na rozdíl od denních průměrů zachycují i krátkodobý vrchol, třeba kulminaci povodňové vlny.",
          "Annual maxima of hydrological years (November to October) from the IMGW half-year characteristics. Unlike daily means, they capture short peaks such as the crest of a flood wave.")
        : t("Roční minima hydrologických let (listopad až říjen) z půlročních charakteristik IMGW.",
          "Annual minima of hydrological years (November to October) from the IMGW half-year characteristics."),
      serazene.some((r) => druh === "nejvetsi" && r.maximum_vyskytu > 1)
        ? t("Číslo v závorce říká, kolikrát se hodnota v roce vyskytla, uvedeno je první datum.",
          "The number in brackets is how many times the value occurred in the year, the first date is given.") : "",
      serazene.some((r) => !r[uplny]) ? t("* data jen za jeden půlrok.", "* data for one half-year only.") : "",
    ].filter(Boolean).join(" ");
    return `<section class="karta" aria-label="${nadpis}">
      <div class="karta-hlava">${ikona(druh === "nejvetsi" ? "povoden" : "sucho")}<h3>${nadpis}</h3></div>
      <div class="tabulka-obal"><table class="tabulka">
        <thead><tr><th>#</th><th class="vlevo">${t("Datum", "Date")}</th><th>${f.bezpecne(this.#jednotka)}</th></tr></thead>
        <tbody>${radky}</tbody>
      </table></div>
      <p class="popis t-body-sm">${poznamky}</p>
    </section>`;
  }

  // Ledové jevy po zimách a průměry po desetiletích (zimy bez záznamu IMGW počítáme jako zimy bez ledu).
  #kartaLedu() {
    const i = this.data.imgw;
    if (!i?.zimy?.length) return "";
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
    return `<section class="karta siroka karta-ledu-analyza" aria-label="${t("Ledové jevy", "Ice phenomena")}">
      <div class="karta-hlava">${ikona("led")}<h3>${t("Ledové jevy v jednotlivých zimách", "Ice phenomena per winter")}</h3></div>
      <p class="veta">${t(`IMGW zaznamenal ledové jevy v ${f.pocet(sLedem, ["zimě", "zimách", "zimách"], ["winter", "winters"])} z ${zimy.length}
        (${nazevZimy(prvni)} až ${nazevZimy(posledni)}).`, `IMGW recorded ice in ${sLedem} of ${zimy.length} winters (${nazevZimy(prvni)} to
        ${nazevZimy(posledni)}).`)} ${srovnani}</p>
      <div class="graf-obal"><canvas data-graf="zimy" role="img" aria-label="${t("Počet dní s ledovými jevy v jednotlivých zimách",
        "Number of days with ice phenomena per winter")}"></canvas></div>
      <div class="graf-legenda t-body-sm">${legendaLedu()}</div>
      <div class="tabulka-obal"><table class="tabulka">
        <thead><tr><th class="vlevo">${t("Zimy", "Winters")}</th><th>${t("Průměr dní s ledem", "Mean days with ice")}</th>
          <th>${t("Zim s ledem", "Winters with ice")}</th></tr></thead>
        <tbody>${desetileti.map((x) => `<tr><td class="vlevo">${nazevZimy(x.od)}–${nazevZimy(x.do)}</td>
          <td>${f.cislo(Math.round(x.prumer * 10) / 10)}</td><td>${x.sLedem} / ${x.zim}</td></tr>`).join("")}</tbody>
      </table></div>
      <p class="popis t-body-sm">${t(`Rok pod sloupci je hydrologický, zima 2009/10 patří do roku 2010. Zimy bez záznamu IMGW se počítají jako zimy
        bez ledu, řada začíná první zimou se záznamem a končí posledním rokem ověřených denních dat. Kalendář jednotlivých zim je v detailu stanice.`,
      `Years below the bars are hydrological years, winter 2009/10 belongs to 2010. Winters without an IMGW record count as winters without ice,
        the series starts with the first winter on record and ends with the last year of verified daily data. Calendars of individual winters
        are in the station detail.`)}</p>
    </section>`;
  }

  #kartaSrovnani() {
    const n = this.nastaveni;
    const v = this.data.velicina;
    const povodi = Object.fromEntries([...(this.info?.povodi ?? []), ...(this.info?.imgw?.povodi ?? [])]
      .map((p) => [p.kod, f.nazevPovodi(p.kod, p.nazev)]));
    const skupiny = {};
    for (const p of this.prvky) {
      if (p.id === this.id) continue;
      (skupiny[p.properties.povodi] ??= []).push(p);
    }
    const moznosti = Object.keys(skupiny).sort().map((kod) => `<optgroup label="${f.bezpecne(`${kod} ${povodi[kod] ?? ""}`)}">
      ${skupiny[kod].sort((a, b) => (a.properties.tok ?? "").localeCompare(b.properties.tok ?? "", locale())
      || a.properties.nazev.localeCompare(b.properties.nazev, locale()))
        .map((p) => `<option value="${f.bezpecne(p.id)}"${p.id === n.srovnani ? " selected" : ""}>${f.bezpecne(p.properties.nazev)}
          (${f.bezpecne(p.properties.tok ?? "–")})</option>`).join("")}</optgroup>`).join("");
    const roky = this.data.uplnost.roky.filter((r) => r.dni).map((r) => r.rok).reverse();
    const obdobi = [["12m", t("posledních 12 měsíců", "last 12 months")], ...roky.map((r) => [String(r), String(r)])];
    const plocha = this.#plocha(this.id) && this.#plocha(n.srovnani);
    return `<section class="karta siroka karta-srovnani" aria-label="${t("Srovnání dvou stanic", "Two-station comparison")}">
      <div class="karta-hlava">${ikona("srovnat")}<h3>${t("Srovnání dvou stanic", "Two-station comparison")}</h3></div>
      <div class="srovnani-ovladani">
        <label>${t("Stanice", "Station")}
          <select data-pole="srovnani"><option value="">${t("vyberte stanici…", "select a station…")}</option>${moznosti}</select></label>
        <label>${t("Období", "Period")}
          <select data-pole="obdobi">${obdobi.map(([kod, popis]) => `<option value="${kod}"${kod === n.obdobi ? " selected" : ""}>${popis}</option>`).join("")}</select></label>
        ${v === "Q" ? `<label><input type="checkbox" data-pole="km2"${n.km2 ? " checked" : ""}${plocha ? "" : " disabled"}>
          ${t("specifický odtok (na km²)", "specific runoff (per km²)")}</label>` : ""}
      </div>
      <div class="obsah-srovnani"></div>
      ${v === "Q" ? `<p class="popis t-body-sm">${t("Přepočet na specifický odtok (l/s/km²) normalizuje průtok vůči ploše povodí a umožňuje porovnávat profily různých velikostí.",
      "Conversion to specific runoff (l/s/km²) normalises discharge by catchment area, enabling comparison of basins of different sizes.")}</p>` : ""}
    </section>`;
  }

  #plocha(id) {
    return this.prvky.find((p) => p.id === id)?.properties.plocha_povodi_km2 ?? null;
  }

  #vyplnSrovnani() {
    const misto = this.prvek.querySelector(".obsah-srovnani");
    if (!misto) return;
    this.grafSrovnani?.znic();
    this.grafSrovnani = null;
    const n = this.nastaveni;
    const prepinacKm2 = this.prvek.querySelector('[data-pole="km2"]');
    if (prepinacKm2) prepinacKm2.disabled = !(this.#plocha(this.id) && this.#plocha(n.srovnani));
    if (!n.srovnani) {
      misto.innerHTML = `<p class="prazdna-karta">${t("Zvolte druhou stanici pro porovnání časových řad.", "Select a second station to compare time series.")}</p>`;
      return;
    }
    if (!this.srovnani) {
      misto.innerHTML = '<div class="nacitani-blok"><div class="nacitani"></div></div>';
      return;
    }
    if (this.srovnani.chyba) {
      misto.innerHTML = `<p class="prazdna-karta">${f.bezpecne(this.srovnani.chyba.message)}</p>`;
      return;
    }
    const v = this.data.velicina;
    const naKm2 = v === "Q" && n.km2 && this.#plocha(this.id) && this.#plocha(n.srovnani);
    const jednotka = naKm2 ? "l/s/km²" : this.#jednotka;
    const serie = this.srovnani.serie.map((rada, i) => {
      const id = i ? n.srovnani : this.id;
      const plocha = this.#plocha(id);
      return {
        nazev: this.prvky.find((p) => p.id === id)?.properties.nazev ?? id,
        body: rada.body.filter((b) => b.hodnota !== null)
          .map((b) => ({ cas: b.cas, hodnota: naKm2 ? b.hodnota * 1000 / plocha : b.hodnota })),
      };
    });
    if (!serie[1].body.length) {
      misto.innerHTML = `<p class="prazdna-karta">${t(`Zvolená stanice nemá ve vybraném období k dispozici data veličiny ${f.nazevVeliciny(v).toLowerCase()}.`,
        `The selected station has no ${f.nazevVeliciny(v).toLowerCase()} data available for this period.`)}</p>`;
      return;
    }
    const format = (x) => `${f.cislo(x, naKm2 ? null : v)} ${jednotka}`;
    const prumery = serie.map((s) => (s.body.length ? s.body.reduce((a, b) => a + b.hodnota, 0) / s.body.length : null));
    misto.innerHTML = `
      <p class="veta">${t("Průměr za období", "Period mean")}: ${serie.map((s, i) => `${f.bezpecne(s.nazev)} ${prumery[i] === null ? "–" : format(prumery[i])}`).join(", ")}.</p>
      <div class="graf-obal"><canvas role="img" aria-label="${t("Srovnání denních průměrů dvou stanic", "Comparison of daily means of two stations")}"></canvas></div>
      <div class="graf-legenda t-body-sm">${serie.map((s, i) => `<span><b style="color:var(${i ? "--md-sys-color-tertiary" : "--md-sys-color-primary"})">${i ? "╍" : "━"}</b>
        ${f.bezpecne(s.nazev)}</span>`).join("")}</div>`;
    this.grafSrovnani = grafSrovnani(misto.querySelector("canvas"), serie, { velicina: naKm2 ? null : v, jednotka });
  }

  #metoda() {
    const p = this.data.pravidla;
    if (this.#imgw) {
      const atribuce = (this.info?.imgw?.atribuce ?? []).map((veta) => f.bezpecne(veta)).join(" ");
      return `<p class="zdroj siroka">${t(`Metodika: Veškeré výpočty vycházejí z denních průměrů (UTC). Přednost mají ověřená denní data z archivu IMGW;
        v obdobích bez nich jsou doplněna průměry z provozních měření. Charakteristiky, kulminace a ledové jevy pocházejí z archivu IMGW a jsou
        uvedeny po hydrologických letech (listopad až říjen). Měsíční průměr se vyhodnocuje při alespoň ${p.min_dnu_mesice} dnech s daty,
        roční charakteristiky při alespoň ${p.min_dnu_roku} dnech. Zdroj dat: Instytut Meteorologii i Gospodarki Wodnej – Państwowy Instytut Badawczy (IMGW-PIB).`,
      `Methodology: All calculations are based on daily means (UTC). Verified daily data from the IMGW archive take precedence; missing periods
        are supplemented by daily means of operational measurements. Characteristics, peaks and ice phenomena come from the IMGW archive and are
        given by hydrological years (November to October). Monthly means require at least ${p.min_dnu_mesice} days with data, and annual statistics
        at least ${p.min_dnu_roku} days. Data source: Institute of Meteorology and Water Management – National Research Institute (IMGW-PIB).`)}
        ${atribuce ? `<span lang="pl">${atribuce}</span>` : ""}</p>`;
    }
    return `<p class="zdroj siroka">${t(`Metodika: Veškeré výpočty vycházejí z denních průměrů (UTC). Přednost mají ověřená data ČHMÚ (sekce historical);
      v obdobích bez ověřených dat jsou doplněna průměry z provozních měření. Měsíční průměr se vyhodnocuje při alespoň ${p.min_dnu_mesice} dnech s daty,
      roční charakteristiky při alespoň ${p.min_dnu_roku} dnech. Zdroj dat: Český hydrometeorologický ústav (ČHMÚ), licence CC BY 4.0.`,
      `Methodology: All calculations are based on daily means (UTC). Verified CHMI data (historical archive) take precedence;
      missing periods are supplemented by daily means of operational measurements. Monthly means require at least ${p.min_dnu_mesice} days with data,
      and annual statistics at least ${p.min_dnu_roku} days. Data source: Czech Hydrometeorological Institute (CHMI), licence CC BY 4.0.`)}</p>`;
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
      <span><b style="color:var(--md-sys-color-primary)">━</b> ${t("10letý klouzavý průměr", "10-year moving average")}</span>`;
  }
}

// Legenda grafu dnů ve stavech: jen řady, které v datech opravdu jsou, a až od dvou řad (jedna se popíše sama).
export function legendaDnu(roky, druh) {
  const rady = radyDnu(druh).filter(([kod]) => roky.some((r) => r[kod] > 0));
  if (rady.length < 2) return "";
  return `<div class="graf-legenda t-body-sm">${rady.map(([, popis, promenna]) =>
    `<span><b style="color:var(${promenna})">■</b> ${f.bezpecne(popis)}</span>`).join("")}</div>`;
}

// Obrysy povodí pro SVG mapu: česká povodí od ČHMÚ a polská dílčí povodí, pokud si je uživatel vygeneroval
// (soubor data/povodi_imgw.geojson se kvůli licenci HydroSHEDS nešíří). Mapa funguje i bez obrysů, jen se stanicemi.
async function nactiObrys(soubor) {
  try {
    const odpoved = await fetch(soubor);
    return odpoved.ok ? await odpoved.json() : null;
  } catch {
    return null;
  }
}

async function nactiObrysy() {
  const [chmu, imgw] = await Promise.all([nactiObrys("data/povodi.geojson"), nactiObrys("data/povodi_imgw.geojson")]);
  return { chmu, imgw };
}
