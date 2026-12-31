// Seznam stanic v levém panelu: filtrování podle země, povodí a stavu, vyhledávání a řazení.

import { cerstvost } from "./cerstvost.js";
import { ikona } from "./ikony.js";
import * as f from "./format.js";
import { t } from "./jazyk.js";
import { PORADI, TENDENCE, stav, stylBarvy, znacka } from "./stavy.js";

// normalizace bez diakritiky pro fulltext hledání (polské ł se v NFD nerozkládá, proto zvlášť)
export const proHledani = (text) => (text ?? "").normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase()
  .replace(/ł/g, "l");

const ZDROJE = ["chmu", "imgw"];
const zdrojPovodi = (kod) => (f.jePolskePovodi(kod) ? "imgw" : "chmu");

// skóre shody (menší = lepší, -1 = bez shody)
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
    this.zeme = new Set();
    this.povodi = new Set();
    this.stavy = new Set();
    this.razeni = "stav";
    this.podleShody = false;
    this.#kostra();
    this.seznamPrvek.innerHTML = '<li><div class="kostra" style="height:64px"></div></li>'.repeat(6);

    // delegace na kořen panelu, při přepnutí jazyka se vnitřek překresluje celý
    prvek.addEventListener("click", (udalost) => {
      const cil = udalost.target;
      const filtr = cil.closest("[data-filtr]")?.dataset.filtr;
      if (filtr) { this.#prepni(cil, filtr); return; }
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

  #kostra() {
    const razeni = [["stav", t("Podle stavu", "By status")], ["nazev", t("Podle názvu", "By name")],
    ["tok", t("Podle toku", "By river")]];
    this.prvek.innerHTML = `
      <div class="seznam-hlava"><h2>${t("Stanice", "Stations")}</h2><span class="pocet t-body-md"></span></div>
      <div class="cerstvost" aria-live="polite"></div>
      <div class="filtry">
        <span class="popisek" data-popisek="zeme">${t("Země", "Country")}</span>
        <div class="radek-cipu" data-filtr="zeme"></div>
        <span class="popisek" data-popisek="chmu"></span>
        <div class="radek-cipu" data-filtr="povodi" data-zdroj="chmu"></div>
        <span class="popisek" data-popisek="imgw"></span>
        <div class="radek-cipu" data-filtr="povodi" data-zdroj="imgw"></div>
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

  #prepni(cil, filtr) {
    const cip = cil.closest("button[data-hodnota]");
    if (!cip) return;
    const mnozina = { zeme: this.zeme, povodi: this.povodi, stav: this.stavy }[filtr];
    const hodnota = cip.dataset.hodnota;
    if (mnozina.has(hodnota)) mnozina.delete(hodnota); else mnozina.add(hodnota);
    cip.setAttribute("aria-pressed", String(mnozina.has(hodnota)));
    cip.querySelector(".zatrzeni")?.classList.toggle("skryte", !mnozina.has(hodnota));
    if (filtr === "zeme") {
      // povodí ze země, která už není vybraná, by seznam jen vyprázdnila
      for (const kod of this.povodi) if (!this.#zemeVybrana(zdrojPovodi(kod))) this.povodi.delete(kod);
      const melFokus = document.activeElement === cip;
      this.#vykresliFiltry();
      if (melFokus) this.prvek.querySelector(`[data-filtr="zeme"] button[data-hodnota="${CSS.escape(hodnota)}"]`)?.focus();
    }
    this.#vykresliSeznam();
  }

  #zemeVybrana(zdroj) {
    return !this.zeme.size || this.zeme.has(zdroj);
  }

  vyberPovodi(kod) {
    const uzVybrane = this.povodi.size === 1 && this.povodi.has(kod);
    this.povodi.clear();
    if (kod && !uzVybrane) this.povodi.add(kod);
    // klik na povodí v mapě má přednost před filtrem země
    if (kod && !this.#zemeVybrana(zdrojPovodi(kod))) this.zeme.clear();
    this.#vykresliFiltry();
    this.#vykresliSeznam();
  }

  aktualizuj(prvky, info) {
    const pohled = this.prvek.closest(".pohled");
    const posun = pohled?.scrollTop;
    this.stanice = prvky.map((p) => ({ id: p.id, ...p.properties }));
    this.info = info;
    this.#vykresliFiltry();
    this.#vykresliSeznam();
    if (pohled && posun !== undefined) pohled.scrollTop = posun;
  }

  hledej(dotaz) {
    this.dotaz = proHledani(dotaz.trim());
    this.#vykresliSeznam();
  }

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

  viditelne() {
    const vybrane = this.stanice.filter((s) =>
      (!this.zeme.size || this.zeme.has(s.zdroj)) &&
      (!this.povodi.size || this.povodi.has(s.povodi)) &&
      (!this.stavy.size || this.stavy.has(s.stav)) &&
      (!this.dotaz || proHledani(`${s.nazev} ${s.tok ?? ""} ${s.dbc} ${s.povodi ?? ""}`).includes(this.dotaz)));
    const poradi = (s) => PORADI.indexOf(s.stav);
    const podle = {
      stav: (a, b) => poradi(a) - poradi(b) || a.nazev.localeCompare(b.nazev, "cs"),
      nazev: (a, b) => a.nazev.localeCompare(b.nazev, "cs"),
      tok: (a, b) => (a.tok ?? "~").localeCompare(b.tok ?? "~", "cs") || a.nazev.localeCompare(b.nazev, "cs"),
    }[this.razeni];
    vybrane.sort(podle);
    if (this.podleShody && this.dotaz) {
      const shoda = (s) => { const k = shodaStanice(s, this.dotaz); return k < 0 ? 9 : k; };
      vybrane.sort((a, b) => shoda(a) - shoda(b));
    }
    return vybrane;
  }

  // čerstvost dat zvlášť za ČHMÚ a IMGW, každý zdroj se aktualizuje jinak často
  nastavCerstvost(info) {
    const prvek = this.prvek.querySelector(".cerstvost");
    const { stare, html } = cerstvost(info, { dlouhyMesic: true });
    prvek.classList.toggle("stare", stare);
    prvek.innerHTML = html;
  }

  #vykresliFiltry() {
    const pocetZdroje = {};
    const pocetPovodi = {};
    for (const s of this.stanice) {
      pocetZdroje[s.zdroj] = (pocetZdroje[s.zdroj] ?? 0) + 1;
      pocetPovodi[s.povodi] = (pocetPovodi[s.povodi] ?? 0) + 1;
    }
    const zdroje = ZDROJE.filter((zdroj) => pocetZdroje[zdroj]);
    const obe = zdroje.length > 1;
    const cip = (hodnota, vybrany, obsah, popis = null) => `
      <button type="button" class="cip" data-hodnota="${f.bezpecne(hodnota)}" aria-pressed="${vybrany}"
              ${popis ? `title="${f.bezpecne(popis)}"` : ""}>
        <span class="zatrzeni${vybrany ? "" : " skryte"}">${ikona("hotovo")}</span>${obsah}
      </button>`;

    // filtr země jen tehdy, když jsou v databázi stanice z obou zemí
    const zemePrvek = this.prvek.querySelector('[data-filtr="zeme"]');
    zemePrvek.hidden = !obe;
    this.prvek.querySelector('[data-popisek="zeme"]').hidden = !obe;
    zemePrvek.innerHTML = obe ? zdroje.map((zdroj) => cip(zdroj, this.zeme.has(zdroj),
      `<span class="tvar-znacky ${zdroj}" aria-hidden="true"></span>${f.bezpecne(f.nazevZeme(zdroj))} <span class="cisla">${pocetZdroje[zdroj]}</span>`,
      `${f.nazevZeme(zdroj)} (${f.nazevZdroje(zdroj)})`)).join("") : "";

    const povodiZdroje = {
      chmu: this.info?.povodi ?? [],
      imgw: (this.info?.imgw?.povodi ?? []).filter((p) => pocetPovodi[p.kod]),
    };
    for (const zdroj of ZDROJE) {
      const radek = this.prvek.querySelector(`[data-filtr="povodi"][data-zdroj="${zdroj}"]`);
      const popisek = this.prvek.querySelector(`[data-popisek="${zdroj}"]`);
      const viditelny = Boolean(pocetZdroje[zdroj] && povodiZdroje[zdroj].length) && this.#zemeVybrana(zdroj);
      radek.hidden = popisek.hidden = !viditelny;
      popisek.textContent = !obe ? t("Povodí", "Basin")
        : zdroj === "imgw" ? t("Povodí v Polsku", "Basins in Poland") : t("Povodí v Česku", "Basins in Czechia");
      radek.innerHTML = viditelny ? povodiZdroje[zdroj].map((p) => cip(p.kod, this.povodi.has(p.kod),
        `${f.bezpecne(f.kratkyNazevPovodi(p.kod))} <span class="cisla">${pocetPovodi[p.kod] ?? 0}</span>`,
        `${p.kod} ${f.nazevPovodi(p.kod, p.nazev)}${p.nazev_pl ? ` (${p.nazev_pl})` : ""}`)).join("") : "";
    }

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
    const posun = this.prvek.closest(".pohled")?.scrollTop;
    this.seznamPrvek.innerHTML = viditelne.length ? viditelne.map((s) => this.#polozka(s)).join("")
      : `<li class="prazdny-seznam">${t("Zadanému dotazu nebo zvoleným filtrům neodpovídá žádná stanice.",
        "No station matches the search query or selected filters.")}</li>`;
    if (posun !== undefined) this.prvek.closest(".pohled").scrollTop = posun;
    this.priZmeneFiltru(viditelne.length === this.stanice.length ? null : new Set(viditelne.map((s) => s.id)));
  }

  #polozka(s) {
    // hlavní hodnotou je veličina, podle které se vyhlašují SPA
    const [prvni, druha] = s.spa_podle === "Q" ? ["Q", "H"] : ["H", "Q"];
    const text = (v) => `${f.cislo(s[v], v)} ${v === "Q" ? "m³/s" : "cm"}`;
    const hlavni = s[prvni] !== null ? text(prvni) : s[druha] !== null ? text(druha) : "–";
    const vedlejsi = s[prvni] !== null && s[druha] !== null ? text(druha)
      : s.cas ? f.hodinyAMinuty(s.cas) : t("bez dat", "no data");
    const tend = TENDENCE[s.tendence];
    const tendence = tend ? ikona(tend.ikona, tend.nazev) : "";
    const vybrana = s.id === this.vybrana;
    return `<li><button type="button" class="polozka${vybrana ? " vybrana" : ""}" data-id="${f.bezpecne(s.id)}"
                aria-current="${vybrana}" style="${stylBarvy(s.stav)}">
        ${znacka(s.stav, s.zdroj)}
        <span class="polozka-text">
          <strong>${f.bezpecne(s.nazev)}</strong>
          <span>${f.bezpecne(s.tok ?? t("tok neuveden", "river not given"))} · ${f.bezpecne(stav(s.stav).nazev)}</span>
        </span>
        <span class="polozka-hodnota"><strong>${hlavni}${tendence}</strong><span>${vedlejsi}</span></span>
      </button></li>`;
  }
}
