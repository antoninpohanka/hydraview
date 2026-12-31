// Společný základ map v záložkách Mapa a Analýza nad Leafletem (OSM podklad, obrysy povodí, vodní toky a panel vrstev).
// Vstupní data jsou ve WGS 84 (EPSG:4326), Leaflet je promítá do Web Mercatoru (EPSG:3857) až při vykreslení.

import { ikona } from "./ikony.js";
import * as f from "./format.js";
import { t } from "./jazyk.js";
import { znacka } from "./stavy.js";
import { barva } from "./graf.js";

const L = window.L;

// výchozí pohled na celé povodí Odry (česká i polská část) před načtením stanic
const UZEMI = [[49.3, 14.1], [54.1, 19.5]];

// česká povodí jsou z ČHMÚ v repu, polská z HydroBASINS (generuje vymez_povodi_imgw.py, kvůli licenci mimo Git)
const OBRYSY = [
  { soubor: "data/povodi.geojson", zdroj: "chmu" },
  { soubor: "data/povodi_imgw.geojson", zdroj: "imgw" },
];

// vodní toky z OpenStreetMap, vlastní podokna nad povodími (400) a pod stanicemi (600) kvůli průhlednosti
const VODA = {
  reka: { soubor: "data/odra.geojson", poradi: 450, sirka: sirkaReky, popis: popisReky },
  pritoky: { soubor: "data/pritoky.geojson", poradi: 445, sirka: sirkaPritoku, popis: popisPritoku },
};
const VELKA_REKA_KM = 100;   // od téhle délky má přítok o něco silnější čáru

const KROK = 5;   // krok posuvníků viditelnosti v procentech
const NAZVY_VRSTEV = {
  stanice: () => t("Stanice", "Stations"),
  reka: () => t("Řeka Odra", "River Odra"),
  pritoky: () => t("Přítoky a jezera", "Tributaries and lakes"),
};

// soubory s obrysy a řekami potřebují obě mapy, stahují se jen jednou
const nactene = new Map();
function nactiGeojson(soubor) {
  if (!nactene.has(soubor)) {
    const slib = fetch(soubor).then((odpoved) => {
      if (!odpoved.ok) throw new Error(`HTTP ${odpoved.status}`);
      return odpoved.json();
    });
    slib.catch(() => nactene.delete(soubor));   // po výpadku sítě to zkusíme znovu
    nactene.set(soubor, slib);
  }
  return nactene.get(soubor);
}

// výběr stanice myší i klávesnicí (Leaflet dává značce roli tlačítka, ale na Enter a mezerník sám nereaguje)
export function naVyber(znackaMapy, vyber) {
  znackaMapy.on("click", vyber);
  znackaMapy.on("keydown", ({ originalEvent: u }) => {
    if (u.key !== "Enter" && u.key !== " ") return;
    u.preventDefault();
    vyber();
  });
}

export class ZakladMapy {
  #popisky = null;

  // viditelnost: vrstvy s posuvníkem v pořadí v panelu a jejich výchozí hodnota v procentech
  // klic: pod čím si prohlížeč nastavení posuvníků pamatuje, predpona: odlišuje id posuvníků, když jsou mapy dvě
  constructor(prvek, { viditelnost, klic, predpona = "", dvojdotykZoom = true }) {
    this.prvek = prvek;
    this.klic = klic;
    this.predpona = predpona;
    this.vrstvy = Object.keys(viditelnost);
    this.viditelnost = nactiViditelnost(klic, viditelnost);
    this.chybi = new Set();        // vodní vrstvy, jejichž soubor se nenačetl
    this.povodi = new Map();       // poskytovatel -> vrstva Leafletu s obrysy
    this.poskytovatele = new Set();   // čí stanice mapa ukazuje (kvůli uvedení zdroje)

    this.mapa = L.map(prvek, {
      zoomControl: false, doubleClickZoom: false, minZoom: 6, maxZoom: 17,
      zoomSnap: 0.5, zoomDelta: 0.5, wheelPxPerZoomLevel: 180,
    });
    this.#popisky = hlidejPopisky(this.mapa, prvek, L);
    // prázdná plocha SVG s řekami nesmí zakrýt povodí pod sebou, samotné čáry myš dál zachytí
    for (const [vrstva, { poradi }] of Object.entries(VODA)) this.pridejPodokno(vrstva, poradi);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }).addTo(this.mapa);
    this.mapa.attributionControl.setPrefix('<a href="https://leafletjs.com">Leaflet</a>');
    this.mapa.whenReady(() => this.atribuce());
    const podleZoomu = () => prvek.classList.toggle("mapa-oddalena", this.mapa.getZoom() <= 7);
    this.mapa.on("zoomend", podleZoomu);
    this.mapa.on("zoomend", () => this.#sirkyRek());
    this.mapa.fitBounds(UZEMI);
    podleZoomu();
    this.#sirkyRek();
    this.#priblizeni();
    this.#panelVrstev();
    this.#meritko();
    if (dvojdotykZoom) this.#dvojdotykZoom(prvek);
  }

  zavriPopisek() {
    this.#popisky?.zavri();
  }

  pridejPodokno(jmeno, poradi) {
    const podokno = this.mapa.createPane(jmeno);
    podokno.style.zIndex = poradi;
    podokno.style.pointerEvents = "none";
    return podokno;
  }

  // Háčky pro potomky

  // jestli je na panely vrstev a legendy dost místa, aby byly otevřené hned a obě najednou
  get siroka() {
    return window.matchMedia("(min-width: 840px)").matches;
  }

  vzorStanic() {
    return znacka("normalni", "chmu") + znacka("normalni", "imgw");
  }

  // chování jednoho obrysu povodí (popisek, zvýraznění, klik)
  naObrysu() { }

  // klik na řeku nebo jezero
  naVode() { }

  // Obrysy povodí a řeky

  async nactiPovodi() {
    await Promise.all(OBRYSY.map(async ({ soubor, zdroj }) => {
      let data;
      try { data = await nactiGeojson(soubor); } catch { return; }
      const vrstva = L.geoJSON(data, {
        style: () => this.stylPovodi(false),
        interactive: true,
        onEachFeature: (prvek, cast) => {
          // bez toho Chrome při kliku zaostří SVG path a sticky tooltip odskočí doprostřed polygonu
          cast._addFocusListeners = () => { };
          this.naObrysu(prvek, cast);
        },
      }).addTo(this.mapa);
      vrstva.bringToBack();
      this.povodi.set(zdroj, vrstva);
    }));
    this.atribuce();
  }

  stylPovodi(zvyraznene) {
    return {
      color: zvyraznene ? barva("--md-sys-color-primary", 0.9) : barva("--obrys-povodi", 0.75),
      weight: zvyraznene ? 2.5 : 1.5,
      fillColor: barva("--md-sys-color-primary"),
      fillOpacity: zvyraznene ? 0.1 : 0.035,
    };
  }

  // řeka má podkladový lem, barevné jádro a navrchu širší neviditelnou zónu pro snazší najetí myší
  async nactiVodu() {
    await Promise.all(Object.entries(VODA).map(async ([vrstva, { soubor, popis }]) => {
      let prvky;
      try {
        prvky = (await nactiGeojson(soubor)).features;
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
          cast.on("click", (udalost) => this.naVode(udalost.originalEvent));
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

  // Změna motivu, jazyka a velikosti

  prebarvi() {
    for (const vrstva of this.povodi.values()) vrstva.setStyle(() => this.stylPovodi(false));
  }

  preloz() {
    this.atribuce();
    this.#popisyPriblizeni();
    this.#popisyVrstev();
    this.#popisMeritka();
  }

  prepocitejVelikost() {
    this.mapa.invalidateSize({ pan: false });
  }

  atribuce() {
    const atribuce = this.mapa.attributionControl;
    const casti = [t("Data a rozvodnice", "Data and basin boundaries") +
      ': <a href="https://opendata.chmi.cz/">' + t("ČHMÚ", "CHMI") + "</a>, CC BY 4.0"];
    if (this.poskytovatele.has("imgw")) {
      casti.push(t("data PL", "Polish data") + ': <a href="https://danepubliczne.imgw.pl/">IMGW-PIB</a> ' +
        t("(zpracováno)", "(processed)"));
    }
    if (this.povodi.has("imgw")) {
      casti.push(t("povodí PL", "Polish basins") + ': <a href="https://www.hydrosheds.org">HydroSHEDS</a> © WWF');
    }
    const text = casti.join(" · ");
    if (text === this.textAtribuce) return;
    if (this.textAtribuce) atribuce.removeAttribution(this.textAtribuce);
    this.textAtribuce = text;
    atribuce.addAttribution(text);
  }

  // délku měřítka počítá Leaflet pro střed mapy, ve Web Mercatoru se se šířkou mění
  #meritko() {
    const meritko = L.control.scale({ position: "bottomright", imperial: false, maxWidth: 110 }).addTo(this.mapa);
    this.obalMeritka = meritko.getContainer();
    this.#popisMeritka();
  }

  #popisMeritka() {
    this.obalMeritka.title = t("Měřítko platí pro střed mapy. V projekci Web Mercator se se zeměpisnou šířkou mění.",
      "The scale applies to the centre of the map. In the Web Mercator projection it varies with latitude.");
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
      const cilovyZoom = mapa._limitZoom(stav.zoom);
      if (mapa.options.zoomAnimation) mapa._animateZoom(stav.center, cilovyZoom, true, false);
      else mapa._resetView(stav.center, cilovyZoom);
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

  // na desktopu jsou panely otevřené hned, na mobilu se navzájem zavírají (při zúžení se sbalí, po rozšíření se vrátí)
  otevirani(obal) {
    if (!this.panely) {
      this.panely = [];
      let bylaSiroka = this.siroka;
      let otevrene = [];
      new ResizeObserver(() => {
        // mapa na skryté záložce má nulovou šířku, ta se za zúžení nepočítá
        if (!this.prvek.offsetWidth || this.siroka === bylaSiroka) return;
        bylaSiroka = !bylaSiroka;
        if (!bylaSiroka) otevrene = this.panely.filter((panel) => panel.classList.contains("otevrena"));
        for (const panel of otevrene) panel.classList.toggle("otevrena", bylaSiroka);
      }).observe(this.prvek);
    }
    this.panely.push(obal);
    const otevritBtn = obal.querySelector(".legenda-tlacitko");
    const zavritBtn = obal.querySelector(".legenda-hlava button");
    const prepni = (otevrit, presunFokus = false) => {
      if (otevrit && !this.siroka) for (const panel of this.panely) panel.classList.remove("otevrena");
      obal.classList.toggle("otevrena", otevrit);
      if (presunFokus) (otevrit ? zavritBtn : otevritBtn)?.focus();
    };
    otevritBtn.addEventListener("click", () => prepni(true, true));
    zavritBtn.addEventListener("click", () => prepni(false, true));
    prepni(this.siroka);
  }

  // panel s posuvníky viditelnosti vrstev a jejich vzorky
  #panelVrstev() {
    const vzor = (vrstva) => (vrstva === "stanice" ? this.vzorStanic() : vzorReky(vrstva));
    const Vrstvy = L.Control.extend({
      options: { position: "topright" },
      onAdd: () => {
        const obal = L.DomUtil.create("div", "leaflet-control legenda-obal vrstvy-obal");
        const id = (vrstva) => `${this.predpona}viditelnost-${vrstva}`;
        obal.innerHTML = `
          <button class="icon-btn icon-btn-tonal icon-btn-sm ripple focus-ring-outer mapa-tlacitko legenda-tlacitko"
                  type="button"></button>
          <div class="legenda vrstvy" role="region">
            <div class="legenda-hlava"><strong></strong>
              <button class="icon-btn icon-btn-standard icon-btn-xs ripple focus-ring-outer" type="button"></button></div>
            ${this.vrstvy.map((vrstva) => `
            <div class="vrstva" data-vrstva="${vrstva}">
              <div class="vrstva-popis">
                <span class="vrstva-vzor" aria-hidden="true">${vzor(vrstva)}</span>
                <label for="${id(vrstva)}"></label>
                <output class="cisla" for="${id(vrstva)}" aria-hidden="true"></output>
              </div>
              <input class="posuvnik" id="${id(vrstva)}" type="range" min="0" max="100" step="${KROK}">
            </div>`).join("")}
          </div>`;
        L.DomEvent.disableClickPropagation(obal);
        L.DomEvent.disableScrollPropagation(obal);
        this.obalVrstev = obal;
        this.#popisyVrstev();
        for (const vstup of obal.querySelectorAll(".posuvnik")) {
          const vrstva = vstup.closest(".vrstva").dataset.vrstva;
          vstup.addEventListener("input", () => this.nastavViditelnost(vrstva, Number(vstup.value)));
          vstup.addEventListener("change", () => ulozViditelnost(this.klic, this.viditelnost));
        }
        this.otevirani(obal);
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
    for (const radek of obal.querySelectorAll(".vrstva")) {
      radek.querySelector("label").textContent = NAZVY_VRSTEV[radek.dataset.vrstva]();
    }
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

  // na nule vrstvu úplně skryjeme, aby nechytala myš ani fokus (vybranou stanici drží CSS)
  nastavViditelnost(vrstva, hodnota) {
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
    if (hodnota === 0) this.#popisky?.zavri();
    this.#aktualizujVrstvy();
  }

  // potomek zavolá, až má všechna podokna
  obnovViditelnost() {
    for (const vrstva of this.vrstvy) this.nastavViditelnost(vrstva, this.viditelnost[vrstva]);
  }
}

// vzorek řeky v panelu vrstev, kreslený stejně jako na mapě (lem a jádro, barvy z CSS)
const vzorReky = (vrstva) => `<svg class="vzor-reky vzor-${vrstva}" viewBox="0 0 32 14">
  <path class="voda-lem" d="M3 9c5-6 9-6 13-2s8 4 13-2"/><path class="voda-jadro" d="M3 9c5-6 9-6 13-2s8 4 13-2"/></svg>`;

// chybějící nebo poškozené hodnoty nahradí výchozí, zbytek omezí na 0 až 100 a zaokrouhlí na krok
export function viditelnostZTextu(text, vychozi = { stanice: 70, reka: 100, pritoky: 50 }) {
  let ulozene = null;
  try { ulozene = JSON.parse(text); } catch { /* poškozený záznam */ }
  return Object.fromEntries(Object.entries(vychozi).map(([vrstva, zaklad]) => {
    const hodnota = ulozene?.[vrstva];
    return [vrstva, typeof hodnota === "number" && Number.isFinite(hodnota)
      ? Math.min(100, Math.max(0, Math.round(hodnota / KROK) * KROK)) : zaklad];
  }));
}

function nactiViditelnost(klic, vychozi) {
  try { return viditelnostZTextu(localStorage.getItem(klic), vychozi); } catch { return viditelnostZTextu(null, vychozi); }
}

function ulozViditelnost(klic, viditelnost) {
  try { localStorage.setItem(klic, JSON.stringify(viditelnost)); } catch { /* privátní režim */ }
}

// šířka čáry v px podle zoomu (velké přítoky dostávají v CSS 0,75 px navíc)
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

// česká povodí mají kód ve vlastnosti chp_2, polská v kod
export const kodPovodi = (vlastnosti) => vlastnosti.chp_2 ?? vlastnosti.kod;

export function popisPovodi(vlastnosti) {
  const kod = kodPovodi(vlastnosti);
  const polsky = vlastnosti.nazev_pl ? `<br><span style="opacity:.8">${f.bezpecne(vlastnosti.nazev_pl)}</span>` : "";
  return `<strong>${f.bezpecne(kod)}</strong> ${f.bezpecne(f.nazevPovodi(kod, vlastnosti.nazev))}${polsky}`;
}

// Oprava chyby Leafletu 1.9.4: při tažení mapy Leaflet odkládá mouseover na moveend a při mouseout ho nezruší,
// takže po posunu vyskočí najednou popisky všech stanic podél dráhy kurzoru a zůstanou viset.
export function opravPopiskyLeafletu(leaflet = window.L) {
  const proto = leaflet?.Layer?.prototype;
  if (!proto || proto._openTooltip?._opraveno) return;
  function _openTooltip(u) {
    if (!this._tooltip || !this._map) return;
    if (!this._tooltip.options.permanent
      && (this._map._potlacitPopisky?.(u) || this._map.dragging?.moving())) return;
    this._tooltip._source = u?.layer || u?.target || this;
    this.openTooltip(this._tooltip.options.sticky ? u?.latlng : undefined);
  }
  _openTooltip._opraveno = true;
  proto._openTooltip = _openTooltip;
}

function vrstvaPopisku(prvek, mapa, cil) {
  if (!cil || !prvek.contains(cil) || cil.closest?.(".leaflet-control")) return null;
  const cile = mapa._targets;
  if (!cile) return null;
  for (let uzel = cil; uzel && uzel !== prvek; uzel = uzel.parentNode) {
    const vrstva = uzel._leaflet_id !== undefined ? cile[uzel._leaflet_id] : null;
    if (vrstva?._tooltip && !vrstva._tooltip.options.permanent) return vrstva;
  }
  return null;
}

// Na mapě smí být najednou vidět nejvýš jeden popisek a jen u vrstvy, nad kterou je zrovna kurzor (nebo fokus).
export function hlidejPopisky(mapa, prvek, leaflet = window.L, volby = {}) {
  opravPopiskyLeafletu(leaflet);
  const prvekPodBodem = volby.prvekPodBodem ?? ((x, y) => document.elementFromPoint(x, y));
  let otevreny = null;
  let tazeni = false;
  let kurzor = null;
  let tlacitkoDole = false;

  const zavri = () => {
    if (!otevreny) return;
    const popisek = otevreny;
    otevreny = null;
    popisek.close();
  };

  const stisknuteTlacitko = (u) => (u?.originalEvent && "buttons" in u.originalEvent
    ? u.originalEvent.buttons !== 0
    : tlacitkoDole);

  const blokovano = (u) => Boolean(
    tazeni
    || mapa.dragging?.moving()
    || mapa._panAnim?._inProgress
    || mapa._animatingZoom
    || (u?.type === "mouseover" && stisknuteTlacitko(u)),
  );
  mapa._potlacitPopisky = blokovano;

  const ukazPodKurzorem = (cil, bod) => {
    const vrstva = vrstvaPopisku(prvek, mapa, cil);
    if (!vrstva) {
      zavri();
      return;
    }
    if (otevreny?._source === vrstva) return;
    vrstva._tooltip._source = vrstva;
    vrstva.openTooltip(vrstva._tooltip.options.sticky ? mapa.mouseEventToLatLng(bod) : undefined);
  };

  const priOtevreni = ({ tooltip }) => {
    if (tooltip.options.permanent) return;
    const predchozi = otevreny;
    otevreny = tooltip;
    if (predchozi && predchozi !== tooltip) predchozi.close();
  };
  const priZavreni = ({ tooltip }) => {
    if (otevreny === tooltip) otevreny = null;
  };
  const priZacatkuTazeni = () => {
    tazeni = true;
    zavri();
    // tažení zahájené nad značkou jí dá fokus, po puštění by zůstal viset
    if (document.activeElement?.classList?.contains("mapa-znacka") && prvek.contains(document.activeElement)) {
      document.activeElement.blur();
    }
  };
  const priPohybu = (u) => {
    if (u.flyTo) zavri();
  };
  const priKonciPohybu = () => {
    const byloTazeni = tazeni;
    tazeni = false;
    if (byloTazeni && kurzor && !tlacitkoDole && !blokovano()) {
      ukazPodKurzorem(prvekPodBodem(kurzor.clientX, kurzor.clientY), kurzor);
    }
  };

  const priKlikuMapy = (u) => {
    if (!vrstvaPopisku(prvek, mapa, u.originalEvent?.target)) zavri();
  };

  mapa.on("tooltipopen", priOtevreni);
  mapa.on("tooltipclose", priZavreni);
  mapa.on("dragstart", priZacatkuTazeni);
  mapa.on("movestart zoomstart", zavri);
  mapa.on("move", priPohybu);
  mapa.on("moveend", priKonciPohybu);
  mapa.on("click", priKlikuMapy);

  const ac = new AbortController();
  const { signal } = ac;
  const jeMys = (u) => u.pointerType === "mouse" || u.pointerType === "pen";

  prvek.addEventListener("pointerdown", (u) => {
    if (jeMys(u)) {
      tlacitkoDole = true;
      kurzor = { clientX: u.clientX, clientY: u.clientY };
    } else {
      kurzor = null;
      const vrstva = vrstvaPopisku(prvek, mapa, u.target);
      if (otevreny && otevreny._source !== vrstva) zavri();
    }
  }, { passive: true, signal });

  const uvolneni = (u) => {
    if (!("pointerType" in u) || jeMys(u)) tlacitkoDole = (u.buttons ?? 0) !== 0;
  };
  window.addEventListener("pointerup", uvolneni, { capture: true, passive: true, signal });
  window.addEventListener("mouseup", uvolneni, { capture: true, passive: true, signal });
  window.addEventListener("pointercancel", (u) => {
    if (jeMys(u)) tlacitkoDole = false;
  }, { passive: true, signal });

  prvek.addEventListener("pointermove", (u) => {
    if (!jeMys(u)) {
      kurzor = null;
      return;
    }
    kurzor = { clientX: u.clientX, clientY: u.clientY };
    tlacitkoDole = u.buttons !== 0;
    if (tlacitkoDole || blokovano()) {
      zavri();
      return;
    }
    ukazPodKurzorem(u.target, u);
  }, { passive: true, signal });

  prvek.addEventListener("mouseleave", () => {
    kurzor = null;
    zavri();
  }, { passive: true, signal });

  prvek.addEventListener("wheel", zavri, { passive: true, signal });

  window.addEventListener("blur", () => {
    tlacitkoDole = false;
    kurzor = null;
    zavri();
  }, { passive: true, signal });

  return {
    zavri,
    znic: () => {
      ac.abort();
      mapa.off("tooltipopen", priOtevreni);
      mapa.off("tooltipclose", priZavreni);
      mapa.off("dragstart", priZacatkuTazeni);
      mapa.off("movestart zoomstart", zavri);
      mapa.off("move", priPohybu);
      mapa.off("moveend", priKonciPohybu);
      mapa.off("click", priKlikuMapy);
      zavri();
      delete mapa._potlacitPopisky;
    },
  };
}
