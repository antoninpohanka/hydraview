// Grafy nad Chart.js 4: časové řady s předpovědí a limity, měrná křivka, přesnost, ledové jevy a grafy pro Analýzu.

import { formatCasu, nastavCasovouOsu } from "./casova-osa.js";
import * as f from "./format.js";
import { t } from "./jazyk.js";

const Chart = window.Chart;
nastavCasovouOsu(Chart);

// Canvas neumí CSS var() ani light-dark(), barvy si proto vyčítáme přes skrytý element.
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
  Chart.defaults.animation = false;
  Chart.defaults.maintainAspectRatio = false;
  // Dotyky řeší vlastní pluginDotyk (směrový zámek + podržení), aby přejíždění nekolidovalo se scrollováním.
  Chart.defaults.events = ["mousemove", "mouseout", "click"];
  Chart.defaults.plugins.legend.display = false;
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

// Dotykové ovládání grafů (směrový zámek + podržení prstu ~200 ms + ťuknutí)

export const DOTYK = { prah: 7, drzeni: 200, potlaceni: 450, tolerancePlochy: 12 };

export function pripojDotyk(prvek, { ukaz, uvnitr = () => true }, volby = {}) {
  const prah = volby.prah ?? DOTYK.prah;
  const drzeni = volby.drzeni ?? DOTYK.drzeni;
  const potlaceni = volby.potlaceni ?? DOTYK.potlaceni;
  const nastavCasovac = volby.nastavCasovac ?? ((fn, prodleva) => setTimeout(fn, prodleva));
  const zrusCasovacFn = volby.zrusCasovac ?? ((id) => clearTimeout(id));
  const ted = volby.ted ?? (() => Date.now());
  const ac = new AbortController();
  const { signal } = ac;

  let rezim = null;     // null | "ceka" | "graf" | "scroll"
  let start = null;     // { x, y }
  let posledni = null;  // { x, y }
  let casovac = null;
  let potlacMysDo = 0;

  const zrusCasovac = () => {
    if (casovac !== null) {
      zrusCasovacFn(casovac);
      casovac = null;
    }
  };

  const reset = (potlacit = false) => {
    zrusCasovac();
    rezim = null;
    start = null;
    posledni = null;
    if (potlacit) potlacMysDo = ted() + potlaceni;
  };

  prvek.addEventListener("touchstart", (u) => {
    if (u.touches.length !== 1) {
      reset(rezim !== null);
      return;
    }
    zrusCasovac();
    const d = u.touches[0];
    start = { x: d.clientX, y: d.clientY };
    posledni = { ...start };
    rezim = "ceka";
    if (uvnitr(start.x, start.y)) {
      casovac = nastavCasovac(() => {
        casovac = null;
        if (rezim !== "ceka" || !posledni) return;
        rezim = "graf";
        ukaz(posledni.x, posledni.y, true);
      }, drzeni);
    }
  }, { passive: true, signal });

  prvek.addEventListener("touchmove", (u) => {
    if (!rezim || u.touches.length !== 1) {
      if (rezim) reset(true);
      return;
    }
    const d = u.touches[0];
    const x = d.clientX, y = d.clientY;
    posledni = { x, y };
    if (rezim === "ceka") {
      const dx = x - start.x, dy = y - start.y;
      if (Math.hypot(dx, dy) < prah) return;
      zrusCasovac();
      if (Math.abs(dx) > Math.abs(dy)) {
        rezim = "graf";
      } else {
        rezim = "scroll";
        return;
      }
    }
    if (rezim === "graf") {
      if (u.cancelable) u.preventDefault();
      ukaz(x, y, true);
    }
  }, { passive: false, signal });

  const konec = (u) => {
    if (!rezim) return;
    if (u.type === "touchend" && rezim === "ceka" && posledni) {
      const { x, y } = posledni;
      reset(true);
      ukaz(x, y, false);
      return;
    }
    reset(true);
  };
  prvek.addEventListener("touchend", konec, { passive: true, signal });
  prvek.addEventListener("touchcancel", konec, { passive: true, signal });

  // dlouhé podržení prstu na plátně nemá otevírat kontextové menu obrázku (pravý klik myší zůstane)
  prvek.addEventListener("contextmenu", (u) => {
    if (rezim === "graf" || rezim === "ceka" || ted() < potlacMysDo) u.preventDefault();
  }, { signal });

  return {
    potlacenaMys: () => rezim !== null || ted() < potlacMysDo,
    znic: () => {
      zrusCasovac();
      ac.abort();
      rezim = null;
      start = null;
      posledni = null;
    },
  };
}

const dotyky = new Map();

function skryjBublinu(chart) {
  chart.canvas?.dispatchEvent(Object.assign(new Event("mouseout"), { clientX: -1, clientY: -1 }));
}

function uvnitrPlochy(chart, clientX, clientY) {
  const plocha = chart.chartArea;
  if (!plocha || !chart.canvas) return false;
  const rect = chart.canvas.getBoundingClientRect();
  const x = clientX - rect.left, y = clientY - rect.top;
  const tol = DOTYK.tolerancePlochy;
  return x >= plocha.left - tol && x <= plocha.right + tol
    && y >= plocha.top - tol && y <= plocha.bottom + tol;
}

function maBublinu(chart) {
  return Boolean(chart.tooltip?.getActiveElements?.().length || chart.tooltip?.opacity > 0);
}

function posliBod(chart, clientX, clientY, omezit) {
  const canvas = chart.canvas;
  if (!canvas) return;
  for (const jiny of dotyky.keys()) {
    if (jiny !== chart && maBublinu(jiny)) skryjBublinu(jiny);
  }
  if (!omezit && !uvnitrPlochy(chart, clientX, clientY)) {
    if (maBublinu(chart)) skryjBublinu(chart);
    return;
  }
  let x = clientX, y = clientY;
  const plocha = chart.chartArea;
  if (plocha && plocha.right > plocha.left && plocha.bottom > plocha.top) {
    const rect = canvas.getBoundingClientRect();
    const minX = rect.left + Math.ceil(plocha.left);
    const maxX = rect.left + Math.floor(plocha.right);
    const minY = rect.top + Math.ceil(plocha.top);
    const maxY = rect.top + Math.floor(plocha.bottom);
    if (minX <= maxX) x = Math.max(minX, Math.min(maxX, x));
    if (minY <= maxY) y = Math.max(minY, Math.min(maxY, y));
  }
  canvas.dispatchEvent(Object.assign(new Event("mousemove"), { clientX: x, clientY: y }));
}

// ťuknutí mimo graf zavře otevřenou bublinu i na iOS Safari, které neposílá mouseout na neklikací prvky
let vnejsiDotyk = null;
document.addEventListener("touchstart", (u) => {
  if (u.touches.length !== 1 || !dotyky.size) { vnejsiDotyk = null; return; }
  const d = u.touches[0];
  vnejsiDotyk = { cil: u.target, x: d.clientX, y: d.clientY };
}, { passive: true });
document.addEventListener("touchmove", (u) => {
  if (!vnejsiDotyk) return;
  const d = u.touches[0];
  if (!d || Math.hypot(d.clientX - vnejsiDotyk.x, d.clientY - vnejsiDotyk.y) > DOTYK.prah) vnejsiDotyk = null;
}, { passive: true });
document.addEventListener("touchend", () => {
  if (!vnejsiDotyk) return;
  const { cil } = vnejsiDotyk;
  vnejsiDotyk = null;
  for (const chart of dotyky.keys()) {
    if (chart.canvas !== cil && maBublinu(chart)) skryjBublinu(chart);
  }
}, { passive: true });
document.addEventListener("touchcancel", () => { vnejsiDotyk = null; }, { passive: true });

const pluginDotyk = {
  id: "dotyk",
  afterInit(chart) {
    if (!chart.canvas) return;
    dotyky.set(chart, pripojDotyk(chart.canvas, {
      ukaz: (x, y, omezit) => posliBod(chart, x, y, omezit),
      uvnitr: (x, y) => uvnitrPlochy(chart, x, y),
    }));
  },
  beforeEvent(chart, { event }) {
    const stav = dotyky.get(chart);
    if (stav && event.native?.isTrusted && event.native.type !== "mouseout" && stav.potlacenaMys()) {
      return false;
    }
  },
  beforeDestroy(chart) {
    dotyky.get(chart)?.znic();
    dotyky.delete(chart);
  },
};
Chart.register(pluginDotyk);

// evidence běžících grafů pro hromadné překreslení při změně motivu/jazyka
const aktivni = new Set();
export function prekresliVse() {
  nastavVychozi();
  for (const graf of aktivni) graf.prekresli();
}

// Vlastní pluginy pro Chart.js (čáry limitů a svislice posledního měření)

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
    // nejbližší limit nad horním okrajem osy ukážeme jako štítek vlevo nahoře
    const nad = cary.filter((c) => y.getPixelForValue(c.hodnota) < plocha.top - 1)
                    .sort((a, b) => a.hodnota - b.hodnota)[0];
    if (nad) {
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
      if (pozice < plocha.top - 1 || pozice > plocha.bottom + 1) continue;
      ctx.strokeStyle = cara.barva;
      ctx.lineWidth = 1.5;
      ctx.setLineDash(cara.carkovane ? [6, 4] : []);
      ctx.beginPath();
      ctx.moveTo(plocha.left, pozice);
      ctx.lineTo(plocha.right, pozice);
      ctx.stroke();
      const text = cara.popis;
      const sirka = ctx.measureText(text).width + 8;
      const pod = pozice - 16 < plocha.top;
      const horni = pod ? pozice + 2 : pozice - 16;
      ctx.fillStyle = cara.pozadi;
      ctx.fillRect(plocha.right - sirka - 2, horni, sirka, 15);
      ctx.fillStyle = cara.barvaTextu;
      ctx.fillText(text, plocha.right - 6, horni + 14);
    }
    ctx.restore();
  },
};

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

// Vyřadí překrývající se popisky na časové ose; přednost mají hlavní (major) popisky.
export function vyberBezPrekryvu(polozky, mezera = 12) {
  const vybrane = [];
  for (const p of polozky) {
    const posledni = vybrane[vybrane.length - 1];
    if (!posledni || p.levy >= posledni.pravy + mezera) {
      vybrane.push(p);
      continue;
    }
    if (!p.major) continue;
    let k = vybrane.length;
    while (k > 0 && vybrane[k - 1].pravy + mezera > p.levy) k--;
    if (vybrane.slice(k).some((v) => v.major)) continue;
    vybrane.length = k;
    vybrane.push(p);
  }
  return vybrane;
}

// Chart.js při jednom major ticku nechává těsně vedle něj i první popisek osy; po layoutu kolize vyčistíme.
const pluginBezPrekryvu = {
  id: "bezPrekryvu",
  afterLayout(chart) {
    for (const osa of Object.values(chart.scales)) {
      if (!osa.isHorizontal() || osa.type !== "time" || !osa.ticks?.length) continue;
      const ctx = osa.ctx;
      const mezera = osa.options.ticks?.autoSkipPadding ?? 12;
      ctx.save();
      const polozky = osa.ticks.map((tick, i) => {
        ctx.font = osa._resolveTickFontOptions(i).string;
        const radky = Array.isArray(tick.label) ? tick.label : [String(tick.label ?? "")];
        const sirka = Math.max(0, ...radky.map((r) => ctx.measureText(r).width));
        const x = osa.getPixelForTick(i);
        return { tick, major: Boolean(tick.major), levy: x - sirka / 2, pravy: x + sirka / 2 };
      });
      ctx.restore();
      const vybrane = vyberBezPrekryvu(polozky, mezera);
      if (vybrane.length !== osa.ticks.length) {
        osa.ticks = vybrane.map((p) => {
          delete p.tick.$context;
          return p.tick;
        });
        osa._labelSizes = null;
        osa._labelItems = null;
        osa._gridLineItems = null;
      }
    }
  },
};

// Hlavní graf časové řady

// maximální mezera pro spojení bodů čarou (delší mezera se vykreslí jako výpadek)
const MEZERA = { puvodni: 25 * 60e3, hodina: 2.5 * 36e5, den: 2.5 * 864e5, mesic: 70 * 864e5 };
const FORMAT_BUBLINY = { puvodni: "denACas", hodina: "denACas", den: "den", mesic: "mesic" };

const ms = (text) => new Date(text).getTime();

// Bod bez souseda blíž než mezera by čára nespojila a bez bodu by zmizel (řidší měření, výpadky),
// takový bod proto kreslíme malou tečkou.
export function polomeryOsamelych(body, mezera, polomer = 2.5) {
  if (body.length === 1) return 3;
  return body.map((b, i) => {
    const pred = i > 0 ? b.x - body[i - 1].x : Infinity;
    const po = i < body.length - 1 ? body[i + 1].x - b.x : Infinity;
    return pred > mezera && po > mezera ? polomer : 0;
  });
}

// Řady s řidším nebo nepravidelným měřením (polské stanice mezi stahováními z API IMGW mívají i hodinové mezery)
// spojujeme čarou až do 2,5násobku typického kroku řady, nejvýš ale 6 hodin.
export function mezeraRady(body, krok) {
  const zaklad = MEZERA[krok] ?? MEZERA.puvodni;
  if (krok !== "puvodni" || body.length < 3) return zaklad;
  const kroky = body.slice(1).map((b, i) => b.x - body[i].x).sort((a, b) => a - b);
  const median = kroky[Math.floor(kroky.length / 2)];
  return Math.min(Math.max(zaklad, 2.5 * median), 6 * 36e5);
}

// přidá drobný okraj na ose Y (průtok Q nesmí pod nulu, vodní stav H může)
export function okrajOsy(osa, velicina) {
  if (!Number.isFinite(osa.min) || !Number.isFinite(osa.max)) return;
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

    const mereni = rada.body.map((b) => ({ x: ms(b.cas), y: b.hodnota, overeno: b.overeno, min: b.min, max: b.max }));
    const mezera = mezeraRady(mereni, rada.krok);
    datasety.push({
      id: "mereni", label: velicina ? f.nazevVeliciny(velicina) : t("Měření", "Measurement"), data: mereni,
      borderColor: barva("--md-sys-color-primary"), backgroundColor: barva("--md-sys-color-primary"),
      borderWidth: 2, pointRadius: polomeryOsamelych(mereni, mezera), pointHoverRadius: 4,
      spanGaps: mezera, order: 1,
    });

    // dlouhodobé měsíční průměry: u českých stanic průtok (ČHMÚ), u polských průtok i vodní stav (IMGW)
    if (volby.normal && normal?.length && ["H", "Q"].includes(velicina)) {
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
      plugins: [pluginLimity, pluginTed, pluginBezPrekryvu],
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

  // schodovitá čára dlouhodobých měsíčních průměrů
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

const V_BUBLINE = new Set(["mereni", "predpoved", "normal-prumer"]);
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
  if (bod.min !== null && bod.max !== null && bod.min !== bod.max) {
    const od = f.cislo(bod.min, velicina), doHodnota = f.cislo(bod.max, velicina);
    radky.push(t(`${behem} od ${od} do ${doHodnota} ${jednotka}`, `${behem} from ${od} to ${doHodnota} ${jednotka}`));
  }
  return radky;
}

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
  // polské stanice: výstražný (stan ostrzegawczy) a poplachový stav (stan alarmowy) podle IMGW
  pridej(limity.vystrazny, t("výstražný", "warning"), "--stav-pl-vystrazny", false, "--md-sys-color-on-surface");
  pridej(limity.poplachovy, t("poplachový", "alarm"), "--stav-pl-poplachovy");
  return cary;
}

// Menší grafy v detailu (měrná křivka, přesnost, měsíční průměry)

export class JednoduchyGraf {
  constructor(canvas, sestav) {
    this.canvas = canvas;
    this.sestav = sestav;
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
        id: "ted", label: t("Aktuální stav", "Current state"), data: [{ x: aktualni.Q, y: aktualni.H }], pointRadius: 6, pointHoverRadius: 7,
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
        { id: "setrvalost", label: t("Model setrvalosti", "Persistence baseline"), data: body.map((p) => ({ x: p.hodin, y: p.setrvalost })),
          borderColor: barva("--md-sys-color-outline"), backgroundColor: barva("--md-sys-color-outline"),
          borderWidth: 2, borderDash: [5, 4], pointRadius: 0, pointHoverRadius: 4 },
      ] },
      options: {
        parsing: false,
        interaction: { mode: "index", intersect: false },
        scales: {
          x: { type: "linear", title: { display: true, text: t("předstih předpovědi [h]", "forecast lead time [h]") },
               ticks: { stepSize: 12 } },
          y: { beginAtZero: true, title: { display: true, text: t(`průměrná absolutní chyba (MAE) [${jednotka}]`, `mean absolute error (MAE) [${jednotka}]`) },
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
  if (hodin === 0) return t("Počátek předpovědi (0 h)", "Forecast origin (0 h)");
  const kolik = f.pocet(hodin, ["hodina", "hodiny", "hodin"], ["hour", "hours"]);
  return t(`Předstih ${kolik}`, `Lead time: ${kolik}`);
}

export const MESICE = ["leden", "únor", "březen", "duben", "květen", "červen", "červenec", "srpen", "září",
                       "říjen", "listopad", "prosinec"];
export const MESICE_EN = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
                          "October", "November", "December"];
const nazevMesice = (mesic) => t(MESICE, MESICE_EN)[mesic - 1];

// Popisky měsíčních charakteristik: ČHMÚ uvádí nejnižší a nejvyšší denní průtok měsíce, IMGW nejnižší a nejvyšší
// hodnotu z měsíčních minim a maxim (u průtoku i okamžité kulminace).
function popiskyMesicnich(velicina, zdroj) {
  if (velicina === "H") {
    return [t("Průměrný vodní stav", "Mean water level"), t("Nejnižší vodní stav v měsíci", "Lowest water level in the month"),
            t("Nejvyšší vodní stav v měsíci", "Highest water level in the month")];
  }
  if (zdroj === "imgw") {
    return [t("Průměrný průtok", "Mean discharge"), t("Nejnižší průtok v měsíci", "Lowest discharge in the month"),
            t("Nejvyšší průtok v měsíci", "Highest discharge in the month")];
  }
  return [t("Průměrný denní průtok", "Mean daily discharge"), t("Nejnižší denní průtok", "Lowest daily discharge"),
          t("Nejvyšší denní průtok", "Highest daily discharge")];
}

// maximum nedáváme jako sloupec (zmáčklo by průměry k nule), je jen v tooltipu;
// vodní stav nemá přirozenou nulu (nula vodočtu je dohodnutá), proto ho kreslíme čarou, ne sloupci
export function grafMesicnich(canvas, mesicni, zvyraznenyMesic, { velicina = "Q", zdroj = "chmu" } = {}) {
  return new JednoduchyGraf(canvas, () => {
    const nazvy = mesicni.map((m) => formatCasu(new Date(2026, m.mesic - 1, 15).getTime(), { month: "short" }));
    const zvyrazneni = mesicni.map((m) => (m.mesic === zvyraznenyMesic ? barva("--md-sys-color-primary")
                                                                        : barva("--md-sys-color-primary", 0.45)));
    const [prumerny, nejnizsi, nejvyssi] = popiskyMesicnich(velicina, zdroj);
    const jednotka = velicina === "H" ? "cm" : "m³/s";
    const stav = velicina === "H";
    return {
      type: "bar",
      data: {
        labels: nazvy,
        datasets: [
          stav
            ? { type: "line", label: prumerny, data: mesicni.map((m) => m.prumer), borderColor: barva("--md-sys-color-primary"),
                backgroundColor: zvyrazneni, borderWidth: 2, pointRadius: mesicni.map((m) => (m.mesic === zvyraznenyMesic ? 6 : 4)),
                pointHoverRadius: 6, order: 2 }
            : { label: prumerny, data: mesicni.map((m) => m.prumer), backgroundColor: zvyrazneni, borderRadius: 6, order: 2 },
          { type: "line", label: nejnizsi, data: mesicni.map((m) => m.min),
            showLine: false,
            pointStyle: "line", pointRadius: 8, pointBorderWidth: 2, borderColor: barva("--stav-sucho"), order: 1 },
        ],
      },
      options: {
        interaction: { mode: "index", intersect: false },
        scales: {
          x: { ticks: { autoSkip: false, maxRotation: 0, font: { size: canvas.clientWidth < 360 ? 10 : 12 } } },
          y: { beginAtZero: !stav, title: { display: true, text: jednotka },
               ticks: { callback: (h) => f.cislo(h, velicina) } },
        },
        plugins: { tooltip: { callbacks: {
          title: (p) => (p.length ? nazevMesice(mesicni[p[0].dataIndex].mesic) : ""),
          label: (p) => `${p.dataset.label}: ${f.cislo(p.parsed.y, velicina)} ${jednotka}`,
          afterBody: (p) => `${nejvyssi}: ${f.cislo(mesicni[p[0].dataIndex].max, velicina)} ${jednotka}`,
        } } },
      },
    };
  });
}

// Grafy pro záložku Analýza

const ROK_OSA = { ticks: { maxRotation: 0, autoSkipPadding: 12 }, grid: { display: false } };
const dni = (n) => f.pocet(n, ["den", "dny", "dní"], ["day", "days"]);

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
          return r.probiha ? t(`probíhající rok (${dni(r.dni_v_roce)} od 1. 1.)`, `ongoing year (${dni(r.dni_v_roce)} since 1 Jan)`)
                           : t(`z ${dni(r.dni_v_roce)} roku`, `of ${dni(r.dni_v_roce)} in the year`);
        },
      } } },
    },
  }));
}

export function grafMesicu(canvas, mesice, { velicina, jednotka, rok, pasmo }) {
  return new JednoduchyGraf(canvas, () => {
    const nazvy = mesice.map((m) => formatCasu(new Date(2026, m.mesic - 1, 15).getTime(), { month: "short" }));
    const pasmoNazev = pasmo === "p10_p90" ? t("10.–90. percentil", "10th–90th percentile")
                                          : t("rozpětí min–max", "min–max range");
    return {
      type: "line",
      data: {
        labels: nazvy,
        datasets: [
          { id: "dolni", label: pasmoNazev, data: mesice.map((m) => m.dolni), borderWidth: 0, pointRadius: 0,
            pointHoverRadius: 0, fill: false },
          { id: "horni", label: pasmoNazev, data: mesice.map((m) => m.horni), borderWidth: 0, pointRadius: 0,
            pointHoverRadius: 0, fill: "-1", backgroundColor: barva("--md-sys-color-primary", 0.16) },
          { id: "median", label: t("medián referenčních let", "reference median"), data: mesice.map((m) => m.median),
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
          { id: "klouzavy", type: "line", label: t("10letý klouzavý průměr", "10-year moving average"),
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

// Řady grafu dní ve stavech: u českých stanic stupně SPA, u polských výstražný a poplachový stav IMGW.
export function radyDnu(druh = "chmu") {
  if (druh === "imgw") {
    return [["sucho", t("sucho", "drought"), "--stav-sucho"],
            ["pl_vystrazny", t("výstražný stav", "warning level"), "--stav-pl-vystrazny"],
            ["pl_poplachovy", t("poplachový stav", "alarm level"), "--stav-pl-poplachovy"]];
  }
  return [["sucho", t("sucho", "drought"), "--stav-sucho"], ["spa1", t("1. SPA", "Level 1"), "--stav-spa1"],
          ["spa2", t("2. SPA", "Level 2"), "--stav-spa2"], ["spa3", t("3. SPA", "Level 3"), "--stav-spa3"],
          ["extremni", t("extrémní povodeň", "extreme flood"), "--stav-extremni"]];
}

export function grafDnu(canvas, roky, druh = "chmu") {
  return new JednoduchyGraf(canvas, () => {
    const rady = radyDnu(druh);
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

export function grafSrovnani(canvas, serie, { velicina, jednotka }) {
  return new JednoduchyGraf(canvas, () => {
    const barvy = ["--md-sys-color-primary", "--md-sys-color-tertiary"];
    return {
      type: "line",
      plugins: [pluginBezPrekryvu],
      data: { datasets: serie.map((s, i) => ({
        label: s.nazev, data: s.body.map((b) => ({ x: new Date(b.cas).getTime(), y: b.hodnota })),
        borderColor: barva(barvy[i]), backgroundColor: barva(barvy[i]), borderWidth: 2, pointRadius: 0, pointHoverRadius: 4,
        borderDash: i ? [6, 3] : [], spanGaps: MEZERA.den,
      })) },
      options: {
        parsing: false,
        interaction: { mode: "x", intersect: false },
        scales: {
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
