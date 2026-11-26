// Záložka Přehled: souhrn stavu povodí, stoupající stanice, očekávání předpovědí a graf závěrového profilu Bohumín.

import { api } from "./api.js";
import * as f from "./format.js";
import { GrafRady } from "./graf.js";
import { ikona } from "./ikony.js";
import { t } from "./jazyk.js";
import { PORADI, TENDENCE, stav, stylBarvy, znacka } from "./stavy.js";

const ZAVER = "294000";   // Bohumín
const VAZNE = ["extremni", "spa3", "spa2", "spa1"];
const SKUPINY = [...VAZNE, "sucho", "bez_dat"];
const STOUPA = ["rychle_stoupajici", "stoupajici"];
const STARA_DATA = 3 * 3600e3;

export class Prehled {
  constructor(prvek, { priVyberu }) {
    this.prvek = prvek;
    this.info = null;
    this.prvky = [];
    this.predpovedi = null;   // null = načítá se, false = chyba
    this.zaver = null;
    this.graf = null;
    prvek.addEventListener("click", (u) => {
      const cil = u.target.closest("[data-stanice]");
      if (cil) priVyberu(cil.dataset.stanice);
    });
  }

  async zobraz(info, prvky, { znovu = false } = {}) {
    this.info = info;
    this.prvky = prvky;
    this.#vykresli();
    const ulohy = [];
    if (znovu || this.predpovedi === null) ulohy.push(this.#nactiPredpovedi());
    if (znovu || this.zaver === null) ulohy.push(this.#nactiZaver());
    await Promise.all(ulohy);
  }

  preloz() {
    if (this.info) this.#vykresli();
  }

  #vykresli() {
    const posun = this.prvek.closest(".stranka")?.scrollTop;
    this.graf?.znic();
    this.graf = null;
    this.prvek.innerHTML = `
      <div class="stranka-hlava">
        <h2>${t("Přehled povodí", "Basin overview")}</h2>
        <p>${t("Aktuální hydrologická situace na stanicích české části povodí Odry. Výběrem stanice zobrazíte její detail a polohu na mapě.",
      "Current hydrological situation at gauging stations in the Czech part of the Odra basin. Select a station to view its detail and location on the map.")}</p>
      </div>
      <div class="mrizka">
        ${this.#kartaStavu()}
        ${this.#kartaStoupani()}
        <section class="karta karta-predpovedi" aria-label="${t("Předpovědi ČHMÚ", "CHMI forecasts")}">
          <div class="karta-hlava">${ikona("predpoved")}<h3>${t("Výhled podle předpovědí ČHMÚ", "CHMI forecast outlook")}</h3></div>
          <div class="obsah"></div>
        </section>
        <section class="karta siroka karta-zaver" aria-label="Bohumín">
          <div class="karta-hlava">${ikona("vlny")}<h3>${t("Závěrový profil Bohumín (Odra)", "Outlet station Bohumín (Odra)")}</h3></div>
          <div class="obsah"></div>
        </section>
      </div>`;
    this.#vyplnPredpovedi();
    this.#vyplnZaver();
    if (posun !== undefined) this.prvek.closest(".stranka").scrollTop = posun;
  }

  // Stav povodí

  #kartaStavu() {
    const podleStavu = {};
    for (const p of this.prvky) (podleStavu[p.properties.stav] ??= []).push(p);
    const pocet = (kod) => podleStavu[kod]?.length ?? 0;
    const vaznych = VAZNE.reduce((n, kod) => n + pocet(kod), 0);

    const naStanicich = f.pocet(vaznych, ["stanici", "stanicích", "stanicích"], ["station", "stations"]);
    const hlavni = vaznych
      ? t(`Stupeň povodňové aktivity je dosažen na ${naStanicich}.`, `A flood activity level has been reached at ${naStanicich}.`)
      : t("Na žádné stanici není dosažen stupeň povodňové aktivity.", "No station has reached a flood activity level.");
    const sucho = pocet("sucho");
    const vSuchu = f.pocet(sucho, ["stanici", "stanicích", "stanicích"], ["station", "stations"]);
    const vetaSucho = !sucho ? t("Hydrologické sucho není zaznamenáno na žádné stanici.", "Hydrological drought is not recorded at any station.")
      : t(`Hydrologické sucho je zaznamenáno na ${vSuchu}.`, `Hydrological drought is recorded at ${vSuchu}.`);

    const skupiny = SKUPINY.filter((kod) => pocet(kod)).map((kod) => `
      <div class="skupina-stavu" style="${stylBarvy(kod)}">
        <h4><span class="stav-tecka ${kod}"></span>${f.bezpecne(stav(kod).nazev)}
          <span class="cisla" style="color:var(--md-sys-color-on-surface-variant)">${pocet(kod)}</span></h4>
        <div class="cipy-stanic">${podleStavu[kod].map((p) => this.#cip(p, kod)).join("")}</div>
      </div>`).join("");
    const ostatni = PORADI.filter((kod) => !SKUPINY.includes(kod) && pocet(kod)).map((kod) => `
      <span style="${stylBarvy(kod)}"><span class="stav-tecka ${kod}"></span>${f.bezpecne(stav(kod).nazev)}:
        <span class="cisla">${pocet(kod)}</span></span>`).join("");

    return `
      <section class="karta siroka zvyraznena prehled-hrdina" aria-label="${t("Stav povodí", "Basin status")}">
        <p class="hlavni-veta">${hlavni}</p>
        <p class="veta">${vetaSucho} ${t(`Sledovaných stanic: ${this.prvky.length}.`, `Stations monitored: ${this.prvky.length}.`)}</p>
        ${this.#cerstvost()}
        ${skupiny ? `<div class="skupiny-stavu">${skupiny}</div>` : ""}
        ${ostatni ? `<p class="ostatni-stavy">${ostatni}</p>` : ""}
      </section>`;
  }

  #cip(p, kod) {
    const v = p.properties;
    const hodnota = v.H !== null && v.H !== undefined ? `${f.cislo(v.H, "H")} cm`
      : v.Q !== null && v.Q !== undefined ? `${f.cislo(v.Q, "Q")} m³/s` : "";
    return `<button type="button" class="stanice-cip" data-stanice="${f.bezpecne(p.id)}" style="${stylBarvy(kod)}">
      <span class="stav-tecka ${kod}"></span>${f.bezpecne(v.nazev)}
      <small>${f.bezpecne(v.tok ?? "")}${hodnota ? ` · ${hodnota}` : ""}</small></button>`;
  }

  #cerstvost() {
    const info = this.info;
    if (!info?.posledni_mereni) {
      return `<p class="cerstvost">${ikona("varovani")}<span>${t("V databázi nejsou k dispozici žádná měření.",
        "No measurements are available in the database.")}</span></p>`;
    }
    const stare = Date.now() - new Date(info.posledni_mereni).getTime() > STARA_DATA;
    const predpoved = info.posledni_predpoved
      ? ` · ${t("poslední předpověď ČHMÚ", "latest CHMI forecast")} ${f.denACas(info.posledni_predpoved)}` : "";
    return `<p class="cerstvost${stare ? " stare" : ""}">${ikona("cas")}<span>${t("Poslední měření", "Last measurement")}
      ${f.denACas(info.posledni_mereni)} (${f.predChvili(info.posledni_mereni)})${stare
        ? t(" – data nejsou průběžně aktualizována", " – data are not being updated continuously") : ""}${predpoved}</span></p>`;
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
      ${znacka(kodStavu)}
      <span class="polozka-text"><strong>${f.bezpecne(v.nazev)}</strong>
        <span>${f.bezpecne(v.tok ?? t("tok neuveden", "river not given"))} · ${f.bezpecne(popis ?? stav(kodStavu).nazev)}</span></span>
      <span class="polozka-hodnota"><strong>${hodnota}</strong><span>${vedlejsi}</span></span>
    </button></li>`;
  }

  // Předpovědi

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
        "No valid CHMI forecasts are currently available in the database.")}</p>`;
      return;
    }
    const vazne = platne.filter((p) => VAZNE.includes(p.nejvyssi.stav))
      .sort((a, b) => PORADI.indexOf(a.nejvyssi.stav) - PORADI.indexOf(b.nejvyssi.stav) || a.nejvyssi.cas.localeCompare(b.nejvyssi.cas));
    const sucho = platne.filter((p) => p.nejvyssi.stav === "sucho");
    const konec = platne.reduce((max, p) => (p.konec > max ? p.konec : max), "");

    const naStanicich = f.pocet(vazne.length, ["stanici", "stanicích", "stanicích"], ["station", "stations"]);
    const veta = vazne.length
      ? t(`Dosažení stupně povodňové aktivity je předpovězeno na ${naStanicich}.`,
        `A flood activity level is forecast at ${naStanicich}.`)
      : t("Podle dostupných předpovědí nebude na žádné stanici dosažen stupeň povodňové aktivity.",
        "According to available forecasts, no station is expected to reach a flood activity level.");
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
        Each station displays the expected maximum and the corresponding level according to valid thresholds.`)}</p>`;
    if (stranka && posun !== undefined) stranka.scrollTop = posun;
  }

  // Bohumín (závěrový profil)

  async #nactiZaver() {
    const prvek = this.prvky.find((p) => p.properties.dbc === ZAVER);
    if (!prvek) {
      this.zaver = false;
      this.#vyplnZaver();
      return;
    }
    try {
      const detail = await api.detail(prvek.id);
      const velicina = detail.spa_podle === "Q" && detail.veliciny.some((v) => v.velicina === "Q") ? "Q" : "H";
      const [rada, predpoved] = await Promise.all([
        api.rada(prvek.id, { velicina }),
        detail.predpovedi[velicina] ? api.predpoved(prvek.id, velicina).catch(() => null) : null,
      ]);
      this.zaver = { prvek, detail, velicina, rada, predpoved };
    } catch {
      this.zaver = false;
    }
    this.#vyplnZaver();
  }

  #vyplnZaver() {
    const karta = this.prvek.querySelector(".karta-zaver");
    if (!karta) return;
    const stranka = this.prvek.closest(".stranka");
    const posun = stranka?.scrollTop;
    const misto = karta.querySelector(".obsah");
    this.graf?.znic();
    this.graf = null;
    if (this.zaver === false) {
      karta.hidden = true;
      return;
    }
    if (this.zaver === null) {
      misto.innerHTML = '<div class="nacitani-blok"><div class="nacitani"></div></div>';
      return;
    }
    const { prvek, detail, velicina, rada, predpoved } = this.zaver;
    const a = prvek.properties;
    const tend = TENDENCE[a.tendence];
    const posledni = rada.body.length ? new Date(rada.body[rada.body.length - 1].cas).getTime() : null;
    const konecPredpovedi = predpoved?.body?.length ? new Date(predpoved.body[predpoved.body.length - 1].cas).getTime() : null;
    const platna = konecPredpovedi && (!posledni || konecPredpovedi > posledni);
    const jednotka = f.jednotka(rada.jednotka);
    misto.innerHTML = `
      <div class="hrdina-radek">
        <span class="stav-cip" style="${stylBarvy(a.stav)}"><span class="stav-tecka ${a.stav}"></span>${f.bezpecne(stav(a.stav).nazev)}</span>
        <span class="t-title-md cisla">${f.cislo(a.H, "H")} cm · ${f.cislo(a.Q, "Q")} m³/s</span>
        ${tend ? `<span class="tendence">${ikona(tend.ikona)}${f.bezpecne(tend.nazev)}</span>` : ""}
        <span class="casove-razitko">${ikona("cas")}${f.denACas(a.cas)}</span>
      </div>
      <div class="graf-obal"><canvas role="img" aria-label="${t("Časová řada posledních dní stanice Bohumín",
      "Time series of recent days at Bohumín")}"></canvas></div>
      <div class="graf-legenda t-body-sm">
        <span><b style="color:var(--md-sys-color-primary)">━</b> ${f.bezpecne(f.nazevVeliciny(velicina))} [${jednotka}]</span>
        ${platna ? `<span><b style="color:var(--md-sys-color-tertiary)">╍</b> ${t(`předpověď ČHMÚ od ${f.denACas(predpoved.pocatek)}`,
        `CHMI forecast from ${f.denACas(predpoved.pocatek)}`)}</span>` : ""}
      </div>
      <button type="button" class="btn btn-tonal btn-sm ripple focus-ring-outer odkaz-tlacitko" data-stanice="${f.bezpecne(prvek.id)}">
        ${ikona("mapa")}${t("Otevřít stanici na mapě", "Open station on map")}</button>`;
    this.graf = new GrafRady(misto.querySelector("canvas"));
    const od = rada.od ? new Date(rada.od).getTime() : undefined;
    let doCas = rada.do ? new Date(rada.do).getTime() : undefined;
    if (platna && doCas) doCas = Math.max(doCas, konecPredpovedi);
    this.graf.zobraz({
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
