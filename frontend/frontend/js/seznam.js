// Seznam stanic v panelu: filtry podle povodí a stavu, hledání a řazení. Co filtr skryje,
// mapa ztlumí (priZmeneFiltru), aby bylo vidět, kde stanice jsou.

import { ikona } from "./ikony.js";
import * as f from "./format.js";
import { PORADI, TENDENCE, stav, stylBarvy, znacka } from "./stavy.js";

const KRATKE_NAZVY_POVODI = { "2-01": "Odra", "2-02": "Opava", "2-03": "Ostravice a Olše", "2-04": "Lužická Nisa" };

// bez diakritiky a velkých písmen: „cerna“ najde Černou Nisu
const proHledani = (text) => (text ?? "").normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();

export class Seznam {
  constructor(prvek, { priVyberu, priZmeneFiltru }) {
    this.prvek = prvek;
    this.priVyberu = priVyberu;
    this.priZmeneFiltru = priZmeneFiltru;
    this.stanice = [];
    this.info = null;
    this.vybrana = null;
    this.dotaz = "";
    this.povodi = new Set();
    this.stavy = new Set();
    this.razeni = "stav";
    this.prvek.innerHTML = `
      <div class="seznam-hlava"><h2>Stanice</h2><span class="pocet t-body-md"></span></div>
      <div class="cerstvost" aria-live="polite"></div>
      <div class="filtry">
        <span class="popisek">Povodí</span>
        <div class="radek-cipu" data-filtr="povodi"></div>
        <span class="popisek">Stav</span>
        <div class="radek-cipu" data-filtr="stav"></div>
      </div>
      <div class="skupina mala" role="group" aria-label="Řazení">
        <button type="button" data-razeni="stav" aria-pressed="true">Podle stavu</button>
        <button type="button" data-razeni="nazev" aria-pressed="false">Podle názvu</button>
        <button type="button" data-razeni="tok" aria-pressed="false">Podle toku</button>
      </div>
      <ul class="seznam" aria-label="Stanice"></ul>`;
    this.seznamPrvek = prvek.querySelector(".seznam");
    this.seznamPrvek.innerHTML = '<li><div class="kostra" style="height:64px"></div></li>'.repeat(6);   // než přijdou data

    prvek.querySelector('[data-filtr="povodi"]').addEventListener("click", (u) => this.#prepni(u, this.povodi));
    prvek.querySelector('[data-filtr="stav"]').addEventListener("click", (u) => this.#prepni(u, this.stavy));
    prvek.querySelector(".skupina").addEventListener("click", (udalost) => {
      const tlacitko = udalost.target.closest("button[data-razeni]");
      if (!tlacitko) return;
      this.razeni = tlacitko.dataset.razeni;
      for (const b of tlacitko.parentElement.children) b.setAttribute("aria-pressed", String(b === tlacitko));
      this.#vykresliSeznam();
    });
    this.seznamPrvek.addEventListener("click", (udalost) => {
      const polozka = udalost.target.closest("[data-id]");
      if (polozka) this.priVyberu(polozka.dataset.id);
    });
  }

  #prepni(udalost, mnozina) {
    const cip = udalost.target.closest("button[data-hodnota]");
    if (!cip) return;
    const hodnota = cip.dataset.hodnota;
    if (mnozina.has(hodnota)) mnozina.delete(hodnota); else mnozina.add(hodnota);
    cip.setAttribute("aria-pressed", String(mnozina.has(hodnota)));
    cip.querySelector(".zatrzeni")?.classList.toggle("skryte", !mnozina.has(hodnota));
    this.#vykresliSeznam();
  }

  // prvky: features z /api/stanice; info: /api/info
  aktualizuj(prvky, info) {
    this.stanice = prvky.map((p) => ({ id: p.id, ...p.properties }));
    this.info = info;
    this.#vykresliFiltry();
    this.#vykresliSeznam();
  }

  hledej(dotaz) {
    this.dotaz = proHledani(dotaz.trim());
    this.#vykresliSeznam();
  }

  vyber(id) {
    this.vybrana = id;
    for (const polozka of this.seznamPrvek.querySelectorAll("[data-id]")) {
      polozka.classList.toggle("vybrana", polozka.dataset.id === id);
      polozka.setAttribute("aria-current", polozka.dataset.id === id ? "true" : "false");
    }
  }

  // Stanice, které filtr a hledání propustí (pro mapu a pro Enter v hledání)
  viditelne() {
    return this.stanice.filter((s) =>
      (!this.povodi.size || this.povodi.has(s.povodi)) &&
      (!this.stavy.size || this.stavy.has(s.stav)) &&
      (!this.dotaz || proHledani(`${s.nazev} ${s.tok ?? ""} ${s.dbc} ${s.povodi ?? ""}`).includes(this.dotaz)));
  }

  nastavCerstvost(info) {
    const cerstvost = this.prvek.querySelector(".cerstvost");
    if (!info?.posledni_mereni) {
      cerstvost.innerHTML = `${ikona("varovani")}<span>V databázi zatím nejsou žádná měření.</span>`;
      return;
    }
    const stari = Date.now() - new Date(info.posledni_mereni).getTime();
    cerstvost.classList.toggle("stare", stari > 3 * 3600e3);
    cerstvost.innerHTML = `${ikona("cas")}<span>Poslední měření ${f.denACas(info.posledni_mereni)}
      (${f.predChvili(info.posledni_mereni)})${stari > 3 * 3600e3 ? " – stahování asi neběží" : ""}</span>`;
  }

  #vykresliFiltry() {
    const povodiPrvek = this.prvek.querySelector('[data-filtr="povodi"]');
    const pocetPovodi = {};
    for (const s of this.stanice) pocetPovodi[s.povodi] = (pocetPovodi[s.povodi] ?? 0) + 1;
    povodiPrvek.innerHTML = (this.info?.povodi ?? []).map((p) => `
      <button type="button" class="cip" data-hodnota="${f.bezpecne(p.kod)}" aria-pressed="${this.povodi.has(p.kod)}"
              title="${f.bezpecne(p.kod)} ${f.bezpecne(p.nazev)}">
        <span class="zatrzeni${this.povodi.has(p.kod) ? "" : " skryte"}">${ikona("hotovo")}</span>
        ${f.bezpecne(KRATKE_NAZVY_POVODI[p.kod] ?? p.kod)} <span class="cisla">${pocetPovodi[p.kod] ?? 0}</span>
      </button>`).join("");

    const stavPrvek = this.prvek.querySelector('[data-filtr="stav"]');
    const pocetStavu = {};
    for (const s of this.stanice) pocetStavu[s.stav] = (pocetStavu[s.stav] ?? 0) + 1;
    stavPrvek.innerHTML = PORADI.filter((kod) => pocetStavu[kod] || this.stavy.has(kod)).map((kod) => `
      <button type="button" class="cip" data-hodnota="${kod}" aria-pressed="${this.stavy.has(kod)}">
        <span class="tecka stav-tecka ${kod}" style="${stylBarvy(kod)}"></span>
        ${f.bezpecne(stav(kod).nazev)} <span class="cisla">${pocetStavu[kod] ?? 0}</span>
      </button>`).join("");
    this.prvek.querySelector(".pocet").textContent = f.pocetSlovem(this.stanice.length, "stanice", "stanice", "stanic");
  }

  #vykresliSeznam() {
    const viditelne = this.viditelne();
    const poradi = (s) => PORADI.indexOf(s.stav);
    const podle = {
      stav: (a, b) => poradi(a) - poradi(b) || a.nazev.localeCompare(b.nazev, "cs"),
      nazev: (a, b) => a.nazev.localeCompare(b.nazev, "cs"),
      tok: (a, b) => (a.tok ?? "~").localeCompare(b.tok ?? "~", "cs") || a.nazev.localeCompare(b.nazev, "cs"),
    }[this.razeni];
    viditelne.sort(podle);

    const posun = this.prvek.closest(".pohled")?.scrollTop;
    this.seznamPrvek.innerHTML = viditelne.length ? viditelne.map((s) => this.#polozka(s)).join("")
      : `<li class="prazdny-seznam">Žádná stanice neodpovídá hledání nebo filtrům.</li>`;
    if (posun !== undefined) this.prvek.closest(".pohled").scrollTop = posun;
    this.priZmeneFiltru(viditelne.length === this.stanice.length ? null : new Set(viditelne.map((s) => s.id)));
  }

  #polozka(s) {
    // napřed veličina, podle které se u stanice vyhlašují SPA (C10)
    const [prvni, druha] = s.spa_podle === "Q" ? ["Q", "H"] : ["H", "Q"];
    const text = (v) => `${f.cislo(s[v], v)} ${v === "Q" ? "m³/s" : "cm"}`;
    const hlavni = s[prvni] !== null ? text(prvni) : s[druha] !== null ? text(druha) : "–";
    const vedlejsi = s[prvni] !== null && s[druha] !== null ? text(druha)
                     : s.cas ? f.hodinyAMinuty(s.cas) : "bez dat";
    const t = TENDENCE[s.tendence];                     // neznámý kód ze serveru se prostě nezobrazí
    const tendence = t ? ikona(t.ikona, t.nazev) : "";
    const vybrana = s.id === this.vybrana;
    return `<li><button type="button" class="polozka${vybrana ? " vybrana" : ""}" data-id="${f.bezpecne(s.id)}"
                aria-current="${vybrana}" style="${stylBarvy(s.stav)}">
        ${znacka(s.stav)}
        <span class="polozka-text">
          <strong>${f.bezpecne(s.nazev)}</strong>
          <span>${f.bezpecne(s.tok ?? "tok neuveden")} · ${f.bezpecne(stav(s.stav).nazev)}</span>
        </span>
        <span class="polozka-hodnota"><strong>${hlavni}${tendence}</strong><span>${vedlejsi}</span></span>
      </button></li>`;
  }
}
