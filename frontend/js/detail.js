// Detail stanice v panelu: aktuální stav, graf s předpovědí a limity, charakteristiky,
// měrná křivka, přesnost předpovědí a údaje o stanici. Data z API (api.js); pomalejší
// části (křivka, přesnost) se načtou, až je uživatel rozbalí.

import { api, ChybaApi } from "./api.js";
import * as f from "./format.js";
import { GrafRady, grafKrivky, grafMesicnich, grafPresnosti } from "./graf.js";
import { ikona } from "./ikony.js";
import { TENDENCE, stav, stylBarvy } from "./stavy.js";

// Období grafu: kolik dní před posledním měřením. „vse“ = od první hodnoty veličiny.
export const OBDOBI = {
  "3d": { popis: "3 dny", dni: 3 },
  "7d": { popis: "Týden", dni: 7 },
  "30d": { popis: "Měsíc", dni: 30 },
  "1r": { popis: "Rok", dni: 365 },
  "10r": { popis: "10 let", dni: 3653 },
  vse: { popis: "Vše", dni: null },
};

export const VYCHOZI = { velicina: null, obdobi: "7d", od: null, do: null, limity: true, osa: false,
                         predpoved: true, starsi: false, normal: false };

const POPIS_KROKU = { puvodni: "jak bylo měřeno (obvykle 10 minut)", hodina: "hodinové průměry",
                      den: "denní průměry", mesic: "měsíční průměry" };
const SIPKA = ikona("dolu").replace('class="ikona"', 'class="ikona sipka"');
const LIMITY = [["sucho", "Sucho"], ["spa1", "1. SPA – bdělost"], ["spa2", "2. SPA – pohotovost"],
                ["spa3", "3. SPA – ohrožení"], ["q50", "Úroveň Q50"]];

export class Detail {
  // priZmene(nastaveni): zapsat do adresy; priChybe(text): snackbar; priRozsireni(): široký panel
  constructor(prvek, { priZavreni, priZmene, priChybe, priRozsireni }) {
    this.prvek = prvek;
    this.priZavreni = priZavreni;
    this.priZmene = priZmene;
    this.priChybe = priChybe;
    this.priRozsireni = priRozsireni;
    this.id = null;
    this.detail = null;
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
    this.prerusit = new AbortController();
    const signal = this.prerusit.signal;
    this.prvek.innerHTML = kostra();
    try {
      this.detail = await api.detail(id, signal);
    } catch (chyba) {
      if (chyba.name === "AbortError") return;
      this.prvek.innerHTML = chybaHtml(chyba);
      this.prvek.querySelector("[data-akce=zpet]")?.addEventListener("click", () => this.priZavreni());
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
    this.prvek.innerHTML = "";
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
    this.prvek.innerHTML = `
      <div class="detail-hlava">
        <button class="icon-btn icon-btn-standard icon-btn-sm ripple focus-ring-outer" type="button"
                data-akce="zpet" title="Zpět na seznam">${ikona("zpet", "Zpět na seznam")}</button>
        <div class="nazev">
          <h2>${f.bezpecne(d.nazev)}</h2>
          <p>${f.bezpecne(d.tok ?? "tok neuveden")} · ${f.bezpecne(d.povodi_nazev ?? "mimo zájmové území")}</p>
        </div>
        <button class="icon-btn icon-btn-standard icon-btn-sm ripple focus-ring-outer rozsirit" type="button"
                data-akce="rozsirit" title="Rozšířit panel">${ikona("zvetsit", "Rozšířit panel")}</button>
      </div>
      ${this.#hrdina()}
      ${this.#kartaGrafu()}
      ${this.#kartaCharakteristik()}
      ${d.merna_krivka ? this.#kartaKrivky() : ""}
      ${d.predpovedi.H || d.predpovedi.Q ? this.#kartaPresnosti() : ""}
      ${this.#kartaInformaci()}
      <p class="zdroj">Zdroj dat: Český hydrometeorologický ústav (ČHMÚ), otevřená data, licence CC BY 4.0.
        Provozní data nejsou ověřená; ověřená data přicházejí se zpožděním až v sekci historical.</p>`;

    this.prvek.querySelector("[data-akce=zpet]").addEventListener("click", () => this.priZavreni());
    this.prvek.querySelector("[data-akce=rozsirit]").addEventListener("click", () => {
      const siroky = this.priRozsireni();
      const tlacitko = this.prvek.querySelector("[data-akce=rozsirit]");
      tlacitko.innerHTML = ikona(siroky ? "zmensit" : "zvetsit", siroky ? "Zúžit panel" : "Rozšířit panel");
      tlacitko.title = siroky ? "Zúžit panel" : "Rozšířit panel";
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
            <span class="co">${f.NAZVY_VELICIN[hlavni]}</span></div>
          ${vedlejsi.map((v) => { const x = hodnota(v); return `<div class="velka-hodnota mala-hodnota">
            <span class="cislo">${x.cislo}<small>${x.jednotka}</small></span><span class="co">${f.NAZVY_VELICIN[v]}</span></div>`; }).join("")}
        </div>
        <div class="hrdina-radek">
          ${tendence ? `<span class="tendence">${ikona(tendence.ikona)}${f.bezpecne(tendence.nazev)}
             <span class="cisla">(${f.znamenko(a.zmena_3h, "H")} cm za 3 h)</span></span>` : ""}
          <span class="casove-razitko">${ikona("cas")}${f.denACas(a.cas)}
             <span>(${f.predChvili(a.cas)})</span></span>
        </div>`;
    } else {
      const posledni = Object.entries(a.posledni ?? {}).filter(([, p]) => p).map(([v, p]) =>
        `${f.NAZVY_VELICIN[v]} ${f.cislo(p.hodnota, v)} ${v === "Q" ? "m³/s" : v === "T" ? "°C" : "cm"} (${f.denACas(p.cas)})`);
      obsah = `<p class="popis">Stanice teď neposílá data${posledni.length ? `. Poslední hodnoty: ${posledni.join(", ")}.` : "."}</p>`;
    }
    return `
      <section class="hrdina" style="${stylBarvy(a.stav)}" aria-label="Aktuální stav">
        <div class="hrdina-radek">
          <span class="stav-cip"><span class="stav-tecka ${a.stav}" style="${stylBarvy(a.stav)}"></span>${f.bezpecne(s.nazev)}</span>
          ${d.spa_podle ? `<span class="t-body-sm" style="color:var(--md-sys-color-on-surface-variant)">
            stupně povodňové aktivity podle ${d.spa_podle === "H" ? "vodního stavu" : "průtoku"}</span>` : ""}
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
        <p>Poslední předpověď ČHMÚ (od ${f.denACas(p.pocatek)}) už skončila, novější v databázi není.</p></div>`;
      return;
    }
    const n = p.nejvyssi;
    const vazne = ["spa1", "spa2", "spa3", "extremni"].includes(n.stav);
    misto.innerHTML = `
      <div class="upozorneni${vazne ? " vazne" : ""}" style="${n.stav ? stylBarvy(n.stav) : ""}">
        ${ikona(vazne ? "varovani" : "predpoved")}
        <p>Předpověď ČHMÚ od ${f.denACas(p.pocatek)}: nejvýš
          <strong class="cisla">${f.cislo(n.hodnota, velicina)} ${f.jednotka(p.jednotka)}</strong>
          ${f.denACas(n.cas)}${n.stav_nazev ? ` – ${f.bezpecne(prvniMalym(n.stav_nazev))}` : ""}.</p>
      </div>`;
  }

  #kartaGrafu() {
    const d = this.detail;
    if (!d.veliciny.length) {
      return `<section class="karta" aria-label="Graf"><div class="upozorneni">${ikona("info")}
        <p>Stanice v databázi nemá žádná měření vodního stavu, průtoku ani teploty.</p></div></section>`;
    }
    const veliciny = d.veliciny.map((v) => `
      <button type="button" data-velicina="${v.velicina}">${f.bezpecne(v.nazev)}</button>`).join("");
    const obdobi = Object.entries(OBDOBI).map(([kod, o]) =>
      `<button type="button" class="cip" data-obdobi="${kod}">${o.popis}</button>`).join("");
    return `
      <section class="karta" aria-label="Graf">
        <div class="graf-ovladani">
          ${d.veliciny.length ? `<div class="skupina" role="group" aria-label="Veličina">${veliciny}</div>` : ""}
          <div class="radek-cipu" role="group" aria-label="Období">${obdobi}
            <button type="button" class="cip" data-obdobi="vlastni">${ikona("kalendar")}Vlastní</button></div>
          <div class="vlastni-obdobi skryte">
            <label>od <input type="date" data-pole="od"></label>
            <label>do <input type="date" data-pole="do"></label>
            <button type="button" class="btn btn-tonal btn-xs ripple focus-ring-outer" data-akce="pouzit">Zobrazit</button>
          </div>
          <div class="radek-cipu" role="group" aria-label="Co zobrazit">
            <button type="button" class="cip" data-volba="predpoved">${ikona("predpoved")}Předpověď</button>
            <button type="button" class="cip" data-volba="starsi">Starší předpovědi</button>
            <button type="button" class="cip" data-volba="limity">Limity</button>
            <button type="button" class="cip" data-volba="osa">Osa s limity</button>
            <button type="button" class="cip" data-volba="normal">Dlouhodobé průtoky</button>
          </div>
        </div>
        <div class="graf-obal"><canvas role="img" aria-label="Graf časové řady"></canvas></div>
        <div class="graf-legenda t-body-sm"></div>
        <div class="graf-pata">
          <span class="graf-popis"></span>
          <span class="export" role="group" aria-label="Stáhnout zobrazená data">${ikona("stahnout")}
            <a class="btn btn-tonal btn-xs ripple focus-ring-outer" data-format="csv" download
               title="CSV: čárka a desetinná tečka, kódování UTF-8; pro programy">CSV</a>
            <a class="btn btn-tonal btn-xs ripple focus-ring-outer" data-format="xlsx" download
               title="Excel: čísla a časy rovnou jako v Excelu">Excel</a>
          </span>
        </div>
      </section>`;
  }

  #napojOvladaniGrafu() {
    const karta = this.prvek.querySelector('[aria-label="Graf"]');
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
        if (!od || !doDne || od > doDne) { this.priChybe("Zadej začátek i konec období, začátek dřív než konec."); return; }
        this.#zmen({ obdobi: "vlastni", od, do: doDne });
      }
    });
  }

  #predvyplnPole() {
    const karta = this.prvek.querySelector('[aria-label="Graf"]');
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
    const karta = this.prvek.querySelector('[aria-label="Graf"]');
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
    const karta = this.prvek.querySelector('[aria-label="Graf"]');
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
        odkaz.href = api.exportUrl(this.id, { velicina: n.velicina, od: rada.od, do: rada.do, format: odkaz.dataset.format });
      }
      this.#zobrazGraf(rada, predpoved, behy);
    } catch (chyba) {
      if (chyba.name === "AbortError") return;
      this.priChybe(chyba instanceof ChybaApi ? chyba.message : "Graf se nepodařilo načíst.");
    } finally {
      if (!signal.aborted) obal.querySelector(".nacitani-blok")?.remove();
    }
  }

  #zobrazGraf(rada, predpoved, behy) {
    const karta = this.prvek.querySelector('[aria-label="Graf"]');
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
    canvas.setAttribute("aria-label", rada.body.length
      ? `${rada.nazev} od ${f.denACas(rada.od)} do ${f.denACas(rada.do)}, ${f.pocetSlovem(rada.body.length, "bod", "body", "bodů")}`
      : `${rada.nazev}: v tomto období nejsou data`);

    const zdroje = rada.zdroje.map((z) => `${z.ukazatel} (${z.overeno ? "ověřená" : "provozní"}, ${z.bodu})`).join(", ");
    karta.querySelector(".graf-popis").textContent = rada.body.length
      ? `${POPIS_KROKU[rada.krok] ?? rada.krok}; řady ČHMÚ: ${zdroje}`
      : "V tomto období nejsou žádná data.";

    const polozky = [`<span><b style="color:var(--md-sys-color-primary)">━</b> ${f.bezpecne(rada.nazev)} [${jednotka}]</span>`];
    if (platna) polozky.push(`<span><b style="color:var(--md-sys-color-tertiary)">╍</b> předpověď ČHMÚ od ${f.denACas(predpoved.pocatek)}</span>`);
    else if (n.predpoved && predpoved?.pocatek && skoncila) polozky.push(`<span>poslední předpověď ČHMÚ (od ${f.denACas(predpoved.pocatek)}) už skončila</span>`);
    if (n.starsi && behy?.length) polozky.push(`<span><b style="color:hsl(from var(--md-sys-color-tertiary) h s l / 45%)">━</b> ${f.pocetSlovem(behy.length, "starší předpověď", "starší předpovědi", "starších předpovědí")}</span>`);
    if (n.normal && n.velicina === "Q" && d.charakteristiky?.mesicni?.length) polozky.push(`<span><b style="color:var(--md-sys-color-secondary)">┄</b> dlouhodobý průměrný průtok v měsíci (${f.bezpecne(d.charakteristiky.mesicni_obdobi ?? "")})</span>`);
    karta.querySelector(".graf-legenda").innerHTML = polozky.join("");
  }

  // --- Charakteristiky --------------------------------------------------------------

  #kartaCharakteristik() {
    const ch = this.detail.charakteristiky;
    if (!ch) return "";
    const q = this.detail.aktualni.Q;
    const udaje = [];
    if (ch.prumerny_prutok !== null) udaje.push(["Dlouhodobý průměrný průtok", `${f.cislo(ch.prumerny_prutok, "Q")} m³/s`]);
    if (ch.prumerna_srazka !== null) udaje.push(["Průměrná roční srážka na povodí", `${f.cislo(ch.prumerna_srazka)} mm`]);
    const prekroceni = q !== null && ch.m_denni.length ? dnyPrekroceni(q, ch.m_denni) : null;
    if (prekroceni) udaje.push(["Aktuální průtok je v průměru překročen", prekroceni]);

    // Q50 v katalogu (limit extrémní povodně) a v souboru N-letých průtoků se u stanic na Odře
    // liší a ČHMÚ neuvádí proč (kvalita-dat, C20): obě čísla na stránce, tak to říct rovnou.
    const q50Katalog = this.detail.limity?.Q?.q50 ?? null;
    const q50Soubor = ch.n_lete.find((r) => r.n === 50)?.q ?? null;
    const jinaQ50 = q50Katalog !== null && q50Soubor !== null && q50Katalog !== q50Soubor
      ? ` Úroveň Q50 v katalogu stanic, podle které se určuje extrémní povodeň, je ${f.cislo(q50Katalog, "Q")} m³/s;
          proč se od tabulky liší, ČHMÚ neuvádí.` : "";
    const nlete = ch.n_lete.length ? `
      <h4 class="t-title-sm" style="margin:4px 0 0">N-leté průtoky${ch.n_lete_vyhodnoceno ? ` (vyhodnoceno ${f.bezpecne(ch.n_lete_vyhodnoceno)})` : ""}</h4>
      <table class="tabulka"><thead><tr><th>Doba opakování</th><th>Průtok [m³/s]</th></tr></thead><tbody>
        ${ch.n_lete.map((r) => `<tr class="${q !== null && q >= r.q ? "aktualni-radek" : ""}"><td>${f.pocetSlovem(r.n, "rok", "roky", "let")}</td>
          <td>${f.cislo(r.q, "Q")}</td></tr>`).join("")}
      </tbody></table>
      <p class="popis t-body-sm">N-letý průtok je v průměru dosažen nebo překročen jednou za N let.${jinaQ50}</p>` : "";
    const mdenni = ch.m_denni.length ? `
      <details><summary class="t-label-lg">${SIPKA}M-denní průtoky (${f.bezpecne(ch.obdobi ?? "")})</summary>
        <table class="tabulka"><thead><tr><th>Dní v roce</th><th>Průtok [m³/s]</th></tr></thead><tbody>
          ${ch.m_denni.map((r) => `<tr><td>${r.m}</td><td>${f.cislo(r.q, "Q")}</td></tr>`).join("")}
        </tbody></table>
        <p class="popis t-body-sm">Průtok, který je v průměru dosažen nebo překročen M dní v roce. Q355 je hranice sucha.</p>
      </details>` : "";
    return `
      <section class="karta" aria-label="Charakteristiky">
        <div class="karta-hlava">${ikona("charakteristiky")}<h3>Dlouhodobé charakteristiky</h3></div>
        ${udaje.length ? `<div class="dvojice">${udaje.map(([popis, hodnota]) =>
          `<div class="udaj"><span>${popis}</span><strong>${hodnota}</strong></div>`).join("")}</div>` : ""}
        ${ch.mesicni.length ? `<h4 class="t-title-sm" style="margin:4px 0 0">Průtoky v měsících (${f.bezpecne(ch.mesicni_obdobi ?? "")})</h4>
          <div class="maly-graf"><canvas role="img" aria-label="Dlouhodobé průměrné průtoky v měsících"></canvas></div>` : ""}
        ${nlete}${mdenni}
        <p class="popis t-body-sm">Charakteristiky vyhodnocuje ČHMÚ za referenční období${ch.obdobi ? ` ${f.bezpecne(ch.obdobi)}` : ""}.</p>
      </section>`;
  }

  #kartaKrivky() {
    const k = this.detail.merna_krivka;
    return `
      <section class="karta" aria-label="Měrná křivka">
        <details data-karta="krivka">
          <summary>${ikona("krivka")}<h3>Měrná křivka</h3>${SIPKA}</summary>
          <div class="obsah">
            <p class="popis">Podle křivky ČHMÚ přepočítává vodní stav na průtok: průtok se neměří, ale počítá.
              Křivka č. ${f.bezpecne(k.cislo)}${k.platnost_od ? `, platná od ${f.datum(k.platnost_od)}` : ""},
              vodní stav ${f.cislo(k.h_od, "H")} až ${f.cislo(k.h_do, "H")} cm.</p>
            <div class="maly-graf" style="height:260px"><canvas role="img" aria-label="Měrná křivka"></canvas></div>
          </div>
        </details>
      </section>`;
  }

  #kartaPresnosti() {
    return `
      <section class="karta" aria-label="Přesnost předpovědí">
        <details data-karta="presnost">
          <summary>${ikona("presnost")}<h3>Jak přesné jsou předpovědi</h3>${SIPKA}</summary>
          <div class="obsah"><div class="nacitani-blok"><div class="nacitani"></div></div></div>
        </details>
      </section>`;
  }

  #napojKarty() {
    const ch = this.detail.charakteristiky;
    const canvas = this.prvek.querySelector('[aria-label="Charakteristiky"] canvas');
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
      if (chyba.name !== "AbortError") this.priChybe("Měrnou křivku se nepodařilo načíst.");
    }
  }

  async #nactiPresnost(details) {
    const obsah = details.querySelector(".obsah");
    const velicina = this.detail.predpovedi.H ? "H" : "Q";
    try {
      const p = await api.presnost(this.id, velicina, this.prerusit?.signal);
      if (!p.predstih.length) {
        obsah.innerHTML = `<p class="popis">Zatím není s čím porovnávat: k předpovědím v databázi chybí naměřené hodnoty.</p>`;
        return;
      }
      const jednotka = f.jednotka(p.jednotka);
      const podle = Object.fromEntries(p.predstih.map((r) => [r.hodin, r]));
      const hodiny = [24, 48].filter((h) => podle[h]?.abs_chyba !== null && podle[h]?.abs_chyba !== undefined);
      const o = (hodnota) => `o <strong class="cisla">${f.cislo(hodnota, velicina)} ${jednotka}</strong>`;
      const co = velicina === "H" ? { kdo: "vodní stav", koho: "vodního stavu" } : { kdo: "průtok", koho: "průtoku" };
      let vysledek = "";
      if (hodiny.length) {
        vysledek = ` Předpověď ${co.koho} se od skutečnosti liší v průměru
          ${hodiny.map((h) => `${o(podle[h].abs_chyba)} na ${h} hodin dopředu`).join(" a ")}.`;
        if (hodiny.every((h) => podle[h].setrvalost !== null)) {
          vysledek += ` Bez předpovědi, kdyby se jen počítalo s tím, že ${co.kdo} zůstane stejný jako při posledním
            měření, by to bylo ${hodiny.map((h) => o(podle[h].setrvalost)).join(" a ")}.`;
        }
      }
      obsah.innerHTML = `
        <p class="popis">Porovnání ${f.pocetSlovem(p.behu, "předpovědi", "předpovědí", "předpovědí")} ČHMÚ
          z databáze (${f.datum(p.od)} až ${f.datum(p.do)}) s tím, co se pak opravdu naměřilo.${vysledek}</p>
        <div class="maly-graf" style="height:240px"><canvas role="img"
          aria-label="Průměrná odchylka předpovědí podle toho, na kolik hodin dopředu předpovídají"></canvas></div>
        <div class="graf-legenda t-body-sm">
          <span><b style="color:var(--md-sys-color-tertiary)">━</b> předpověď ČHMÚ</span>
          <span><b style="color:var(--md-sys-color-outline)">╍</b> bez předpovědi: platí poslední měření</span>
        </div>
        <p class="popis t-body-sm">Čím níž čára, tím přesnější odhad: předpověď pomáhá tam, kde je plná čára pod
          čárkovanou. Výsledek platí jen pro období v databázi; když se ${co.kdo} dlouho skoro nemění, vychází dobře
          i odhad bez předpovědi. Odchylka je průměrný rozdíl mezi odhadem a skutečností, ať byl odhad vyšší, nebo
          nižší (průměrná absolutní chyba).</p>`;
      this.grafy.push(grafPresnosti(obsah.querySelector("canvas"), p));
    } catch (chyba) {
      if (chyba.name !== "AbortError") obsah.innerHTML = `<p class="popis">Přesnost se nepodařilo spočítat (${f.bezpecne(chyba.message)}).</p>`;
    }
  }

  // --- Údaje o stanici ------------------------------------------------------------

  #kartaInformaci() {
    const d = this.detail;
    const lim = d.limity ?? {};
    const radkyLimitu = LIMITY.filter(([kod]) => lim.H?.[kod] != null || lim.Q?.[kod] != null).map(([kod, nazev]) => `
      <tr><td><span class="stav-tecka" style="${stylBarvy(kod === "q50" ? "extremni" : kod)}"></span> ${nazev}</td>
        <td>${f.cislo(lim.H?.[kod], "H")}</td><td>${f.cislo(lim.Q?.[kod], "Q")}</td></tr>`).join("");
    const udaje = [
      ["Číslo stanice ČHMÚ", f.bezpecne(d.dbc)],
      ["Identifikátor WIGOS", f.bezpecne(d.id)],
      ["Povodí II. řádu", `${f.bezpecne(d.povodi ?? "–")} ${f.bezpecne(d.povodi_nazev ?? "")}`],
      ["Povodí IV. řádu", f.bezpecne(d.hlgp4 ?? "–")],
      ["Plocha povodí", d.plocha_povodi_km2 ? `${f.cislo(d.plocha_povodi_km2)} km²` : "–"],
      ["Souřadnice", d.lat !== null ? `${d.lat.toFixed(5)}, ${d.lon.toFixed(5)}` : "–"],
      ["Katalog stanic", f.denACas(d.katalog)],
    ];
    const rady = d.rady.map((r) => `<tr><td title="${f.bezpecne(r.nazev)}">${f.bezpecne(r.ukazatel)}
        <span class="t-body-sm" style="color:var(--md-sys-color-on-surface-variant)">${f.bezpecne(r.nazev)}</span></td>
        <td>${f.datum(r.od)} – ${f.datum(r.do)}</td><td>${r.overeno ? "ověřená" : "provozní"}</td></tr>`).join("");
    return `
      <section class="karta" aria-label="Údaje o stanici">
        <div class="karta-hlava">${ikona("info")}<h3>Údaje o stanici</h3></div>
        ${radkyLimitu ? `<table class="tabulka"><thead><tr><th>Limit</th><th>Vodní stav [cm]</th><th>Průtok [m³/s]</th></tr></thead>
          <tbody>${radkyLimitu}</tbody></table>
          <p class="popis t-body-sm">Stupně povodňové aktivity se vyhlašují podle ${d.spa_podle === "Q" ? "průtoku" : "vodního stavu"}.
            Úroveň Q50 je stav nebo průtok padesátileté vody; od ní je 3. SPA extrémní povodní.</p>`
          : '<p class="popis">ČHMÚ pro stanici neuvádí žádné limity.</p>'}
        <div class="dvojice">${udaje.map(([p, h]) => `<div class="udaj"><span>${p}</span><strong>${h}</strong></div>`).join("")}</div>
        <details><summary class="t-label-lg">${SIPKA}Řady v databázi (${d.rady.length})</summary>
          <table class="tabulka"><thead><tr><th>Ukazatel</th><th>Období</th><th>Data</th></tr></thead><tbody>${rady}</tbody></table>
        </details>
      </section>`;
  }
}

// Kolik dní v roce je průtok v průměru překročen: lineárně mezi M-denními průtoky.
export function dnyPrekroceni(q, mDenni) {
  const body = [...mDenni].filter((r) => r.q !== null).sort((a, b) => a.m - b.m);   // průtok s M klesá
  if (!body.length) return null;
  if (q > body[0].q) return `méně než ${body[0].m} dní v roce`;
  if (q < body[body.length - 1].q) return `více než ${body[body.length - 1].m} dní v roce`;
  for (let i = 1; i < body.length; i++) {
    const [a, b] = [body[i - 1], body[i]];
    if (q <= a.q && q >= b.q) {
      const m = a.q === b.q ? a.m : a.m + ((a.q - q) / (a.q - b.q)) * (b.m - a.m);
      return `asi ${Math.round(m)} dní v roce`;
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

function chybaHtml(chyba) {
  const text = chyba.kod === 404 ? "Tahle stanice v databázi není." : f.bezpecne(chyba.message);
  return `
    <div class="detail-hlava"><button class="icon-btn icon-btn-standard icon-btn-sm ripple focus-ring-outer" type="button"
      data-akce="zpet">${ikona("zpet", "Zpět na seznam")}</button><div class="nazev"><h2>Stanici nejde zobrazit</h2></div></div>
    <div class="upozorneni">${ikona("chyba")}<p>${text}</p></div>`;
}

// Název stavu doprostřed věty: malé jen první písmeno („normální stav“), zkratka SPA zůstane.
export function prvniMalym(text) {
  return text.charAt(0).toLowerCase() + text.slice(1);
}

function htmlNaPrvek(html) {
  const sablona = document.createElement("template");
  sablona.innerHTML = html.trim();
  return sablona.content.firstElementChild;
}

