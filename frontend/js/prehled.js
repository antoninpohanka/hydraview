// Záložka Přehled má tři oddíly: aktuální situaci (stav povodí, výstrahy IMGW, stoupající hladiny, stanice bez dat),
// Odru v závěrových profilech Bohumín a Gozdowice a předpovědi ČHMÚ a IMGW s jejich přesností.
// Všechno jde omezit jen na Česko nebo jen na Polsko.

import { cerstvost } from "./cerstvost.js";
import { api } from "./api.js";
import * as f from "./format.js";
import { GrafRady } from "./graf.js";
import { ikona } from "./ikony.js";
import { t } from "./jazyk.js";
import { hlavaStranky, oddil, ramecekStanice, skocNaOddil, sloupec, spojene, tlacitkoHlavicky, vedleSebe } from "./oddily.js";
import { chybaNacteni, prepinacUzemi } from "./ovladani.js";
import { pojem, pojemVeliciny } from "./pojmy.js";
import { predpovediChmuHtml, predpovediImgwHtml, presnostHtml, tabulkaImgw, vystrahyHtml } from "./predpovedi.js";
import { PORADI, POVODNOVE, TENDENCE, kodStavu, stav, stylBarvy, znacka } from "./stavy.js";

// Bohumín uzavírá českou část, Gozdowice jsou poslední profil IMGW na Odře s měřeným průtokem pod Vartou
export const ZAVERY = [
  {
    dbc: "294000", zdroj: "chmu", kde: ["v Bohumíně", "at Bohumín"],
    popis: ["Bohumín je závěrový profil české části povodí.", "Bohumín is the outlet of the Czech part of the basin."],
  },
  {
    dbc: "152140020", zdroj: "imgw", kde: ["v Gozdowicích", "at Gozdowice"],
    popis: ["Gozdowice jsou posledním profilem na Odře s měřeným průtokem pod soutokem s Vartou.",
      "Gozdowice is the furthest downstream station on the Odra with measured discharge, below the confluence with the Warta."],
  },
];
const CESKE = ["extremni", "spa3", "spa2", "spa1"];
const POLSKE = ["pl_poplachovy", "pl_vystrazny"];
const SKUPINY = [...POVODNOVE, "sucho"];
const RADKU_PREDPOVEDI = 6;
const STOUPA = ["rychle_stoupajici", "stoupajici"];
const CIPU_VE_SKUPINE = 12;
const NA_STANICICH = [["stanici", "stanicích", "stanicích"], ["station", "stations"]];
const DNI_PRESNOSTI = 365;
const PLATNOST_PRESNOSTI = 36e5;   // přesnost se mění jen s novým dnem, častěji než jednou za hodinu ji nepočítáme

const jePolska = (p) => p?.properties.zdroj === "imgw";
const chybi = (data) => !data || data instanceof Error;

export class Prehled {
  constructor(prvek, { priVyberu, priZmene, priAnalyze }) {
    this.prvek = prvek;
    this.info = null;
    this.vsechny = [];           // stanice celého povodí
    this.uzemi = "vse";          // "vse", "chmu" (Česko), nebo "imgw" (Polsko)
    this.predpovedi = null;      // null = načítá se, Error = chyba (stejně výstrahy a přesnost)
    this.vystrahy = null;
    this.presnost = null;
    this.presnostNactena = 0;
    this.zavery = new Map();     // dbc -> null (načítá se), Error (chyba), nebo načtená data
    this.grafy = new Map();      // dbc -> GrafRady
    this.prerusit = new Map();   // klíč zdroje -> AbortController běžícího dotazu
    this.rozbalene = new Set();  // delší seznamy (stavy, výstrahy, předpovědi), které chce uživatel vidět celé
    prvek.addEventListener("click", (u) => {
      if (skocNaOddil(prvek, u)) return;
      const uzemi = u.target.closest("button[data-uzemi]");
      if (uzemi) {
        this.zobraz(this.info, this.vsechny, { uzemi: uzemi.dataset.uzemi });
        this.prvek.querySelector(`button[data-uzemi="${this.uzemi}"]`)?.focus();
        priZmene(this.uzemi);
        return;
      }
      const rozbal = u.target.closest("[data-rozbal]");
      if (rozbal) {
        this.#rozbal(rozbal.dataset.rozbal);
        return;
      }
      if (u.target.closest('[data-akce="znovu"]')) {
        this.#nactiData();
        return;
      }
      const analyza = u.target.closest("[data-analyza]");
      if (analyza) priAnalyze(analyza.dataset.analyza);
      const cil = u.target.closest("[data-stanice]");
      if (cil) priVyberu(cil.dataset.stanice);
    });
  }

  async zobraz(info, prvky, { znovu = false, uzemi = this.uzemi } = {}) {
    this.info = info;
    this.vsechny = prvky;
    this.uzemi = uzemi;
    this.#vykresli();
    await this.#nactiData(znovu);
  }

  // bez znovu načte jen to, co chybí nebo se minule nepodařilo
  async #nactiData(znovu = false) {
    const ulohy = [];
    if (znovu || chybi(this.predpovedi)) {
      ulohy.push(this.#nacti("predpovedi", api.predpovediUzemi, () => { this.#vyplnPredpovedi(); this.#vyplnPredpovediImgw(); }, znovu));
    }
    if (znovu || chybi(this.vystrahy)) {
      ulohy.push(this.#nacti("vystrahy", api.vystrahy, () => this.#vyplnVystrahy(), znovu));
    }
    if (znovu || chybi(this.presnost) || Date.now() - this.presnostNactena > PLATNOST_PRESNOSTI) {
      ulohy.push(this.#nacti("presnost", (signal) => api.presnostUzemi(DNI_PRESNOSTI, signal), () => this.#vyplnPresnost(), znovu));
    }
    for (const zaver of this.#zavery()) {
      if (znovu || chybi(this.zavery.get(zaver.dbc))) ulohy.push(this.#nactiZaver(zaver, znovu));
    }
    await Promise.all(ulohy);
  }

  async #nacti(co, dotaz, vypln, znovu = false) {
    if (!znovu && this.prerusit.has(co)) return;
    this.prerusit.get(co)?.abort();
    const ac = new AbortController();
    this.prerusit.set(co, ac);
    if (this[co] instanceof Error) {
      this[co] = null;
      vypln();
    }
    try {
      const data = await dotaz(ac.signal);
      if (ac.signal.aborted) return;
      this[co] = data;
      if (co === "presnost") this.presnostNactena = Date.now();
    } catch (chyba) {
      if (chyba.name === "AbortError" || ac.signal.aborted) return;
      this[co] = chyba;
    } finally {
      if (this.prerusit.get(co) === ac) this.prerusit.delete(co);
    }
    vypln();
  }

  // stanice vybraného území
  get prvky() {
    return this.uzemi === "vse" || !this.#obeZeme() ? this.vsechny
      : this.vsechny.filter((p) => jePolska(p) === (this.uzemi === "imgw"));
  }

  #obeZeme() {
    return this.vsechny.some(jePolska) && !this.vsechny.every(jePolska);
  }

  // závěrové profily vybraného území, které jsou v databázi
  #zavery() {
    return ZAVERY.map((z) => ({ ...z, prvek: this.prvky.find((p) => p.properties.dbc === z.dbc) })).filter((z) => z.prvek);
  }

  preloz() {
    if (this.info) this.#vykresli();
  }

  // země zastoupené v databázi ("chmu", "imgw"), při prázdné DB výchozí Česko
  #zeme() {
    const zeme = new Set(this.prvky.map((p) => (jePolska(p) ? "imgw" : "chmu")));
    return zeme.size ? zeme : new Set(["chmu"]);
  }

  // " v Česku", " v Polsku" nebo " (1 v Česku, 6 v Polsku)" podle toho, odkud stanice jsou
  #kdeJsou(prvky) {
    if (this.#zeme().size < 2) return "";
    const polskych = prvky.filter(jePolska).length;
    const ceskych = prvky.length - polskych;
    if (!polskych) return t(" v Česku", " in Czechia");
    if (!ceskych) return t(" v Polsku", " in Poland");
    return t(` (${ceskych} v Česku, ${polskych} v Polsku)`, ` (${ceskych} in Czechia, ${polskych} in Poland)`);
  }

  #vykresli() {
    const posun = this.prvek.closest(".stranka")?.scrollTop;
    for (const graf of this.grafy.values()) graf.znic();
    this.grafy.clear();
    const polske = this.#zeme().has("imgw");
    const ceske = this.#zeme().has("chmu");
    const uvod = ceske && polske
      ? t("Aktuální hydrologická situace na stanicích povodí Odry v Česku (ČHMÚ) a v Polsku (IMGW-PIB). Výběrem stanice zobrazíte její detail a polohu na mapě.",
        "Current hydrological situation at gauging stations in the Odra basin in Czechia (CHMI) and Poland (IMGW-PIB). Select a station to view its detail and location on the map.")
      : polske
        ? t("Aktuální hydrologická situace na stanicích polské části povodí Odry (IMGW-PIB). Výběrem stanice zobrazíte její detail a polohu na mapě.",
          "Current hydrological situation at gauging stations in the Polish part of the Odra basin (IMGW-PIB). Select a station to view its detail and location on the map.")
        : t("Aktuální hydrologická situace na stanicích české části povodí Odry. Výběrem stanice zobrazíte její detail a polohu na mapě.",
          "Current hydrological situation at gauging stations in the Czech part of the Odra basin. Select a station to view its detail and location on the map.");
    const zavery = this.#zavery();
    const karta = (trida, ikonaKarty, nadpis) => `
        <section class="karta ${trida}" aria-label="${nadpis}">
          <div class="karta-hlava">${ikona(ikonaKarty)}<h4>${nadpis}</h4></div>
          <div class="obsah"></div>
        </section>`;
    const stoupani = this.#kartaStoupani();
    const bezDat = this.#kartaBezDat();
    const presnost = karta("karta-presnosti", "presnost", t("Přesnost předpovědí vodního stavu", "Accuracy of water level forecasts"));
    const vyhledy = [
      ceske && karta("karta-predpovedi", "predpoved", t("Výhled podle předpovědí ČHMÚ", "CHMI forecast outlook")),
      polske && karta("karta-predpovedi-imgw", "predpoved", t("Výhled podle předpovědí IMGW", "IMGW forecast outlook")),
    ].filter(Boolean);
    const situace = t("Aktuální situace", "Current situation");
    const predpovedi = t("Předpovědi", "Forecasts");
    this.prvek.innerHTML = `
      ${hlavaStranky(t("Přehled povodí", "Basin overview"), uvod, [
    ["situace", "vlny", situace],
    ...(zavery.length ? [["profily", "krivka", zavery.map((z) => z.prvek.properties.nazev).join(t(" a ", " and "))]] : []),
    ["predpovedi", "predpoved", predpovedi],
  ], this.#obeZeme() ? prepinacUzemi(this.uzemi) : "")}
      ${oddil({ kod: "situace", nadpis: situace }, spojene(this.#kartaStavu(), polske
    ? vedleSebe(karta("karta-vystrahy", "varovani", t("Hydrologické výstrahy IMGW", "IMGW hydrological warnings")), sloupec(stoupani, bezDat))
    : vedleSebe(stoupani, bezDat)))}
      ${zavery.length ? oddil({
    kod: "profily", nadpis: `${t("Odra", "The Odra")} ${zavery.map((z) => t(...z.kde)).join(t(" a ", " and "))}`,
    popis: zavery.map((z) => t(...z.popis)).join(" "),
  }, `<div class="ramecky">${zavery.map((z) => ramecekStanice(z.prvek.properties, {
    kod: `profil-${z.dbc}`, uroven: 4,
    akce: tlacitkoHlavicky("analyza", t("Analýza", "Analysis"), `data-analyza="${f.bezpecne(z.prvek.id)}"`)
      + tlacitkoHlavicky("mapa", t("Na mapě", "On the map"), `data-stanice="${f.bezpecne(z.prvek.id)}"`),
  }, `<div class="karta karta-zaver" data-zaver="${z.dbc}"></div>`)).join("")}</div>`) : ""}
      ${oddil({ kod: "predpovedi", nadpis: predpovedi },
    spojene(...(vyhledy.length > 1 ? [vedleSebe(...vyhledy), presnost] : [vedleSebe(...vyhledy, presnost)])))}`;
    this.#vyplnVystrahy();
    this.#vyplnPredpovedi();
    this.#vyplnPredpovediImgw();
    this.#vyplnPresnost();
    for (const zaver of zavery) this.#vyplnZaver(zaver);
    if (posun !== undefined) this.prvek.closest(".stranka").scrollTop = posun;
  }

  // Stav povodí

  #kartaStavu() {
    const podleStavu = {};
    for (const p of this.prvky) (podleStavu[p.properties.stav] ??= []).push(p);
    const pocet = (kod) => podleStavu[kod]?.length ?? 0;
    const zeme = this.#zeme();
    const obe = zeme.size > 1;
    const naStanicich = (n) => f.pocet(n, ...NA_STANICICH);
    const ceskych = CESKE.reduce((n, kod) => n + pocet(kod), 0);
    const polskych = POLSKE.reduce((n, kod) => n + pocet(kod), 0);
    const vCesku = obe ? t(" v Česku", " in Czechia") : "";
    const vPolsku = obe ? t(" v Polsku", " in Poland") : "";
    const poplach = pocet("pl_poplachovy") > 0;
    const polskyStav = poplach ? t("výstražný nebo poplachový stav", "the warning or alarm level")
      : t("výstražný stav", "the warning level");

    let hlavni;
    let doplnek = "";
    if (ceskych && polskych) {
      hlavni = t(`Stupeň povodňové aktivity je dosažen na ${naStanicich(ceskych)} v Česku a ${polskyStav} na ${naStanicich(polskych)} v Polsku.`,
        `A flood activity level has been reached at ${naStanicich(ceskych)} in Czechia and ${polskyStav} at ${naStanicich(polskych)} in Poland.`);
    } else if (ceskych) {
      hlavni = t(`Stupeň povodňové aktivity je dosažen na ${naStanicich(ceskych)}${vCesku}.`,
        `A flood activity level has been reached at ${naStanicich(ceskych)}${vCesku}.`);
      if (zeme.has("imgw")) {
        doplnek = t("V Polsku není výstražný ani poplachový stav dosažen na žádné stanici.",
          "In Poland, no station has reached the warning or alarm level.");
      }
    } else if (polskych) {
      hlavni = t(`${poplach ? "Výstražný nebo poplachový stav" : "Výstražný stav"} je dosažen na ${naStanicich(polskych)}${vPolsku}.`,
        `${poplach ? "The warning or alarm level" : "The warning level"} has been reached at ${naStanicich(polskych)}${vPolsku}.`);
      if (zeme.has("chmu")) {
        doplnek = t("V Česku není stupeň povodňové aktivity dosažen na žádné stanici.",
          "In Czechia, no station has reached a flood activity level.");
      }
    } else if (obe) {
      hlavni = t("Na žádné stanici v povodí není dosažen stupeň povodňové aktivity ani výstražný stav.",
        "No station in the basin has reached a flood activity level or the warning level.");
    } else if (zeme.has("imgw")) {
      hlavni = t("Na žádné stanici není dosažen výstražný ani poplachový stav.",
        "No station has reached the warning or alarm level.");
    } else {
      hlavni = t("Na žádné stanici není dosažen stupeň povodňové aktivity.", "No station has reached a flood activity level.");
    }

    const vSuchu = podleStavu.sucho ?? [];
    const vetaSucho = !vSuchu.length
      ? t("Hydrologické sucho není zaznamenáno na žádné stanici.", "Hydrological drought is not recorded at any station.")
      : t(`Hydrologické sucho je zaznamenáno na ${naStanicich(vSuchu.length)}${this.#kdeJsou(vSuchu)}.`,
        `Hydrological drought is recorded at ${naStanicich(vSuchu.length)}${this.#kdeJsou(vSuchu)}.`);
    const sledovanych = t(`Sledovaných stanic: ${this.prvky.length}${this.#kdeJsou(this.prvky)}.`,
      `Stations monitored: ${this.prvky.length}${this.#kdeJsou(this.prvky)}.`);

    const skupiny = SKUPINY.filter((kod) => pocet(kod)).map((kod) => this.#skupina(kod, podleStavu[kod])).join("");
    const ostatni = PORADI.filter((kod) => !SKUPINY.includes(kod) && pocet(kod)).map((kod) => `
      <span style="${stylBarvy(kod)}"><span class="stav-tecka ${kod}"></span>${f.bezpecne(stav(kod).nazev)}:
        <span class="cisla">${pocet(kod)}</span></span>`).join("");

    return `
      <section class="karta zvyraznena prehled-hrdina" aria-label="${t("Stav povodí", "Basin status")}">
        <p class="hlavni-veta">${hlavni}</p>
        <p class="veta">${doplnek ? `${doplnek} ` : ""}${vetaSucho} ${sledovanych}</p>
        ${this.#cerstvost()}
        ${skupiny ? `<div class="skupiny-stavu">${skupiny}</div>` : ""}
        ${ostatni ? `<p class="ostatni-stavy">${ostatni}</p>` : ""}
      </section>`;
  }

  // skupina stanic v jednom stavu
  #skupina(kod, prvky) {
    return `
      <div class="skupina-stavu" data-skupina="${kod}" style="${stylBarvy(kod)}">
        <h4><span class="stav-tecka ${kod}"></span>${f.bezpecne(stav(kod).nazev)}
          <span class="cisla" style="color:var(--md-sys-color-on-surface-variant)">${prvky.length}</span></h4>
        ${this.#cipyStavu(kod, prvky)}
      </div>`;
  }

  // čipy stanic v jednom stavu, u dlouhých skupin (typicky bez aktuálních dat) jen začátek
  #cipyStavu(kod, prvky) {
    const serazene = [...prvky].sort((a, b) => Number(jePolska(a)) - Number(jePolska(b))
      || a.properties.nazev.localeCompare(b.properties.nazev, "cs"));
    const dlouha = serazene.length > CIPU_VE_SKUPINE + 2;
    const rozbalena = !dlouha || this.rozbalene.has(kod);
    const zobrazene = rozbalena ? serazene : serazene.slice(0, CIPU_VE_SKUPINE);
    const prepinac = dlouha ? `<button type="button" class="btn btn-text btn-sm ripple focus-ring-outer" data-rozbal="${kod}"
        aria-expanded="${rozbalena}">${rozbalena ? t("Zobrazit méně", "Show fewer")
      : t(`Zobrazit všech ${serazene.length}`, `Show all ${serazene.length}`)}</button>` : "";
    return `<div class="cipy-stanic">${zobrazene.map((p) => this.#cip(p, kod)).join("")}${prepinac}</div>`;
  }

  #rozbal(kod) {
    if (this.rozbalene.has(kod)) this.rozbalene.delete(kod); else this.rozbalene.add(kod);
    if (kod === "vystrahy") this.#vyplnVystrahy();
    else if (kod === "predpovedi") this.#vyplnPredpovedi();
    else if (kod === "bez_dat") this.prvek.querySelector(".karta-bez-dat").outerHTML = this.#kartaBezDat();
    else this.prvek.querySelector(".prehled-hrdina").outerHTML = this.#kartaStavu();
    this.prvek.querySelector(`[data-rozbal="${kod}"]`)?.focus();
  }

  #kartaBezDat() {
    const bezDat = this.prvky.filter((p) => p.properties.stav === "bez_dat");
    if (!bezDat.length) return "";
    const nadpis = f.bezpecne(stav("bez_dat").nazev);
    const stanic = f.pocet(bezDat.length, ["stanice", "stanice", "stanic"], ["station", "stations"]);
    return `
      <section class="karta karta-bez-dat" aria-label="${nadpis}" style="${stylBarvy("bez_dat")}">
        <div class="karta-hlava">${ikona("cas")}<h4>${nadpis}</h4></div>
        <p class="veta">${t(`Aktuální měření chybí u ${f.pocetSlovem(bezDat.length, "stanice", "stanic", "stanic")}${this.#kdeJsou(bezDat)}.`,
    `Current measurements are missing at ${stanic}${this.#kdeJsou(bezDat)}.`)}</p>
        ${this.#cipyStavu("bez_dat", bezDat)}
      </section>`;
  }

  #cip(p, kod) {
    const v = p.properties;
    const hodnota = v.H !== null && v.H !== undefined ? `${f.cislo(v.H, "H")} cm`
      : v.Q !== null && v.Q !== undefined ? `${f.cislo(v.Q, "Q")} m³/s` : "";
    const polska = jePolska(p);
    return `<button type="button" class="stanice-cip" data-stanice="${f.bezpecne(p.id)}" style="${stylBarvy(kod)}">
      <span class="stav-tecka ${kod}${polska ? " imgw" : ""}"></span>${f.bezpecne(v.nazev)}
      <small>${f.bezpecne(v.tok ?? "")}${hodnota ? ` · ${hodnota}` : ""}<span class="pro-ctecku">, ${f.nazevZeme(v.zdroj)}</span></small></button>`;
  }

  #cerstvost() {
    const predpoved = { chmu: this.info?.posledni_predpoved, imgw: this.info?.imgw?.posledni_predpoved };
    const { stare, html } = cerstvost(this.info, {
      zdroje: [...this.#zeme()],
      doplnek: (zdroj) => (predpoved[zdroj]
        ? ` · ${t("poslední předpověď", "latest forecast")} ${f.denACas(predpoved[zdroj])}` : ""),
    });
    return `<p class="cerstvost${stare ? " stare" : ""}">${html}</p>`;
  }

  // Stoupající hladiny

  #kartaStoupani() {
    const stoupa = this.prvky.filter((p) => STOUPA.includes(p.properties.tendence))
      .sort((a, b) => (b.properties.zmena_3h ?? 0) - (a.properties.zmena_3h ?? 0));
    let obsah;
    if (stoupa.length) {
      obsah = `<ul class="seznam">${stoupa.slice(0, 8).map((p) => this.#radek(p, `
        ${f.cislo(p.properties.H, "H")} cm`, `${f.znamenko(p.properties.zmena_3h, "H")} cm ${t("za 3 h", "in 3 h")}`)).join("")}</ul>`;
      if (stoupa.length > 8) {
        obsah += `<p class="popis">${t(`a ${f.pocet(stoupa.length - 8, ["další stanice", "další stanice", "dalších stanic"],
          ["more station", "more stations"])}`, `and ${f.pocet(stoupa.length - 8, ["další stanice", "další stanice", "dalších stanic"],
          ["more station", "more stations"])}`)}</p>`;
      }
    } else {
      const nejvic = this.prvky.filter((p) => (p.properties.zmena_3h ?? 0) > 0)
        .sort((a, b) => b.properties.zmena_3h - a.properties.zmena_3h)[0];
      obsah = `<p class="veta">${t("Výrazný vzestup vodní hladiny (> 15 cm za poslední 3 hodiny) není zaznamenán na žádné stanici.",
        "No significant rise in water level (> 15 cm over the last 3 hours) is recorded at any station.")}</p>
        ${nejvic ? `<p class="popis">${t("Největší zaznamenaný vzestup", "Largest recorded rise")}: <button type="button" class="stanice-cip"
          data-stanice="${f.bezpecne(nejvic.id)}" style="${stylBarvy(nejvic.properties.stav)}">${f.bezpecne(nejvic.properties.nazev)}
          <small>${f.znamenko(nejvic.properties.zmena_3h, "H")} cm</small></button></p>` : ""}`;
    }
    return `
      <section class="karta karta-stoupani" aria-label="${t("Stanice se stoupající hladinou", "Stations with rising water levels")}">
        <div class="karta-hlava">${ikona("stoupa")}<h4>${t("Stanice se stoupající hladinou", "Stations with rising water levels")}</h4></div>
        ${obsah}
      </section>`;
  }

  #radek(p, hodnota, vedlejsi, kodStavu = p.properties.stav, popis = null) {
    const v = p.properties;
    return `<li><button type="button" class="polozka" data-stanice="${f.bezpecne(p.id)}" style="${stylBarvy(kodStavu)}">
      ${znacka(kodStavu, v.zdroj)}
      <span class="polozka-text"><strong>${f.bezpecne(v.nazev)}</strong>
        <span>${f.bezpecne(v.tok ?? t("tok neuveden", "river not given"))} · ${f.bezpecne(popis ?? stav(kodStavu).nazev)}</span></span>
      <span class="polozka-hodnota"><strong>${hodnota}</strong><span>${vedlejsi}</span></span>
    </button></li>`;
  }

  // obsah karty čekající na API bez poskočení stránky
  #vyplnKartu(trida, data, textChyby, obsah) {
    const misto = this.prvek.querySelector(`.${trida} .obsah`);
    if (!misto) return;
    const stranka = this.prvek.closest(".stranka");
    const posun = stranka?.scrollTop;
    const rozbalene = [...misto.querySelectorAll("details")].map((d) => d.open);
    misto.innerHTML = data === null ? '<div class="nacitani-blok"><div class="nacitani"></div></div>'
      : data instanceof Error ? chybaNacteni(textChyby, data) : obsah();
    misto.querySelectorAll("details").forEach((d, i) => { if (rozbalene[i]) d.open = true; });
    if (stranka && posun !== undefined) stranka.scrollTop = posun;
  }

  #vyplnVystrahy() {
    this.#vyplnKartu("karta-vystrahy", this.vystrahy, t("Výstrahy se nepodařilo načíst.", "The warnings could not be loaded."),
      () => vystrahyHtml(this.vystrahy, { rozbaleno: this.rozbalene.has("vystrahy") }));
  }

  #vyplnPresnost() {
    this.#vyplnKartu("karta-presnosti", this.presnost, t("Přesnost předpovědí se nepodařilo načíst.", "The forecast accuracy could not be loaded."),
      () => presnostHtml(this.presnost, this.prvky, [...this.#zeme()]));
  }

  // Předpovědi

  #vyplnPredpovediImgw() {
    this.#vyplnKartu("karta-predpovedi-imgw", this.predpovedi, t("Předpovědi se nepodařilo načíst.", "The forecasts could not be loaded."),
      () => predpovediImgwHtml(this.predpovedi, this.prvky, this.info?.imgw?.posledni_predpoved));
  }

  // zarovnání výšky české tabulky podle polské, když stojí vedle sebe
  #vyplnPredpovedi() {
    const obeZeme = this.#zeme().size > 1;
    this.#vyplnKartu("karta-predpovedi", this.predpovedi, t("Předpovědi se nepodařilo načíst.", "The forecasts could not be loaded."),
      () => predpovediChmuHtml(this.predpovedi, this.prvky, {
        posledni: this.info?.posledni_mereni, rozbaleno: this.rozbalene.has("predpovedi"), obeZeme, cip: (p, kod) => this.#cip(p, kod),
        radku: Math.max(RADKU_PREDPOVEDI, obeZeme ? tabulkaImgw(this.predpovedi, this.prvky).radky.length : 0),
      }));
  }

  // Závěrové profily (Bohumín, Gozdowice)

  async #nactiZaver(zaver, znovu = false) {
    const klic = `zaver:${zaver.dbc}`;
    if (!znovu && this.prerusit.has(klic)) return;
    this.prerusit.get(klic)?.abort();
    const ac = new AbortController();
    this.prerusit.set(klic, ac);
    const { prvek } = zaver;
    if (chybi(this.zavery.get(zaver.dbc))) {
      this.zavery.set(zaver.dbc, null);   // při obnově zůstanou vidět předchozí data
      this.#vyplnZaver(zaver);
    }
    try {
      const detail = await api.detail(prvek.id, ac.signal);
      const velicina = detail.spa_podle === "Q" && detail.veliciny.some((v) => v.velicina === "Q") ? "Q" : "H";
      const [rada, predpoved] = await Promise.all([
        api.rada(prvek.id, { velicina }, ac.signal),
        detail.predpovedi?.[velicina] ? api.predpoved(prvek.id, velicina, ac.signal).catch(() => null) : null,
      ]);
      if (ac.signal.aborted) return;
      this.zavery.set(zaver.dbc, { detail, velicina, rada, predpoved });
    } catch (chyba) {
      if (chyba.name === "AbortError" || ac.signal.aborted) return;
      this.zavery.set(zaver.dbc, chyba);
    } finally {
      if (this.prerusit.get(klic) === ac) this.prerusit.delete(klic);
    }
    this.#vyplnZaver(zaver);
  }

  #vyplnZaver(zaver) {
    const misto = this.prvek.querySelector(`.karta-zaver[data-zaver="${zaver.dbc}"]`);
    if (!misto) return;
    const stranka = this.prvek.closest(".stranka");
    const posun = stranka?.scrollTop;
    this.grafy.get(zaver.dbc)?.znic();
    this.grafy.delete(zaver.dbc);
    const data = this.zavery.get(zaver.dbc);
    if (chybi(data)) {
      misto.innerHTML = data ? chybaNacteni(t("Data stanice se nepodařilo načíst.", "The station data could not be loaded."), data)
        : '<div class="nacitani-blok"><div class="nacitani"></div></div>';
      return;
    }
    const { detail, velicina, rada, predpoved } = data;
    const a = zaver.prvek.properties;
    const tend = TENDENCE[a.tendence];
    const posledni = rada.body.length ? new Date(rada.body[rada.body.length - 1].cas).getTime() : null;
    const konecPredpovedi = predpoved?.body?.length ? new Date(predpoved.body[predpoved.body.length - 1].cas).getTime() : null;
    const platna = konecPredpovedi && (!posledni || konecPredpovedi > posledni);
    const nazev = f.bezpecne(a.nazev);
    const ustav = zaver.zdroj === "imgw" ? "IMGW" : t("ČHMÚ", "CHMI");
    misto.innerHTML = `
      <div class="hrdina-hodnoty">
        ${[["H", "cm"], ["Q", "m³/s"]].filter(([v]) => a[v] !== null && a[v] !== undefined).map(([v, jednotka]) => `
        <div class="velka-hodnota mala-hodnota"><span class="cislo">${f.cislo(a[v], v)}<small>${jednotka}</small></span>
          <span class="co">${pojemVeliciny(v, f.nazevVeliciny(v))}</span></div>`).join("")}
      </div>
      <div class="hrdina-radek">
        <span class="stav-cip" style="${stylBarvy(a.stav)}"><span class="stav-tecka ${kodStavu(a.stav)}${jePolska(zaver.prvek) ? " imgw" : ""}"></span>${f.bezpecne(stav(a.stav).nazev)}</span>
        ${tend ? `<span class="tendence">${ikona(tend.ikona)}${pojem("tendence", f.bezpecne(tend.nazev))}</span>` : ""}
        <span class="casove-razitko">${ikona("cas")}${f.denACas(a.cas)}</span>
      </div>
      <div class="graf-obal"><canvas role="img" aria-label="${t(`Časová řada posledních dní, ${nazev}`, `Time series of recent days, ${nazev}`)}"></canvas></div>
      <div class="graf-legenda t-body-sm">
        <span><b style="color:var(--md-sys-color-primary)">━</b> ${pojemVeliciny(velicina, f.bezpecne(f.nazevVeliciny(velicina)))} [${f.bezpecne(f.jednotka(rada.jednotka))}]</span>
        ${platna ? `<span><b style="color:var(--md-sys-color-tertiary)">╍</b> ${t(`předpověď ${ustav} od ${f.denACas(predpoved.pocatek)}`,
        `${ustav} forecast from ${f.denACas(predpoved.pocatek)}`)}</span>` : ""}
      </div>`;
    const graf = new GrafRady(misto.querySelector("canvas"));
    this.grafy.set(zaver.dbc, graf);
    const od = rada.od ? new Date(rada.od).getTime() : undefined;
    let doCas = rada.do ? new Date(rada.do).getTime() : undefined;
    if (platna && doCas) doCas = Math.max(doCas, konecPredpovedi + (zaver.zdroj === "imgw" ? 3 * 36e5 : 0));
    graf.zobraz({
      rada,
      zdroj: zaver.zdroj,
      predpoved: platna ? predpoved : null,
      behy: null,
      limity: detail.limity?.[velicina],
      normal: null,
      volby: { predpoved: true, limity: true, starsi: false, normal: false, od, do: doCas, osaSLimity: false },
    });
    if (stranka && posun !== undefined) stranka.scrollTop = posun;
  }
}
