// Jazyk stránky: čeština (výchozí), nebo angličtina. Texty jsou přímo u kódu, který je
// zobrazuje, v obou jazycích: t("Stanice", "Stations"). Statické texty v index.html mají
// anglickou podobu v atributech data-en… (prelozStranku). Volbu z přepínače si prohlížeč
// pamatuje (localStorage "jazyk"); odkaz s ?lang=en otevře stránku anglicky, nic neukládá.

const JAZYKY = { cs: "cs-CZ", en: "en-GB" };   // en-GB: den před měsícem a 24hodinový čas jako v češtině
const KLIC = "jazyk";
const ATRIBUTY = ["title", "placeholder", "aria-label", "content"];

let aktualni = "cs";
const posluchaci = new Set();

const platny = (kod) => Object.hasOwn(JAZYKY, kod ?? "");

export const jazyk = () => aktualni;
export const anglicky = () => aktualni === "en";
export const locale = () => JAZYKY[aktualni];        // pro Intl: čísla, data, řazení
export const t = (cs, en) => (aktualni === "en" ? en : cs);

// Jazyk při otevření stránky: ?lang= v adrese, jinak volba z přepínače, jinak čeština.
export function vychoziJazyk() {
  const zAdresy = new URLSearchParams(location.search).get("lang");
  if (platny(zAdresy)) return zAdresy;
  try {
    const ulozeny = localStorage.getItem(KLIC);
    if (platny(ulozeny)) return ulozeny;
  } catch { /* soukromé okno může úložiště zakázat */ }
  return "cs";
}

// ulozit: jen volba přepínačem; počáteční nastavení se neukládá
export function nastavJazyk(kod, { ulozit = false } = {}) {
  aktualni = platny(kod) ? kod : "cs";
  document.documentElement.lang = aktualni;
  if (ulozit) {
    try { localStorage.setItem(KLIC, aktualni); } catch { /* nevadí */ }
  }
  prelozStranku();
  for (const posluchac of posluchaci) posluchac(aktualni);
}

// posluchac(kod) se zavolá po každé změně jazyka
export function priZmeneJazyka(posluchac) {
  posluchaci.add(posluchac);
}

// Statické texty v HTML. Česky jsou přímo v prvku, anglicky v atributu data-en (text prvku;
// prvek nesmí mít uvnitř další značky) nebo data-en-title, data-en-placeholder,
// data-en-aria-label, data-en-content. Česká podoba se při prvním překladu uloží vedle
// (data-cs…), aby šlo přepnout zpátky.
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
