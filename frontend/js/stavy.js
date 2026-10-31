// Stavy stanic a tendence: barvy, pořadí a značky. Stav určuje server (backend/dotazy.py,
// urci_stav), tady je jen to, jak ho ukázat. Názvy přicházejí z /api/info.

export const STAVY = {
  extremni: { nazev: "3. SPA – extrémní povodeň", znak: "!", barva: "--stav-extremni" },
  spa3: { nazev: "3. SPA – ohrožení", znak: "3", barva: "--stav-spa3" },
  spa2: { nazev: "2. SPA – pohotovost", znak: "2", barva: "--stav-spa2" },
  spa1: { nazev: "1. SPA – bdělost", znak: "1", barva: "--stav-spa1" },
  sucho: { nazev: "Sucho", znak: "", barva: "--stav-sucho" },
  normalni: { nazev: "Normální stav", znak: "", barva: "--stav-normalni" },
  bez_limitu: { nazev: "Limity neuvedeny", znak: "", barva: "--stav-bez-limitu" },
  bez_dat: { nazev: "Bez aktuálních dat", znak: "", barva: "--stav-bez-dat" },
};

// Od nejvážnějšího; podle toho se řadí seznam a legenda.
export const PORADI = Object.keys(STAVY);

export const TENDENCE = {
  rychle_stoupajici: { nazev: "rychle stoupající", ikona: "rychle_stoupa" },
  stoupajici: { nazev: "stoupající", ikona: "stoupa" },
  setrvaly: { nazev: "setrvalý stav", ikona: "setrvaly" },
  klesajici: { nazev: "klesající", ikona: "klesa" },
  rychle_klesajici: { nazev: "rychle klesající", ikona: "rychle_klesa" },
};

// Názvy ze serveru mají přednost (jedno místo pravdy), tady jsou jen pro případ, že /api/info chybí.
export function prevezmiNazvy(info) {
  for (const { kod, nazev } of info?.stavy ?? []) if (STAVY[kod]) STAVY[kod].nazev = nazev;
  for (const { kod, nazev } of info?.tendence ?? []) if (TENDENCE[kod]) TENDENCE[kod].nazev = nazev;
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
