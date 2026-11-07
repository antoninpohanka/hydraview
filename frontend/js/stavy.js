// Stavy stanic a tendence: barvy, pořadí a značky. Stav určuje server (backend/dotazy.py,
// urci_stav), tady je jen to, jak ho ukázat. České názvy přicházejí z /api/info, anglické
// jsou tady. Oficiální anglické názvy stupňů povodňové aktivity ČHMÚ neuvádí, proto popisně:
// „Flood level 1 – watch“ (bdělost), „2 – alert“ (pohotovost), „3 – danger“ (ohrožení).

import { t } from "./jazyk.js";

// nazev: vlastnost, která při každém čtení vrátí název v jazyce stránky
function polozka(cs, en, ostatni) {
  return { cs, en, ...ostatni, get nazev() { return t(this.cs, this.en); } };
}

export const STAVY = {
  extremni: polozka("3. SPA – extrémní povodeň", "Flood level 3 – extreme flood", { znak: "!", barva: "--stav-extremni" }),
  spa3: polozka("3. SPA – ohrožení", "Flood level 3 – danger", { znak: "3", barva: "--stav-spa3" }),
  spa2: polozka("2. SPA – pohotovost", "Flood level 2 – alert", { znak: "2", barva: "--stav-spa2" }),
  spa1: polozka("1. SPA – bdělost", "Flood level 1 – watch", { znak: "1", barva: "--stav-spa1" }),
  normalni: polozka("Normální stav", "Normal", { znak: "", barva: "--stav-normalni" }),
  sucho: polozka("Sucho", "Drought", { znak: "", barva: "--stav-sucho" }),
  bez_limitu: polozka("Limity neuvedeny", "No limits given", { znak: "", barva: "--stav-bez-limitu" }),
  bez_dat: polozka("Bez aktuálních dat", "No current data", { znak: "", barva: "--stav-bez-dat" }),
};

// Od nejvážnějšího; podle toho se řadí seznam a legenda.
export const PORADI = Object.keys(STAVY);

export const TENDENCE = {
  rychle_stoupajici: polozka("rychle stoupající", "rising fast", { ikona: "rychle_stoupa" }),
  stoupajici: polozka("stoupající", "rising", { ikona: "stoupa" }),
  setrvaly: polozka("setrvalý stav", "steady", { ikona: "setrvaly" }),
  klesajici: polozka("klesající", "falling", { ikona: "klesa" }),
  rychle_klesajici: polozka("rychle klesající", "falling fast", { ikona: "rychle_klesa" }),
};

// České názvy ze serveru mají přednost (jedno místo pravdy), tady jsou jen pro případ, že /api/info chybí.
export function prevezmiNazvy(info) {
  for (const { kod, nazev } of info?.stavy ?? []) if (STAVY[kod]) STAVY[kod].cs = nazev;
  for (const { kod, nazev } of info?.tendence ?? []) if (TENDENCE[kod]) TENDENCE[kod].cs = nazev;
}

export function stav(kod) {
  return STAVY[kod] ?? STAVY.bez_dat;
}

// Značka stanice (kruh v barvě stavu, u SPA s číslem); stejná v seznamu, na mapě i v legendě.
export function znacka(kod) {
  const s = stav(kod);
  return `<span class="znacka ${kod}" style="--barva-stavu: var(${s.barva})" aria-hidden="true">${s.znak}</span>`;
}

export function stylBarvy(kod) {
  return `--barva-stavu: var(${stav(kod).barva})`;
}
