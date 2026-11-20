// Mapa (Leaflet 1.9): podklad OpenStreetMap, obrys povodí a stanice obarvené podle stavu.
// Značky se při obnově dat jen upraví, nevznikají znovu: mapa tak při obnově neblikne.

import { ikona } from "./ikony.js";
import * as f from "./format.js";
import { t } from "./jazyk.js";
import { PORADI, stav, znacka } from "./stavy.js";
import { barva } from "./graf.js";

const L = window.L;

// Celé zájmové území včetně Liberecka, než přijdou stanice (pak se mapa přizpůsobí jim).
const UZEMI = [[49.4, 14.7], [51.05, 18.9]];

export class Mapa {
  // priVyberu(id): klik na stanici; priVyberuPovodi(kod): klik na obrys povodí; odsazeni(): {x, y} kolik pixelů zakrývá panel
  constructor(prvek, { priVyberu, priVyberuPovodi, odsazeni }) {
    this.priVyberu = priVyberu;
    this.priVyberuPovodi = priVyberuPovodi;
    this.odsazeni = odsazeni;
    this.znacky = new Map();                 // id stanice -> L.marker
    this.vlastnosti = new Map();             // id stanice -> poslední vlastnosti z API
    this.vybrana = null;
    this.viditelne = null;                   // null = všechny, jinak Set id

    this.mapa = L.map(prvek, { zoomControl: false, doubleClickZoom: false, minZoom: 6, maxZoom: 17 });
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }).addTo(this.mapa);
    this.mapa.attributionControl.setPrefix('<a href="https://leafletjs.com">Leaflet</a>');
    // až po podkladu (ten svou atribuci přidá, až má mapa výřez): po změně jazyka se vlastní text
    // přidává znovu na konec, takže pořadí zůstane stejné jako po načtení
    this.mapa.whenReady(() => this.#atribuce());
    // Na telefonu je atribuce pruh u spodní hrany a lišta záložek nad ním (aplikace.css). Výšku
    // pruhu (jeden nebo dva řádky podle šířky a jazyka) dostane CSS; 0 = mapa je skrytá, nechat.
    const pruh = this.mapa.attributionControl.getContainer();
    new ResizeObserver(() => {
      const vyska = pruh.offsetHeight;
      if (vyska) document.documentElement.style.setProperty("--vyska-atribuce", vyska + "px");
    }).observe(pruh);
    // při malém přiblížení (celé povodí na telefonu) menší značky, viz aplikace.css
    const podleZoomu = () => prvek.classList.toggle("mapa-oddalena", this.mapa.getZoom() <= 7);
    this.mapa.on("zoomend", podleZoomu);
    this.mapa.fitBounds(UZEMI);
    podleZoomu();
    this.#priblizeni();
    this.#legenda();
    this.#dvojdotykZoom(prvek);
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
        // Leaflet jinak na SVG <path> pověsí posluchač focus, kvůli kterému Chrome při stisku myši
        // prvek zaostří a přesune sticky popisek od kurzoru do středu polygonu povodí
        vrstva._addFocusListeners = () => { };
        vrstva.bindTooltip(() => popisPovodi(prvek.properties), { sticky: true, direction: "top", offset: [0, -8] });
        vrstva.on("mouseover", () => vrstva.setStyle(this.#stylPovodi(true)));
        vrstva.on("mouseout", () => vrstva.setStyle(this.#stylPovodi(false)));
        vrstva.on("click", () => this.priVyberuPovodi?.(prvek.properties.chp_2));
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

  // Po změně jazyka. Popisky stanic a povodí jsou funkce, při dalším najetí myší se
  // napíšou v novém jazyce samy.
  preloz() {
    this.#atribuce();
    this.#popisyPriblizeni();
    this.#popisyLegendy();
    this.#aktualizujLegendu();
    for (const id of this.znacky.keys()) this.#tridy(id);
  }

  #atribuce() {
    const atribuce = this.mapa.attributionControl;
    if (this.textAtribuce) atribuce.removeAttribution(this.textAtribuce);
    this.textAtribuce = t("Data a rozvodnice", "Data and basin boundaries") +
      ': <a href="https://opendata.chmi.cz/">' + t("ČHMÚ", "CHMI") + "</a>, CC BY 4.0";
    atribuce.addAttribution(this.textAtribuce);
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
        m = L.marker([lat, lon], {
          icon: ikonaZnacky(v.stav), keyboard: true, title: v.nazev,
          riseOnHover: true, zIndexOffset: vyska(v.stav)
        });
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

  // Telefon: otevřený panel zakrývá skoro celou mapu, přiblížení by nebylo vidět a animace by
  // běžela zároveň s vyjížděním panelu. Stanice mimo výřez mapy se jen přesune doprostřed, bez
  // animace, aby byla vidět po zavření panelu; stanice ve výřezu (klik na mapě) se nechá být.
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

  prepocitejVelikost() {
    this.mapa.invalidateSize({ pan: false });
  }

  // Jednoruční přiblížení na telefonu (jako Google Maps / Mapy.com): dvojité klepnutí s podržením
  // druhého dotyku a tažením prstu dolů (přiblížit) nebo nahoru (oddálit). Prostý dvojklik
  // bez tažení mapu nepřibližuje (doubleClickZoom je vypnuté).
  #dvojdotykZoom(prvek) {
    const mapa = this.mapa;
    let prvniDotyk = null;
    let aktivni = null;
    let vypnuteTazeni = false;
    let potlacKlikDo = 0;

    const obnovTazeni = () => {
      if (!vypnuteTazeni) return;
      mapa.dragging.enable();
      vypnuteTazeni = false;
    };

    const ukonci = (dokoncitZoom) => {
      const stav = aktivni;
      aktivni = null;
      if (stav?.animRequest) L.Util.cancelAnimFrame(stav.animRequest);
      obnovTazeni();
      if (!stav?.moved) return;
      potlacKlikDo = Date.now() + 350;
      if (!dokoncitZoom) return;
      if (mapa.options.zoomAnimation) mapa._animateZoom(stav.center, stav.zoom, true, false);
      else mapa._move(stav.center, stav.zoom)._moveEnd(true);
    };

    prvek.addEventListener("click", (u) => {
      if (Date.now() < potlacKlikDo) u.stopPropagation();
    }, true);

    prvek.addEventListener("touchstart", (u) => {
      if (u.touches.length !== 1 || mapa._animatingZoom) {
        prvniDotyk = null;
        if (aktivni) ukonci(true);
        return;
      }
      if (u.target.closest(".leaflet-control, .mapa-znacka")) {
        prvniDotyk = null;
        return;
      }
      const dotyk = u.touches[0];
      const ted = Date.now();
      if (prvniDotyk?.skoncil && ted - prvniDotyk.cas < 350
        && Math.hypot(dotyk.clientX - prvniDotyk.x, dotyk.clientY - prvniDotyk.y) < 40) {
        prvniDotyk = null;
        const zoom = mapa.getZoom();
        aktivni = { startY: dotyk.clientY, startZoom: zoom, center: mapa.getCenter(), zoom, moved: false, animRequest: null };
        if (mapa.dragging.enabled()) {
          mapa.dragging.disable();
          vypnuteTazeni = true;
        }
        mapa._stop();
      } else {
        prvniDotyk = { cas: ted, x: dotyk.clientX, y: dotyk.clientY, skoncil: false };
      }
    }, { passive: true });

    prvek.addEventListener("touchmove", (u) => {
      if (prvniDotyk && !prvniDotyk.skoncil) {
        const dotyk = u.touches[0];
        if (!dotyk || Math.hypot(dotyk.clientX - prvniDotyk.x, dotyk.clientY - prvniDotyk.y) > 12) prvniDotyk = null;
      }
      if (!aktivni || u.touches.length !== 1) return;
      u.preventDefault();
      const y = u.touches[0].clientY;
      if (!aktivni.moved) {
        if (Math.abs(y - aktivni.startY) < 6) return;
        aktivni.moved = true;
        aktivni.startY = y;
        mapa._moveStart(true, false);
        return;
      }
      let novyZoom = aktivni.startZoom + (y - aktivni.startY) / 100;
      const min = mapa.getMinZoom();
      const max = mapa.getMaxZoom();
      if (novyZoom > max || novyZoom < min) {
        novyZoom = Math.max(min, Math.min(max, novyZoom));
        aktivni.startZoom = novyZoom;
        aktivni.startY = y;
      }
      aktivni.zoom = novyZoom;
      if (aktivni.animRequest) L.Util.cancelAnimFrame(aktivni.animRequest);
      aktivni.animRequest = L.Util.requestAnimFrame(() => {
        if (aktivni) mapa._move(aktivni.center, aktivni.zoom, { pinch: true, round: false });
      });
    }, { passive: false });

    const konecDotyku = (u) => {
      if (prvniDotyk && !prvniDotyk.skoncil) {
        if (u.type === "touchcancel" || Date.now() - prvniDotyk.cas > 250) prvniDotyk = null;
        else prvniDotyk.skoncil = true;
      }
      if (aktivni) ukonci(true);
    };
    prvek.addEventListener("touchend", konecDotyku, { passive: true });
    prvek.addEventListener("touchcancel", konecDotyku, { passive: true });
  }

  // Přiblížení a oddálení stejnými tlačítky jako legenda. Vestavěná tlačítka Leafletu mají
  // vlastní rozměry (v dnešních prohlížečích 30 px) a vlastní vzhled neaktivního tlačítka.
  #priblizeni() {
    const Priblizeni = L.Control.extend({
      options: { position: "topright" },
      onAdd: (mapa) => {
        const obal = L.DomUtil.create("div", "leaflet-control mapa-priblizeni");
        obal.setAttribute("role", "group");
        obal.innerHTML = `
          <button class="icon-btn icon-btn-tonal icon-btn-sm ripple focus-ring-outer mapa-tlacitko" type="button"
                  data-smer="1"></button>
          <button class="icon-btn icon-btn-tonal icon-btn-sm ripple focus-ring-outer mapa-tlacitko" type="button"
                  data-smer="-1"></button>`;
        this.obalPriblizeni = obal;
        this.#popisyPriblizeni();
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

  #popisyPriblizeni() {
    const obal = this.obalPriblizeni;
    obal.setAttribute("aria-label", t("Přiblížení mapy", "Map zoom"));
    for (const tlacitko of obal.querySelectorAll("button")) {
      const [jmeno, popis] = tlacitko.dataset.smer === "1" ? ["pridat", t("Přiblížit", "Zoom in")]
        : ["odebrat", t("Oddálit", "Zoom out")];
      tlacitko.title = popis;
      tlacitko.innerHTML = ikona(jmeno, popis);
    }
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

  #popisyLegendy() {
    const obal = this.obalLegendy;
    const otevrit = obal.querySelector(".legenda-tlacitko");
    otevrit.title = t("Legenda", "Legend");
    otevrit.innerHTML = ikona("napoveda", t("Zobrazit legendu", "Show the legend"));
    obal.querySelector(".legenda").setAttribute("aria-label", t("Legenda stavů", "Status legend"));
    obal.querySelector(".legenda-hlava strong").textContent = t("Stav stanic", "Station status");
    const zavrit = obal.querySelector(".legenda-hlava button");
    zavrit.title = t("Schovat legendu", "Hide the legend");
    zavrit.innerHTML = ikona("zavrit", t("Schovat legendu", "Hide the legend"));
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

function popisPovodi(vlastnosti) {
  return `<strong>${f.bezpecne(vlastnosti.chp_2)}</strong> ${f.bezpecne(f.nazevPovodi(vlastnosti.chp_2, vlastnosti.nazev))}`;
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