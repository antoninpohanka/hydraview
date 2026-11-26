// Přepínání jazyka rozhraní (cs/en) a překlad statických atributů data-en* v HTML.

const JAZYKY = { cs: "cs-CZ", en: "en-GB" };   // en-GB kvůli 24h času a dd/mm
const KLIC = "jazyk";
const ATRIBUTY = ["title", "placeholder", "aria-label", "content"];

let aktualni = "cs";
const posluchaci = new Set();

const platny = (kod) => Object.hasOwn(JAZYKY, kod ?? "");

export const jazyk = () => aktualni;
export const anglicky = () => aktualni === "en";
export const locale = () => JAZYKY[aktualni];
export const t = (cs, en) => (aktualni === "en" ? en : cs);

export function vychoziJazyk() {
  const zAdresy = new URLSearchParams(location.search).get("lang");
  if (platny(zAdresy)) return zAdresy;
  try {
    const ulozeny = localStorage.getItem(KLIC);
    if (platny(ulozeny)) return ulozeny;
  } catch { /* privátní režim */ }
  return "cs";
}

export function nastavJazyk(kod, { ulozit = false } = {}) {
  aktualni = platny(kod) ? kod : "cs";
  document.documentElement.lang = aktualni;
  if (ulozit) {
    try { localStorage.setItem(KLIC, aktualni); } catch { /* ignorovat */ }
  }
  prelozStranku();
  for (const posluchac of posluchaci) posluchac(aktualni);
}

export function priZmeneJazyka(posluchac) {
  posluchaci.add(posluchac);
}

// Při prvním přepnutí si uloží původní české texty do data-cs*, aby šlo přepnout zpět.
export function prelozStranku(koren = document) {
  for (const prvek of koren.querySelectorAll("[data-en]")) {
    prvek.dataset.cs ??= prvek.textContent;
    prvek.textContent = t(prvek.dataset.cs, prvek.dataset.en);
  }
  for (const atribut of ATRIBUTY) {
    for (const prvek of koren.querySelectorAll(`[data-en-${atribut}]`)) {
      if (!prvek.hasAttribute(`data-cs-${atribut}`)) prvek.setAttribute(`data-cs-${atribut}`, prvek.getAttribute(atribut) ?? "");
      prvek.setAttribute(atribut, t(prvek.getAttribute(`data-cs-${atribut}`), prvek.getAttribute(`data-en-${atribut}`)));
    }
  }
}
