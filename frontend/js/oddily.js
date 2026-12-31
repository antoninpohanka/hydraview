// Rozdělení stránek Přehled a Analýza: rozcestník v hlavičce, oddíly s kartami spojenými do jednoho celku
// a rámeček jedné stanice, ve kterém je všechno, co patří jen k ní.

import * as f from "./format.js";
import { ikona } from "./ikony.js";
import { t } from "./jazyk.js";
import { kodStavu, stav, stylBarvy } from "./stavy.js";

// hlavička stránky s rozcestníkem, oddily = [[kód, ikona, název, chybí]]
export function hlavaStranky(nadpis, popis, oddily, ovladani = "") {
  return `
    <div class="stranka-hlava">
      <div class="stranka-nazev"><h2>${nadpis}</h2><p>${popis}</p>${ovladani}</div>
      <nav class="rozcestnik" aria-label="${t("Na této stránce", "On this page")}">${oddily.map(([kod, ikonaOddilu, nazev, chybi]) => `
        <button type="button" class="cip" data-oddil="${kod}"${chybi ? " disabled" : ""}>${ikona(ikonaOddilu)}${f.bezpecne(nazev)}</button>`).join("")}</nav>
    </div>`;
}

// posun stránky na oddíl a přesun fokusu na nadpis
export function ukazOddil(stranka, kod, { plynule = false } = {}) {
  const pohyb = plynule && !matchMedia("(prefers-reduced-motion: reduce)").matches;
  stranka.querySelector(`#oddil-${kod}`)?.scrollIntoView({ behavior: pohyb ? "smooth" : "auto", block: "start" });
  stranka.querySelector(`#nadpis-${kod}`)?.focus({ preventScroll: true });
}

// obsluha kliknutí v rozcestníku, vrací true při zásahu
export function skocNaOddil(stranka, udalost) {
  const kod = udalost.target.closest("button[data-oddil]")?.dataset.oddil;
  if (kod) ukazOddil(stranka, kod, { plynule: true });
  return Boolean(kod);
}

// sekce stránky pro povodí nebo jeho část
export function oddil({ kod, nadpis, popis = "", ovladani = "" }, obsah) {
  return `
    <section class="oddil" id="oddil-${kod}" aria-labelledby="nadpis-${kod}">
      <div class="oddil-hlava">
        <div><h3 id="nadpis-${kod}" tabindex="-1">${nadpis}</h3>${popis ? `<p>${popis}</p>` : ""}</div>
        ${ovladani}
      </div>
      ${obsah}
    </section>`;
}

// karty pod sebou spojené do jednoho celku (M3E), velké rohy má jen celek
export const spojene = (...karty) => `<div class="spojene">${karty.join("")}</div>`;

// karty ve spojeném celku vedle sebe, na úzké obrazovce pod sebou (samotná karta zabere celou šířku)
export const vedleSebe = (...karty) => (karty.some(Boolean) ? `<div class="karty-vedle">${karty.join("")}</div>` : "");

// sloupec karet vedle jedné vyšší karty
export const sloupec = (...karty) => `<div class="karty-sloupec">${karty.join("")}</div>`;

// tlačítko v hlavičce stanice (na úzkém displeji zůstává jen ikona)
export function tlacitkoHlavicky(ikonaTlacitka, text, atributy) {
  return `<button type="button" class="btn btn-sm ripple focus-ring-outer" title="${f.bezpecne(text)}" ${atributy}>
    ${ikona(ikonaTlacitka)}<span class="text-tlacitka">${text}</span></button>`;
}

// stavová značka v hlavičce stanice
export function znackaStanice(udaje) {
  const kod = kodStavu(udaje.stav);
  const s = stav(kod);
  return `<span class="znacka ${kod}${udaje.zdroj === "imgw" ? " imgw" : ""}" style="${stylBarvy(kod)}"
    title="${f.bezpecne(s.nazev)}">${s.znak || ikona("vlny")}<span class="pro-ctecku">${f.bezpecne(s.nazev)}</span></span>`;
}

// rámeček jedné stanice sdílený mezi Přehledem a Analýzou
export function ramecekStanice(udaje, { kod, uroven = 3, volby = "", akce = "", trida = "" }, obsah) {
  const radek = [udaje.tok, udaje.zdroj && f.nazevZeme(udaje.zdroj)].filter(Boolean).map((text) => f.bezpecne(text)).join(" · ");
  return `
    <section class="ramecek-stanice ${trida}" id="oddil-${kod}" aria-labelledby="nadpis-${kod}">
      <div class="stanice-hlava">
        <div class="stanice-hlava-radek">
          ${znackaStanice(udaje)}
          <div class="stanice-nazev"><h${uroven} id="nadpis-${kod}" tabindex="-1">${f.bezpecne(udaje.nazev)}</h${uroven}><p>${radek}</p></div>
          <div class="stanice-akce">${akce}</div>
        </div>
        ${volby ? `<div class="stanice-volby">${volby}</div>` : ""}
      </div>
      ${obsah}
    </section>`;
}
