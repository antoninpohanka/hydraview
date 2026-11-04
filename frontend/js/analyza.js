// Záložka Analýza: dlouhé řady vybrané stanice z denních průměrů (backend/analyza.py)
// a průtok v celém povodí za posledních 30 dní proti dlouhodobému průměru. Nahoře povodí,
// pod ním výběr stanice a veličiny, pod nimi karty: úplnost dat, základní čísla, rok
// v měsících, vývoj po letech, největší a nejmenší hodnoty, dny ve stupních povodňové
// aktivity a v suchu, srovnání s jinou stanicí. Každá karta má větu pro laika.

import { api, ChybaApi } from "./api.js";
import * as f from "./format.js";
import { MESICE, MESICE_EN, grafDnu, grafMesicu, grafRoku, grafSrovnani, grafUplnosti } from "./graf.js";
import { ikona } from "./ikony.js";
import { anglicky, locale, t } from "./jazyk.js";

export const VYCHOZI_ANALYZY = { velicina: null, vyvoj: "prumer", srovnani: null, obdobi: "12m", km2: false };
const ZAVER = "294000";                       // Bohumín, když stanice v adrese není
const VELICINY = ["Q", "H", "T"];

// Třídy průtoku proti dlouhodobému průměru (100 % = obvyklý průtok)
const TRIDY = [[50, "velmi-malo"], [80, "malo"], [120, "obvykle"], [200, "vice"], [Infinity, "mnohem-vice"]];
export function tridaProcent(procent) {
  if (procent === null || procent === undefined) return "bez-dat";
  return TRIDY.find(([mez]) => procent < mez)[1];
}
const popisTridy = (trida) => ({
  "velmi-malo": t("méně než polovina obvyklého", "less than half the usual"),
  malo: t("50–80 % obvyklého", "50–80% of usual"),
  obvykle: t("obvyklý průtok (80–120 %)", "usual discharge (80–120%)"),
  vice: t("120–200 % obvyklého", "120–200% of usual"),
  "mnohem-vice": t("víc než dvojnásobek", "more than double"),
  "bez-dat": t("bez dat nebo bez průměru ČHMÚ", "no data or no CHMI mean"),
})[trida];

const nazevMesice = (mesic, padOd = false) => {
  if (anglicky()) return MESICE_EN[mesic - 1];
  // „v lednu“: 6. pád pro větu „nejvíc vody bývá v …“
  return padOd ? ["lednu", "únoru", "březnu", "dubnu", "květnu", "červnu", "červenci", "srpnu", "září", "říjnu",
                  "listopadu", "prosinci"][mesic - 1] : MESICE[mesic - 1];
};

// Úseky let jako text: [[1945, 1947], [1960, 1960]] -> „1945–1947, 1960“
export function useky(seznam) {
  return seznam.map(([od, doRoku]) => (od === doRoku ? String(od) : `${od}–${doRoku}`)).join(", ");
}

// Procenta celým číslem: „131 %“, anglicky „131%“
export function procento(cislo) {
  const n = f.cislo(Math.round(cislo), null);
  return t(`${n} %`, `${n}%`);
}

// Medián čísel (pro větu o povodí)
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
    this.data = null;                         // odpověď /analyza; null = načítá se, Error = chyba
    this.povodi = null;                       // odpověď /analyza/povodi
    this.obrys = null;                        // data/povodi.geojson
    this.srovnani = null;                     // {klic, serie} nebo Error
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

  // Automatická obnova dat (5 minut): povodí se mění s každým měřením, dlouhé řady jen
  // o poslední den, ty se načtou znovu až při dalším otevření.
  async obnov() {
    if (!this.id) return;
    await this.#nactiPovodi();
  }

  // --- Načítání ----------------------------------------------------------------------------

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

  async #nactiAnalyzu() {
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
    this.#vykresli();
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

  // --- Ovládání ----------------------------------------------------------------------------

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
      this.data = null;
      this.srovnani = null;
      this.#vykresli();
      this.#nactiAnalyzu();
    } else if ("vyvoj" in zmena) {
      this.#vykresliVyvoj();
    } else {
      this.#nactiSrovnani();
    }
  }

  // --- Vykreslení --------------------------------------------------------------------------

  #znic() {
    for (const graf of this.grafy) graf.znic();
    this.grafy = [];
    this.grafSrovnani?.znic();
    this.grafSrovnani = null;
  }

  #vykresli() {
    const stranka = this.prvek.closest(".stranka");
    const posun = stranka?.scrollTop;
    this.#znic();
    const s = this.prvky.find((p) => p.id === this.id)?.properties;
    const nazev = s ? s.nazev : this.id;
    this.prvek.innerHTML = `
      <div class="stranka-hlava">
        <h2>${t("Analýza", "Analysis")}</h2>
        <p>${t("Dlouhodobá data stanic: kolik jich je, jaké hodnoty bývají, jak se mění během roku i po letech a kdy byly povodně a sucha.",
               "Long-term station data: how much there is, what values are usual, how they change during the year and over the years, and when floods and droughts occurred.")}</p>
      </div>
      <section class="karta siroka karta-povodi" aria-label="${t("Průtok v povodí", "Discharge in the basin")}">
        <div class="karta-hlava">${ikona("vlny")}<h3>${t("Průtok v povodí za posledních 30 dní proti obvyklému",
          "Discharge in the basin over the last 30 days compared with usual")}</h3></div>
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
      <div class="mrizka analyza-karty">${this.#karty()}</div>`;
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
        ${t("Počítám z denních dat…", "Calculating from daily data…")}</div></section>`;
    }
    if (d instanceof Error) {
      const text = d instanceof ChybaApi && d.kod === 404 ? t("Tahle stanice v databázi není.", "This station is not in the database.")
                                                         : d.message;
      return `<section class="karta siroka"><div class="upozorneni">${ikona("chyba")}<p>${f.bezpecne(text)}</p></div></section>`;
    }
    if (!d.dni) {
      return `<section class="karta siroka"><p class="prazdna-karta">${t(`Stanice nemá žádná data veličiny ${f.nazevVeliciny(d.velicina).toLowerCase()}.`,
        `The station has no ${f.nazevVeliciny(d.velicina).toLowerCase()} data.`)}</p></section>`;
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

  // --- Povodí ------------------------------------------------------------------------------

  #vyplnPovodi() {
    const misto = this.prvek.querySelector(".karta-povodi .obsah");
    if (!misto) return;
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
      misto.innerHTML = `<p class="prazdna-karta">${t("Pro srovnání chybí průtoky za poslední dny nebo dlouhodobé průměry ČHMÚ.",
        "Recent discharges or CHMI long-term means are missing for the comparison.")}</p>`;
      return;
    }
    const stred = median(sDaty.map((s) => s.procent));
    const stanic = (n) => f.pocet(n, ["stanice", "stanice", "stanic"], ["station has", "stations have"]);
    const malo = sDaty.filter((s) => s.procent < 50).length;
    const hodne = sDaty.filter((s) => s.procent > 200).length;
    const veta = [
      t(`Polovina stanic má víc a polovina méně než ${procento(stred)} obvyklého průtoku.`,
        `Half of the stations have more and half less than ${procento(stred)} of the usual discharge.`),
      malo ? t(`Méně než polovinu obvyklého průtoku má ${stanic(malo)}.`, `${stanic(malo)} less than half the usual discharge.`) : "",
      hodne ? t(`Víc než dvojnásobek má ${stanic(hodne)}.`, `${stanic(hodne)} more than double.`) : "",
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
            ? `<h4>${t("Od nejméně po nejvíc vody", "From least to most water")}</h4><ol>${serazene.map(polozka).join("")}</ol>`
            : `<h4>${t("Nejméně vody", "Least water")}</h4><ol>${serazene.slice(0, 4).map(polozka).join("")}</ol>
               <h4>${t("Nejvíc vody", "Most water")}</h4><ol>${serazene.slice(-4).reverse().map(polozka).join("")}</ol>`}
          <ul class="legenda-trid">${[...TRIDY.map(([, tr]) => tr), "bez-dat"].map((tr) => `
            <li class="trida-${tr}"><span class="tecka${tr === "bez-dat" ? " bez-dat" : ""}"></span>${popisTridy(tr)}</li>`).join("")}</ul>
        </div>
      </div>
      <p class="popis t-body-sm">${t(`Průměrný průtok od ${f.datum(p.od)} do ${f.datum(p.do)} proti dlouhodobému průměru ČHMÚ
        za ${f.bezpecne(p.obdobi_normalu ?? "")} pro tytéž měsíce (100 % = obvyklý průtok). Klepnutím na stanici ji vyberete níž.`,
        `Mean discharge from ${f.datum(p.od)} to ${f.datum(p.do)} compared with the CHMI long-term mean for
        ${f.bezpecne(p.obdobi_normalu ?? "")} for the same months (100% = usual discharge). Tap a station to choose it below.`)}</p>`;
  }

  // Mapa bez podkladu: obrys povodí a stanice; zeměpisná délka se zkrátí kosinem šířky,
  // jinak by bylo území na šířku roztažené (stupeň délky je u nás asi 0,65 stupně šířky).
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
    const poradi = [...body].sort((a, b) => (a.procent === null) - (b.procent === null));   // bez dat dospod
    const body_svg = poradi.reverse().map((s) => {
      const [x, y] = xy([s.lon, s.lat]).split(",");
      const trida = tridaProcent(s.procent);
      const text = s.procent === null ? `${s.nazev}: ${t("bez dat", "no data")}`
                                      : `${s.nazev}: ${procento(s.procent)} ${t("obvyklého průtoku", "of usual discharge")}`;
      return `<circle class="stanice-bod trida-${trida}${trida === "bez-dat" ? " bez-dat" : ""}${s.stanice === this.id ? " vybrana" : ""}"
        cx="${x}" cy="${y}" r="${s.stanice === this.id ? 9 : 7}" tabindex="0" role="button" data-stanice="${f.bezpecne(s.stanice)}"
        aria-label="${f.bezpecne(text)}"><title>${f.bezpecne(text)}</title></circle>`;
    }).join("");
    return `<svg viewBox="0 0 ${sirka} ${vyska}" role="group" aria-label="${t("Mapa stanic povodí", "Map of the basin stations")}">
      ${cesty ? `<path class="obrys" fill-rule="evenodd" d="${cesty}"/>` : ""}${body_svg}</svg>`;
  }

  // --- Karty stanice -----------------------------------------------------------------------

  #kartaUplnosti() {
    const u = this.data.uplnost;
    const overene = u.roky.filter((r) => r.overenych > 0);
    const let_ = f.pocet(u.let, ["rok", "roky", "let"], ["year", "years"]);
    const dni = f.pocet(this.data.dni, ["den", "dny", "dní"], ["day", "days"]);
    const vety = [
      t(`Denní data od ${f.datum(this.data.od)} do ${f.datum(this.data.do)}: ${let_}, celkem ${dni}.`,
        `Daily data from ${f.datum(this.data.od)} to ${f.datum(this.data.do)}: ${let_}, ${dni} in total.`),
      u.chybi.length ? t(`Celé roky chybí: ${useky(u.chybi)}.`, `Whole years missing: ${useky(u.chybi)}.`)
                     : t("Žádný rok mezi nimi nechybí celý.", "No year in between is missing entirely."),
      u.neuplne.length ? t(`Neúplné roky (méně než ${this.data.pravidla.min_dnu_roku} dní): ${u.neuplne.length}.`,
                           `Incomplete years (fewer than ${this.data.pravidla.min_dnu_roku} days): ${u.neuplne.length}.`) : "",
      overene.length ? t(`Ověřená data ČHMÚ jsou do roku ${overene[overene.length - 1].rok}, novější jen provozní.`,
                         `Verified CHMI data reach the year ${overene[overene.length - 1].rok}, newer ones are operational only.`)
                     : t("Všechna data jsou provozní, ověřená ČHMÚ zatím nejsou.", "All data are operational, there are no verified CHMI data yet."),
    ].filter(Boolean).join(" ");
    return `<section class="karta" aria-label="${t("Úplnost dat", "Data completeness")}">
      <div class="karta-hlava">${ikona("kalendar")}<h3>${t("Kolik je dat", "How much data there is")}</h3></div>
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
        ? t(`ČHMÚ uvádí dlouhodobý průměrný průtok za ${c.od}–${c.do} ${this.#hodnota(c.chmu)}. Z denních dat v databázi
            vychází za stejné období ${this.#hodnota(c.z_dat)}.`,
            `CHMI gives a long-term mean discharge of ${this.#hodnota(c.chmu)} for ${c.od}–${c.do}. The daily data in the
            database give ${this.#hodnota(c.z_dat)} for the same period.`)
        : t(`ČHMÚ uvádí dlouhodobý průměrný průtok za ${c.od}–${c.do} ${this.#hodnota(c.chmu)}. Z toho období má databáze jen
            ${procento(c.pokryti * 100)} dní, srovnání by nebylo spolehlivé.`,
            `CHMI gives a long-term mean discharge of ${this.#hodnota(c.chmu)} for ${c.od}–${c.do}. The database has only
            ${procento(c.pokryti * 100)} of the days of that period, so a comparison would not be reliable.`);
    }
    return `<section class="karta" aria-label="${t("Základní čísla", "Basic figures")}">
      <div class="karta-hlava">${ikona("tabulka")}<h3>${t("Základní čísla", "Basic figures")}</h3></div>
      <div class="dvojice">
        ${udaj(t("Průměr", "Mean"), this.#hodnota(z.prumer))}
        ${udaj(t("Medián (polovina dní víc, polovina míň)", "Median (half of the days more, half less)"), this.#hodnota(z.median))}
        ${udaj(t("Nejmenší denní průměr", "Lowest daily mean"), this.#hodnota(z.minimum.hodnota), f.datum(z.minimum.datum))}
        ${udaj(t("Největší denní průměr", "Highest daily mean"), this.#hodnota(z.maximum.hodnota), f.datum(z.maximum.datum))}
      </div>
      ${z.p10 !== null ? `<p class="veta">${t(`V 8 dnech z 10 je hodnota mezi ${this.#hodnota(z.p10)} a ${this.#hodnota(z.p90)}.`,
        `On 8 days out of 10, the value is between ${this.#hodnota(z.p10)} and ${this.#hodnota(z.p90)}.`)}</p>` : ""}
      ${chmu ? `<p class="popis">${chmu}</p>` : ""}
    </section>`;
  }

  #kartaMesicu() {
    const m = this.data.mesice;
    const v = this.data.velicina;
    const s = m.mesice.filter((x) => x.median !== null);
    let veta = t("Na rok v měsících je málo dat z jiných let.", "There are too few data from other years for the year in months.");
    if (s.length) {
      const max = s.reduce((a, b) => (b.median > a.median ? b : a));
      const min = s.reduce((a, b) => (b.median < a.median ? b : a));
      const [vMax, vMin] = [nazevMesice(max.mesic, true), nazevMesice(min.mesic, true)];
      veta = {
        Q: t(`Nejvíc vody teče obvykle v ${vMax}, nejméně v ${vMin}.`, `The most water usually flows in ${vMax}, the least in ${vMin}.`),
        H: t(`Hladina bývá nejvýš v ${vMax}, nejníž v ${vMin}.`, `The water level is usually highest in ${vMax}, lowest in ${vMin}.`),
        T: t(`Voda bývá nejteplejší v ${vMax}, nejstudenější v ${vMin}.`, `The water is usually warmest in ${vMax}, coldest in ${vMin}.`),
      }[v];
      const posledni = [...m.mesice].reverse().find((x) => x.letos !== null && x.median !== null);
      if (posledni) {
        const mesic = `${nazevMesice(posledni.mesic)} ${m.rok}`;
        const rozdil = posledni.letos - posledni.median;
        let srovnani;
        if (v === "Q") {
          srovnani = t(`${procento(posledni.letos / posledni.median * 100)} obvyklé hodnoty`,
                       `${procento(posledni.letos / posledni.median * 100)} of the typical value`);
        } else {
          const o = `${f.cislo(Math.abs(rozdil), v)} ${this.#jednotka}`;
          srovnani = v === "H" ? t(`o ${o} ${rozdil >= 0 ? "výš" : "níž"} než obvykle`, `${o} ${rozdil >= 0 ? "higher" : "lower"} than usual`)
                               : t(`o ${o} ${rozdil >= 0 ? "tepleji" : "chladněji"} než obvykle`, `${o} ${rozdil >= 0 ? "warmer" : "colder"} than usual`);
        }
        veta += " " + t(`Průměr za ${mesic}: ${this.#hodnota(posledni.letos)}, obvykle ${this.#hodnota(posledni.median)} (${srovnani}).`,
                        `Mean for ${mesic}: ${this.#hodnota(posledni.letos)}, typically ${this.#hodnota(posledni.median)} (${srovnani}).`);
      }
    }
    const pasmo = m.pasmo === "p10_p90" ? t("obvyklé rozpětí: do pásma spadá 8 let z 10", "usual range: 8 years out of 10 fall within the band")
                                        : t("rozpětí od nejmenší po největší hodnotu ostatních let", "range from the lowest to the highest value of the other years");
    return `<section class="karta siroka" aria-label="${t("Rok v měsících", "The year by month")}">
      <div class="karta-hlava">${ikona("kalendar")}<h3>${t("Rok v měsících", "The year by month")}</h3></div>
      <p class="veta">${veta}</p>
      <div class="graf-obal"><canvas data-graf="mesice" role="img" aria-label="${t("Měsíční průměry: obvyklé rozpětí a poslední rok",
        "Monthly means: usual range and the last year")}"></canvas></div>
      <div class="graf-legenda t-body-sm">
        <span><b style="color:hsl(from var(--md-sys-color-primary) h s l / 40%)">■</b> ${pasmo}</span>
        <span><b style="color:var(--md-sys-color-outline)">╍</b> ${t("medián (obvyklá hodnota)", "median (typical value)")}</span>
        <span><b style="color:var(--md-sys-color-primary)">━</b> ${m.rok}</span>
      </div>
      <p class="popis t-body-sm">${t(`Měsíční průměry denních hodnot; měsíc se počítá, když má aspoň ${this.data.pravidla.min_dnu_mesice} dní s daty.`,
        `Monthly means of daily values; a month counts when it has at least ${this.data.pravidla.min_dnu_mesice} days with data.`)}</p>
    </section>`;
  }

  #kartaVyvoje() {
    const roky = this.data.roky;
    const klic = this.nastaveni.vyvoj;
    const volby = [["prumer", t("Průměr", "Mean")], ["maximum", t("Maximum", "Maximum")], ["minimum", t("Minimum", "Minimum")]];
    const tlacitka = `<div class="skupina mala" role="group" aria-label="${t("Co ukázat", "What to show")}">
      ${volby.map(([kod, popis]) => `<button type="button" data-vyvoj="${kod}" aria-pressed="${kod === klic}">${popis}</button>`).join("")}</div>`;
    let obsah;
    if (roky.length < 2) {
      obsah = `<p class="prazdna-karta">${t(`Na vývoj po letech je málo úplných let (s aspoň ${this.data.pravidla.min_dnu_roku} dny).`,
        `There are too few complete years (with at least ${this.data.pravidla.min_dnu_roku} days) for the development over the years.`)}</p>`;
    } else {
      obsah = `<p class="veta veta-vyvoje">${this.#vetaVyvoje()}</p>
        <div class="graf-obal"><canvas data-graf="vyvoj" role="img" aria-label="${t("Roční hodnoty a průměr za 10 let",
          "Annual values and the 10-year mean")}"></canvas></div>
        <div class="graf-legenda t-body-sm legenda-vyvoje"></div>`;
    }
    const pozn = this.data.velicina === "H"
      ? `<p class="popis t-body-sm">${t("Vodní stav se mezi desítkami let nemusí dát srovnat: závisí na nule vodočtu a na korytě, které se mění. Pro dlouhé srovnání je spolehlivější průtok.",
          "Water levels decades apart may not be comparable: they depend on the gauge zero and on the river bed, which change. Discharge is more reliable for long comparisons.")}</p>` : "";
    return `<section class="karta siroka karta-vyvoje" aria-label="${t("Vývoj po letech", "Development over the years")}">
      <div class="karta-hlava">${ikona("graf")}<h3>${t("Vývoj po letech", "Development over the years")}</h3></div>
      ${tlacitka}${obsah}
      <p class="popis t-body-sm">${t(`Jen úplné roky (aspoň ${this.data.pravidla.min_dnu_roku} dní). Čára je průměr posledních
        ${this.data.pravidla.klouzavy_prumer} let (z aspoň ${this.data.pravidla.min_let_v_okne} úplných), vyhladí výkyvy jednotlivých let.`,
        `Complete years only (at least ${this.data.pravidla.min_dnu_roku} days). The line is the mean of the last
        ${this.data.pravidla.klouzavy_prumer} years (of at least ${this.data.pravidla.min_let_v_okne} complete ones), it smooths the swings of single years.`)}</p>
      ${pozn}
    </section>`;
  }

  #vetaVyvoje() {
    const roky = this.data.roky;
    const klic = this.nastaveni.vyvoj;
    const prumer = (r) => r.reduce((s, x) => s + x[klic], 0) / r.length;
    const posledni = roky.filter((r) => r.rok > roky[roky.length - 1].rok - 10);
    const co = { prumer: t("ročních průměrů", "of the annual means"), maximum: t("ročních maxim", "of the annual maxima"),
                 minimum: t("ročních minim", "of the annual minima") }[klic];
    return t(`Průměr ${co} za posledních 10 let (${posledni[0].rok}–${posledni[posledni.length - 1].rok}, ${posledni.length} úplných)
              je ${this.#hodnota(prumer(posledni))}, za celé období (${roky[0].rok}–${roky[roky.length - 1].rok}) ${this.#hodnota(prumer(roky))}.`,
             `The mean ${co} over the last 10 years (${posledni[0].rok}–${posledni[posledni.length - 1].rok}, ${posledni.length} complete)
              is ${this.#hodnota(prumer(posledni))}, over the whole period (${roky[0].rok}–${roky[roky.length - 1].rok}) ${this.#hodnota(prumer(roky))}.`);
  }

  #kartaExtremu(druh) {
    const v = this.data.velicina;
    const radky = this.data.extremy[druh];
    const nadpis = druh === "nejvetsi"
      ? { Q: t("Největší průtoky", "Highest discharges"), H: t("Nejvyšší vodní stavy", "Highest water levels"),
          T: t("Nejteplejší dny", "Warmest days") }[v]
      : { Q: t("Nejmenší průtoky", "Lowest discharges"), H: t("Nejnižší vodní stavy", "Lowest water levels"),
          T: t("Nejchladnější dny", "Coldest days") }[v];
    const popis = druh === "nejvetsi"
      ? t("Největší denní průměr každého roku, seřazené. Okamžitý vrchol povodně byl vyšší než denní průměr.",
          "The highest daily mean of each year, sorted. The instantaneous flood peak was higher than the daily mean.")
      : t("Nejmenší denní průměr každého roku, seřazené.", "The lowest daily mean of each year, sorted.");
    return `<section class="karta" aria-label="${nadpis}">
      <div class="karta-hlava">${ikona(druh === "nejvetsi" ? "povoden" : "sucho")}<h3>${nadpis}</h3></div>
      <div class="tabulka-obal"><table class="tabulka">
        <thead><tr><th>#</th><th class="vlevo">${t("Datum", "Date")}</th><th>${f.bezpecne(this.#jednotka)}</th></tr></thead>
        <tbody>${radky.map((r, i) => `<tr><td>${i + 1}</td><td class="vlevo">${f.datum(r.datum)}${r.overeno ? ""
          : ` <small style="color:var(--md-sys-color-on-surface-variant)">${t("provozní", "operational")}</small>`}${r.dni < this.data.pravidla.min_dnu_roku
          && !(this.data.uplnost.roky.find((u) => u.rok === r.rok)?.probiha) ? " *" : ""}</td>
          <td>${f.cislo(r.hodnota, v)}</td></tr>`).join("")}</tbody>
      </table></div>
      <p class="popis t-body-sm">${popis}${radky.some((r) => r.dni < this.data.pravidla.min_dnu_roku) ? " " + t("* rok s neúplnými daty.", "* year with incomplete data.") : ""}</p>
    </section>`;
  }

  #kartaDnu() {
    const d = this.data.dny;
    if (this.data.velicina === "T") return "";
    if (!d) {
      return `<section class="karta siroka"><div class="karta-hlava">${ikona("povoden")}<h3>${t("Dny ve stupních povodňové aktivity a v suchu",
        "Days at flood levels and in drought")}</h3></div><p class="prazdna-karta">${t("ČHMÚ pro tuto veličinu stanice neuvádí limity.",
        "CHMI gives no limits for this quantity at this station.")}</p></section>`;
    }
    const roky = d.roky;
    const spa = (r) => r.spa1 + r.spa2 + r.spa3 + r.extremni;
    const nejvicSpa = roky.reduce((a, b) => (spa(b) > spa(a) ? b : a), roky[0]);
    const nejvicSucha = roky.reduce((a, b) => (b.sucho > a.sucho ? b : a), roky[0]);
    const dni = (n) => f.pocet(n, ["den", "dny", "dní"], ["day", "days"]);
    const vety = [
      spa(nejvicSpa) ? t(`Nejvíc dní ve stupni povodňové aktivity: ${nejvicSpa.rok} (${dni(spa(nejvicSpa))}).`,
                         `Most days at a flood level: ${nejvicSpa.rok} (${dni(spa(nejvicSpa))}).`)
                     : t("Denní průměr žádného dne nedosáhl stupně povodňové aktivity.", "No daily mean reached a flood level."),
      nejvicSucha.sucho ? t(`Nejvíc dní v suchu: ${nejvicSucha.rok} (${dni(nejvicSucha.sucho)}).`,
                            `Most days in drought: ${nejvicSucha.rok} (${dni(nejvicSucha.sucho)}).`) : "",
    ].filter(Boolean).join(" ");
    const podle = d.spa_podle && d.spa_podle !== this.data.velicina
      ? t(` Stupně se u stanice vyhlašují podle ${d.spa_podle === "Q" ? "průtoku" : "vodního stavu"}, tady jsou počítané z ${this.data.velicina === "Q" ? "průtoku" : "vodního stavu"}.`,
          ` Flood levels at this station are declared by ${d.spa_podle === "Q" ? "discharge" : "water level"}; here they are calculated from ${this.data.velicina === "Q" ? "discharge" : "water level"}.`) : "";
    return `<section class="karta siroka" aria-label="${t("Dny ve stupních a v suchu", "Days at flood levels and in drought")}">
      <div class="karta-hlava">${ikona("povoden")}<h3>${t("Dny ve stupních povodňové aktivity a v suchu", "Days at flood levels and in drought")}</h3></div>
      <p class="veta">${vety}</p>
      <div class="graf-obal"><canvas data-graf="dny" role="img" aria-label="${t("Počet dní ve stupních a v suchu v jednotlivých letech",
        "Number of days at flood levels and in drought in each year")}"></canvas></div>
      <p class="popis t-body-sm">${t(`Podle dnešních limitů z katalogu ČHMÚ a z denních průměrů. Limity se v čase mění a denní průměr
        vyhladí vrchol povodně, čísla jsou proto přibližná.`, `Based on today's limits from the CHMI catalogue and on daily means. The
        limits change over time and the daily mean smooths the flood peak, so the numbers are approximate.`)}${podle}</p>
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
    return `<section class="karta siroka karta-srovnani" aria-label="${t("Srovnání se stanicí", "Comparison with a station")}">
      <div class="karta-hlava">${ikona("srovnat")}<h3>${t("Srovnání s jinou stanicí", "Comparison with another station")}</h3></div>
      <div class="srovnani-ovladani">
        <label>${t("Stanice", "Station")}
          <select data-pole="srovnani"><option value="">${t("vyberte…", "choose…")}</option>${moznosti}</select></label>
        <label>${t("Období", "Period")}
          <select data-pole="obdobi">${obdobi.map(([kod, popis]) => `<option value="${kod}"${kod === n.obdobi ? " selected" : ""}>${popis}</option>`).join("")}</select></label>
        ${v === "Q" ? `<label><input type="checkbox" data-pole="km2"${n.km2 ? " checked" : ""}${plocha ? "" : " disabled"}>
          ${t("na km² plochy povodí", "per km² of basin area")}</label>` : ""}
      </div>
      <div class="obsah-srovnani"></div>
      ${v === "Q" ? `<p class="popis t-body-sm">${t("Na km² plochy povodí (l/s/km²) jde srovnat i malou řeku s velkou: kolik vody odteče z každého km² povodí.",
        "Per km² of basin area (l/s/km²) even a small river can be compared with a big one: how much water runs off each km² of the basin.")}</p>` : ""}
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
    if (!n.srovnani) {
      misto.innerHTML = `<p class="prazdna-karta">${t("Vyberte stanici, se kterou chcete tuto srovnat.", "Choose a station to compare this one with.")}</p>`;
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
      misto.innerHTML = `<p class="prazdna-karta">${t(`Druhá stanice v tomto období nemá data veličiny ${f.nazevVeliciny(v).toLowerCase()}.`,
        `The other station has no ${f.nazevVeliciny(v).toLowerCase()} data in this period.`)}</p>`;
      return;
    }
    const format = (x) => `${f.cislo(x, naKm2 ? null : v)} ${jednotka}`;
    const prumery = serie.map((s) => (s.body.length ? s.body.reduce((a, b) => a + b.hodnota, 0) / s.body.length : null));
    misto.innerHTML = `
      <p class="veta">${t("Průměr za období", "Mean over the period")}: ${serie.map((s, i) => `${f.bezpecne(s.nazev)} ${prumery[i] === null ? "–" : format(prumery[i])}`).join(", ")}.</p>
      <div class="graf-obal"><canvas role="img" aria-label="${t("Srovnání denních průměrů dvou stanic", "Comparison of the daily means of two stations")}"></canvas></div>
      <div class="graf-legenda t-body-sm">${serie.map((s, i) => `<span><b style="color:var(${i ? "--md-sys-color-tertiary" : "--md-sys-color-primary"})">${i ? "╍" : "━"}</b>
        ${f.bezpecne(s.nazev)}</span>`).join("")}</div>`;
    this.grafSrovnani = grafSrovnani(misto.querySelector("canvas"), serie, { velicina: naKm2 ? null : v, jednotka });
  }

  #metoda() {
    const p = this.data.pravidla;
    return `<p class="zdroj siroka">${t(`Všechno se počítá z denních průměrů: ověřená data ČHMÚ (archiv historical), kde nejsou,
      průměr z provozních dat. Den je den v UTC. Měsíc se počítá, když má aspoň ${p.min_dnu_mesice} dní s daty, rok aspoň
      ${p.min_dnu_roku} dní. Zdroj dat: Český hydrometeorologický ústav (ČHMÚ), licence CC BY 4.0.`,
      `Everything is calculated from daily means: verified CHMI data (historical archive), where missing, the mean of
      operational data. A day is a UTC day. A month counts when it has at least ${p.min_dnu_mesice} days with data, a year
      at least ${p.min_dnu_roku} days. Data source: Czech Hydrometeorological Institute (CHMI), licence CC BY 4.0.`)}</p>`;
  }

  // --- Grafy ---------------------------------------------------------------------------------

  #napojGrafy() {
    const d = this.data;
    if (!d || d instanceof Error || !d.dni) return;
    const platno = (jmeno) => this.prvek.querySelector(`canvas[data-graf="${jmeno}"]`);
    const jednotka = this.#jednotka;
    if (platno("uplnost")) this.grafy.push(grafUplnosti(platno("uplnost"), d.uplnost.roky));
    if (platno("mesice")) {
      this.grafy.push(grafMesicu(platno("mesice"), d.mesice.mesice, { velicina: d.velicina, jednotka, rok: d.mesice.rok,
                                                                     pasmo: d.mesice.pasmo }));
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
    const nazev = { prumer: t("roční průměr", "annual mean"), maximum: t("roční maximum (denní průměr)", "annual maximum (daily mean)"),
                    minimum: t("roční minimum (denní průměr)", "annual minimum (daily mean)") }[klic];
    karta.querySelector(".legenda-vyvoje").innerHTML = `<span><b style="color:${barva}">■</b> ${nazev}</span>
      <span><b style="color:var(--md-sys-color-primary)">━</b> ${t("průměr posledních 10 let", "mean of the last 10 years")}</span>`;
  }
}

// Obrys povodí pro mapu v kartě (stejný soubor jako podklad hlavní mapy)
async function nactiObrys() {
  try {
    const odpoved = await fetch("data/povodi.geojson");
    return odpoved.ok ? await odpoved.json() : null;
  } catch {
    return null;                              // mapa jde nakreslit i bez obrysu, jen se stanicemi
  }
}
