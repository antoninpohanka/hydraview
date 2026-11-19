// Dotazy na API platformy (backend/api.py). Adresy jsou relativní, stránka i API běží
// na stejném serveru (python -m backend.api). Popis adres: navod-api.md a /docs.

import { t } from "./jazyk.js";

// Text chyby se skládá až při čtení (message), takže je vždy v aktuálním jazyce stránky.
// Popisy chyb posílá server česky; anglicky je jen obecná věta s kódem odpovědi.
export class ChybaApi extends Error {
  constructor(kod, detail = null) {
    super();                           // bez textu: message je vlastnost níž
    this.kod = kod;                    // stavový kód HTTP, 0 = server neodpověděl
    this.detail = detail;              // popis chyby ze serveru, pokud nějaký poslal
  }

  get message() {
    if (this.kod === 0) {
      return t("Nepodařilo se spojit se serverem.",
               "Could not connect to the server.");
    }
    if (this.kod >= 500) {
      return t("Data jsou momentálně nedostupná.",
               "The data are currently unavailable.");
    }
    return t(this.detail ?? `Server odpověděl chybou ${this.kod}.`, `The server returned an error (HTTP ${this.kod}).`);
  }
}

function adresa(cesta, parametry = {}) {
  const url = new URL(`api/${cesta}`, document.baseURI);
  for (const [klic, hodnota] of Object.entries(parametry)) {
    if (hodnota !== null && hodnota !== undefined && hodnota !== "") url.searchParams.set(klic, hodnota);
  }
  return url;
}

// signal: přerušení dotazu (AbortController), když uživatel mezitím vybere jinou stanici
async function nacti(cesta, parametry, signal) {
  let odpoved;
  try {
    odpoved = await fetch(adresa(cesta, parametry), { signal });
  } catch (chyba) {
    if (chyba.name === "AbortError") throw chyba;
    throw new ChybaApi(0);
  }
  if (!odpoved.ok) {
    let detail = null;
    try { detail = (await odpoved.json()).detail; } catch { /* odpověď není JSON */ }
    throw new ChybaApi(odpoved.status, typeof detail === "string" ? detail : null);
  }
  return odpoved.json();
}

const stanice = (id) => `stanice/${encodeURIComponent(id)}`;

export const api = {
  info: (signal) => nacti("info", {}, signal),
  stanice: (signal) => nacti("stanice", {}, signal),
  detail: (id, signal) => nacti(stanice(id), {}, signal),
  rada: (id, parametry, signal) => nacti(`${stanice(id)}/rada`, parametry, signal),
  predpoved: (id, velicina, signal) => nacti(`${stanice(id)}/predpoved`, { velicina }, signal),
  behy: (id, parametry, signal) => nacti(`${stanice(id)}/behy`, parametry, signal),
  presnost: (id, velicina, signal) => nacti(`${stanice(id)}/presnost`, { velicina }, signal),
  krivka: (id, signal) => nacti(`${stanice(id)}/merna-krivka`, {}, signal),
  exportUrl: (id, parametry) => adresa(`${stanice(id)}/export`, parametry).toString(),
  // záložky Přehled a Analýza
  predpovediUzemi: (signal) => nacti("predpovedi", {}, signal),
  analyza: (id, velicina, signal) => nacti(`${stanice(id)}/analyza`, { velicina }, signal),
  povodi: (dni, signal) => nacti("analyza/povodi", { dni }, signal),
};
