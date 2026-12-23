// Ledové jevy polských stanic (IMGW): skupiny jevů, doplnění zim bez záznamu, kalendář jedné zimy a graf po zimách.
// Rok je vždy hydrologický (zima 2009/10 patří do hydrologického roku 2010, ten začíná 1. listopadu 2009).

import { formatCasu } from "./casova-osa.js";
import * as f from "./format.js";
import { JednoduchyGraf, barva } from "./graf.js";
import { anglicky, t } from "./jazyk.js";

// pořadí od nejmírnějšího jevu po nejzávažnější, barvy jsou pořadová škála z tokens.css
export const SKUPINY_LEDU = [
  { kod: "plovouci", barva: "--led-plovouci", cs: "Plovoucí led (kaše, kry)", en: "Floating ice (slush, floes)" },
  { kod: "brehovy", barva: "--led-brehovy", cs: "Břehový led", en: "Border ice" },
  { kod: "pokryvka", barva: "--led-pokryvka", cs: "Ledová pokrývka", en: "Ice cover" },
  { kod: "zacpa", barva: "--led-zacpa", cs: "Ledová zácpa nebo nápěch", en: "Ice jam" },
];
export const nazevSkupiny = (kod) => {
  const skupina = SKUPINY_LEDU.find((s) => s.kod === kod);
  return skupina ? t(skupina.cs, skupina.en) : kod ?? "";
};

// anglické názvy kódů jevů (české a polské posílá API)
const KODY_EN = {
  1: "frazil slush", 2: "ice floes", 3: "border ice", 4: "ice cover", 5: "ice jam", 6: "border ice and slush",
  7: "border ice and floes", 8: "slush and floes", 9: "frazil jam", 32: "ice in bays", 41: "water on ice",
  42: "drifting ice", 43: "rotten ice",
};
export const nazevJevu = (den) => (anglicky() ? KODY_EN[den.kod] ?? den.nazev : den.nazev);

// "2010" -> "2009/10"
export function nazevZimy(rok) {
  return `${rok - 1}/${String(rok % 100).padStart(2, "0")}`;
}

export function hydrologickyRok(datum) {
  const [rok, mesic] = datum.slice(0, 7).split("-").map(Number);
  return mesic >= 11 ? rok + 1 : rok;
}

// Zimy bez záznamu IMGW neuvádí, v rozsahu od-do je doplníme nulami (graf pak nemá mezery mezi sloupci).
export function doplnZimy(zimy, od, doRoku) {
  const podle = new Map(zimy.map((z) => [z.rok, z]));
  const prvni = Math.min(od ?? Infinity, ...zimy.map((z) => z.rok));
  const posledni = Math.max(doRoku ?? -Infinity, ...zimy.map((z) => z.rok));
  if (!Number.isFinite(prvni) || !Number.isFinite(posledni)) return [];
  const vysledek = [];
  for (let rok = prvni; rok <= posledni; rok++) {
    vysledek.push(podle.get(rok) ?? { rok, dni_ledu: 0, dni_zarustani: 0, plovouci: 0, brehovy: 0, pokryvka: 0, zacpa: 0,
                                      max_tloustka: null, prvni: null, posledni: null, bez_zaznamu: true });
  }
  return vysledek;
}

// Zimy od-do rozdělené po desetiletích jako u klimatických normálů (hydrologické roky 1981 až 1990 atd.).
// Krátký okraj řady (méně než 5 zim) připojíme k sousednímu desetiletí, aby průměr nestál na jedné či dvou zimách.
export function desetiletiZim(prvni, posledni) {
  const useky = [];
  for (let od = Math.floor((prvni - 1) / 10) * 10 + 1; od <= posledni; od += 10) {
    useky.push([Math.max(od, prvni), Math.min(od + 9, posledni)]);
  }
  if (useky.length > 1 && useky[0][1] - useky[0][0] < 4) useky.splice(0, 2, [useky[0][0], useky[1][1]]);
  if (useky.length > 1 && useky.at(-1)[1] - useky.at(-1)[0] < 4) useky.splice(-2, 2, [useky.at(-2)[0], useky.at(-1)[1]]);
  return useky;
}

// Průměrný počet dní s ledem za zimu v daném rozsahu (zimy bez záznamu jako nula).
export function prumerDniLedu(zimy, od, doRoku) {
  const vyber = zimy.filter((z) => z.rok >= od && z.rok <= doRoku);
  return vyber.length ? vyber.reduce((soucet, z) => soucet + z.dni_ledu, 0) / vyber.length : null;
}

export function legendaLedu() {
  return SKUPINY_LEDU.map((s) => `<span><b style="color:var(${s.barva})">■</b> ${f.bezpecne(t(s.cs, s.en))}</span>`).join("");
}

// Popis jednoho dne do bublinky kalendáře: jev (polsky), podíl pokrytí, tloušťka ledu a zarůstání.
function popisDne(den) {
  const casti = [];
  if (den.kod !== null && den.kod !== undefined) {
    casti.push(`${nazevJevu(den)}${den.nazev_pl ? ` (${den.nazev_pl})` : ""}`);
    if (den.podil !== null && den.podil !== undefined) casti.push(t(`pokrytí ${den.podil}\u00a0%`, `coverage ${den.podil}%`));
    if (den.tloustka !== null && den.tloustka !== undefined) casti.push(t(`tloušťka ledu ${f.cislo(den.tloustka)} cm`,
      `ice thickness ${f.cislo(den.tloustka)} cm`));
  }
  if (den.zarustani) casti.push(t("zarůstání koryta", "channel overgrowth"));
  return `${f.datum(den.den)}: ${casti.join(", ")}`;
}

// Kalendář zimy: řádky jsou měsíce (listopad až duben a případně další měsíce s ledem), sloupce dny 1 až 31.
export function kalendarZimy(dny, rok) {
  const led = dny.filter((d) => d.kod !== null && d.kod !== undefined);
  const podle = new Map(led.map((d) => [d.den, d]));
  // pořadí měsíců v hydrologickém roce: listopad = 0 ... říjen = 11
  const poradi = (mesic) => (mesic + 1) % 12;
  const mesiceSLedem = led.map((d) => Number(d.den.slice(5, 7)));
  const od = Math.min(poradi(11), ...mesiceSLedem.map(poradi));
  const doMesice = Math.max(poradi(4), ...mesiceSLedem.map(poradi));
  const radky = [];
  for (let i = od; i <= doMesice; i++) {
    const mesic = ((i + 10) % 12) + 1;
    const kalendarniRok = mesic >= 11 ? rok - 1 : rok;
    const dniVMesici = new Date(kalendarniRok, mesic, 0).getDate();
    const nazev = formatCasu(new Date(kalendarniRok, mesic - 1, 15).getTime(), { month: "short" });
    const bunky = [];
    for (let den = 1; den <= 31; den++) {
      if (den > dniVMesici) {
        bunky.push('<span class="kal-den mimo" aria-hidden="true"></span>');
        continue;
      }
      const datum = `${kalendarniRok}-${String(mesic).padStart(2, "0")}-${String(den).padStart(2, "0")}`;
      const zaznam = podle.get(datum);
      const skupina = SKUPINY_LEDU.find((s) => s.kod === zaznam?.skupina);
      bunky.push(zaznam
        ? `<span class="kal-den" style="--barva-ledu: var(${skupina?.barva ?? "--md-sys-color-outline"})"
             title="${f.bezpecne(popisDne(zaznam))}"></span>`
        : `<span class="kal-den prazdny" title="${f.bezpecne(f.datum(datum))}"></span>`);
    }
    radky.push(`<span class="kal-mesic">${f.bezpecne(nazev)}</span>${bunky.join("")}`);
  }
  const cisla = Array.from({ length: 31 }, (_, i) => `<span class="kal-cislo">${[1, 10, 20, 31].includes(i + 1) ? i + 1 : ""}</span>`);
  const popis = t(`Kalendář ledových jevů v zimě ${nazevZimy(rok)}: ${f.pocet(led.length, ["den", "dny", "dní"], ["day", "days"])} s ledem`,
    `Ice calendar for winter ${nazevZimy(rok)}: ${f.pocet(led.length, ["den", "dny", "dní"], ["day", "days"])} with ice`);
  return `<div class="kalendar-ledu" role="img" aria-label="${f.bezpecne(popis)}">
    <span></span>${cisla.join("")}${radky.join("")}</div>`;
}

// Věta o jedné zimě: počet dní s ledem, první a poslední den, nejzávažnější jev a nejvyšší tloušťka ledu.
export function vetaZimy(zima) {
  if (!zima) return "";
  if (!zima.dni_ledu && !zima.dni_zarustani) {
    return t(`V zimě ${nazevZimy(zima.rok)} IMGW na stanici žádné ledové jevy neuvádí.`,
      `IMGW reports no ice phenomena at the station in winter ${nazevZimy(zima.rok)}.`);
  }
  const dni = (n) => f.pocet(n, ["den", "dny", "dní"], ["day", "days"]);
  const casti = [];
  if (zima.dni_ledu) {
    const jedenDen = zima.prvni && zima.prvni === zima.posledni;
    const rozsah = (spojka) => (!zima.prvni ? "" : jedenDen ? ` (${f.datum(zima.prvni)})`
      : ` (${f.datum(zima.prvni)} ${spojka} ${f.datum(zima.posledni)})`);
    casti.push(t(`V zimě ${nazevZimy(zima.rok)} IMGW zaznamenal ledové jevy v ${f.pocet(zima.dni_ledu, ["dni", "dnech", "dnech"], ["day", "days"])}${rozsah("až")}.`,
      `In winter ${nazevZimy(zima.rok)} IMGW recorded ice on ${dni(zima.dni_ledu)}${rozsah("to")}.`));
    const podrobne = SKUPINY_LEDU.filter((s) => zima[s.kod]).map((s) => `${t(s.cs, s.en).toLowerCase()} ${dni(zima[s.kod])}`);
    if (podrobne.length) casti.push(t(`Z toho ${podrobne.join(", ")}.`, `Of these, ${podrobne.join(", ")}.`));
    if (zima.max_tloustka) casti.push(t(`Nejvyšší tloušťka ledu ${f.cislo(zima.max_tloustka)} cm.`,
      `Maximum ice thickness ${f.cislo(zima.max_tloustka)} cm.`));
  }
  if (zima.dni_zarustani) casti.push(t(`Zarůstání koryta vegetací ${dni(zima.dni_zarustani)}.`,
    `Channel overgrowth by vegetation on ${dni(zima.dni_zarustani)}.`));
  return casti.join(" ");
}

// Sloupcový graf dní s ledovými jevy po zimách, rozdělený podle skupin jevů.
export function grafZim(canvas, zimy, { priVyberu = null } = {}) {
  return new JednoduchyGraf(canvas, () => ({
    type: "bar",
    data: {
      labels: zimy.map((z) => String(z.rok)),
      datasets: SKUPINY_LEDU.map((s) => ({
        label: t(s.cs, s.en), data: zimy.map((z) => z[s.kod]), backgroundColor: barva(s.barva), stack: "led",
        barPercentage: 1, categoryPercentage: 0.85,
      })),
    },
    options: {
      onClick: (_u, prvky) => {
        const zima = prvky.length ? zimy[prvky[0].index] : null;
        if (zima && !zima.bez_zaznamu) priVyberu?.(zima.rok);
      },
      scales: {
        x: { stacked: true, ticks: { maxRotation: 0, autoSkipPadding: 12 }, grid: { display: false } },
        y: { stacked: true, beginAtZero: true, title: { display: true, text: t("dní v zimě", "days per winter") },
             ticks: { precision: 0 } },
      },
      plugins: { tooltip: { mode: "index", intersect: false,
        filter: (p) => p.parsed.y > 0,
        callbacks: {
          title: (p) => (p.length ? t(`zima ${nazevZimy(zimy[p[0].dataIndex].rok)}`, `winter ${nazevZimy(zimy[p[0].dataIndex].rok)}`) : ""),
          label: (p) => `${p.dataset.label}: ${f.pocet(p.parsed.y, ["den", "dny", "dní"], ["day", "days"])}`,
          footer: (p) => {
            const z = zimy[p[0]?.dataIndex];
            if (!z) return "";
            if (z.bez_zaznamu) return t("bez záznamu IMGW", "no IMGW record");
            return z.max_tloustka ? t(`nejvyšší tloušťka ledu ${f.cislo(z.max_tloustka)} cm`,
              `maximum ice thickness ${f.cislo(z.max_tloustka)} cm`) : "";
          },
        },
      } },
    },
  }));
}
