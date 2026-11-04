// Detail stanice v panelu: aktuální stav, graf s předpovědí a limity, charakteristiky,
// měrná křivka, přesnost předpovědí a údaje o stanici. Data z API (api.js); pomalejší
// části (křivka, přesnost) se načtou, až je uživatel rozbalí.

import { api, ChybaApi } from "./api.js";
import * as f from "./format.js";
import { GrafRady, grafKrivky, grafMesicnich, grafPresnosti } from "./graf.js";
import { ikona } from "./ikony.js";
import { jazyk, t } from "./jazyk.js";
import { TENDENCE, stav, stylBarvy } from "./stavy.js";

// Období grafu: kolik dní před posledním měřením. „vse“ = od první hodnoty veličiny.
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
  puvodni: t("jak bylo měřeno (obvykle 10 minut)", "as measured (usually 10 minutes)"),
  hodina: t("hodinové průměry", "hourly means"),
  den: t("denní průměry", "daily means"),
  mesic: t("měsíční průměry", "monthly means"),
})[krok] ?? krok;
const SIPKA = ikona("dolu").replace('class="ikona"', 'class="ikona sipka"');
// řádky tabulky limitů: kód, stav, jehož barvou se kreslí tečka (Q50 jako extrémní povodeň)
const LIMITY = [["sucho", "sucho"], ["spa1", "spa1"], ["spa2", "spa2"], ["spa3", "spa3"], ["q50", "extremni"]];
const nazevLimitu = (kod) => (kod === "q50" ? t("Úroveň Q50", "Q50 level") : stav(kod).nazev);

export class Detail {
  // priZmene(nastaveni): zapsat do adresy; priChybe(text): snackbar; priRozsireni(): široký panel;
  // priAnalyze(id): záložka Analýza s touto stanicí; popisZpet(): kam vede šipka zpět (seznam,
  // nebo záložka, ze které se stanice otevřela)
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
    this.chyba = null;                       // proč se stanice nenačetla (po změně jazyka se vypíše znovu)
    this.nastaveni = { ...VYCHOZI };
    this.grafy = [];
    this.prerusit = null;                    // AbortController běžícího načítání
    this.prerusitGraf = null;
  }

  async otevri(id, nastaveni = {}) {
    const stejna = id === this.id && this.detail;
    this.nastaveni = { ...VYCHOZI, ...nastaveni };
    if (stejna) {                            // jen jiné období nebo veličina: stačí graf
      this.#doplnVelicinu();
      this.#nastavOvladani();
      await this.#nactiGraf();
      return;
    }
    this.#uklid();
    this.id = id;
    this.detail = null;                      // údaje předchozí stanice už neplatí
    this.chyba = null;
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
    this.#nactiPredpovedStavu(signal);
    await this.#nactiGraf();
  }

  // Veličina z adresy, kterou stanice nemá (nebo žádná): ta, podle které se vyhlašují SPA,
  // jinak první, kterou stanice má.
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

  // Popisek šipky zpět, když se detail nevykresluje znovu (návrat na Mapu na tutéž stanici)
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

  // Po změně jazyka: celý detail znovu z už načtených údajů, graf se načte znovu. Rozbalené
  // karty (křivka, přesnost) zůstanou rozbalené a posun panelu zůstane, kde byl.
  async preloz() {
    if (this.id && this.chyba) { this.#zobrazChybu(); return; }
    if (!this.id || !this.detail) return;           // detail se ještě načítá: vypíše se už v novém jazyce
    // detail má po překladu stejné části ve stejném pořadí, rozbalené jdou poznat podle pořadí
    const rozbalene = [...this.prvek.querySelectorAll("details")].map((d) => d.open);
    const pohled = this.prvek.closest(".pohled");
    const posun = pohled?.scrollTop;
    this.#vykresli();
    this.prvek.querySelectorAll("details").forEach((d, i) => { if (rozbalene[i]) d.open = true; });
    if (pohled && posun !== undefined) pohled.scrollTop = posun;
    this.#nactiPredpovedStavu();
    await this.#nactiGraf();
  }

  // Obnova aktuálních hodnot bez překreslení celého panelu (automatická obnova dat).
  async obnov() {
    if (!this.id || !this.detail) return;
    const id = this.id;
    try {
      const novy = await api.detail(id);
      // mezitím mohl uživatel otevřít jinou stanici: tu by staré údaje přepsaly
      if (id !== this.id || novy.aktualni.cas === this.detail.aktualni.cas) return;
      this.detail = novy;
      const stary = this.prvek.querySelector(".hrdina");
      const novyHrdina = htmlNaPrvek(this.#hrdina());
      // řádek s předpovědí zůstane, než se načte nový, jinak by karta na chvíli poskočila
      novyHrdina.querySelector(".predpoved-stavu").innerHTML = stary?.querySelector(".predpoved-stavu")?.innerHTML ?? "";
      stary?.replaceWith(novyHrdina);
      this.#nactiPredpovedStavu();
      if (!this.nastaveni.od && !this.nastaveni.do) await this.#nactiGraf();
    } catch { /* obnova v pozadí: chybu ukáže až další akce uživatele */ }
  }

  #uklid() {
    this.prerusit?.abort();
    this.prerusitGraf?.abort();
    for (const graf of this.grafy) graf.znic();
    this.grafy = [];
    this.grafRady = null;
  }

  // --- Vykreslení ----------------------------------------------------------------

  #vykresli() {
    const d = this.detail;
    for (const graf of this.grafy) graf.znic();
    this.grafy = [];
    this.grafRady = null;                    // zničený s ostatními; nový graf patří na nové plátno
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
      ${d.merna_krivka ? this.#kartaKrivky() : ""}
      ${d.predpovedi.H || d.predpovedi.Q ? this.#kartaPresnosti() : ""}
      ${this.#kartaInformaci()}
      <p class="zdroj">${t(`Zdroj dat: Český hydrometeorologický ústav (ČHMÚ), otevřená data, licence CC BY 4.0.
        Provozní data nejsou ověřená; ověřená data přicházejí se zpožděním až v sekci historical.`,
        `Data source: Czech Hydrometeorological Institute (CHMI), open data, licence CC BY 4.0. Operational data
        are not verified; verified data arrive later, in the historical section.`)}</p>`;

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
      return { cislo: f.cislo(a[velicina], velicina), jednotka: f.jednotka(jednotka) };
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
            <span class="co">${f.nazevVeliciny(hlavni)}</span></div>
          ${vedlejsi.map((v) => { const x = hodnota(v); return `<div class="velka-hodnota mala-hodnota">
            <span class="cislo">${x.cislo}<small>${x.jednotka}</small></span><span class="co">${f.nazevVeliciny(v)}</span></div>`; }).join("")}
        </div>
        <div class="hrdina-radek">
          ${tendence ? `<span class="tendence">${ikona(tendence.ikona)}${f.bezpecne(tendence.nazev)}
             <span class="cisla">(${f.znamenko(a.zmena_3h, "H")} cm ${t("za 3 h", "in 3 h")})</span></span>` : ""}
          <span class="casove-razitko">${ikona("cas")}${f.denACas(a.cas)}
             <span>(${f.predChvili(a.cas)})</span></span>
        </div>`;
    } else {
      const posledni = Object.entries(a.posledni ?? {}).filter(([, p]) => p).map(([v, p]) =>
        `${f.nazevVeliciny(v)} ${f.cislo(p.hodnota, v)} ${v === "Q" ? "m³/s" : v === "T" ? "°C" : "cm"} (${f.denACas(p.cas)})`);
      obsah = `<p class="popis">${t("Stanice teď neposílá data", "The station is not sending data now")}${posledni.length
        ? `. ${t("Poslední hodnoty", "Last values")}: ${posledni.join(", ")}.` : "."}</p>`;
    }
    return `
      <section class="hrdina" style="${stylBarvy(a.stav)}" aria-label="${t("Aktuální stav", "Current status")}">
        <div class="hrdina-radek">
          <span class="stav-cip"><span class="stav-tecka ${a.stav}" style="${stylBarvy(a.stav)}"></span>${f.bezpecne(s.nazev)}</span>
          ${d.spa_podle ? `<span class="t-body-sm" style="color:var(--md-sys-color-on-surface-variant)">
            ${d.spa_podle === "H" ? t("stupně povodňové aktivity podle vodního stavu", "flood levels based on water level")
                                  : t("stupně povodňové aktivity podle průtoku", "flood levels based on discharge")}</span>` : ""}
        </div>
        ${obsah}
        <div class="predpoved-stavu"></div>
      </section>`;
  }

  // Předpověď ČHMÚ pro veličinu, podle které se vyhlašují SPA: nejvyšší hodnota a stav.
  async #nactiPredpovedStavu(signal) {
    const d = this.detail;
    const velicina = d.spa_podle && d.predpovedi[d.spa_podle] ? d.spa_podle : d.predpovedi.H ? "H" : null;
    if (!velicina) return;
    const id = this.id;
    let p;
    try { p = await api.predpoved(id, velicina, signal); } catch { return; }
    const misto = this.prvek.querySelector(".predpoved-stavu");
    if (id !== this.id || !misto || !p.nejvyssi) return;
    const konec = p.body.length ? p.body[p.body.length - 1].cas : null;
    const stara = konec && d.aktualni.cas && konec < d.aktualni.cas;
    if (stara) {
      misto.innerHTML = `<div class="upozorneni">${ikona("predpoved")}
        <p>${t(`Poslední předpověď ČHMÚ (od ${f.denACas(p.pocatek)}) už skončila, novější v databázi není.`,
               `The last CHMI forecast (from ${f.denACas(p.pocatek)}) has already ended; there is no newer one in the database.`)}</p></div>`;
      return;
    }
    const n = p.nejvyssi;
    const vazne = ["spa1", "spa2", "spa3", "extremni"].includes(n.stav);
    const hodnota = `<strong class="cisla">${f.cislo(n.hodnota, velicina)} ${f.jednotka(p.jednotka)}</strong>`;
    const stavText = n.stav ? ` – ${f.bezpecne(prvniMalym(stav(n.stav).nazev))}` : "";
    misto.innerHTML = `
      <div class="upozorneni${vazne ? " vazne" : ""}" style="${n.stav ? stylBarvy(n.stav) : ""}">
        ${ikona(vazne ? "varovani" : "predpoved")}
        <p>${t(`Předpověď ČHMÚ od ${f.denACas(p.pocatek)}: nejvýš ${hodnota} ${f.denACas(n.cas)}`,
               `CHMI forecast from ${f.denACas(p.pocatek)}: highest ${hodnota} on ${f.denACas(n.cas)}`)}${stavText}.</p>
      </div>`;
  }

  #kartaGrafu() {
    const d = this.detail;
    if (!d.veliciny.length) {
      return `<section class="karta karta-grafu" aria-label="${t("Graf", "Chart")}"><div class="upozorneni">${ikona("info")}
        <p>${t("Stanice v databázi nemá žádná měření vodního stavu, průtoku ani teploty.",
               "The station has no measurements of water level, discharge or temperature in the database.")}</p></div></section>`;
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
            <label>${t("od", "from")} <input type="date" data-pole="od"></label>
            <label>${t("do", "to")} <input type="date" data-pole="do"></label>
            <button type="button" class="btn btn-tonal btn-xs ripple focus-ring-outer" data-akce="pouzit">${t("Zobrazit", "Show")}</button>
          </div>
          <div class="radek-cipu" role="group" aria-label="${t("Co zobrazit", "What to show")}">
            <button type="button" class="cip" data-volba="predpoved">${ikona("predpoved")}${t("Předpověď", "Forecast")}</button>
            <button type="button" class="cip" data-volba="starsi">${t("Starší předpovědi", "Older forecasts")}</button>
            <button type="button" class="cip" data-volba="limity">${t("Limity", "Limits")}</button>
            <button type="button" class="cip" data-volba="osa">${t("Osa s limity", "Axis with limits")}</button>
            <button type="button" class="cip" data-volba="normal">${t("Dlouhodobé průtoky", "Long-term discharges")}</button>
          </div>
        </div>
        <div class="graf-obal"><canvas role="img" aria-label="${t("Graf časové řady", "Time series chart")}"></canvas></div>
        <div class="graf-legenda t-body-sm"></div>
        <div class="graf-pata">
          <span class="graf-popis"></span>
          <span class="export" role="group" aria-label="${t("Stáhnout zobrazená data", "Download the displayed data")}">${ikona("stahnout")}
            <a class="btn btn-tonal btn-xs ripple focus-ring-outer" data-format="csv" download
               title="${t("CSV: čárka a desetinná tečka, kódování UTF-8; pro programy",
                          "CSV: comma separator and decimal point, UTF-8 encoding; for programs")}">CSV</a>
            <a class="btn btn-tonal btn-xs ripple focus-ring-outer" data-format="xlsx" download
               title="${t("Excel: čísla a časy rovnou jako v Excelu", "Excel: numbers and times ready to use in Excel")}">Excel</a>
          </span>
        </div>
      </section>`;
  }

  #napojOvladaniGrafu() {
    const karta = this.prvek.querySelector(".karta-grafu");
    if (!karta.querySelector("canvas")) return;                 // stanice bez měření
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
        if (!od || !doDne || od > doDne) {
          this.priChybe(t("Zadej začátek i konec období, začátek dřív než konec.",
                          "Enter both the start and the end of the period, the start before the end."));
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
    this.priZmene(this.nastaveni);
    this.#nastavOvladani();
    this.#nactiGraf();
  }

  // Tlačítka podle nastavení; volby, které pro veličinu nebo období nedávají smysl, vypne.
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
    const kratke = n.obdobi !== "vlastni" && (OBDOBI[n.obdobi]?.dni ?? 99999) <= 30;
    const povolene = {
      predpoved: maPredpoved,
      starsi: maPredpoved && kratke,
      limity: maLimity,
      osa: maLimity && n.limity,
      normal: n.velicina === "Q" && !!d.charakteristiky?.mesicni?.length,
    };
    for (const b of karta.querySelectorAll("[data-volba]")) {
      const volba = b.dataset.volba;
      b.disabled = !povolene[volba];
      b.classList.toggle("skryte", !povolene[volba] && !(volba === "osa" && maLimity));
      b.setAttribute("aria-pressed", String(povolene[volba] && !!n[volba]));
    }
  }

  async #nactiGraf() {
    const karta = this.prvek.querySelector(".karta-grafu");
    if (!karta?.querySelector("canvas")) return;
    this.prerusitGraf?.abort();
    this.prerusitGraf = new AbortController();
    const signal = this.prerusitGraf.signal;
    const n = this.nastaveni;
    const d = this.detail;
    const obal = karta.querySelector(".graf-obal");
    obal.querySelector(".nacitani-blok")?.remove();
    obal.insertAdjacentHTML("beforeend", '<div class="nacitani-blok"><div class="nacitani"></div></div>');

    const parametry = { velicina: n.velicina };
    if (n.obdobi === "vlastni" && n.od && n.do) {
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

    const maPredpoved = ["H", "Q"].includes(n.velicina) && !!d.predpovedi[n.velicina];
    try {
      const [rada, predpoved] = await Promise.all([
        api.rada(this.id, parametry, signal),
        maPredpoved && n.predpoved ? api.predpoved(this.id, n.velicina, signal) : null,
      ]);
      let behy = null;
      if (maPredpoved && n.starsi && rada.od) {
        behy = (await api.behy(this.id, { velicina: n.velicina, od: rada.od, do: rada.do, pocet: 40 }, signal)).behy;
        if (predpoved) behy = behy.filter((b) => b.pocatek !== predpoved.pocatek);
      }
      this.okno = { od: rada.od, do: rada.do };
      for (const odkaz of karta.querySelectorAll("[data-format]")) {
        odkaz.href = api.exportUrl(this.id, { velicina: n.velicina, od: rada.od, do: rada.do, format: odkaz.dataset.format,
                                              jazyk: jazyk() });
      }
      this.#zobrazGraf(rada, predpoved, behy);
    } catch (chyba) {
      if (chyba.name === "AbortError") return;
      this.priChybe(chyba instanceof ChybaApi ? chyba.message : t("Graf se nepodařilo načíst.", "The chart could not be loaded."));
    } finally {
      if (!signal.aborted) obal.querySelector(".nacitani-blok")?.remove();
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
    // Předpověď, která skončila před posledním měřením, nic nepředpovídá (ukáže ji volba Starší předpovědi).
    // A k oknu, které končí dávno před ní (třeba rok jen s ověřenými daty), nepatří.
    const zacatekPredpovedi = predpoved?.pocatek ? new Date(predpoved.pocatek).getTime() : null;
    const platna = n.predpoved && konecPredpovedi && (!posledniMereni ||
      (konecPredpovedi > posledniMereni && zacatekPredpovedi - posledniMereni < 2 * 864e5));
    // „už skončila“ jen když opravdu skončila před posledním měřením; u dlouhého období (měsíční
    // průměry) se platná předpověď jen nekreslí, 66 hodin by v něm stejně nebylo vidět
    const posledniHodnota = d.veliciny.find((v) => v.velicina === n.velicina)?.do;
    const skoncila = konecPredpovedi && posledniHodnota && konecPredpovedi < new Date(posledniHodnota).getTime();
    const od = rada.od ? new Date(rada.od).getTime() : undefined;
    let doCas = rada.do ? new Date(rada.do).getTime() : undefined;
    if (platna && doCas) doCas = Math.max(doCas, konecPredpovedi);
    this.grafRady.zobraz({
      rada,
      predpoved: platna ? predpoved : null,
      behy,
      limity: d.limity?.[n.velicina],
      normal: d.charakteristiky?.mesicni,
      volby: { ...n, od, do: doCas, osaSLimity: n.osa },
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
      ? `${popisKroku(rada.krok)}; ${t("řady ČHMÚ", "CHMI series")}: ${zdroje}`
      : t("V tomto období nejsou žádná data.", "There are no data in this period.");

    const polozky = [`<span><b style="color:var(--md-sys-color-primary)">━</b> ${f.bezpecne(nazev)} [${jednotka}]</span>`];
    const pocatek = predpoved?.pocatek ? f.denACas(predpoved.pocatek) : "";
    if (platna) polozky.push(`<span><b style="color:var(--md-sys-color-tertiary)">╍</b> ${t(`předpověď ČHMÚ od ${pocatek}`, `CHMI forecast from ${pocatek}`)}</span>`);
    else if (n.predpoved && predpoved?.pocatek && skoncila) {
      polozky.push(`<span>${t(`poslední předpověď ČHMÚ (od ${pocatek}) už skončila`, `the last CHMI forecast (from ${pocatek}) has already ended`)}</span>`);
    }
    if (n.starsi && behy?.length) polozky.push(`<span><b style="color:hsl(from var(--md-sys-color-tertiary) h s l / 45%)">━</b> ${f.pocet(behy.length,
      ["starší předpověď", "starší předpovědi", "starších předpovědí"], ["older forecast", "older forecasts"])}</span>`);
    if (n.normal && n.velicina === "Q" && d.charakteristiky?.mesicni?.length) {
      polozky.push(`<span><b style="color:var(--md-sys-color-secondary)">┄</b> ${t("dlouhodobý průměrný průtok v měsíci",
        "long-term mean discharge of the month")} (${f.bezpecne(d.charakteristiky.mesicni_obdobi ?? "")})</span>`);
    }
    karta.querySelector(".graf-legenda").innerHTML = polozky.join("");
  }

  // --- Charakteristiky --------------------------------------------------------------

  #kartaCharakteristik() {
    const ch = this.detail.charakteristiky;
    if (!ch) return "";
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

    // Q50 v katalogu (limit extrémní povodně) a v souboru N-letých průtoků se u stanic na Odře
    // liší a ČHMÚ neuvádí proč (kvalita-dat, C20): obě čísla na stránce, tak to říct rovnou.
    const q50Katalog = this.detail.limity?.Q?.q50 ?? null;
    const q50Soubor = ch.n_lete.find((r) => r.n === 50)?.q ?? null;
    const q50 = `${f.cislo(q50Katalog, "Q")} m³/s`;
    const jinaQ50 = q50Katalog !== null && q50Soubor !== null && q50Katalog !== q50Soubor
      ? t(` Úroveň Q50 v katalogu stanic, podle které se určuje extrémní povodeň, je ${q50};
          proč se od tabulky liší, ČHMÚ neuvádí.`,
          ` The Q50 level in the station catalogue, which defines an extreme flood, is ${q50};
          CHMI does not say why it differs from the table.`) : "";
    const vyhodnoceno = ch.n_lete_vyhodnoceno ? ` (${t("vyhodnoceno", "evaluated")} ${f.bezpecne(ch.n_lete_vyhodnoceno)})` : "";
    const prutok = t("Průtok [m³/s]", "Discharge [m³/s]");
    const nlete = ch.n_lete.length ? `
      <h4 class="t-title-sm" style="margin:4px 0 0">${t("N-leté průtoky", "N-year discharges")}${vyhodnoceno}</h4>
      <table class="tabulka"><thead><tr><th>${t("Doba opakování", "Return period")}</th><th>${prutok}</th></tr></thead><tbody>
        ${ch.n_lete.map((r) => `<tr class="${q !== null && q >= r.q ? "aktualni-radek" : ""}"><td>${f.pocet(r.n,
          ["rok", "roky", "let"], ["year", "years"])}</td>
          <td>${f.cislo(r.q, "Q")}</td></tr>`).join("")}
      </tbody></table>
      <p class="popis t-body-sm">${t("N-letý průtok je v průměru dosažen nebo překročen jednou za N let.",
        "The N-year discharge is on average reached or exceeded once in N years.")}${jinaQ50}</p>` : "";
    const mdenni = ch.m_denni.length ? `
      <details><summary class="t-label-lg">${SIPKA}${t("M-denní průtoky", "M-day discharges")} (${f.bezpecne(ch.obdobi ?? "")})</summary>
        <table class="tabulka"><thead><tr><th>${t("Dní v roce", "Days a year")}</th><th>${prutok}</th></tr></thead><tbody>
          ${ch.m_denni.map((r) => `<tr><td>${r.m}</td><td>${f.cislo(r.q, "Q")}</td></tr>`).join("")}
        </tbody></table>
        <p class="popis t-body-sm">${t("Průtok, který je v průměru dosažen nebo překročen M dní v roce. Q355 je hranice sucha.",
          "The discharge that is on average reached or exceeded on M days a year. Q355 is the drought threshold.")}</p>
      </details>` : "";
    const obdobi = ch.obdobi ? ` ${f.bezpecne(ch.obdobi)}` : "";
    return `
      <section class="karta karta-charakteristik" aria-label="${t("Charakteristiky", "Characteristics")}">
        <div class="karta-hlava">${ikona("charakteristiky")}<h3>${t("Dlouhodobé charakteristiky", "Long-term characteristics")}</h3></div>
        ${udaje.length ? `<div class="dvojice">${udaje.map(([popis, hodnota]) =>
          `<div class="udaj"><span>${popis}</span><strong>${hodnota}</strong></div>`).join("")}</div>` : ""}
        ${ch.mesicni.length ? `<h4 class="t-title-sm" style="margin:4px 0 0">${t("Průtoky v měsících", "Discharges by month")}
            (${f.bezpecne(ch.mesicni_obdobi ?? "")})</h4>
          <div class="maly-graf"><canvas role="img" aria-label="${t("Dlouhodobé průměrné průtoky v měsících",
            "Long-term mean discharges by month")}"></canvas></div>` : ""}
        ${nlete}${mdenni}
        <p class="popis t-body-sm">${t(`Charakteristiky vyhodnocuje ČHMÚ za referenční období${obdobi}.`,
          `CHMI evaluates the characteristics for the reference period${obdobi}.`)}</p>
      </section>`;
  }

  #kartaKrivky() {
    const k = this.detail.merna_krivka;
    return `
      <section class="karta" aria-label="${t("Měrná křivka", "Rating curve")}">
        <details data-karta="krivka">
          <summary>${ikona("krivka")}<h3>${t("Měrná křivka", "Rating curve")}</h3>${SIPKA}</summary>
          <div class="obsah">
            <p class="popis">${t(`Podle křivky ČHMÚ přepočítává vodní stav na průtok: průtok se neměří, ale počítá.
              Křivka č. ${f.bezpecne(k.cislo)}${k.platnost_od ? `, platná od ${f.datum(k.platnost_od)}` : ""},
              vodní stav ${f.cislo(k.h_od, "H")} až ${f.cislo(k.h_do, "H")} cm.`,
              `CHMI uses the curve to convert water level to discharge: discharge is not measured but calculated.
              Curve No. ${f.bezpecne(k.cislo)}${k.platnost_od ? `, valid from ${f.datum(k.platnost_od)}` : ""},
              water level ${f.cislo(k.h_od, "H")} to ${f.cislo(k.h_do, "H")} cm.`)}</p>
            <div class="maly-graf" style="height:260px"><canvas role="img" aria-label="${t("Měrná křivka", "Rating curve")}"></canvas></div>
          </div>
        </details>
      </section>`;
  }

  #kartaPresnosti() {
    return `
      <section class="karta" aria-label="${t("Přesnost předpovědí", "Forecast accuracy")}">
        <details data-karta="presnost">
          <summary>${ikona("presnost")}<h3>${t("Jak přesné jsou předpovědi", "How accurate are the forecasts")}</h3>${SIPKA}</summary>
          <div class="obsah"><div class="nacitani-blok"><div class="nacitani"></div></div></div>
        </details>
      </section>`;
  }

  #napojKarty() {
    const ch = this.detail.charakteristiky;
    const canvas = this.prvek.querySelector(".karta-charakteristik canvas");
    if (canvas && ch?.mesicni?.length) {
      const mesic = this.detail.aktualni.cas ? new Date(this.detail.aktualni.cas).getMonth() + 1 : null;
      this.grafy.push(grafMesicnich(canvas, ch.mesicni, mesic));
    }
    for (const details of this.prvek.querySelectorAll("details[data-karta]")) {
      details.addEventListener("toggle", () => {
        if (!details.open || details.dataset.nacteno) return;
        details.dataset.nacteno = "1";
        if (details.dataset.karta === "krivka") this.#nactiKrivku(details);
        if (details.dataset.karta === "presnost") this.#nactiPresnost(details);
      });
    }
  }

  async #nactiKrivku(details) {
    try {
      const krivka = await api.krivka(this.id, this.prerusit?.signal);
      if (!krivka.body.length) return;
      this.grafy.push(grafKrivky(details.querySelector("canvas"), krivka, this.detail.aktualni, this.detail.limity?.H));
    } catch (chyba) {
      if (chyba.name !== "AbortError") this.priChybe(t("Měrnou křivku se nepodařilo načíst.", "The rating curve could not be loaded."));
    }
  }

  async #nactiPresnost(details) {
    const obsah = details.querySelector(".obsah");
    const velicina = this.detail.predpovedi.H ? "H" : "Q";
    try {
      const p = await api.presnost(this.id, velicina, this.prerusit?.signal);
      if (!p.predstih.length) {
        obsah.innerHTML = `<p class="popis">${t("Zatím není s čím porovnávat: k předpovědím v databázi chybí naměřené hodnoty.",
          "Nothing to compare yet: the measured values for the forecasts in the database are missing.")}</p>`;
        return;
      }
      const jednotka = f.jednotka(p.jednotka);
      const podle = Object.fromEntries(p.predstih.map((r) => [r.hodin, r]));
      const hodiny = [24, 48].filter((h) => podle[h]?.abs_chyba !== null && podle[h]?.abs_chyba !== undefined);
      const o = (hodnota) => `${t("o", "by")} <strong class="cisla">${f.cislo(hodnota, velicina)} ${jednotka}</strong>`;
      const co = velicina === "H" ? { kdo: "vodní stav", koho: "vodního stavu", en: "water level" }
                                  : { kdo: "průtok", koho: "průtoku", en: "discharge" };
      let vysledek = "";
      if (hodiny.length) {
        vysledek = t(` Předpověď ${co.koho} se od skutečnosti liší v průměru
          ${hodiny.map((h) => `${o(podle[h].abs_chyba)} na ${h} hodin dopředu`).join(" a ")}.`,
          ` The ${co.en} forecast differs from reality on average
          ${hodiny.map((h) => `${o(podle[h].abs_chyba)} ${h} hours ahead`).join(" and ")}.`);
        if (hodiny.every((h) => podle[h].setrvalost !== null)) {
          vysledek += t(` Bez předpovědi, kdyby se jen počítalo s tím, že ${co.kdo} zůstane stejný jako při posledním
            měření, by to bylo ${hodiny.map((h) => o(podle[h].setrvalost)).join(" a ")}.`,
            ` Without a forecast, assuming only that the ${co.en} stays the same as at the last measurement, it would
            differ ${hodiny.map((h) => o(podle[h].setrvalost)).join(" and ")}.`);
        }
      }
      const predpovedi = f.pocet(p.behu, ["předpovědi", "předpovědí", "předpovědí"], ["CHMI forecast", "CHMI forecasts"]);
      const od = f.datum(p.od), doDne = f.datum(p.do);
      obsah.innerHTML = `
        <p class="popis">${t(`Porovnání ${predpovedi} ČHMÚ z databáze (${od} až ${doDne}) s tím, co se pak opravdu naměřilo.`,
          `Comparison of ${predpovedi} from the database (${od} to ${doDne}) with what was actually measured
          afterwards.`)}${vysledek}</p>
        <div class="maly-graf" style="height:240px"><canvas role="img"
          aria-label="${t("Průměrná odchylka předpovědí podle toho, na kolik hodin dopředu předpovídají",
                          "Mean forecast error by how many hours ahead the forecast is")}"></canvas></div>
        <div class="graf-legenda t-body-sm">
          <span><b style="color:var(--md-sys-color-tertiary)">━</b> ${t("předpověď ČHMÚ", "CHMI forecast")}</span>
          <span><b style="color:var(--md-sys-color-outline)">╍</b> ${t("bez předpovědi: platí poslední měření",
            "no forecast: the last measurement stays")}</span>
        </div>
        <p class="popis t-body-sm">${t(`Čím níž čára, tím přesnější odhad: předpověď pomáhá tam, kde je plná čára pod
          čárkovanou. Výsledek platí jen pro období v databázi; když se ${co.kdo} dlouho skoro nemění, vychází dobře
          i odhad bez předpovědi. Odchylka je průměrný rozdíl mezi odhadem a skutečností, ať byl odhad vyšší, nebo
          nižší (průměrná absolutní chyba).`,
          `The lower the line, the more accurate the estimate: the forecast helps where the solid line is below the dashed
          one. The result applies only to the period in the database; when the ${co.en} hardly changes for a long time,
          even the estimate without a forecast comes out well. The error is the mean difference between the estimate and
          reality, whether the estimate was higher or lower (mean absolute error).`)}</p>`;
      this.grafy.push(grafPresnosti(obsah.querySelector("canvas"), p));
    } catch (chyba) {
      if (chyba.name !== "AbortError") {
        obsah.innerHTML = `<p class="popis">${t("Přesnost se nepodařilo spočítat", "The accuracy could not be calculated")}
          (${f.bezpecne(chyba.message)}).</p>`;
      }
    }
  }

  // --- Údaje o stanici ------------------------------------------------------------

  #kartaInformaci() {
    const d = this.detail;
    const lim = d.limity ?? {};
    const radkyLimitu = LIMITY.filter(([kod]) => lim.H?.[kod] != null || lim.Q?.[kod] != null).map(([kod, barvou]) => `
      <tr><td><span class="stav-tecka" style="${stylBarvy(barvou)}"></span> ${f.bezpecne(nazevLimitu(kod))}</td>
        <td>${f.cislo(lim.H?.[kod], "H")}</td><td>${f.cislo(lim.Q?.[kod], "Q")}</td></tr>`).join("");
    const udaje = [
      [t("Číslo stanice ČHMÚ", "CHMI station number"), f.bezpecne(d.dbc)],
      [t("Identifikátor WIGOS", "WIGOS identifier"), f.bezpecne(d.id)],
      [t("Povodí II. řádu", "2nd-order basin"), `${f.bezpecne(d.povodi ?? "–")} ${f.bezpecne(d.povodi ? f.nazevPovodi(d.povodi, d.povodi_nazev) : "")}`],
      [t("Povodí IV. řádu", "4th-order basin"), f.bezpecne(d.hlgp4 ?? "–")],
      [t("Plocha povodí", "Basin area"), d.plocha_povodi_km2 ? `${f.cislo(d.plocha_povodi_km2)} km²` : "–"],
      [t("Souřadnice", "Coordinates"), d.lat !== null ? `${d.lat.toFixed(5)}, ${d.lon.toFixed(5)}` : "–"],
      [t("Katalog stanic", "Station catalogue"), f.denACas(d.katalog)],
    ];
    const rady = d.rady.map((r) => {
      const nazev = f.nazevUkazatele(r.ukazatel, r.nazev);
      return `<tr><td title="${f.bezpecne(nazev)}">${f.bezpecne(r.ukazatel)}
        <span class="t-body-sm" style="color:var(--md-sys-color-on-surface-variant)">${f.bezpecne(nazev)}</span></td>
        <td>${f.datum(r.od)} – ${f.datum(r.do)}</td><td>${r.overeno ? t("ověřená", "verified") : t("provozní", "operational")}</td></tr>`;
    }).join("");
    const podle = d.spa_podle === "Q" ? t("průtoku", "discharge") : t("vodního stavu", "water level");
    return `
      <section class="karta" aria-label="${t("Údaje o stanici", "Station details")}">
        <div class="karta-hlava">${ikona("info")}<h3>${t("Údaje o stanici", "Station details")}</h3></div>
        ${radkyLimitu ? `<table class="tabulka"><thead><tr><th>Limit</th><th>${t("Vodní stav [cm]", "Water level [cm]")}</th>
          <th>${t("Průtok [m³/s]", "Discharge [m³/s]")}</th></tr></thead>
          <tbody>${radkyLimitu}</tbody></table>
          <p class="popis t-body-sm">${t(`Stupně povodňové aktivity se vyhlašují podle ${podle}.
            Úroveň Q50 je stav nebo průtok padesátileté vody; od ní je 3. SPA extrémní povodní.`,
            `Flood levels are declared based on ${podle}. The Q50 level is the water level or discharge of the 50-year
            flood; from it on, flood level 3 is an extreme flood.`)}</p>`
          : `<p class="popis">${t("ČHMÚ pro stanici neuvádí žádné limity.", "CHMI gives no limits for this station.")}</p>`}
        <div class="dvojice">${udaje.map(([p, h]) => `<div class="udaj"><span>${p}</span><strong>${h}</strong></div>`).join("")}</div>
        <details><summary class="t-label-lg">${SIPKA}${t("Řady v databázi", "Series in the database")} (${d.rady.length})</summary>
          <table class="tabulka"><thead><tr><th>${t("Ukazatel", "Indicator")}</th><th>${t("Období", "Period")}</th>
            <th>Data</th></tr></thead><tbody>${rady}</tbody></table>
        </details>
      </section>`;
  }
}

// Kolik dní v roce je průtok v průměru překročen: lineárně mezi M-denními průtoky.
export function dnyPrekroceni(q, mDenni) {
  const body = [...mDenni].filter((r) => r.q !== null).sort((a, b) => a.m - b.m);   // průtok s M klesá
  if (!body.length) return null;
  const dni = (n) => t(`${n} dní v roce`, `${n} days a year`);
  if (q > body[0].q) return `${t("méně než", "less than")} ${dni(body[0].m)}`;
  if (q < body[body.length - 1].q) return `${t("více než", "more than")} ${dni(body[body.length - 1].m)}`;
  for (let i = 1; i < body.length; i++) {
    const [a, b] = [body[i - 1], body[i]];
    if (q <= a.q && q >= b.q) {
      const m = a.q === b.q ? a.m : a.m + ((a.q - q) / (a.q - b.q)) * (b.m - a.m);
      return `${t("asi", "about")} ${dni(Math.round(m))}`;
    }
  }
  return null;
}

function kostra() {
  return `
    <div class="kostra" style="height:56px"></div>
    <div class="kostra" style="height:180px;border-radius:var(--md-sys-shape-corner-xl)"></div>
    <div class="kostra" style="height:420px;border-radius:var(--md-sys-shape-corner-xl)"></div>`;
}

function chybaHtml(chyba, zpet) {
  const text = chyba.kod === 404 ? t("Tahle stanice v databázi není.", "This station is not in the database.")
                                 : f.bezpecne(chyba.message);
  return `
    <div class="detail-hlava"><button class="icon-btn icon-btn-standard icon-btn-sm ripple focus-ring-outer" type="button"
      data-akce="zpet" title="${zpet}">${ikona("zpet", zpet)}</button><div class="nazev">
      <h2>${t("Stanici nejde zobrazit", "The station cannot be shown")}</h2></div></div>
    <div class="upozorneni">${ikona("chyba")}<p>${text}</p></div>`;
}

// Název stavu doprostřed věty: malé jen první písmeno („normální stav“, „flood level 2“), zkratka SPA zůstane.
export function prvniMalym(text) {
  return text.charAt(0).toLowerCase() + text.slice(1);
}

function htmlNaPrvek(html) {
  const sablona = document.createElement("template");
  sablona.innerHTML = html.trim();
  return sablona.content.firstElementChild;
}

