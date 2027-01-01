// Detail stanice v bočním panelu: aktuální stav, graf s předpovědí a limity,
// charakteristiky, měrná křivka a přesnost předpovědí. U polských stanic (IMGW) charakteristiky IMGW,
// ledové jevy, výstražný a poplachový stav a povinné uvedení zdroje.

import { api } from "./api.js";
import * as f from "./format.js";
import { GrafRady, grafKrivky, grafMesicnich, grafPresnosti } from "./graf.js";
import { ikona } from "./ikony.js";
import { jazyk, locale, t } from "./jazyk.js";
import { doplnZimy, grafZim, hydrologickyRok, kalendarZimy, legendaLedu, nazevZimy, vetaZimy } from "./led.js";
import { SIPKA, chybaNacteni, popisChyby } from "./ovladani.js";
import { pojem, pojemVeliciny } from "./pojmy.js";
import { POVODNOVE, TENDENCE, kodStavu, stav, stylBarvy } from "./stavy.js";

// počet dní před posledním měřením (vse = celá řada)
export const OBDOBI = {
  "3d": { cs: "3 dny", en: "3 days", dni: 3 },
  "7d": { cs: "Týden", en: "Week", dni: 7 },
  "30d": { cs: "Měsíc", en: "Month", dni: 30 },
  "1r": { cs: "Rok", en: "Year", dni: 365 },
  "10r": { cs: "10 let", en: "10 years", dni: 3653 },
  vse: { cs: "Vše", en: "All", dni: null },
};

export const VYCHOZI = { velicina: null, obdobi: "7d", od: null, do: null, limity: true, osa: false,
                         predpoved: true, starsi: false, normal: false };

const popisKroku = (krok) => ({
  puvodni: t("původní krok měření (obvykle 10 minut)", "original measurement step (usually 10 minutes)"),
  hodina: t("hodinové průměry", "hourly means"),
  den: t("denní průměry", "daily means"),
  mesic: t("měsíční průměry", "monthly means"),
})[krok] ?? krok;
// kód limitu + stav pro barvu tečky (Q50 bere barvu extrémní povodně)
const LIMITY = [["sucho", "sucho"], ["spa1", "spa1"], ["spa2", "spa2"], ["spa3", "spa3"], ["q50", "extremni"]];
const nazevLimitu = (kod) => (kod === "q50" ? t("Úroveň Q50", "Q50 level") : stav(kod).nazev);
const jeImgw = (d) => d?.zdroj === "imgw";
const ustav = (d) => (jeImgw(d) ? "IMGW" : t("ČHMÚ", "CHMI"));
// "proti průměru za prosinec" (4. pád = 1. pád u měsíců) a anglicky "vs the December mean"
const MESICE_CS = ["leden", "únor", "březen", "duben", "květen", "červen", "červenec", "srpen", "září", "říjen", "listopad", "prosinec"];
const MESICE_EN_DLOUHE = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
  "November", "December"];

// charakteristické hodnoty IMGW (řádky tabulky) a jednotky veličin
const CHARAKTERISTIKY_IMGW = [
  ["NN", "Nejnižší zaznamenaná (NN)", "Lowest on record (NN)"],
  ["SN", "Průměr ročních minim (SN)", "Mean annual minimum (SN)"],
  ["SS", "Průměrná hodnota (SS)", "Mean (SS)"],
  ["SW", "Průměr ročních maxim (SW)", "Mean annual maximum (SW)"],
  ["WW", "Nejvyšší zaznamenaná (WW)", "Highest on record (WW)"],
];
const JEDNOTKY = { H: "cm", Q: "m³/s", T: "°C" };

export class Detail {
  constructor(prvek, { priZavreni, priZmene, priChybe, priRozsireni, priAnalyze, popisZpet }) {
    this.prvek = prvek;
    this.priAnalyze = priAnalyze;
    this.popisZpet = popisZpet ?? (() => t("Zpět na seznam", "Back to the list"));
    this.priZavreni = priZavreni;
    this.priZmene = priZmene;
    this.priChybe = priChybe;
    this.priRozsireni = priRozsireni;
    this.id = null;
    this.detail = null;
    this.chyba = null; // držíme si chybu pro případ přepnutí jazyka
    this.nastaveni = { ...VYCHOZI };
    this.grafy = [];
    this.prerusit = null;
    this.prerusitGraf = null;
    this.prerusitPredpoved = null;
    this.prerusitLed = null;
    this.rokLedu = null;        // vybraná zima v kartě ledových jevů
    this.mesicniVelicina = "Q"; // měsíční charakteristiky IMGW: průtok nebo vodní stav
    this.nenactene = new Map(); // co se v detailu nepodařilo načíst -> funkce, která to zkusí znovu
    prvek.addEventListener("click", (u) => { if (u.target.closest('[data-akce="znovu"]')) this.#znovu(); });
  }

  async otevri(id, nastaveni = {}) {
    const stejna = id === this.id && this.detail;
    this.nastaveni = { ...VYCHOZI, ...nastaveni };
    if (!jeKratkeObdobi(this.nastaveni)) this.nastaveni.starsi = false;
    if (stejna) { // jen změna období nebo veličiny
      this.#doplnVelicinu();
      this.#nastavOvladani();
      await this.#nactiGraf();
      return;
    }
    this.#uklid();
    this.id = id;
    this.detail = null;
    this.chyba = null;
    this.rokLedu = null;
    this.mesicniVelicina = "Q";
    this.prerusit = new AbortController();
    const signal = this.prerusit.signal;
    this.prvek.innerHTML = kostra();
    try {
      this.detail = await api.detail(id, signal);
    } catch (chyba) {
      if (chyba.name === "AbortError") return;
      this.chyba = chyba;
      this.#zobrazChybu();
      return;
    }
    this.#doplnVelicinu();
    this.#vykresli();
    this.#nactiPredpovedStavu();
    await this.#nactiGraf();
  }

  // výchozí veličina: ta, podle které se vyhlašují SPA, jinak první dostupná
  #doplnVelicinu() {
    const veliciny = this.detail.veliciny.map((v) => v.velicina);
    if (!veliciny.includes(this.nastaveni.velicina)) {
      this.nastaveni.velicina = veliciny.includes(this.detail.spa_podle) ? this.detail.spa_podle : veliciny[0] ?? "H";
    }
  }

  zavri() {
    this.#uklid();
    this.id = null;
    this.detail = null;
    this.chyba = null;
    this.prvek.innerHTML = "";
  }

  aktualizujZpet() {
    const tlacitko = this.prvek.querySelector("[data-akce=zpet]");
    if (!tlacitko) return;
    const popis = this.popisZpet();
    tlacitko.title = popis;
    tlacitko.innerHTML = ikona("zpet", popis);
  }

  #zobrazChybu() {
    this.prvek.innerHTML = chybaHtml(this.chyba, this.popisZpet());
    this.prvek.querySelector("[data-akce=zpet]")?.addEventListener("click", () => this.priZavreni());
  }

  // hláška přímo na místě chybějící části, plátno grafu pod ní zůstává pro další pokus
  #ukazChybu(cast, misto, text, chyba, znovu) {
    this.nenactene.set(cast, znovu);
    for (const prvek of [...misto.children]) if (prvek.tagName !== "CANVAS") prvek.remove();
    misto.insertAdjacentHTML("beforeend", chybaNacteni(text, chyba));
  }

  // jedno kliknutí zkusí znovu všechno, co se v detailu nenačetlo
  #znovu() {
    if (!this.detail) {
      this.otevri(this.id, this.nastaveni);
      return;
    }
    for (const hlaska of this.prvek.querySelectorAll(".chyba-nacteni")) hlaska.setAttribute("aria-busy", "true");
    const casti = [...this.nenactene.values()];
    this.nenactene.clear();
    for (const nacti of casti) nacti();
  }

  // překreslí detail v novém jazyce z už načtených dat bez ztráty rozbalených karet a scrollu
  async preloz() {
    if (this.id && this.chyba) { this.#zobrazChybu(); return; }
    if (!this.id || !this.detail) return;
    const rozbalene = [...this.prvek.querySelectorAll("details")].map((d) => d.open);
    const pohled = this.prvek.closest(".pohled");
    const posun = pohled?.scrollTop;
    this.prerusit?.abort();
    this.prerusitPredpoved?.abort();
    this.prerusitLed?.abort();
    this.prerusit = new AbortController();
    this.#vykresli();
    this.prvek.querySelectorAll("details").forEach((d, i) => { if (rozbalene[i]) d.open = true; });
    if (pohled && posun !== undefined) pohled.scrollTop = posun;
    this.#nactiPredpovedStavu();
    await this.#nactiGraf();
  }

  // obnova aktuálních hodnot v pozadí bez překreslení celého panelu
  async obnov() {
    if (!this.id || !this.detail) return;
    const id = this.id;
    try {
      const novy = await api.detail(id);
      if (id !== this.id || novy.aktualni.cas === this.detail.aktualni.cas) return;
      this.detail = novy;
      const stary = this.prvek.querySelector(".hrdina");
      const novyHrdina = htmlNaPrvek(this.#hrdina());
      // starou předpověď necháme do načtení nové, ať karta neposkočí
      novyHrdina.querySelector(".predpoved-stavu").innerHTML = stary?.querySelector(".predpoved-stavu")?.innerHTML ?? "";
      stary?.replaceWith(novyHrdina);
      this.#nactiPredpovedStavu({ potichu: true });
      if (!this.nastaveni.od && !this.nastaveni.do) await this.#nactiGraf({ potichu: true });
    } catch { /* obnova v pozadí, chyba až při akci uživatele */ }
  }

  #uklid() {
    this.prerusit?.abort();
    this.prerusitGraf?.abort();
    this.prerusitPredpoved?.abort();
    this.prerusitLed?.abort();
    this.nenactene.clear();
    for (const graf of this.grafy) graf.znic();
    this.grafy = [];
    this.grafRady = null;
    this.grafMesicni = null;
    this.grafLedu = null;
  }

  // Vykreslení

  #vykresli() {
    const d = this.detail;
    this.nenactene.clear();
    for (const graf of this.grafy) graf.znic();
    this.grafy = [];
    this.grafRady = null;
    this.grafMesicni = null;
    this.grafLedu = null;
    const zpet = this.popisZpet();
    const siroky = this.prvek.closest(".panel")?.classList.contains("siroky");
    const sirka = siroky ? t("Zúžit panel", "Narrow the panel") : t("Rozšířit panel", "Widen the panel");
    const povodi = d.povodi ? f.nazevPovodi(d.povodi, d.povodi_nazev) : t("mimo zájmové území", "outside the area of interest");
    const analyza = t("Dlouhodobá analýza stanice", "Long-term analysis of the station");
    this.prvek.innerHTML = `
      <div class="detail-hlava">
        <button class="icon-btn icon-btn-standard icon-btn-sm ripple focus-ring-outer" type="button"
                data-akce="zpet" title="${zpet}">${ikona("zpet", zpet)}</button>
        <div class="nazev">
          <h2>${f.bezpecne(d.nazev)}</h2>
          <p>${f.bezpecne(d.tok ?? t("tok neuveden", "river not given"))} · ${f.bezpecne(povodi)}</p>
        </div>
        <button class="icon-btn icon-btn-standard icon-btn-sm ripple focus-ring-outer" type="button"
                data-akce="analyza" title="${analyza}">${ikona("analyza", analyza)}</button>
        <button class="icon-btn icon-btn-standard icon-btn-sm ripple focus-ring-outer rozsirit" type="button"
                data-akce="rozsirit" title="${sirka}">${ikona(siroky ? "zmensit" : "zvetsit", sirka)}</button>
      </div>
      ${this.#hrdina()}
      ${this.#kartaGrafu()}
      ${this.#kartaCharakteristik()}
      ${d.imgw?.jevy ? this.#kartaLedu() : ""}
      ${d.merna_krivka ? this.#kartaKrivky() : ""}
      ${d.predpovedi.H || d.predpovedi.Q ? this.#kartaPresnosti() : ""}
      ${this.#kartaInformaci()}
      ${this.#zdrojDat()}`;

    this.prvek.querySelector("[data-akce=zpet]").addEventListener("click", () => this.priZavreni());
    this.prvek.querySelector("[data-akce=analyza]").addEventListener("click", () => this.priAnalyze?.(this.id));
    this.prvek.querySelector("[data-akce=rozsirit]").addEventListener("click", () => {
      const siroky = this.priRozsireni();
      const tlacitko = this.prvek.querySelector("[data-akce=rozsirit]");
      const popis = siroky ? t("Zúžit panel", "Narrow the panel") : t("Rozšířit panel", "Widen the panel");
      tlacitko.innerHTML = ikona(siroky ? "zmensit" : "zvetsit", popis);
      tlacitko.title = popis;
    });
    this.#napojOvladaniGrafu();
    this.#napojKarty();
    this.#nastavOvladani();
  }

  #hrdina() {
    const d = this.detail;
    const a = d.aktualni;
    const s = stav(a.stav);
    const hodnota = (velicina) => {
      const jednotka = d.veliciny.find((v) => v.velicina === velicina)?.jednotka ?? { H: "cm", Q: "m3/s", T: "°C" }[velicina];
      return { cislo: f.cislo(a[velicina], velicina), jednotka: f.bezpecne(f.jednotka(jednotka)) };
    };
    // napřed veličina, podle které se vyhlašují SPA (u Šance pod nádrží průtok)
    const poradi = d.spa_podle === "Q" ? ["Q", "H"] : ["H", "Q"];
    const hlavni = poradi.find((v) => a[v] !== null) ?? null;
    const vedlejsi = ["H", "Q", "T"].filter((v) => v !== hlavni && a[v] !== null);
    const tendence = a.tendence ? TENDENCE[a.tendence] : null;

    let obsah;
    if (hlavni) {
      const h = hodnota(hlavni);
      obsah = `
        <div class="hrdina-hodnoty">
          <div class="velka-hodnota"><span class="cislo">${h.cislo}<small>${h.jednotka}</small></span>
            <span class="co">${pojemVeliciny(hlavni, f.nazevVeliciny(hlavni))}</span></div>
          ${vedlejsi.map((v) => { const x = hodnota(v); return `<div class="velka-hodnota mala-hodnota">
            <span class="cislo">${x.cislo}<small>${x.jednotka}</small></span><span class="co">${pojemVeliciny(v, f.nazevVeliciny(v))}</span></div>`; }).join("")}
        </div>
        <div class="hrdina-radek">
          ${tendence ? `<span class="tendence">${ikona(tendence.ikona)}${pojem("tendence", f.bezpecne(tendence.nazev))}
             <span class="cisla">(${f.znamenko(a.zmena_3h, "H")} cm ${t("za 3 h", "in 3 h")})</span></span>` : ""}
          <span class="casove-razitko">${ikona("cas")}${f.denACas(a.cas)}
             <span>(${f.predChvili(a.cas)})</span></span>
        </div>`;
    } else {
      const posledni = Object.entries(a.posledni ?? {}).filter(([, p]) => p).map(([v, p]) =>
        `${f.nazevVeliciny(v)} ${f.cislo(p.hodnota, v)} ${v === "Q" ? "m³/s" : v === "T" ? "°C" : "cm"} (${f.denACas(p.cas)})`);
      obsah = `<p class="popis">${t("Aktuální měření nejsou k dispozici", "Current measurements are unavailable")}${posledni.length
        ? `. ${t("Poslední zaznamenané hodnoty", "Last recorded values")}: ${posledni.join(", ")}.` : "."}</p>`;
    }
    return `
      <section class="hrdina" style="${stylBarvy(a.stav)}" aria-label="${t("Aktuální stav", "Current status")}">
        <div class="hrdina-radek">
          <span class="stav-cip"><span class="stav-tecka ${kodStavu(a.stav)}" style="${stylBarvy(a.stav)}"></span>${f.bezpecne(s.nazev)}</span>
          ${d.spa_podle ? `<span class="t-body-sm" style="color:var(--md-sys-color-on-surface-variant)">
            ${jeImgw(d) ? t(`${pojem("stavy_pl", "výstražný a poplachový stav")} IMGW podle vodního stavu`,
              `IMGW ${pojem("stavy_pl", "warning and alarm levels")} based on water level`)
              : t(`${pojem("spa", "stupně povodňové aktivity")} podle ${d.spa_podle === "H" ? "vodního stavu" : "průtoku"}`,
                `${pojem("spa", "flood levels")} based on ${d.spa_podle === "H" ? "water level" : "discharge"}`)}</span>` : ""}
        </div>
        ${obsah}
        <div class="predpoved-stavu"></div>
      </section>`;
  }

  // potichu = při obnově na pozadí necháme po chybě předchozí předpověď
  async #nactiPredpovedStavu({ potichu = false } = {}) {
    const d = this.detail;
    const velicina = d.spa_podle && d.predpovedi[d.spa_podle] ? d.spa_podle : d.predpovedi.H ? "H" : null;
    if (!velicina) return;
    this.prerusitPredpoved?.abort();
    this.prerusitPredpoved = new AbortController();
    const signal = this.prerusitPredpoved.signal;
    const id = this.id;
    let p;
    try {
      p = await api.predpoved(id, velicina, signal);
    } catch (chyba) {
      const misto = this.prvek.querySelector(".predpoved-stavu");
      if (chyba.name === "AbortError" || (potichu && !misto.querySelector(".chyba-nacteni"))) return;
      this.#ukazChybu("predpoved", misto, t("Předpověď se nepodařilo načíst.", "The forecast could not be loaded."), chyba,
        () => this.#nactiPredpovedStavu());
      return;
    }
    const misto = this.prvek.querySelector(".predpoved-stavu");
    if (signal.aborted || id !== this.id || !misto) return;
    this.nenactene.delete("predpoved");
    misto.replaceChildren();
    if (!p.nejvyssi) return;
    const konec = p.body.length ? p.body[p.body.length - 1].cas : null;
    const budoucnost = p.body.filter((b) => b.hodnota !== null && b.hodnota !== undefined
      && (!d.aktualni.cas || b.cas > d.aktualni.cas));
    const stara = (konec && d.aktualni.cas && konec <= d.aktualni.cas) || (jeImgw(d) && !budoucnost.length);
    const pocatek = f.denACas(p.pocatek);
    if (stara) {
      const text = jeImgw(d) ? starsiPredpovedImgw(p.pocatek, d.aktualni.cas)
        : t(`Platnost poslední dostupné předpovědi ČHMÚ (počátek ${pocatek}) již skončila. Novější běh není v databázi k dispozici.`,
          `The latest available CHMI forecast (issued ${pocatek}) has expired. No newer run is available in the database.`);
      misto.innerHTML = `<div class="upozorneni">${ikona("predpoved")}<p>${text}</p></div>`;
      return;
    }
    const n = p.nejvyssi;
    let stavPredpovedi = n.stav;
    if (jeImgw(d)) {
      const maxH = Math.max(...budoucnost.map((b) => b.hodnota));
      const lim = d.limity?.H;
      if (lim?.poplachovy !== null && lim?.poplachovy !== undefined && maxH >= lim.poplachovy) stavPredpovedi = "pl_poplachovy";
      else if (lim?.vystrazny !== null && lim?.vystrazny !== undefined && maxH >= lim.vystrazny) stavPredpovedi = "pl_vystrazny";
      else if (lim?.vystrazny != null || lim?.poplachovy != null) stavPredpovedi = "normalni";
      else stavPredpovedi = "bez_limitu";
    }
    const vazne = POVODNOVE.includes(stavPredpovedi);
    const jednotka = f.bezpecne(f.jednotka(p.jednotka));
    const hodnotaHtml = (b) => `<strong class="cisla">${f.cislo(b.hodnota, velicina)} ${jednotka}</strong> (${f.denACas(b.cas)})`;
    const stavText = stavPredpovedi ? `, ${f.bezpecne(prvniMalym(stav(stavPredpovedi).nazev))}` : "";
    // IMGW předpovídá jednu hodnotu na den, vypíšeme proto jednotlivé dny a ne jen maximum
    const dny = budoucnost.map(hodnotaHtml).join(", ");
    misto.innerHTML = `
      <div class="upozorneni${vazne ? " vazne" : ""}" style="${stavPredpovedi ? stylBarvy(stavPredpovedi) : ""}">
        ${ikona(vazne ? "varovani" : "predpoved")}
        <p>${jeImgw(d) ? t(`Předpověď IMGW (počátek ${pocatek}): ${dny}`, `IMGW forecast (issued ${pocatek}): ${dny}`)
          : t(`Předpověď ČHMÚ (počátek ${pocatek}): předpokládané maximum ${hodnotaHtml(n)}`,
            `CHMI forecast (issued ${pocatek}): expected peak ${hodnotaHtml(n)}`)}${stavText}.</p>
      </div>`;
  }

  #kartaGrafu() {
    const d = this.detail;
    if (!d.veliciny.length) {
      return `<section class="karta karta-grafu" aria-label="${t("Graf", "Chart")}"><div class="upozorneni">${ikona("info")}
        <p>${t("Pro tuto stanici nejsou v databázi k dispozici žádná měření vodního stavu, průtoku ani teploty vody.",
               "No measurements of water level, discharge, or water temperature are available for this station in the database.")}</p></div></section>`;
    }
    const veliciny = d.veliciny.map((v) => `
      <button type="button" data-velicina="${v.velicina}">${f.bezpecne(f.nazevVeliciny(v.velicina))}</button>`).join("");
    const obdobi = Object.entries(OBDOBI).map(([kod, o]) =>
      `<button type="button" class="cip" data-obdobi="${kod}">${t(o.cs, o.en)}</button>`).join("");
    return `
      <section class="karta karta-grafu" aria-label="${t("Graf", "Chart")}">
        <div class="graf-ovladani">
          ${d.veliciny.length ? `<div class="skupina" role="group" aria-label="${t("Veličina", "Quantity")}">${veliciny}</div>` : ""}
          <div class="radek-cipu" role="group" aria-label="${t("Období", "Period")}">${obdobi}
            <button type="button" class="cip" data-obdobi="vlastni">${ikona("kalendar")}${t("Vlastní", "Custom")}</button></div>
          <div class="vlastni-obdobi skryte">
            <label>${t("od", "from")} <input type="date" data-pole="od" min="1800-01-01" max="2200-12-31"></label>
            <label>${t("do", "to")} <input type="date" data-pole="do" min="1800-01-01" max="2200-12-31"></label>
            <button type="button" class="btn btn-tonal btn-xs ripple focus-ring-outer" data-akce="pouzit">${t("Zobrazit", "Show")}</button>
          </div>
          <div class="radek-cipu" role="group" aria-label="${t("Zobrazované prvky", "Displayed layers")}">
            <button type="button" class="cip" data-volba="predpoved">${ikona("predpoved")}${t("Předpověď", "Forecast")}</button>
            <button type="button" class="cip" data-volba="starsi">${t("Starší předpovědi", "Older forecasts")}</button>
            <button type="button" class="cip" data-volba="limity">${t("Limity", "Limits")}</button>
            <button type="button" class="cip" data-volba="osa">${t("Osa s limity", "Axis with limits")}</button>
            <button type="button" class="cip" data-volba="normal"></button>
          </div>
        </div>
        <div class="graf-obal"><canvas role="img" aria-label="${t("Graf časové řady", "Time series chart")}"></canvas></div>
        <div class="graf-legenda t-body-sm"></div>
        <div class="graf-pata">
          <span class="graf-popis"></span>
          <span class="export" role="group" aria-label="${t("Stáhnout zobrazená data", "Download the displayed data")}">${ikona("stahnout")}
            <a class="btn btn-tonal btn-xs ripple focus-ring-outer disabled" data-format="csv" download
               title="${t("CSV: oddělovač čárka, desetinná tečka, kódování UTF-8 (pro strojové zpracování)",
                          "CSV: comma-separated, decimal point, UTF-8 encoding (for programmatic processing)")}">CSV</a>
            <a class="btn btn-tonal btn-xs ripple focus-ring-outer disabled" data-format="xlsx" download
               title="${t("XLSX: formátované hodnoty a časové údaje pro Microsoft Excel", "XLSX: formatted numeric and date-time values for Microsoft Excel")}">Excel</a>
          </span>
        </div>
      </section>`;
  }

  #napojOvladaniGrafu() {
    const karta = this.prvek.querySelector(".karta-grafu");
    if (!karta.querySelector("canvas")) return;
    karta.querySelector(".export").addEventListener("click", (u) => this.#stahni(u));
    karta.querySelector(".skupina")?.addEventListener("click", (u) => {
      const b = u.target.closest("button[data-velicina]");
      if (b) this.#zmen({ velicina: b.dataset.velicina });
    });
    karta.addEventListener("click", (u) => {
      const obdobi = u.target.closest("[data-obdobi]");
      if (obdobi) {
        if (obdobi.dataset.obdobi === "vlastni") {
          const pole = karta.querySelector(".vlastni-obdobi");
          pole.classList.toggle("skryte");
          obdobi.setAttribute("aria-pressed", String(!pole.classList.contains("skryte") || !!this.nastaveni.od));
          if (!pole.classList.contains("skryte")) this.#predvyplnPole();
        } else {
          karta.querySelector(".vlastni-obdobi").classList.add("skryte");
          this.#zmen({ obdobi: obdobi.dataset.obdobi, od: null, do: null });
        }
        return;
      }
      const volba = u.target.closest("[data-volba]");
      if (volba && !volba.disabled) this.#zmen({ [volba.dataset.volba]: !this.nastaveni[volba.dataset.volba] });
      if (u.target.closest("[data-akce=pouzit]")) {
        const od = karta.querySelector('[data-pole="od"]').value;
        const doDne = karta.querySelector('[data-pole="do"]').value;
        if (!jePlatneDatum(od) || !jePlatneDatum(doDne) || od > doDne) {
          this.priChybe(t("Zadejte platný počátek i konec období v rozmezí let 1800 až 2200 (počáteční datum nesmí být pozdější než koncové).",
                          "Enter a valid start and end date between 1800 and 2200 (the start date must not be later than the end date)."));
          return;
        }
        this.#zmen({ obdobi: "vlastni", od, do: doDne });
      }
    });
  }

  #predvyplnPole() {
    const karta = this.prvek.querySelector(".karta-grafu");
    const okno = this.okno ?? {};
    if (okno.od) karta.querySelector('[data-pole="od"]').value = f.proPoleData(okno.od);
    if (okno.do) karta.querySelector('[data-pole="do"]').value = f.proPoleData(okno.do);
  }

  #zmen(zmena) {
    this.nastaveni = { ...this.nastaveni, ...zmena };
    if (!jeKratkeObdobi(this.nastaveni)) this.nastaveni.starsi = false;
    this.priZmene(this.nastaveni);
    this.#nastavOvladani();
    this.#nactiGraf();
  }

  // vypne nebo skryje volby, které pro danou veličinu či období nedávají smysl
  #nastavOvladani() {
    const karta = this.prvek.querySelector(".karta-grafu");
    if (!karta?.querySelector("canvas")) return;
    const n = this.nastaveni;
    const d = this.detail;
    for (const b of karta.querySelectorAll("[data-velicina]")) b.setAttribute("aria-pressed", String(b.dataset.velicina === n.velicina));
    for (const b of karta.querySelectorAll("[data-obdobi]")) {
      b.setAttribute("aria-pressed", String(b.dataset.obdobi === n.obdobi || (b.dataset.obdobi === "vlastni" && n.obdobi === "vlastni")));
    }
    const maLimity = ["H", "Q"].includes(n.velicina) && Object.values(d.limity?.[n.velicina] ?? {})
      .some((h) => typeof h === "number");
    const maPredpoved = ["H", "Q"].includes(n.velicina) && !!d.predpovedi[n.velicina];
    const kratke = jeKratkeObdobi(n);
    const povolene = {
      predpoved: maPredpoved,
      starsi: maPredpoved && kratke,
      limity: maLimity,
      osa: maLimity && n.limity,
      normal: !!this.#normaly(n.velicina)?.length,
    };
    const normal = karta.querySelector('[data-volba="normal"]');
    if (normal) {
      normal.textContent = n.velicina === "H" ? t("Dlouhodobé vodní stavy", "Long-term water levels")
        : t("Dlouhodobé průtoky", "Long-term discharges");
    }
    for (const b of karta.querySelectorAll("[data-volba]")) {
      const volba = b.dataset.volba;
      b.disabled = !povolene[volba];
      b.classList.toggle("skryte", !povolene[volba] && !(volba === "osa" && maLimity));
      b.setAttribute("aria-pressed", String(povolene[volba] && !!n[volba]));
    }
  }

  // dlouhodobé měsíční průměry pro graf: průtok z ČHMÚ i IMGW, vodní stav jen z IMGW
  #normaly(velicina) {
    const ch = this.detail?.charakteristiky;
    if (velicina === "Q") return ch?.mesicni ?? null;
    if (velicina === "H") return ch?.mesicni_h ?? null;
    return null;
  }

  // potichu = při obnově na pozadí necháme po chybě předchozí graf
  async #nactiGraf({ potichu = false } = {}) {
    const karta = this.prvek.querySelector(".karta-grafu");
    if (!karta?.querySelector("canvas")) return;
    this.prerusitGraf?.abort();
    this.prerusitGraf = new AbortController();
    const signal = this.prerusitGraf.signal;
    const n = this.nastaveni;
    const d = this.detail;
    const obal = karta.querySelector(".graf-obal");
    for (const prvek of obal.querySelectorAll(".nacitani-blok, .chyba-nacteni")) prvek.remove();
    obal.insertAdjacentHTML("beforeend", '<div class="nacitani-blok"><div class="nacitani"></div></div>');

    const maPredpoved = ["H", "Q"].includes(n.velicina) && !!d.predpovedi[n.velicina];
    try {
      const parametry = { velicina: n.velicina };
      if (n.obdobi === "vlastni" && jePlatneDatum(n.od) && jePlatneDatum(n.do) && n.od <= n.do) {
        parametry.od = f.proApi(new Date(`${n.od}T00:00:00`));
        parametry.do = f.proApi(new Date(`${n.do}T23:59:59`));
      } else {
        const velicina = d.veliciny.find((v) => v.velicina === n.velicina);
        const o = OBDOBI[n.obdobi] ?? OBDOBI["7d"];
        if (velicina) {
          const konec = new Date(velicina.do).getTime();
          parametry.od = o.dni ? f.proApi(konec - o.dni * 864e5) : velicina.od;
        }
      }
      const [rada, predpoved] = await Promise.all([
        api.rada(this.id, parametry, signal),
        maPredpoved && n.predpoved ? api.predpoved(this.id, n.velicina, signal) : null,
      ]);
      let behy = null;
      if (maPredpoved && n.starsi && jeKratkeObdobi(n) && rada.od) {
        behy = (await api.behy(this.id, { velicina: n.velicina, od: rada.od, do: rada.do, pocet: 40 }, signal)).behy;
        if (predpoved) behy = behy.filter((b) => b.pocatek !== predpoved.pocatek);
      }
      this.okno = { od: rada.od, do: rada.do };
      this.nenactene.delete("graf");
      this.#nastavExport({ velicina: n.velicina, od: rada.od, do: rada.do, krok: rada.krok });
      this.#zobrazGraf(rada, predpoved, behy);
    } catch (chyba) {
      if (chyba.name === "AbortError" || (potichu && this.grafRady)) return;
      this.#skryjGraf();
      this.#ukazChybu("graf", obal, t("Graf se nepodařilo načíst.", "The chart could not be loaded."), chyba, () => this.#nactiGraf());
    } finally {
      if (!signal.aborted) obal.querySelector(".nacitani-blok")?.remove();
    }
  }

  // graf předchozího období nebo veličiny by pod novým nastavením klamal
  #skryjGraf() {
    const karta = this.prvek.querySelector(".karta-grafu");
    this.#znicGraf(this.grafRady);
    this.grafRady = null;
    karta.querySelector("canvas").setAttribute("aria-label", t("Graf časové řady", "Time series chart"));
    karta.querySelector(".graf-legenda").replaceChildren();
    karta.querySelector(".graf-popis").replaceChildren();
    this.#nastavExport(null);
  }

  #znicGraf(graf) {
    graf?.znic();
    this.grafy = this.grafy.filter((g) => g !== graf);
  }

  // odkazy na stažení platí pro zobrazený graf, bez něj jsou vypnuté
  #nastavExport(parametry) {
    for (const odkaz of this.prvek.querySelectorAll(".export [data-format]")) {
      odkaz.classList.toggle("disabled", !parametry);
      if (parametry) odkaz.href = api.exportUrl(this.id, { ...parametry, format: odkaz.dataset.format, jazyk: jazyk() });
      else odkaz.removeAttribute("href");
    }
  }

  // Během přípravy souboru je vidět, že se na něm pracuje, a když se to nepovede, tak i proč. Otevření v novém panelu
  // a uložení přes nabídku prohlížeče nechává na samotném odkazu.
  async #stahni(u) {
    const odkaz = u.target.closest("a[href]");
    if (!odkaz || u.ctrlKey || u.metaKey || u.shiftKey || u.altKey) return;
    u.preventDefault();
    const skupina = u.currentTarget;
    if (skupina.hasAttribute("aria-busy")) return;
    skupina.setAttribute("aria-busy", "true");
    try {
      const { jmeno, obsah } = await api.soubor(odkaz.href);
      ulozSoubor(obsah, jmeno);
    } catch (chyba) {
      this.priChybe(chyba.kod === 504
        ? t("Soubor se nestihl připravit, zkuste prosím kratší období.", "The file could not be prepared in time, please try a shorter period.")
        : popisChyby(t("Soubor se nepodařilo stáhnout.", "The file could not be downloaded."), chyba));
    } finally {
      skupina.removeAttribute("aria-busy");
    }
  }

  #zobrazGraf(rada, predpoved, behy) {
    const karta = this.prvek.querySelector(".karta-grafu");
    const n = this.nastaveni;
    const d = this.detail;
    if (!this.grafRady) {
      this.grafRady = new GrafRady(karta.querySelector("canvas"));
      this.grafy.push(this.grafRady);
    }
    const konecPredpovedi = predpoved?.body?.length ? new Date(predpoved.body[predpoved.body.length - 1].cas).getTime() : null;
    const posledniMereni = rada.body.length ? new Date(rada.body[rada.body.length - 1].cas).getTime() : null;
    const oknoDo = rada.do ? new Date(rada.do).getTime() : null;
    const zakotveni = posledniMereni ?? oknoDo;
    // předpověď kreslíme jen pokud zasahuje za poslední měření (nebo zvolené okno) a patří k zobrazenému oknu
    const zacatekPredpovedi = predpoved?.pocatek ? new Date(predpoved.pocatek).getTime() : null;
    const platna = n.predpoved && konecPredpovedi && (!zakotveni ||
      (konecPredpovedi > zakotveni && zacatekPredpovedi - zakotveni < 2 * 864e5));
    // hlášku o vypršení ukazujeme jen když opravdu skončila před posledním měřením
    const posledniHodnota = d.veliciny.find((v) => v.velicina === n.velicina)?.do;
    const skoncila = konecPredpovedi && posledniHodnota && konecPredpovedi < new Date(posledniHodnota).getTime();
    const od = rada.od ? new Date(rada.od).getTime() : undefined;
    let doCas = rada.do ? new Date(rada.do).getTime() : undefined;
    // denní body předpovědi IMGW by na samém okraji grafu byly oříznuté napůl, necháme jim tam kousek místa
    if (platna && doCas) doCas = Math.max(doCas, konecPredpovedi + (jeImgw(d) ? 3 * 36e5 : 0));
    this.grafRady.zobraz({
      rada,
      predpoved: platna ? predpoved : null,
      behy,
      limity: d.limity?.[n.velicina],
      normal: this.#normaly(n.velicina),
      volby: { ...n, od, do: doCas, osaSLimity: n.osa },
      zdroj: d.zdroj,
    });

    const canvas = karta.querySelector("canvas");
    const jednotka = f.jednotka(rada.jednotka);
    const nazev = f.nazevVeliciny(rada.velicina);
    const odText = f.denACas(rada.od), doText = f.denACas(rada.do);
    canvas.setAttribute("aria-label", rada.body.length
      ? `${nazev} ${t(`od ${odText} do ${doText}`, `from ${odText} to ${doText}`)}, ${f.pocet(rada.body.length, ["bod", "body", "bodů"], ["point", "points"])}`
      : `${nazev}: ${t("v tomto období nejsou data", "no data in this period")}`);

    const zdroje = rada.zdroje.map((z) => `${z.ukazatel} (${z.overeno ? t("ověřená", "verified")
                                                                       : t("provozní", "operational")}, ${z.bodu})`).join(", ");
    karta.querySelector(".graf-popis").textContent = rada.body.length
      ? `${popisKroku(rada.krok)} · ${jeImgw(d) ? t("řady IMGW", "IMGW series") : t("řady ČHMÚ", "CHMI series")}: ${zdroje}`
      : t("Ve zvoleném období nejsou k dispozici žádná data.", "No data are available for the selected period.");

    const polozky = [`<span><b style="color:var(--md-sys-color-primary)">━</b> ${pojemVeliciny(rada.velicina, f.bezpecne(nazev))} [${f.bezpecne(jednotka)}]</span>`];
    const pocatek = predpoved?.pocatek ? f.denACas(predpoved.pocatek) : "";
    if (platna) polozky.push(`<span><b style="color:var(--md-sys-color-tertiary)">╍</b> ${t(`předpověď ${ustav(d)} (počátek ${pocatek})`, `${ustav(d)} forecast (issued ${pocatek})`)}</span>`);
    else if (n.predpoved && predpoved?.pocatek && skoncila) {
      polozky.push(`<span>${t(`platnost poslední předpovědi ${ustav(d)} (počátek ${pocatek}) již skončila`, `the latest ${ustav(d)} forecast (issued ${pocatek}) has expired`)}</span>`);
    }
    if (n.starsi && behy?.length) polozky.push(`<span><b style="color:hsl(from var(--md-sys-color-tertiary) h s l / 45%)">━</b> ${f.pocet(behy.length,
      ["starší předpověď", "starší předpovědi", "starších předpovědí"], ["older forecast", "older forecasts"])}</span>`);
    if (n.normal && this.#normaly(n.velicina)?.length) {
      const popis = n.velicina === "H" ? t("dlouhodobý průměrný vodní stav v měsíci", "long-term mean water level of the month")
        : t("dlouhodobý průměrný průtok v měsíci", "long-term mean discharge of the month");
      const obdobiNormalu = f.bezpecne((d.charakteristiky.mesicni_obdobi ?? d.charakteristiky.obdobi ?? "").replace(/\s*[-–]\s*/, t(" až ", " to ")));
      polozky.push(`<span><b style="color:var(--md-sys-color-secondary)">┄</b> ${popis} (${obdobiNormalu})</span>`);
    }
    karta.querySelector(".graf-legenda").innerHTML = polozky.join("");
  }

  // Charakteristiky

  #kartaCharakteristik() {
    const ch = this.detail.charakteristiky;
    if (!ch) return "";
    if (ch.zdroj === "imgw") return this.#kartaCharakteristikImgw();
    const q = this.detail.aktualni.Q;
    const udaje = [];
    if (ch.prumerny_prutok !== null) {
      udaje.push([t("Dlouhodobý průměrný průtok", "Long-term mean discharge"), `${f.cislo(ch.prumerny_prutok, "Q")} m³/s`]);
    }
    if (ch.prumerna_srazka !== null) {
      udaje.push([t("Průměrná roční srážka na povodí", "Mean annual precipitation on the basin"), `${f.cislo(ch.prumerna_srazka)} mm`]);
    }
    const prekroceni = q !== null && ch.m_denni.length ? dnyPrekroceni(q, ch.m_denni) : null;
    if (prekroceni) udaje.push([t("Aktuální průtok je v průměru překročen", "The current discharge is on average exceeded"), prekroceni]);

    // Q50 v katalogu a v tabulce N-letých průtoků se u stanic na Odře liší, tak na to upozorníme
    const q50Katalog = this.detail.limity?.Q?.q50 ?? null;
    const q50Soubor = ch.n_lete.find((r) => r.n === 50)?.q ?? null;
    const q50 = `${f.cislo(q50Katalog, "Q")} m³/s`;
    const jinaQ50 = q50Katalog !== null && q50Soubor !== null && q50Katalog !== q50Soubor
      ? t(` Poznámka: katalog stanic uvádí pro hranici extrémní povodně hodnotu Q50 = ${q50}.
          Příčinu rozdílu oproti tabulce N-letých průtoků ČHMÚ neuvádí.`,
          ` Note: the station catalogue lists Q50 = ${q50} as the extreme flood threshold.
          CHMI does not document the discrepancy with the N-year discharge table.`) : "";
    const vyhodnoceno = ch.n_lete_vyhodnoceno ? ` (${t("vyhodnoceno", "evaluated")} ${f.bezpecne(ch.n_lete_vyhodnoceno)})` : "";
    const prutok = t("Průtok [m³/s]", "Discharge [m³/s]");
    const obdobiText = (hodnota) => f.bezpecne((hodnota ?? "").replace(/\s*[-–]\s*/, t(" až ", " to ")));
    const nlete = ch.n_lete.length ? `
      <h4 class="t-title-sm" style="margin:4px 0 0">${pojem("n_lety", t("N-leté průtoky", "N-year discharges"))}${vyhodnoceno}</h4>
      <table class="tabulka"><thead><tr><th>${t("Doba opakování", "Return period")}</th><th>${prutok}</th></tr></thead><tbody>
        ${ch.n_lete.map((r) => `<tr class="${q !== null && q >= r.q ? "aktualni-radek" : ""}"><td>${f.pocet(r.n,
          ["rok", "roky", "let"], ["year", "years"])}</td>
          <td>${f.cislo(r.q, "Q")}</td></tr>`).join("")}
      </tbody></table>
      <p class="popis t-body-sm">${t("N-letý průtok je v průměru dosažen nebo překročen jednou za N let.",
        "The N-year discharge is on average reached or exceeded once in N years.")}${jinaQ50}</p>` : "";
    const mdenni = ch.m_denni.length ? `
      <details><summary class="t-label-lg">${SIPKA}${t("M-denní průtoky", "M-day discharges")} (${obdobiText(ch.obdobi)})</summary>
        <table class="tabulka"><thead><tr><th>${t("Dní v roce", "Days a year")}</th><th>${prutok}</th></tr></thead><tbody>
          ${ch.m_denni.map((r) => `<tr><td>${r.m}</td><td>${f.cislo(r.q, "Q")}</td></tr>`).join("")}
        </tbody></table>
        <p class="popis t-body-sm">${t(`${pojem("m_denni", "M-denní průtok")} je v průměru dosažen nebo překročen po dobu M dní v roce. Hodnota ${pojem("q355", "Q355")} představuje hranici hydrologického sucha.`,
          `The ${pojem("m_denni", "M-day discharge")} is reached or exceeded on average for M days per year. ${pojem("q355", "Q355")} defines the hydrological drought threshold.`)}</p>
      </details>` : "";
    const obdobi = ch.obdobi ? ` ${obdobiText(ch.obdobi)}` : "";
    return `
      <section class="karta karta-charakteristik" aria-label="${t("Charakteristiky", "Characteristics")}">
        <div class="karta-hlava">${ikona("charakteristiky")}<h3>${t("Dlouhodobé charakteristiky", "Long-term characteristics")}</h3></div>
        ${udaje.length ? `<div class="dvojice">${udaje.map(([popis, hodnota]) =>
          `<div class="udaj"><span>${popis}</span><strong>${hodnota}</strong></div>`).join("")}</div>` : ""}
        ${ch.mesicni.length ? `<h4 class="t-title-sm" style="margin:4px 0 0">${t("Dlouhodobé měsíční průtoky", "Long-term monthly discharges")}
            (${obdobiText(ch.mesicni_obdobi)})</h4>
          <div class="maly-graf"><canvas role="img" aria-label="${t("Dlouhodobé průměrné průtoky v měsících",
            "Long-term mean discharges by month")}"></canvas></div>` : ""}
        ${nlete}${mdenni}
        <p class="popis t-body-sm">${t(`Charakteristiky vyhodnocuje ČHMÚ za referenční období${obdobi}.`,
          `CHMI evaluates the characteristics for the reference period${obdobi}.`)}</p>
      </section>`;
  }

  // charakteristiky polské stanice z měsíčních a půlročních tabulek IMGW
  #kartaCharakteristikImgw() {
    const d = this.detail;
    const ch = d.charakteristiky;
    const a = d.aktualni;
    const v = ch.veliciny ?? {};
    const veliciny = ["H", "Q", "T"].filter((x) => v[x]);
    const obdobi = f.bezpecne((ch.obdobi ?? "").replace(/\s*[-–]\s*/, t(" až ", " to ")));
    const udaje = [];
    if (ch.prumerny_prutok !== null && ch.prumerny_prutok !== undefined) {
      udaje.push([t(`Průměrný průtok SSQ (${obdobi})`, `Mean discharge SSQ (${obdobi})`), `${f.cislo(ch.prumerny_prutok, "Q")} m³/s`]);
    }
    if (v.H?.SS !== null && v.H?.SS !== undefined) {
      udaje.push([t(`Průměrný vodní stav SSW (${obdobi})`, `Mean water level SSW (${obdobi})`), `${f.cislo(v.H.SS, "H")} cm`]);
    }
    // aktuální průtok proti dlouhodobému průměru téhož kalendářního měsíce
    const mesic = a.cas ? new Date(a.cas).getMonth() + 1 : null;
    const normalMesice = ch.mesicni?.find((m) => m.mesic === mesic)?.prumer;
    if (a.Q !== null && a.Q !== undefined && normalMesice) {
      const procent = f.cislo(Math.round((a.Q / normalMesice) * 100), null);
      udaje.push([t(`Aktuální průtok proti průměru za ${MESICE_CS[mesic - 1]}`, `Current discharge vs the ${MESICE_EN_DLOUHE[mesic - 1]} mean`),
        t(`${procent}\u00a0%`, `${procent}%`)]);
    }
    const hlavicky = veliciny.map((x) => `<th>${f.bezpecne(f.nazevVeliciny(x))} [${JEDNOTKY[x]}]<br>
      <small class="cisla">${v[x].od} ${t("až", "to")} ${v[x].do}</small></th>`).join("");
    const radky = CHARAKTERISTIKY_IMGW.map(([klic, cs, en]) => `<tr><td>${t(cs, en)}</td>${veliciny.map((x) => {
      const hodnota = v[x][klic];
      if (klic !== "NN" && klic !== "WW") return `<td>${f.cislo(hodnota, x)}</td>`;
      const kdy = hodnota?.hodnota !== null && hodnota?.hodnota !== undefined ? f.datumVyskytu(hodnota) : "";
      return `<td>${f.cislo(hodnota?.hodnota, x)}${kdy ? `<br><small>${f.bezpecne(kdy)}</small>` : ""}</td>`;
    }).join("")}</tr>`).join("");

    const mesicni = { Q: ch.mesicni ?? [], H: ch.mesicni_h ?? [] };
    const moznosti = ["Q", "H"].filter((x) => mesicni[x].length);
    if (!moznosti.includes(this.mesicniVelicina)) this.mesicniVelicina = moznosti[0] ?? "Q";
    const prepinac = moznosti.length > 1 ? `<div class="skupina mala" role="group" aria-label="${t("Veličina", "Quantity")}">
      ${moznosti.map((x) => `<button type="button" data-mesicni="${x}" aria-pressed="${x === this.mesicniVelicina}">
        ${f.bezpecne(f.nazevVeliciny(x))}</button>`).join("")}</div>` : "";
    return `
      <section class="karta karta-charakteristik" aria-label="${t("Charakteristiky", "Characteristics")}">
        <div class="karta-hlava">${ikona("charakteristiky")}<h3>${t("Dlouhodobé charakteristiky", "Long-term characteristics")}</h3></div>
        ${udaje.length ? `<div class="dvojice">${udaje.map(([popis, hodnota]) =>
          `<div class="udaj"><span>${popis}</span><strong>${hodnota}</strong></div>`).join("")}</div>` : ""}
        ${veliciny.length ? `<div class="tabulka-obal"><table class="tabulka tabulka-charakteristik">
          <thead><tr><th></th>${hlavicky}</tr></thead><tbody>${radky}</tbody></table></div>` : ""}
        ${moznosti.length ? `<h4 class="t-title-sm" style="margin:4px 0 0">${t("Dlouhodobé měsíční průměry", "Long-term monthly means")} (${obdobi})</h4>
          ${prepinac}
          <div class="maly-graf"><canvas data-graf="mesicni" role="img"></canvas></div>` : ""}
        <p class="popis t-body-sm">${t(`Charakteristiky jsou spočítány z měsíčních a půlročních charakteristik IMGW. Hodnoty NN a WW představují extrémy
          celé řady, SN, SS a SW průměry za normálové období ${obdobi} (alespoň ${ch.min_let} let). Extrémy mohou být okamžité hodnoty,
          proto bývají vyšší než denní průměry v grafu. Značení odpovídá polské hydrologické praxi, například SSQ je průměrný průtok
          a ${pojem("snq", "SNQ")} průměr ročních minimálních průtoků.`,
          `The characteristics are computed from IMGW monthly and half-year characteristics. NN and WW are the extremes of the whole
          record, while SN, SS and SW are means over the ${obdobi} normal period (at least ${ch.min_let} years). Extremes may be
          instantaneous values, so they are often higher than the daily means in the chart. Symbols follow Polish hydrological
          practice, for example SSQ is the mean discharge and ${pojem("snq", "SNQ")} the mean annual minimum discharge.`)}</p>
      </section>`;
  }

  #grafMesicnichImgw() {
    const ch = this.detail.charakteristiky;
    const canvas = this.prvek.querySelector('.karta-charakteristik canvas[data-graf="mesicni"]');
    if (!canvas) return;
    this.#znicGraf(this.grafMesicni);
    const velicina = this.mesicniVelicina;
    const mesic = this.detail.aktualni.cas ? new Date(this.detail.aktualni.cas).getMonth() + 1 : null;
    canvas.setAttribute("aria-label", velicina === "H"
      ? t("Dlouhodobé průměrné vodní stavy v měsících", "Long-term mean water levels by month")
      : t("Dlouhodobé průměrné průtoky v měsících", "Long-term mean discharges by month"));
    this.grafMesicni = grafMesicnich(canvas, velicina === "H" ? ch.mesicni_h : ch.mesicni, mesic, { velicina, zdroj: "imgw" });
    this.grafy.push(this.grafMesicni);
    for (const b of this.prvek.querySelectorAll(".karta-charakteristik [data-mesicni]")) {
      b.setAttribute("aria-pressed", String(b.dataset.mesicni === velicina));
    }
  }

  // ledové jevy polské stanice (načítají se až po rozbalení karty)
  #kartaLedu() {
    return `
      <section class="karta karta-ledu" aria-label="${t("Ledové jevy", "Ice phenomena")}">
        <details data-karta="led">
          <summary>${ikona("led")}<h3>${t("Ledové jevy", "Ice phenomena")}</h3>${SIPKA}</summary>
          <div class="obsah"><div class="nacitani-blok"><div class="nacitani"></div></div></div>
        </details>
      </section>`;
  }

  async #nactiLed(details) {
    const obsah = details.querySelector(".obsah");
    const id = this.id;
    this.prerusitLed?.abort();
    this.prerusitLed = new AbortController();
    const signal = this.prerusitLed.signal;
    try {
      const data = await api.ledoveJevy(id, this.rokLedu, signal);
      if (signal.aborted || id !== this.id || !details.isConnected) return;
      this.led = data;
      this.rokLedu = data.rok;
      this.#vykresliLed(details);
    } catch (chyba) {
      if (chyba.name === "AbortError") return;
      this.#znicGraf(this.grafLedu);
      this.grafLedu = null;
      this.#ukazChybu("led", obsah, t("Ledové jevy se nepodařilo načíst.", "The ice phenomena could not be loaded."), chyba,
        () => this.#nactiLed(details));
    }
  }

  #vyberZimu(details, rok) {
    if (!rok || rok === this.rokLedu) return;
    this.rokLedu = rok;
    this.#nactiLed(details);
  }

  #vykresliLed(details) {
    const obsah = details.querySelector(".obsah");
    const data = this.led;
    const d = this.detail;
    const dni = (n) => f.pocet(n, ["den", "dny", "dní"], ["day", "days"]);
    // graf končí posledním rokem ověřené denní řady, i když poslední zimy byly bez ledu
    const konce = d.rady.filter((r) => r.overeno && r.do).map((r) => hydrologickyRok(r.do.slice(0, 10)));
    const zimy = doplnZimy(data.zimy, null, konce.length ? Math.max(...konce) : null);
    const zima = zimy.find((z) => z.rok === data.rok) ?? { rok: data.rok, dni_ledu: 0, dni_zarustani: 0 };
    const sLedem = data.zimy.filter((z) => z.dni_ledu > 0);
    const dniLedu = data.zimy.reduce((soucet, z) => soucet + z.dni_ledu, 0);
    const volby = data.zimy.filter((z) => z.dni_ledu > 0 || z.dni_zarustani > 0).reverse();
    const rozsah = zimy.length ? [zimy[0].rok, zimy[zimy.length - 1].rok] : null;
    obsah.innerHTML = `
      ${rozsah && sLedem.length ? `<p class="popis">${t(`IMGW zaznamenal ledové jevy v ${f.pocet(sLedem.length, ["zimě", "zimách", "zimách"], ["winter", "winters"])}
        z období ${nazevZimy(rozsah[0])} až ${nazevZimy(rozsah[1])}, celkem ${dni(dniLedu)}. Rok pod sloupci je hydrologický, zima 2009/10
        patří do roku 2010. Kliknutím na sloupec zobrazíte kalendář dané zimy.`,
        `IMGW recorded ice in ${f.pocet(sLedem.length, ["zimě", "zimách", "zimách"], ["winter", "winters"])} between ${nazevZimy(rozsah[0])}
        and ${nazevZimy(rozsah[1])}, ${dni(dniLedu)} in total. Years below the bars are hydrological years, winter 2009/10 belongs to 2010.
        Click a bar to show the calendar of that winter.`)}</p>
        <div class="maly-graf"><canvas data-graf="zimy" role="img" aria-label="${t("Počet dní s ledovými jevy v jednotlivých zimách",
          "Number of days with ice phenomena per winter")}"></canvas></div>
        <div class="graf-legenda t-body-sm">${legendaLedu()}</div>` : ""}
      ${volby.length ? `<label class="vyber-zimy">${t("Zima", "Winter")}
        <select data-pole="zima">${volby.map((z) => `<option value="${z.rok}"${z.rok === data.rok ? " selected" : ""}>${nazevZimy(z.rok)}
          (${dni(z.dni_ledu)})</option>`).join("")}</select></label>` : ""}
      <p class="veta">${vetaZimy(zima)}</p>
      ${zima.dni_ledu ? `${kalendarZimy(data.dny, data.rok)}<p class="kal-vybrany t-body-sm" aria-live="polite"></p>
      <p class="popis t-body-sm">${t(`Jednotlivá pole kalendáře představují dny a barva označuje skupinu ledového jevu. Podrobnosti dne se zobrazí
        po najetí myší nebo klepnutí. U prázdných dnů ani u zim bez záznamu IMGW žádný ledový jev neuvádí.`,
        `Each calendar cell represents one day, coloured by ice phenomenon group. Hover over or tap a day to view
        details. IMGW reports no ice phenomenon for empty days or for winters without a record.`)}</p>` : ""}`;
    this.#znicGraf(this.grafLedu);
    const canvas = obsah.querySelector('canvas[data-graf="zimy"]');
    if (canvas) {
      this.grafLedu = grafZim(canvas, zimy, { priVyberu: (rok) => this.#vyberZimu(details, rok) });
      this.grafy.push(this.grafLedu);
    }
    obsah.querySelector('[data-pole="zima"]')?.addEventListener("change", (u) => this.#vyberZimu(details, Number(u.target.value)));
    const vybrany = obsah.querySelector(".kal-vybrany");
    obsah.querySelector(".kalendar-ledu")?.addEventListener("click", (u) => {
      const den = u.target.closest(".kal-den[title]");
      if (den && vybrany) vybrany.textContent = den.title;
    });
  }

  #kartaKrivky() {
    const k = this.detail.merna_krivka;
    return `
      <section class="karta" aria-label="${t("Měrná křivka", "Rating curve")}">
        <details data-karta="krivka">
          <summary>${ikona("krivka")}<h3>${t("Měrná křivka", "Rating curve")}</h3>${SIPKA}</summary>
          <div class="obsah">
            <p class="popis">${t(`Měrná křivka definuje vztah mezi vodním stavem a průtokem, podle něhož ČHMÚ provádí přepočet měřených hladin na průtok.
              Křivka č. ${f.bezpecne(k.cislo)}${k.platnost_od ? `, platná od ${f.datum(k.platnost_od)}` : ""},
              rozsah vodního stavu ${f.cislo(k.h_od, "H")} až ${f.cislo(k.h_do, "H")} cm.`,
              `The rating curve defines the stage-discharge relationship used by CHMI to convert measured water levels to discharge.
              Curve No. ${f.bezpecne(k.cislo)}${k.platnost_od ? `, valid from ${f.datum(k.platnost_od)}` : ""},
              water level range ${f.cislo(k.h_od, "H")} to ${f.cislo(k.h_do, "H")} cm.`)}</p>
            <div class="maly-graf" style="height:260px"><canvas role="img" aria-label="${t("Měrná křivka", "Rating curve")}"></canvas></div>
          </div>
        </details>
      </section>`;
  }

  #kartaPresnosti() {
    return `
      <section class="karta" aria-label="${t("Vyhodnocení přesnosti předpovědí", "Forecast accuracy evaluation")}">
        <details data-karta="presnost">
          <summary>${ikona("presnost")}<h3>${t("Vyhodnocení přesnosti předpovědí", "Forecast accuracy evaluation")}</h3>${SIPKA}</summary>
          <div class="obsah"><div class="nacitani-blok"><div class="nacitani"></div></div></div>
        </details>
      </section>`;
  }

  #napojKarty() {
    const ch = this.detail.charakteristiky;
    if (ch?.zdroj === "imgw") {
      this.#grafMesicnichImgw();
      this.prvek.querySelector(".karta-charakteristik")?.addEventListener("click", (u) => {
        const tlacitko = u.target.closest("button[data-mesicni]");
        if (!tlacitko || tlacitko.dataset.mesicni === this.mesicniVelicina) return;
        this.mesicniVelicina = tlacitko.dataset.mesicni;
        this.#grafMesicnichImgw();
      });
    } else {
      const canvas = this.prvek.querySelector(".karta-charakteristik canvas");
      if (canvas && ch?.mesicni?.length) {
        const mesic = this.detail.aktualni.cas ? new Date(this.detail.aktualni.cas).getMonth() + 1 : null;
        this.grafy.push(grafMesicnich(canvas, ch.mesicni, mesic));
      }
    }
    for (const details of this.prvek.querySelectorAll("details[data-karta]")) {
      details.addEventListener("toggle", () => {
        if (!details.open || details.dataset.nacteno) return;
        details.dataset.nacteno = "1";
        if (details.dataset.karta === "krivka") this.#nactiKrivku(details);
        if (details.dataset.karta === "presnost") this.#nactiPresnost(details);
        if (details.dataset.karta === "led") this.#nactiLed(details);
      });
    }
  }

  async #nactiKrivku(details) {
    const id = this.id;
    try {
      const krivka = await api.krivka(id, this.prerusit?.signal);
      if (id !== this.id || !details.isConnected) return;
      details.querySelector(".chyba-nacteni")?.remove();
      if (krivka.body.length) {
        this.grafy.push(grafKrivky(details.querySelector("canvas"), krivka, this.detail.aktualni, this.detail.limity?.H));
      }
    } catch (chyba) {
      if (chyba.name === "AbortError") return;
      this.#ukazChybu("krivka", details.querySelector(".maly-graf"), t("Měrnou křivku se nepodařilo načíst.", "The rating curve could not be loaded."),
        chyba, () => this.#nactiKrivku(details));
    }
  }

  async #nactiPresnost(details) {
    const obsah = details.querySelector(".obsah");
    const id = this.id;
    const velicina = this.detail.predpovedi.H ? "H" : "Q";
    try {
      const p = await api.presnost(id, velicina, this.prerusit?.signal);
      if (id !== this.id || !details.isConnected) return;
      if (!p.predstih.length) {
        obsah.innerHTML = `<p class="popis">${t("Pro vyhodnocení přesnosti zatím chybí odpovídající naměřené hodnoty ke staženým předpovědím.",
          "Corresponding observed values are not yet available to evaluate the stored forecasts.")}</p>`;
        return;
      }
      const jednotka = f.bezpecne(f.jednotka(p.jednotka));
      const podle = Object.fromEntries(p.predstih.map((r) => [r.hodin, r]));
      const hodiny = [24, 48].filter((h) => podle[h]?.abs_chyba !== null && podle[h]?.abs_chyba !== undefined);
      const hodnotaHtml = (hodnota) => `<strong class="cisla">${f.cislo(hodnota, velicina)} ${jednotka}</strong>`;
      const co = velicina === "H" ? { kdo: "vodní stav", koho: "vodního stavu", en: "water level" }
                                  : { kdo: "průtok", koho: "průtoku", en: "discharge" };
      let vysledek = "";
      if (hodiny.length) {
        vysledek = t(` ${pojem("mae", "Průměrná absolutní chyba (MAE)")} předpovědi ${co.koho} činí
          ${hodiny.map((h) => `${hodnotaHtml(podle[h].abs_chyba)} při předstihu ${h} h`).join(" a ")}.`,
          ` The ${pojem("mae", "mean absolute error (MAE)")} of the ${co.en} forecast is
          ${hodiny.map((h) => `${hodnotaHtml(podle[h].abs_chyba)} at a ${h}-hour lead time`).join(" and ")}.`);
        if (hodiny.every((h) => podle[h].setrvalost !== null)) {
          const jinaPodmnozina = hodiny.some((h) => (podle[h].dvojic_setrvalost ?? podle[h].dvojic) < podle[h].dvojic)
            && hodiny.every((h) => podle[h].abs_chyba_setrvalost !== null && podle[h].abs_chyba_setrvalost !== undefined);
          const srovnani = jinaPodmnozina
            ? t(` (na stejné podmnožině běhů činí MAE předpovědi ${hodiny.map((h) => hodnotaHtml(podle[h].abs_chyba_setrvalost)).join(" a ")})`,
              ` (on the same subset of runs, the forecast MAE is ${hodiny.map((h) => hodnotaHtml(podle[h].abs_chyba_setrvalost)).join(" and ")})`)
            : "";
          vysledek += t(` Pro referenční ${pojem("setrvalost", "model setrvalosti")} (předpoklad zachování poslední naměřené hodnoty)
            činí MAE ${hodiny.map((h) => hodnotaHtml(podle[h].setrvalost)).join(" a ")}${srovnani}.`,
            ` For the ${pojem("setrvalost", "persistence baseline")} (assuming the last observed value remains unchanged), the MAE is
            ${hodiny.map((h) => hodnotaHtml(podle[h].setrvalost)).join(" and ")}${srovnani}.`);
        }
      }
      const kdo = ustav(this.detail);
      const predpovedi = f.pocet(p.behu, ["předpovědi", "předpovědí", "předpovědí"], [`${kdo} forecast`, `${kdo} forecasts`]);
      const od = f.datum(p.od), doDne = f.datum(p.do);
      obsah.innerHTML = `
        <p class="popis">${t(`Verifikace ${predpovedi} ${kdo} v databázi (${od} až ${doDne}) oproti následně naměřeným hodnotám.`,
          `Verification of ${predpovedi} in the database (${od} to ${doDne}) against subsequently observed values.`)}${vysledek}</p>
        <div class="maly-graf" style="height:240px"><canvas role="img"
          aria-label="${t("Průměrná absolutní chyba předpovědí v závislosti na předstihu",
                          "Mean absolute forecast error as a function of lead time")}"></canvas></div>
        <div class="graf-legenda t-body-sm">
          <span><b style="color:var(--md-sys-color-tertiary)">━</b> ${t(`předpověď ${kdo}`, `${kdo} forecast`)}</span>
          <span><b style="color:var(--md-sys-color-outline)">╍</b> ${t("model setrvalosti (poslední měření)",
            "persistence baseline (last observation)")}</span>
        </div>
        <p class="popis t-body-sm">${t(`Nižší hodnota průměrné absolutní chyby (MAE) znamená vyšší přesnost. Předpověď přináší přínos
          v oblastech, kde plná křivka leží pod čárkovanou křivkou modelu setrvalosti. Výsledky jsou vztaženy pouze k období dostupnému
          v databázi, v obdobích bez výrazných změn hladin dosahuje nízké chyby i model setrvalosti.`,
          `Lower mean absolute error (MAE) indicates higher accuracy. The forecast adds skill where the solid curve lies below the dashed
          persistence baseline. Results reflect only the period stored in the database, and during periods of minimal variability the persistence
          model also achieves low error.`)}</p>`;
      this.grafy.push(grafPresnosti(obsah.querySelector("canvas"), p, kdo));
    } catch (chyba) {
      if (chyba.name === "AbortError") return;
      this.#ukazChybu("presnost", obsah, t("Přesnost předpovědí se nepodařilo načíst.", "The forecast accuracy could not be loaded."), chyba,
        () => this.#nactiPresnost(details));
    }
  }

  // Údaje o stanici

  #seznamRad() {
    const d = this.detail;
    const rady = d.rady.map((r) => {
      const nazev = f.nazevUkazatele(r.ukazatel, r.nazev);
      return `<tr><td title="${f.bezpecne(nazev)}">${f.bezpecne(r.ukazatel)}
        <span class="t-body-sm" style="color:var(--md-sys-color-on-surface-variant)">${f.bezpecne(nazev)}</span></td>
        <td>${f.datum(r.od)} ${t("až", "to")} ${f.datum(r.do)}</td><td>${r.overeno ? t("ověřená", "verified") : t("provozní", "operational")}</td></tr>`;
    }).join("");
    return `<details><summary class="t-label-lg">${SIPKA}${t("Řady v databázi", "Series in the database")} (${d.rady.length})</summary>
          <table class="tabulka"><thead><tr><th>${t("Ukazatel", "Indicator")}</th><th>${t("Období", "Period")}</th>
            <th>Data</th></tr></thead><tbody>${rady}</tbody></table>
        </details>`;
  }

  // údaje o polské stanici: výstražný a poplachový stav IMGW, sucho pod SNQ, říční km a nula vodočtu
  #kartaInformaciImgw() {
    const d = this.detail;
    const lim = d.limity ?? {};
    const i = d.imgw ?? {};
    const obdobiText = (lim.Q?.obdobi ?? d.charakteristiky?.obdobi ?? "").replace(/\s*[-–]\s*/, t(" až ", " to "));
    const obdobi = f.bezpecne(obdobiText);
    const radkyLimitu = [
      ["pl_vystrazny", stav("pl_vystrazny").nazev, lim.H?.vystrazny, null],
      ["pl_poplachovy", stav("pl_poplachovy").nazev, lim.H?.poplachovy, null],
      ["sucho", t(`Sucho (pod SNQ ${obdobiText})`, `Drought (below SNQ ${obdobiText})`), null, lim.Q?.sucho],
    ].filter(([, , h, q]) => (h !== null && h !== undefined) || (q !== null && q !== undefined))
      .map(([kod, nazev, h, q]) => `<tr><td><span class="stav-tecka ${kod}" style="${stylBarvy(kod)}"></span> ${f.bezpecne(nazev)}</td>
        <td>${f.cislo(h, "H")}</td><td>${f.cislo(q, "Q")}</td></tr>`).join("");
    const metry = new Intl.NumberFormat(locale(), { maximumFractionDigits: 3 });
    const povodi = d.povodi ? `${f.bezpecne(d.povodi)} ${f.bezpecne(f.nazevPovodi(d.povodi, d.povodi_nazev))}${i.povodi_pl
      ? `<br><small lang="pl">${f.bezpecne(i.povodi_pl)}</small>` : ""}` : "–";
    const udaje = [
      [t("Kód stanice IMGW", "IMGW station code"), f.bezpecne(d.dbc)],
      [t("Dílčí povodí", "Sub-basin"), povodi],
      [pojem("ricni_km", t("Říční kilometr", "River kilometre")), i.km !== null && i.km !== undefined ? `${metry.format(i.km)} km` : "–"],
      [pojem("nula_vodoctu", t("Nula vodočtu", "Gauge zero")), i.nula_vodocetu !== null && i.nula_vodocetu !== undefined
        ? `${metry.format(i.nula_vodocetu)} ${t("m n. m.", "m a.s.l.")}` : "–"],
      [t("Souřadnice", "Coordinates"), d.lat !== null && d.lon !== null ? `${d.lat.toFixed(5)}, ${d.lon.toFixed(5)}` : "–"],
      [t("Aktualizace údajů IMGW", "IMGW metadata updated"), i.stazeno ? f.denACas(i.stazeno) : "–"],
    ];
    return `
      <section class="karta" aria-label="${t("Údaje o stanici", "Station details")}">
        <div class="karta-hlava">${ikona("info")}<h3>${t("Údaje o stanici", "Station details")}</h3></div>
        ${radkyLimitu ? `<table class="tabulka"><thead><tr><th>Limit</th><th>${pojem("vodni_stav", t("Vodní stav", "Water level"))} [cm]</th>
          <th>${pojem("prutok", t("Průtok", "Discharge"))} [m³/s]</th></tr></thead>
          <tbody>${radkyLimitu}</tbody></table>` : ""}
        <p class="popis t-body-sm">${lim.H ? t(`${pojem("stavy_pl", "Výstražný a poplachový stav")} (stan ostrzegawczy a stan alarmowy) určuje IMGW pro vodní stav.`,
          `IMGW sets the ${pojem("stavy_pl", "warning and alarm levels")} (stan ostrzegawczy and stan alarmowy) for the water level.`)
          : t("IMGW pro tuto stanici nestanovuje výstražný ani poplachový stav.", "IMGW does not define warning or alarm levels for this station.")}
          ${lim.Q?.sucho !== null && lim.Q?.sucho !== undefined ? t(` Za sucho platforma považuje průtok pod ${pojem("snq", "SNQ")}, tedy pod průměrem ročních
          minimálních průtoků za období ${obdobi} spočítaným z charakteristik IMGW (${f.pocet(lim.Q.let ?? 0, ["rok", "roky", "let"], ["year", "years"])}).`,
          ` The platform treats discharge below ${pojem("snq", "SNQ")} as drought, which is the mean annual minimum discharge for ${obdobi} computed
          from IMGW characteristics (${f.pocet(lim.Q.let ?? 0, ["rok", "roky", "let"], ["year", "years"])}).`) : ""}</p>
        <div class="dvojice">${udaje.map(([p, h]) => `<div class="udaj"><span>${p}</span><strong>${h}</strong></div>`).join("")}</div>
        ${this.#seznamRad()}
      </section>`;
  }

  #zdrojDat() {
    const d = this.detail;
    if (jeImgw(d)) {
      const atribuce = (d.imgw?.atribuce ?? []).map((veta) => f.bezpecne(veta)).join(" ");
      return `<p class="zdroj">${t(`Zdroj dat: Instytut Meteorologii i Gospodarki Wodnej (IMGW-PIB),
        <a href="https://danepubliczne.imgw.pl/">danepubliczne.imgw.pl</a>. ${pojem("provozni_data", "Provozní data")} (telemetrie) neprošla kontrolou, ověřené
        denní řady IMGW zveřejňuje v archivu se zpožděním.`,
        `Data source: Institute of Meteorology and Water Management (IMGW-PIB),
        <a href="https://danepubliczne.imgw.pl/">danepubliczne.imgw.pl</a>. ${pojem("provozni_data", "Operational data")} (telemetry) are unverified, IMGW publishes
        verified daily series in its archive with a delay.`)} <span lang="pl">${atribuce}</span></p>`;
    }
    return `<p class="zdroj">${t(`Zdroj dat: Český hydrometeorologický ústav (ČHMÚ), otevřená data, licence CC BY 4.0.
        ${pojem("provozni_data", "Provozní data")} neprošla závěrečnou kontrolou. Ověřená data jsou zveřejňována se zpožděním v sekci historical.`,
        `Data source: Czech Hydrometeorological Institute (CHMI), open data, licence CC BY 4.0. ${pojem("provozni_data", "Operational data")}
        are unverified. Quality-controlled data are published with a delay in the historical section.`)}</p>`;
  }

  #kartaInformaci() {
    const d = this.detail;
    if (jeImgw(d)) return this.#kartaInformaciImgw();
    const lim = d.limity ?? {};
    const radkyLimitu = LIMITY.filter(([kod]) => lim.H?.[kod] != null || lim.Q?.[kod] != null).map(([kod, barvou]) => `
      <tr><td><span class="stav-tecka" style="${stylBarvy(barvou)}"></span> ${f.bezpecne(nazevLimitu(kod))}</td>
        <td>${f.cislo(lim.H?.[kod], "H")}</td><td>${f.cislo(lim.Q?.[kod], "Q")}</td></tr>`).join("");
    const udaje = [
      [t("Číslo stanice ČHMÚ", "CHMI station number"), f.bezpecne(d.dbc)],
      [t("Identifikátor WIGOS", "WIGOS identifier"), f.bezpecne(d.id)],
      [t("Povodí II. řádu", "2nd-order basin"), `${f.bezpecne(d.povodi ?? "–")} ${f.bezpecne(d.povodi ? f.nazevPovodi(d.povodi, d.povodi_nazev) : "")}`],
      [t("Povodí IV. řádu", "4th-order basin"), f.bezpecne(d.hlgp4 ?? "–")],
      [pojem("plocha_povodi", t("Plocha povodí", "Basin area")), d.plocha_povodi_km2 ? `${f.cislo(d.plocha_povodi_km2)} km²` : "–"],
      [t("Souřadnice", "Coordinates"), d.lat !== null && d.lon !== null ? `${d.lat.toFixed(5)}, ${d.lon.toFixed(5)}` : "–"],
      [t("Aktualizace katalogu ČHMÚ", "CHMI catalogue updated"), f.denACas(d.katalog)],
    ];
    const podle = d.spa_podle === "Q" ? t("průtoku", "discharge") : t("vodního stavu", "water level");
    return `
      <section class="karta" aria-label="${t("Údaje o stanici", "Station details")}">
        <div class="karta-hlava">${ikona("info")}<h3>${t("Údaje o stanici", "Station details")}</h3></div>
        ${radkyLimitu ? `<table class="tabulka"><thead><tr><th>Limit</th><th>${pojem("vodni_stav", t("Vodní stav", "Water level"))} [cm]</th>
          <th>${pojem("prutok", t("Průtok", "Discharge"))} [m³/s]</th></tr></thead>
          <tbody>${radkyLimitu}</tbody></table>
          <p class="popis t-body-sm">${t(`${pojem("spa", "Stupně povodňové aktivity")} se vyhlašují podle ${podle}.
            Úroveň Q50 odpovídá padesátileté vodě. Při jejím dosažení je 3. SPA klasifikován jako extrémní povodeň.`,
            `${pojem("spa", "Flood levels")} are declared based on ${podle}. The Q50 threshold corresponds to the 50-year
            flood. Once reached, flood level 3 is classified as an extreme flood.`)}</p>`
          : `<p class="popis">${t("V katalogu ČHMÚ nejsou pro tuto stanici uvedeny žádné prahové limity.", "No threshold limits are listed for this station in the CHMI catalogue.")}</p>`}
        <div class="dvojice">${udaje.map(([p, h]) => `<div class="udaj"><span>${p}</span><strong>${h}</strong></div>`).join("")}</div>
        ${this.#seznamRad()}
      </section>`;
  }
}

// starší předpovědi mají smysl jen pro období do jednoho měsíce
export function jeKratkeObdobi(n) {
  if (n.obdobi === "vlastni") {
    if (!n.od || !n.do) return false;
    const dny = (new Date(`${n.do}T00:00:00Z`) - new Date(`${n.od}T00:00:00Z`)) / 864e5 + 1;
    return dny >= 1 && dny <= 31;
  }
  return (OBDOBI[n.obdobi]?.dni ?? Infinity) <= 31;
}

// lineární výpočet počtu dní překročení mezi M-denními průtoky (s rostoucím M průtok klesá)
export function dnyPrekroceni(q, mDenni) {
  const body = [...mDenni].filter((r) => r.q !== null).sort((a, b) => a.m - b.m);
  if (!body.length) return null;
  const dni = (n) => `${f.pocet(n, ["den", "dny", "dní"], ["day", "days"])} ${t("v roce", "a year")}`;
  if (q > body[0].q) return `${t("méně než", "less than")} ${dni(body[0].m)}`;
  if (q < body[body.length - 1].q) return `${t("více než", "more than")} ${dni(body[body.length - 1].m)}`;
  if (body.length === 1) return `${t("přibližně", "approx.")} ${dni(Math.round(body[0].m))}`;
  for (let i = 1; i < body.length; i++) {
    const [a, b] = [body[i - 1], body[i]];
    if (q <= a.q && q >= b.q) {
      const m = a.q === b.q ? a.m : a.m + ((a.q - q) / (a.q - b.q)) * (b.m - a.m);
      return `${t("přibližně", "approx.")} ${dni(Math.round(m))}`;
    }
  }
  return null;
}

function jePlatneDatum(text) {
  if (!text || !/^\d{4}-\d{2}-\d{2}$/.test(text)) return false;
  const [r, m, d] = text.split("-").map(Number);
  if (r < 1800 || r > 2200) return false;
  const dt = new Date(Date.UTC(r, m - 1, d));
  return dt.getUTCFullYear() === r && dt.getUTCMonth() === m - 1 && dt.getUTCDate() === d;
}

// expirovaná předpověď IMGW: podle stáří rozlišujeme víkendovou pauzu od stanic bez pravidelné předpovědi
function starsiPredpovedImgw(pocatek, posledniMereni) {
  const den = f.datum(pocatek);
  const nedavna = new Date(posledniMereni) - new Date(pocatek) < 7 * 864e5;
  return nedavna
    ? t(`Platnost poslední předpovědi IMGW z ${den} již skončila. Nové předpovědi vycházejí v denním hydrologickém komunikátu, o víkendech a svátcích však jen pro omezený počet stanic.`,
      `The latest IMGW forecast from ${den} has expired. New forecasts are issued in the daily hydrological bulletin, with reduced station coverage at weekends and on holidays.`)
    : t(`IMGW pro tuto stanici aktuálně předpověď nevydává, poslední pochází z ${den}. Denní hydrologický komunikát zahrnuje předpovědi vodních stavů pouze pro vybrané stanice.`,
      `IMGW does not currently issue a forecast for this station, the latest one is from ${den}. The daily hydrological bulletin covers selected stations only.`);
}

function kostra() {
  return `
    <div class="kostra" style="height:56px"></div>
    <div class="kostra" style="height:180px;border-radius:var(--md-sys-shape-corner-xl)"></div>
    <div class="kostra" style="height:420px;border-radius:var(--md-sys-shape-corner-xl)"></div>`;
}

// uloží data ze serveru jako soubor mezi stažené
function ulozSoubor(obsah, jmeno) {
  const odkaz = document.createElement("a");
  odkaz.href = URL.createObjectURL(obsah);
  odkaz.download = jmeno;
  odkaz.click();
  setTimeout(() => URL.revokeObjectURL(odkaz.href), 60_000);
}

function chybaHtml(chyba, zpet) {
  const text = chyba.kod === 404 ? t("Požadovaná stanice nebyla v databázi nalezena.", "The requested station was not found in the database.") : "";
  return `
    <div class="detail-hlava"><button class="icon-btn icon-btn-standard icon-btn-sm ripple focus-ring-outer" type="button"
      data-akce="zpet" title="${zpet}">${ikona("zpet", zpet)}</button><div class="nazev">
      <h2>${t("Stanici nelze zobrazit", "Station cannot be displayed")}</h2></div></div>
    ${chybaNacteni(text, chyba)}`;
}

// malé první písmeno doprostřed věty (zkratky jako SPA zůstávají velké)
export function prvniMalym(text) {
  return text.charAt(0).toLowerCase() + text.slice(1);
}

function htmlNaPrvek(html) {
  const sablona = document.createElement("template");
  sablona.innerHTML = html.trim();
  return sablona.content.firstElementChild;
}

