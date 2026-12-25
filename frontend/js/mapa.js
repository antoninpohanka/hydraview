// Interaktivní mapa stanic nad Leafletem (podklad OSM, obrysy povodí, Odra s přítoky a značky podle stavu).
// České stanice ČHMÚ mají kulaté značky, polské stanice IMGW zaoblené čtverce. Viditelnost stanic, Odry a přítoků
// se nastavuje posuvníky v panelu vrstev a pamatuje si ji prohlížeč.

import { ikona } from "./ikony.js";
import * as f from "./format.js";
import { t } from "./jazyk.js";
import { PORADI, STAVY, stav, znacka } from "./stavy.js";
import { barva } from "./graf.js";

const L = window.L;

// výchozí pohled na celé povodí Odry (česká i polská část) před načtením stanic
const UZEMI = [[49.3, 14.1], [54.1, 19.5]];

// obrysy povodí: česká z rozvodnic ČHMÚ (v repozitáři), polská odvozená z HydroBASINS (generuje se lokálně
// skriptem vymez_povodi_imgw.py, kvůli licenci HydroSHEDS není v Gitu, a když chybí, mapa je bez nich)
const OBRYSY = [
  { soubor: "data/povodi.geojson", zdroj: "chmu" },
  { soubor: "data/povodi_imgw.geojson", zdroj: "imgw" },
];
const ZDROJE = ["chmu", "imgw"];

// Vodní vrstvy z OpenStreetMap (ODbL, v repozitáři). Uvedení zdroje pokrývá odkaz na OpenStreetMap v atribuci podkladu.
// Odra je hlavní tok od pramene po Štětínský záliv a východní rameno Odra Wschodnia s Regalicí, na kterém leží
// stanice Gryfino a Regalica Szczecin. Přítoky jsou řeky se stanicemi od pramene po ústí, jejich jezera a záliv.
// Každá vrstva má vlastní podokno nad obrysy povodí (400) a pod značkami stanic (600), aby šla celá ztlumit.
const VODA = {
  reka: { soubor: "data/odra.geojson", poradi: 450, sirka: sirkaReky, popis: popisReky },
  pritoky: { soubor: "data/pritoky.geojson", poradi: 445, sirka: sirkaPritoku, popis: popisPritoku },
};
const VELKA_REKA_KM = 100;   // od téhle délky má přítok o něco silnější čáru

// vrstvy s posuvníkem viditelnosti (v procentech po krocích) a klíč, pod kterým se nastavení ukládá
const VRSTVY = ["stanice", "reka", "pritoky"];
const KROK = 5;
const KLIC_VIDITELNOSTI = "viditelnost-vrstev";

export class Mapa {
  constructor(prvek, { priVyberu, priVyberuPovodi, odsazeni }) {
    this.prvek = prvek;
    this.priVyberu = priVyberu;
    this.priVyberuPovodi = priVyberuPovodi;
    this.odsazeni = odsazeni;
    this.znacky = new Map();
    this.vlastnosti = new Map();
    this.bezSouradnic = 0;
    this.vybrana = null;
    this.viditelne = null;
    this.chybi = new Set();   // vodní vrstvy, jejichž soubor se nenačetl
    this.viditelnost = nactiViditelnost();

    this.mapa = L.map(prvek, { zoomControl: false, doubleClickZoom: false, minZoom: 6, maxZoom: 17 });
    // prázdná plocha SVG s řekami nesmí zakrýt povodí pod sebou, samotné čáry myš dál zachytí
    for (const [vrstva, { poradi }] of Object.entries(VODA)) {
      const podokno = this.mapa.createPane(vrstva);
      podokno.style.zIndex = poradi;
      podokno.style.pointerEvents = "none";
    }
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }).addTo(this.mapa);
    this.mapa.attributionControl.setPrefix('<a href="https://leafletjs.com">Leaflet</a>');
    this.mapa.whenReady(() => this.#atribuce());
    // na mobilu potřebuje CSS skutečnou výšku pruhu atribuce kvůli posunu spodní navigace
    const pruh = this.mapa.attributionControl.getContainer();
    new ResizeObserver(() => {
      const vyska = pruh.offsetHeight;
      if (vyska) document.documentElement.style.setProperty("--vyska-atribuce", vyska + "px");
    }).observe(pruh);
    const podleZoomu = () => prvek.classList.toggle("mapa-oddalena", this.mapa.getZoom() <= 7);
    this.mapa.on("zoomend", podleZoomu);
    this.mapa.on("zoomend", () => this.#sirkyRek());
    this.mapa.fitBounds(UZEMI);
    podleZoomu();
    this.#sirkyRek();
    this.#priblizeni();
    this.#vrstvy();
    this.#legenda();
    this.#dvojdotykZoom(prvek);
    for (const vrstva of VRSTVY) this.#nastavViditelnost(vrstva, this.viditelnost[vrstva]);
  }

  async nactiPovodi() {
    this.povodi = new Map();
    await Promise.all(OBRYSY.map(async ({ soubor, zdroj }) => {
      let data;
      try {
        const odpoved = await fetch(soubor);
        if (!odpoved.ok) return;
        data = await odpoved.json();
      } catch {
        return;
      }
      const vrstva = L.geoJSON(data, {
        style: () => this.#stylPovodi(false),
        interactive: true,
        onEachFeature: (prvek, cast) => {
          const kod = kodPovodi(prvek.properties);
          // bez toho Chrome při kliku zaostří SVG path a sticky tooltip odskočí doprostřed polygonu
          cast._addFocusListeners = () => { };
          cast.bindTooltip(() => popisPovodi(prvek.properties), { sticky: true, direction: "top", offset: [0, -8] });
          cast.on("mouseover", () => cast.setStyle(this.#stylPovodi(true)));
          cast.on("mouseout", () => cast.setStyle(this.#stylPovodi(false)));
          cast.on("click", () => this.priVyberuPovodi?.(kod));
        },
      }).addTo(this.mapa);
      vrstva.bringToBack();
      this.povodi.set(zdroj, vrstva);
    }));
    this.#atribuce();
  }

  #stylPovodi(zvyraznene) {
    return {
      color: zvyraznene ? barva("--md-sys-color-primary", 0.9) : barva("--obrys-povodi", 0.75),
      weight: zvyraznene ? 2.5 : 1.5,
      fillColor: barva("--md-sys-color-primary"),
      fillOpacity: zvyraznene ? 0.1 : 0.035,
    };
  }

  // Řeka jsou dvě čáry nad sebou: širší lem v barvě povrchu ji oddělí od podkladu a užší jádro nese její barvu.
  // Nad nimi je ještě široká neviditelná čára, aby se dalo pohodlně najet i na tenký přítok. Barvy a šířky řídí CSS.
  // Když soubor chybí, mapa je bez dané vrstvy a její posuvník se skryje.
  async nactiVodu() {
    await Promise.all(Object.entries(VODA).map(async ([vrstva, { soubor, popis }]) => {
      let prvky;
      try {
        const odpoved = await fetch(soubor);
        if (!odpoved.ok) throw new Error(`HTTP ${odpoved.status}`);
        prvky = (await odpoved.json()).features;
      } catch {
        this.chybi.add(vrstva);
        this.#aktualizujVrstvy();
        return;
      }
      const toky = new Map(prvky.map(({ properties }) => [properties.kod, properties]));
      const kresba = new Map(prvky.map((prvek) => [prvek, []]));
      const jezera = prvky.filter((prvek) => prvek.geometry.type.endsWith("Polygon"));
      const reky = prvky.filter((prvek) => !jezera.includes(prvek));

      const nakresli = (vyber, trida, volby) => {
        const tridy = ({ properties }) => trida + (properties.km >= VELKA_REKA_KM ? " velka" : "");
        const casti = L.geoJSON(vyber, { pane: vrstva, interactive: false, style: (prvek) => ({ className: tridy(prvek) }), ...volby });
        casti.addTo(this.mapa);
        for (const cast of casti.getLayers()) kresba.get(cast.feature).push(cast.getElement());
      };
      const zvyrazni = (prvek, zapnout) => {
        for (const cast of kresba.get(prvek)) cast.classList.toggle("zvyraznena", zapnout);
      };
      const najeti = {
        interactive: true,
        onEachFeature: (prvek, cast) => {
          cast._addFocusListeners = () => { };
          cast.bindTooltip(() => popis(prvek.properties, toky), { sticky: true, direction: "top", offset: [0, -8] });
          cast.on("mouseover", () => zvyrazni(prvek, true));
          cast.on("mouseout", () => zvyrazni(prvek, false));
          cast.on("click", (udalost) => this.#vyberPovodiPod(udalost.originalEvent));
        },
      };
      nakresli(jezera, "voda-jezero", najeti);
      nakresli(reky, "voda-lem");
      nakresli(reky, "voda-jadro");
      nakresli(reky, "voda-dotyk", { ...najeti, smoothFactor: 3 });
    }));
  }

  #sirkyRek() {
    const zoom = this.mapa.getZoom();
    for (const [vrstva, { sirka }] of Object.entries(VODA)) {
      this.mapa.getPane(vrstva).style.setProperty("--sirka", `${sirka(zoom)}px`);
    }
  }

  // klik na řeku nebo jezero vybere povodí, které leží pod nimi, ať v něm čáry nedělají hluchá místa
  #vyberPovodiPod({ clientX, clientY }) {
    const podMysi = document.elementsFromPoint(clientX, clientY);
    for (const vrstva of this.povodi?.values() ?? []) {
      const cast = vrstva.getLayers().find((c) => podMysi.includes(c.getElement()));
      if (cast) this.priVyberuPovodi?.(kodPovodi(cast.feature.properties));
    }
  }

  prebarvi() {
    for (const vrstva of this.povodi?.values() ?? []) vrstva.setStyle(() => this.#stylPovodi(false));
  }

  preloz() {
    this.#atribuce();
    this.#popisyPriblizeni();
    this.#popisyVrstev();
    this.#popisyLegendy();
    this.#aktualizujLegendu();
    for (const id of this.znacky.keys()) this.#tridy(id);
  }

  #atribuce() {
    const atribuce = this.mapa.attributionControl;
    const casti = [t("Data a rozvodnice", "Data and basin boundaries") +
      ': <a href="https://opendata.chmi.cz/">' + t("ČHMÚ", "CHMI") + "</a>, CC BY 4.0"];
    if ([...this.vlastnosti.values()].some((v) => v.zdroj === "imgw")) {
      casti.push(t("data PL", "Polish data") + ': <a href="https://danepubliczne.imgw.pl/">IMGW-PIB</a> ' +
        t("(zpracováno)", "(processed)"));
    }
    if (this.povodi?.has("imgw")) {
      casti.push(t("povodí PL", "Polish basins") + ': <a href="https://www.hydrosheds.org">HydroSHEDS</a> © WWF');
    }
    const text = casti.join(" · ");
    if (text === this.textAtribuce) return;
    if (this.textAtribuce) atribuce.removeAttribution(this.textAtribuce);
    this.textAtribuce = text;
    atribuce.addAttribution(text);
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
          icon: ikonaZnacky(v.stav, v.zdroj), keyboard: true, title: v.nazev,
          riseOnHover: true, zIndexOffset: vyska(v.stav)
        });
        m.bindTooltip(() => popisZnacky(this.vlastnosti.get(id)), { direction: "top", offset: [0, -14], opacity: 1 });
        m.on("click", () => this.priVyberu(id));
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
    this.#aktualizujLegendu();
    this.#atribuce();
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

  prepocitejVelikost() {
    this.mapa.invalidateSize({ pan: false });
  }

  // jednoruční zoom na mobilu (dvojklepnutí + podržení a tah prstem nahoru/dolů)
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
          const krok = mapa.options.zoomDelta * (u.shiftKey ? 3 : 1);
          if (tlacitko.dataset.smer === "1") mapa.zoomIn(krok); else mapa.zoomOut(krok);
        });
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

  // Panel vrstev i legenda se otevírají tlačítkem a zavírají křížkem. Na počítači jsou otevřené hned, na telefonu
  // se pod sebe nevejdou, a tak otevření jednoho zavře druhý.
  #otevirani(obal) {
    const siroke = window.matchMedia("(min-width: 840px)");
    const prepni = (otevrit) => {
      if (otevrit && !siroke.matches) {
        for (const panel of [this.obalVrstev, this.obalLegendy]) panel?.classList.remove("otevrena");
      }
      obal.classList.toggle("otevrena", otevrit);
    };
    obal.querySelector(".legenda-tlacitko").addEventListener("click", () => prepni(true));
    obal.querySelector(".legenda-hlava button").addEventListener("click", () => prepni(false));
    prepni(siroke.matches);
  }

  // Panel s posuvníky viditelnosti stanic, Odry a přítoků. Vzorek u posuvníku je zároveň legendou dané vrstvy.
  #vrstvy() {
    const Vrstvy = L.Control.extend({
      options: { position: "topright" },
      onAdd: () => {
        const obal = L.DomUtil.create("div", "leaflet-control legenda-obal vrstvy-obal");
        obal.innerHTML = `
          <button class="icon-btn icon-btn-tonal icon-btn-sm ripple focus-ring-outer mapa-tlacitko legenda-tlacitko"
                  type="button"></button>
          <div class="legenda vrstvy" role="region">
            <div class="legenda-hlava"><strong></strong>
              <button class="icon-btn icon-btn-standard icon-btn-xs ripple focus-ring-outer" type="button"></button></div>
            ${VRSTVY.map((vrstva) => `
            <div class="vrstva" data-vrstva="${vrstva}">
              <div class="vrstva-popis">
                <span class="vrstva-vzor" aria-hidden="true">${vrstva === "stanice"
                  ? znacka("normalni", "chmu") + znacka("normalni", "imgw") : vzorReky(vrstva)}</span>
                <label for="viditelnost-${vrstva}"></label>
                <output class="cisla" for="viditelnost-${vrstva}" aria-hidden="true"></output>
              </div>
              <input class="posuvnik" id="viditelnost-${vrstva}" type="range" min="0" max="100" step="${KROK}">
            </div>`).join("")}
          </div>`;
        L.DomEvent.disableClickPropagation(obal);
        L.DomEvent.disableScrollPropagation(obal);
        this.obalVrstev = obal;
        this.#popisyVrstev();
        for (const vstup of obal.querySelectorAll(".posuvnik")) {
          const vrstva = vstup.closest(".vrstva").dataset.vrstva;
          vstup.addEventListener("input", () => this.#nastavViditelnost(vrstva, Number(vstup.value)));
          vstup.addEventListener("change", () => ulozViditelnost(this.viditelnost));
        }
        this.#otevirani(obal);
        return obal;
      },
    });
    new Vrstvy().addTo(this.mapa);
  }

  #popisyVrstev() {
    const obal = this.obalVrstev;
    const otevrit = obal.querySelector(".legenda-tlacitko");
    otevrit.title = t("Viditelnost vrstev", "Layer visibility");
    otevrit.innerHTML = ikona("vrstvy", t("Zobrazit viditelnost vrstev", "Show layer visibility"));
    obal.querySelector(".legenda").setAttribute("aria-label", t("Viditelnost vrstev na mapě", "Map layer visibility"));
    obal.querySelector(".legenda-hlava strong").textContent = t("Viditelnost vrstev", "Layer visibility");
    const zavrit = obal.querySelector(".legenda-hlava button");
    zavrit.title = t("Skrýt panel vrstev", "Hide layer panel");
    zavrit.innerHTML = ikona("zavrit", t("Skrýt panel vrstev", "Hide layer panel"));
    obal.querySelector('[for="viditelnost-stanice"]').textContent = t("Stanice", "Stations");
    obal.querySelector('[for="viditelnost-reka"]').textContent = t("Řeka Odra", "River Odra");
    obal.querySelector('[for="viditelnost-pritoky"]').textContent = t("Přítoky a jezera", "Tributaries and lakes");
    this.#aktualizujVrstvy();
  }

  // posuvníky, procenta a popis hodnoty pro čtečky podle aktuální viditelnosti
  #aktualizujVrstvy() {
    if (!this.obalVrstev) return;
    for (const radek of this.obalVrstev.querySelectorAll(".vrstva")) {
      const vrstva = radek.dataset.vrstva;
      const hodnota = this.viditelnost[vrstva];
      const vstup = radek.querySelector(".posuvnik");
      const text = f.procenta(hodnota / 100);
      vstup.value = String(hodnota);
      vstup.style.setProperty("--podil", String(hodnota / 100));
      vstup.setAttribute("aria-valuetext", text);
      radek.querySelector("output").textContent = text;
      radek.hidden = this.chybi.has(vrstva);
    }
  }

  // Průhlednost vrstvy. Na nule se vrstva skryje úplně, aby se značky nedaly omylem najet myší ani vybrat
  // klávesnicí. Vybraná stanice zůstává vidět i při skrytých stanicích (řeší CSS).
  #nastavViditelnost(vrstva, hodnota) {
    this.viditelnost[vrstva] = hodnota;
    const podil = String(hodnota / 100);
    if (vrstva === "stanice") {
      this.prvek.style.setProperty("--viditelnost-stanic", podil);
      this.prvek.classList.toggle("skryte-stanice", hodnota === 0);
    } else {
      const podokno = this.mapa.getPane(vrstva);
      podokno.style.opacity = podil;
      podokno.style.visibility = hodnota === 0 ? "hidden" : "";
    }
    this.#aktualizujVrstvy();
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
        this.#otevirani(obal);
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

  // Legenda po skupinách: stupně SPA (Česko), výstražný a poplachový stav (Polsko) a stavy společné oběma zemím.
  // U společných stavů ukazuje oba tvary značky, aby bylo vidět, že kruh je ČHMÚ a čtverec IMGW.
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
    const radek = (kod, tvary) => `<div><span class="legenda-tvary">${tvary.map((zdroj) => znacka(kod, zdroj)).join("")}</span>
      <span>${f.bezpecne(stav(kod).nazev)}</span><span class="cisla" style="margin-left:auto">${pocty[kod] ?? 0}</span></div>`;
    const skupina = (zdroj) => PORADI.filter((kod) => STAVY[kod].zdroj === zdroj && (pocty[kod] || vzdy.includes(kod)));
    const casti = [];
    for (const zdroj of ZDROJE.filter((z) => pritomne.has(z))) {
      if (obe) {
        casti.push(`<span class="legenda-skupina">${zdroj === "imgw"
          ? t("Polsko (IMGW), podle vodního stavu", "Poland (IMGW), by water level")
          : t("Česko (ČHMÚ), stupně povodňové aktivity", "Czechia (CHMI), flood levels")}</span>`);
      }
      casti.push(...skupina(zdroj).map((kod) => radek(kod, [zdroj])));
    }
    if (obe) casti.push(`<span class="legenda-skupina">${t("V obou zemích", "In both countries")}</span>`);
    casti.push(...skupina(null).map((kod) => radek(kod, ZDROJE.filter((z) => pritomne.has(z)))));
    if (this.bezSouradnic) {
      casti.push(`<div class="legenda-poznamka"><span>${t("Bez souřadnic, jen v seznamu", "No coordinates, list only")}</span>
        <span class="cisla" style="margin-left:auto">${this.bezSouradnic}</span></div>`);
    }
    this.legendaObsah.classList.toggle("obe", obe);
    this.legendaObsah.innerHTML = casti.join("");
  }
}

// vzorek řeky v panelu vrstev, kreslený stejně jako na mapě (lem a jádro, barvy z CSS)
const vzorReky = (vrstva) => `<svg class="vzor-reky vzor-${vrstva}" viewBox="0 0 32 14">
  <path class="voda-lem" d="M3 9c5-6 9-6 13-2s8 4 13-2"/><path class="voda-jadro" d="M3 9c5-6 9-6 13-2s8 4 13-2"/></svg>`;

// Uložená viditelnost vrstev. Chybějící nebo poškozené hodnoty nahradí 100 %, ostatní omezí na 0–100
// a zaokrouhlí na krok posuvníku.
export function viditelnostZTextu(text) {
  let ulozene = null;
  try { ulozene = JSON.parse(text); } catch { /* poškozený záznam */ }
  return Object.fromEntries(VRSTVY.map((vrstva) => {
    const hodnota = ulozene?.[vrstva];
    return [vrstva, typeof hodnota === "number" && Number.isFinite(hodnota)
      ? Math.min(100, Math.max(0, Math.round(hodnota / KROK) * KROK)) : 100];
  }));
}

function nactiViditelnost() {
  try { return viditelnostZTextu(localStorage.getItem(KLIC_VIDITELNOSTI)); } catch { return viditelnostZTextu(null); }
}

function ulozViditelnost(viditelnost) {
  try { localStorage.setItem(KLIC_VIDITELNOSTI, JSON.stringify(viditelnost)); } catch { /* privátní režim */ }
}

// Šířka jádra čáry v pixelech podle přiblížení. Odra je nejsilnější, přítoky mají asi polovinu a méně
// (velké řeky k tomu v CSS dostanou 0,75 px navíc).
export function sirkaReky(zoom) {
  return Math.min(6, Math.max(4, zoom / 2));
}
export function sirkaPritoku(zoom) {
  return Math.min(2.75, Math.max(1.25, zoom / 2 - 2.75));
}

function popisReky(vlastnosti) {
  if (vlastnosti.cast === "vychodni_rameno") {
    return `<strong>${t("Východní rameno Odry", "Eastern arm of the Odra")}</strong>
      <br><span style="opacity:.8">Odra Wschodnia, Regalica</span>`;
  }
  return `<strong>Odra</strong><br><span style="opacity:.8">${t("od pramene po Štětínský záliv",
    "from the source to the Szczecin Lagoon")}</span>`;
}

const nazevToku = (vlastnosti) => t(vlastnosti.nazev, vlastnosti.nazev_en ?? vlastnosti.nazev);

// kudy voda teče dál: jména toků po proudu až k Odře nebo k moři
export function dalPoProudu(kod, toky) {
  const cesta = [];
  let dal = toky.get(kod).do;
  for (; toky.has(dal); dal = toky.get(dal).do) cesta.push(nazevToku(toky.get(dal)));
  return [...cesta, dal === "more" ? t("Baltské moře", "Baltic Sea") : "Odra"];
}

export function popisPritoku(vlastnosti, toky) {
  const nazev = nazevToku(vlastnosti);
  const druhy = vlastnosti.druhy_nazev && vlastnosti.druhy_nazev !== nazev ? ` (${f.bezpecne(vlastnosti.druhy_nazev)})` : "";
  return `<strong>${f.bezpecne(nazev)}</strong>${druhy}
    <br><span style="opacity:.8">→ ${dalPoProudu(vlastnosti.kod, toky).map(f.bezpecne).join(" → ")}</span>`;
}

function ikonaZnacky(kodStavu, zdroj) {
  return L.divIcon({ className: "mapa-znacka", html: znacka(kodStavu, zdroj), iconSize: [28, 28], iconAnchor: [14, 14] });
}

// závažnější stavy kreslíme navrch
function vyska(kodStavu) {
  return (PORADI.length - PORADI.indexOf(kodStavu)) * 100;
}

// česká povodí mají kód ve vlastnosti chp_2, polská v kod
const kodPovodi = (vlastnosti) => vlastnosti.chp_2 ?? vlastnosti.kod;

function popisPovodi(vlastnosti) {
  const kod = kodPovodi(vlastnosti);
  const polsky = vlastnosti.nazev_pl ? `<br><span style="opacity:.8">${f.bezpecne(vlastnosti.nazev_pl)}</span>` : "";
  return `<strong>${f.bezpecne(kod)}</strong> ${f.bezpecne(f.nazevPovodi(kod, vlastnosti.nazev))}${polsky}`;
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