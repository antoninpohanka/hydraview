// Glosář hydrologických pojmů zobrazovaný jako popiska při najetí, zaostření nebo klepnutí.

import { t } from "./jazyk.js";

// kód: [název česky, název anglicky, vysvětlení česky, vysvětlení anglicky]
export const POJMY = {
  vodni_stav: ["Vodní stav (H)", "Water level (H)",
    `Výška vodní hladiny v centimetrech nad nulou vodočtu, tedy nad pevně stanoveným referenčním bodem profilu, nikoli nade dnem.
      Neudává hloubku toku, může nabývat i záporných hodnot a mezi stanicemi jej nelze přímo porovnávat.`,
    `Height of the water surface in centimetres above the gauge zero, a fixed reference datum of the station rather than the river bed.
      It does not represent channel depth, may take negative values, and cannot be compared directly between stations.`],
  prutok: ["Průtok (Q)", "Discharge (Q)",
    `Objem vody protékající příčným profilem toku za jednu sekundu v m³/s. Zpravidla se určuje nepřímo z vodního stavu pomocí měrné křivky
      a na rozdíl od vodního stavu umožňuje přímé srovnání mezi stanicemi.`,
    `Volume of water passing through the channel cross-section per second, in m³/s. It is normally derived from the water level using
      a rating curve and, unlike water level, can be compared directly between stations.`],
  teplota: ["Teplota vody (T)", "Water temperature (T)",
    "Teplota říční vody ve stupních Celsia. Měří se pouze na vybraných profilech.",
    "Temperature of river water in degrees Celsius. It is measured only at selected stations."],
  spa: ["Stupně povodňové aktivity (SPA)", "Flood activity levels (SPA)",
    `Tři české stupně povodňového nebezpečí (bdělost, pohotovost a ohrožení) vyhodnocované podle naměřených hodnot a limitů z katalogu ČHMÚ.
      Dosažení limitu je indikativní a samo o sobě neznamená vyhlášení stupně povodňovým orgánem.`,
    `Three Czech flood danger levels (watch, alert, and danger) evaluated from measured values against thresholds in the CHMI catalogue.
      Reaching a threshold is indicative and does not imply formal declaration by a flood authority.`],
  stavy_pl: ["Výstražný a poplachový stav", "Warning and alarm levels",
    `Polský systém povodňových limitů vodního stavu: nižší výstražný stav (stan ostrzegawczy) a vyšší poplachový stav (stan alarmowy).
      České a polské stupně vycházejí z odlišné metodiky a nejsou vzájemně převoditelné.`,
    `Polish system of water-level flood thresholds: the lower warning level (stan ostrzegawczy) and the higher alarm level (stan alarmowy).
      Czech and Polish levels follow different methodologies and are not directly convertible.`],
  sucho: ["Hydrologické sucho", "Hydrological drought",
    `Stav výrazně sníženého odtoku. Na českých stanicích odpovídá poklesu pod limit sucha ČHMÚ (Q355), na polských poklesu pod SNQ,
      tedy pod dlouhodobý průměr ročních minimálních průtoků.`,
    `Condition of markedly reduced runoff. At Czech stations it corresponds to a drop below the CHMI drought threshold (Q355), at Polish
      stations below SNQ, the long-term mean of annual minimum discharges.`],
  q355: ["Q355", "Q355",
    "Průtok dosažený nebo překročený v průměru 355 dní v roce. Slouží v české hydrologii jako referenční práh hydrologického sucha.",
    "Discharge reached or exceeded on 355 days a year on average. In Czech hydrology it serves as the reference threshold for hydrological drought."],
  snq: ["SNQ", "SNQ",
    "Dlouhodobý průměr ročních minimálních průtoků v polské hydrologické praxi. Pokles průtoku pod SNQ označuje hydrologické sucho.",
    "Long-term mean of annual minimum discharges in Polish hydrological practice. Discharge below SNQ indicates hydrological drought."],
  tendence: ["Tendence", "Trend",
    `Změna vodního stavu za poslední 3 hodiny podle prahových hodnot HPPS ČHMÚ. Vzestup odpovídá změně nad 15 cm, pokles nad 10 cm,
      rychlý vzestup nad 30 cm a rychlý pokles nad 20 cm.`,
    `Change in water level over the last 3 hours following CHMI flood service (HPPS) thresholds. Rising exceeds 15 cm, falling exceeds 10 cm,
      rapid rise exceeds 30 cm, and rapid fall exceeds 20 cm.`],
  normal: ["Dlouhodobý průměr", "Long-term mean",
    `Referenční měsíční průtok určený jako průměr za období 1991 až 2020. Hodnota 100 % odpovídá běžné vodnosti, 50 % polovičnímu
      a 200 % dvojnásobnému průtoku. Relativní vyjádření umožňuje srovnání toků různé velikosti.`,
    `Reference monthly discharge defined as the mean over 1991 to 2020. A value of 100% represents normal flow, 50% half and 200% double
      the normal flow. Expressing flow relatively enables comparison across rivers of different sizes.`],
  median: ["Medián", "Median",
    "Prostřední hodnota seřazeného souboru dat, dělící soubor na dvě stejně velké části. Na rozdíl od aritmetického průměru je odolný vůči extrémům.",
    "Middle value of an ordered dataset dividing it into two equal halves. Unlike the arithmetic mean, it is robust to extreme values."],
  percentil: ["10. a 90. percentil", "10th and 90th percentile",
    "Pod 10. percentilem leží desetina hodnot a nad 90. percentilem rovněž desetina. Pásmo mezi nimi vymezuje 80 % běžných pozorování.",
    "One tenth of observations lies below the 10th percentile and one tenth above the 90th. The band between them spans 80% of typical observations."],
  klouzavy: ["Klouzavý průměr", "Moving average",
    "Aritmetický průměr daného roku a devíti předchozích let. Potlačuje meziroční kolísání a zvýrazňuje dlouhodobý trend řady.",
    "Arithmetic mean of the given year and the nine preceding years. It suppresses interannual variability and highlights the long-term trend."],
  n_lety: ["N-letý průtok", "N-year discharge",
    "Průtok s průměrnou dobou opakování jednou za N let, tedy s roční pravděpodobností překročení 1/N. Jde o statistický údaj, nikoli o pravidelný interval.",
    "Discharge with an average return period of N years, corresponding to an annual exceedance probability of 1/N. It is a statistical measure, not a fixed cycle."],
  m_denni: ["M-denní průtok", "M-day discharge",
    "Průtok dosažený nebo překročený v průměru M dní v roce. S rostoucím M hodnota klesá, například Q355 tvoří hranici sucha.",
    "Discharge reached or exceeded on M days a year on average. Higher M corresponds to lower discharge, with Q355 serving as the drought threshold."],
  nula_vodoctu: ["Nula vodočtu", "Gauge zero",
    "Nadmořská výška referenčního bodu vodočtu. Součet nuly vodočtu a naměřeného vodního stavu udává nadmořskou výšku vodní hladiny.",
    "Elevation of the gauge reference datum. Adding the measured water level to the gauge zero yields the absolute water surface elevation."],
  ricni_km: ["Říční kilometr", "River kilometre",
    "Staničení profilu udávající vzdálenost po ose toku od ústí. Vyšší hodnota znamená polohu výše proti proudu.",
    "Stationing along the watercourse measured upstream from the river mouth. A higher value indicates a location further upstream."],
  plocha_povodi: ["Plocha povodí", "Basin area",
    "Rozloha hydrologického povodí v km², ze kterého povrchová voda odtéká k danému vodoměrnému profilu.",
    "Area of the hydrological catchment in km² draining surface water to the given gauging profile."],
  specificky_odtok: ["Specifický odtok", "Specific runoff",
    "Průtok vztažený na jednotku plochy povodí v l/s/km². Umožňuje přímo srovnávat odtokové poměry povodí různé velikosti.",
    "Discharge normalised by catchment area in l/s/km². It allows direct comparison of runoff intensity across basins of different sizes."],
  kulminace: ["Kulminace", "Flood peak",
    "Nejvyšší okamžitá hodnota vodního stavu nebo průtoku během povodňové vlny. Denní průměr tuto špičku vyhlazuje, a proto bývá nižší.",
    "Maximum instantaneous water level or discharge reached during a flood wave. Daily averages smooth the peak and are therefore lower."],
  hydrologicky_rok: ["Hydrologický rok", "Hydrological year",
    "Dvanáctiměsíční období začínající 1. listopadu, aby zimní akumulace sněhu a jarní tání spadaly do téhož roku. Hydrologický rok 2010 trval od 1. 11. 2009 do 31. 10. 2010.",
    "Twelve-month period starting on 1 November so that winter snow accumulation and spring melt fall in the same year. Hydrological year 2010 ran from 1 Nov 2009 to 31 Oct 2010."],
  provozni_data: ["Provozní a ověřená data", "Operational and verified data",
    "Provozní data jsou publikována bezprostředně po měření a neprošla verifikací. Ověřená data podléhají kontrole jakosti a vycházejí se zpožděním, kde jsou dostupná, mají přednost.",
    "Operational data are published immediately after measurement without quality verification. Verified data undergo quality control and are released with a delay, taking precedence where available."],
  mae: ["Průměrná absolutní chyba (MAE)", "Mean absolute error (MAE)",
    "Průměrná absolutní odchylka předpovědi od následně naměřené hodnoty bez ohledu na znaménko. Nižší hodnota znamená přesnější předpověď.",
    "Average absolute difference between predicted and observed values regardless of sign. A lower value indicates higher forecast accuracy."],
  setrvalost: ["Model setrvalosti", "Persistence baseline",
    "Referenční model předpokládající zachování aktuálního vodního stavu beze změny. Hydrologická předpověď přináší přidanou hodnotu, pokud dosahuje nižší chyby než setrvalost.",
    "Reference model assuming the current water level remains unchanged. A hydrological forecast adds skill when its error is lower than persistence."],
  predstih: ["Předstih", "Lead time",
    "Časový horizont mezi vydáním předpovědi a okamžikem, pro který je určena. S rostoucím předstihem zpravidla roste nejistota předpovědi.",
    "Time horizon between forecast issuance and the target verification time. Forecast uncertainty generally increases with lead time."],
  stupen_vystrahy: ["Stupeň výstrahy IMGW", "IMGW warning level",
    "Hydrologické výstrahy IMGW mají tři stupně závažnosti od 1. (nejnižší) po 3. (nejvyšší). Výstrahy před hydrologickým suchem se vydávají bez stupně.",
    "IMGW hydrological warnings use three severity levels from 1 (lowest) to 3 (highest). Hydrological drought warnings are issued without a level."],
};

// pojem v textu stránky (nepatří do tlačítek ani odkazů, je sám ovladatelný)
export function pojem(kod, text) {
  return `<span class="pojem" data-pojem="${kod}" role="button" tabindex="0" aria-expanded="false">${text}</span>`;
}

const KOD_VELICINY = { H: "vodni_stav", Q: "prutok", T: "teplota" };
export function pojemVeliciny(velicina, text) {
  return KOD_VELICINY[velicina] ? pojem(KOD_VELICINY[velicina], text) : text;
}

// umístí popisku pod pojem nebo nad něj, pokud dole není místo, vždy uvnitř okna
export function polohaVysvetlivky(pojemObdelnik, velikost, okno, mezera = 8) {
  const { sirka, vyska } = velikost;
  const vlevo = Math.max(mezera, Math.min(pojemObdelnik.left, okno.sirka - sirka - mezera));
  const dole = pojemObdelnik.bottom + mezera;
  const nahore = pojemObdelnik.top - mezera - vyska;
  const nahoru = dole + vyska > okno.vyska - mezera && nahore >= mezera;
  return { vlevo, shora: nahoru ? nahore : Math.max(mezera, Math.min(dole, okno.vyska - vyska - mezera)), nahoru };
}

const PRODLEVA = { ukaz: 250, skryj: 250 };

// jedna sdílená bublina pro celou stránku, události chytáme na dokumentu kvůli překreslování karet
export function zapniVysvetlivky() {
  const bublina = document.createElement("div");
  bublina.id = "vysvetlivka";
  bublina.className = "vysvetlivka";
  bublina.setAttribute("role", "tooltip");
  bublina.hidden = true;
  document.body.append(bublina);
  let kotva = null;
  let casovac = null;

  const naplanuj = (akce, prodleva) => {
    clearTimeout(casovac);
    casovac = setTimeout(akce, prodleva);
  };

  const skryj = () => {
    clearTimeout(casovac);
    kotva?.setAttribute("aria-expanded", "false");
    kotva?.removeAttribute("aria-describedby");
    kotva = null;
    bublina.hidden = true;
  };

  const ukaz = (prvek, mys = null) => {
    clearTimeout(casovac);
    const udaje = POJMY[prvek.dataset.pojem];
    if (!udaje || !prvek.isConnected) return;
    if (kotva !== prvek) skryj();
    kotva = prvek;
    const nadpis = document.createElement("strong");
    const text = document.createElement("p");
    nadpis.textContent = t(udaje[0], udaje[1]);
    text.textContent = t(udaje[2], udaje[3]).replace(/\s+/g, " ");
    bublina.replaceChildren(nadpis, text);
    bublina.hidden = false;
    prvek.setAttribute("aria-expanded", "true");
    prvek.setAttribute("aria-describedby", bublina.id);
    // pojem může být zalomený na dva řádky, bereme ten, na který uživatel ukazuje
    const radky = [...prvek.getClientRects()];
    const radek = (mys && radky.find((r) => mys.clientY >= r.top - 2 && mys.clientY <= r.bottom + 2)) ?? radky[0];
    if (!radek) { skryj(); return; }
    const { vlevo, shora, nahoru } = polohaVysvetlivky(radek, { sirka: bublina.offsetWidth, vyska: bublina.offsetHeight },
      { sirka: document.documentElement.clientWidth, vyska: window.innerHeight });
    bublina.style.left = `${vlevo}px`;
    bublina.style.top = `${shora}px`;
    bublina.classList.toggle("nahoru", nahoru);
  };

  const najdi = (cil) => cil?.closest?.("[data-pojem]") ?? null;

  let posledniPointer = null;
  document.addEventListener("pointerdown", (u) => { posledniPointer = u.pointerType; }, { capture: true, passive: true });
  document.addEventListener("pointerover", (u) => {
    if (u.pointerType !== "mouse") return;
    const prvek = najdi(u.target);
    if (prvek && prvek === kotva) clearTimeout(casovac);
    else if (prvek) naplanuj(() => ukaz(prvek, u), PRODLEVA.ukaz);
    else if (bublina.contains(u.target)) clearTimeout(casovac);
    else if (kotva) naplanuj(skryj, PRODLEVA.skryj);
    else clearTimeout(casovac);
  }, { capture: true });
  document.addEventListener("click", (u) => {
    const prvek = najdi(u.target);
    const typ = u.pointerType || posledniPointer;
    if (!prvek) {
      if (!bublina.contains(u.target)) skryj();
    } else if (prvek === kotva && typ !== "mouse") {
      skryj();
    } else {
      ukaz(prvek, u);
    }
  }, { capture: true });
  document.documentElement.addEventListener("mouseleave", skryj);
  window.addEventListener("blur", skryj);
  document.addEventListener("focusin", (u) => {
    if (u.target.matches?.("[data-pojem]:focus-visible")) ukaz(u.target);
  });
  document.addEventListener("focusout", (u) => {
    if (kotva && u.target === kotva) skryj();
  });
  document.addEventListener("keydown", (u) => {
    if (u.key === "Escape" && kotva) {
      u.stopPropagation();
      skryj();
    } else if ((u.key === "Enter" || u.key === " ") && u.target.matches?.("[data-pojem]")) {
      u.preventDefault();
      if (kotva === u.target) skryj(); else ukaz(u.target);
    }
  }, { capture: true });
  // vysvětlivka stojí na místě okna, při posunutí stránky by se od pojmu odtrhla
  document.addEventListener("scroll", (u) => { if (kotva && !bublina.contains(u.target)) skryj(); }, { capture: true, passive: true });
  window.addEventListener("resize", skryj);
  window.addEventListener("hashchange", skryj);
}
