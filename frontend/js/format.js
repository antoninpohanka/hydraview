// Formátování čísel, jednotek, časů (UTC -> místní čas) a názvů podle aktuálního jazyka.

import { anglicky, locale, t } from "./jazyk.js";

// cache Intl formátovačů (vytváření je poměrně drahé)
const zapisovace = new Map();
function zapisovac(Trida, volby) {
  const klic = `${Trida.name}|${locale()}|${JSON.stringify(volby)}`;
  if (!zapisovace.has(klic)) zapisovace.set(klic, new Trida(locale(), volby));
  return zapisovace.get(klic);
}

export function nazevVeliciny(kod) {
  return { H: t("Vodní stav", "Water level"), Q: t("Průtok", "Discharge"), T: t("Teplota vody", "Water temperature") }[kod]
    ?? kod;
}

const POVODI_EN = {
  "2-01": "Odra down to the Opava",
  "2-02": "Opava, and the Odra from the Opava to the Ostravice",
  "2-03": "Ostravice, the Odra from the Ostravice to the Olše, and the Olše",
  "2-04": "Lužická Nisa and basins of Polish Odra tributaries in Czechia",
};
export function nazevPovodi(kod, cesky) {
  return anglicky() ? POVODI_EN[kod] ?? cesky ?? kod : cesky ?? kod;
}

const UKAZATELE_EN = {
  H: "Water level", Q: "Discharge", TH: "Water temperature",
  H_F: "Model forecast of water level", Q_F: "Model forecast of discharge",
  HH: "Hourly mean water levels", HD: "Daily mean water levels",
  QH: "Hourly mean discharges", QD: "Daily mean discharges", QM: "Monthly mean discharges",
  TD: "Daily mean water temperatures", TM: "Monthly mean water temperatures",
  PD: "Daily mean suspended sediment concentrations",
};
export function nazevUkazatele(kod, cesky) {
  return anglicky() ? UKAZATELE_EN[kod] ?? cesky ?? kod : cesky ?? kod;
}

export function jednotka(text) {
  if (!text) return "";
  return text === "m3/s" ? "m³/s" : text;
}

// průtoky na 3 platné číslice (jako ČHMÚ), teplota na 1 desetinné místo
const CISLA = {
  H: { maximumFractionDigits: 1 },
  T: { minimumFractionDigits: 1, maximumFractionDigits: 1 },
  Qvelky: { maximumFractionDigits: 0 },
  Qmaly: { maximumSignificantDigits: 3 },
  obecny: { maximumFractionDigits: 2 },
};

export function cislo(hodnota, velicina = null) {
  if (hodnota === null || hodnota === undefined || Number.isNaN(hodnota)) return "–";
  if (velicina === "Q") return zapisovac(Intl.NumberFormat, Math.abs(hodnota) >= 100 ? CISLA.Qvelky : CISLA.Qmaly).format(hodnota);
  return zapisovac(Intl.NumberFormat, CISLA[velicina] ?? CISLA.obecny).format(hodnota);
}

export function znamenko(hodnota, velicina) {
  if (hodnota === null || hodnota === undefined) return "–";
  return `${hodnota > 0 ? "+" : hodnota < 0 ? "−" : "±"}${cislo(Math.abs(hodnota), velicina)}`;
}

const CAS = { hour: "2-digit", minute: "2-digit" };
const mesic = () => t("numeric", "short");
const denACasVolby = () => ({ day: "numeric", month: mesic(), ...CAS });
const datumVolby = () => ({ day: "numeric", month: mesic(), year: "numeric" });

export const naDatum = (text) => (text instanceof Date ? text : new Date(text));

export function denACas(text, { dlouhyMesic = false } = {}) {
  if (!text) return "–";
  const cas = naDatum(text);
  const zaklad = dlouhyMesic ? { ...denACasVolby(), month: t("numeric", "long") } : denACasVolby();
  const volby = cas.getFullYear() === new Date().getFullYear() ? zaklad : { ...zaklad, year: "numeric" };
  return zapisovac(Intl.DateTimeFormat, volby).format(cas);
}

export function datum(text) {
  if (!text) return "–";
  // u čistého YYYY-MM-DD přidáme poledne, ať se při posunu z UTC neposune den
  const cas = /^\d{4}-\d{2}-\d{2}$/.test(text) ? new Date(`${text}T12:00:00`) : naDatum(text);
  return zapisovac(Intl.DateTimeFormat, datumVolby()).format(cas);
}

export function hodinyAMinuty(text) {
  return text ? zapisovac(Intl.DateTimeFormat, CAS).format(naDatum(text)) : "–";
}

export function predChvili(text, ted = Date.now()) {
  if (!text) return "";
  const relativne = zapisovac(Intl.RelativeTimeFormat, { numeric: "auto" });
  const minut = Math.round((naDatum(text).getTime() - ted) / 60000);
  if (Math.abs(minut) < 60) return relativne.format(minut, "minute");
  const hodin = Math.round(minut / 60);
  if (Math.abs(hodin) < 48) return relativne.format(hodin, "hour");
  return relativne.format(Math.round(hodin / 24), "day");
}

export function proApi(cas) {
  return naDatum(cas).toISOString().replace(/\.\d{3}Z$/, "Z");
}

export function proPoleData(cas) {
  const d = naDatum(cas);
  const dvojmistne = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${dvojmistne(d.getMonth() + 1)}-${dvojmistne(d.getDate())}`;
}

export function pocet(n, ceske, anglicke) {
  if (anglicky()) return `${cislo(n)} ${n === 1 ? anglicke[0] : anglicke[1]}`;
  return pocetSlovem(n, ...ceske);
}

export function pocetSlovem(n, jeden, dva, pet) {
  const tvar = n === 1 ? jeden : n >= 2 && n <= 4 ? dva : pet;
  return `${new Intl.NumberFormat("cs-CZ").format(n)} ${tvar}`;
}

export function bezpecne(text) {
  return String(text ?? "").replace(/[&<>"']/g, (znak) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[znak]);
}
