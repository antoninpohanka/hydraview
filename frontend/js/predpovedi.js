// Karty Přehledu s předpověďmi: tabulky předpovědí ČHMÚ a IMGW, výstrahy IMGW a přesnost předpovědí obou ústavů.

import { formatCasu } from "./casova-osa.js";
import * as f from "./format.js";
import { ikona } from "./ikony.js";
import { t } from "./jazyk.js";
import { SIPKA } from "./ovladani.js";
import { pojem } from "./pojmy.js";
import { PORADI, POVODNOVE, stav, stylBarvy } from "./stavy.js";

const maHodnotu = (x) => x !== null && x !== undefined;
const den = (cas, volby = {}) => formatCasu(new Date(cas).getTime(), { day: "numeric", month: t("numeric", "short"), ...volby });
const denVeVete = (cas) => den(cas).replaceAll(" ", "\u00a0");   // datum nerozdělí konec řádku
const tlacitkoStanice = (prvek) => `<button type="button" class="odkaz-stanice" data-stanice="${f.bezpecne(prvek.id)}">
  ${f.bezpecne(prvek.properties.nazev)}</button>`;
const nejhorsiStav = (kody) => PORADI.find((kod) => kody.includes(kod)) ?? null;

// Předpovědi ČHMÚ

// podklady tabulky: předpověď ČHMÚ je hodinová, ukazujeme proto maximum a jeho čas (nejdřív SPA, pak vzestupy)
// posledni slouží pro stanice bez aktuálního měření
export function tabulkaChmu(predpovedi, prvky, posledni = null) {
  const podleId = new Map(prvky.map((p) => [p.id, p]));
  const platne = [];
  for (const p of predpovedi) {
    const prvek = podleId.get(p.stanice);
    if (p.zdroj === "imgw" || !prvek || !p.nejvyssi) continue;
    const mereno = prvek.properties.cas ?? posledni;
    if (mereno && p.konec < mereno) continue;
    const { cas, hodnota, stav: kod } = p.nejvyssi;
    const ted = prvek.properties[p.velicina] ?? null;
    platne.push({
      prvek, ted, hodnota, cas, velicina: p.velicina, jednotka: p.jednotka, pocatek: p.pocatek, konec: p.konec,
      stav: POVODNOVE.includes(kod) ? kod : null, sucho: kod === "sucho",
      zmena: maHodnotu(ted) && (!mereno || cas > mereno) ? hodnota - ted : null,   // maximum před posledním měřením už proběhlo
    });
  }
  const zavaznost = (r) => (r.stav ? PORADI.indexOf(r.stav) : PORADI.length);
  return {
    platne,
    radky: platne.filter((r) => r.stav || r.zmena > 0).sort((a, b) => zavaznost(a) - zavaznost(b)
      || (a.stav ? a.cas.localeCompare(b.cas) : 0) || (a.velicina === "Q") - (b.velicina === "Q") || b.zmena - a.zmena
      || a.prvek.properties.nazev.localeCompare(b.prvek.properties.nazev, "cs")),
  };
}

// radku = kolik řádků tabulky ukázat, než ji uživatel rozbalí, obeZeme = karta stojí vedle polské, cip = čip stanice v daném stavu
export function predpovediChmuHtml(predpovedi, prvky, { posledni, radku, rozbaleno, obeZeme, cip }) {
  const { platne, radky } = tabulkaChmu(predpovedi, prvky, posledni);
  if (!platne.length) {
    return `<p class="prazdna-karta">${t("V databázi nejsou aktuálně k dispozici žádné platné předpovědi ČHMÚ.",
      "No valid CHMI forecasts are currently available in the database.")}</p>`;
  }
  const vazne = radky.filter((r) => r.stav);
  const naStanicich = f.pocet(vazne.length, ["stanici", "stanicích", "stanicích"], ["station", "stations"]);
  const vCesku = obeZeme ? t(" v Česku", " in Czechia") : "";
  const stupen = vazne.length
    ? t(`Dosažení stupně povodňové aktivity je předpovězeno na ${naStanicich}${vCesku}.`,
      `A flood activity level is forecast at ${naStanicich}${vCesku}.`)
    : t(`Podle dostupných předpovědí nebude na žádné stanici${vCesku} dosažen stupeň povodňové aktivity.`,
      `According to available forecasts, no station${vCesku} is expected to reach a flood activity level.`);
  const denACas = (cas) => den(cas, { weekday: "short", hour: "numeric", minute: "2-digit" });
  const stoupne = radky.filter((r) => r.velicina === "H" && r.zmena > 0);
  const nejvic = stoupne.length ? stoupne.reduce((a, b) => (b.zmena > a.zmena ? b : a)) : null;
  const vzestup = !nejvic ? ""
    : nejvic.zmena >= 10 ? t(`Nejvýraznější vzestup hladiny je předpovězen na stanici ${f.bezpecne(nejvic.prvek.properties.nazev)}, do ${denVeVete(nejvic.cas)} o ${f.cislo(nejvic.zmena, "H")}\u00a0cm.`,
      `The largest rise is expected at ${f.bezpecne(nejvic.prvek.properties.nazev)}, by ${f.cislo(nejvic.zmena, "H")}\u00a0cm until ${denVeVete(nejvic.cas)}.`)
      : t(`Předpovězený vzestup hladin nepřesahuje ${f.cislo(nejvic.zmena, "H")}\u00a0cm.`, `Forecast rises do not exceed ${f.cislo(nejvic.zmena, "H")}\u00a0cm.`);
  // SPA musí být vidět všechny a kvůli jednomu nebo dvěma řádkům se rozbalování nevyplatí
  const nejmene = Math.max(radku, vazne.length);
  const dlouha = radky.length > nejmene + 2;
  const zobrazene = dlouha && !rozbaleno ? radky.slice(0, nejmene) : radky;
  const jednotka = (r) => (r.velicina === "H" ? "" : ` ${f.bezpecne(f.jednotka(r.jednotka))}`);
  const sucho = platne.filter((r) => r.sucho);
  const [pocatek, konec] = [platne.map((r) => r.pocatek).sort().at(-1), platne.map((r) => r.konec).sort().at(-1)];
  const stanic = f.pocet(platne.length, ["stanice", "stanice", "stanic"], ["station", "stations"]);
  return `
    <p class="veta">${stupen} ${vzestup}</p>
    ${zobrazene.length ? `<div class="tabulka-obal"><table class="tabulka tabulka-vyhledu">
      <thead><tr><th class="vlevo">${t("Stanice", "Station")}</th><th>${t("Aktuálně", "Current")}</th><th>${t("Maximum", "Peak")}</th>
        <th>${t("Termín", "Time")}</th></tr></thead>
      <tbody>${zobrazene.map((r) => `<tr><td class="vlevo">${tlacitkoStanice(r.prvek)}
        <small>${f.bezpecne(r.prvek.properties.tok ?? "")}${r.stav ? ` · ${f.bezpecne(stav(r.stav).nazev)}` : ""}</small></td>
        <td class="cisla">${f.cislo(r.ted, r.velicina)}</td>
        <td class="${r.stav ? "ve-stavu" : ""}" style="${r.stav ? stylBarvy(r.stav) : ""}"><span class="cisla">${f.cislo(r.hodnota, r.velicina)}${jednotka(r)}</span>${
          r.zmena === null ? "" : ` <small class="cisla">${f.znamenko(r.zmena, r.velicina)}</small>`}</td>
        <td class="cisla">${denACas(r.cas)}</td></tr>`).join("")}</tbody>
    </table></div>` : ""}
    ${dlouha ? `<button type="button" class="btn btn-text btn-sm ripple focus-ring-outer odkaz-tlacitko" data-rozbal="predpovedi"
      aria-expanded="${rozbaleno}">${rozbaleno ? t("Zobrazit méně", "Show fewer")
        : t(`Zobrazit všech ${radky.length}`, `Show all ${radky.length}`)}</button>` : ""}
    ${sucho.length ? `<div class="skupina-cipu"><p class="popis">${t("Předpovězené setrvání v hydrologickém suchu", "Forecast to remain in hydrological drought")}:</p>
      <div class="cipy-stanic">${sucho.map((r) => cip(r.prvek, "sucho")).join("")}</div></div>` : ""}
    <p class="popis t-body-sm">${radky.length ? t(`${pojem("vodni_stav", "Vodní stav")} v centimetrech a změna proti poslednímu měření.`,
      `${pojem("vodni_stav", "Water level")} in centimetres and the change from the latest measurement.`) : ""} ${t(
      `Předpověď byla vydána ${f.denACas(pocatek)}, zahrnuje ${stanic} a platí do ${f.denACas(konec)}.`,
      `The forecast was issued on ${f.denACas(pocatek)}, covers ${stanic}, and extends to ${f.denACas(konec)}.`)}${
      radky.length ? ` ${t("Tabulka uvádí stanice s předpovězeným vzestupem hladiny.", "The table lists stations with a forecast rise in water level.")}` : ""}</p>`;
}

// Předpovědi IMGW

// podklady tabulky: sloupce jsou dny po posledním měření, řádky seřazené podle výstražných stavů a velikosti změny
export function tabulkaImgw(predpovedi, prvky) {
  const podleId = new Map(prvky.map((p) => [p.id, p]));
  const radky = [];
  for (const p of predpovedi) {
    const prvek = podleId.get(p.stanice);
    if (p.zdroj !== "imgw" || !prvek) continue;
    const { H: ted = null, cas: mereno = null } = prvek.properties;
    const hodnoty = p.body.filter((b) => maHodnotu(b.hodnota) && (!mereno || b.cas > mereno))
      .map((b) => ({ ...b, zmena: maHodnotu(ted) ? b.hodnota - ted : null }));
    if (!hodnoty.length) continue;
    radky.push({
      prvek, ted, hodnoty, pocatek: p.pocatek,
      stav: nejhorsiStav(hodnoty.map((h) => h.stav).filter((kod) => POVODNOVE.includes(kod))),
      zmena: hodnoty.reduce((max, h) => (Math.abs(h.zmena ?? 0) > Math.abs(max) ? h.zmena : max), 0),
    });
  }
  const zavaznost = (r) => (r.stav ? PORADI.indexOf(r.stav) : PORADI.length);
  radky.sort((a, b) => zavaznost(a) - zavaznost(b) || Math.abs(b.zmena) - Math.abs(a.zmena)
    || a.prvek.properties.nazev.localeCompare(b.prvek.properties.nazev, "cs"));
  return {
    radky,
    dny: [...new Set(radky.flatMap((r) => r.hodnoty.map((h) => h.cas)))].sort(),
    pocatek: radky.reduce((max, r) => (r.pocatek > max ? r.pocatek : max), ""),
  };
}

function vetaPredpovedi(radky) {
  const vazne = radky.filter((r) => r.stav);
  const stanic = f.pocet(radky.length, ["stanice", "stanic", "stanic"], ["station", "stations"]);
  const naStanicich = f.pocet(vazne.length, ["stanici", "stanicích", "stanicích"], ["station", "stations"]);
  const stavy = vazne.length
    ? t(`IMGW předpovídá výstražný nebo poplachový stav na ${naStanicich}.`, `IMGW forecasts the warning or alarm level at ${naStanicich}.`)
    : radky.length === 1
      ? t("Na jediné stanici s předpovědí IMGW nepředpovídá výstražný ani poplachový stav.",
        "IMGW forecasts neither the warning nor the alarm level at the only station with a forecast.")
      : t(`Na žádné z ${stanic} s předpovědí IMGW nepředpovídá výstražný ani poplachový stav.`,
        `IMGW forecasts neither the warning nor the alarm level at any of the ${stanic} with a forecast.`);
  const zmeny = radky.flatMap((r) => r.hodnoty.filter((h) => h.zmena !== null).map((h) => ({ ...h, nazev: r.prvek.properties.nazev })));
  if (!zmeny.length) return stavy;
  const nejvic = zmeny.reduce((a, b) => (b.zmena > a.zmena ? b : a));
  const nejmin = zmeny.reduce((a, b) => (b.zmena < a.zmena ? b : a));
  const oKolik = (h) => `${f.cislo(Math.abs(h.zmena), "H")}\u00a0cm`;
  if (nejvic.zmena >= 10) {
    return `${stavy} ${t(`Nejvýraznější vzestup hladiny je předpovězen na stanici ${f.bezpecne(nejvic.nazev)}, do ${denVeVete(nejvic.cas)} o ${oKolik(nejvic)}.`,
      `The largest rise is forecast at ${f.bezpecne(nejvic.nazev)}, by ${oKolik(nejvic)} until ${denVeVete(nejvic.cas)}.`)}`;
  }
  if (nejmin.zmena <= -10) {
    return `${stavy} ${t(`Nejvýraznější pokles hladiny je předpovězen na stanici ${f.bezpecne(nejmin.nazev)}, do ${denVeVete(nejmin.cas)} o ${oKolik(nejmin)}.`,
      `The largest fall is forecast at ${f.bezpecne(nejmin.nazev)}, by ${oKolik(nejmin)} until ${denVeVete(nejmin.cas)}.`)}`;
  }
  const mez = Math.max(Math.abs(nejvic.zmena), Math.abs(nejmin.zmena));
  return `${stavy} ${t(`Předpovězená změna hladin nepřesahuje ${f.cislo(mez, "H")}\u00a0cm.`, `Forecast level changes do not exceed ${f.cislo(mez, "H")} cm.`)}`;
}

// posledni = čas poslední předpovědi IMGW v databázi (pro vysvětlení, když žádná neplatí)
export function predpovediImgwHtml(predpovedi, prvky, posledni) {
  const { radky, dny, pocatek } = tabulkaImgw(predpovedi, prvky);
  const komunikat = t("Denní hydrologický komunikát IMGW obsahuje předpověď vodního stavu pouze pro vybrané stanice, o víkendech a svátcích v omezeném rozsahu.",
    "The IMGW daily hydrological bulletin forecasts water levels only at selected stations, with reduced coverage at weekends and on holidays.");
  if (!radky.length) {
    return `<p class="veta">${t("Aktuálně není platná žádná předpověď IMGW.", "No IMGW forecast is currently valid.")}${posledni
      ? ` ${t(`Poslední pochází z ${f.datum(posledni)}.`, `The latest one is from ${f.datum(posledni)}.`)}` : ""}</p>
      <p class="popis t-body-sm">${komunikat}</p>`;
  }
  const bunka = (h) => (!h ? "<td>–</td>" : `<td class="${h.stav && POVODNOVE.includes(h.stav) ? "ve-stavu" : ""}"
    style="${h.stav ? stylBarvy(h.stav) : ""}"><span class="cisla">${f.cislo(h.hodnota, "H")}</span>${h.zmena === null ? ""
      : ` <small class="cisla">${f.znamenko(h.zmena, "H")}</small>`}${h.stav && POVODNOVE.includes(h.stav)
      ? `<span class="pro-ctecku">, ${f.bezpecne(stav(h.stav).nazev)}</span>` : ""}</td>`);
  const hodiny = [...new Set(dny.map((cas) => formatCasu(new Date(cas).getTime(), { hour: "numeric", minute: "2-digit" })))].join(", ");
  return `
    <p class="veta">${vetaPredpovedi(radky)}</p>
    <div class="tabulka-obal"><table class="tabulka tabulka-vyhledu">
      <thead><tr><th class="vlevo">${t("Stanice", "Station")}</th><th>${t("Aktuálně", "Current")}</th>${dny.map((cas) =>
        `<th>${den(cas, { weekday: "short" })}</th>`).join("")}</tr></thead>
      <tbody>${radky.map((r) => `<tr><td class="vlevo">${tlacitkoStanice(r.prvek)}
        <small>${f.bezpecne(r.prvek.properties.tok ?? "")}</small></td><td class="cisla">${f.cislo(r.ted, "H")}</td>${dny.map((cas) =>
        bunka(r.hodnoty.find((h) => h.cas === cas))).join("")}</tr>`).join("")}</tbody>
    </table></div>
    <p class="popis t-body-sm">${t(`${pojem("vodni_stav", "Vodní stav")} v centimetrech v ${hodiny} a změna proti poslednímu měření. Předpověď
      byla vydána ${f.datum(pocatek)}.`, `${pojem("vodni_stav", "Water level")} in centimetres at ${hodiny} and the change from the latest measurement. The
      forecast was issued on ${f.datum(pocatek)}.`)} ${komunikat}</p>`;
}

// Výstrahy IMGW

const VODA = ["vzestup", "vystrazny", "poplachovy"];
const NAZVY_VYSTRAH = {
  sucho: ["Hydrologické sucho", "Hydrological drought"],
  vzestup: ["Prudké vzestupy hladin", "Rapid rises in water level"],
  vystrazny: ["Vzestup nad výstražný stav", "Rise above the warning level"],
  poplachovy: ["Vzestup nad poplachový stav", "Rise above the alarm level"],
};
const BARVY_STUPNU = { 1: "--stav-spa1", 2: "--stav-spa2", 3: "--stav-spa3" };
const VYSTRAH_NA_ZACATEK = 5;
const STARE_VYSTRAHY = 3 * 36e5;

export function vystrahyHtml({ zkontrolovano, vystrahy }, { rozbaleno = false, ted = Date.now() } = {}) {
  if (!zkontrolovano) {
    return `<p class="prazdna-karta">${t("Výstrahy budou načteny při příštím stahování dat z IMGW.",
      "Warnings will be loaded with the next IMGW download.")}</p>`;
  }
  const kolik = (n) => f.pocet(n, ["výstrahu", "výstrahy", "výstrah"], ["warning", "warnings"]);
  const voda = vystrahy.filter((v) => VODA.includes(v.druh)).length;
  const sucho = vystrahy.filter((v) => v.druh === "sucho").length;
  const jine = vystrahy.length - voda - sucho;
  const casti = [
    voda && t(`${kolik(voda)} před vzestupem hladin`, `${kolik(voda)} of rising levels`),
    sucho && t(`${kolik(sucho)} před hydrologickým suchem`, `${kolik(sucho)} of hydrological drought`),
    jine && t(`${kolik(jine)} před jiným jevem`, `${kolik(jine)} of another phenomenon`),
  ].filter(Boolean);
  const vycet = casti.length > 1 ? `${casti.slice(0, -1).join(", ")}${t(" a ", casti.length > 2 ? ", and " : " and ")}${casti.at(-1)}` : casti[0];
  const veta = casti.length
    ? t(`IMGW vydal pro polskou část povodí ${vycet}.`, `IMGW has issued ${vycet} for the Polish part of the basin.`)
    : t("IMGW pro polskou část povodí aktuálně neeviduje žádnou hydrologickou výstrahu.",
      "IMGW currently has no hydrological warning issued for the Polish part of the basin.");
  const dlouhe = vystrahy.length > VYSTRAH_NA_ZACATEK + 1;
  const zobrazene = dlouhe && !rozbaleno ? vystrahy.slice(0, VYSTRAH_NA_ZACATEK) : vystrahy;
  const stare = ted - new Date(zkontrolovano).getTime() > STARE_VYSTRAHY;
  return `
    <p class="veta">${veta}</p>
    ${zobrazene.length ? `<ul class="vystrahy">${zobrazene.map(vystrahaHtml).join("")}</ul>` : ""}
    ${dlouhe ? `<button type="button" class="btn btn-text btn-sm ripple focus-ring-outer odkaz-tlacitko" data-rozbal="vystrahy"
      aria-expanded="${rozbaleno}">${rozbaleno ? t("Zobrazit méně", "Show fewer")
        : t(`Zobrazit všech ${vystrahy.length}`, `Show all ${vystrahy.length}`)}</button>` : ""}
    <p class="popis t-body-sm">${vystrahy.length ? `${t(`${pojem("stupen_vystrahy", "Stupně výstrah")} jsou tři, sucho IMGW vydává bez stupně.`,
      `There are three ${pojem("stupen_vystrahy", "warning levels")}, drought is issued without a level.`)} ` : ""}${t(
      `Seznam je z ${f.denACas(zkontrolovano)}${stare ? " a nemusí být aktuální" : ""}.`,
      `The list is from ${f.denACas(zkontrolovano)}${stare ? " and may be out of date" : ""}.`)}</p>`;
}

function vystrahaHtml(v) {
  const nazev = NAZVY_VYSTRAH[v.druh] ? t(...NAZVY_VYSTRAH[v.druh]) : v.jev;
  const barva = v.druh === "sucho" ? "--stav-sucho" : BARVY_STUPNU[v.stupen] ?? "--stav-bez-limitu";
  const udaje = [
    v.stupen && t(`${v.stupen}. stupeň`, `level ${v.stupen}`),
    v.do ? t(`platí do ${f.denACas(v.do)}`, `valid until ${f.denACas(v.do)}`)
      : t(`platí od ${f.datum(v.od)} do odvolání`, `valid from ${f.datum(v.od)} until further notice`),
    maHodnotu(v.pravdepodobnost) && t(`pravděpodobnost ${v.pravdepodobnost}\u00a0%`, `probability ${v.pravdepodobnost}%`),
  ].filter(Boolean).join(" · ");
  return `<li class="vystraha" style="--barva-stavu: var(${barva})">
    <span class="vystraha-stupen" aria-hidden="true">${v.stupen ?? ikona(v.druh === "sucho" ? "sucho" : "varovani")}</span>
    <div><strong>${f.bezpecne(nazev)}</strong>
      <span lang="pl">${v.oblasti.map((o) => f.bezpecne(o.nazev)).join(" · ")}</span>
      <span class="vystraha-udaje">${udaje}</span>
      ${v.prubeh ? `<details><summary>${t("Hydrologický popis IMGW (polsky)", "IMGW hydrological description (Polish)")}${SIPKA}</summary>
        <p lang="pl">${f.bezpecne(v.prubeh)}</p></details>` : ""}</div></li>`;
}

// Přesnost předpovědí

// chyby všech stanic dohromady vážené počtem porovnání
export function souhrnPresnosti(stanice, predstihy) {
  return predstihy.map((hodin) => {
    const udaje = stanice.map((s) => s.predstih[hodin]).filter((p) => p?.dvojic && maHodnotu(p.abs_chyba) && maHodnotu(p.setrvalost));
    const dvojic = udaje.reduce((soucet, p) => soucet + p.dvojic, 0);
    const prumer = (klic) => udaje.reduce((soucet, p) => soucet + p[klic] * p.dvojic, 0) / dvojic;
    return dvojic ? { hodin, dvojic, stanic: udaje.length, chyba: prumer("abs_chyba"), setrvalost: prumer("setrvalost") } : null;
  }).filter(Boolean);
}

const nazevDnu = (hodin) => f.pocet(hodin / 24, ["den", "dny", "dní"], ["day", "days"]);
const chybaText = (x) => `${f.cislo(Math.round(x * 10) / 10)}\u00a0cm`;

function blokPresnosti(zdroj, stanice, souhrn, nejvyssi, podleId) {
  const ustav = zdroj === "imgw" ? "IMGW" : t("ČHMÚ", "CHMI");
  const prvni = souhrn[0];
  const dnu = prvni.hodin / 24;
  const horizontCs = dnu === 1 ? "1 dne" : f.pocet(dnu, ["dne", "dnů", "dnů"], ["day", "days"]);
  const horizontEn = `${dnu}-day`;
  const zlepseni = prvni.setrvalost > 0 ? Math.round((1 - prvni.chyba / prvni.setrvalost) * 100) : 0;
  const veta = zlepseni > 0
    ? t(`V horizontu ${horizontCs} dosahuje předpověď o ${zlepseni}\u00a0% nižší chyby než model setrvalosti.`,
      `At a ${horizontEn} lead time, the forecast reduces error by ${zlepseni}% compared with the persistence baseline.`)
    : t(`V horizontu ${horizontCs} předpověď zatím nedosahuje nižší chyby než model setrvalosti.`,
      `At a ${horizontEn} lead time, the forecast does not yet outperform the persistence baseline.`);
  const pruh = (druh, hodnota) => `<span class="pruh ${druh}"><span style="width:${nejvyssi > 0 ? Math.max(1, (hodnota / nejvyssi) * 100) : 1}%"></span>
    <b class="cisla">${chybaText(hodnota)}</b></span>`;
  const radky = [...stanice].filter((s) => podleId.has(s.stanice))
    .sort((a, b) => podleId.get(a.stanice).properties.nazev.localeCompare(podleId.get(b.stanice).properties.nazev, "cs"));
  return `
    <div class="presnost-ustav">
      <h5>${t(`Předpovědi ${ustav}`, `${ustav} forecasts`)} <small>${f.pocet(prvni.stanic, ["stanice", "stanice", "stanic"], ["station", "stations"])}</small></h5>
      ${souhrn.map((s) => `<div class="presnost-radek"><span>${nazevDnu(s.hodin)}</span><span class="pruhy">
        ${pruh("predpoved", s.chyba)}${pruh("setrvalost", s.setrvalost)}</span></div>`).join("")}
      <p class="popis">${veta}</p>
      <details><summary>${t("Podle stanic", "By station")}${SIPKA}</summary>
        <div class="tabulka-obal"><table class="tabulka"><thead><tr><th class="vlevo">${t("Stanice", "Station")}</th>
          ${souhrn.map((s) => `<th>${nazevDnu(s.hodin)}</th>`).join("")}</tr></thead>
          <tbody>${radky.map((s) => `<tr><td class="vlevo">${tlacitkoStanice(podleId.get(s.stanice))}</td>${souhrn.map(({ hodin }) => {
            const p = s.predstih[hodin];
            return `<td>${p?.dvojic ? `<span class="cisla">${chybaText(p.abs_chyba)}</span> <small class="cisla">(${chybaText(p.setrvalost)})</small>` : "–"}</td>`;
          }).join("")}</tr>`).join("")}</tbody></table></div>
        <p class="popis t-body-sm">${t("V závorce je uvedena chyba modelu setrvalosti.", "The error of the persistence baseline is shown in brackets.")}</p></details>
    </div>`;
}

export function presnostHtml(data, prvky, zdroje) {
  const podleId = new Map(prvky.map((p) => [p.id, p]));
  const bloky = zdroje.map((zdroj) => {
    const stanice = data.stanice.filter((s) => s.zdroj === zdroj && podleId.has(s.stanice));
    return { zdroj, stanice, souhrn: souhrnPresnosti(stanice, data.predstihy) };
  }).filter((b) => b.souhrn.length);
  if (!bloky.length) {
    return `<p class="prazdna-karta">${t("Pro vyhodnocení přesnosti zatím není dostatek dat. Výpočet proběhne po doplnění následných měření k vydaným předpovědím.",
      "Insufficient data are currently available for accuracy evaluation. Verification will be computed once subsequent observations are recorded.")}</p>`;
  }
  const nejvyssi = Math.max(...bloky.flatMap((b) => b.souhrn.flatMap((s) => [s.chyba, s.setrvalost])));
  return `
    <p class="veta">${t(`Průměrná absolutní odchylka (${pojem("mae", "MAE")}) předpovězeného vodního stavu od naměřené hodnoty v centimetrech v závislosti na ${pojem("predstih", "předstihu předpovědi")}.`,
      `Mean absolute error (${pojem("mae", "MAE")}) of forecast water levels in centimetres relative to observed values by ${pojem("predstih", "forecast lead time")}.`)}</p>
    <div class="presnost-ustavy">${bloky.map((b) => blokPresnosti(b.zdroj, b.stanice, b.souhrn, nejvyssi, podleId)).join("")}</div>
    <div class="graf-legenda t-body-sm"><span><b class="vzorek predpoved"></b> ${t("předpověď", "forecast")}</span>
      <span><b class="vzorek setrvalost"></b> ${pojem("setrvalost", t("model setrvalosti", "persistence baseline"))}</span></div>
    <p class="popis t-body-sm">${t(`Vyhodnoceny jsou předpovědi za období ${f.datum(data.od)} až ${f.datum(data.do)}.`,
      `Forecasts from ${f.datum(data.od)} to ${f.datum(data.do)} are evaluated.`)}${bloky.length > 1
      ? ` ${t("Chyby ČHMÚ a IMGW nelze porovnávat přímo, protože každý ústav vydává předpovědi pro jiné vodní toky.",
        "CHMI and IMGW errors are not directly comparable because each institute forecasts different watercourses.")}` : ""}</p>`;
}
