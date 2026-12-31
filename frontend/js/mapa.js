// Hlavní mapa stanic: značky podle stavu, filtrování, výběr stanice a legenda stavů. České stanice ČHMÚ mají kulaté
// značky, polské stanice IMGW zaoblené čtverce. Podklad, řeky a viditelnost vrstev jsou v zaklad-mapy.js.

import { ikona } from "./ikony.js";
import * as f from "./format.js";
import { t } from "./jazyk.js";
import { pojem } from "./pojmy.js";
import { PORADI, STAVY, kodStavu, stav, znacka } from "./stavy.js";
import { ZakladMapy, kodPovodi, naVyber, popisPovodi } from "./zaklad-mapy.js";

const L = window.L;
const ZDROJE = ["chmu", "imgw"];

export class Mapa extends ZakladMapy {
  constructor(prvek, { priVyberu, priVyberuPovodi, odsazeni }) {
    super(prvek, { viditelnost: { stanice: 70, reka: 100, pritoky: 50 }, klic: "viditelnost-vrstev" });
    this.priVyberu = priVyberu;
    this.priVyberuPovodi = priVyberuPovodi;
    this.odsazeni = odsazeni;
    this.znacky = new Map();
    this.vlastnosti = new Map();
    this.bezSouradnic = 0;
    this.vybrana = null;
    this.viditelne = null;
    // na mobilu potřebuje CSS skutečnou výšku pruhu atribuce kvůli posunu spodní navigace
    const pruh = this.mapa.attributionControl.getContainer();
    new ResizeObserver(() => {
      const vyska = pruh.offsetHeight;
      if (vyska) document.documentElement.style.setProperty("--vyska-atribuce", vyska + "px");
    }).observe(pruh);
    this.#legenda();
    this.obnovViditelnost();
  }

  naObrysu(prvek, cast) {
    cast.bindTooltip(() => popisPovodi(prvek.properties), { sticky: true, direction: "top", offset: [0, -8] });
    cast.on("mouseover", () => cast.setStyle(this.stylPovodi(true)));
    cast.on("mouseout", () => cast.setStyle(this.stylPovodi(false)));
    cast.on("click", () => this.priVyberuPovodi?.(kodPovodi(prvek.properties)));
  }

  // klik na řeku nebo jezero vybere nejbližší povodí ležící pod nimi, ať v něm čáry nedělají hluchá místa
  naVode({ clientX, clientY }) {
    const podMysi = document.elementsFromPoint(clientX, clientY);
    const casti = new Map();
    for (const vrstva of this.povodi.values()) {
      for (const cast of vrstva.getLayers()) casti.set(cast.getElement(), cast);
    }
    for (const uzel of podMysi) {
      const cast = casti.get(uzel);
      if (cast) {
        this.priVyberuPovodi?.(kodPovodi(cast.feature.properties));
        return;
      }
    }
  }

  preloz() {
    super.preloz();
    this.#popisyLegendy();
    this.#aktualizujLegendu();
    for (const id of this.znacky.keys()) this.#tridy(id);
  }

  zobrazStanice(prvky) {
    const nove = new Set();
    // některé polské stanice (hlavně jezerní) IMGW uvádí bez souřadnic, na mapě chybí a legenda to řekne
    this.bezSouradnic = prvky.filter((prvek) => !prvek.geometry).length;
    for (const prvek of prvky) {
      if (!prvek.geometry) continue;
      const id = prvek.id;
      const v = prvek.properties;
      nove.add(id);
      const [lon, lat] = prvek.geometry.coordinates;
      const minule = this.vlastnosti.get(id);
      let m = this.znacky.get(id);
      if (!m) {
        m = L.marker([lat, lon], {
          icon: ikonaZnacky(v.stav, v.zdroj), keyboard: true,
          riseOnHover: true, zIndexOffset: vyska(v.stav)
        });
        m.bindTooltip(() => popisZnacky(this.vlastnosti.get(id)), { direction: "top", offset: [0, -14], opacity: 1 });
        naVyber(m, () => this.priVyberu(id));
        m.on("add", () => this.#tridy(id));
        m.addTo(this.mapa);
        this.znacky.set(id, m);
      } else {
        if (minule?.stav !== v.stav) {
          m.setIcon(ikonaZnacky(v.stav, v.zdroj));
          m.setZIndexOffset(vyska(v.stav));
        }
        m.setLatLng([lat, lon]);
      }
      this.vlastnosti.set(id, v);
      this.#tridy(id);
    }
    for (const [id, m] of this.znacky) {
      if (!nove.has(id)) { m.remove(); this.znacky.delete(id); this.vlastnosti.delete(id); }
    }
    this.poskytovatele = new Set([...this.vlastnosti.values()].map((v) => v.zdroj ?? "chmu"));
    this.#aktualizujLegendu();
    this.atribuce();
  }

  #tridy(id) {
    const prvek = this.znacky.get(id)?.getElement();
    if (!prvek) return;
    prvek.classList.toggle("vybrana", id === this.vybrana);
    prvek.classList.toggle("ztlumena", this.viditelne !== null && !this.viditelne.has(id) && id !== this.vybrana);
    prvek.setAttribute("aria-label", `${this.vlastnosti.get(id)?.nazev ?? ""}, ${stav(this.vlastnosti.get(id)?.stav).nazev}`);
  }

  zvyrazni(id) {
    const minula = this.vybrana;
    this.vybrana = id;
    if (minula) this.#tridy(minula);
    if (id) this.#tridy(id);
  }

  filtruj(viditelne) {
    this.viditelne = viditelne;
    for (const id of this.znacky.keys()) this.#tridy(id);
  }

  priblizNa(id) {
    const m = this.znacky.get(id);
    if (!m) return;
    const zoom = Math.max(this.mapa.getZoom(), 10);
    const { x, y } = this.odsazeni();
    // posun středu mimo boční panel
    const bod = this.mapa.project(m.getLatLng(), zoom).subtract([x / 2, -y / 2]);
    this.mapa.flyTo(this.mapa.unproject(bod, zoom), zoom, { duration: 0.6 });
  }

  ukazStanici(id) {
    const m = this.znacky.get(id);
    if (!m || this.mapa.getBounds().contains(m.getLatLng())) return;
    this.mapa.setView(m.getLatLng(), Math.max(this.mapa.getZoom(), 10), { animate: false });
  }

  zobrazVse() {
    const body = [...this.znacky.values()].map((m) => m.getLatLng());
    if (!body.length) return;
    const { x, y } = this.odsazeni();
    this.mapa.fitBounds(L.latLngBounds(body), {
      paddingTopLeft: [x + 24, 24], paddingBottomRight: [64, y + 24],
      maxZoom: 11
    });
  }

  #legenda() {
    const Legenda = L.Control.extend({
      options: { position: "topright" },
      onAdd: () => {
        const obal = L.DomUtil.create("div", "leaflet-control legenda-obal");
        obal.innerHTML = `
          <button class="icon-btn icon-btn-tonal icon-btn-sm ripple focus-ring-outer mapa-tlacitko legenda-tlacitko"
                  type="button"></button>
          <div class="legenda" role="region">
            <div class="legenda-hlava"><strong></strong>
              <button class="icon-btn icon-btn-standard icon-btn-xs ripple focus-ring-outer" type="button"></button></div>
            <div class="legenda-radky"></div>
          </div>`;
        L.DomEvent.disableClickPropagation(obal);
        L.DomEvent.disableScrollPropagation(obal);
        this.obalLegendy = obal;
        this.legendaObsah = obal.querySelector(".legenda-radky");
        this.#popisyLegendy();
        this.otevirani(obal);
        return obal;
      },
    });
    new Legenda().addTo(this.mapa);
  }

  #popisyLegendy() {
    const obal = this.obalLegendy;
    const otevrit = obal.querySelector(".legenda-tlacitko");
    otevrit.title = t("Legenda", "Legend");
    otevrit.innerHTML = ikona("napoveda", t("Zobrazit legendu", "Show legend"));
    obal.querySelector(".legenda").setAttribute("aria-label", t("Legenda stavů", "Status legend"));
    obal.querySelector(".legenda-hlava strong").textContent = t("Stav stanic", "Station status");
    const zavrit = obal.querySelector(".legenda-hlava button");
    zavrit.title = t("Skrýt legendu", "Hide legend");
    zavrit.innerHTML = ikona("zavrit", t("Skrýt legendu", "Hide legend"));
  }

  // legenda po skupinách (ČHMÚ, IMGW a společné stavy s oběma tvary značek)
  #aktualizujLegendu() {
    if (!this.legendaObsah) return;
    const pocty = {};
    const pritomne = new Set();
    for (const v of this.vlastnosti.values()) {
      pocty[v.stav] = (pocty[v.stav] ?? 0) + 1;
      pritomne.add(v.zdroj ?? "chmu");
    }
    if (!pritomne.size) pritomne.add("chmu");
    const obe = pritomne.size > 1;
    const vzdy = ["normalni", "sucho", "spa1", "spa2", "spa3", "pl_vystrazny", "pl_poplachovy"];
    const nazev = (kod) => (kod === "sucho" ? pojem("sucho", f.bezpecne(stav(kod).nazev)) : f.bezpecne(stav(kod).nazev));
    const radek = (kod, tvary) => `<div><span class="legenda-tvary">${tvary.map((zdroj) => znacka(kod, zdroj)).join("")}</span>
      <span>${nazev(kod)}</span><span class="cisla" style="margin-left:auto">${pocty[kod] ?? 0}</span></div>`;
    const skupina = (zdroj) => PORADI.filter((kod) => STAVY[kod].zdroj === zdroj && (pocty[kod] || vzdy.includes(kod)));
    const casti = [];
    for (const zdroj of ZDROJE.filter((z) => pritomne.has(z))) {
      if (obe) {
        casti.push(`<span class="legenda-skupina">${zdroj === "imgw"
          ? t(`Polsko (IMGW), ${pojem("stavy_pl", "podle vodního stavu")}`, `Poland (IMGW), ${pojem("stavy_pl", "by water level")}`)
          : t(`Česko (ČHMÚ), ${pojem("spa", "stupně povodňové aktivity")}`, `Czechia (CHMI), ${pojem("spa", "flood levels")}`)}</span>`);
      }
      casti.push(...skupina(zdroj).map((kod) => radek(kod, [zdroj])));
    }
    if (obe) casti.push(`<span class="legenda-skupina">${t("V obou zemích", "In both countries")}</span>`);
    casti.push(...skupina(null).map((kod) => radek(kod, ZDROJE.filter((z) => pritomne.has(z)))));
    if (this.bezSouradnic) {
      casti.push(`<div class="legenda-poznamka"><span>${t("Bez souřadnic (pouze v seznamu)", "No coordinates (list only)")}</span>
        <span class="cisla" style="margin-left:auto">${this.bezSouradnic}</span></div>`);
    }
    this.legendaObsah.classList.toggle("obe", obe);
    this.legendaObsah.innerHTML = casti.join("");
  }
}

function ikonaZnacky(kodStavu, zdroj) {
  return L.divIcon({ className: "mapa-znacka", html: znacka(kodStavu, zdroj), iconSize: [28, 28], iconAnchor: [14, 14] });
}

// závažnější stavy kreslíme navrch
function vyska(kod) {
  return (PORADI.length - PORADI.indexOf(kodStavu(kod))) * 100;
}

function popisZnacky(v) {
  if (!v) return "";
  const hodnoty = [];
  if (v.H !== null) hodnoty.push(`${f.cislo(v.H, "H")} cm`);
  if (v.Q !== null) hodnoty.push(`${f.cislo(v.Q, "Q")} m³/s`);
  if (v.T !== null) hodnoty.push(`${f.cislo(v.T, "T")} °C`);
  return `<strong>${f.bezpecne(v.nazev)}</strong>${v.tok ? ` · ${f.bezpecne(v.tok)}` : ""}<br>
          ${f.bezpecne(stav(v.stav).nazev)}${hodnoty.length ? ` · ${hodnoty.join(" · ")}` : ""}
          ${v.cas ? `<br><span style="opacity:.8">${f.denACas(v.cas)}</span>` : ""}`;
}