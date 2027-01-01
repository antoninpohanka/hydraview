// Klient pro komunikaci s backendovým API (/api/...).

import { t } from "./jazyk.js";

// text chyby je přes getter, aby reagoval na přepnutí jazyka
export class ChybaApi extends Error {
  constructor(kod, detail = null) {
    super();
    this.kod = kod;      // 0 = výpadek sítě / server neodpověděl
    this.detail = detail;
  }

  get message() {
    if (this.kod === 0) {
      return t("Server neodpovídá.", "The server is not responding.");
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

async function stahni(url, signal) {
  let odpoved;
  try {
    odpoved = await fetch(url, { signal });
  } catch (chyba) {
    if (chyba.name === "AbortError") throw chyba;
    throw new ChybaApi(0);
  }
  if (!odpoved.ok) {
    let detail = null;
    try { detail = (await odpoved.json()).detail; } catch { /* není JSON */ }
    signal?.throwIfAborted();
    throw new ChybaApi(odpoved.status, typeof detail === "string" ? detail : null);
  }
  return odpoved;
}

async function nacti(cesta, parametry, signal) {
  return (await stahni(adresa(cesta, parametry), signal)).json();
}

// hotový soubor i se jménem, které mu dal server
async function soubor(url) {
  const odpoved = await stahni(url);
  const jmeno = odpoved.headers.get("Content-Disposition")?.match(/filename="([^"]+)"/)?.[1] ?? "";
  return { jmeno, obsah: await odpoved.blob() };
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
  soubor,
  predpovediUzemi: (signal) => nacti("predpovedi", {}, signal),
  presnostUzemi: (dni, signal) => nacti("predpovedi/presnost", { dni }, signal),
  vystrahy: (signal) => nacti("vystrahy", {}, signal),
  analyza: (id, velicina, signal) => nacti(`${stanice(id)}/analyza`, { velicina }, signal),
  povodi: (dni, zdroj, signal) => nacti("analyza/povodi", { dni, zdroj }, signal),
  ledoveJevy: (id, rok, signal) => nacti(`${stanice(id)}/ledove-jevy`, { rok }, signal),
};
