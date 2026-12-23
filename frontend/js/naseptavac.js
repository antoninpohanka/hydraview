// Našeptávač stanic pro hledání na záložkách Přehled a Analýza (na Mapě se filtruje přímo seznam).

import * as f from "./format.js";
import { locale, t } from "./jazyk.js";
import { proHledani, shodaStanice } from "./seznam.js";
import { stav, stylBarvy, znacka } from "./stavy.js";

const NEJVIC = 8;

export class Naseptavac {
  constructor(pole, seznam, { priVyberu }) {
    this.pole = pole;
    this.seznam = seznam;
    this.priVyberu = priVyberu;
    this.stanice = [];
    this.nalezene = [];
    this.aktivni = -1;
    // preventDefault, ať klik na návrh nespustí blur dřív, než dojde click
    seznam.addEventListener("pointerdown", (u) => u.preventDefault());
    seznam.addEventListener("click", (u) => {
      const navrh = u.target.closest("li[data-id]");
      if (navrh) this.#vyber(navrh.dataset.id);
    });
  }

  nastavStanice(prvky) {
    this.stanice = prvky.map((p) => ({ id: p.id, ...p.properties }));
  }

  zobraz(dotaz) {
    const d = proHledani(dotaz.trim());
    if (!d) {
      this.zavri();
      return;
    }
    this.nalezene = this.stanice.map((s) => [shodaStanice(s, d), s]).filter(([k]) => k >= 0)
      .sort((a, b) => a[0] - b[0] || a[1].nazev.localeCompare(b[1].nazev, locale()))
      .slice(0, NEJVIC).map(([, s]) => s);
    this.aktivni = this.nalezene.length ? 0 : -1;
    this.#vykresli();
  }

  zavri() {
    if (this.seznam.hidden && !this.nalezene.length) return;
    this.seznam.hidden = true;
    this.seznam.innerHTML = "";
    this.nalezene = [];
    this.aktivni = -1;
    this.pole.setAttribute("aria-expanded", "false");
    this.pole.removeAttribute("aria-activedescendant");
  }

  otevreny() {
    return !this.seznam.hidden;
  }

  klavesa(u) {
    if (!this.otevreny()) return false;
    if (u.key === "ArrowDown" || u.key === "ArrowUp") {
      u.preventDefault();
      if (!this.nalezene.length) return true;
      const krok = u.key === "ArrowDown" ? 1 : -1;
      this.aktivni = (this.aktivni + krok + this.nalezene.length) % this.nalezene.length;
      this.#oznac();
      return true;
    }
    if (u.key === "Enter") {
      u.preventDefault();
      if (this.aktivni >= 0) this.#vyber(this.nalezene[this.aktivni].id);
      return true;
    }
    if (u.key === "Escape") {
      this.zavri();
      return true;
    }
    return false;
  }

  #vykresli() {
    this.seznam.innerHTML = this.nalezene.length ? this.nalezene.map((s, i) => `
      <li id="navrh-${i}" role="option" data-id="${f.bezpecne(s.id)}" aria-selected="${i === this.aktivni}"
          style="${stylBarvy(s.stav)}">
        ${znacka(s.stav, s.zdroj)}
        <span class="text"><strong>${f.bezpecne(s.nazev)}</strong>
          <span>${f.bezpecne(s.tok ?? t("tok neuveden", "river not given"))} · ${f.bezpecne(stav(s.stav).nazev)}</span></span>
      </li>`).join("")
      : `<li class="prazdny" role="presentation">${t("Zadanému dotazu neodpovídá žádná stanice.", "No station matches the query.")}</li>`;
    this.seznam.hidden = false;
    this.pole.setAttribute("aria-expanded", "true");
    this.#oznac();
  }

  #oznac() {
    this.seznam.querySelectorAll("li[data-id]").forEach((li, i) => {
      li.setAttribute("aria-selected", String(i === this.aktivni));
      if (i === this.aktivni) li.scrollIntoView({ block: "nearest" });
    });
    if (this.aktivni >= 0) this.pole.setAttribute("aria-activedescendant", `navrh-${this.aktivni}`);
    else this.pole.removeAttribute("aria-activedescendant");
  }

  #vyber(id) {
    this.zavri();
    this.priVyberu(id);
  }
}
