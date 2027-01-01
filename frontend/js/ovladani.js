// Společné ovládací prvky a hlášky detailu, Přehledu a Analýzy.

import { ChybaApi } from "./api.js";
import { bezpecne } from "./format.js";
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

// co se nepovedlo a proč, třeba "Graf se nepodařilo načíst. Server neodpovídá."
export function popisChyby(text, chyba) {
  return [text, chyba instanceof ChybaApi && chyba.kod !== 404 && chyba.message].filter(Boolean).join(" ");
}

// Hláška v místě, kde měla být data. Tlačítko na další pokus chybí jen u chybného dotazu (4xx), ten by dopadl stejně.
export function chybaNacteni(text, chyba) {
  const tlacitko = chyba.kod >= 400 && chyba.kod < 500 ? "" : `
    <button type="button" class="btn btn-tonal btn-xs ripple focus-ring-outer" data-akce="znovu">${t("Zkusit znovu", "Try again")}</button>`;
  return `<div class="upozorneni chyba-nacteni" role="status">${ikona("chyba")}<p>${bezpecne(popisChyby(text, chyba))}</p>${tlacitko}</div>`;
}
