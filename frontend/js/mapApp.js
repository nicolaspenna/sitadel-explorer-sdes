/**
 * Orchestrateur principal de la page Carte interactive (/carte) :
 * initialisation MapLibre, synchronisation bidirectionnelle URL/filtres/Explorateur et inspection.
 */

import {
  fetchMapChoropleth,
  fetchMapGeoSuggest,
  fetchMapInspect,
  fetchMapStats,
  fetchMapStatus,
  fetchMetadata,
  fetchParcelOwners,
  triggerMapCommuneUpgrade,
  triggerMapHydrate,
} from "./api.js";
import {
  closeDetailModal,
  copyCurrentAgentMarkdown,
  openProjectDetailByIndex,
} from "./detailDrawer.js";
import { resolveExactPlmCommCode } from "./detailSections.js";
import { escapeHtml, formatIntFr, showToast } from "./formatters.js";
import { createMapEngine } from "./mapEngine.js";
import { DATASET_COLORS, ETAT_COLORS, NATURE_COLORS } from "./mapLayers.js";
import {
  refreshInspectGovernancePreviews,
  renderInspectSidebar,
  renderTerritorySidebar,
  updateMapParcelOwnersSlot,
} from "./mapSidebar.js";
import {
  ALL_DATASETS,
  createDefaultFilters,
  hydrateStateFromUrl,
  serializeApiQuery,
  store,
} from "./state.js";

const DEFAULT_VIEW = { lat: 46.603354, lng: 2.35, zoom: 5.4 };
const QUICK_YEARS = [2026, 2025, 2024, 2023, 2022, 2021, 2020];
const VALID_COLOR_MODES = ["dataset", "nature", "etat"];
const VALID_LEVELS = ["france", "region", "departement", "commune"];

const mapState = {
  lat: DEFAULT_VIEW.lat,
  lng: DEFAULT_VIEW.lng,
  zoom: DEFAULT_VIEW.zoom,
  bbox: null,
  level: "france",
  code: null,
  label: "France entière",
  colorMode: "dataset",
  isOrtho: false,
  showChoropleth: true,
  showCadastre: true,
  companiesOnly: false,
  activeParcelId: null,
  inspectActive: false,
  inspectContext: null,
  inspectResult: null,
  stats: null,
  status: null,
  lastChoroLevel: null,
  lastChoroParent: null,
  lastChoroQuery: null,
};

let engine = null;
let statsAbort = null;
let choroAbort = null;
let inspectAbort = null;
let mapParcelOwnersAbort = null;
let geoSearchAbort = null;
let statusAbort = null;

let filterDebounceTimer = null;
let cameraDebounceTimer = null;
let geoSearchDebounceTimer = null;
let hydrating = false;

const upgradedCommunes = new Set();
const upgradingCommunes = new Set();

function parseFiniteCoord(raw, min, max, fallback) {
  if (raw === null || raw === undefined || raw === "") return fallback;
  const num = Number(raw);
  return Number.isFinite(num) && num >= min && num <= max ? num : fallback;
}

function resolveScopeLabel(level, code, explicitLabel = "") {
  if (explicitLabel && explicitLabel.trim()) return explicitLabel.trim();
  if (level === "france" || !code) return "France entière";
  const refs = store.metadata?.referentiels;
  if (level === "region" && Array.isArray(refs?.regions)) {
    const hit = refs.regions.find((r) => String(r.code) === String(code));
    if (hit) return `${hit.name} (${hit.code})`;
  }
  if (level === "departement" && Array.isArray(refs?.departements)) {
    const hit = refs.departements.find(
      (d) => String(d.code).toUpperCase() === String(code).toUpperCase()
    );
    if (hit) return `${hit.name} (${hit.code})`;
  }
  if (level === "region") return `Région ${code}`;
  if (level === "departement") return `Département ${code}`;
  if (level === "commune") return `Commune ${code}`;
  return "France entière";
}

function hydrateMapStateFromUrl() {
  const sp = new URLSearchParams(window.location.search);
  const hadExplicitDatasets = sp.has("datasets") && Boolean(sp.get("datasets"));

  hydrateStateFromUrl(window.location.search);
  if (!hadExplicitDatasets) {
    store.filters.datasets = [...ALL_DATASETS];
  }

  mapState.companiesOnly =
    sp.get("companies_only") === "true" || sp.get("companies_only") === "1";
  mapState.lat = parseFiniteCoord(sp.get("lat"), -85, 85, DEFAULT_VIEW.lat);
  mapState.lng = parseFiniteCoord(sp.get("lng"), -180, 180, DEFAULT_VIEW.lng);
  mapState.zoom = parseFiniteCoord(sp.get("zoom"), 3, 19, DEFAULT_VIEW.zoom);

  const rawLevel = sp.get("level") || "france";
  mapState.level = VALID_LEVELS.includes(rawLevel) ? rawLevel : "france";
  mapState.code = sp.get("code")?.trim() || null;
  if (mapState.level === "france" || !mapState.code) {
    mapState.level = "france";
    mapState.code = null;
  }
  mapState.label = resolveScopeLabel(mapState.level, mapState.code, sp.get("label") || "");

  const rawColor = sp.get("color_by") || "dataset";
  mapState.colorMode = VALID_COLOR_MODES.includes(rawColor) ? rawColor : "dataset";

  const rawParcel = sp.get("parcel")?.trim() || "";
  mapState.activeParcelId = rawParcel ? rawParcel.toUpperCase() : null;
  mapState.inspectActive = Boolean(mapState.activeParcelId);
  if (mapState.activeParcelId) {
    mapState.inspectContext = {
      parcelId: mapState.activeParcelId,
      lon: mapState.lng,
      lat: mapState.lat,
      zoom: mapState.zoom,
      cnt: 1,
    };
  }
}

/**
 * Construit la query string filtre canonique compatible `/api/map/*`.
 */
export function buildFilterQueryString() {
  const baseQs = serializeApiQuery(store.filters, { includePagination: false });
  const sp = new URLSearchParams(baseQs);
  if (mapState.companiesOnly) {
    sp.set("companies_only", "true");
  }
  return sp.toString();
}

function expandPlmForExplorer(commCode) {
  if (commCode === "75056") return Array.from({ length: 20 }, (_, i) => `751${String(i + 1).padStart(2, "0")}`);
  if (commCode === "69123") return Array.from({ length: 9 }, (_, i) => `6938${i + 1}`);
  if (commCode === "13055") return Array.from({ length: 16 }, (_, i) => `132${String(i + 1).padStart(2, "0")}`);
  return [commCode];
}

function syncExplorerNavLink() {
  const explorerLink = document.getElementById("nav-link-explorer");
  if (!explorerLink) return;
  const baseQs = serializeApiQuery(store.filters, { includePagination: false });
  const sp = new URLSearchParams(baseQs);
  const locs = [...store.filters.locations];
  if (!locs.length && mapState.level !== "france" && mapState.code) {
    if (mapState.level === "region") {
      sp.set("reg_codes", mapState.code);
      locs.push({ kind: "region", code: mapState.code, label: mapState.label || `Région ${mapState.code}` });
    } else if (mapState.level === "departement") {
      sp.set("dep_codes", mapState.code);
      locs.push({ kind: "departement", code: mapState.code, label: mapState.label || `Dép. ${mapState.code}` });
    } else if (mapState.level === "commune") {
      const expanded = expandPlmForExplorer(mapState.code);
      sp.set("comm_codes", expanded.join(","));
      for (const c of expanded) {
        locs.push({ kind: "commune", code: c, label: expanded.length > 1 ? `Arr. ${c}` : (mapState.label || `Commune ${c}`) });
      }
    }
  }
  if (locs.length) {
    sp.set("loc_labels", JSON.stringify(locs));
  }
  const qs = sp.toString();
  explorerLink.href = qs ? `/?${qs}` : "/";
}

function syncMapUrl() {
  const sp = new URLSearchParams(buildFilterQueryString());
  if (store.filters.locations.length) {
    sp.set("loc_labels", JSON.stringify(store.filters.locations));
  }
  sp.set("lat", mapState.lat.toFixed(5));
  sp.set("lng", mapState.lng.toFixed(5));
  sp.set("zoom", mapState.zoom.toFixed(2));
  if (mapState.level !== "france" && mapState.code) {
    sp.set("level", mapState.level);
    sp.set("code", mapState.code);
  }
  if (mapState.colorMode !== "dataset") {
    sp.set("color_by", mapState.colorMode);
  }
  if (mapState.inspectActive && mapState.activeParcelId) {
    sp.set("parcel", mapState.activeParcelId);
  }

  const nextUrl = `${window.location.pathname}?${sp.toString()}`;
  window.history.replaceState(null, "", nextUrl);
  syncExplorerNavLink();
}

function countActiveFilters() {
  const f = store.filters;
  let count = 0;
  if (f.q) count += 1;
  if (f.locations.length) count += f.locations.length;
  if (f.years.length) count += 1;
  if (f.months.length) count += 1;
  if (f.dateFrom || f.dateTo) count += 1;
  if (f.etats.length) count += f.etats.length;
  if (f.typeDau.length) count += f.typeDau.length;
  if (f.natureProjet.length) count += 1;
  if (f.destinationPrincipale.length) count += 1;
  if (f.zoneOp.length) count += 1;
  if (f.recArchi !== null) count += 1;
  if (f.agrivoltaique !== null) count += 1;
  if (f.minLogements !== "" || f.maxLogements !== "") count += 1;
  if (f.minSurface !== "" || f.maxSurface !== "") count += 1;
  if (f.minTerrain !== "" || f.maxTerrain !== "") count += 1;
  if (mapState.companiesOnly) count += 1;
  count += Object.keys(f.adv || {}).length;
  return count;
}

function renderYearPills() {
  const wrap = document.getElementById("map-f-years");
  if (!wrap) return;
  const years = [...new Set([...QUICK_YEARS, ...store.filters.years])].sort((a, b) => b - a);
  wrap.innerHTML = years
    .map((yr) => {
      const active = store.filters.years.includes(yr);
      return `<button type="button" class="map-year-pill ${
        active ? "active" : ""
      }" data-map-year="${yr}">${yr}</button>`;
    })
    .join("");

  wrap.querySelectorAll("[data-map-year]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const yr = Number(btn.dataset.mapYear);
      if (!Number.isInteger(yr)) return;
      if (store.filters.years.includes(yr)) {
        store.filters.years = store.filters.years.filter((y) => y !== yr);
      } else {
        store.filters.years = [...store.filters.years, yr].sort((a, b) => a - b);
        store.filters.dateFrom = "";
        store.filters.dateTo = "";
      }
      onFiltersChanged();
    });
  });
}

function renderLegendItems(colorMode) {
  const container = document.getElementById("map-legend-items");
  if (!container) return;

  let items = [];
  if (colorMode === "nature") {
    items = [
      { color: NATURE_COLORS[1], label: "Nouvelle constr." },
      { color: NATURE_COLORS[2], label: "Transformation" },
      { color: NATURE_COLORS.fallback, label: "Extension / Autre" },
    ];
  } else if (colorMode === "etat") {
    items = [
      { color: ETAT_COLORS[2], label: "Autorisé" },
      { color: ETAT_COLORS[5], label: "Commencé (DOC)" },
      { color: ETAT_COLORS[6], label: "Terminé (DAACT)" },
      { color: ETAT_COLORS[4], label: "Annulé" },
    ];
  } else {
    items = [
      { color: DATASET_COLORS.logements, label: "Logements" },
      { color: DATASET_COLORS.locaux, label: "Locaux" },
      { color: DATASET_COLORS.amenager, label: "Aménagement" },
      { color: DATASET_COLORS.demolir, label: "Démolition" },
    ];
  }

  container.innerHTML = items
    .map(
      (it) =>
        `<div class="map-legend-item"><span class="map-legend-dot" style="background:${escapeHtml(
          it.color
        )}"></span><span>${escapeHtml(it.label)}</span></div>`
    )
    .join("");
}

function syncLegendControls() {
  document.querySelectorAll("[data-color-mode]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.colorMode === mapState.colorMode);
  });
  renderLegendItems(mapState.colorMode);

  const choroChk = document.getElementById("chk-map-choro");
  if (choroChk) choroChk.checked = mapState.showChoropleth;
  document.getElementById("map-choro-ramp")?.classList.toggle("hidden", !mapState.showChoropleth);

  const cadastreChk = document.getElementById("chk-map-cadastre");
  if (cadastreChk) cadastreChk.checked = mapState.showCadastre;
}

function updateBasemapButtonUi() {
  const btn = document.getElementById("btn-basemap-toggle");
  if (!btn) return;
  const thumb = btn.querySelector(".basemap-thumb");
  const lbl = btn.querySelector(".basemap-label");

  if (mapState.isOrtho) {
    if (lbl) lbl.textContent = "Plan";
    if (thumb) {
      thumb.innerHTML = `
        <svg viewBox="0 0 50 50" width="50" height="50">
          <rect width="50" height="50" fill="#f1f5f9" />
          <path d="M0 15 L50 32 M18 0 L12 50 M34 0 L42 50" stroke="#cbd5e1" stroke-width="3.5" />
          <path d="M0 30 L50 18" stroke="#fde68a" stroke-width="3" />
          <rect x="20" y="12" width="11" height="8" rx="1.5" fill="#e2e8f0" stroke="#94a3b8" stroke-width="0.8" />
        </svg>
      `;
    }
  } else {
    if (lbl) lbl.textContent = "Satellite";
    if (thumb) {
      thumb.innerHTML = `
        <svg viewBox="0 0 50 50" width="50" height="50">
          <rect width="50" height="50" fill="#1e3a2f" />
          <path d="M0 14 Q 18 8, 50 20 L 50 50 L 0 50 Z" fill="#2c4f3e" />
          <path d="M0 32 L 50 18 L 50 24 L 0 38 Z" fill="#8b9d8f" opacity="0.7" />
          <rect x="11" y="13" width="9" height="7" rx="1" fill="#d1d5db" opacity="0.85" />
          <rect x="29" y="27" width="11" height="8" rx="1" fill="#e5e7eb" opacity="0.8" />
        </svg>
      `;
    }
  }
}

function syncFilterUiFromState() {
  const f = store.filters;
  const isAll = f.datasets.length === ALL_DATASETS.length;
  document.querySelectorAll("#map-dataset-tabs .ds-tab").forEach((btn) => {
    const key = btn.dataset.dataset;
    btn.classList.toggle("active", key === "all" ? isAll : !isAll && f.datasets.includes(key));
  });

  const qInput = document.getElementById("map-f-q");
  if (qInput && qInput.value.trim() !== f.q) qInput.value = f.q;
  const qModeEl = document.getElementById("map-f-qmode");
  if (qModeEl) qModeEl.value = f.qMode || "auto";

  renderYearPills();

  const dfEl = document.getElementById("map-f-date-from");
  if (dfEl) dfEl.value = f.dateFrom || "";
  const dtEl = document.getElementById("map-f-date-to");
  if (dtEl) dtEl.value = f.dateTo || "";

  document.querySelectorAll("[data-map-etat]").forEach((cb) => {
    cb.checked = f.etats.includes(Number(cb.dataset.mapEtat));
  });

  const natEl = document.getElementById("map-f-nature");
  if (natEl) {
    natEl.value = f.natureProjet.length === 1 ? String(f.natureProjet[0]) : "";
  }

  const compEl = document.getElementById("map-f-companies");
  if (compEl) compEl.checked = mapState.companiesOnly;

  const minLgtEl = document.getElementById("map-f-min-lgt");
  if (minLgtEl && minLgtEl.value.trim() !== String(f.minLogements || "")) {
    minLgtEl.value = f.minLogements || "";
  }
  const minSurfEl = document.getElementById("map-f-min-surf");
  if (minSurfEl && minSurfEl.value.trim() !== String(f.minSurface || "")) {
    minSurfEl.value = f.minSurface || "";
  }

  const activeCount = countActiveFilters();
  const badge = document.getElementById("map-active-filter-count");
  if (badge) {
    badge.textContent = String(activeCount);
    badge.classList.toggle("hidden", activeCount === 0);
  }
}

function updateStatusBadges(status) {
  mapState.status = status;
  const badge = document.getElementById("map-scope-badge");
  if (badge) {
    const scopeLbl = status?.scopes?.[0]?.scope_label;
    badge.textContent =
      status?.total > 0
        ? `${formatIntFr(status.total)} dossiers${scopeLbl ? ` · ${scopeLbl}` : ""}`
        : "Index spatial vide";
  }

  const byDs = status?.by_dataset || {};
  const totalAll = Object.values(byDs).reduce((acc, v) => acc + Number(v || 0), 0);
  const allBadge = document.querySelector('[data-mds-count="all"]');
  if (allBadge) allBadge.textContent = formatIntFr(totalAll);

  for (const ds of ALL_DATASETS) {
    const el = document.querySelector(`[data-mds-count="${ds}"]`);
    if (el) el.textContent = formatIntFr(byDs[ds] || 0);
  }
}

async function refreshMapStatus() {
  if (statusAbort) statusAbort.abort();
  statusAbort = new AbortController();
  try {
    const st = await fetchMapStatus(statusAbort.signal);
    updateStatusBadges(st);
    if (!mapState.inspectActive && mapState.stats) {
      renderCurrentTerritorySidebar();
    }
    return st;
  } catch (err) {
    if (err.name === "AbortError") return null;
    return null;
  }
}

function renderCurrentTerritorySidebar() {
  renderTerritorySidebar({
    level: mapState.level,
    code: mapState.code,
    label: mapState.label,
    stats: mapState.stats,
    status: mapState.status,
    filterCount: countActiveFilters(),
    onBreadcrumbClick: ({ level, code, label }) => {
      mapState.inspectActive = false;
      mapState.inspectContext = null;
      mapState.activeParcelId = null;
      engine?.highlightParcel("");
      engine?.highlightPoint(null, null);

      mapState.level = level;
      mapState.code = code;
      mapState.label = resolveScopeLabel(level, code, label);

      if (level === "france") {
        engine?.flyTo({
          lon: DEFAULT_VIEW.lng,
          lat: DEFAULT_VIEW.lat,
          zoom: DEFAULT_VIEW.zoom,
        });
      }
      syncMapUrl();
      loadStats();
      loadChoropleth(true);
    },
    onHydrateClick: handleHydrateFromDido,
    onRefreshGovernance: () => refreshInspectGovernancePreviews(false),
  });
  updateHydrateButtonLabel();
}

async function loadStats() {
  if (statsAbort) statsAbort.abort();
  statsAbort = new AbortController();

  const sp = new URLSearchParams(buildFilterQueryString());
  sp.set("level", mapState.level || "france");
  if (mapState.level !== "france" && mapState.code) {
    sp.set("code", mapState.code);
  } else if (mapState.bbox && mapState.zoom > 6.2) {
    sp.set("bbox", mapState.bbox.map((v) => v.toFixed(5)).join(","));
  }

  try {
    const stats = await fetchMapStats(sp.toString(), statsAbort.signal);
    mapState.stats = stats;
    if (!mapState.inspectActive) {
      renderCurrentTerritorySidebar();
    }
  } catch (err) {
    if (err.name === "AbortError") return;
    showToast(`Erreur statistiques carte : ${err.message}`);
  }
}

function updateChoroplethLegend(bounds) {
  const ramp = document.getElementById("map-choro-ramp");
  if (!ramp) return;
  const minEl = ramp.querySelector(".leg-min");
  const pivotEl = ramp.querySelector(".leg-pivot");
  const maxEl = ramp.querySelector(".leg-max");
  if (minEl) minEl.textContent = formatIntFr(bounds?.min ?? 0);
  if (pivotEl) pivotEl.textContent = formatIntFr(bounds?.pivot ?? 0);
  if (maxEl) maxEl.textContent = formatIntFr(bounds?.max ?? 0);
}

async function loadChoropleth(force = false) {
  if (!mapState.showChoropleth) return;
  const targetLevel = mapState.zoom >= 8 ? "commune" : "departement";
  const parentCode =
    targetLevel === "commune" && mapState.level === "departement" && mapState.code
      ? mapState.code
      : null;
  const filterQs = buildFilterQueryString();

  if (
    !force &&
    mapState.lastChoroLevel === targetLevel &&
    mapState.lastChoroParent === parentCode &&
    mapState.lastChoroQuery === filterQs
  ) {
    return;
  }

  if (choroAbort) choroAbort.abort();
  choroAbort = new AbortController();

  const sp = new URLSearchParams(filterQs);
  sp.set("level", targetLevel);
  if (parentCode) sp.set("parent_code", parentCode);

  try {
    const payload = await fetchMapChoropleth(sp.toString(), choroAbort.signal);
    mapState.lastChoroLevel = targetLevel;
    mapState.lastChoroParent = parentCode;
    mapState.lastChoroQuery = filterQs;

    engine?.applyChoroplethStates(payload.level, payload.items, payload.bounds);
    updateChoroplethLegend(payload.bounds);
  } catch (err) {
    if (err.name === "AbortError") return;
  }
}

function clearInspectState({ refreshTerritory = true } = {}) {
  if (mapParcelOwnersAbort) {
    mapParcelOwnersAbort.abort();
    mapParcelOwnersAbort = null;
  }
  mapState.inspectActive = false;
  mapState.inspectContext = null;
  mapState.inspectResult = null;
  mapState.activeParcelId = null;
  engine?.highlightParcel("");
  engine?.highlightPoint(null, null);
  syncMapUrl();
  if (refreshTerritory) {
    loadStats();
  }
}

function handleOpenInspectDetail(item, idx, items) {
  store.searchResult = { items };
  openProjectDetailByIndex(idx);
}

function handleZoomCluster(metaContext) {
  const cam = engine?.getCamera();
  const lon = Number.isFinite(Number(metaContext?.lon)) ? Number(metaContext.lon) : cam?.lng;
  const lat = Number.isFinite(Number(metaContext?.lat)) ? Number(metaContext.lat) : cam?.lat;
  const baseZoom = Number.isFinite(Number(cam?.zoom)) ? cam.zoom : mapState.zoom;
  const nextZoom = Math.min(16.5, Math.max(13.5, Math.round((baseZoom + 2.8) * 10) / 10));
  engine?.flyTo({ lon, lat, zoom: nextZoom });
}

async function loadInspect(ctx) {
  if (!ctx) return;
  if (inspectAbort) inspectAbort.abort();
  inspectAbort = new AbortController();

  mapState.inspectActive = true;
  mapState.inspectContext = ctx;
  mapState.activeParcelId = ctx.parcelId ? String(ctx.parcelId).trim().toUpperCase() : null;

  engine?.highlightParcel(mapState.activeParcelId || "");
  engine?.highlightPoint(ctx.lon, ctx.lat);
  syncMapUrl();

  const sp = new URLSearchParams(buildFilterQueryString());
  const isMacroCluster =
    Number(ctx.cnt) > 1 && Number(ctx.zoom ?? mapState.zoom) < 13 && !ctx.parcelId;

  if (isMacroCluster && Number.isFinite(Number(ctx.lon)) && Number.isFinite(Number(ctx.lat))) {
    const zEff = Number(ctx.zoom ?? mapState.zoom);
    const radiusM = Math.max(60, Math.min(5000, Math.round(24000 / Math.pow(2, zEff - 5))));
    sp.set("lon", String(ctx.lon));
    sp.set("lat", String(ctx.lat));
    sp.set("radius_m", String(radiusM));
  } else {
    if (mapState.activeParcelId) sp.set("parcel_id", mapState.activeParcelId);
    if (ctx.dataset) sp.set("dataset", ctx.dataset);
    if (ctx.permitId) sp.set("permit_id", ctx.permitId);
    if (Number.isFinite(Number(ctx.lon))) sp.set("lon", String(ctx.lon));
    if (Number.isFinite(Number(ctx.lat))) sp.set("lat", String(ctx.lat));
  }

  try {
    const res = await fetchMapInspect(sp.toString(), inspectAbort.signal);
    mapState.inspectResult = res;
    if (!mapState.activeParcelId && res?.parcel_id) {
      mapState.activeParcelId = res.parcel_id;
      engine?.highlightParcel(res.parcel_id);
      syncMapUrl();
    }

    renderInspectSidebar({
      inspectResult: res,
      activeParcelId: mapState.activeParcelId,
      metaContext: ctx,
      onBackToTerritory: () => clearInspectState({ refreshTerritory: true }),
      onZoomCluster: handleZoomCluster,
      onOpenDetail: handleOpenInspectDetail,
    });

    loadMapParcelOwners(mapState.activeParcelId, res?.items || []);

    if (res?.comm_cadastre_upgraded) {
      showToast("Cadastre Etalab chargé : parcelles recalées automatiquement !");
      engine?.updateTiles(buildFilterQueryString());
      refreshMapStatus();
    }
  } catch (err) {
    if (err.name === "AbortError") return;
    showToast(`Erreur inspection carte : ${err.message}`);
  }
}

async function loadMapParcelOwners(parcelId, items) {
  if (mapParcelOwnersAbort) {
    mapParcelOwnersAbort.abort();
    mapParcelOwnersAbort = null;
  }
  const cleanPid = String(parcelId || items?.[0]?.parcel_id || "").trim().toUpperCase();
  if (!cleanPid || !/^\d[\dAB]\d{3}[A-Z0-9]{5}\d{4}$/.test(cleanPid)) {
    updateMapParcelOwnersSlot({ status: "idle" });
    return;
  }
  const firstItem = items?.[0] || null;
  const baseComm = firstItem?.comm_code || cleanPid.slice(0, 5);
  const exactComm = resolveExactPlmCommCode(baseComm, firstItem?.permit_id);
  const queryParcelId =
    /^(75056|69123|13055)/.test(cleanPid) &&
    /^\d{5}$/.test(exactComm) &&
    exactComm !== cleanPid.slice(0, 5)
      ? `${exactComm}${cleanPid.slice(5)}`
      : cleanPid;
  const applicantSiren = items?.[0]?.applicant_siren || null;
  updateMapParcelOwnersSlot({ status: "loading" });
  const ac = new AbortController();
  mapParcelOwnersAbort = ac;

  try {
    const data = await fetchParcelOwners({ parcelId: queryParcelId, applicantSiren }, ac.signal);
    if (ac.signal.aborted) return;
    updateMapParcelOwnersSlot({ status: "ready", data });
  } catch (err) {
    if (err.name === "AbortError") return;
    updateMapParcelOwnersSlot({ status: "error", message: err.message });
  }
}

async function handleCommuneNeedsUpgrade(commCode) {
  const clean = String(commCode || "").trim().toUpperCase();
  if (!clean || upgradedCommunes.has(clean) || upgradingCommunes.has(clean)) return;

  upgradingCommunes.add(clean);
  try {
    const res = await triggerMapCommuneUpgrade(clean);
    upgradedCommunes.add(clean);
    if (res?.permits_upgraded > 0) {
      showToast(
        `${formatIntFr(res.permits_upgraded)} permis de ${clean} recalés sur leur parcelle !`
      );
      engine?.updateTiles(buildFilterQueryString());
      refreshMapStatus();
      if (mapState.inspectActive && mapState.inspectContext) {
        loadInspect(mapState.inspectContext);
      } else {
        loadStats();
      }
    }
  } catch {
    // Non bloquant si le cadastre commune est indisponible
  } finally {
    upgradingCommunes.delete(clean);
  }
}

function shouldUseViewportBboxForHydrate(cam) {
  if (store.filters.locations.length > 0 || (store.filters.postalCode || "").trim()) {
    return false;
  }
  const bbox = cam?.bbox;
  const zoom = Number(cam?.zoom ?? mapState.zoom);
  return (
    Array.isArray(bbox) &&
    bbox.length === 4 &&
    bbox.every((v) => Number.isFinite(Number(v))) &&
    Number.isFinite(zoom) &&
    zoom >= 8.5
  );
}

function updateHydrateButtonLabel() {
  if (hydrating) return;
  const cam = engine?.getCamera?.() || { bbox: mapState.bbox, zoom: mapState.zoom };
  const byViewport = shouldUseViewportBboxForHydrate(cam);
  const mainBtn = document.getElementById("btn-map-hydrate");
  if (mainBtn) {
    mainBtn.textContent = byViewport
      ? "Charger cette zone (SDES · ce filtre)"
      : "Charger l'historique SDES (ce filtre)";
  }
  const bannerBtn = document.getElementById("btn-hydrate-banner");
  if (bannerBtn) {
    bannerBtn.textContent = byViewport
      ? "Charger cette zone depuis SDES (DiDo)"
      : "Charger l'historique SDES (DiDo)";
  }
}

async function handleHydrateFromDido() {
  if (hydrating) return;
  hydrating = true;
  const cam = engine?.getCamera?.() || { bbox: mapState.bbox, zoom: mapState.zoom };
  const bboxParam = shouldUseViewportBboxForHydrate(cam) ? cam.bbox : null;
  const setLoading = (loading) => {
    const btns = [
      document.getElementById("btn-map-hydrate"),
      document.getElementById("btn-hydrate-banner"),
    ];
    for (const btn of btns) {
      if (!btn) continue;
      btn.disabled = loading;
      if (loading) {
        btn.textContent = bboxParam
          ? "Chargement DiDo de la zone visible…"
          : "Chargement DiDo & géocodage…";
      }
    }
  };

  setLoading(true);
  try {
    const res = await triggerMapHydrate(buildFilterQueryString(), 2500, bboxParam);
    const scopeHint =
      res.scope_mode === "viewport_communes" && res.scope_communes_count > 0
        ? ` · ${formatIntFr(res.scope_communes_count)} communes visibles${
            Array.isArray(res.scope_communes_sample) && res.scope_communes_sample.length
              ? ` (${res.scope_communes_sample.slice(0, 3).join(", ")}…)`
              : ""
          }`
        : res.scope_mode === "viewport_deps" && Array.isArray(res.scope_communes_sample) && res.scope_communes_sample.length
        ? ` · ${res.scope_communes_sample.join(", ")}`
        : "";
    const msg =
      res.indexed > 0
        ? `${formatIntFr(res.indexed)} dossier(s) indexé(s) sur la carte (sur ${formatIntFr(
            res.fetched
          )} récupéré(s))${scopeHint} !`
        : `Aucun dossier trouvé pour ce filtre sur l'API DiDo${scopeHint}.`;
    showToast(msg);
    if (Array.isArray(res.warnings) && res.warnings.length > 0) {
      showToast(res.warnings[0]);
    }

    engine?.updateTiles(buildFilterQueryString());
    await refreshMapStatus();
    await loadChoropleth(true);
    if (mapState.inspectActive && mapState.inspectContext) {
      await loadInspect(mapState.inspectContext);
    } else {
      await loadStats();
    }
  } catch (err) {
    showToast(`Erreur chargement DiDo : ${err.message}`);
  } finally {
    hydrating = false;
    setLoading(false);
    updateHydrateButtonLabel();
  }
}

function onFiltersChanged() {
  syncFilterUiFromState();
  updateHydrateButtonLabel();
  syncMapUrl();
  engine?.updateTiles(buildFilterQueryString());
  loadChoropleth(true);

  if (mapState.inspectActive && mapState.inspectContext) {
    loadInspect(mapState.inspectContext);
  } else {
    loadStats();
  }
}

function onFiltersChangedDebounced(delayMs = 300) {
  clearTimeout(filterDebounceTimer);
  filterDebounceTimer = setTimeout(() => onFiltersChanged(), delayMs);
}

function resetMapFilters() {
  store.filters = createDefaultFilters();
  store.filters.datasets = [...ALL_DATASETS];
  mapState.companiesOnly = false;
  onFiltersChanged();
}

function hideGeoSuggestions() {
  const box = document.getElementById("map-search-suggestions");
  if (!box) return;
  box.classList.add("hidden");
  box.innerHTML = "";
}

function applyGeoSuggestion(s) {
  if (!s) return;
  hideGeoSuggestions();

  const input = document.getElementById("map-search-input");
  if (input && s.label) {
    input.value = s.label;
    document.getElementById("map-search-clear")?.classList.remove("hidden");
  }

  engine?.flyTo({ lon: s.lon, lat: s.lat, zoom: s.zoom || 13 });

  if (s.kind === "parcelle") {
    mapState.level = "commune";
    mapState.code = s.comm_code || (s.parcel_id ? s.parcel_id.slice(0, 5) : null);
    mapState.label = s.subtitle || `Commune ${mapState.code || ""}`;
    loadInspect({
      parcelId: s.parcel_id || s.code,
      lon: s.lon,
      lat: s.lat,
      zoom: s.zoom || 16.5,
      cnt: 1,
    });
    return;
  }

  clearInspectState({ refreshTerritory: false });
  if (s.kind === "region") {
    mapState.level = "region";
    mapState.code = s.code;
    mapState.label = s.label;
  } else if (s.kind === "departement") {
    mapState.level = "departement";
    mapState.code = s.dep_code || s.code;
    mapState.label = s.label;
  } else if (s.kind === "commune") {
    mapState.level = "commune";
    mapState.code = s.comm_code || s.code;
    mapState.label = s.label;
  } else if (s.kind === "address") {
    mapState.level = s.comm_code ? "commune" : "france";
    mapState.code = s.comm_code || null;
    mapState.label = s.comm_code ? s.label : "France entière";
    engine?.highlightPoint(s.lon, s.lat);
  }

  syncMapUrl();
  loadStats();
  loadChoropleth(true);
}

async function runGeoSuggest(query, autoPickFirst = false) {
  const q = String(query || "").trim();
  if (q.length < 2) {
    hideGeoSuggestions();
    return;
  }
  if (geoSearchAbort) geoSearchAbort.abort();
  geoSearchAbort = new AbortController();

  try {
    const data = await fetchMapGeoSuggest(q, geoSearchAbort.signal);
    const list = Array.isArray(data?.suggestions) ? data.suggestions : [];
    if (autoPickFirst && list.length > 0) {
      applyGeoSuggestion(list[0]);
      return;
    }

    const box = document.getElementById("map-search-suggestions");
    if (!box) return;
    if (!list.length) {
      box.innerHTML = `<div class="map-geo-item"><span class="map-geo-sub">Aucun territoire, adresse ou parcelle trouvé</span></div>`;
      box.classList.remove("hidden");
      return;
    }

    box.innerHTML = list
      .map(
        (item, idx) => `
      <button type="button" class="map-geo-item" data-geo-idx="${idx}" role="option">
        <span class="map-geo-label">${escapeHtml(item.label)}</span>
        <span class="map-geo-sub">${escapeHtml(item.subtitle || item.kind)}</span>
      </button>
    `
      )
      .join("");
    box.classList.remove("hidden");

    box.querySelectorAll("[data-geo-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        applyGeoSuggestion(list[Number(btn.dataset.geoIdx)]);
      });
    });
  } catch (err) {
    if (err.name === "AbortError") return;
  }
}

async function tryFocusInitialLocationFromUrl() {
  const sp = new URLSearchParams(window.location.search);
  if (sp.has("lat") || sp.has("lng") || sp.has("level") || !store.filters.locations.length) {
    return;
  }
  const loc = store.filters.locations[0];
  if (!loc?.code) return;

  try {
    const data = await fetchMapGeoSuggest(loc.code);
    const hit = (data?.suggestions || []).find(
      (s) =>
        (loc.kind === "departement" && s.kind === "departement" && (s.dep_code === loc.code || s.code === loc.code)) ||
        (loc.kind === "region" && s.kind === "region" && s.code === loc.code) ||
        (loc.kind === "commune" && s.kind === "commune" && (s.comm_code === loc.code || s.code === loc.code))
    );
    if (hit) {
      mapState.level = hit.kind;
      mapState.code = hit.comm_code || hit.dep_code || hit.code;
      mapState.label = hit.label || loc.label;
      engine?.flyTo({ lon: hit.lon, lat: hit.lat, zoom: hit.zoom });
      syncMapUrl();
    }
  } catch {
    // Non bloquant
  }
}

function syncTopbarHeight() {
  const topbar = document.getElementById("topbar");
  if (!topbar) return;
  document.documentElement.style.setProperty("--topbar-h", `${topbar.offsetHeight}px`);
  engine?.resize();
}

function bindEvents() {
  // Onglets rapides des 4 fichiers Sitadel
  document.querySelectorAll("#map-dataset-tabs .ds-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const ds = btn.dataset.dataset;
      store.filters.datasets = ds === "all" ? [...ALL_DATASETS] : [ds];
      onFiltersChanged();
    });
  });

  // Recherche géographique haut-droit
  const searchInput = document.getElementById("map-search-input");
  const searchClear = document.getElementById("map-search-clear");
  searchInput?.addEventListener("input", () => {
    const val = searchInput.value.trim();
    searchClear?.classList.toggle("hidden", !val);
    clearTimeout(geoSearchDebounceTimer);
    if (val.length < 2) {
      hideGeoSuggestions();
      return;
    }
    geoSearchDebounceTimer = setTimeout(() => runGeoSuggest(val, false), 240);
  });
  searchInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      runGeoSuggest(searchInput.value.trim(), true);
    } else if (e.key === "Escape") {
      hideGeoSuggestions();
    }
  });
  document.getElementById("map-search-btn")?.addEventListener("click", () => {
    runGeoSuggest(searchInput?.value.trim() || "", true);
  });
  searchClear?.addEventListener("click", () => {
    if (searchInput) searchInput.value = "";
    searchClear.classList.add("hidden");
    hideGeoSuggestions();
  });
  document.addEventListener("click", (e) => {
    if (!e.target?.closest?.("#map-search-wrap")) {
      hideGeoSuggestions();
    }
  });

  // Panneau repliable Filtres actifs
  const filtersToggle = document.getElementById("map-filters-toggle");
  const filtersBody = document.getElementById("map-filters-body");
  filtersToggle?.addEventListener("click", () => {
    const willOpen = filtersBody?.classList.contains("hidden");
    filtersBody?.classList.toggle("hidden", !willOpen);
    filtersToggle.setAttribute("aria-expanded", willOpen ? "true" : "false");
  });

  // Inputs du panneau filtres
  document.getElementById("map-f-q")?.addEventListener("input", (e) => {
    store.filters.q = e.target.value.trim();
    onFiltersChangedDebounced(280);
  });
  document.getElementById("map-f-qmode")?.addEventListener("change", (e) => {
    store.filters.qMode = e.target.value;
    if (store.filters.q) onFiltersChanged();
  });

  const bindDate = (id, key) => {
    document.getElementById(id)?.addEventListener("change", (e) => {
      store.filters[key] = e.target.value;
      if (e.target.value) {
        store.filters.years = [];
        store.filters.months = [];
      }
      onFiltersChanged();
    });
  };
  bindDate("map-f-date-from", "dateFrom");
  bindDate("map-f-date-to", "dateTo");

  document.querySelectorAll("[data-map-etat]").forEach((cb) => {
    cb.addEventListener("change", () => {
      const code = Number(cb.dataset.mapEtat);
      store.filters.etats = cb.checked
        ? [...new Set([...store.filters.etats, code])]
        : store.filters.etats.filter((x) => x !== code);
      onFiltersChanged();
    });
  });

  document.getElementById("map-f-nature")?.addEventListener("change", (e) => {
    const val = e.target.value;
    store.filters.natureProjet = val ? [Number(val)] : [];
    onFiltersChanged();
  });

  document.getElementById("map-f-companies")?.addEventListener("change", (e) => {
    mapState.companiesOnly = e.target.checked;
    onFiltersChanged();
  });

  document.getElementById("map-f-min-lgt")?.addEventListener("input", (e) => {
    store.filters.minLogements = e.target.value.trim();
    onFiltersChangedDebounced(320);
  });
  document.getElementById("map-f-min-surf")?.addEventListener("input", (e) => {
    store.filters.minSurface = e.target.value.trim();
    onFiltersChangedDebounced(320);
  });

  document.getElementById("btn-map-hydrate")?.addEventListener("click", handleHydrateFromDido);
  document.getElementById("btn-map-reset")?.addEventListener("click", resetMapFilters);

  // Switcher légende & couches
  document.querySelectorAll("[data-color-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.dataset.colorMode;
      if (!VALID_COLOR_MODES.includes(mode)) return;
      mapState.colorMode = mode;
      syncLegendControls();
      engine?.setColorMode(mode);
      syncMapUrl();
    });
  });

  document.getElementById("chk-map-choro")?.addEventListener("change", (e) => {
    mapState.showChoropleth = e.target.checked;
    syncLegendControls();
    engine?.setChoroplethVisible(mapState.showChoropleth);
    if (mapState.showChoropleth) {
      loadChoropleth(true);
    }
  });

  document.getElementById("chk-map-cadastre")?.addEventListener("change", (e) => {
    mapState.showCadastre = e.target.checked;
    engine?.setCadastreVisible(mapState.showCadastre);
  });

  document.getElementById("btn-basemap-toggle")?.addEventListener("click", () => {
    mapState.isOrtho = !mapState.isOrtho;
    engine?.setBasemap(mapState.isOrtho);
    updateBasemapButtonUi();
  });

  // Modale fiche détaillée (réutilise detailDrawer.js)
  document.getElementById("btn-close-detail")?.addEventListener("click", closeDetailModal);
  document.getElementById("detail-backdrop")?.addEventListener("click", closeDetailModal);
  document.getElementById("btn-copy-agent-md")?.addEventListener("click", copyCurrentAgentMarkdown);
  document.getElementById("btn-prev-project")?.addEventListener("click", () => {
    if (store.activeDetailIndex > 0) openProjectDetailByIndex(store.activeDetailIndex - 1);
  });
  document.getElementById("btn-next-project")?.addEventListener("click", () => {
    const len = store.searchResult?.items?.length || 0;
    if (store.activeDetailIndex >= 0 && store.activeDetailIndex < len - 1) {
      openProjectDetailByIndex(store.activeDetailIndex + 1);
    }
  });

  window.addEventListener("sitadel:filter-siren", (e) => {
    const siren = e?.detail?.siren;
    if (!siren) return;
    closeDetailModal();
    store.filters.q = String(siren);
    store.filters.qMode = "siren";
    onFiltersChanged();
  });

  document.addEventListener("keydown", (e) => {
    const modalOpen = !document.getElementById("detail-modal")?.classList.contains("hidden");
    const isTyping = Boolean(e.target?.closest("input, textarea, select, [contenteditable]"));
    if (e.key === "Escape" && modalOpen) {
      closeDetailModal();
    } else if (!isTyping && modalOpen && e.key === "ArrowLeft" && store.activeDetailIndex > 0) {
      openProjectDetailByIndex(store.activeDetailIndex - 1);
    } else if (!isTyping && modalOpen && e.key === "ArrowRight") {
      const len = store.searchResult?.items?.length || 0;
      if (store.activeDetailIndex >= 0 && store.activeDetailIndex < len - 1) {
        openProjectDetailByIndex(store.activeDetailIndex + 1);
      }
    }
  });

  window.addEventListener("resize", syncTopbarHeight);
  const topbar = document.getElementById("topbar");
  if (topbar && typeof ResizeObserver === "function") {
    new ResizeObserver(syncTopbarHeight).observe(topbar);
  }
}

async function init() {
  hydrateMapStateFromUrl();
  syncTopbarHeight();
  syncFilterUiFromState();
  syncLegendControls();
  updateBasemapButtonUi();
  bindEvents();
  syncMapUrl();

  // Charge métadonnées et statut indexation en parallèle sans bloquer la carte
  const metaPromise = fetchMetadata()
    .then((meta) => {
      store.metadata = meta;
      if (mapState.level !== "france" && mapState.code) {
        mapState.label = resolveScopeLabel(mapState.level, mapState.code);
      }
    })
    .catch(() => null);

  const statusPromise = refreshMapStatus();

  try {
    engine = createMapEngine({
      containerId: "sitadel-map",
      tooltipId: "map-hover-tooltip",
      initialView: { lat: mapState.lat, lng: mapState.lng, zoom: mapState.zoom },
      initialTileQuery: buildFilterQueryString(),
      colorMode: mapState.colorMode,
      showChoropleth: mapState.showChoropleth,
      showCadastre: mapState.showCadastre,
      onInspectPoint: (payload) => {
        loadInspect(payload);
      },
      onSelectTerritory: ({ level, code, label, lon, lat, zoom }) => {
        mapState.inspectActive = false;
        mapState.inspectContext = null;
        mapState.activeParcelId = null;
        engine?.highlightParcel("");
        engine?.highlightPoint(null, null);

        mapState.level = level;
        mapState.code = code;
        mapState.label = resolveScopeLabel(level, code, label);

        if (level === "departement" && zoom < 8) {
          engine?.flyTo({ lon, lat, zoom: 8.6 });
        } else if (level === "commune" && zoom < 11.5) {
          engine?.flyTo({ lon, lat, zoom: 12.4 });
        }

        syncMapUrl();
        loadStats();
        loadChoropleth(true);
      },
      onCameraChange: (cam) => {
        mapState.lat = cam.lat;
        mapState.lng = cam.lng;
        mapState.zoom = cam.zoom;
        mapState.bbox = cam.bbox;
        updateHydrateButtonLabel();
        syncMapUrl();

        clearTimeout(cameraDebounceTimer);
        cameraDebounceTimer = setTimeout(() => {
          loadChoropleth(false);
          if (!mapState.inspectActive && mapState.level === "france") {
            loadStats();
          }
        }, 280);
      },
      onCommuneNeedsUpgrade: handleCommuneNeedsUpgrade,
    });
  } catch (err) {
    showToast(`Erreur initialisation moteur carte : ${err.message}`);
  }

  await Promise.allSettled([metaPromise, statusPromise]);
  await tryFocusInitialLocationFromUrl();

  const initialTasks = [loadChoropleth(true)];
  if (mapState.activeParcelId) {
    initialTasks.push(loadInspect(mapState.inspectContext));
  } else {
    initialTasks.push(loadStats());
  }
  await Promise.allSettled(initialTasks);
}

if (typeof document !== "undefined") {
  init();
}
