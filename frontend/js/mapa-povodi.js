// Mapa povodí v Analýze se stanicemi barevně rozlišenými podle průtoku vůči dlouhodobému průměru.

import * as f from "./format.js";
import { t } from "./jazyk.js";
import { ZakladMapy, naVyber, popisPovodi } from "./zaklad-mapy.js";

const L = window.L;

// třídy průtoku vůči dlouhodobému průměru (100 % = obvyklý průtok)
export const TRIDY = [[50, "velmi-malo"], [80, "malo"], [120, "obvykle"], [200, "vice"], [Infinity, "mnohem-vice"]];
export function tridaProcent(procent) {
  if (procent === null || procent === undefined) return "bez-dat";
  return TRIDY.find(([mez]) => procent < mez)[1];
}

export function procento(cislo) {
  const n = f.cislo(Math.round(cislo), null);
  return t(`${n}\u00a0%`, `${n}%`);
}

export class MapaPovodi extends ZakladMapy {
  constructor(prvek, { priVyberu }) {
    super(prvek, {
      viditelnost: { stanice: 70, reka: 100, pritoky: 50 }, klic: "viditelnost-vrstev-analyza",
      predpona: "povodi-", dvojdotykZoom: false,
    });
    this.priVyberu = priVyberu;
    this.znacky = new Map();   // id stanice -> { znacka, stanice }
    this.vybrana = null;
    this.zdroje = [];
    this.#setrnePosouvani();
    this.obnovViditelnost();
    // karta se překresluje celá a prvek mapy se do ní vrací, velikost proto hlídáme přímo na něm
    new ResizeObserver(() => { if (prvek.offsetWidth) this.prepocitejVelikost(); }).observe(prvek);
    this.nactiVodu();
    this.nactiPovodi();
  }

  get siroka() {
    return this.prvek.clientWidth >= 640;
  }

  vzorStanic() {
    return ["", " imgw"].map((tvar) => `<span class="znacka trida trida-malo${tvar}"></span>`).join("");
  }

  async nactiPovodi() {
    await super.nactiPovodi();
    this.#ukazUzemi();
  }

  naObrysu(prvek, cast) {
    cast.bindTooltip(() => popisPovodi(prvek.properties), { sticky: true, direction: "top", offset: [0, -8] });
  }

  // stanice: [{ stanice, nazev, tok, zdroj, lat, lon, procent, prumer, normal }], zdroje: čí území mapa ukazuje
  zobraz(stanice, zdroje) {
    const jineUzemi = zdroje.join() !== this.zdroje.join();
    this.zdroje = zdroje;
    this.poskytovatele = new Set(stanice.map((s) => s.zdroj));
    const nove = new Set();
    for (const s of stanice) {
      if (s.lat === null || s.lon === null) continue;
      nove.add(s.stanice);
      const minula = this.znacky.get(s.stanice);
      if (minula) {
        minula.stanice = s;
      } else {
        const znacka = L.marker([s.lat, s.lon], { icon: ikonaTridy(s.zdroj), keyboard: true, riseOnHover: true });
        znacka.bindTooltip(() => popisStanice(this.znacky.get(s.stanice).stanice), { direction: "top", offset: [0, -12], opacity: 1 });
        naVyber(znacka, () => this.priVyberu(s.stanice));
        znacka.on("add", () => this.#vzhled(s.stanice));
        this.znacky.set(s.stanice, { znacka, stanice: s });
        znacka.addTo(this.mapa);
      }
      this.#vzhled(s.stanice);
    }
    for (const [id, { znacka }] of this.znacky) {
      if (!nove.has(id)) { znacka.remove(); this.znacky.delete(id); }
    }
    this.atribuce();
    if (jineUzemi) this.#ukazUzemi();
  }

  vyber(id) {
    const minula = this.vybrana;
    this.vybrana = id;
    for (const stanice of [minula, id]) if (stanice) this.#vzhled(stanice);
  }

  // stanice, na kterou uživatel ukazuje v seznamu vedle mapy
  ukaz(id) {
    for (const [stanice, { znacka }] of this.znacky) znacka.getElement()?.classList.toggle("ukazana", stanice === id);
  }

  preloz() {
    super.preloz();
    for (const id of this.znacky.keys()) this.#vzhled(id);
  }

  #vzhled(id) {
    const { znacka, stanice } = this.znacky.get(id) ?? {};
    const prvek = znacka?.getElement();
    if (!prvek) return;
    const trida = tridaProcent(stanice.procent);
    prvek.firstElementChild.className = `znacka trida trida-${trida}${stanice.zdroj === "imgw" ? " imgw" : ""}`;
    prvek.classList.toggle("vybrana", id === this.vybrana);
    prvek.setAttribute("aria-label", `${stanice.nazev}, ${stanice.procent === null || stanice.procent === undefined
      ? t("bez údaje o průtoku", "no discharge figure")
      : t(`${procento(stanice.procent)} dlouhodobého průměru`, `${procento(stanice.procent)} of the long-term mean`)}`);
    znacka.setZIndexOffset(trida === "bez-dat" ? 0 : 500);
  }

  // obrysy jen vybraného území, na které mapa zároveň najede
  #ukazUzemi() {
    const hranice = L.latLngBounds([]);
    for (const [zdroj, vrstva] of this.povodi) {
      if (this.zdroje.includes(zdroj)) {
        vrstva.addTo(this.mapa).bringToBack();
        hranice.extend(vrstva.getBounds());
      } else {
        vrstva.remove();
      }
    }
    for (const { znacka } of this.znacky.values()) hranice.extend(znacka.getLatLng());
    if (hranice.isValid()) {
      // povodí má mapu vyplnit, proto jen tady povolíme jemnější přiblížení (tlačítka a kolečko dál skáčou po půlkrocích)
      const volby = this.mapa.options;
      const { zoomSnap } = volby;
      volby.zoomSnap = 0.1;
      this.mapa.fitBounds(hranice, { paddingTopLeft: [12, 12], paddingBottomRight: [this.siroka ? 260 : 12, 36], animate: false });
      volby.zoomSnap = zoomSnap;
    }
  }

  // mapa je uvnitř stránky, takže kolečko přibližuje jen s Ctrl a na mobilu dvěma prsty
  #setrnePosouvani() {
    // Leaflet při stisku myši mapu zaostří, bez preventScroll by stránka odskočila a kliknutí by minulo značku
    const zaostri = this.prvek.focus.bind(this.prvek);
    this.prvek.focus = (volby) => zaostri({ preventScroll: true, ...volby });
    const napoveda = L.DomUtil.create("div", "mapa-napoveda", this.prvek);
    let casovac = null;
    const ukaz = (text) => {
      napoveda.textContent = text;
      napoveda.classList.add("videt");
      clearTimeout(casovac);
      casovac = setTimeout(() => napoveda.classList.remove("videt"), 1400);
    };
    this.prvek.addEventListener("wheel", (u) => {
      if (u.ctrlKey || u.metaKey) return;
      u.stopPropagation();
      if (!u.target.closest(".legenda")) ukaz(t("Mapu přiblížíte kolečkem s klávesou Ctrl", "Use Ctrl + scroll to zoom the map"));
    }, { capture: true, passive: true });
    if (!L.Browser.mobile) return;
    this.mapa.dragging.disable();
    this.prvek.addEventListener("touchmove", (u) => {
      if (u.touches.length === 1 && !u.target.closest(".leaflet-control")) {
        ukaz(t("Mapu posunete a přiblížíte dvěma prsty", "Use two fingers to move and zoom the map"));
      }
    }, { passive: true });
  }
}

function ikonaTridy(zdroj) {
  return L.divIcon({
    className: "mapa-znacka", html: `<span class="znacka trida${zdroj === "imgw" ? " imgw" : ""}"></span>`,
    iconSize: [24, 24], iconAnchor: [12, 12],
  });
}

function popisStanice(s) {
  const nadpis = `<strong>${f.bezpecne(s.nazev)}</strong>${s.tok ? ` · ${f.bezpecne(s.tok)}` : ""}`;
  if (s.procent !== null && s.procent !== undefined) {
    return `${nadpis}<br>${t(`${procento(s.procent)} dlouhodobého průměru`, `${procento(s.procent)} of the long-term mean`)}
      <br><span style="opacity:.8">${t(`průměr ${f.cislo(s.prumer, "Q")} m³/s, normál ${f.cislo(s.normal, "Q")} m³/s`,
      `mean ${f.cislo(s.prumer, "Q")} m³/s, normal ${f.cislo(s.normal, "Q")} m³/s`)}</span>`;
  }
  return `${nadpis}<br>${s.prumer !== null && s.prumer !== undefined ? t("Chybí dlouhodobý normál průtoku", "Long-term normal discharge is not available")
    : s.normal !== null && s.normal !== undefined ? t("Chybí měření průtoku za zvolené období", "No discharge measurements in the selected period")
      : t("Průtok není na stanici měřen", "Discharge is not measured at this station")}`;
}
