// Srovnání libovolného počtu stanic v jednom grafu s interaktivní tabulkou hodnot pod ním.

import { api } from "./api.js";
import { formatCasu } from "./casova-osa.js";
import * as f from "./format.js";
import { GrafSrovnani } from "./graf.js";
import { ikona } from "./ikony.js";
import { anglicky, t } from "./jazyk.js";
import { Naseptavac, pripojPole } from "./naseptavac.js";
import { chybaNacteni, skupinaTlacitek } from "./ovladani.js";
import { pojem } from "./pojmy.js";

const HODINA = 36e5;
const DEN = 24 * HODINA;
const POLOMER_ZEME = 6371.0088;   // km
const RAD = Math.PI / 180;
const maHodnotu = (x) => x !== null && x !== undefined;

// vzdálenost po povrchu Země v km (Web Mercator délky zkresluje)
export function vzdalenost([sirkaA, delkaA], [sirkaB, delkaB]) {
  const a = Math.sin(((sirkaA - sirkaB) * RAD) / 2) ** 2
    + Math.cos(sirkaA * RAD) * Math.cos(sirkaB * RAD) * Math.sin(((delkaA - delkaB) * RAD) / 2) ** 2;
  return 2 * POLOMER_ZEME * Math.asin(Math.sqrt(a));
}

// pro delší období se zvyšuje časový krok kvůli přehlednosti grafu
export const OBDOBI_SROVNANI = {
  "30d": { dni: 30, krok: "hodina", nazev: ["posledních 30 dní", "last 30 days"] },
  "90d": { dni: 90, krok: "den", nazev: ["posledních 90 dní", "last 90 days"] },
  "12m": { dni: 365, krok: "den", nazev: ["posledních 12 měsíců", "last 12 months"] },
  "10r": { dni: 3652, krok: "mesic", nazev: ["posledních 10 let (měsíčně)", "last 10 years (monthly)"] },
  vse: { dni: null, krok: "mesic", nazev: ["celé období (měsíčně)", "full period (monthly)"] },
};
// měřítka svislé osy podle veličiny, první je výchozí
export const MERITKA = { Q: ["hodnoty", "procenta", "km2"], H: ["hodnoty", "odchylka"], T: ["hodnoty"] };

const BAREV = 8;
const CAROVANI = [[], [8, 4], [2, 3], [10, 3, 2, 3]];
const POPISKU_V_GRAFU = 4;
const MALE_POKRYTI = 0.8;

// hraniční toky mají v datech ČHMÚ český a v IMGW polský název
const POLSKE_NAZVY = {
  Olše: "Olza", Opava: "Opawa", Osoblaha: "Osobłoga", Bělá: "Biała Głuchołaska", Stěnava: "Ścinawka", Smědá: "Witka",
  "Lužická Nisa": "Nysa Łużycka", Vidnavka: "Widna", "Zlatý potok": "Złoty Potok", Petrůvka: "Piotrówka",
};

// všechny názvy, pod kterými může být řeka v datech ("Olza" -> ["Olše", "Olza"])
export function nazvyReky(tok) {
  const [cesky, polsky] = Object.entries(POLSKE_NAZVY).find((dvojice) => dvojice.includes(tok)) ?? [tok];
  return polsky ? [cesky, polsky] : [cesky];
}

// stanice na řece, nejdřív české podle čísla (roste po proudu), potom polské podle kilometrů od ústí
export function staniceNaRece(prvky, tok) {
  const nazvy = nazvyReky(tok);
  const polska = (p) => p.properties.zdroj === "imgw";
  return prvky.filter((p) => nazvy.includes(p.properties.tok)).sort((a, b) => polska(a) - polska(b)
    || (polska(a) ? (b.properties.km ?? -1) - (a.properties.km ?? -1) : a.properties.dbc.localeCompare(b.properties.dbc)));
}

// 8 barev se opakuje s různým čárkováním, od 33. řady jsou šedé
export function vzhledRady(misto) {
  return misto < BAREV * CAROVANI.length
    ? { barva: `--rada-${(misto % BAREV) + 1}`, carkovani: CAROVANI[Math.floor(misto / BAREV)] }
    : { barva: "--rada-dalsi", carkovani: [] };
}

// stanice si drží barvu i po odebrání jiných, nová dostane nejnižší volné místo
export function pridelMista(mista, stanice) {
  for (const id of [...mista.keys()]) if (!stanice.includes(id)) mista.delete(id);
  const obsazena = new Set(mista.values());
  for (const id of stanice) {
    if (mista.has(id)) continue;
    let misto = 0;
    while (obsazena.has(misto)) misto += 1;
    mista.set(id, misto);
    obsazena.add(misto);
  }
  return mista;
}

// časové okno pro API od posledního dne měření
export function oknoObdobi(obdobi, konec) {
  if (!OBDOBI_SROVNANI[obdobi]) {
    const konecRoku = `${obdobi}-12-31`;
    return { krok: "den", od: `${obdobi}-01-01`, do: konecRoku < konec || konec < `${obdobi}-01-01` ? konecRoku : konec };
  }
  const { dni, krok } = OBDOBI_SROVNANI[obdobi];
  if (!dni) return { krok, od: "1800-01-01", do: konec };
  return { krok, od: new Date(Date.parse(`${konec}T00:00:00Z`) - (dni - 1) * DEN).toISOString().slice(0, 10), do: konec };
}

// společná časová osa všech řad v UTC (začátky hodin, dní nebo měsíců)
export function casovaOsa(krok, prvni, posledni) {
  const osa = [];
  if (krok === "mesic") {
    const d = new Date(prvni);
    for (let cas = Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1); cas <= posledni;) {
      osa.push(cas);
      const dalsi = new Date(cas);
      cas = Date.UTC(dalsi.getUTCFullYear(), dalsi.getUTCMonth() + 1, 1);
    }
    return osa;
  }
  const delka = krok === "hodina" ? HODINA : DEN;
  for (let cas = Math.floor(prvni / delka) * delka; cas <= posledni; cas += delka) osa.push(cas);
  return osa;
}

// body z API na společnou osu, kde stanice neměřila, je null
export function srovnejNaOsu(body, osa) {
  const podleCasu = new Map(body.map((b) => [Date.parse(b.cas), b.hodnota]));
  return osa.map((cas) => podleCasu.get(cas) ?? null);
}

// souhrn řady (min a max jsou pořadí bodů na ose), nebo null, když v období nic nenaměřila
export function souhrnRady(hodnoty) {
  let pocet = 0, soucet = 0, min = -1, max = -1;
  hodnoty.forEach((h, i) => {
    if (h === null) return;
    pocet += 1;
    soucet += h;
    if (min < 0 || h < hodnoty[min]) min = i;
    if (max < 0 || h > hodnoty[max]) max = i;
  });
  return pocet ? { pocet, prumer: soucet / pocet, min, max } : null;
}

// hodnota v měřítku osy: beze změny, v procentech průměru stanice, jako odchylka od něj, nebo na km² povodí
export function vMeritku(hodnota, meritko, { prumer, plocha }) {
  if (!maHodnotu(hodnota)) return null;
  if (meritko === "procenta") return prumer > 0 ? (100 * hodnota) / prumer : null;
  if (meritko === "odchylka") return hodnota - prumer;
  if (meritko === "km2") return plocha ? (1000 * hodnota) / plocha : null;
  return hodnota;
}

export const platneMeritko = (velicina, meritko) => (MERITKA[velicina]?.includes(meritko) ? meritko : "hodnoty");

const nazevMeritka = (meritko, jednotka) => ({
  hodnoty: jednotka,
  procenta: t("% průměru", "% of mean"),
  odchylka: t("odchylka od průměru", "deviation from mean"),
  km2: "l/s/km²",
})[meritko];

function vzorCary(misto) {
  const { barva, carkovani } = vzhledRady(misto);
  return `<svg class="vzor-cary" viewBox="0 0 32 12" aria-hidden="true"><line x1="1.5" y1="6" x2="30.5" y2="6"
    style="stroke: var(${barva})" stroke-dasharray="${carkovani.join(" ")}"/></svg>`;
}

export class Srovnani {
  constructor({ priZmene }) {
    this.priZmene = priZmene;
    this.prvek = document.createElement("section");
    this.prvek.className = "karta karta-srovnani";
    this.stav = null;            // co je potřeba k vykreslení, viz zobraz
    this.klicKarty = null;
    this.odpovedi = new Map();   // klíč dotazu -> body z API, null = načítá se
    this.chyby = new Map();      // klíč dotazu, který selhal -> chyba
    this.mista = new Map();      // stanice -> místo řady (barva a čárkování)
    this.skryte = new Set();
    this.rady = [];              // vykreslené řady i se souhrny
    this.osa = [];
    this.graf = null;
    this.bezi = new Map();       // klíč rozdělaného dotazu -> AbortController

    this.prvek.addEventListener("click", (u) => this.#klik(u));
    this.prvek.addEventListener("change", (u) => {
      if (u.target.matches("[data-pole=obdobi]")) this.priZmene({ obdobi: u.target.value });
      else if (u.target.matches("[data-pole=log]")) this.priZmene({ log: u.target.checked });
    });
    const zvyrazni = (u) => this.graf?.zvyrazni(u.target.closest("tr[data-rada]")?.dataset.rada ?? null);
    for (const udalost of ["mouseover", "focusin"]) this.prvek.addEventListener(udalost, zvyrazni);
    for (const udalost of ["mouseleave", "focusout"]) this.prvek.addEventListener(udalost, () => this.graf?.zvyrazni(null));
  }

  // stav: { prvky, info, stanice (rozebíraná v Analýze), data (odpověď /analyza), jednotka, nastaveni }
  zobraz(stav) {
    this.stav = stav;
    this.skryte.delete(stav.stanice);
    const klic = [stav.stanice, stav.data.velicina, anglicky()].join("|");
    if (klic !== this.klicKarty) {
      this.klicKarty = klic;
      this.chyby.clear();
      this.#vykresliKartu();
    }
    this.#aktualizujOvladani();
    this.#nacti();
  }

  odpoj() {
    this.#zrusDotazy();
    this.graf?.znic();
    this.graf = null;
  }

  // nová měření, předchozí graf zůstane vidět, než přijdou
  async obnov() {
    if (!this.prvek.isConnected) return;
    this.#zrusDotazy();
    this.odpovedi.clear();
    this.chyby.clear();
    await this.#nacti();
  }

  // Co se srovnává

  get #velicina() {
    return this.stav.data.velicina;
  }

  get #meritko() {
    return platneMeritko(this.#velicina, this.stav.nastaveni.meritko);
  }

  get #stanice() {
    return [this.stav.stanice, ...this.stav.nastaveni.srovnani];
  }

  #udaje(id) {
    return this.stav.prvky.find((p) => p.id === id)?.properties ?? { nazev: id, tok: null };
  }

  #nazev(id) {
    return this.#udaje(id).nazev;
  }

  // poslední období končí posledním měřením v DB, u zaniklých stanic jejich posledním dnem
  #okno() {
    const { info, data, nastaveni } = this.stav;
    const posledni = [info?.posledni_mereni, info?.imgw?.posledni_mereni].filter(Boolean).sort().at(-1)?.slice(0, 10) ?? data.do;
    const konec = Date.parse(posledni) - Date.parse(data.do) > 30 * DEN ? data.do : posledni;
    return oknoObdobi(nastaveni.obdobi, konec);
  }

  #klic(id, okno = this.#okno()) {
    return [id, this.#velicina, okno.krok, okno.od, okno.do].join("|");
  }

  // Načítání

  // zruší rozdělané dotazy kromě těch, jejichž klíč je v potrebne
  #zrusDotazy(potrebne = []) {
    for (const [klic, ac] of this.bezi) {
      if (potrebne.includes(klic)) continue;
      ac.abort();
      this.bezi.delete(klic);
      this.odpovedi.delete(klic);
    }
  }

  async #nacti() {
    const okno = this.#okno();
    const klice = this.#stanice.map((id) => [id, this.#klic(id, okno)]);
    // dotazy na stanice, které v grafu zůstávají, necháme doběhnout i při změně měřítka nebo přidání dalších
    this.#zrusDotazy(klice.map(([, klic]) => klic));
    const dotazy = klice.filter(([, klic]) => !this.odpovedi.has(klic) && !this.chyby.has(klic));
    for (const [, klic] of dotazy) {
      this.odpovedi.set(klic, null);
      this.bezi.set(klic, new AbortController());
    }
    this.#vypln();
    const parametry = { velicina: this.#velicina, ...okno };
    await Promise.all(dotazy.map(async ([id, klic]) => {
      const ac = this.bezi.get(klic);
      try {
        const { body } = await api.rada(id, parametry, ac.signal);
        if (ac.signal.aborted) return;
        this.odpovedi.set(klic, body);
      } catch (chyba) {
        if (ac.signal.aborted) return;
        this.odpovedi.delete(klic);
        this.chyby.set(klic, chyba);
      }
      this.bezi.delete(klic);
      this.#vypln();
    }));
  }

  // další pokus o řady, které se nepodařilo načíst
  znovu() {
    if (!this.chyby.size || !this.prvek.isConnected) return;
    this.chyby.clear();
    this.#nacti();
  }

  // Ovládání

  #klik(u) {
    const cil = u.target.closest("button");
    if (!cil) return;
    const { skryj, odeber, meritko, pridej, akce } = cil.dataset;
    if (skryj) {
      if (this.skryte.has(skryj)) this.skryte.delete(skryj); else this.skryte.add(skryj);
      this.#vypln();
    } else if (odeber) {
      this.#odeber([odeber]);
    } else if (meritko) {
      this.priZmene({ meritko });
    } else if (pridej) {
      this.#pridej(this.#nabidka().find((n) => n.kod === pridej)?.stanice ?? []);
    } else if (akce === "zobrazit-vse") {
      this.skryte.clear();
      this.#vypln();
    } else if (akce === "skryt-vse") {
      for (const { id } of this.rady) this.skryte.add(id);
      this.#vypln();
    } else if (akce === "odebrat-vse") {
      this.#odeber(this.stav.nastaveni.srovnani);
    } else if (akce === "odebrat-prazdne") {
      this.#odeber(this.#bezDat());
    } else if (akce === "znovu") {
      this.znovu();
    }
  }

  #pridej(stanice) {
    const pridat = stanice.filter((id) => !this.#stanice.includes(id));
    if (pridat.length) this.priZmene({ srovnani: [...this.stav.nastaveni.srovnani, ...pridat] });
  }

  #odeber(stanice) {
    for (const id of stanice) this.skryte.delete(id);
    this.priZmene({ srovnani: this.stav.nastaveni.srovnani.filter((id) => !stanice.includes(id)) });
  }

  // rychlé přidání: stejný tok, hlavní tok Odry a nejbližší stanice s aktuální veličinou
  #nabidka() {
    const { prvky, stanice } = this.stav;
    const vybrane = this.#stanice;
    const chybi = (seznam) => seznam.map((p) => p.id).filter((id) => !vybrane.includes(id));
    const hlavni = prvky.find((p) => p.id === stanice);
    const reky = [...new Set([hlavni?.properties.tok, "Odra"].filter(Boolean).map((tok) => nazvyReky(tok).join(" / ")))];
    const nabidka = reky.map((reka, i) => ({
      kod: `reka${i}`, nazev: reka, stanice: chybi(staniceNaRece(prvky, reka.split(" / ")[0])),
    }));
    const poloha = (p) => p.geometry?.coordinates.slice(0, 2).reverse();
    if (hlavni && poloha(hlavni)) {
      const [nejblizsi] = prvky.filter((p) => !vybrane.includes(p.id) && poloha(p) && maHodnotu(p.properties[this.#velicina]))
        .map((p) => ({ id: p.id, km: vzdalenost(poloha(hlavni), poloha(p)) })).sort((a, b) => a.km - b.km);
      if (nejblizsi) nabidka.push({ kod: "nejblizsi", nazev: null, stanice: [nejblizsi.id], km: nejblizsi.km });
    }
    return nabidka.filter((n) => n.stanice.length);
  }

  // Vykreslení

  #vykresliKartu() {
    this.graf?.znic();
    this.graf = null;
    this.rady = [];
    const roky = this.stav.data.uplnost.roky.filter((r) => r.dni).map((r) => r.rok).reverse();
    const obdobi = [...Object.entries(OBDOBI_SROVNANI).map(([kod, o]) => [kod, t(...o.nazev)]), ...roky.map((r) => [String(r), String(r)])];
    this.prvek.setAttribute("aria-label", t("Srovnání stanic", "Station comparison"));
    this.prvek.innerHTML = `
      <div class="srovnani-pridani">
        <div class="srovnani-hledani">${ikona("pridat")}
          <input type="search" placeholder="${t("Přidat stanici nebo řeku", "Add a station or river")}" autocomplete="off" spellcheck="false"
                 role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="naseptavac-srovnani"
                 aria-label="${t("Přidat stanici do srovnání", "Add a station to the comparison")}">
          <ul class="naseptavac" id="naseptavac-srovnani" role="listbox" aria-label="${t("Nalezené stanice", "Stations found")}" hidden></ul>
        </div>
        <div class="srovnani-nabidka"></div>
      </div>
      <div class="srovnani-ovladani">
        <label>${t("Období", "Period")}
          <select data-pole="obdobi">${obdobi.map(([kod, popis]) => `<option value="${kod}">${popis}</option>`).join("")}</select></label>
        ${MERITKA[this.#velicina].length > 1 ? skupinaTlacitek(t("Měřítko", "Scale"), "meritko",
          MERITKA[this.#velicina].map((m) => [m, nazevMeritka(m, this.stav.jednotka)]), this.#meritko) : ""}
        ${this.#velicina === "Q" ? `<label class="srovnani-log"><input type="checkbox" data-pole="log">
          ${t("logaritmická osa", "logarithmic axis")}</label>` : ""}
      </div>
      <div class="obsah-srovnani" aria-busy="true">
        <p class="veta"></p>
        <div class="graf-obal"><canvas role="img"></canvas><div class="nacitani-blok"><div class="nacitani"></div></div></div>
        <div class="srovnani-hromadne"></div>
        <div class="tabulka-obal"><table class="tabulka tabulka-srovnani"><thead></thead><tbody></tbody></table></div>
        <div class="srovnani-poznamky"></div>
      </div>`;
    this.naseptavac = new Naseptavac(this.prvek.querySelector("input[type=search]"), this.prvek.querySelector(".naseptavac"),
      { priVyberu: (id) => this.#pridej([id]), predpona: "navrh-srovnani" });
    pripojPole(this.naseptavac);
  }

  #aktualizujOvladani() {
    const n = this.stav.nastaveni;
    const vyberObdobi = this.prvek.querySelector("[data-pole=obdobi]");
    if (![...vyberObdobi.options].some((o) => o.value === n.obdobi)) {
      const volba = document.createElement("option");
      volba.value = n.obdobi;
      volba.textContent = n.obdobi;
      vyberObdobi.append(volba);
    }
    vyberObdobi.value = n.obdobi;
    const log = this.prvek.querySelector("[data-pole=log]");
    if (log) log.checked = n.log;
    for (const b of this.prvek.querySelectorAll("button[data-meritko]")) b.setAttribute("aria-pressed", String(b.dataset.meritko === this.#meritko));
    const naKm2 = this.prvek.querySelector('button[data-meritko="km2"]');
    if (naKm2) {
      naKm2.disabled = this.#meritko !== "km2" && !this.#stanice.some((id) => this.#udaje(id).plocha_povodi_km2);
      naKm2.title = naKm2.disabled ? t("U žádné z vybraných stanic není v databázi evidována plocha povodí.",
        "Basin area is not available in the database for any of the selected stations.") : "";
    }
    this.naseptavac.nastavStanice(this.stav.prvky.filter((p) => !this.#stanice.includes(p.id)));
    this.prvek.querySelector(".srovnani-nabidka").innerHTML = this.#nabidka().map((n) => `
      <button type="button" class="cip" data-pridej="${n.kod}">${ikona("pridat")}${n.kod === "nejblizsi"
        ? `${t("nejbližší", "nearest")} ${f.bezpecne(this.#nazev(n.stanice[0]))}, ${f.cislo(Math.round(n.km * (n.km < 10 ? 10 : 1)) / (n.km < 10 ? 10 : 1))} km`
        : `${f.bezpecne(n.nazev)} (${n.stanice.length})`}</button>`).join("");
  }

  // stanice, které mají odpověď, ale ve zvoleném období žádnou hodnotu
  #bezDat() {
    const okno = this.#okno();
    return this.#stanice.filter((id) => this.odpovedi.get(this.#klic(id, okno))?.every((b) => b.hodnota === null));
  }

  #vypln() {
    if (!this.stav) return;
    const okno = this.#okno();
    const obsah = this.prvek.querySelector(".obsah-srovnani");
    const odpoved = (id) => this.odpovedi.get(this.#klic(id, okno));
    // kreslíme až po načtení všech řad, do té doby zůstává předchozí graf
    const nacitaSe = this.#stanice.filter((id) => odpoved(id) === null).length;
    obsah.setAttribute("aria-busy", String(nacitaSe > 0));
    if (nacitaSe) return;
    const bezDat = this.#bezDat();
    const sDaty = this.#stanice.filter((id) => odpoved(id) && !bezDat.includes(id));

    const casy = sDaty.flatMap((id) => {
      const body = odpoved(id).filter((b) => b.hodnota !== null);
      return [Date.parse(body[0].cas), Date.parse(body.at(-1).cas)];
    });
    const zacatek = Date.parse(okno.od);
    this.osa = sDaty.length ? casovaOsa(okno.krok, OBDOBI_SROVNANI[this.stav.nastaveni.obdobi]?.dni === null
      ? Math.min(...casy) : zacatek, Math.max(...casy)) : [];
    // stanice, která jen v tomhle období nemá data, si místo drží, aby po návratu měla stejnou barvu
    pridelMista(this.mista, [...sDaty, ...this.#stanice.filter((id) => this.mista.has(id) && !sDaty.includes(id))]);
    this.rady = sDaty.map((id) => {
      const puvodni = srovnejNaOsu(odpoved(id), this.osa);
      const souhrn = souhrnRady(puvodni);
      const udaje = this.#udaje(id);
      const prepocet = { prumer: souhrn.prumer, plocha: udaje.plocha_povodi_km2 ?? null };
      return { id, nazev: udaje.nazev, udaje, puvodni, souhrn, prepocet, misto: this.mista.get(id),
        hodnoty: puvodni.map((h) => vMeritku(h, this.#meritko, prepocet)) };
    });
    this.#zachovejFokus(() => {
      this.#vyplnTabulku();
      this.#vyplnPoznamky(bezDat, okno.krok);
    });
    this.#vyplnGraf(okno.krok);
  }

  // zachování fokusu klávesnice po překreslení řádků tabulky
  #zachovejFokus(prekresli) {
    const tlacitko = this.prvek.contains(document.activeElement) ? document.activeElement.closest("button") : null;
    const klic = tlacitko && Object.keys(tlacitko.dataset)[0];
    const poradi = tlacitko ? [...this.prvek.querySelectorAll(`button[data-${klic}]`)].indexOf(tlacitko) : -1;
    const hodnota = tlacitko?.dataset[klic];
    prekresli();
    if (!tlacitko || tlacitko.isConnected) return;
    const tlacitka = [...this.prvek.querySelectorAll(`button[data-${klic}]`)];
    (tlacitka.find((b) => b.dataset[klic] === hodnota) ?? tlacitka[Math.min(poradi, tlacitka.length - 1)])?.focus({ preventScroll: true });
  }

  // zobrazené řady s daty v aktuálním měřítku
  get #viditelne() {
    return this.rady.filter((r) => !this.skryte.has(r.id) && r.hodnoty.some((h) => h !== null));
  }

  #vyplnGraf(krok) {
    const obal = this.prvek.querySelector(".graf-obal");
    obal.querySelector(".nacitani-blok").hidden = true;
    const viditelne = this.#viditelne;
    obal.classList.toggle("prazdny", !viditelne.length);
    if (!viditelne.length) {
      this.graf?.znic();
      this.graf = null;
      return;
    }
    const canvas = obal.querySelector("canvas");
    canvas.setAttribute("aria-label", t(`Srovnání stanic ${viditelne.map((r) => r.nazev).join(", ")}, hodnoty jsou v tabulce pod grafem`,
      `Comparison of ${viditelne.map((r) => r.nazev).join(", ")}, values are in the table below`));
    this.graf ??= new GrafSrovnani(canvas, { priCteni: (index, nejblizsi) => this.#ukazHodnoty(index, nejblizsi) });
    const log = this.#velicina === "Q" && this.stav.nastaveni.log;
    this.graf.zobraz({
      osa: this.osa, krok, logaritmicka: log,
      odNuly: this.#velicina === "Q" && !log,
      nula: this.#meritko === "odchylka",
      popisOsy: this.#popisOsy(),
      cisloOsy: (h) => (this.#meritko === "procenta" ? f.procenta(h / 100) : f.cislo(h, this.#meritko === "km2" ? null : this.#velicina)),
      popisHodnoty: (id, index) => {
        const rada = this.rady.find((r) => r.id === id);
        const hlavni = this.#text(rada.hodnoty[index]);
        return this.#meritko === "hodnoty" ? hlavni : `${hlavni} (${this.#puvodni(rada.puvodni[index])})`;
      },
      popiskyUCar: viditelne.length > 1 && viditelne.length <= POPISKU_V_GRAFU,
      rady: viditelne.map((r) => ({ id: r.id, nazev: r.nazev, hodnoty: r.hodnoty, ...vzhledRady(r.misto) })),
    });
  }

  #popisOsy() {
    return {
      hodnoty: this.stav.jednotka, km2: "l/s/km²",
      procenta: t("% průměru za období", "% of period mean"),
      odchylka: t("odchylka od průměru za období [cm]", "deviation from period mean [cm]"),
    }[this.#meritko];
  }

  // hodnota v měřítku osy i s jednotkou
  #text(hodnota) {
    if (hodnota === null) return "–";
    if (this.#meritko === "procenta") return f.procenta(hodnota / 100);
    if (this.#meritko === "odchylka") return `${f.znamenko(Math.round(hodnota), "H")}\u00a0cm`;
    if (this.#meritko === "km2") return `${f.cislo(hodnota, "Q")}\u00a0l/s/km²`;
    return this.#puvodni(hodnota);
  }

  #puvodni(hodnota) {
    return `${f.cislo(this.#velicina === "H" ? Math.round(hodnota) : hodnota, this.#velicina)}\u00a0${f.bezpecne(this.stav.jednotka)}`;
  }

  #casText(cas, krok = this.#okno().krok) {
    return formatCasu(cas, { hodina: "datetime", den: { day: "numeric", month: t("numeric", "short"), year: "numeric" }, mesic: "mesic" }[krok]);
  }

  #vyplnTabulku() {
    const hlava = this.prvek.querySelector(".tabulka-srovnani thead");
    const telo = this.prvek.querySelector(".tabulka-srovnani tbody");
    const prumer = { procenta: t("Průměr (100\u00a0%)", "Mean (100%)"), odchylka: t("Průměr (0\u00a0cm)", "Mean (0 cm)") }[this.#meritko] ?? t("Průměr", "Mean");
    hlava.innerHTML = this.rady.length ? `<tr><th class="vlevo">${t("Stanice", "Station")}</th><th data-cas></th><th>${prumer}</th>
      <th class="jen-siroke">${t("Minimum", "Minimum")}</th><th class="jen-siroke">${t("Maximum", "Maximum")}</th>
      <th><span class="pro-ctecku">${t("Odebrat", "Remove")}</span></th></tr>` : "";
    const viditelne = this.#viditelne;
    const odPrumeru = ["procenta", "odchylka"].includes(this.#meritko);
    const denAMesic = { day: "numeric", month: t("numeric", "short") };
    const krok = this.#okno().krok;
    const kdy = (cas) => formatCasu(cas, { hodina: { ...denAMesic, hour: "2-digit", minute: "2-digit" }, den: denAMesic,
      mesic: { month: t("long", "short"), year: "numeric" } }[krok]);
    telo.innerHTML = this.rady.map((r) => {
      const { id, udaje, souhrn } = r;
      const vidi = !this.skryte.has(id);
      const pokryti = souhrn.pocet / this.osa.length;
      const neuplna = pokryti < MALE_POKRYTI ? ` <small>${pokryti < 0.01 ? t("data za méně než 1 % období", "data for less than 1% of the period")
        : t(`data za ${f.procenta(pokryti)} období`, `data for ${f.procenta(pokryti)} of the period`)}</small>` : "";
      const extrem = (index) => `<td class="cisla jen-siroke">${this.#text(r.hodnoty[index])}<small>${kdy(this.osa[index])}</small></td>`;
      return `<tr data-rada="${f.bezpecne(id)}" class="${vidi ? "" : "skryta"}">
        <td class="vlevo"><button type="button" class="srovnani-rada" data-skryj="${f.bezpecne(id)}" aria-pressed="${vidi}"
            title="${vidi ? t("Skrýt v grafu", "Hide in the chart") : t("Zobrazit v grafu", "Show in the chart")}">
          ${ikona(vidi ? "viditelne" : "skryte")}${vzorCary(r.misto)}<span><strong>${f.bezpecne(udaje.nazev)}</strong>
          <small>${f.bezpecne(udaje.tok ?? "")} · ${f.nazevZeme(udaje.zdroj)}</small>${neuplna}</span></button></td>
        <td class="cisla" data-hodnota></td>
        <td class="cisla">${odPrumeru ? this.#puvodni(souhrn.prumer) : this.#text(vMeritku(souhrn.prumer, this.#meritko, r.prepocet))}</td>
        ${extrem(souhrn.min)}${extrem(souhrn.max)}
        <td>${id === this.stav.stanice ? "" : `<button type="button" class="icon-btn icon-btn-standard icon-btn-xs ripple focus-ring-outer"
          data-odeber="${f.bezpecne(id)}" aria-label="${t("Odebrat", "Remove")} ${f.bezpecne(udaje.nazev)}">${ikona("zavrit")}</button>`}</td></tr>`;
    }).join("");
    this.#ukazHodnoty(null);
    const tlacitko = (akce, text) => `<button type="button" class="btn btn-text btn-sm ripple focus-ring-outer" data-akce="${akce}">${text}</button>`;
    this.prvek.querySelector(".srovnani-hromadne").innerHTML = this.rady.length < 2 ? "" : [
      viditelne.length < this.rady.length && this.rady.some((r) => this.skryte.has(r.id)) && tlacitko("zobrazit-vse", t("Zobrazit všechny", "Show all")),
      viditelne.length && tlacitko("skryt-vse", t("Skrýt všechny", "Hide all")),
      tlacitko("odebrat-vse", t(`Nechat jen ${f.bezpecne(this.#nazev(this.stav.stanice))}`, `Keep only ${f.bezpecne(this.#nazev(this.stav.stanice))}`)),
    ].filter(Boolean).join("");
  }

  // druhý sloupec ukazuje hodnoty v čase pod kurzorem, jinak poslední hodnotu řady
  #ukazHodnoty(index, nejblizsi = null) {
    const hlava = this.prvek.querySelector(".tabulka-srovnani [data-cas]");
    if (!hlava) return;
    hlava.textContent = index === null ? t("Poslední hodnota", "Latest value") : this.#casText(this.osa[index]);
    for (const radek of this.prvek.querySelectorAll("tr[data-rada]")) {
      const rada = this.rady.find((r) => r.id === radek.dataset.rada);
      const kde = index ?? rada.puvodni.findLastIndex((h) => h !== null);
      const bunka = radek.querySelector("[data-hodnota]");
      bunka.textContent = this.#text(rada.hodnoty[kde]);
      bunka.title = index === null ? this.#casText(this.osa[kde]) : "";
      radek.classList.toggle("nejblizsi", rada.id === nejblizsi);
    }
  }

  // shrnutí nad grafem a metodické poznámky pod ním
  #vyplnPoznamky(bezDat, krok) {
    const nazvy = (stanice) => stanice.map((id) => f.bezpecne(this.#nazev(id))).join(", ");
    const stanic = (n) => f.pocet(n, ["stanice", "stanice", "stanic"], ["station", "stations"]);
    const chybne = this.#stanice.filter((id) => this.chyby.has(this.#klic(id)));
    const nenactene = chybne.map((id) => this.#nazev(id)).join(", ");
    const chyba = chybne.length ? chybaNacteni(t(`Nepodařilo se načíst: ${nenactene}.`, `Could not be loaded: ${nenactene}.`),
      this.chyby.get(this.#klic(chybne[0]))) : "";
    const bezPlochy = this.#meritko === "km2" ? this.rady.filter((r) => !r.prepocet.plocha).map((r) => r.id) : [];
    const tlacitko = (akce, text) => ` <button type="button" class="odkaz-stanice" data-akce="${akce}">${text}</button>`;
    const zdroje = Object.entries({ chmu: t("ČHMÚ (CC BY 4.0)", "CHMI (CC BY 4.0)"), imgw: t("IMGW-PIB (zpracováno)", "IMGW-PIB (processed)") })
      .filter(([zdroj]) => this.rady.some((r) => r.udaje.zdroj === zdroj)).map(([, nazev]) => nazev).join(t(" a ", " and "));
    this.prvek.querySelector(".veta").innerHTML = this.#veta();
    this.prvek.querySelector(".srovnani-poznamky").innerHTML = chyba + [
      bezDat.length ? `${t(`Ve zvoleném období nemá ${f.nazevVeliciny(this.#velicina).toLowerCase()} ${stanic(bezDat.length)} (${nazvy(bezDat)}).`,
        `No ${f.nazevVeliciny(this.#velicina).toLowerCase()} data in this period at ${stanic(bezDat.length)} (${nazvy(bezDat)}).`)}${
        bezDat.some((id) => id !== this.stav.stanice) ? tlacitko("odebrat-prazdne", t("Odebrat je", "Remove them")) : ""}` : "",
      bezPlochy.length ? t(`Plocha povodí není evidována pro ${f.pocetSlovem(bezPlochy.length, "stanici", "stanice", "stanic")} (${nazvy(bezPlochy)}), specifický odtok proto nelze vypočítat.`,
        `Basin area is not available for ${stanic(bezPlochy.length)} (${nazvy(bezPlochy)}), so specific runoff cannot be computed.`) : "",
      `${{ hodina: t("Hodinové průměry (UTC).", "Hourly means (UTC)."), den: t("Denní průměry (UTC).", "Daily means (UTC)."),
        mesic: t("Měsíční průměry.", "Monthly means.") }[krok]} ${this.#navodMeritka()}${
        zdroje ? ` ${t(`Zdroj dat ${zdroje}.`, `Data source ${zdroje}.`)}` : ""}`,
    ].filter(Boolean).map((text) => `<p class="popis t-body-sm">${text}</p>`).join("");
  }

  #navodMeritka() {
    const prumery = this.#viditelne.map((r) => r.souhrn.prumer).filter((p) => p > 0);
    const rozdilne = prumery.length > 1 && Math.max(...prumery) > 20 * Math.min(...prumery);
    return {
      Qhodnoty: rozdilne && !this.stav.nastaveni.log ? t("Při velkém rozdílu velikosti toků jsou menší toky u spodní osy hůře čitelné. Pro srovnání průběhu zvolte měřítko % průměru nebo logaritmickou osu.",
        "With large differences in river size, smaller streams are harder to read near the baseline. Use the % of mean scale or the logarithmic axis to compare their course.") : "",
      Qprocenta: t("Hodnota 100\u00a0% odpovídá průměru dané stanice za zvolené období, což umožňuje srovnat časový průběh malého toku a velké řeky.",
        "100% corresponds to each station's mean over the selected period, allowing comparison between a small stream and a large river."),
      Qkm2: t(`${pojem("specificky_odtok", "Specifický odtok")} vyjadřuje průtok vztažený k ploše povodí a umožňuje srovnání povodí různé velikosti.`,
        `${pojem("specificky_odtok", "Specific runoff")} relates discharge to basin area and enables comparison of basins of different sizes.`),
      Hhodnoty: t(`Vodní stav se na každé stanici měří od vlastní ${pojem("nula_vodoctu", "nuly vodočtu")}, absolutní výšky hladin proto mezi stanicemi nelze přímo porovnávat. Pro srovnání kolísání zvolte odchylku od průměru.`,
        `Each station measures water level from its own ${pojem("nula_vodoctu", "gauge zero")}, so absolute levels cannot be compared directly between stations. Use deviation from mean to compare fluctuations.`),
      Hodchylka: t("Hodnota 0\u00a0cm odpovídá průměrnému vodnímu stavu každé stanice za zvolené období.", "0 cm corresponds to each station's mean water level over the selected period."),
    }[this.#velicina + this.#meritko] ?? "";
  }

  #veta() {
    if (!this.rady.length) return t("Ve zvoleném období nejsou k dispozici data pro srovnání.", "No data are available for comparison in the selected period.");
    if (this.#stanice.length < 2) {
      return t("Přidejte další stanice pomocí vyhledávání nebo tlačítek pro jejich srovnání v jednom grafu.",
        "Add more stations using the search field or quick-add buttons to compare them in one chart.");
    }
    if (this.rady.every((r) => this.skryte.has(r.id))) return t("Všechny stanice jsou skryté.", "All stations are hidden.");
    // stanice s neúplnou řadou by v souhrnném srovnání zkreslovala výsledky
    const viditelne = this.#viditelne.filter((r) => r.souhrn.pocet >= MALE_POKRYTI * this.osa.length);
    if (viditelne.length < 2) return "";
    const krajni = (klic) => {
      const s = [...viditelne].sort((a, b) => klic(a) - klic(b));
      return [s.at(-1), s[0]];
    };
    const jmeno = (r) => f.bezpecne(r.nazev);
    const hodnota = (r) => this.#text(vMeritku(r.souhrn.prumer, this.#meritko, r.prepocet));
    if (this.#meritko === "procenta" || this.#meritko === "odchylka") {
      const rozsah = (r) => `${this.#text(r.hodnoty[r.souhrn.min])} ${t("až", "to")} ${this.#text(r.hodnoty[r.souhrn.max])}`;
      const [nejvic, nejmin] = krajni((r) => r.hodnoty[r.souhrn.max] - r.hodnoty[r.souhrn.min]);
      return t(`Největší rozpětí vykázala stanice ${jmeno(nejvic)} (${rozsah(nejvic)}), nejmenší ${jmeno(nejmin)} (${rozsah(nejmin)}).`,
        `${jmeno(nejvic)} showed the widest range (${rozsah(nejvic)}), ${jmeno(nejmin)} the narrowest (${rozsah(nejmin)}).`);
    }
    const [nejvic, nejmin] = krajni((r) => vMeritku(r.souhrn.prumer, this.#meritko, r.prepocet));
    const co = { Q: this.#meritko === "km2" ? t("průměrný specifický odtok", "mean specific runoff") : t("průměrný průtok", "mean discharge"),
      H: t("průměrný vodní stav", "mean water level"), T: t("průměrnou teplotu vody", "mean water temperature") }[this.#velicina];
    if (this.#velicina === "H") return "";
    return t(`Nejvyšší ${co} za období vykazuje ${jmeno(nejvic)} (${hodnota(nejvic)}), nejnižší ${jmeno(nejmin)} (${hodnota(nejmin)}).`,
      `The highest ${co} over the period is at ${jmeno(nejvic)} (${hodnota(nejvic)}), the lowest at ${jmeno(nejmin)} (${hodnota(nejmin)}).`);
  }
}
