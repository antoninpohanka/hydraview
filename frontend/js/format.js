// Zápis čísel, jednotek a časů po česku. Časy přicházejí z API v UTC (2026-10-18T12:00:00Z),
// zobrazují se v místním čase prohlížeče (u nás SEČ, nebo SELČ).

const JAZYK = "cs-CZ";

export const NAZVY_VELICIN = { H: "Vodní stav", Q: "Průtok", T: "Teplota vody" };

export function jednotka(text) {
  if (!text) return "";
  return text === "m3/s" ? "m³/s" : text;
}

// Kolik desetinných míst: vodní stav na centimetry, teplota na desetiny, průtok na tři
// platné číslice (1 520 m³/s, 9,04 m³/s, 0,0234 m³/s), jak ho uvádí ČHMÚ.
const FORMATY = {
  H: new Intl.NumberFormat(JAZYK, { maximumFractionDigits: 1 }),
  T: new Intl.NumberFormat(JAZYK, { minimumFractionDigits: 1, maximumFractionDigits: 1 }),
  Qvelky: new Intl.NumberFormat(JAZYK, { maximumFractionDigits: 0 }),
  Qmaly: new Intl.NumberFormat(JAZYK, { maximumSignificantDigits: 3 }),
  obecny: new Intl.NumberFormat(JAZYK, { maximumFractionDigits: 2 }),
};

export function cislo(hodnota, velicina = null) {
  if (hodnota === null || hodnota === undefined || Number.isNaN(hodnota)) return "–";
  if (velicina === "Q") return (Math.abs(hodnota) >= 100 ? FORMATY.Qvelky : FORMATY.Qmaly).format(hodnota);
  return (FORMATY[velicina] ?? FORMATY.obecny).format(hodnota);
}

export function hodnotaSJednotkou(hodnota, velicina, jednotkaText) {
  if (hodnota === null || hodnota === undefined) return "–";
  return `${cislo(hodnota, velicina)} ${jednotka(jednotkaText)}`;
}

export function znamenko(hodnota, velicina) {
  if (hodnota === null || hodnota === undefined) return "–";
  return `${hodnota > 0 ? "+" : hodnota < 0 ? "−" : "±"}${cislo(Math.abs(hodnota), velicina)}`;
}

const CAS = new Intl.DateTimeFormat(JAZYK, { hour: "2-digit", minute: "2-digit" });
const DEN_A_CAS = new Intl.DateTimeFormat(JAZYK, { day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" });
const DEN_ROK_CAS = new Intl.DateTimeFormat(JAZYK, { day: "numeric", month: "numeric", year: "numeric",
                                                    hour: "2-digit", minute: "2-digit" });
const DATUM = new Intl.DateTimeFormat(JAZYK, { day: "numeric", month: "numeric", year: "numeric" });

export const naDatum = (text) => (text instanceof Date ? text : new Date(text));

// „18. 10. 14:00“, s rokem jen mimo letošek
export function denACas(text) {
  if (!text) return "–";
  const cas = naDatum(text);
  return (cas.getFullYear() === new Date().getFullYear() ? DEN_A_CAS : DEN_ROK_CAS).format(cas);
}

export function datum(text) {
  if (!text) return "–";
  // samotné datum (2025-07-28) bez času by se jinak četlo jako půlnoc UTC
  const cas = /^\d{4}-\d{2}-\d{2}$/.test(text) ? new Date(`${text}T12:00:00`) : naDatum(text);
  return DATUM.format(cas);
}

export function hodinyAMinuty(text) {
  return text ? CAS.format(naDatum(text)) : "–";
}

const RELATIVNE = new Intl.RelativeTimeFormat(JAZYK, { numeric: "auto" });

// „před 12 minutami“, „před 3 hodinami“; jen pro čerstvost dat
export function predChvili(text, ted = Date.now()) {
  if (!text) return "";
  const minut = Math.round((naDatum(text).getTime() - ted) / 60000);
  if (Math.abs(minut) < 60) return RELATIVNE.format(minut, "minute");
  const hodin = Math.round(minut / 60);
  if (Math.abs(hodin) < 48) return RELATIVNE.format(hodin, "hour");
  return RELATIVNE.format(Math.round(hodin / 24), "day");
}

// Pro parametry API: Date -> 2026-10-18T12:00:00Z (bez milisekund)
export function proApi(cas) {
  return naDatum(cas).toISOString().replace(/\.\d{3}Z$/, "Z");
}

// Pro <input type="date">: místní datum RRRR-MM-DD
export function proPoleData(cas) {
  const d = naDatum(cas);
  const dvojmistne = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${dvojmistne(d.getMonth() + 1)}-${dvojmistne(d.getDate())}`;
}

export function pocetSlovem(n, jeden, dva, pet) {
  const tvar = n === 1 ? jeden : n >= 2 && n <= 4 ? dva : pet;
  return `${new Intl.NumberFormat(JAZYK).format(n)} ${tvar}`;
}

// Text do HTML: <, > a & jako entity, aby název z dat nemohl vložit značky
export function bezpecne(text) {
  return String(text ?? "").replace(/[&<>"']/g, (znak) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[znak]);
}
