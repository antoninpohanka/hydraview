// Grafy (Chart.js 4): časová řada stanice s předpovědí a limity, měrná křivka, přesnost
// předpovědí a dlouhodobé charakteristiky. Chart.js je načtený jako globální objekt Chart
// (vendor/chartjs, <script> v index.html).

import { formatCasu, nastavCasovouOsu } from "./casova-osa.js";
import * as f from "./format.js";
import { t } from "./jazyk.js";

const Chart = window.Chart;
nastavCasovouOsu(Chart);

// --- Barvy z CSS --------------------------------------------------------------
// Canvas nezná var() ani light-dark(); barvu proto spočítá prohlížeč na pomocném prvku.

let sonda = null;
export function barva(promenna, alfa = 1) {
  if (!sonda) {
    sonda = document.createElement("span");
    sonda.style.display = "none";
    document.body.append(sonda);
  }
  sonda.style.color = `var(${promenna})`;
  const [r, g, b] = getComputedStyle(sonda).color.match(/[\d.]+/g).map(Number);
  return alfa === 1 ? `rgb(${r}, ${g}, ${b})` : `rgba(${r}, ${g}, ${b}, ${alfa})`;
}

function nastavVychozi() {
  Chart.defaults.font.family = '"Roboto Flex", Roboto, "Noto Sans", system-ui, sans-serif';
  Chart.defaults.font.size = 12;
  Chart.defaults.color = barva("--md-sys-color-on-surface-variant");
  Chart.defaults.borderColor = barva("--md-sys-color-outline-variant", 0.45);
  Chart.defaults.animation = false;          // žádné dojíždění při každé změně: graf nemá „sekat“
  Chart.defaults.maintainAspectRatio = false;
  Chart.defaults.plugins.legend.display = false;   // legenda je v HTML, ve stylu stránky
  const bublina = Chart.defaults.plugins.tooltip;
  bublina.backgroundColor = barva("--md-sys-color-inverse-surface");
  bublina.titleColor = barva("--md-sys-color-inverse-on-surface");
  bublina.bodyColor = barva("--md-sys-color-inverse-on-surface");
  bublina.cornerRadius = 8;
  bublina.padding = 10;
  bublina.boxPadding = 4;
  bublina.usePointStyle = true;
  bublina.titleFont = { weight: "600" };
}
nastavVychozi();

// Grafy na stránce a funkce, které je postaví znovu po změně světlého a tmavého režimu
// (a jazyka: popisky i formáty časové osy si graf bere při založení).
const aktivni = new Set();
export function prekresliVse() {
  nastavVychozi();
  for (const graf of aktivni) graf.prekresli();
}

// --- Zásuvné moduly ---------------------------------------------------------------

// Vodorovné čáry limitů (sucho, SPA, Q50) s popiskem u pravého okraje.
const pluginLimity = {
  id: "limity",
  afterDatasetsDraw(chart, _args, volby) {
    const cary = volby?.cary ?? [];
    if (!cary.length) return;
    const { ctx, chartArea: plocha, scales: { y } } = chart;
    ctx.save();
    ctx.font = `600 11px ${Chart.defaults.font.family}`;
    ctx.textAlign = "right";
    ctx.textBaseline = "bottom";
    // nejbližší limit nad horním okrajem: štítek se šipkou, ať je vidět, jak daleko je
    const nad = cary.filter((c) => y.getPixelForValue(c.hodnota) < plocha.top - 1)
                    .sort((a, b) => a.hodnota - b.hodnota)[0];
    if (nad) {                               // vlevo nahoře, aby se nepletl s popisky čar vpravo
      const text = `↑ ${nad.popis}`;
      const sirka = ctx.measureText(text).width + 10;
      ctx.fillStyle = nad.pozadi;
      ctx.fillRect(plocha.left + 4, plocha.top + 4, sirka, 16);
      ctx.fillStyle = nad.barvaTextu;
      ctx.textAlign = "left";
      ctx.fillText(text, plocha.left + 9, plocha.top + 18);
      ctx.textAlign = "right";
    }
    for (const cara of cary) {
      const pozice = y.getPixelForValue(cara.hodnota);
      if (pozice < plocha.top - 1 || pozice > plocha.bottom + 1) continue;     // mimo osu
      ctx.strokeStyle = cara.barva;
      ctx.lineWidth = 1.5;
      ctx.setLineDash(cara.carkovane ? [6, 4] : []);
      ctx.beginPath();
      ctx.moveTo(plocha.left, pozice);
      ctx.lineTo(plocha.right, pozice);
      ctx.stroke();
      const text = cara.popis;
      const sirka = ctx.measureText(text).width + 8;
      const pod = pozice - 16 < plocha.top;  // u horního okraje popisek pod čáru, jinak by se ořízl
      const horni = pod ? pozice + 2 : pozice - 16;
      ctx.fillStyle = cara.pozadi;
      ctx.fillRect(plocha.right - sirka - 2, horni, sirka, 15);
      ctx.fillStyle = cara.barvaTextu;
      ctx.fillText(text, plocha.right - 6, horni + 14);
    }
    ctx.restore();
  },
};

// Svislá čára v čase posledního měření: vlevo měření, vpravo předpověď.
const pluginTed = {
  id: "ted",
  afterDatasetsDraw(chart, _args, volby) {
    if (!volby?.cas) return;
    const { ctx, chartArea: plocha, scales: { x } } = chart;
    const pozice = x.getPixelForValue(volby.cas);
    if (pozice < plocha.left || pozice > plocha.right) return;
    ctx.save();
    ctx.strokeStyle = volby.barva;
    ctx.lineWidth = 1;
    ctx.setLineDash([2, 3]);
    ctx.beginPath();
    ctx.moveTo(pozice, plocha.top);
    ctx.lineTo(pozice, plocha.bottom);
    ctx.stroke();
    ctx.restore();
  },
};

// --- Časová řada stanice -------------------------------------------------------------

// Jak dlouhou mezeru mezi body graf ještě spojí čarou (u delší je výpadek a čára se přeruší).
const MEZERA = { puvodni: 25 * 60e3, hodina: 2.5 * 36e5, den: 2.5 * 864e5, mesic: 70 * 864e5 };
const FORMAT_BUBLINY = { puvodni: "denACas", hodina: "denACas", den: "den", mesic: "mesic" };

const ms = (text) => new Date(text).getTime();

// Osa y podle toho, co graf opravdu kreslí: Chart.js do rozsahu počítá jen body uvnitř
// zobrazeného období, tady se přidá malý okraj nahoře i dole. Průtok záporný být nemůže,
// takže když by okraj sáhl pod nulu, osa začne nulou (vodní stav záporný být může).
export function okrajOsy(osa, velicina) {
  if (!Number.isFinite(osa.min) || !Number.isFinite(osa.max)) return;          // prázdný graf
  const okraj = (osa.max - osa.min) * 0.03;
  osa.min = velicina === "Q" ? Math.max(0, osa.min - okraj) : osa.min - okraj;
  osa.max += okraj;
}

export class GrafRady {
  constructor(canvas) {
    this.canvas = canvas;
    this.data = null;
    this.chart = null;
    aktivni.add(this);
  }

  // data: {rada, predpoved, behy, limity, normal, volby}; viz detail.js
  zobraz(data) {
    this.data = data;
    const konfigurace = this.#konfigurace(data);
    if (this.chart) {
      this.chart.data = konfigurace.data;
      this.chart.options = konfigurace.options;
      this.chart.update("none");
    } else {
      this.chart = new Chart(this.canvas, konfigurace);
    }
  }

  prekresli() {
    if (!this.data) return;
    this.chart?.destroy();
    this.chart = null;
    this.zobraz(this.data);
  }

  znic() {
    this.chart?.destroy();
    this.chart = null;
    aktivni.delete(this);
  }

  #konfigurace({ rada, predpoved, behy, limity, normal, volby }) {
    const velicina = rada.velicina;
    const jednotka = f.jednotka(rada.jednotka);
    const datasety = [];

    // nejmenší a největší hodnota období (u průměrů z jemnějších dat) jen v bublině, ne v grafu
    const mereni = rada.body.map((b) => ({ x: ms(b.cas), y: b.hodnota, overeno: b.overeno, min: b.min, max: b.max }));
    datasety.push({
      id: "mereni", label: velicina ? f.nazevVeliciny(velicina) : t("Měření", "Measurement"), data: mereni,
      borderColor: barva("--md-sys-color-primary"), backgroundColor: barva("--md-sys-color-primary"),
      borderWidth: 2, pointRadius: mereni.length === 1 ? 3 : 0, pointHoverRadius: 4,
      spanGaps: MEZERA[rada.krok], order: 1,
    });

    if (volby.normal && normal?.length && velicina === "Q") {
      datasety.push(...this.#normal(normal, rada));
    }
    if (volby.starsi && behy?.length) {
      behy.forEach((beh, i) => datasety.push({
        id: `beh-${i}`, label: t(`Předpověď z ${f.denACas(beh.pocatek)}`, `Forecast from ${f.denACas(beh.pocatek)}`),
        data: beh.body.map((b) => ({ x: ms(b.cas), y: b.hodnota })),
        borderColor: barva("--md-sys-color-tertiary", 0.28), borderWidth: 1.25, pointRadius: 0,
        pointHoverRadius: 0, spanGaps: MEZERA.hodina, order: 4,
      }));
    }
    if (volby.predpoved && predpoved?.body?.length) {
      datasety.push({
        id: "predpoved", label: t("Předpověď ČHMÚ", "CHMI forecast"), data: predpoved.body.map((b) => ({ x: ms(b.cas), y: b.hodnota })),
        borderColor: barva("--md-sys-color-tertiary"), backgroundColor: barva("--md-sys-color-tertiary"),
        borderWidth: 2.25, borderDash: [7, 4], pointRadius: 0, pointHoverRadius: 4,
        spanGaps: MEZERA.hodina, order: 2,
      });
    }

    const cary = volby.limity ? caryLimitu(limity, velicina) : [];
    const yRozsah = {};
    if (volby.osaSLimity && cary.length) {
      const hodnoty = cary.map((c) => c.hodnota);
      yRozsah.suggestedMin = Math.min(...hodnoty);
      yRozsah.suggestedMax = Math.max(...hodnoty);
    }

    const posledni = mereni.length ? mereni[mereni.length - 1].x : null;
    return {
      type: "line",
      data: { datasets: datasety },
      plugins: [pluginLimity, pluginTed],
      options: {
        parsing: false,
        normalized: true,
        interaction: { mode: "nearest", axis: "x", intersect: false },
        scales: {
          x: {
            type: "time",
            min: volby.od ?? undefined,
            max: volby.do ?? undefined,
            ticks: { major: { enabled: true }, maxRotation: 0, autoSkipPadding: 16,
                     font: (kontext) => (kontext.tick?.major ? { weight: "600" } : {}) },
            grid: { color: barva("--md-sys-color-outline-variant", 0.35) },
          },
          y: {
            ...yRozsah,
            afterDataLimits: (osa) => okrajOsy(osa, velicina),
            title: { display: true, text: jednotka },
            ticks: { callback: (hodnota) => f.cislo(hodnota, velicina) },
            grid: { color: barva("--md-sys-color-outline-variant", 0.35) },
          },
        },
        plugins: {
          limity: { cary },
          ted: { cas: volby.predpoved && predpoved?.body?.length ? posledni : null,
                 barva: barva("--md-sys-color-on-surface-variant", 0.6) },
          tooltip: {
            filter: (polozka) => V_BUBLINE.has(polozka.dataset.id),
            callbacks: {
              title: (polozky) => polozky.length ? formatCasu(polozky[0].parsed.x,
                polozky[0].dataset.id === "mereni" ? FORMAT_BUBLINY[rada.krok] : "denACas") : "",
              label: (polozka) => popisBubliny(polozka, velicina, jednotka, rada.krok),
            },
          },
        },
      },
    };
  }

  // Dlouhodobý průměrný průtok v měsíci (charakteristiky ČHMÚ za jejich referenční období)
  // jako schody přes zobrazené období. Rozpětí nejmenší až největší denní průtok se nekreslí:
  // je tak široké (Bohumín v červenci až 1 830 m³/s), že by z grafu udělalo pás, ve kterém je
  // skoro všechno.
  #normal(mesicni, rada) {
    if (!rada.body.length) return [];
    const zacatek = new Date(ms(rada.body[0].cas));
    const konec = new Date(ms(rada.body[rada.body.length - 1].cas));
    const prumery = Object.fromEntries(mesicni.map((m) => [m.mesic, m.prumer]));
    const body = [];
    const d = new Date(zacatek.getFullYear(), zacatek.getMonth(), 1);
    while (d <= konec) {
      const hodnota = prumery[d.getMonth() + 1] ?? null;
      const dalsi = new Date(d.getFullYear(), d.getMonth() + 1, 1);
      body.push({ x: Math.max(d.getTime(), zacatek.getTime()), y: hodnota },
                { x: Math.min(dalsi.getTime() - 1, konec.getTime()), y: hodnota });
      d.setMonth(d.getMonth() + 1);
    }
    return [{ id: "normal-prumer", label: t("Dlouhodobý průměr měsíce", "Long-term monthly mean"), data: body, borderWidth: 1.75,
              borderColor: barva("--md-sys-color-secondary"), borderDash: [3, 3], fill: false, pointRadius: 0,
              pointHoverRadius: 0, spanGaps: true, order: 6 }];
  }
}

const V_BUBLINE = new Set(["mereni", "predpoved", "normal-prumer"]);   // starší běhy by bublinu zahltily
const prumer = (krok) => ({
  hodina: [t("Hodinový průměr", "Hourly mean"), t("Během hodiny", "Within the hour")],
  den: [t("Denní průměr", "Daily mean"), t("Během dne", "Within the day")],
  mesic: [t("Měsíční průměr", "Monthly mean"), t("Během měsíce", "Within the month")],
})[krok];

function popisBubliny(polozka, velicina, jednotka, krok) {
  const bod = polozka.raw;
  const hodnota = `${f.cislo(bod.y, velicina)} ${jednotka}`;
  if (polozka.dataset.id !== "mereni") return `${polozka.dataset.label}: ${hodnota}`;
  const zdroj = bod.overeno ? t("ověřená data", "verified data") : t("provozní data", "operational data");
  if (!prumer(krok)) return `${polozka.dataset.label}: ${hodnota} (${zdroj})`;
  const [nazev, behem] = prumer(krok);
  const radky = [`${nazev}: ${hodnota} (${zdroj})`];
  // jen u průměrů z jemnějších dat; ověřené průměry ČHMÚ nejmenší a největší hodnotu nemají
  if (bod.min !== null && bod.max !== null && bod.min !== bod.max) {
    const od = f.cislo(bod.min, velicina), doHodnota = f.cislo(bod.max, velicina);
    radky.push(t(`${behem} od ${od} do ${doHodnota} ${jednotka}`, `${behem} from ${od} to ${doHodnota} ${jednotka}`));
  }
  return radky;
}

// Čáry limitů pro graf: SPA podle veličiny, sucho a úroveň Q50 (ta není 4. stupeň).
export function caryLimitu(limity, velicina) {
  if (!limity || !["H", "Q"].includes(velicina)) return [];
  const pozadi = barva("--md-sys-color-surface-container", 0.85);
  const cary = [];
  const pridej = (hodnota, popis, promenna, carkovane = false, textPromenna = promenna) => {
    if (hodnota === null || hodnota === undefined) return;
    cary.push({ hodnota, popis: `${popis} ${f.cislo(hodnota, velicina)}`, barva: barva(promenna),
                barvaTextu: barva(textPromenna), pozadi, carkovane });
  };
  pridej(limity.sucho, t("sucho", "drought"), "--stav-sucho", true);
  pridej(limity.spa1, t("1. SPA", "Level 1"), "--stav-spa1", false, "--md-sys-color-on-surface");
  pridej(limity.spa2, t("2. SPA", "Level 2"), "--stav-spa2", false, "--md-sys-color-on-surface");
  pridej(limity.spa3, t("3. SPA", "Level 3"), "--stav-spa3");
  pridej(limity.q50, "Q50", "--stav-extremni", true);
  return cary;
}

// --- Menší grafy ---------------------------------------------------------------------

class JednoduchyGraf {
  constructor(canvas, sestav) {
    this.canvas = canvas;
    this.sestav = sestav;                    // funkce, která vrátí konfiguraci Chart.js
    this.chart = new Chart(canvas, sestav());
    aktivni.add(this);
  }

  prekresli() {
    this.chart.destroy();
    this.chart = new Chart(this.canvas, this.sestav());
  }

  znic() {
    this.chart.destroy();
    aktivni.delete(this);
  }
}

// Měrná křivka: průtok (vodorovně) podle vodního stavu (svisle), jak se kreslí v hydrologii.
export function grafKrivky(canvas, krivka, aktualni, limityH) {
  return new JednoduchyGraf(canvas, () => {
    const body = krivka.body.filter((b) => b.q !== null).map((b) => ({ x: b.q, y: b.h }));
    const datasety = [{
      id: "krivka", label: t(`Křivka č. ${krivka.cislo}`, `Curve No. ${krivka.cislo}`), data: body,
      borderColor: barva("--md-sys-color-primary"),
      borderWidth: 2, pointRadius: 0, pointHoverRadius: 3,
    }];
    if (aktualni?.H !== null && aktualni?.H !== undefined && aktualni?.Q !== null && aktualni?.Q !== undefined) {
      datasety.push({
        id: "ted", label: t("Teď", "Now"), data: [{ x: aktualni.Q, y: aktualni.H }], pointRadius: 6, pointHoverRadius: 7,
        backgroundColor: barva("--md-sys-color-tertiary"), borderColor: barva("--md-sys-color-surface"), borderWidth: 2,
        showLine: false,
      });
    }
    return {
      type: "line",
      data: { datasets: datasety },
      plugins: [pluginLimity],
      options: {
        parsing: false,
        interaction: { mode: "nearest", intersect: false },
        scales: {
          x: { type: "linear", title: { display: true, text: f.jednotka(krivka.jednotka_q) },
               ticks: { callback: (h) => f.cislo(h, "Q") } },
          y: { type: "linear", title: { display: true, text: f.jednotka(krivka.jednotka_h) } },
        },
        plugins: {
          limity: { cary: caryLimitu(limityH, "H") },
          tooltip: { callbacks: {
            title: () => "",
            label: (p) => `${p.dataset.label}: ${f.cislo(p.raw.y, "H")} ${f.jednotka(krivka.jednotka_h)} → `
                          + `${f.cislo(p.raw.x, "Q")} ${f.jednotka(krivka.jednotka_q)}`,
          } },
        },
      },
    };
  });
}

// Přesnost předpovědí: o kolik se předpověď ČHMÚ v průměru liší od skutečnosti podle toho, na
// kolik hodin dopředu předpovídá. Pro srovnání odhad bez předpovědi: že platí poslední měření.
export function grafPresnosti(canvas, presnost) {
  return new JednoduchyGraf(canvas, () => {
    const jednotka = f.jednotka(presnost.jednotka);
    const body = presnost.predstih;
    return {
      type: "line",
      data: { datasets: [
        { id: "chmu", label: t("Předpověď ČHMÚ", "CHMI forecast"), data: body.map((p) => ({ x: p.hodin, y: p.abs_chyba })),
          borderColor: barva("--md-sys-color-tertiary"), backgroundColor: barva("--md-sys-color-tertiary"),
          borderWidth: 2.5, pointRadius: 0, pointHoverRadius: 4 },
        { id: "setrvalost", label: t("Bez předpovědi", "No forecast"), data: body.map((p) => ({ x: p.hodin, y: p.setrvalost })),
          borderColor: barva("--md-sys-color-outline"), backgroundColor: barva("--md-sys-color-outline"),
          borderWidth: 2, borderDash: [5, 4], pointRadius: 0, pointHoverRadius: 4 },
      ] },
      options: {
        parsing: false,
        interaction: { mode: "index", intersect: false },
        scales: {
          x: { type: "linear", title: { display: true, text: t("na kolik hodin dopředu", "hours ahead") },
               ticks: { stepSize: 12 } },
          y: { beginAtZero: true, title: { display: true, text: t(`průměrná odchylka [${jednotka}]`, `mean error [${jednotka}]`) },
               ticks: { callback: (h) => f.cislo(h, presnost.velicina) } },
        },
        plugins: {
          tooltip: { callbacks: {
            title: (p) => `${nazevPredstihu(p[0].parsed.x)} (${f.pocet(body[p[0].dataIndex]?.dvojic ?? 0,
              ["porovnání", "porovnání", "porovnání"], ["comparison", "comparisons"])})`,
            label: (p) => `${p.dataset.label}: ${f.cislo(p.parsed.y, presnost.velicina)} ${jednotka}`,
          } },
        },
      },
    };
  });
}

export function nazevPredstihu(hodin) {
  if (hodin === 0) return t("Začátek předpovědi", "Start of the forecast");     // první hodnota běhu, čas vydání
  const kolik = f.pocet(hodin, ["hodinu", "hodiny", "hodin"], ["hour", "hours"]);
  return t(`Na ${kolik} dopředu`, `${kolik} ahead`);
}

// Celé názvy měsíců v 1. pádě do bubliny (zkratky na ose dává Intl prohlížeče).
export const MESICE = ["leden", "únor", "březen", "duben", "květen", "červen", "červenec", "srpen", "září",
                       "říjen", "listopad", "prosinec"];
export const MESICE_EN = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
                          "October", "November", "December"];
const nazevMesice = (mesic) => t(MESICE, MESICE_EN)[mesic - 1];

// Dlouhodobé měsíční průtoky: průměr jako sloupce, nejmenší denní průtok jako vodorovná
// značka, největší jen v bublině (sloupec do 1 830 m³/s by ostatní zmáčkl k nule).
// Na ose zkratky měsíců, v bublině celé názvy.
export function grafMesicnich(canvas, mesicni, zvyraznenyMesic) {
  return new JednoduchyGraf(canvas, () => {
    const nazvy = mesicni.map((m) => formatCasu(new Date(2026, m.mesic - 1, 15).getTime(), { month: "short" }));
    const zvyrazneni = mesicni.map((m) => (m.mesic === zvyraznenyMesic ? barva("--md-sys-color-primary")
                                                                        : barva("--md-sys-color-primary", 0.45)));
    return {
      type: "bar",
      data: {
        labels: nazvy,
        datasets: [
          { label: t("Průměrný denní průtok", "Mean daily discharge"), data: mesicni.map((m) => m.prumer),
            backgroundColor: zvyrazneni,
            borderRadius: 6, order: 2 },
          { type: "line", label: t("Nejmenší denní průtok", "Lowest daily discharge"), data: mesicni.map((m) => m.min),
            showLine: false,
            pointStyle: "line", pointRadius: 8, pointBorderWidth: 2, borderColor: barva("--stav-sucho"), order: 1 },
        ],
      },
      options: {
        scales: {
          // na úzkém displeji raději menší písmo než šikmé popisky
          x: { ticks: { autoSkip: false, maxRotation: 0, font: { size: canvas.clientWidth < 360 ? 10 : 12 } } },
          y: { beginAtZero: true, title: { display: true, text: "m³/s" }, ticks: { callback: (h) => f.cislo(h, "Q") } },
        },
        plugins: { tooltip: { callbacks: {
          title: (p) => (p.length ? nazevMesice(mesicni[p[0].dataIndex].mesic) : ""),
          label: (p) => `${p.dataset.label}: ${f.cislo(p.parsed.y, "Q")} m³/s`,
          afterBody: (p) => `${t("Největší denní průtok", "Highest daily discharge")}: ${f.cislo(mesicni[p[0].dataIndex].max, "Q")} m³/s`,
        } } },
      },
    };
  });
}

// --- Záložka Analýza ----------------------------------------------------------------------

const ROK_OSA = { ticks: { maxRotation: 0, autoSkipPadding: 12 }, grid: { display: false } };
const dni = (n) => f.pocet(n, ["den", "dny", "dní"], ["day", "days"]);

// Úplnost dat: kolik dní má každý rok, ověřené a provozní zvlášť (na sobě).
export function grafUplnosti(canvas, roky) {
  return new JednoduchyGraf(canvas, () => ({
    type: "bar",
    data: {
      labels: roky.map((r) => String(r.rok)),
      datasets: [
        { label: t("ověřená data", "verified data"), data: roky.map((r) => r.overenych),
          backgroundColor: barva("--md-sys-color-primary"), stack: "dni", barPercentage: 1, categoryPercentage: 0.9 },
        { label: t("provozní data", "operational data"), data: roky.map((r) => r.dni - r.overenych),
          backgroundColor: barva("--md-sys-color-tertiary"), stack: "dni", barPercentage: 1, categoryPercentage: 0.9 },
      ],
    },
    options: {
      scales: {
        x: { stacked: true, ...ROK_OSA },
        y: { stacked: true, beginAtZero: true, max: 366, title: { display: true, text: t("dní v roce", "days a year") },
             ticks: { stepSize: 100 } },
      },
      plugins: { tooltip: { mode: "index", intersect: false, callbacks: {
        label: (p) => `${p.dataset.label}: ${dni(p.parsed.y)}`,
        footer: (p) => {
          const r = roky[p[0].dataIndex];
          return r.probiha ? t(`rok právě běží (${dni(r.dni_v_roce)} od 1. 1.)`, `the year is in progress (${dni(r.dni_v_roce)} since 1 Jan)`)
                           : t(`z ${dni(r.dni_v_roce)} roku`, `of ${dni(r.dni_v_roce)} in the year`);
        },
      } } },
    },
  }));
}

// Rok v měsících: obvyklé rozpětí měsíčních průměrů (pásmo), medián a poslední rok řady.
export function grafMesicu(canvas, mesice, { velicina, jednotka, rok, pasmo }) {
  return new JednoduchyGraf(canvas, () => {
    const nazvy = mesice.map((m) => formatCasu(new Date(2026, m.mesic - 1, 15).getTime(), { month: "short" }));
    const pasmoNazev = pasmo === "p10_p90" ? t("obvyklé rozpětí (8 z 10 let)", "usual range (8 years out of 10)")
                                          : t("rozpětí ostatních let", "range of the other years");
    return {
      type: "line",
      data: {
        labels: nazvy,
        datasets: [
          { id: "dolni", label: pasmoNazev, data: mesice.map((m) => m.dolni), borderWidth: 0, pointRadius: 0,
            pointHoverRadius: 0, fill: false },
          { id: "horni", label: pasmoNazev, data: mesice.map((m) => m.horni), borderWidth: 0, pointRadius: 0,
            pointHoverRadius: 0, fill: "-1", backgroundColor: barva("--md-sys-color-primary", 0.16) },
          { id: "median", label: t("medián (obvyklá hodnota)", "median (typical value)"), data: mesice.map((m) => m.median),
            borderColor: barva("--md-sys-color-outline"), borderDash: [5, 4], borderWidth: 2, pointRadius: 0, pointHoverRadius: 4 },
          { id: "letos", label: String(rok), data: mesice.map((m) => m.letos), borderColor: barva("--md-sys-color-primary"),
            backgroundColor: barva("--md-sys-color-primary"), borderWidth: 2.5, pointRadius: 3, pointHoverRadius: 5,
            spanGaps: false },
        ],
      },
      options: {
        interaction: { mode: "index", intersect: false },
        scales: {
          x: { ticks: { autoSkip: false, maxRotation: 0, font: { size: canvas.clientWidth < 360 ? 10 : 12 } } },
          y: { beginAtZero: velicina === "Q", title: { display: true, text: jednotka },
               ticks: { callback: (h) => f.cislo(h, velicina) } },
        },
        plugins: { tooltip: {
          filter: (p) => p.dataset.id === "median" || p.dataset.id === "letos",
          callbacks: {
            title: (p) => (p.length ? nazevMesice(mesice[p[0].dataIndex].mesic) : ""),
            label: (p) => `${p.dataset.label}: ${f.cislo(p.parsed.y, velicina)} ${jednotka}`,
            footer: (p) => {
              const m = mesice[p[0]?.dataIndex];
              return m?.dolni === null || m?.dolni === undefined ? ""
                : `${pasmoNazev}: ${f.cislo(m.dolni, velicina)} – ${f.cislo(m.horni, velicina)} ${jednotka}`;
            },
          },
        } },
      },
    };
  });
}

// Vývoj po letech: roční hodnota (sloupce) a klouzavý průměr za 10 let (čára).
// klic: "prumer", "maximum" nebo "minimum".
export function grafRoku(canvas, roky, { velicina, jednotka, klic }) {
  return new JednoduchyGraf(canvas, () => {
    const nazev = { prumer: t("roční průměr", "annual mean"), maximum: t("roční maximum (denní průměr)", "annual maximum (daily mean)"),
                    minimum: t("roční minimum (denní průměr)", "annual minimum (daily mean)") }[klic];
    const sloupce = { prumer: barva("--md-sys-color-primary", 0.35), maximum: barva("--stav-spa2", 0.45),
                      minimum: barva("--stav-sucho", 0.45) }[klic];
    return {
      type: "bar",
      data: {
        labels: roky.map((r) => String(r.rok)),
        datasets: [
          { id: "rok", label: nazev, data: roky.map((r) => r[klic]), backgroundColor: sloupce, order: 2,
            barPercentage: 1, categoryPercentage: 0.85 },
          { id: "klouzavy", type: "line", label: t("průměr posledních 10 let", "mean of the last 10 years"),
            data: roky.map((r) => r.klouzavy?.[klic] ?? null), borderColor: barva("--md-sys-color-primary"),
            backgroundColor: barva("--md-sys-color-primary"), borderWidth: 2.5, pointRadius: 0, pointHoverRadius: 4,
            spanGaps: false, order: 1 },
        ],
      },
      options: {
        interaction: { mode: "index", intersect: false },
        scales: {
          x: ROK_OSA,
          y: { beginAtZero: velicina === "Q", title: { display: true, text: jednotka },
               ticks: { callback: (h) => f.cislo(h, velicina) } },
        },
        plugins: { tooltip: { callbacks: {
          label: (p) => `${p.dataset.label}: ${p.parsed.y === null ? "–" : `${f.cislo(p.parsed.y, velicina)} ${jednotka}`}`,
          footer: (p) => {
            const r = roky[p[0]?.dataIndex];
            return klic === "prumer" || !r ? "" : f.datum(r[`${klic}_datum`]);
          },
        } } },
      },
    };
  });
}

// Kolik dní v roce byl denní průměr ve stupni povodňové aktivity nebo v suchu (na sobě).
export function grafDnu(canvas, roky) {
  return new JednoduchyGraf(canvas, () => {
    const rady = [["sucho", t("sucho", "drought"), "--stav-sucho"], ["spa1", t("1. SPA", "Level 1"), "--stav-spa1"],
                  ["spa2", t("2. SPA", "Level 2"), "--stav-spa2"], ["spa3", t("3. SPA", "Level 3"), "--stav-spa3"],
                  ["extremni", t("extrémní povodeň", "extreme flood"), "--stav-extremni"]];
    return {
      type: "bar",
      data: {
        labels: roky.map((r) => String(r.rok)),
        datasets: rady.map(([kod, popis, promenna]) => ({
          label: popis, data: roky.map((r) => r[kod]), backgroundColor: barva(promenna), stack: "dni",
          barPercentage: 1, categoryPercentage: 0.85,
        })),
      },
      options: {
        scales: {
          x: { stacked: true, ...ROK_OSA },
          y: { stacked: true, beginAtZero: true, title: { display: true, text: t("dní v roce", "days a year") } },
        },
        plugins: { tooltip: { mode: "index", intersect: false,
          filter: (p) => p.parsed.y > 0,
          callbacks: {
            label: (p) => `${p.dataset.label}: ${dni(p.parsed.y)}`,
            footer: (p) => (p.length ? t(`dní s daty: ${roky[p[0].dataIndex].dni}`, `days with data: ${roky[p[0].dataIndex].dni}`) : ""),
          },
        } },
      },
    };
  });
}

function rozpeti(serie) {
  const casy = serie.flatMap((s) => s.body.map((b) => new Date(b.cas).getTime()));
  return casy.length ? Math.max(...casy) - Math.min(...casy) : 0;
}

// Srovnání dvou stanic: denní průměry v čase (serie: [{nazev, body: [{cas, hodnota}]}]).
export function grafSrovnani(canvas, serie, { velicina, jednotka }) {
  return new JednoduchyGraf(canvas, () => {
    const barvy = ["--md-sys-color-primary", "--md-sys-color-tertiary"];
    return {
      type: "line",
      data: { datasets: serie.map((s, i) => ({
        label: s.nazev, data: s.body.map((b) => ({ x: new Date(b.cas).getTime(), y: b.hodnota })),
        borderColor: barva(barvy[i]), backgroundColor: barva(barvy[i]), borderWidth: 2, pointRadius: 0, pointHoverRadius: 4,
        borderDash: i ? [6, 3] : [], spanGaps: MEZERA.den,
      })) },
      options: {
        parsing: false,
        interaction: { mode: "x", intersect: false },
        scales: {
          // u roku popisky po měsících („led 2025“), u kratšího období po dnech
          x: { type: "time", time: { unit: rozpeti(serie) > 90 * 864e5 ? "month" : undefined },
               ticks: { maxRotation: 0, autoSkipPadding: 16 } },
          y: { beginAtZero: velicina === "Q", title: { display: true, text: jednotka },
               ticks: { callback: (h) => f.cislo(h, velicina) } },
        },
        plugins: { tooltip: { callbacks: {
          title: (p) => (p.length ? formatCasu(p[0].parsed.x, "den") : ""),
          label: (p) => `${p.dataset.label}: ${f.cislo(p.parsed.y, velicina)} ${jednotka}`,
        } } },
      },
    };
  });
}
