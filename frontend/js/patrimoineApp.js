/**
 * Orchestrateur du 4e onglet Patrimoine (/patrimoine) :
 * couple les parcelles Majic personnes morales et les sociétés RNE/INPI par adresse.
 */

import {
  fetchParisRecentPermits,
  fetchPatrimoineCommune,
  fetchPatrimoineCompanies,
  fetchPatrimoineParcel,
  fetchPatrimoineSearch,
  scanParisTargets,
} from "./api.js";
import { closeDetailModal, copyCurrentAgentMarkdown, openProjectDetailByIndex } from "./detailDrawer.js";
import { escapeHtml, formatIntFr, showToast } from "./formatters.js";
import { closePatrimoineDrawer, renderPatrimoineDrawer } from "./patrimoineDrawer.js";
import { createPatrimoineMap } from "./patrimoineMap.js";
import { store } from "./state.js";

const DEFAULT_VIEW = { lat: 46.60335, lng: 2.35, zoom: 5.5 };

const state = {
  lat: DEFAULT_VIEW.lat,
  lng: DEFAULT_VIEW.lng,
  zoom: DEFAULT_VIEW.zoom,
  commCode: "",
  activeParcelId: "",
  activeTab: "owners",
  activeProfile: null,
  activePreset: "",
  isOrtho: false,
  majicVisible: true,
  inpiVisible: true,
  parisRecentVisible: true,
  permitsVisible: false,
  parcelLabelsVisible: true,
  lastClusters: [],
  lastParisRecents: [],
};

let mapApi = null;
let communeAbort = null;
let companiesAbort = null;
let parisRecentAbort = null;
let parisScanAbort = null;
let parcelAbort = null;
let searchAbort = null;
let refreshTimer = null;
let searchTimer = null;

function readMajicFilters() {
  const types = Array.from(document.querySelectorAll('input[name="majic_type"]:checked')).map((el) => el.value);
  const droits = Array.from(document.querySelectorAll('input[name="droit_group"]:checked')).map((el) => el.value);
  const incP = document.getElementById("chk-src-parcelles")?.checked ?? true;
  const incL = document.getElementById("chk-src-locaux")?.checked ?? true;
  const minAge = document.getElementById("sel-majic-min-age")?.value || "";
  const held2019 = document.getElementById("chk-held-2019")?.checked ?? false;
  const withPermits = document.getElementById("chk-with-permits")?.checked ?? false;
  const minSurf = document.getElementById("inp-min-surface")?.value || "";
  const maxSurf = document.getElementById("inp-max-surface")?.value || "";
  const ownerQ = document.getElementById("inp-owner-query")?.value?.trim() || "";
  return { types, droits, incP, incL, minAge, held2019, withPermits, minSurf, maxSurf, ownerQ };
}

function readInpiFilters() {
  const types = Array.from(document.querySelectorAll('input[name="inpi_type"]:checked')).map((el) => el.value);
  const minAge = document.getElementById("sel-inpi-min-age")?.value || "";
  const activeOnly = document.getElementById("chk-inpi-active")?.checked ?? true;
  return { types, minAge, activeOnly };
}

function syncUrl() {
  const sp = new URLSearchParams();
  sp.set("lat", state.lat.toFixed(5));
  sp.set("lng", state.lng.toFixed(5));
  sp.set("zoom", state.zoom.toFixed(2));
  if (state.commCode) sp.set("comm", state.commCode);
  if (state.activeParcelId) sp.set("parcel", state.activeParcelId);
  if (state.activePreset) sp.set("preset", state.activePreset);
  const mf = readMajicFilters();
  if (mf.minAge) sp.set("min_age", mf.minAge);
  if (mf.held2019) sp.set("held2019", "1");
  window.history.replaceState(null, "", `${window.location.pathname}?${sp.toString()}`);
}

function hydrateFromUrl() {
  const sp = new URLSearchParams(window.location.search);
  const lat = Number(sp.get("lat"));
  const lng = Number(sp.get("lng"));
  const zoom = Number(sp.get("zoom"));
  if (Number.isFinite(lat) && lat >= -90 && lat <= 90) state.lat = lat;
  if (Number.isFinite(lng) && lng >= -180 && lng <= 180) state.lng = lng;
  if (Number.isFinite(zoom) && zoom >= 4 && zoom <= 19) state.zoom = zoom;
  if (sp.get("comm")) state.commCode = sp.get("comm").toUpperCase();
  if (sp.get("parcel")) state.activeParcelId = sp.get("parcel").toUpperCase();
  if (sp.get("preset")) applyPreset(sp.get("preset"), false);
  if (sp.get("min_age")) {
    const sel = document.getElementById("sel-majic-min-age");
    if (sel) sel.value = sp.get("min_age");
    const selI = document.getElementById("sel-inpi-min-age");
    if (selI) selI.value = sp.get("min_age");
  }
  if (sp.get("held2019") === "1") {
    const chk = document.getElementById("chk-held-2019");
    if (chk) chk.checked = true;
  }
}

function setStatusNote(text) {
  const el = document.getElementById("pat-status-note");
  if (el) el.textContent = text;
}

function applyPreset(preset, triggerReload = true) {
  state.activePreset = preset || "";
  document.querySelectorAll(".pat-preset-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.preset === state.activePreset);
  });

  const setChecks = (name, vals) => {
    document.querySelectorAll(`input[name="${name}"]`).forEach((el) => {
      el.checked = vals.includes(el.value);
    });
  };
  const selMajic = document.getElementById("sel-majic-min-age");
  const selInpi = document.getElementById("sel-inpi-min-age");
  const chk2019 = document.getElementById("chk-held-2019");
  const chkPerm = document.getElementById("chk-with-permits");

  if (preset === "direct_owners") {
    setChecks("majic_type", ["sci", "sccv", "societe", "public"]);
    setChecks("droit_group", ["pleine_propriete", "demembrement"]);
    setChecks("inpi_type", ["sci", "sccv", "societe"]);
    if (selMajic) selMajic.value = "";
    if (selInpi) selInpi.value = "";
    if (chk2019) chk2019.checked = false;
    if (chkPerm) chkPerm.checked = false;
  } else if (preset === "demembrement") {
    setChecks("majic_type", ["sci", "sccv", "societe", "public"]);
    setChecks("droit_group", ["demembrement"]);
    setChecks("inpi_type", ["sci", "sccv", "societe"]);
    if (selMajic) selMajic.value = "";
    if (selInpi) selInpi.value = "";
    if (chk2019) chk2019.checked = false;
    if (chkPerm) chkPerm.checked = false;
  } else if (preset === "sci_10") {
    setChecks("majic_type", ["sci"]);
    setChecks("droit_group", ["pleine_propriete", "demembrement"]);
    setChecks("inpi_type", ["sci"]);
    if (selMajic) selMajic.value = "10";
    if (selInpi) selInpi.value = "10";
    if (chk2019) chk2019.checked = false;
    if (chkPerm) chkPerm.checked = false;
  } else if (preset === "sci_all") {
    setChecks("majic_type", ["sci", "sccv"]);
    setChecks("droit_group", ["pleine_propriete", "demembrement"]);
    setChecks("inpi_type", ["sci", "sccv"]);
    if (selMajic) selMajic.value = "";
    if (selInpi) selInpi.value = "";
    if (chk2019) chk2019.checked = false;
    if (chkPerm) chkPerm.checked = false;
  } else if (preset === "private") {
    setChecks("majic_type", ["sci", "sccv", "societe"]);
    setChecks("droit_group", ["pleine_propriete", "demembrement"]);
    setChecks("inpi_type", ["sci", "sccv", "societe"]);
    if (selMajic) selMajic.value = "";
    if (selInpi) selInpi.value = "";
    if (chk2019) chk2019.checked = false;
    if (chkPerm) chkPerm.checked = false;
  } else if (preset === "permits") {
    setChecks("majic_type", ["sci", "sccv", "societe", "public"]);
    setChecks("droit_group", ["pleine_propriete", "demembrement", "gestionnaire", "bail_special"]);
    if (chkPerm) chkPerm.checked = true;
    const lp = document.getElementById("chk-layer-permits");
    if (lp) {
      lp.checked = true;
      state.permitsVisible = true;
      mapApi?.setPermitsVisible(true);
    }
  } else if (preset === "all") {
    setChecks("majic_type", ["sci", "sccv", "societe", "public"]);
    setChecks("droit_group", ["pleine_propriete", "demembrement", "gestionnaire", "bail_special"]);
    setChecks("inpi_type", ["sci", "sccv", "societe", "public"]);
    if (selMajic) selMajic.value = "";
    if (selInpi) selInpi.value = "";
    if (chk2019) chk2019.checked = false;
    if (chkPerm) chkPerm.checked = false;
  }

  if (triggerReload) {
    syncUrl();
    scheduleDataRefresh(50);
  }
}

async function loadCommuneMajic() {
  if (!state.majicVisible || state.zoom < 13.5 || !state.commCode) {
    mapApi?.applyMajicParcels([]);
    return;
  }
  if (communeAbort) communeAbort.abort();
  const ac = new AbortController();
  communeAbort = ac;

  const mf = readMajicFilters();
  const sp = new URLSearchParams();
  if (mf.types.length > 0) sp.set("owner_types", mf.types.join(","));
  if (mf.droits.length > 0) sp.set("droit_groups", mf.droits.join(","));
  sp.set("include_parcelles", mf.incP ? "true" : "false");
  sp.set("include_locaux", mf.incL ? "true" : "false");
  if (mf.minAge) sp.set("min_age_years", mf.minAge);
  if (mf.held2019) sp.set("held_since_2019", "true");
  if (mf.withPermits) sp.set("with_permits_only", "true");
  if (mf.minSurf) sp.set("min_surface", mf.minSurf);
  if (mf.maxSurf) sp.set("max_surface", mf.maxSurf);
  if (mf.ownerQ) sp.set("owner_query", mf.ownerQ);

  setStatusNote(`Chargement Majic (${state.commCode})…`);
  try {
    const res = await fetchPatrimoineCommune(state.commCode, sp.toString(), ac.signal);
    if (ac.signal.aborted) return;
    mapApi?.applyMajicParcels(res.parcels || []);
    const st = res.stats || {};
    document.getElementById("kpi-majic-count").textContent = formatIntFr(st.matched_parcels || 0);
    document.getElementById("kpi-sci-count").textContent = formatIntFr((st.sci_count || 0) + (st.sccv_count || 0));
    const rneInfo =
      st.rne_total_sirens > 0
        ? ` · Âge RNE vérifié sur ${st.rne_checked_sirens}/${st.rne_total_sirens} SIREN`
        : "";
    const demInfo = st.demembrement_count ? ` · ${st.demembrement_count} usufruit/NP` : "";
    const gestInfo = st.gestionnaire_count ? ` · ${st.gestionnaire_count} syndics/gest.` : "";
    setStatusNote(
      `Commune ${res.comm_code} · ${formatIntFr(st.matched_parcels || 0)}/${formatIntFr(st.total_majic_parcels || 0)} parcelles Majic${demInfo}${gestInfo}${st.held_2019_count ? ` · ${st.held_2019_count} ≤ 2019` : ""}${rneInfo}`
    );
  } catch (err) {
    if (err.name === "AbortError") return;
    setStatusNote(`Erreur Majic : ${err.message}`);
  }
}

async function loadAreaCompanies() {
  if (!state.inpiVisible || state.zoom < 14) {
    state.lastClusters = [];
    mapApi?.setCompaniesGeoJson([]);
    document.getElementById("kpi-inpi-count").textContent = "—";
    return;
  }
  if (companiesAbort) companiesAbort.abort();
  const ac = new AbortController();
  companiesAbort = ac;

  const inf = readInpiFilters();
  const sp = new URLSearchParams();
  sp.set("lat", state.lat.toFixed(6));
  sp.set("lon", state.lng.toFixed(6));
  sp.set("radius_km", state.zoom >= 16.5 ? "0.25" : state.zoom >= 15.2 ? "0.45" : "0.8");
  if (inf.types.length > 0) sp.set("owner_types", inf.types.join(","));
  if (inf.minAge) sp.set("min_age_years", inf.minAge);
  sp.set("active_only", inf.activeOnly ? "true" : "false");

  try {
    const res = await fetchPatrimoineCompanies(sp.toString(), ac.signal);
    if (ac.signal.aborted) return;
    state.lastClusters = res.clusters || [];
    mapApi?.setCompaniesGeoJson(state.lastClusters);
    document.getElementById("kpi-inpi-count").textContent = formatIntFr(res.matched_companies || 0);
  } catch (err) {
    if (err.name === "AbortError") return;
    showToast(`Erreur RNE/INPI : ${err.message}`);
  }
}

function isParisScope() {
  return Boolean(state.commCode && state.commCode.startsWith("75"));
}

async function loadParisRecentLayer() {
  const hintEl = document.getElementById("pat-paris-hint");
  const scanBtn = document.getElementById("btn-paris-scan-targets");
  const onParis = isParisScope() && state.zoom >= 13.5;

  if (scanBtn) scanBtn.disabled = !onParis;
  if (!onParis) {
    state.lastParisRecents = [];
    mapApi?.setParisRecentGeoJson([]);
    if (hintEl) {
      hintEl.textContent = "Actif sur Paris (75, z ≥ 14) : noms sur permis < 6 mois + historique PC croisé Majic.";
    }
    return;
  }

  if (!state.parisRecentVisible) {
    mapApi?.setParisRecentGeoJson([]);
    if (hintEl) hintEl.textContent = `Paris (${state.commCode}) · couche < 6 mois masquée.`;
    return;
  }

  if (parisRecentAbort) parisRecentAbort.abort();
  const ac = new AbortController();
  parisRecentAbort = ac;

  const onlyPc = document.getElementById("chk-paris-recent-pc")?.checked ?? false;
  const q = document.getElementById("inp-paris-recent-q")?.value?.trim() || "";
  const sp = new URLSearchParams();
  sp.set("lat", state.lat.toFixed(6));
  sp.set("lon", state.lng.toFixed(6));
  sp.set("radius_m", state.zoom >= 16.5 ? "350" : state.zoom >= 15.2 ? "550" : "900");
  if (onlyPc) sp.set("only_pc", "true");
  if (q) sp.set("q", q);
  sp.set("limit", "100");

  try {
    const res = await fetchParisRecentPermits(sp.toString(), ac.signal);
    if (ac.signal.aborted) return;
    state.lastParisRecents = res.items || [];
    mapApi?.setParisRecentGeoJson(state.lastParisRecents);
    const pcCnt = state.lastParisRecents.filter((it) => it.is_pc).length;
    if (hintEl) {
      hintEl.textContent = `Paris (${state.commCode}) · ${formatIntFr(state.lastParisRecents.length)} dossier(s) < 6 mois (${pcCnt} PC) avec demandeur nommé.`;
    }
  } catch (err) {
    if (err.name === "AbortError") return;
    if (hintEl) hintEl.textContent = `Paris Open Data indisponible : ${err.message}`;
  }
}

async function runParisTargetScan() {
  const resultsEl = document.getElementById("pat-paris-scan-results");
  const btn = document.getElementById("btn-paris-scan-targets");
  if (!isParisScope() || state.zoom < 14) {
    showToast("Zoomez sur un arrondissement de Paris (z ≥ 14) pour scanner les cibles Majic × PC.");
    return;
  }
  const visible = mapApi?.getVisibleMatchedParcels?.(18) || [];
  if (visible.length === 0) {
    showToast("Aucune parcelle Majic propriétaire directe visible dans le cadre actuel.");
    return;
  }
  if (parisScanAbort) parisScanAbort.abort();
  const ac = new AbortController();
  parisScanAbort = ac;

  if (btn) {
    btn.disabled = true;
    btn.textContent = `Analyse de ${visible.length} immeubles sur Paris Open Data…`;
  }
  if (resultsEl) {
    resultsEl.classList.remove("hidden");
    resultsEl.innerHTML = `<div class="pat-scan-summary">Croisement de ${visible.length} parcelles Majic avec l'historique PC Paris…</div>`;
  }

  try {
    const res = await scanParisTargets(visible, ac.signal);
    if (ac.signal.aborted) return;
    const items = res.items || [];
    if (resultsEl) {
      const summaryHtml = `<div class="pat-scan-summary">${formatIntFr(res.target_matches || 0)} cible(s) prioritaire(s) · ${formatIntFr(res.zero_pc_count || 0)} avec 0 PC · ${formatIntFr(res.old_pc_count || 0)} avec PC ancien (sur ${res.scanned || 0})</div>`;
      const cardsHtml = items
        .map((it, idx) => {
          const pcTxt =
            it.pc_status === "zero_pc"
              ? "0 PC historique"
              : it.pc_status === "single_old_pc"
              ? `1 PC ancien (${it.last_pc_year || "—"})`
              : it.pc_status === "old_pc_only"
              ? `${it.pc_count} PC anciens (${it.last_pc_year || "—"})`
              : `${it.pc_count} PC (dernier ${it.last_pc_year || "—"})`;
          const kind = it.is_indivision
            ? `Indivision (${it.direct_owners_count} PM)`
            : it.primary_droit_group === "demembrement"
            ? "Usufruit/NP"
            : it.base_category === "sci"
            ? "SCI mono"
            : it.primary_forme || "PM";
          return `
            <button type="button" class="pat-scan-item ${it.target_match ? "pat-scan-item--target" : ""}" data-scan-idx="${idx}">
              <span class="pat-scan-item-title">${escapeHtml(it.primary_owner || it.parcel_id)}</span>
              <span class="pat-scan-item-sub">${escapeHtml(kind)} · <strong>${escapeHtml(pcTxt)}</strong>${it.surface_m2 ? ` · ${formatIntFr(it.surface_m2)} m²` : ""}</span>
              <span class="pat-scan-item-sub">${escapeHtml(it.address || it.parcel_id)}</span>
            </button>
          `;
        })
        .join("");
      resultsEl.innerHTML = `${summaryHtml}${cardsHtml}`;
      resultsEl.querySelectorAll("[data-scan-idx]").forEach((el) => {
        el.addEventListener("click", () => {
          const target = items[Number(el.dataset.scanIdx)];
          if (!target) return;
          mapApi?.flyTo({ lon: target.lon, lat: target.lat, zoom: Math.max(state.zoom, 17.2) });
          inspectParcel({ parcelId: target.parcel_id, lon: target.lon, lat: target.lat, initialTab: "paris" });
        });
      });
    }
  } catch (err) {
    if (err.name === "AbortError") return;
    showToast(`Erreur scan Paris Open Data : ${err.message}`);
  } finally {
    if (btn) {
      btn.disabled = !isParisScope();
      btn.textContent = "Scanner cibles SCI / Indiv. × 0 ou 1 PC";
    }
  }
}

function scheduleDataRefresh(delayMs = 260) {
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(() => {
    const showBanner = state.zoom < 13.5;
    document.getElementById("pat-zoom-banner")?.classList.toggle("hidden", !showBanner);
    document.getElementById("pat-commune-badge").textContent =
      state.zoom >= 13.5 && state.commCode ? `Commune ${state.commCode}` : "Zoomer sur une commune";
    loadCommuneMajic();
    loadAreaCompanies();
    loadParisRecentLayer();
  }, delayMs);
}

function openDrawerForProfile(profile) {
  state.activeProfile = profile;
  renderPatrimoineDrawer({
    profile,
    activeTab: state.activeTab,
    onTabChange(tab) {
      state.activeTab = tab;
      openDrawerForProfile(state.activeProfile);
    },
    onClose() {
      state.activeParcelId = "";
      state.activeProfile = null;
      mapApi?.setSelectedParcel([]);
      closePatrimoineDrawer();
      syncUrl();
    },
    onOpenPermit(item, idx, items) {
      store.searchResult = { items };
      openProjectDetailByIndex(idx);
    },
  });
}

async function inspectParcel({ parcelId, altParcelId = null, lon = null, lat = null, initialTab = "owners" }) {
  if (!parcelId) return;
  if (parcelAbort) parcelAbort.abort();
  const ac = new AbortController();
  parcelAbort = ac;

  state.activeParcelId = parcelId;
  state.activeTab = initialTab || "owners";
  mapApi?.setSelectedParcel([parcelId, altParcelId].filter(Boolean));
  openDrawerForProfile(null);
  syncUrl();

  const sp = new URLSearchParams();
  if (Number.isFinite(Number(lon))) sp.set("lon", String(lon));
  if (Number.isFinite(Number(lat))) sp.set("lat", String(lat));
  if (state.commCode) sp.set("comm_code", state.commCode);

  try {
    const profile = await fetchPatrimoineParcel(parcelId, sp.toString(), ac.signal);
    if (ac.signal.aborted) return;
    openDrawerForProfile(profile);
  } catch (err) {
    if (err.name === "AbortError") return;
    showToast(`Erreur fiche parcelle : ${err.message}`);
    closePatrimoineDrawer();
  }
}

function inspectCompanyCluster({ idx }) {
  const cl = state.lastClusters[idx];
  if (!cl) return;
  state.activeTab = "companies";
  openDrawerForProfile({
    parcel_id: null,
    address: cl.address,
    address_hint: `${cl.count} société(s) domiciliée(s) · INPI`,
    found_majic: false,
    held_since_2019: false,
    owners: [],
    companies_at_address: cl.companies || [],
    linked_people: (cl.companies || []).flatMap((c) =>
      (c.dirigeants_physiques || []).map((d) => ({
        nom_complet: d.full_name || d.nom_complet || "",
        qualite: d.qualite,
        annee_de_naissance: d.annee_de_naissance,
        type: "physique",
        company_name: c.denomination,
        company_siren: c.siren,
        relation: "Société à l'adresse",
        links: d.links,
      }))
    ),
    permits: [],
    counts: {
      owners: 0,
      companies: (cl.companies || []).length,
      people: (cl.companies || []).reduce((s, c) => s + (c.dirigeants_physiques?.length || 0), 0),
      permits: 0,
    },
  });
}

function inspectParisPermitPoint({ idx }) {
  const it = state.lastParisRecents[idx];
  if (!it) return;
  state.activeTab = "paris";
  openDrawerForProfile({
    parcel_id: null,
    address: it.adresse || it.nom_dossier,
    address_hint: `${it.type_dossier || "Paris < 6 mois"} · ${it.demandeur || "Demandeur non publié"}`,
    found_majic: false,
    held_since_2019: false,
    owners: [],
    companies_at_address: [],
    linked_people: [],
    permits: [],
    paris_urbanisme: {
      is_paris: true,
      address: it.adresse ? { label: it.adresse } : null,
      diagnostic: {
        address_used: it.adresse || null,
        pc_status: it.is_pc ? "recent_pc" : "zero_pc",
        pc_status_label: it.type_dossier || "Dossier récent < 6 mois",
        pc_count: it.is_pc ? 1 : 0,
        historic_total: 0,
        recent_total: 1,
        target_match: false,
        verdict: `${it.type_dossier || "Dossier < 6 mois"} · Demandeur : ${it.demandeur || "Non publié"}`,
      },
      recent_permits: [it],
      historic_permits: [],
      source_urls: {
        recents: "https://opendata.paris.fr/explore/assets/dossiers-recents-durbanisme/",
        historique: "https://opendata.paris.fr/explore/assets/autorisations-durbanisme-h/view/",
      },
    },
    counts: {
      owners: 0,
      companies: 0,
      people: 0,
      permits: 0,
      paris_urbanisme: 1,
    },
  });
}

function bindSearch() {
  const input = document.getElementById("pat-search-input");
  const clearBtn = document.getElementById("pat-search-clear");
  const box = document.getElementById("pat-search-suggestions");
  if (!input || !box) return;

  const hide = () => {
    box.classList.add("hidden");
    box.innerHTML = "";
  };

  const runSearch = async () => {
    const q = input.value.trim();
    clearBtn?.classList.toggle("hidden", !q);
    if (q.length < 2) {
      hide();
      return;
    }
    if (searchAbort) searchAbort.abort();
    searchAbort = new AbortController();
    try {
      const res = await fetchPatrimoineSearch(q, searchAbort.signal);
      const items = res.items || [];
      if (items.length === 0) {
        box.innerHTML = `<div class="pat-sugg-item"><span class="pat-sugg-sub">Aucun résultat trouvé.</span></div>`;
        box.classList.remove("hidden");
        return;
      }
      box.innerHTML = items
        .map(
          (it, idx) => `
          <button type="button" class="pat-sugg-item" data-sugg-idx="${idx}">
            <div class="pat-sugg-top">
              <span class="pat-sugg-kind pat-sugg-kind--${escapeHtml(it.kind || "commune")}">${escapeHtml(it.kind || "lieu")}</span>
              <span>${escapeHtml(it.label || "")}</span>
            </div>
            ${it.subtitle ? `<span class="pat-sugg-sub">${escapeHtml(it.subtitle)}</span>` : ""}
          </button>`
        )
        .join("");
      box.classList.remove("hidden");
      box.querySelectorAll("[data-sugg-idx]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const picked = items[Number(btn.dataset.suggIdx)];
          if (!picked) return;
          hide();
          input.value = picked.label || "";
          if (picked.comm_code) state.commCode = picked.comm_code;
          mapApi?.flyTo({ lon: picked.lon, lat: picked.lat, zoom: picked.zoom || 16.5 });
          if (picked.kind === "parcelle" && picked.parcel_id) {
            inspectParcel({ parcelId: picked.parcel_id, lon: picked.lon, lat: picked.lat });
          }
        });
      });
    } catch (err) {
      if (err.name === "AbortError") return;
    }
  };

  input.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(runSearch, 260);
  });
  document.getElementById("pat-search-go")?.addEventListener("click", runSearch);
  clearBtn?.addEventListener("click", () => {
    input.value = "";
    clearBtn.classList.add("hidden");
    hide();
  });
}

function bindEvents() {
  document.querySelectorAll(".pat-preset-btn").forEach((btn) => {
    btn.addEventListener("click", () => applyPreset(btn.dataset.preset, true));
  });

  document.querySelectorAll("[data-fly]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const [lat, lng, zoom, comm] = (btn.dataset.fly || "").split(",");
      if (comm) state.commCode = comm;
      mapApi?.flyTo({ lat: Number(lat), lon: Number(lng), zoom: Number(zoom) });
    });
  });

  const filterSelectors = [
    'input[name="majic_type"]',
    'input[name="droit_group"]',
    'input[name="inpi_type"]',
    "#chk-src-parcelles",
    "#chk-src-locaux",
    "#sel-majic-min-age",
    "#sel-inpi-min-age",
    "#chk-held-2019",
    "#chk-with-permits",
    "#chk-inpi-active",
    "#inp-min-surface",
    "#inp-max-surface",
    "#inp-owner-query",
  ];
  filterSelectors.forEach((sel) => {
    document.querySelectorAll(sel).forEach((el) => {
      el.addEventListener("change", () => {
        state.activePreset = "";
        document.querySelectorAll(".pat-preset-btn").forEach((b) => b.classList.remove("active"));
        syncUrl();
        scheduleDataRefresh(180);
      });
      if (el.tagName === "INPUT" && (el.type === "search" || el.type === "number")) {
        el.addEventListener("input", () => scheduleDataRefresh(360));
      }
    });
  });

  document.getElementById("chk-layer-majic")?.addEventListener("change", (ev) => {
    state.majicVisible = ev.target.checked;
    mapApi?.setMajicVisible(state.majicVisible);
    if (state.majicVisible) loadCommuneMajic();
  });
  document.getElementById("chk-layer-inpi")?.addEventListener("change", (ev) => {
    state.inpiVisible = ev.target.checked;
    mapApi?.setCompaniesVisible(state.inpiVisible);
    if (state.inpiVisible) loadAreaCompanies();
  });
  document.getElementById("chk-layer-paris-recent")?.addEventListener("change", (ev) => {
    state.parisRecentVisible = ev.target.checked;
    mapApi?.setParisRecentVisible(state.parisRecentVisible);
    loadParisRecentLayer();
  });
  document.getElementById("chk-paris-recent-pc")?.addEventListener("change", () => {
    loadParisRecentLayer();
  });
  document.getElementById("inp-paris-recent-q")?.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(loadParisRecentLayer, 350);
  });
  document.getElementById("btn-paris-scan-targets")?.addEventListener("click", runParisTargetScan);
  document.getElementById("chk-layer-permits")?.addEventListener("change", (ev) => {
    state.permitsVisible = ev.target.checked;
    mapApi?.setPermitsVisible(state.permitsVisible);
  });
  document.getElementById("chk-layer-parcel-labels")?.addEventListener("change", (ev) => {
    state.parcelLabelsVisible = ev.target.checked;
    mapApi?.setParcelLabelsVisible(state.parcelLabelsVisible);
  });

  document.getElementById("btn-pat-basemap")?.addEventListener("click", () => {
    state.isOrtho = !state.isOrtho;
    mapApi?.setBasemap(state.isOrtho);
    const lbl = document.getElementById("pat-basemap-label");
    if (lbl) lbl.textContent = state.isOrtho ? "Plan" : "Satellite";
  });

  document.getElementById("btn-toggle-pat-sidebar")?.addEventListener("click", () => {
    document.getElementById("pat-sidebar")?.classList.add("collapsed");
    document.getElementById("btn-expand-pat-sidebar")?.classList.remove("hidden");
    setTimeout(() => mapApi?.resize(), 60);
  });
  document.getElementById("btn-expand-pat-sidebar")?.addEventListener("click", () => {
    document.getElementById("pat-sidebar")?.classList.remove("collapsed");
    document.getElementById("btn-expand-pat-sidebar")?.classList.add("hidden");
    setTimeout(() => mapApi?.resize(), 60);
  });

  document.getElementById("btn-pat-reset")?.addEventListener("click", () => {
    document.getElementById("inp-min-surface").value = "";
    document.getElementById("inp-max-surface").value = "";
    document.getElementById("inp-owner-query").value = "";
    applyPreset("all", true);
  });

  // Modale détail Sitadel partagée
  document.getElementById("btn-close-detail")?.addEventListener("click", closeDetailModal);
  document.getElementById("detail-backdrop")?.addEventListener("click", closeDetailModal);
  document.getElementById("btn-copy-agent-md")?.addEventListener("click", copyCurrentAgentMarkdown);
  bindSearch();
}

function init() {
  hydrateFromUrl();
  bindEvents();

  mapApi = createPatrimoineMap({
    containerId: "patrimoine-map",
    tooltipId: "pat-tooltip",
    initialView: { lat: state.lat, lng: state.lng, zoom: state.zoom },
    onCameraChange({ lat, lng, zoom, commCode }) {
      state.lat = lat;
      state.lng = lng;
      state.zoom = zoom;
      if (commCode) state.commCode = commCode;
      syncUrl();
      scheduleDataRefresh(250);
    },
    onClickParcel: inspectParcel,
    onClickCompanyCluster: inspectCompanyCluster,
    onClickParisPermit: inspectParisPermitPoint,
  });

  if (state.activeParcelId) {
    setTimeout(() => inspectParcel({ parcelId: state.activeParcelId, lon: state.lng, lat: state.lat }), 600);
  }
}

init();
