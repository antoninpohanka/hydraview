// Záložka Analýza: dlouhodobá data stanice (úplnost, měsíce, roky, extrémy,
// SPA/sucho, srovnání) a přehled aktuálního průtoku v povodí.

import { api, ChybaApi } from "./api.js";
import * as f from "./format.js";
import { MESICE, MESICE_EN, grafDnu, grafMesicu, grafRoku, grafSrovnani, grafUplnosti } from "./graf.js";
import { ikona } from "./ikony.js";
import { anglicky, locale, t } from "./jazyk.js";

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
  "velmi-malo": t("< 50 % dlouhodobého průměru", "< 50% of long-term mean"),
  malo: t("50–80 % dlouhodobého průměru", "50–80% of long-term mean"),
  obvykle: t("normální průtok (80–120 %)", "normal discharge (80–120%)"),
  vice: t("120–200 % dlouhodobého průměru", "120–200% of long-term mean"),
  "mnohem-vice": t("> 200 % dlouhodobého průměru", "> 200% of long-term mean"),
  "bez-dat": t("chybí data nebo dlouhodobý průměr ČHMÚ", "missing data or CHMI long-term mean"),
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
  return t(`${n} %`, `${n}%`);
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
    this.povodi = null;
    this.obrys = null;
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

  async #nactiPovodi() {
    try {
      const [povodi, obrys] = await Promise.all([api.povodi(30), this.obrys ?? nactiObrys()]);
      this.povodi = povodi;
      this.obrys = obrys;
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
    this.#kartaExtremu("nejvetsi"), this.#kartaExtremu("nejmensi"), this.#kartaDnu(), this.#kartaSrovnani(),
    this.#metoda()].join("");
  }

  get #jednotka() {
    return f.jednotka(this.data.jednotka ?? { H: "cm", Q: "m3/s", T: "°C" }[this.data.velicina]);
  }

  #hodnota(cislo) {
    return `${f.cislo(cislo, this.data.velicina)} ${this.#jednotka}`;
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
    const sDaty = p.stanice.filter((s) => s.procent !== null);
    if (!sDaty.length) {
      misto.innerHTML = `<p class="prazdna-karta">${t("Pro vyhodnocení chybí aktuální průtoky nebo dlouhodobé měsíční průměry ČHMÚ.",
        "Recent discharge data or CHMI long-term monthly means are unavailable for evaluation.")}</p>`;
      return;
    }
    const stred = median(sDaty.map((s) => s.procent));
    const stanic = (n) => f.pocet(n, ["stanice", "stanice", "stanic"], ["station is", "stations are"]);
    const malo = sDaty.filter((s) => s.procent < 50).length;
    const hodne = sDaty.filter((s) => s.procent > 200).length;
    const veta = [
      t(`Medián relativního průtoku v povodí dosahuje ${procento(stred)} dlouhodobého průměru.`,
        `The median relative discharge across the basin is ${procento(stred)} of the long-term mean.`),
      malo ? t(`Pod 50 % dlouhodobého průměru se nachází ${stanic(malo)}.`, `${stanic(malo)} below 50% of the long-term mean.`) : "",
      hodne ? t(`Nad 200 % dlouhodobého průměru se nachází ${stanic(hodne)}.`, `${stanic(hodne)} above 200% of the long-term mean.`) : "",
    ].filter(Boolean).join(" ");
    const serazene = [...sDaty].sort((a, b) => a.procent - b.procent);
    const polozka = (s) => `<li><button type="button" data-stanice="${f.bezpecne(s.stanice)}" class="trida-${tridaProcent(s.procent)}">
      <span class="tecka"></span><span class="jmeno">${f.bezpecne(s.nazev)} <small>${f.bezpecne(s.tok ?? "")}</small></span>
      <span class="procento">${procento(s.procent)}</span></button></li>`;
    misto.innerHTML = `
      <p class="veta">${veta}</p>
      <div class="povodi-obsah">
        <div class="mapa-povodi">${this.#svgPovodi(p)}</div>
        <div class="povodi-seznamy">
          ${serazene.length <= 8
        ? `<h4>${t("Seřazeno podle relativního průtoku", "Sorted by relative discharge")}</h4><ol>${serazene.map(polozka).join("")}</ol>`
        : `<h4>${t("Nejnižší relativní průtok", "Lowest relative discharge")}</h4><ol>${serazene.slice(0, 4).map(polozka).join("")}</ol>
               <h4>${t("Nejvyšší relativní průtok", "Highest relative discharge")}</h4><ol>${serazene.slice(-4).reverse().map(polozka).join("")}</ol>`}
          <ul class="legenda-trid">${[...TRIDY.map(([, tr]) => tr), "bez-dat"].map((tr) => `
            <li class="trida-${tr}"><span class="tecka${tr === "bez-dat" ? " bez-dat" : ""}"></span>${popisTridy(tr)}</li>`).join("")}</ul>
        </div>
      </div>
      <p class="popis t-body-sm">${t(`Poměr průměrného průtoku v období ${f.datum(p.od)}–${f.datum(p.do)} k dlouhodobému měsíčnímu normálu ČHMÚ
        za referenční období ${f.bezpecne(p.obdobi_normalu ?? "")} pro odpovídající měsíce (100 % odpovídá normálu). Výběrem stanice zobrazíte její podrobnou analýzu níže.`,
          `Ratio of mean discharge from ${f.datum(p.od)} to ${f.datum(p.do)} to the CHMI long-term monthly normal for
        ${f.bezpecne(p.obdobi_normalu ?? "")} over the corresponding months (100% = normal). Select a station to view its detailed analysis below.`)}</p>`;
    if (stranka && posun !== undefined) stranka.scrollTop = posun;
  }

  // Zjednodušená SVG mapa bez podkladu; délku krátíme cos(šířky), jinak by bylo území roztažené.
  #svgPovodi(p) {
    const body = p.stanice.filter((s) => s.lat !== null && s.lon !== null);
    const obrysy = (this.obrys?.features ?? []).flatMap((prvek) => {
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
    const xy = ([x, y]) => `${((x - zapad) * kos * meritko + okraj).toFixed(1)},${((sever - y) * meritko + okraj).toFixed(1)}`;
    const cesty = obrysy.map((polygon) => polygon.map((kruh) => `M${kruh.map(xy).join("L")}Z`).join("")).join("");
    const poradi = [...body].sort((a, b) => (a.procent === null) - (b.procent === null)); // bez dat dospod
    const body_svg = poradi.reverse().map((s) => {
      const [x, y] = xy([s.lon, s.lat]).split(",");
      const trida = tridaProcent(s.procent);
      const text = s.procent === null ? `${s.nazev}: ${t("bez dat", "no data")}`
        : `${s.nazev}: ${procento(s.procent)} ${t("dlouhodobého průměru", "of long-term mean")}`;
      return `<circle class="stanice-bod trida-${trida}${trida === "bez-dat" ? " bez-dat" : ""}${s.stanice === this.id ? " vybrana" : ""}"
        cx="${x}" cy="${y}" r="${s.stanice === this.id ? 9 : 7}" tabindex="0" role="button" data-stanice="${f.bezpecne(s.stanice)}"
        aria-label="${f.bezpecne(text)}"><title>${f.bezpecne(text)}</title></circle>`;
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
      overene.length ? t(`Ověřená data ČHMÚ jsou k dispozici do roku ${overene[overene.length - 1].rok}, navazující období pokrývají provozní měření.`,
        `Verified CHMI data are available up to ${overene[overene.length - 1].rok}; subsequent values are operational.`)
        : t("K dispozici jsou zatím pouze provozní (neověřená) data.", "Only operational (unverified) data are currently available."),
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
    </section>`;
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
    if (this.data.velicina === "T") return "";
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
    const podle = d.spa_podle && d.spa_podle !== this.data.velicina
      ? t(` Na této stanici se SPA vyhlašují podle ${d.spa_podle === "Q" ? "průtoku" : "vodního stavu"}; zde jsou vyhodnoceny ze zvolené veličiny (${this.data.velicina === "Q" ? "průtok" : "vodní stav"}).`,
        ` Flood levels at this station are officially declared by ${d.spa_podle === "Q" ? "discharge" : "water level"}; here they are evaluated from the selected quantity (${this.data.velicina === "Q" ? "discharge" : "water level"}).`) : "";
    return `<section class="karta siroka" aria-label="${t("Výskyt stupňů povodňové aktivity a sucha", "Occurrence of flood levels and drought")}">
      <div class="karta-hlava">${ikona("povoden")}<h3>${t("Výskyt stupňů povodňové aktivity a sucha", "Occurrence of flood levels and drought")}</h3></div>
      <p class="veta">${vety}</p>
      <div class="graf-obal"><canvas data-graf="dny" role="img" aria-label="${t("Počet dní ve stupních povodňové aktivity a v suchu v jednotlivých letech",
      "Number of days at flood levels and in drought per year")}"></canvas></div>
      <p class="popis t-body-sm">${t(`Vyhodnoceno na základě aktuálně platných limitů z katalogu ČHMÚ a denních průměrů. Vzhledem k historickým úpravám
        limitů a vyhlazení krátkodobých kulminací v denních průměrech jsou hodnoty orientační.`, `Evaluated using current CHMI catalogue limits and daily means.
        Because threshold limits change over time and daily averaging smooths short-term peaks, the counts are indicative.`)}${podle}</p>
    </section>`;
  }

  #kartaSrovnani() {
    const n = this.nastaveni;
    const v = this.data.velicina;
    const povodi = Object.fromEntries((this.info?.povodi ?? []).map((p) => [p.kod, f.nazevPovodi(p.kod, p.nazev)]));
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
    if (platno("dny")) this.grafy.push(grafDnu(platno("dny"), d.dny.roky));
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

async function nactiObrys() {
  try {
    const odpoved = await fetch("data/povodi.geojson");
    return odpoved.ok ? await odpoved.json() : null;
  } catch {
    return null; // mapa funguje i bez obrysu, jen se stanicemi
  }
}
