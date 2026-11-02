// Časová osa grafů v jazyce stránky. Chart.js sám data neumí, potřebuje „adaptér“, který čas
// zapíše, posune a zaokrouhlí na hodiny, dny nebo měsíce. Hotové adaptéry táhnou celou
// knihovnu pro data (date-fns) a češtinu by bylo třeba doplnit zvlášť; tenhle používá
// Intl.DateTimeFormat prohlížeče a místní čas (Date), takže přechod na letní čas řeší
// prohlížeč. Rozhraní adaptéru: chart.js, src/core/core.adapters.ts.

import { locale, t } from "./jazyk.js";

// Česky měsíc číslem („18. 10.“), anglicky zkratkou („18 Oct“). Graf si formáty převezme při
// založení, po změně jazyka se proto grafy zakládají znovu (graf.js, prekresliVse).
function formaty() {
  const mesic = t("numeric", "short");
  return {
    datetime: { day: "numeric", month: mesic, year: "numeric", hour: "2-digit", minute: "2-digit" },
    millisecond: { hour: "2-digit", minute: "2-digit", second: "2-digit", fractionalSecondDigits: 3 },
    second: { hour: "2-digit", minute: "2-digit", second: "2-digit" },
    minute: { hour: "2-digit", minute: "2-digit" },
    hour: { hour: "2-digit", minute: "2-digit" },
    day: { day: "numeric", month: mesic },
    week: { day: "numeric", month: mesic },
    month: { month: "short", year: "numeric" },
    quarter: { month: "short", year: "numeric" },
    year: { year: "numeric" },
    // pro popisky v bublině grafu
    denACas: { weekday: "short", day: "numeric", month: mesic, year: "numeric", hour: "2-digit", minute: "2-digit" },
    den: { weekday: "short", day: "numeric", month: mesic, year: "numeric" },
    mesic: { month: "long", year: "numeric" },
  };
}

const zapisovace = {};
function zapisovac(format) {
  const klic = `${locale()}|${typeof format === "string" ? format : JSON.stringify(format)}`;
  zapisovace[klic] ??= new Intl.DateTimeFormat(locale(), typeof format === "string" ? formaty()[format] : format);
  return zapisovace[klic];
}

const MS = { millisecond: 1, second: 1e3, minute: 6e4, hour: 36e5 };

function pridej(cas, kolik, jednotka) {
  if (jednotka in MS) return cas + kolik * MS[jednotka];     // hodina je vždy 60 minut, i v den změny času
  const d = new Date(cas);
  if (jednotka === "day") d.setDate(d.getDate() + kolik);
  else if (jednotka === "week" || jednotka === "isoWeek") d.setDate(d.getDate() + 7 * kolik);
  else if (jednotka === "month") d.setMonth(d.getMonth() + kolik);
  else if (jednotka === "quarter") d.setMonth(d.getMonth() + 3 * kolik);
  else if (jednotka === "year") d.setFullYear(d.getFullYear() + kolik);
  return d.getTime();
}

const msOdPulnoci = (d) => ((d.getHours() * 60 + d.getMinutes()) * 60 + d.getSeconds()) * 1000 + d.getMilliseconds();

// Celé jednotky mezi dvěma časy (jako date-fns: neúplný den nebo měsíc se nepočítá).
function rozdil(vetsi, mensi, jednotka) {
  if (jednotka in MS) return Math.trunc((vetsi - mensi) / MS[jednotka]);
  const a = new Date(vetsi), b = new Date(mensi);
  if (jednotka === "day" || jednotka === "week" || jednotka === "isoWeek") {
    let dny = Math.round((Date.UTC(a.getFullYear(), a.getMonth(), a.getDate())
                         - Date.UTC(b.getFullYear(), b.getMonth(), b.getDate())) / 864e5);
    if (dny > 0 && msOdPulnoci(a) < msOdPulnoci(b)) dny -= 1;
    if (dny < 0 && msOdPulnoci(a) > msOdPulnoci(b)) dny += 1;
    return jednotka === "day" ? dny : Math.trunc(dny / 7);
  }
  let mesice = (a.getFullYear() - b.getFullYear()) * 12 + a.getMonth() - b.getMonth();
  const pozdeji = (x, y) => x.getDate() * 864e5 + msOdPulnoci(x) < y.getDate() * 864e5 + msOdPulnoci(y);
  if (mesice > 0 && pozdeji(a, b)) mesice -= 1;
  if (mesice < 0 && pozdeji(b, a)) mesice += 1;
  if (jednotka === "month") return mesice;
  return Math.trunc(mesice / (jednotka === "quarter" ? 3 : 12));
}

function zacatek(cas, jednotka, denTydne) {
  const d = new Date(cas);
  switch (jednotka) {
    case "second": d.setMilliseconds(0); break;
    case "minute": d.setSeconds(0, 0); break;
    case "hour": d.setMinutes(0, 0, 0); break;
    case "day": d.setHours(0, 0, 0, 0); break;
    case "week":
    case "isoWeek": {
      // týden začíná v pondělí (u isoWeek dnem, který zvolí Chart.js: 1 = pondělí)
      const prvni = jednotka === "isoWeek" ? Number(denTydne) || 1 : 1;
      d.setHours(0, 0, 0, 0);
      d.setDate(d.getDate() - ((d.getDay() - prvni + 7) % 7));
      break;
    }
    case "month": d.setDate(1); d.setHours(0, 0, 0, 0); break;
    case "quarter": d.setMonth(d.getMonth() - (d.getMonth() % 3), 1); d.setHours(0, 0, 0, 0); break;
    case "year": d.setMonth(0, 1); d.setHours(0, 0, 0, 0); break;
    default: break;
  }
  return d.getTime();
}

export function nastavCasovouOsu(Chart) {
  Chart._adapters._date.override({
    _id: "intl",
    formats: formaty,
    parse(hodnota) {
      if (hodnota === null || hodnota === undefined) return null;
      const cas = typeof hodnota === "number" ? hodnota : new Date(hodnota).getTime();
      return Number.isFinite(cas) ? cas : null;
    },
    format: (cas, format) => zapisovac(format).format(cas),
    add: pridej,
    diff: rozdil,
    startOf: zacatek,
    endOf: (cas, jednotka) => pridej(zacatek(cas, jednotka), 1, jednotka) - 1,
  });
}

export function formatCasu(cas, format) {
  return zapisovac(format).format(cas);
}

// pro testy v prohlížeči (frontend/testy.html)
export const _vnitrek = { pridej, rozdil, zacatek };
