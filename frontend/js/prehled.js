// Záložka Přehled: co se teď děje v celém povodí, bez klikání na stanici. Stav povodí
// (stanice podle stavu), kde voda stoupá, co čekají předpovědi ČHMÚ a Bohumín, kde Odra
// opouští Česko. Data: /api/info a /api/stanice (má je app.js), /api/predpovedi a pro graf
// Bohumína jeho detail, řada a předpověď. Klik na stanici ji otevře na Mapě (priVyberu).

import { api } from "./api.js";
import * as f from "./format.js";
import { GrafRady } from "./graf.js";
import { ikona } from "./ikony.js";
import { t } from "./jazyk.js";
import { PORADI, TENDENCE, stav, stylBarvy, znacka } from "./stavy.js";

const ZAVER = "294000";                         // Bohumín: závěrový profil české části Odry
const VAZNE = ["extremni", "spa3", "spa2", "spa1"];
const SKUPINY = [...VAZNE, "sucho", "bez_dat"];  // stavy, u kterých se vypíšou jednotlivé stanice
const STOUPA = ["rychle_stoupajici", "stoupajici"];
const STARA_DATA = 3 * 3600e3;                  // jako v seznamu: starší měření = stahování asi neběží

export class Prehled {
  constructor(prvek, { priVyberu }) {
    this.prvek = prvek;
    this.info = null;
    this.prvky = [];
    this.predpovedi = null;                     // null = načítá se, false = nepodařilo se
    this.zaver = null;
    this.graf = null;
    prvek.addEventListener("click", (u) => {
      const cil = u.target.closest("[data-stanice]");
      if (cil) priVyberu(cil.dataset.stanice);
    });
  }

  // Při otevření záložky a po obnově dat (znovu = načíst i předpovědi a Bohumín)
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
        <p>${t("Co se teď děje na stanicích české části povodí Odry. Klepnutím na stanici ji otevřete na mapě.",
      "What is happening now at the stations in the Czech part of the Odra basin. Tap a station to open it on the map.")}</p>
      </div>
      <div class="mrizka">
        ${this.#kartaStavu()}
        ${this.#kartaStoupani()}
        <section class="karta karta-predpovedi" aria-label="${t("Předpovědi ČHMÚ", "CHMI forecasts")}">
          <div class="karta-hlava">${ikona("predpoved")}<h3>${t("Očekávání předpovědí ČHMÚ", "CHMI forecasts expectations")}</h3></div>
          <div class="obsah"></div>
        </section>
        <section class="karta siroka karta-zaver" aria-label="Bohumín">
          <div class="karta-hlava">${ikona("vlny")}<h3>${t("Bohumín: stanice, kde Odra opouští Česko", "Bohumín: the station, where the Odra leaves Czechia")}</h3></div>
          <div class="obsah"></div>
        </section>
      </div>`;
    this.#vyplnPredpovedi();
    this.#vyplnZaver();
    if (posun !== undefined) this.prvek.closest(".stranka").scrollTop = posun;
  }

  // --- Stav povodí -----------------------------------------------------------------------

  #kartaStavu() {
    const podleStavu = {};
    for (const p of this.prvky) (podleStavu[p.properties.stav] ??= []).push(p);
    const pocet = (kod) => podleStavu[kod]?.length ?? 0;
    const vaznych = VAZNE.reduce((n, kod) => n + pocet(kod), 0);

    const naStanicich = f.pocet(vaznych, ["stanici", "stanicích", "stanicích"], ["station", "stations"]);
    const hlavni = vaznych
      ? t(`Na ${naStanicich} voda dosáhla stupně povodňové aktivity.`, `At ${naStanicich} the water has reached a flood level.`)
      : t("Na žádné stanici voda nedosáhla stupně povodňové aktivity.", "No station has reached a flood level.");
    const sucho = pocet("sucho");
    const vSuchu = f.pocet(sucho, ["stanice", "stanice", "stanic"], ["station is", "stations are"]);
    const vetaSucho = !sucho ? t("Sucho nehlásí žádná stanice.", "No station is in drought.")
      : t(`V suchu ${sucho >= 2 && sucho <= 4 ? "jsou" : "je"} ${vSuchu}.`, `${vSuchu} in drought.`);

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
      return `<p class="cerstvost">${ikona("varovani")}<span>${t("V databázi zatím nejsou žádná měření.",
        "There are no measurements in the database yet.")}</span></p>`;
    }
    const stare = Date.now() - new Date(info.posledni_mereni).getTime() > STARA_DATA;
    const predpoved = info.posledni_predpoved
      ? ` · ${t("poslední předpověď ČHMÚ", "latest CHMI forecast")} ${f.denACas(info.posledni_predpoved)}` : "";
    return `<p class="cerstvost${stare ? " stare" : ""}">${ikona("cas")}<span>${t("Poslední měření", "Last measurement")}
      ${f.denACas(info.posledni_mereni)} (${f.predChvili(info.posledni_mereni)})${stare
        ? t(" – data nejsou průběžně aktualizována", " – data are not being updated continuously") : ""}${predpoved}</span></p>`;
  }

  // --- Kde voda stoupá -------------------------------------------------------------------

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
      obsah = `<p class="veta">${t("Nikde voda výrazně nestoupá: za poslední 3 hodiny nikde o víc než 15 cm.",
        "The water is not rising significantly anywhere: nowhere by more than 15 cm in the last 3 hours.")}</p>
        ${nejvic ? `<p class="popis">${t("Nejvíc stoupá", "Rising most")}: <button type="button" class="stanice-cip"
          data-stanice="${f.bezpecne(nejvic.id)}" style="${stylBarvy(nejvic.properties.stav)}">${f.bezpecne(nejvic.properties.nazev)}
          <small>${f.znamenko(nejvic.properties.zmena_3h, "H")} cm</small></button></p>` : ""}`;
    }
    return `
      <section class="karta karta-stoupani" aria-label="${t("Kde voda stoupá", "Where the water is rising")}">
        <div class="karta-hlava">${ikona("stoupa")}<h3>${t("Kde voda stoupá", "Where the water is rising")}</h3></div>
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

  // --- Předpovědi ČHMÚ -------------------------------------------------------------------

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
    // platí jen běh, který ještě neskončil před posledním měřením stanice (jako v detailu)
    const platne = this.predpovedi.filter((p) => {
      const stanice = podleId.get(p.stanice);
      const posledni = stanice?.properties.cas ?? this.info?.posledni_mereni;
      return stanice && p.nejvyssi && (!posledni || p.konec >= posledni);
    });
    if (!platne.length) {
      misto.innerHTML = `<p class="prazdna-karta">${t("V databázi teď nejsou platné předpovědi ČHMÚ.",
        "There are no valid CHMI forecasts in the database right now.")}</p>`;
      return;
    }
    const vazne = platne.filter((p) => VAZNE.includes(p.nejvyssi.stav))
      .sort((a, b) => PORADI.indexOf(a.nejvyssi.stav) - PORADI.indexOf(b.nejvyssi.stav) || a.nejvyssi.cas.localeCompare(b.nejvyssi.cas));
    const sucho = platne.filter((p) => p.nejvyssi.stav === "sucho");
    const konec = platne.reduce((max, p) => (p.konec > max ? p.konec : max), "");

    const naStanicich = f.pocet(vazne.length, ["stanici", "stanicích", "stanicích"], ["station", "stations"]);
    const veta = vazne.length
      ? t(`Podle předpovědí dosáhne voda stupně povodňové aktivity na ${naStanicich}.`,
        `According to the forecasts, the water will reach a flood level at ${naStanicich}.`)
      : t("Podle předpovědí voda nikde nedosáhne stupně povodňové aktivity.",
        "According to the forecasts, the water will not reach a flood level anywhere.");
    const radky = vazne.map((p) => {
      const n = p.nejvyssi;
      return this.#radek(podleId.get(p.stanice), `${f.cislo(n.hodnota, p.velicina)} ${f.jednotka(p.jednotka)}`,
        f.denACas(n.cas), n.stav, t(`nejvýš ${stav(n.stav).nazev}`, `up to ${stav(n.stav).nazev}`));
    }).join("");
    misto.innerHTML = `
      <p class="veta">${veta}</p>
      ${radky ? `<ul class="seznam">${radky}</ul>` : ""}
      ${sucho.length ? `<div class="skupina-cipu"><p class="popis">${t("V suchu podle předpovědi zůstane", "Staying in drought according to the forecast")}:</p>
        <div class="cipy-stanic">${sucho.map((p) => this.#cip(podleId.get(p.stanice), "sucho")).join("")}</div></div>` : ""}
      <p class="popis t-body-sm">${t(`Předpovědních stanic: ${platne.length}. Předpovědi sahají do ${f.denACas(konec)}. U stanice
        je nejvyšší předpovězená hodnota a stupeň, kterého by podle limitů stanice dosáhla.`,
      `Forecast stations: ${platne.length}. The forecasts run until ${f.denACas(konec)}. Each station shows the highest
        forecast value and the flood level it would reach under the station limits.`)}</p>`;
    if (stranka && posun !== undefined) stranka.scrollTop = posun;
  }

  // --- Bohumín ---------------------------------------------------------------------------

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
      karta.hidden = true;                      // Bohumín v databázi není nebo nejde načíst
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
      <div class="graf-obal"><canvas role="img" aria-label="${t("Graf posledních dní stanice Bohumín",
      "Chart of the last days at Bohumín")}"></canvas></div>
      <div class="graf-legenda t-body-sm">
        <span><b style="color:var(--md-sys-color-primary)">━</b> ${f.bezpecne(f.nazevVeliciny(velicina))} [${jednotka}]</span>
        ${platna ? `<span><b style="color:var(--md-sys-color-tertiary)">╍</b> ${t(`předpověď ČHMÚ od ${f.denACas(predpoved.pocatek)}`,
        `CHMI forecast from ${f.denACas(predpoved.pocatek)}`)}</span>` : ""}
      </div>
      <button type="button" class="btn btn-tonal btn-sm ripple focus-ring-outer odkaz-tlacitko" data-stanice="${f.bezpecne(prvek.id)}">
        ${ikona("mapa")}${t("Otevřít stanici na mapě", "Open the station on the map")}</button>`;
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
