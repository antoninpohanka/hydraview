// Seznam stanic v panelu: filtry podle povodí a stavu, hledání a řazení. Co filtr skryje,
// mapa ztlumí (priZmeneFiltru), aby bylo vidět, kde stanice jsou.

import { ikona } from "./ikony.js";
import * as f from "./format.js";
import { t } from "./jazyk.js";
import { PORADI, TENDENCE, stav, stylBarvy, znacka } from "./stavy.js";

const kratkyNazevPovodi = (kod) => ({ "2-01": "Odra", "2-02": "Opava", "2-03": t("Ostravice a Olše", "Ostravice and Olše"),
                                     "2-04": "Lužická Nisa" })[kod] ?? kod;

// bez diakritiky a velkých písmen: „cerna“ najde Černou Nisu (používá i naseptavac.js)
export const proHledani = (text) => (text ?? "").normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();

// Jak dobře stanice odpovídá hledání, menší je lepší: název začíná dotazem, název ho obsahuje,
// tok, číslo stanice; -1 = vůbec. Dotaz už prošel proHledani. Pořadí návrhů i výsledků na telefonu.
export function shodaStanice(s, dotaz) {
  const nazev = proHledani(s.nazev);
  if (nazev.startsWith(dotaz)) return 0;
  if (nazev.includes(dotaz)) return 1;
  if (proHledani(s.tok).includes(dotaz)) return 2;
  return (s.dbc ?? "").includes(dotaz) ? 3 : -1;
}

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
    this.podleShody = false;                 // telefon při hledání: nejlepší shoda první (app.js)
    this.#kostra();
    this.seznamPrvek.innerHTML = '<li><div class="kostra" style="height:64px"></div></li>'.repeat(6);   // než přijdou data

    // Jeden posluchač na celý panel: kostra se po změně jazyka vypíše znovu a posluchače
    // na jejích prvcích by zmizely s nimi.
    prvek.addEventListener("click", (udalost) => {
      const cil = udalost.target;
      const filtr = cil.closest("[data-filtr]")?.dataset.filtr;
      if (filtr) { this.#prepni(cil, filtr === "povodi" ? this.povodi : this.stavy); return; }
      const razeni = cil.closest("button[data-razeni]");
      if (razeni) {
        this.razeni = razeni.dataset.razeni;
        for (const b of razeni.parentElement.children) b.setAttribute("aria-pressed", String(b === razeni));
        this.#vykresliSeznam();
        return;
      }
      const polozka = cil.closest(".seznam [data-id]");
      if (polozka) this.priVyberu(polozka.dataset.id);
    });
  }

  // Hlavička, filtry a řazení; seznam stanic se do ní vypíše zvlášť
  #kostra() {
    const razeni = [["stav", t("Podle stavu", "By status")], ["nazev", t("Podle názvu", "By name")],
                    ["tok", t("Podle toku", "By river")]];
    this.prvek.innerHTML = `
      <div class="seznam-hlava"><h2>${t("Stanice", "Stations")}</h2><span class="pocet t-body-md"></span></div>
      <div class="cerstvost" aria-live="polite"></div>
      <div class="filtry">
        <span class="popisek">${t("Povodí", "Basin")}</span>
        <div class="radek-cipu" data-filtr="povodi"></div>
        <span class="popisek">${t("Stav", "Status")}</span>
        <div class="radek-cipu" data-filtr="stav"></div>
      </div>
      <div class="skupina mala" role="group" aria-label="${t("Řazení", "Sort")}">
        ${razeni.map(([kod, popis]) => `<button type="button" data-razeni="${kod}"
          aria-pressed="${kod === this.razeni}">${popis}</button>`).join("")}
      </div>
      <ul class="seznam" aria-label="${t("Stanice", "Stations")}"></ul>`;
    this.seznamPrvek = this.prvek.querySelector(".seznam");
  }

  // Po změně jazyka: vše znovu, filtry, řazení a hledání zůstanou
  preloz() {
    const posun = this.prvek.closest(".pohled")?.scrollTop;
    this.#kostra();
    if (this.info) {
      this.#vykresliFiltry();
      this.#vykresliSeznam();
      this.nastavCerstvost(this.info);
    }
    if (posun !== undefined) this.prvek.closest(".pohled").scrollTop = posun;
  }

  #prepni(cil, mnozina) {
    const cip = cil.closest("button[data-hodnota]");
    if (!cip) return;
    const hodnota = cip.dataset.hodnota;
    if (mnozina.has(hodnota)) mnozina.delete(hodnota); else mnozina.add(hodnota);
    cip.setAttribute("aria-pressed", String(mnozina.has(hodnota)));
    cip.querySelector(".zatrzeni")?.classList.toggle("skryte", !mnozina.has(hodnota));
    this.#vykresliSeznam();
  }

  // Kliknutí na obrys povodí na mapě: vybere jen toto povodí, další kliknutí na totéž povodí výběr zruší
  vyberPovodi(kod) {
    const uzVybrane = this.povodi.size === 1 && this.povodi.has(kod);
    this.povodi.clear();
    if (kod && !uzVybrane) this.povodi.add(kod);
    for (const cip of this.prvek.querySelectorAll('[data-filtr="povodi"] button[data-hodnota]')) {
      const vybrany = this.povodi.has(cip.dataset.hodnota);
      cip.setAttribute("aria-pressed", String(vybrany));
      cip.querySelector(".zatrzeni")?.classList.toggle("skryte", !vybrany);
    }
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

  // Na telefonu se při hledání schová řazení (aplikace.css), výsledky jdou podle shody
  seradPodleShody(ano) {
    if (this.podleShody === ano) return;
    this.podleShody = ano;
    if (this.dotaz) this.#vykresliSeznam();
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
      cerstvost.innerHTML = `${ikona("varovani")}<span>${t("V databázi zatím nejsou žádná měření.",
                                                          "There are no measurements in the database yet.")}</span>`;
      return;
    }
    const stari = Date.now() - new Date(info.posledni_mereni).getTime();
    cerstvost.classList.toggle("stare", stari > 3 * 3600e3);
    cerstvost.innerHTML = `${ikona("cas")}<span>${t("Poslední měření", "Last measurement")} ${f.denACas(info.posledni_mereni)}
      (${f.predChvili(info.posledni_mereni)})${stari > 3 * 3600e3
        ? t(" – stahování asi neběží", " – downloading is probably not running") : ""}</span>`;
  }

  #vykresliFiltry() {
    const povodiPrvek = this.prvek.querySelector('[data-filtr="povodi"]');
    const pocetPovodi = {};
    for (const s of this.stanice) pocetPovodi[s.povodi] = (pocetPovodi[s.povodi] ?? 0) + 1;
    povodiPrvek.innerHTML = (this.info?.povodi ?? []).map((p) => `
      <button type="button" class="cip" data-hodnota="${f.bezpecne(p.kod)}" aria-pressed="${this.povodi.has(p.kod)}"
              title="${f.bezpecne(p.kod)} ${f.bezpecne(f.nazevPovodi(p.kod, p.nazev))}">
        <span class="zatrzeni${this.povodi.has(p.kod) ? "" : " skryte"}">${ikona("hotovo")}</span>
        ${f.bezpecne(kratkyNazevPovodi(p.kod))} <span class="cisla">${pocetPovodi[p.kod] ?? 0}</span>
      </button>`).join("");

    const stavPrvek = this.prvek.querySelector('[data-filtr="stav"]');
    const pocetStavu = {};
    for (const s of this.stanice) pocetStavu[s.stav] = (pocetStavu[s.stav] ?? 0) + 1;
    stavPrvek.innerHTML = PORADI.filter((kod) => pocetStavu[kod] || this.stavy.has(kod)).map((kod) => `
      <button type="button" class="cip" data-hodnota="${kod}" aria-pressed="${this.stavy.has(kod)}">
        <span class="tecka stav-tecka ${kod}" style="${stylBarvy(kod)}"></span>
        ${f.bezpecne(stav(kod).nazev)} <span class="cisla">${pocetStavu[kod] ?? 0}</span>
      </button>`).join("");
    this.prvek.querySelector(".pocet").textContent = f.pocet(this.stanice.length, ["stanice", "stanice", "stanic"],
                                                             ["station", "stations"]);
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
    if (this.podleShody && this.dotaz) {
      // shoda jen v kódu povodí nebo přes hranici názvu a toku (-1) až na konec; sort je stabilní
      const shoda = (s) => { const k = shodaStanice(s, this.dotaz); return k < 0 ? 9 : k; };
      viditelne.sort((a, b) => shoda(a) - shoda(b));
    }

    const posun = this.prvek.closest(".pohled")?.scrollTop;
    this.seznamPrvek.innerHTML = viditelne.length ? viditelne.map((s) => this.#polozka(s)).join("")
      : `<li class="prazdny-seznam">${t("Žádná stanice neodpovídá hledání nebo filtrům.",
                                        "No station matches the search or filters.")}</li>`;
    if (posun !== undefined) this.prvek.closest(".pohled").scrollTop = posun;
    this.priZmeneFiltru(viditelne.length === this.stanice.length ? null : new Set(viditelne.map((s) => s.id)));
  }

  #polozka(s) {
    // napřed veličina, podle které se u stanice vyhlašují SPA (C10)
    const [prvni, druha] = s.spa_podle === "Q" ? ["Q", "H"] : ["H", "Q"];
    const text = (v) => `${f.cislo(s[v], v)} ${v === "Q" ? "m³/s" : "cm"}`;
    const hlavni = s[prvni] !== null ? text(prvni) : s[druha] !== null ? text(druha) : "–";
    const vedlejsi = s[prvni] !== null && s[druha] !== null ? text(druha)
                     : s.cas ? f.hodinyAMinuty(s.cas) : t("bez dat", "no data");
    const tend = TENDENCE[s.tendence];                  // neznámý kód ze serveru se prostě nezobrazí
    const tendence = tend ? ikona(tend.ikona, tend.nazev) : "";
    const vybrana = s.id === this.vybrana;
    return `<li><button type="button" class="polozka${vybrana ? " vybrana" : ""}" data-id="${f.bezpecne(s.id)}"
                aria-current="${vybrana}" style="${stylBarvy(s.stav)}">
        ${znacka(s.stav)}
        <span class="polozka-text">
          <strong>${f.bezpecne(s.nazev)}</strong>
          <span>${f.bezpecne(s.tok ?? t("tok neuveden", "river not given"))} · ${f.bezpecne(stav(s.stav).nazev)}</span>
        </span>
        <span class="polozka-hodnota"><strong>${hlavni}${tendence}</strong><span>${vedlejsi}</span></span>
      </button></li>`;
  }
}
