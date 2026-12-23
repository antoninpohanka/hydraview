// Záložka Přehled: souhrn stavu povodí v Česku i v Polsku, stoupající stanice, výhled podle předpovědí ČHMÚ
// a grafy závěrových profilů Bohumín (česká část povodí) a Gozdowice (dolní Odra v Polsku).

import { cerstvost } from "./cerstvost.js";
import { api } from "./api.js";
import * as f from "./format.js";
import { GrafRady } from "./graf.js";
import { ikona } from "./ikony.js";
import { t } from "./jazyk.js";
import { PORADI, POVODNOVE, TENDENCE, stav, stylBarvy, znacka } from "./stavy.js";

// Bohumín uzavírá českou část povodí. Gozdowice jsou poslední stanice IMGW na Odře s měřeným průtokem
// (pod soutokem s Vartou), proto je bereme jako závěrový profil celého povodí.
export const ZAVERY = [
  { dbc: "294000", nazev: ["Závěrový profil Bohumín (Odra)", "Outlet station Bohumín (Odra)"] },
  {
    dbc: "152140020", nazev: ["Dolní Odra, Gozdowice", "Lower Odra, Gozdowice"],
    popis: ["Poslední stanice na Odře s měřeným průtokem, pod soutokem s Vartou. Data IMGW-PIB.",
      "The last station on the Odra with measured discharge, below the confluence with the Warta. Data by IMGW-PIB."],
  },
];
const CESKE = ["extremni", "spa3", "spa2", "spa1"];
const POLSKE = ["pl_poplachovy", "pl_vystrazny"];
const SKUPINY = [...POVODNOVE, "sucho", "bez_dat"];
const STOUPA = ["rychle_stoupajici", "stoupajici"];
const CIPU_VE_SKUPINE = 12;
const NA_STANICICH = [["stanici", "stanicích", "stanicích"], ["station", "stations"]];

const jePolska = (p) => p?.properties.zdroj === "imgw";

export class Prehled {
  constructor(prvek, { priVyberu }) {
    this.prvek = prvek;
    this.info = null;
    this.prvky = [];
    this.predpovedi = null;      // null = načítá se, false = chyba
    this.zavery = new Map();     // dbc -> null (načítá se), false (chybí nebo chyba), nebo načtená data
    this.grafy = new Map();      // dbc -> GrafRady
    this.rozbalene = new Set();  // skupiny stavů, u kterých uživatel chce vidět všechny stanice
    prvek.addEventListener("click", (u) => {
      const rozbal = u.target.closest("[data-rozbal]");
      if (rozbal) {
        this.#rozbal(rozbal.dataset.rozbal);
        return;
      }
      const cil = u.target.closest("[data-stanice]");
      if (cil) priVyberu(cil.dataset.stanice);
    });
  }

  async zobraz(info, prvky, { znovu = false } = {}) {
    this.info = info;
    this.prvky = prvky;
    if (znovu) this.zavery.clear();
    this.#vykresli();
    const ulohy = [];
    if (znovu || this.predpovedi === null) ulohy.push(this.#nactiPredpovedi());
    for (const zaver of ZAVERY) {
      if (!this.zavery.has(zaver.dbc)) ulohy.push(this.#nactiZaver(zaver));
    }
    await Promise.all(ulohy);
  }

  preloz() {
    if (this.info) this.#vykresli();
  }

  // které země mají stanice v databázi ("chmu", "imgw"); bez stanic se chováme jako dřív, jen pro Česko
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
    const zavery = ZAVERY.filter((z) => this.zavery.get(z.dbc) !== false);
    this.prvek.innerHTML = `
      <div class="stranka-hlava">
        <h2>${t("Přehled povodí", "Basin overview")}</h2>
        <p>${uvod}</p>
      </div>
      <div class="mrizka">
        ${this.#kartaStavu()}
        ${this.#kartaStoupani()}
        <section class="karta karta-predpovedi" aria-label="${t("Předpovědi ČHMÚ", "CHMI forecasts")}">
          <div class="karta-hlava">${ikona("predpoved")}<h3>${t("Výhled podle předpovědí ČHMÚ", "CHMI forecast outlook")}</h3></div>
          <div class="obsah"></div>
        </section>
        ${zavery.map((z) => `
        <section class="karta siroka karta-zaver" data-zaver="${z.dbc}" aria-label="${f.bezpecne(t(...z.nazev))}">
          <div class="karta-hlava">${ikona("vlny")}<h3>${f.bezpecne(t(...z.nazev))}</h3></div>
          ${z.popis ? `<p class="popis t-body-sm">${f.bezpecne(t(...z.popis))}</p>` : ""}
          <div class="obsah"></div>
        </section>`).join("")}
      </div>`;
    this.#vyplnPredpovedi();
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
      <section class="karta siroka zvyraznena prehled-hrdina" aria-label="${t("Stav povodí", "Basin status")}">
        <p class="hlavni-veta">${hlavni}</p>
        <p class="veta">${doplnek ? `${doplnek} ` : ""}${vetaSucho} ${sledovanych}</p>
        ${this.#cerstvost()}
        ${skupiny ? `<div class="skupiny-stavu">${skupiny}</div>` : ""}
        ${ostatni ? `<p class="ostatni-stavy">${ostatni}</p>` : ""}
      </section>`;
  }

  // skupina stanic v jednom stavu; u dlouhých skupin (typicky bez aktuálních dat) ukážeme jen začátek
  #skupina(kod, prvky) {
    const serazene = [...prvky].sort((a, b) => Number(jePolska(a)) - Number(jePolska(b))
      || a.properties.nazev.localeCompare(b.properties.nazev, "cs"));
    const dlouha = serazene.length > CIPU_VE_SKUPINE + 2;
    const rozbalena = !dlouha || this.rozbalene.has(kod);
    const zobrazene = rozbalena ? serazene : serazene.slice(0, CIPU_VE_SKUPINE);
    const prepinac = dlouha ? `<button type="button" class="btn btn-text btn-sm ripple focus-ring-outer" data-rozbal="${kod}"
        aria-expanded="${rozbalena}">${rozbalena ? t("Zobrazit méně", "Show fewer")
      : t(`Zobrazit všech ${serazene.length}`, `Show all ${serazene.length}`)}</button>` : "";
    return `
      <div class="skupina-stavu${zobrazene.length > 4 ? " velka" : ""}" data-skupina="${kod}" style="${stylBarvy(kod)}">
        <h4><span class="stav-tecka ${kod}"></span>${f.bezpecne(stav(kod).nazev)}
          <span class="cisla" style="color:var(--md-sys-color-on-surface-variant)">${prvky.length}</span></h4>
        <div class="cipy-stanic">${zobrazene.map((p) => this.#cip(p, kod)).join("")}${prepinac}</div>
      </div>`;
  }

  #rozbal(kod) {
    if (this.rozbalene.has(kod)) this.rozbalene.delete(kod); else this.rozbalene.add(kod);
    const karta = this.prvek.querySelector(".prehled-hrdina");
    if (!karta) return;
    karta.outerHTML = this.#kartaStavu();
    this.prvek.querySelector(`[data-rozbal="${kod}"]`)?.focus();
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
    const posledniPredpoved = this.info?.posledni_predpoved;
    const { stare, html } = cerstvost(this.info, {
      doplnek: (zdroj) => (zdroj === "chmu" && posledniPredpoved
        ? ` · ${t("poslední předpověď ČHMÚ", "latest CHMI forecast")} ${f.denACas(posledniPredpoved)}` : ""),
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
      if (stoupa.length > 8) obsah += `<p class="popis">${t(`a dalších ${stoupa.length - 8}`, `and ${stoupa.length - 8} more`)}</p>`;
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
        <div class="karta-hlava">${ikona("stoupa")}<h3>${t("Stanice se stoupající hladinou", "Stations with rising water levels")}</h3></div>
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

  // Předpovědi (vydává je jen ČHMÚ pro české stanice)

  async #nactiPredpovedi() {
    try {
      this.predpovedi = await api.predpovediUzemi();
    } catch {
      this.predpovedi = false;
    }
    this.#vyplnPredpovedi();
  }

  #vyplnPredpovedi() {
    const misto = this.prvek.querySelector(".karta-predpovedi .obsah");
    if (!misto) return;
    const stranka = this.prvek.closest(".stranka");
    const posun = stranka?.scrollTop;
    const jenCesko = this.#zeme().has("imgw")
      ? `<p class="popis t-body-sm">${t("Polské stanice předpovědi nemají, IMGW-PIB je v otevřených datech nezveřejňuje.",
        "Polish stations have no forecasts because IMGW-PIB does not publish them as open data.")}</p>` : "";
    if (this.predpovedi === null) {
      misto.innerHTML = '<div class="nacitani-blok"><div class="nacitani"></div></div>';
      return;
    }
    if (this.predpovedi === false) {
      misto.innerHTML = `<p class="prazdna-karta">${t("Předpovědi se nepodařilo načíst.", "The forecasts could not be loaded.")}</p>`;
      return;
    }
    const podleId = new Map(this.prvky.map((p) => [p.id, p]));
    // bereme jen předpovědi, které končí až za posledním měřením
    const platne = this.predpovedi.filter((p) => {
      const stanice = podleId.get(p.stanice);
      const posledni = stanice?.properties.cas ?? this.info?.posledni_mereni;
      return stanice && p.nejvyssi && (!posledni || p.konec >= posledni);
    });
    if (!platne.length) {
      misto.innerHTML = `<p class="prazdna-karta">${t("V databázi nejsou aktuálně k dispozici žádné platné předpovědi ČHMÚ.",
        "No valid CHMI forecasts are currently available in the database.")}</p>${jenCesko}`;
      return;
    }
    const vazne = platne.filter((p) => CESKE.includes(p.nejvyssi.stav))
      .sort((a, b) => PORADI.indexOf(a.nejvyssi.stav) - PORADI.indexOf(b.nejvyssi.stav) || a.nejvyssi.cas.localeCompare(b.nejvyssi.cas));
    const sucho = platne.filter((p) => p.nejvyssi.stav === "sucho");
    const konec = platne.reduce((max, p) => (p.konec > max ? p.konec : max), "");

    const naStanicich = f.pocet(vazne.length, ...NA_STANICICH);
    const vCesku = this.#zeme().has("imgw") ? t(" v Česku", " in Czechia") : "";
    const veta = vazne.length
      ? t(`Dosažení stupně povodňové aktivity je předpovězeno na ${naStanicich}${vCesku}.`,
        `A flood activity level is forecast at ${naStanicich}${vCesku}.`)
      : t(`Podle dostupných předpovědí nebude na žádné stanici${vCesku} dosažen stupeň povodňové aktivity.`,
        `According to available forecasts, no station${vCesku} is expected to reach a flood activity level.`);
    const radky = vazne.map((p) => {
      const n = p.nejvyssi;
      return this.#radek(podleId.get(p.stanice), `${f.cislo(n.hodnota, p.velicina)} ${f.jednotka(p.jednotka)}`,
        f.denACas(n.cas), n.stav, t(`max. ${stav(n.stav).nazev}`, `up to ${stav(n.stav).nazev}`));
    }).join("");
    misto.innerHTML = `
      <p class="veta">${veta}</p>
      ${radky ? `<ul class="seznam">${radky}</ul>` : ""}
      ${sucho.length ? `<div class="skupina-cipu"><p class="popis">${t("Předpovězené setrvání v hydrologickém suchu", "Forecast to remain in hydrological drought")}:</p>
        <div class="cipy-stanic">${sucho.map((p) => this.#cip(podleId.get(p.stanice), "sucho")).join("")}</div></div>` : ""}
      <p class="popis t-body-sm">${t(`Počet předpovědních profilů: ${platne.length}, horizont předpovědi do ${f.denACas(konec)}.
        U jednotlivých stanic je uvedeno očekávané maximum a odpovídající stupeň podle platných limitů.`,
      `Forecast profiles: ${platne.length}, forecast horizon until ${f.denACas(konec)}.
        Each station displays the expected maximum and the corresponding level according to valid thresholds.`)}</p>
      ${jenCesko}`;
    if (stranka && posun !== undefined) stranka.scrollTop = posun;
  }

  // Závěrové profily (Bohumín, Gozdowice)

  async #nactiZaver(zaver) {
    const prvek = this.prvky.find((p) => p.properties.dbc === zaver.dbc);
    if (!prvek) {
      this.zavery.set(zaver.dbc, false);
      this.#vyplnZaver(zaver);
      return;
    }
    this.zavery.set(zaver.dbc, null);
    try {
      const detail = await api.detail(prvek.id);
      const velicina = detail.spa_podle === "Q" && detail.veliciny.some((v) => v.velicina === "Q") ? "Q" : "H";
      const [rada, predpoved] = await Promise.all([
        api.rada(prvek.id, { velicina }),
        detail.predpovedi?.[velicina] ? api.predpoved(prvek.id, velicina).catch(() => null) : null,
      ]);
      this.zavery.set(zaver.dbc, { prvek, detail, velicina, rada, predpoved });
    } catch {
      this.zavery.set(zaver.dbc, false);
    }
    this.#vyplnZaver(zaver);
  }

  #vyplnZaver(zaver) {
    const karta = this.prvek.querySelector(`.karta-zaver[data-zaver="${zaver.dbc}"]`);
    if (!karta) return;
    const stranka = this.prvek.closest(".stranka");
    const posun = stranka?.scrollTop;
    const misto = karta.querySelector(".obsah");
    this.grafy.get(zaver.dbc)?.znic();
    this.grafy.delete(zaver.dbc);
    const data = this.zavery.get(zaver.dbc);
    if (data === false) {
      karta.hidden = true;
      return;
    }
    if (!data) {
      misto.innerHTML = '<div class="nacitani-blok"><div class="nacitani"></div></div>';
      return;
    }
    const { prvek, detail, velicina, rada, predpoved } = data;
    const a = prvek.properties;
    const tend = TENDENCE[a.tendence];
    const posledni = rada.body.length ? new Date(rada.body[rada.body.length - 1].cas).getTime() : null;
    const konecPredpovedi = predpoved?.body?.length ? new Date(predpoved.body[predpoved.body.length - 1].cas).getTime() : null;
    const platna = konecPredpovedi && (!posledni || konecPredpovedi > posledni);
    const jednotka = f.jednotka(rada.jednotka);
    const hodnoty = [a.H !== null && a.H !== undefined && `${f.cislo(a.H, "H")} cm`,
      a.Q !== null && a.Q !== undefined && `${f.cislo(a.Q, "Q")} m³/s`].filter(Boolean).join(" · ");
    const nazev = t(...zaver.nazev);
    misto.innerHTML = `
      <div class="hrdina-radek">
        <span class="stav-cip" style="${stylBarvy(a.stav)}"><span class="stav-tecka ${a.stav}${jePolska(prvek) ? " imgw" : ""}"></span>${f.bezpecne(stav(a.stav).nazev)}</span>
        <span class="t-title-md cisla">${hodnoty || "–"}</span>
        ${tend ? `<span class="tendence">${ikona(tend.ikona)}${f.bezpecne(tend.nazev)}</span>` : ""}
        <span class="casove-razitko">${ikona("cas")}${f.denACas(a.cas)}</span>
      </div>
      <div class="graf-obal"><canvas role="img" aria-label="${f.bezpecne(t(`Časová řada posledních dní, ${nazev}`,
        `Time series of recent days, ${nazev}`))}"></canvas></div>
      <div class="graf-legenda t-body-sm">
        <span><b style="color:var(--md-sys-color-primary)">━</b> ${f.bezpecne(f.nazevVeliciny(velicina))} [${jednotka}]</span>
        ${platna ? `<span><b style="color:var(--md-sys-color-tertiary)">╍</b> ${t(`předpověď ČHMÚ od ${f.denACas(predpoved.pocatek)}`,
        `CHMI forecast from ${f.denACas(predpoved.pocatek)}`)}</span>` : ""}
      </div>
      <button type="button" class="btn btn-tonal btn-sm ripple focus-ring-outer odkaz-tlacitko" data-stanice="${f.bezpecne(prvek.id)}">
        ${ikona("mapa")}${t("Otevřít stanici na mapě", "Open station on map")}</button>`;
    const graf = new GrafRady(misto.querySelector("canvas"));
    this.grafy.set(zaver.dbc, graf);
    const od = rada.od ? new Date(rada.od).getTime() : undefined;
    let doCas = rada.do ? new Date(rada.do).getTime() : undefined;
    if (platna && doCas) doCas = Math.max(doCas, konecPredpovedi);
    graf.zobraz({
      rada,
      predpoved: platna ? predpoved : null,
      behy: null,
      limity: detail.limity?.[velicina],
      normal: null,
      volby: { predpoved: true, limity: true, starsi: false, normal: false, od, do: doCas, osaSLimity: false },
    });
    if (stranka && posun !== undefined) stranka.scrollTop = posun;
  }
}
