// Čerstvost dat zvlášť za ČHMÚ a IMGW (každý poskytovatel aktualizuje data jinak často), pro seznam stanic i přehled.

import * as f from "./format.js";
import { ikona } from "./ikony.js";
import { t } from "./jazyk.js";

const STARA_DATA = 3 * 3600e3;

// poskytovatelé, jejichž stanice jsou v databázi, s časem jejich posledního měření
export function posledniMereni(info) {
  const polske = Boolean(info?.imgw?.stanic);
  const ceske = Boolean(info?.stanic) || !polske;
  return [
    ceske && { zdroj: "chmu", cas: info?.posledni_mereni ?? null },
    polske && { zdroj: "imgw", cas: info.imgw.posledni_mereni ?? null },
  ].filter(Boolean);
}

export const jsouStara = (cas, ted = Date.now()) => !cas || ted - new Date(cas).getTime() > STARA_DATA;

// Vrací obsah prvku .cerstvost a příznak, že jsou stará data všech poskytovatelů.
// doplnek(zdroj) přidá text na konec řádku poskytovatele (např. čas poslední předpovědi ČHMÚ).
export function cerstvost(info, { dlouhyMesic = false, doplnek = () => "" } = {}) {
  const casy = posledniMereni(info);
  if (!casy.some(({ cas }) => cas)) {
    return {
      stare: false,
      html: `${ikona("varovani")}<span>${t("V databázi nejsou k dispozici žádná měření.",
        "No measurements are available in the database.")}</span>`,
    };
  }
  const radky = casy.map(({ zdroj, cas }) => {
    const kdo = casy.length > 1 ? ` ${zdroj === "imgw" ? "IMGW" : t("ČHMÚ", "CHMI")}` : "";
    const text = cas ? `${f.denACas(cas, { dlouhyMesic })} (${f.predChvili(cas)})` : t("zatím žádné", "none yet");
    const varovani = cas && jsouStara(cas) ? t(" – data nejsou průběžně aktualizována",
      " – data are not being updated continuously") : "";
    return `<span class="${jsouStara(cas) ? "stare" : ""}">${t("Poslední měření", "Last measurement")}${kdo} ${text}${varovani}${doplnek(zdroj)}</span>`;
  });
  return {
    stare: casy.every(({ cas }) => jsouStara(cas)),
    html: `${ikona(casy.some(({ cas }) => jsouStara(cas)) ? "varovani" : "cas")}<span class="cerstvost-radky">${radky.join("")}</span>`,
  };
}
