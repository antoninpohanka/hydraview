// Mapa (Leaflet 1.9): podklad OpenStreetMap, obrys povodí a stanice obarvené podle stavu.
// Značky se při obnově dat jen upraví, nevznikají znovu: mapa tak při obnově neblikne.

import { ikona } from "./ikony.js";
import * as f from "./format.js";
import { PORADI, stav, znacka } from "./stavy.js";
import { barva } from "./graf.js";

const L = window.L;

// Celé zájmové území včetně Liberecka, než přijdou stanice (pak se mapa přizpůsobí jim).
const UZEMI = [[49.4, 14.7], [51.05, 18.9]];

export class Mapa {
  // priVyberu(id): klik na stanici; odsazeni(): {x, y} kolik pixelů zakrývá panel
  constructor(prvek, { priVyberu, odsazeni }) {
    this.priVyberu = priVyberu;
    this.odsazeni = odsazeni;
    this.znacky = new Map();                 // id stanice -> L.marker
    this.vlastnosti = new Map();             // id stanice -> poslední vlastnosti z API
    this.vybrana = null;
    this.viditelne = null;                   // null = všechny, jinak Set id

    this.mapa = L.map(prvek, { zoomControl: false, minZoom: 6, maxZoom: 17 });
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }).addTo(this.mapa);
    this.mapa.attributionControl.setPrefix('<a href="https://leafletjs.com">Leaflet</a>');
    this.mapa.attributionControl.addAttribution(
      'Data a rozvodnice: <a href="https://opendata.chmi.cz/">ČHMÚ</a>, CC BY 4.0');
    // při malém přiblížení (celé povodí na telefonu) menší značky, viz aplikace.css
    const podleZoomu = () => prvek.classList.toggle("mapa-oddalena", this.mapa.getZoom() <= 7);
    this.mapa.on("zoomend", podleZoomu);
    this.mapa.fitBounds(UZEMI);
    podleZoomu();
    this.#priblizeni();
    this.#legenda();
  }

  async nactiPovodi() {
    let data;
    try {
      const odpoved = await fetch("data/povodi.geojson");
      if (!odpoved.ok) return;
      data = await odpoved.json();
    } catch {
      return;                                // obrys je jen podklad, bez něj mapa funguje
    }
    this.povodi = L.geoJSON(data, {
      style: () => this.#stylPovodi(false),
      interactive: true,
      onEachFeature: (prvek, vrstva) => {
        vrstva.bindTooltip(`<strong>${f.bezpecne(prvek.properties.chp_2)}</strong> ${f.bezpecne(prvek.properties.nazev)}`,
                           { sticky: true, direction: "top", offset: [0, -8] });
        vrstva.on("mouseover", () => vrstva.setStyle(this.#stylPovodi(true)));
        vrstva.on("mouseout", () => vrstva.setStyle(this.#stylPovodi(false)));
      },
    }).addTo(this.mapa);
    this.povodi.bringToBack();
  }

  #stylPovodi(zvyraznene) {
    return {
      color: barva("--md-sys-color-primary", zvyraznene ? 0.9 : 0.55),
      weight: zvyraznene ? 2.5 : 1.5,
      fillColor: barva("--md-sys-color-primary"),
      fillOpacity: zvyraznene ? 0.1 : 0.035,
    };
  }

  // Barvy obrysu po přepnutí světlého a tmavého režimu (značky si poradí samy přes CSS).
  prebarvi() {
    this.povodi?.setStyle(() => this.#stylPovodi(false));
  }

  // prvky: features z /api/stanice
  zobrazStanice(prvky) {
    const nove = new Set();
    for (const prvek of prvky) {
      if (!prvek.geometry) continue;                   // stanice bez souřadnic na mapu nejde
      const id = prvek.id;
      const v = prvek.properties;
      nove.add(id);
      const [lon, lat] = prvek.geometry.coordinates;
      const minule = this.vlastnosti.get(id);
      let m = this.znacky.get(id);
      if (!m) {
        m = L.marker([lat, lon], { icon: ikonaZnacky(v.stav), keyboard: true, title: v.nazev,
                                   riseOnHover: true, zIndexOffset: vyska(v.stav) });
        m.bindTooltip(() => popisZnacky(this.vlastnosti.get(id)), { direction: "top", offset: [0, -14], opacity: 1 });
        m.on("click", () => this.priVyberu(id));
        m.on("add", () => this.#tridy(id));
        m.addTo(this.mapa);
        this.znacky.set(id, m);
      } else {
        if (minule?.stav !== v.stav) {
          m.setIcon(ikonaZnacky(v.stav));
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
    this.#aktualizujLegendu();
  }

  #tridy(id) {
    const prvek = this.znacky.get(id)?.getElement();
    if (!prvek) return;
    prvek.classList.toggle("vybrana", id === this.vybrana);
    // vybraná stanice se neztlumí, i když ji filtr seznamu zrovna skrývá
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
    // střed posunutý o polovinu panelu, aby stanice nebyla schovaná pod ním
    const bod = this.mapa.project(m.getLatLng(), zoom).subtract([x / 2, -y / 2]);
    this.mapa.flyTo(this.mapa.unproject(bod, zoom), zoom, { duration: 0.6 });
  }

  zobrazVse() {
    const body = [...this.znacky.values()].map((m) => m.getLatLng());
    if (!body.length) return;
    const { x, y } = this.odsazeni();
    this.mapa.fitBounds(L.latLngBounds(body), { paddingTopLeft: [x + 24, 24], paddingBottomRight: [64, y + 24],
                                               maxZoom: 11 });
  }

  prepocitejVelikost() {
    this.mapa.invalidateSize({ pan: false });
  }

  // Přiblížení a oddálení stejnými tlačítky jako legenda. Vestavěná tlačítka Leafletu mají
  // vlastní rozměry (v dnešních prohlížečích 30 px) a vlastní vzhled neaktivního tlačítka.
  #priblizeni() {
    const Priblizeni = L.Control.extend({
      options: { position: "topright" },
      onAdd: (mapa) => {
        const obal = L.DomUtil.create("div", "leaflet-control mapa-priblizeni");
        obal.setAttribute("role", "group");
        obal.setAttribute("aria-label", "Přiblížení mapy");
        obal.innerHTML = [[1, "pridat", "Přiblížit"], [-1, "odebrat", "Oddálit"]].map(([smer, jmeno, popis]) => `
          <button class="icon-btn icon-btn-tonal icon-btn-sm ripple focus-ring-outer mapa-tlacitko" type="button"
                  data-smer="${smer}" title="${popis}">${ikona(jmeno, popis)}</button>`).join("");
        L.DomEvent.disableClickPropagation(obal);
        L.DomEvent.disableScrollPropagation(obal);
        const tlacitka = [...obal.querySelectorAll("button")];
        obal.addEventListener("click", (u) => {
          const tlacitko = u.target.closest("button");
          if (!tlacitko || tlacitko.getAttribute("aria-disabled") === "true") return;
          const krok = mapa.options.zoomDelta * (u.shiftKey ? 3 : 1);     // se Shiftem o tři stupně, jako v Leafletu
          if (tlacitko.dataset.smer === "1") mapa.zoomIn(krok); else mapa.zoomOut(krok);
        });
        // na nejbližším a nejvzdálenějším stupni tlačítko zešedne; aria-disabled místo disabled,
        // aby z něj nespadlo zaměření klávesnice
        const podleZoomu = () => {
          for (const tlacitko of tlacitka) {
            const naKraji = tlacitko.dataset.smer === "1" ? mapa.getZoom() >= mapa.getMaxZoom()
                                                          : mapa.getZoom() <= mapa.getMinZoom();
            tlacitko.classList.toggle("disabled", naKraji);
            tlacitko.setAttribute("aria-disabled", String(naKraji));
          }
        };
        mapa.on("zoomend zoomlevelschange", podleZoomu);
        podleZoomu();
        return obal;
      },
    });
    new Priblizeni().addTo(this.mapa);
  }

  #legenda() {
    const Legenda = L.Control.extend({
      // vpravo nahoře pod tlačítky přiblížení: povodí se táhne od severozápadu k jihovýchodu,
      // takže dole vpravo by legenda zakryla stanice na Ostravici a Olši
      options: { position: "topright" },
      onAdd: () => {
        const obal = L.DomUtil.create("div", "leaflet-control legenda-obal");
        obal.innerHTML = `
          <button class="icon-btn icon-btn-tonal icon-btn-sm ripple focus-ring-outer mapa-tlacitko legenda-tlacitko"
                  type="button" title="Legenda">${ikona("napoveda", "Zobrazit legendu")}</button>
          <div class="legenda" role="region" aria-label="Legenda stavů">
            <div class="legenda-hlava"><strong>Stav stanic</strong>
              <button class="icon-btn icon-btn-standard icon-btn-xs ripple focus-ring-outer" type="button"
                      title="Schovat legendu">${ikona("zavrit", "Schovat legendu")}</button></div>
            <div class="legenda-radky"></div>
          </div>`;
        L.DomEvent.disableClickPropagation(obal);
        L.DomEvent.disableScrollPropagation(obal);
        this.legendaObsah = obal.querySelector(".legenda-radky");
        const prepni = (otevrit) => obal.classList.toggle("otevrena", otevrit);
        obal.querySelector(".legenda-tlacitko").addEventListener("click", () => prepni(true));
        obal.querySelector(".legenda-hlava button").addEventListener("click", () => prepni(false));
        // na širokém displeji je legenda hned vidět, na telefonu by zakryla mapu
        prepni(window.matchMedia("(min-width: 840px)").matches);
        return obal;
      },
    });
    new Legenda().addTo(this.mapa);
  }

  #aktualizujLegendu() {
    if (!this.legendaObsah) return;
    const pocty = {};
    for (const v of this.vlastnosti.values()) pocty[v.stav] = (pocty[v.stav] ?? 0) + 1;
    this.legendaObsah.innerHTML = PORADI
      .filter((kod) => pocty[kod] || ["normalni", "spa1", "spa2", "spa3", "sucho"].includes(kod))
      .map((kod) => `<div>${znacka(kod)}<span>${f.bezpecne(stav(kod).nazev)}</span>
                       <span class="cisla" style="margin-left:auto">${pocty[kod] ?? 0}</span></div>`).join("");
  }
}

function ikonaZnacky(kodStavu) {
  return L.divIcon({ className: "mapa-znacka", html: znacka(kodStavu), iconSize: [28, 28], iconAnchor: [14, 14] });
}

// Vážnější stav kreslit navrch: když se značky překrývají, vidět má být ta s povodní.
function vyska(kodStavu) {
  return (PORADI.length - PORADI.indexOf(kodStavu)) * 100;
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
