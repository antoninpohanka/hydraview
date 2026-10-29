// Dotazy na API platformy (backend/api.py). Adresy jsou relativní, stránka i API běží
// na stejném serveru (python -m backend.api). Popis adres: navod-api.md a /docs.

export class ChybaApi extends Error {
  constructor(zprava, kod) {
    super(zprava);
    this.kod = kod;                    // stavový kód HTTP, 0 = server neodpověděl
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
    throw new ChybaApi("Server neodpovídá. Běží API? (python -m backend.api)", 0);
  }
  if (!odpoved.ok) {
    let detail = null;
    try { detail = (await odpoved.json()).detail; } catch { /* odpověď není JSON */ }
    throw new ChybaApi(typeof detail === "string" ? detail : `Server odpověděl chybou ${odpoved.status}.`,
                       odpoved.status);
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
};
