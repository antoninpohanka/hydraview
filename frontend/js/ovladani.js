// Společné ovládací prvky stránek Přehled a Analýza.

import { ikona } from "./ikony.js";
import { t } from "./jazyk.js";

// šipka rozbalovacího bloku (details), při otevření se otočí
export const SIPKA = ikona("dolu").replace('class="ikona"', 'class="ikona sipka"');

// skupina spojených tlačítek (M3E) s jedním aktivním
export function skupinaTlacitek(popis, atribut, volby, vybrana) {
  return `<div class="skupina mala" role="group" aria-label="${popis}">${volby.map(([kod, text]) =>
    `<button type="button" data-${atribut}="${kod}" aria-pressed="${kod === vybrana}">${text}</button>`).join("")}</div>`;
}

// přepínač části povodí podle poskytovatele dat
export function prepinacUzemi(vybrane) {
  return skupinaTlacitek(t("Území", "Area"), "uzemi",
    [["vse", t("Celé povodí", "Whole basin")], ["chmu", t("Česko", "Czechia")], ["imgw", t("Polsko", "Poland")]], vybrane);
}
