// Nastavitelná šířka bočního panelu na desktopu (meze, ukládání do localStorage, tažení i klávesnice)
// a dotykové stažení centrovaného mobilního panelu dolů.

export const SIRKA_PANELU = {
  min: 360,
  max: 860,
  mapa: 320,         // minimální volný pruh mapy vpravo pro podklad a ovládací panely
  podil: 0.65,       // nejvýš 65 % šířky okna
  vychozi: 560,
  vychoziPodil: 0.46,
  krok: 24,
  velkyKrok: 64,
};

export const KLIC_SIRKY = "sirka-panelu";

// Přijatelné meze šířky bočního panelu podle aktuální šířky okna.
export function mezeSirkyPanelu(sirkaOkna) {
  const min = SIRKA_PANELU.min;
  if (!Number.isFinite(sirkaOkna) || sirkaOkna <= 0) return { min, max: SIRKA_PANELU.max };
  const max = Math.max(min, Math.min(
    SIRKA_PANELU.max,
    Math.floor(sirkaOkna - SIRKA_PANELU.mapa),
    Math.floor(sirkaOkna * SIRKA_PANELU.podil),
  ));
  return { min, max };
}

export function omezSirkuPanelu(sirka, sirkaOkna) {
  const { min, max } = mezeSirkyPanelu(sirkaOkna);
  if (typeof sirka !== "number" || !Number.isFinite(sirka)) return vychoziSirkaPanelu(sirkaOkna);
  return Math.min(max, Math.max(min, Math.round(sirka)));
}

export function vychoziSirkaPanelu(sirkaOkna) {
  const zaklad = Number.isFinite(sirkaOkna) && sirkaOkna > 0
    ? Math.min(SIRKA_PANELU.vychozi, Math.round(sirkaOkna * SIRKA_PANELU.vychoziPodil))
    : SIRKA_PANELU.vychozi;
  const { min, max } = mezeSirkyPanelu(sirkaOkna);
  return Math.min(max, Math.max(min, zaklad));
}

// Načtení uložené šířky z textu v localStorage (poškozený nebo neplatný záznam vrací null).
export function sirkaPaneluZTextu(text) {
  if (text === null || text === undefined || String(text).trim() === "") return null;
  const cislo = Number(text);
  return Number.isFinite(cislo) && cislo > 0 ? Math.round(cislo) : null;
}

function nactiSirku(klic) {
  try { return sirkaPaneluZTextu(localStorage.getItem(klic)); } catch { return null; }
}

function ulozSirku(klic, sirka) {
  try {
    if (sirka === null) localStorage.removeItem(klic);
    else localStorage.setItem(klic, String(Math.round(sirka)));
  } catch { /* privátní režim */ }
}

// Připojí k desktopovému oddělovači změnu šířky myší, klávesnicí i dvojklikem pro návrat na výchozí.
export function pripojSirkuPanelu(plocha, panel, oddelovac, { jeUzky, klic = KLIC_SIRKY, sirkaOkna = () => window.innerWidth } = {}) {
  let ulozena = nactiSirku(klic);
  let tazeni = null;
  const ac = new AbortController();
  const { signal } = ac;

  const pouzij = () => {
    const okno = sirkaOkna();
    const { min, max } = mezeSirkyPanelu(okno);
    oddelovac.setAttribute("aria-valuemin", String(min));
    oddelovac.setAttribute("aria-valuemax", String(max));
    if (jeUzky?.()) {
      ukonciTazeni(false);
      plocha.style.removeProperty("--sirka-panelu");
      oddelovac.setAttribute("aria-valuenow", String(vychoziSirkaPanelu(okno)));
      return null;
    }
    if (ulozena === null) {
      plocha.style.removeProperty("--sirka-panelu");
      const vychozi = vychoziSirkaPanelu(okno);
      oddelovac.setAttribute("aria-valuenow", String(vychozi));
      return vychozi;
    }
    const omezena = omezSirkuPanelu(ulozena, okno);
    plocha.style.setProperty("--sirka-panelu", `${omezena}px`);
    oddelovac.setAttribute("aria-valuenow", String(omezena));
    return omezena;
  };

  const nastav = (nova, { ulozit = true } = {}) => {
    const omezena = omezSirkuPanelu(nova, sirkaOkna());
    ulozena = omezena;
    if (ulozit) ulozSirku(klic, omezena);
    return pouzij();
  };

  const obnovVychozi = () => {
    ulozena = null;
    ulozSirku(klic, null);
    return pouzij();
  };

  const ukonciTazeni = (ulozit) => {
    if (!tazeni) return;
    const { id, posledni } = tazeni;
    tazeni = null;
    plocha.classList.remove("meni-sirku");
    document.body.classList.remove("meni-sirku-kurzor");
    if (oddelovac.hasPointerCapture?.(id)) oddelovac.releasePointerCapture(id);
    if (ulozit && posledni !== null) ulozSirku(klic, posledni);
  };

  oddelovac.addEventListener("pointerdown", (u) => {
    if (jeUzky?.() || panel.classList.contains("siroky") || plocha.classList.contains("panel-schovany")) return;
    if (u.button !== 0) return;
    u.preventDefault();
    const pocatek = panel.offsetWidth || (ulozena ?? vychoziSirkaPanelu(sirkaOkna()));
    tazeni = { id: u.pointerId, startX: u.clientX, startSirka: pocatek, posledni: null };
    plocha.classList.add("meni-sirku");
    document.body.classList.add("meni-sirku-kurzor");
    oddelovac.setPointerCapture?.(u.pointerId);
  }, { signal });

  oddelovac.addEventListener("pointermove", (u) => {
    if (!tazeni || u.pointerId !== tazeni.id) return;
    tazeni.posledni = nastav(tazeni.startSirka + (u.clientX - tazeni.startX), { ulozit: false });
  }, { signal });

  oddelovac.addEventListener("pointerup", (u) => {
    if (tazeni && u.pointerId === tazeni.id) ukonciTazeni(true);
  }, { signal });

  oddelovac.addEventListener("pointercancel", (u) => {
    if (tazeni && u.pointerId === tazeni.id) ukonciTazeni(true);
  }, { signal });

  oddelovac.addEventListener("lostpointercapture", () => {
    if (tazeni) ukonciTazeni(true);
  }, { signal });

  window.addEventListener("blur", () => {
    if (tazeni) ukonciTazeni(true);
  }, { signal });

  oddelovac.addEventListener("dblclick", () => {
    if (jeUzky?.()) return;
    obnovVychozi();
  }, { signal });

  oddelovac.addEventListener("keydown", (u) => {
    if (jeUzky?.()) return;
    const okno = sirkaOkna();
    const { min, max } = mezeSirkyPanelu(okno);
    const aktualni = panel.offsetWidth || (ulozena === null ? vychoziSirkaPanelu(okno) : omezSirkuPanelu(ulozena, okno));
    const krok = u.shiftKey ? SIRKA_PANELU.velkyKrok : SIRKA_PANELU.krok;
    if (u.key === "ArrowRight") { u.preventDefault(); nastav(aktualni + krok); }
    else if (u.key === "ArrowLeft") { u.preventDefault(); nastav(aktualni - krok); }
    else if (u.key === "Home") { u.preventDefault(); nastav(min); }
    else if (u.key === "End") { u.preventDefault(); nastav(max); }
    else if (u.key === "Enter") { u.preventDefault(); obnovVychozi(); }
  }, { signal });

  window.addEventListener("resize", pouzij, { passive: true, signal });
  pouzij();

  return {
    pouzij,
    nastav,
    obnovVychozi,
    ulozena: () => ulozena,
    znic: () => { ukonciTazeni(false); ac.abort(); },
  };
}

// Dotykové stažení mobilního panelu za horní úchyt dolů pro zavření (M3 sheet).
export function pripojStazeniPanelu(madlo, panel, clona, { priZavreni, jeUzky, ted = () => Date.now() }) {
  let tah = null;
  const ac = new AbortController();
  const { signal } = ac;
  const koren = panel.parentElement ?? panel;

  const uklid = () => {
    koren.classList.remove("taha-panel");
    panel.style.removeProperty("--posun-panelu");
    clona?.style.removeProperty("opacity");
  };

  madlo.addEventListener("pointerdown", (u) => {
    if (!jeUzky?.() || u.target.closest("button")) return;
    if (u.pointerType === "mouse" && u.button !== 0) return;
    tah = { id: u.pointerId, startY: u.clientY, startCas: ted(), dy: 0 };
    koren.classList.add("taha-panel");
    madlo.setPointerCapture?.(u.pointerId);
  }, { signal });

  madlo.addEventListener("pointermove", (u) => {
    if (!tah || u.pointerId !== tah.id) return;
    if (!jeUzky?.()) {
      konec(u, true);
      return;
    }
    const dy = Math.max(0, u.clientY - tah.startY);
    tah.dy = dy;
    panel.style.setProperty("--posun-panelu", `${Math.round(dy)}px`);
    if (clona) {
      const vyska = Math.max(panel.offsetHeight || 400, 1);
      clona.style.opacity = String(Math.max(0, 1 - dy / vyska));
    }
  }, { signal });

  const konec = (u, zruseno = false) => {
    if (!tah || (u && "pointerId" in u && u.pointerId !== tah.id)) return;
    const { id, dy, startCas } = tah;
    tah = null;
    if (madlo.hasPointerCapture?.(id)) madlo.releasePointerCapture(id);
    uklid();
    if (zruseno) return;
    const cas = Math.max(1, ted() - startCas);
    const prah = Math.min(110, Math.max(72, (panel.offsetHeight || 400) * 0.22));
    if (dy >= prah || (dy >= 36 && dy / cas >= 0.45)) priZavreni();
  };

  madlo.addEventListener("pointerup", (u) => konec(u, false), { signal });
  madlo.addEventListener("pointercancel", (u) => konec(u, true), { signal });
  madlo.addEventListener("lostpointercapture", () => konec(null, true), { signal });
  window.addEventListener("blur", () => konec(null, true), { signal });
  window.addEventListener("resize", () => { if (tah && !jeUzky?.()) konec(null, true); }, { passive: true, signal });

  return { znic: () => { tah = null; uklid(); ac.abort(); } };
}
