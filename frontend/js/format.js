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
  // dílčí povodí polských stanic (data/povodi_imgw.csv)
  "PL-01": "Upper Odra down to the Nysa Kłodzka",
  "PL-02": "Nysa Kłodzka",
  "PL-03": "Odra from the Nysa Kłodzka to the Barycz",
  "PL-04": "Barycz",
  "PL-05": "Odra from the Barycz to the Bóbr",
  "PL-06": "Bóbr",
  "PL-07": "Lusatian Neisse (Nysa Łużycka)",
  "PL-08": "Odra from the Bóbr to the Warta",
  "PL-09": "Upper Warta down to the Prosna",
  "PL-10": "Prosna",
  "PL-11": "Warta from the Prosna to the Obra",
  "PL-12": "Obra",
  "PL-13": "Noteć",
  "PL-14": "Lower Warta from the Obra to its mouth",
  "PL-15": "Lower Odra from the Warta to the Szczecin Lagoon",
  "PL-16": "Odra mouth to the Baltic Sea",
};
export function nazevPovodi(kod, cesky) {
  return anglicky() ? POVODI_EN[kod] ?? cesky ?? kod : cesky ?? kod;
}

// krátké názvy povodí pro čipy filtru a popisky v grafech
const KRATKE_POVODI = {
  "2-01": ["Odra", "Odra"], "2-02": ["Opava", "Opava"], "2-03": ["Ostravice a Olše", "Ostravice and Olše"],
  "2-04": ["Lužická Nisa", "Lužická Nisa"],
  "PL-01": ["Horní Odra", "Upper Odra"], "PL-02": ["Kladská Nisa", "Nysa Kłodzka"],
  "PL-03": ["Odra po Barycz", "Odra to the Barycz"], "PL-04": ["Barycz", "Barycz"],
  "PL-05": ["Odra po Bobr", "Odra to the Bóbr"], "PL-06": ["Bobr", "Bóbr"],
  "PL-07": ["Lužická Nisa", "Lusatian Neisse"], "PL-08": ["Odra po Vartu", "Odra to the Warta"],
  "PL-09": ["Horní Varta", "Upper Warta"], "PL-10": ["Prosna", "Prosna"],
  "PL-11": ["Střední Varta", "Middle Warta"], "PL-12": ["Obra", "Obra"], "PL-13": ["Noteć", "Noteć"],
  "PL-14": ["Dolní Varta", "Lower Warta"], "PL-15": ["Dolní Odra", "Lower Odra"],
  "PL-16": ["Ústí Odry", "Odra mouth"],
};
export function kratkyNazevPovodi(kod) {
  const nazvy = KRATKE_POVODI[kod];
  return nazvy ? t(...nazvy) : kod ?? "";
}

// polská dílčí povodí mají kód PL-01 až PL-16, česká 2-01 až 2-04
export const jePolskePovodi = (kod) => /^PL-/.test(kod ?? "");

export function nazevZdroje(zdroj) {
  return zdroj === "imgw" ? "IMGW-PIB" : t("ČHMÚ", "CHMI");
}

export function nazevZeme(zdroj) {
  return zdroj === "imgw" ? t("Polsko", "Poland") : t("Česko", "Czechia");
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

// podíl 0–1 jako celá procenta podle jazyka (česky „70 %“ s nezlomitelnou mezerou, anglicky „70%“)
export function procenta(podil) {
  return zapisovac(Intl.NumberFormat, { style: "percent", maximumFractionDigits: 0 }).format(podil);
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

// Výskyt extrému IMGW: "YYYY-MM-DD HH:MM" nebo "YYYY-MM-DD" ukážeme jako datum, "YYYY-MM" jako měsíc,
// bez data aspoň hydrologický rok.
export function datumVyskytu(vyskyt) {
  if (!vyskyt) return "";
  if (vyskyt.datum && /^\d{4}-\d{2}-\d{2}/.test(vyskyt.datum)) return datum(vyskyt.datum.slice(0, 10));
  if (vyskyt.datum && /^\d{4}-\d{2}$/.test(vyskyt.datum)) {
    const [rok, mesic] = vyskyt.datum.split("-").map(Number);
    return zapisovac(Intl.DateTimeFormat, { month: "long", year: "numeric" }).format(new Date(rok, mesic - 1, 15));
  }
  return vyskyt.rok ? t(`hydrologický rok ${vyskyt.rok}`, `hydrological year ${vyskyt.rok}`) : "";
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
