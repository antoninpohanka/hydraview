// Mapování stavů stanic a tendencí na barvy, ikony a texty (české názvy přebíráme z /api/info).
// České stanice mají stupně povodňové aktivity podle ČHMÚ, polské výstražný a poplachový stav podle IMGW.

import { t } from "./jazyk.js";

function polozka(cs, en, ostatni) {
  return { cs, en, ...ostatni, get nazev() { return t(this.cs, this.en); } };
}

// pořadí klíčů = řazení od nejzávažnějšího (polské stavy mezi stupni SPA podle závažnosti)
export const STAVY = {
  extremni: polozka("3. SPA – extrémní povodeň", "Flood level 3 – extreme flood", { znak: "!", barva: "--stav-extremni", zdroj: "chmu" }),
  spa3: polozka("3. SPA – ohrožení", "Flood level 3 – danger", { znak: "3", barva: "--stav-spa3", zdroj: "chmu" }),
  pl_poplachovy: polozka("Stan alarmowy – poplachový stav", "Alarm level – stan alarmowy",
    { znak: "A", barva: "--stav-pl-poplachovy", zdroj: "imgw" }),
  spa2: polozka("2. SPA – pohotovost", "Flood level 2 – alert", { znak: "2", barva: "--stav-spa2", zdroj: "chmu" }),
  pl_vystrazny: polozka("Stan ostrzegawczy – výstražný stav", "Warning level – stan ostrzegawczy",
    { znak: "O", barva: "--stav-pl-vystrazny", zdroj: "imgw" }),
  spa1: polozka("1. SPA – bdělost", "Flood level 1 – watch", { znak: "1", barva: "--stav-spa1", zdroj: "chmu" }),
  normalni: polozka("Normální stav", "Normal", { znak: "", barva: "--stav-normalni", zdroj: null }),
  sucho: polozka("Sucho", "Drought", { znak: "", barva: "--stav-sucho", zdroj: null }),
  bez_limitu: polozka("Limity neuvedeny", "No limits given", { znak: "", barva: "--stav-bez-limitu", zdroj: null }),
  bez_dat: polozka("Bez aktuálních dat", "No current data", { znak: "", barva: "--stav-bez-dat", zdroj: null }),
};

export const PORADI = Object.keys(STAVY);

// stavy, které znamenají zvýšený vodní stav (povodňovou aktivitu) v Česku nebo v Polsku
export const POVODNOVE = ["extremni", "spa3", "pl_poplachovy", "spa2", "pl_vystrazny", "spa1"];

export const TENDENCE = {
  rychle_stoupajici: polozka("rychle stoupající", "rising fast", { ikona: "rychle_stoupa" }),
  stoupajici: polozka("stoupající", "rising", { ikona: "stoupa" }),
  setrvaly: polozka("setrvalý stav", "steady", { ikona: "setrvaly" }),
  klesajici: polozka("klesající", "falling", { ikona: "klesa" }),
  rychle_klesajici: polozka("rychle klesající", "falling fast", { ikona: "rychle_klesa" }),
};

export function prevezmiNazvy(info) {
  for (const { kod, nazev } of info?.stavy ?? []) if (STAVY[kod]) STAVY[kod].cs = nazev;
  for (const { kod, nazev } of info?.tendence ?? []) if (TENDENCE[kod]) TENDENCE[kod].cs = nazev;
}

export function kodStavu(kod) {
  return Object.hasOwn(STAVY, kod) ? kod : "bez_dat";
}

export function stav(kod) {
  return STAVY[kodStavu(kod)];
}

// polské stanice mají značku ve tvaru zaobleného čtverce, české kruh
export function znacka(kod, zdroj = null) {
  const k = kodStavu(kod);
  const s = STAVY[k];
  const imgw = (zdroj ?? s.zdroj) === "imgw";
  return `<span class="znacka ${k}${imgw ? " imgw" : ""}" style="--barva-stavu: var(${s.barva})" aria-hidden="true">${s.znak}</span>`;
}

export function stylBarvy(kod) {
  return `--barva-stavu: var(${stav(kod).barva})`;
}
