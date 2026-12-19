/**
 * Moteur MapLibre GL JS pour l'onglet Patrimoine (parcelles Majic colorées + sociétés INPI par adresse).
 */

import { escapeHtml, formatIntFr } from "./formatters.js";

const COMM_CODE_RE = /^\d[\dAB]\d{3}$/;
const PARCEL_ID_RE = /^\d[\dAB]\d{3}[A-Z0-9]{5}\d{4}$/;

const PAT_COLORS = {
  demembrement: "#db2777",
  sci_old: "#d97706",
  sci: "#10b981",
  sccv: "#0d9488",
  societe: "#2563eb",
  public: "#64748b",
  gestionnaire: "#a855f7",
};

function buildPatrimoineStyle() {
  const origin =
    typeof window !== "undefined" && window.location?.origin ? window.location.origin : "";
  return {
    version: 8,
    name: "Sitadel Patrimoine",
    glyphs: "https://openmaptiles.geo.data.gouv.fr/fonts/{fontstack}/{range}.pbf",
    sources: {
      "raster-tiles": {
        type: "raster",
        tiles: [
          "https://data.geopf.fr/wmts?layer=ORTHOIMAGERY.ORTHOPHOTOS&style=normal&tilematrixset=PM&Service=WMTS&Request=GetTile&Version=1.0.0&Format=image%2Fjpeg&TileMatrix={z}&TileCol={x}&TileRow={y}",
        ],
        tileSize: 256,
        attribution: "Images aériennes © IGN",
      },
      openmaptiles: {
        type: "vector",
        url: "https://openmaptiles.geo.data.gouv.fr/data/planet-vector.json",
      },
      "decoupage-administratif": {
        type: "vector",
        url: "https://openmaptiles.geo.data.gouv.fr/data/decoupage-administratif.json",
      },
      cadastre: {
        type: "vector",
        url: "https://openmaptiles.geo.data.gouv.fr/data/cadastre.json",
        promoteId: { parcelles: "id" },
      },
      "sitadel-permits": {
        type: "vector",
        tiles: [`${origin}/api/map/tiles/{z}/{x}/{y}.pbf?datasets=all`],
        minzoom: 4,
        maxzoom: 16,
      },
      "pat-companies": {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      },
      "paris-recent": {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      },
    },
    layers: [
      {
        id: "bg",
        type: "background",
        paint: { "background-color": "#f1f5f9" },
      },
      {
        id: "landuse-residential",
        type: "fill",
        source: "openmaptiles",
        "source-layer": "landuse",
        filter: ["==", "class", "residential"],
        paint: { "fill-color": "#e9eef3" },
      },
      {
        id: "landcover-green",
        type: "fill",
        source: "openmaptiles",
        "source-layer": "landcover",
        filter: ["in", "class", "wood", "grass"],
        paint: { "fill-color": "#dcfce7", "fill-opacity": 0.6 },
      },
      {
        id: "water",
        type: "fill",
        source: "openmaptiles",
        "source-layer": "water",
        paint: { "fill-color": "#bae6fd" },
      },
      {
        id: "roads-minor",
        type: "line",
        source: "openmaptiles",
        "source-layer": "transportation",
        minzoom: 11,
        filter: ["in", "class", "minor", "service", "street"],
        paint: { "line-color": "#ffffff", "line-width": ["interpolate", ["linear"], ["zoom"], 12, 1, 17, 6] },
      },
      {
        id: "roads-major",
        type: "line",
        source: "openmaptiles",
        "source-layer": "transportation",
        filter: ["in", "class", "primary", "secondary", "tertiary", "trunk", "motorway"],
        paint: {
          "line-color": "#fde68a",
          "line-width": ["interpolate", ["linear"], ["zoom"], 6, 0.8, 12, 2.2, 17, 8],
        },
      },
      {
        id: "ortho-layer",
        type: "raster",
        source: "raster-tiles",
        layout: { visibility: "none" },
      },
      {
        id: "communes-fill-detect",
        type: "fill",
        source: "decoupage-administratif",
        "source-layer": "communes",
        minzoom: 9,
        paint: { "fill-color": "transparent", "fill-opacity": 0.01 },
      },
      {
        id: "communes-line",
        type: "line",
        source: "decoupage-administratif",
        "source-layer": "communes",
        minzoom: 10,
        paint: { "line-color": "#94a3b8", "line-width": 0.8, "line-dasharray": [2, 2] },
      },
      {
        id: "departements-line",
        type: "line",
        source: "decoupage-administratif",
        "source-layer": "departements",
        paint: { "line-color": "#64748b", "line-width": 1.1 },
      },
      {
        id: "cadastre-parcelles-fill",
        type: "fill",
        source: "cadastre",
        "source-layer": "parcelles",
        minzoom: 13.5,
        paint: {
          "fill-color": [
            "match",
            ["feature-state", "patCat"],
            "demembrement",
            PAT_COLORS.demembrement,
            "sci_old",
            PAT_COLORS.sci_old,
            "sci",
            PAT_COLORS.sci,
            "sccv",
            PAT_COLORS.sccv,
            "societe",
            PAT_COLORS.societe,
            "public",
            PAT_COLORS.public,
            "gestionnaire",
            PAT_COLORS.gestionnaire,
            "#cbd5e1",
          ],
          "fill-opacity": [
            "case",
            ["boolean", ["feature-state", "patMatched"], false],
            [
              "match",
              ["feature-state", "patCat"],
              "gestionnaire",
              0.2,
              "demembrement",
              0.56,
              0.46,
            ],
            ["boolean", ["feature-state", "patSelected"], false],
            0.35,
            0.05,
          ],
        },
      },
      {
        id: "cadastre-batiments-fill",
        type: "fill",
        source: "cadastre",
        "source-layer": "batiments",
        minzoom: 14.5,
        paint: {
          "fill-color": "#334155",
          "fill-opacity": 0.16,
        },
      },
      {
        id: "cadastre-parcelles-line",
        type: "line",
        source: "cadastre",
        "source-layer": "parcelles",
        minzoom: 13.5,
        paint: {
          "line-color": [
            "case",
            ["boolean", ["feature-state", "patSelected"], false],
            "#0f172a",
            ["boolean", ["feature-state", "patMatched"], false],
            [
              "match",
              ["feature-state", "patCat"],
              "demembrement",
              "#9d174d",
              "sci_old",
              "#92400e",
              "sci",
              "#047857",
              "sccv",
              "#0f766e",
              "societe",
              "#1d4ed8",
              "public",
              "#334155",
              "gestionnaire",
              "#9333ea",
              "#64748b",
            ],
            "#94a3b8",
          ],
          "line-width": [
            "case",
            ["boolean", ["feature-state", "patSelected"], false],
            2.8,
            ["boolean", ["feature-state", "patMatched"], false],
            [
              "match",
              ["feature-state", "patCat"],
              "gestionnaire",
              0.9,
              "demembrement",
              1.8,
              1.4,
            ],
            0.55,
          ],
        },
      },
      {
        id: "cadastre-parcelles-label",
        type: "symbol",
        source: "cadastre",
        "source-layer": "parcelles",
        minzoom: 15.5,
        layout: {
          "text-field": ["get", "numero"],
          "text-font": ["Noto Sans Regular"],
          "text-size": 10,
        },
        paint: {
          "text-color": "#1e293b",
          "text-halo-color": "#ffffff",
          "text-halo-width": 1.2,
        },
      },
      {
        id: "pat-road-labels",
        type: "symbol",
        source: "openmaptiles",
        "source-layer": "transportation_name",
        minzoom: 14,
        layout: {
          "symbol-placement": "line",
          "text-field": ["get", "name"],
          "text-font": ["Noto Sans Regular"],
          "text-size": 10.5,
        },
        paint: {
          "text-color": "#334155",
          "text-halo-color": "#ffffff",
          "text-halo-width": 1.3,
        },
      },
      {
        id: "pat-place-labels",
        type: "symbol",
        source: "openmaptiles",
        "source-layer": "place",
        filter: ["in", "class", "city", "town", "village", "suburb"],
        layout: {
          "text-field": ["get", "name"],
          "text-font": ["Noto Sans Bold"],
          "text-size": ["interpolate", ["linear"], ["zoom"], 5, 10, 12, 13, 15, 15],
        },
        paint: {
          "text-color": "#0f172a",
          "text-halo-color": "#ffffff",
          "text-halo-width": 1.5,
        },
      },
      {
        id: "pat-sitadel-permits",
        type: "circle",
        source: "sitadel-permits",
        "source-layer": "permits",
        layout: { visibility: "none" },
        paint: {
          "circle-radius": ["interpolate", ["linear"], ["zoom"], 5, 4, 15, 6.5],
          "circle-color": [
            "match",
            ["get", "dataset"],
            "logements",
            "#2563eb",
            "locaux",
            "#0f766e",
            "amenager",
            "#b45309",
            "demolir",
            "#be123c",
            "#e11d48",
          ],
          "circle-stroke-width": 1.5,
          "circle-stroke-color": "#ffffff",
        },
      },
      {
        id: "pat-companies-circle",
        type: "circle",
        source: "pat-companies",
        paint: {
          "circle-radius": [
            "interpolate",
            ["linear"],
            ["get", "count"],
            1,
            7,
            5,
            10,
            15,
            14,
          ],
          "circle-color": [
            "case",
            [">", ["get", "sci_count"], 0],
            "#7c3aed",
            "#9333ea",
          ],
          "circle-stroke-width": 1.8,
          "circle-stroke-color": "#ffffff",
          "circle-opacity": 0.92,
        },
      },
      {
        id: "pat-companies-label",
        type: "symbol",
        source: "pat-companies",
        layout: {
          "text-field": ["to-string", ["get", "count"]],
          "text-font": ["Noto Sans Bold"],
          "text-size": 10,
          "text-allow-overlap": true,
        },
        paint: {
          "text-color": "#ffffff",
        },
      },
      {
        id: "paris-recent-circle",
        type: "circle",
        source: "paris-recent",
        paint: {
          "circle-radius": [
            "case",
            ["boolean", ["get", "is_pc"], false],
            9,
            6.5,
          ],
          "circle-color": [
            "case",
            ["boolean", ["get", "is_pc"], false],
            "#dc2626",
            "#f97316",
          ],
          "circle-stroke-width": 2,
          "circle-stroke-color": "#ffffff",
          "circle-opacity": 0.94,
        },
      },
      {
        id: "paris-recent-label",
        type: "symbol",
        source: "paris-recent",
        layout: {
          "text-field": ["get", "short_type"],
          "text-font": ["Noto Sans Bold"],
          "text-size": 8.5,
          "text-allow-overlap": true,
        },
        paint: {
          "text-color": "#ffffff",
        },
      },
    ],
  };
}

export function createPatrimoineMap({
  containerId,
  tooltipId,
  initialView,
  onCameraChange,
  onClickParcel,
  onClickCompanyCluster,
  onClickParisPermit,
}) {
  const maplibregl = globalThis.maplibregl;
  if (!maplibregl) {
    throw new Error("MapLibre GL JS (window.maplibregl) n'est pas chargé.");
  }

  let destroyed = false;
  let styleReady = false;
  let userToggledAttribution = false;
  let majicVisible = true;
  let activeSelectedIds = [];
  const appliedStateIds = new Set();
  const parcelMetaById = new Map();

  const map = new maplibregl.Map({
    container: containerId,
    style: buildPatrimoineStyle(),
    center: [Number(initialView?.lng) || 2.35, Number(initialView?.lat) || 46.6],
    zoom: Number(initialView?.zoom) || 5.5,
    minZoom: 4,
    maxZoom: 18.5,
    attributionControl: false,
  });

  function collapseAttributionOnce() {
    if (destroyed || userToggledAttribution) return;
    const el = map.getContainer?.()?.querySelector(".maplibregl-ctrl-attrib");
    if (!el) return;
    el.classList.remove("maplibregl-compact-show");
    el.removeAttribute?.("open");
    el.querySelector?.(".maplibregl-ctrl-attrib-button")?.setAttribute?.("aria-expanded", "false");
  }

  if (typeof maplibregl.NavigationControl === "function") {
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-left");
  }
  if (typeof maplibregl.GeolocateControl === "function") {
    map.addControl(
      new maplibregl.GeolocateControl({ positionOptions: { enableHighAccuracy: true } }),
      "top-left"
    );
  }
  if (typeof maplibregl.ScaleControl === "function") {
    map.addControl(new maplibregl.ScaleControl({ maxWidth: 100, unit: "metric" }), "bottom-left");
  }
  if (typeof maplibregl.AttributionControl === "function") {
    map.addControl(new maplibregl.AttributionControl({ compact: true }), "bottom-right");
    collapseAttributionOnce();
  }

  const tooltipEl = tooltipId ? document.getElementById(tooltipId) : null;
  function hideTooltip() {
    if (!tooltipEl) return;
    tooltipEl.classList.add("hidden");
    tooltipEl.innerHTML = "";
  }

  function showTooltip(pt, html) {
    if (!tooltipEl || destroyed) return;
    tooltipEl.innerHTML = html;
    tooltipEl.classList.remove("hidden");
    const c = map.getContainer?.();
    const cw = c?.clientWidth || 800;
    const ch = c?.clientHeight || 600;
    let left = pt.x + 14;
    let top = pt.y + 14;
    if (left + 280 > cw) left = Math.max(8, pt.x - 270);
    if (top + 110 > ch) top = Math.max(8, pt.y - 95);
    tooltipEl.style.left = `${left}px`;
    tooltipEl.style.top = `${top}px`;
  }

  const containerEl = map.getContainer?.();
  const onDomMouseLeave = () => hideTooltip();
  const onAttribInteraction = (ev) => {
    if (ev.target?.closest?.(".maplibregl-ctrl-attrib-button")) {
      userToggledAttribution = true;
    }
  };
  containerEl?.addEventListener("mouseleave", onDomMouseLeave);
  containerEl?.addEventListener("click", onAttribInteraction, true);

  function clearAppliedParcelStates() {
    if (!styleReady) return;
    for (const id of appliedStateIds) {
      try {
        map.setFeatureState(
          { source: "cadastre", sourceLayer: "parcelles", id },
          { patMatched: false, patCat: null }
        );
      } catch {
        // Ignore avant chargement source
      }
    }
    appliedStateIds.clear();
  }

  function applyMajicParcels(parcels = []) {
    parcelMetaById.clear();
    if (!styleReady) return;
    clearAppliedParcelStates();
    if (!majicVisible) return;

    for (const p of parcels) {
      if (!p || !p.parcel_id) continue;
      parcelMetaById.set(p.parcel_id, p);
      if (p.alt_parcel_id) parcelMetaById.set(p.alt_parcel_id, p);

      const ids = p.alt_parcel_id ? [p.parcel_id, p.alt_parcel_id] : [p.parcel_id];
      for (const fid of ids) {
        try {
          map.setFeatureState(
            { source: "cadastre", sourceLayer: "parcelles", id: fid },
            { patMatched: true, patCat: p.category || "societe" }
          );
          appliedStateIds.add(fid);
        } catch {
          // Ignore featureState hors tuiles
        }
      }
    }
  }

  function setSelectedParcel(ids = []) {
    if (!styleReady) return;
    for (const oldId of activeSelectedIds) {
      try {
        map.setFeatureState(
          { source: "cadastre", sourceLayer: "parcelles", id: oldId },
          { patSelected: false }
        );
      } catch {
        // noop
      }
    }
    activeSelectedIds = ids.filter(Boolean);
    for (const newId of activeSelectedIds) {
      try {
        map.setFeatureState(
          { source: "cadastre", sourceLayer: "parcelles", id: newId },
          { patSelected: true }
        );
      } catch {
        // noop
      }
    }
  }

  function setCompaniesGeoJson(clusters = []) {
    const src = map.getSource?.("pat-companies");
    if (!src) return;
    const features = clusters.map((cl, idx) => ({
      type: "Feature",
      id: idx + 1,
      geometry: { type: "Point", coordinates: [cl.lon, cl.lat] },
      properties: {
        address: cl.address || "",
        count: Number(cl.count) || 1,
        sci_count: Number(cl.sci_count) || 0,
        oldest_age_years: cl.oldest_age_years ?? "",
        clusterIdx: idx,
      },
    }));
    src.setData({ type: "FeatureCollection", features });
  }

  function setParisRecentGeoJson(items = []) {
    const src = map.getSource?.("paris-recent");
    if (!src) return;
    const features = [];
    items.forEach((it, idx) => {
      const lon = Number(it.lon);
      const lat = Number(it.lat);
      if (!Number.isFinite(lon) || !Number.isFinite(lat)) return;
      const nom = String(it.nom_dossier || "").toUpperCase();
      const shortType = it.is_pc
        ? "PC"
        : nom.startsWith("PD")
        ? "PD"
        : nom.startsWith("PA")
        ? "PA"
        : "DP";
      features.push({
        type: "Feature",
        id: idx + 1,
        geometry: { type: "Point", coordinates: [lon, lat] },
        properties: {
          parisIdx: idx,
          nom_dossier: it.nom_dossier || "",
          type_dossier: it.type_dossier || "",
          short_type: shortType,
          is_pc: Boolean(it.is_pc),
          demandeur: it.demandeur || "Demandeur non publié",
          adresse: it.adresse || "",
          date_depot: it.date_depot || "",
          etat: it.etat || "",
          objet: (it.objet || "").slice(0, 110),
        },
      });
    });
    src.setData({ type: "FeatureCollection", features });
  }

  function computeFeatureCentroid(geom) {
    if (!geom) return null;
    const ring =
      geom.type === "Polygon"
        ? geom.coordinates?.[0]
        : geom.type === "MultiPolygon"
        ? geom.coordinates?.[0]?.[0]
        : null;
    if (!Array.isArray(ring) || ring.length === 0) return null;
    let sx = 0;
    let sy = 0;
    let n = 0;
    for (const pt of ring) {
      if (Array.isArray(pt) && Number.isFinite(pt[0]) && Number.isFinite(pt[1])) {
        sx += pt[0];
        sy += pt[1];
        n += 1;
      }
    }
    return n > 0 ? { lon: sx / n, lat: sy / n } : null;
  }

  function getVisibleMatchedParcels(maxCount = 20) {
    if (!styleReady || !map.getLayer("cadastre-parcelles-fill")) return [];
    const feats = map.queryRenderedFeatures({ layers: ["cadastre-parcelles-fill"] });
    const seen = new Set();
    const candidates = [];
    for (const f of feats) {
      const pid = String(f.properties?.id || f.id || "").trim().toUpperCase();
      if (!pid || !pid.startsWith("75")) continue;
      const meta = parcelMetaById.get(pid);
      if (!meta || seen.has(meta.parcel_id)) continue;
      if (meta.primary_droit_group === "gestionnaire") continue;
      const c = computeFeatureCentroid(f.geometry);
      if (!c) continue;
      seen.add(meta.parcel_id);
      const prio =
        meta.primary_droit_group === "demembrement"
          ? 0
          : meta.base_category === "sci" && meta.direct_owners_count === 1
          ? 1
          : meta.is_indivision
          ? 2
          : meta.base_category === "sci"
          ? 3
          : 4;
      candidates.push({
        prio,
        parcel_id: meta.parcel_id,
        lon: c.lon,
        lat: c.lat,
        primary_owner: meta.primary_owner || null,
        primary_siren: meta.primary_siren || null,
        primary_forme: meta.primary_forme || null,
        base_category: meta.base_category || null,
        primary_droit_group: meta.primary_droit_group || "pleine_propriete",
        direct_owners_count: Number(meta.direct_owners_count || 1),
        is_indivision: Boolean(meta.is_indivision),
        surface_m2: meta.surface_m2 ?? null,
      });
    }
    candidates.sort((a, b) => a.prio - b.prio || (b.surface_m2 || 0) - (a.surface_m2 || 0));
    return candidates.slice(0, maxCount).map(({ prio: _omit, ...rest }) => rest);
  }

  function setLayerVisible(layerIds, visible) {
    if (!styleReady) return;
    const val = visible ? "visible" : "none";
    for (const lid of layerIds) {
      if (map.getLayer(lid)) {
        map.setLayoutProperty(lid, "visibility", val);
      }
    }
  }

  function detectCenterCommuneCode() {
    if (!styleReady || map.getZoom() < 11) return "";
    const el = map.getContainer?.();
    const cx = (el?.clientWidth || 0) / 2;
    const cy = (el?.clientHeight || 0) / 2;
    if (cx <= 0 || cy <= 0) return "";
    const layers = ["cadastre-parcelles-fill", "communes-fill-detect"].filter((l) => map.getLayer(l));
    if (layers.length === 0) return "";
    const feats = map.queryRenderedFeatures([cx, cy], { layers });
    for (const f of feats) {
      const p = f.properties || {};
      const cand = String(p.commune || p.code || (typeof p.id === "string" ? p.id.slice(0, 5) : ""))
        .trim()
        .toUpperCase();
      if (COMM_CODE_RE.test(cand)) return cand;
    }
    return "";
  }

  function emitCamera() {
    if (destroyed) return;
    const c = map.getCenter();
    onCameraChange?.({
      lat: c.lat,
      lng: c.lng,
      zoom: map.getZoom(),
      commCode: detectCenterCommuneCode(),
    });
  }

  map.on("load", () => {
    styleReady = true;
    collapseAttributionOnce();
    emitCamera();
  });
  map.on("styledata", collapseAttributionOnce);
  map.on("sourcedata", collapseAttributionOnce);
  map.once?.("idle", collapseAttributionOnce);
  map.on("moveend", emitCamera);
  map.on("movestart", hideTooltip);
  map.on("zoomstart", hideTooltip);
  map.on("dragstart", hideTooltip);

  map.on("mousemove", (e) => {
    if (destroyed || !styleReady || map.isMoving?.() || map.isZooming?.()) {
      hideTooltip();
      return;
    }
    const canvas = map.getCanvas?.();
    const parisHits = map.getLayer("paris-recent-circle")
      ? map.queryRenderedFeatures(
          [[e.point.x - 7, e.point.y - 7], [e.point.x + 7, e.point.y + 7]],
          { layers: ["paris-recent-circle"] }
        )
      : [];
    if (parisHits.length > 0) {
      const props = parisHits[0].properties || {};
      if (canvas) canvas.style.cursor = "pointer";
      showTooltip(
        e.point,
        `<div style="color:#fdba74;font-size:10px;font-weight:700;">PARIS &lt; 6 MOIS · ${escapeHtml(props.type_dossier || props.short_type || "")}</div>
         <div><strong>${escapeHtml(props.demandeur || "Demandeur non publié")}</strong></div>
         <div style="font-size:10.5px;">${escapeHtml(props.adresse || "")}${props.date_depot ? ` · ${escapeHtml(props.date_depot)}` : ""}</div>
         ${props.objet ? `<div style="color:#cbd5e1;font-size:10px;margin-top:2px;">${escapeHtml(props.objet)}</div>` : ""}`
      );
      return;
    }

    const compHits = map.queryRenderedFeatures(
      [[e.point.x - 6, e.point.y - 6], [e.point.x + 6, e.point.y + 6]],
      { layers: ["pat-companies-circle"] }
    );
    if (compHits.length > 0) {
      const props = compHits[0].properties || {};
      if (canvas) canvas.style.cursor = "pointer";
      const ageTxt =
        props.oldest_age_years !== "" && props.oldest_age_years !== undefined
          ? ` · doyenne ~${props.oldest_age_years} ans`
          : "";
      showTooltip(
        e.point,
        `<div><strong>${escapeHtml(props.address || "Adresse INPI")}</strong></div>
         <div>${formatIntFr(props.count || 1)} société(s)${Number(props.sci_count) > 0 ? ` dont ${formatIntFr(props.sci_count)} SCI/SCCV` : ""}${escapeHtml(ageTxt)}</div>`
      );
      return;
    }

    if (map.getZoom() >= 13.5 && map.getLayer("cadastre-parcelles-fill")) {
      const pHits = map.queryRenderedFeatures(e.point, { layers: ["cadastre-parcelles-fill"] });
      if (pHits.length > 0) {
        const pid = String(pHits[0].properties?.id || pHits[0].id || "").trim().toUpperCase();
        const meta = parcelMetaById.get(pid);
        if (canvas) canvas.style.cursor = "pointer";
        if (meta) {
          const ageStr = meta.primary_age_years != null ? ` · ${meta.primary_age_years} ans` : "";
          const h19 = meta.held_since_2019 ? " · détenue ≤ 2019" : "";
          const droitStr = meta.primary_droit ? `${meta.primary_droit} · ` : "";
          const indivStr = meta.is_indivision ? ` · Indivision / ${meta.direct_owners_count} PM` : "";
          const droitColor =
            meta.primary_droit_group === "demembrement"
              ? "#f472b6"
              : meta.primary_droit_group === "gestionnaire"
              ? "#d8b4fe"
              : "#86efac";
          showTooltip(
            e.point,
            `<div><strong>${escapeHtml(meta.primary_owner)}</strong></div>
             <div style="color:${droitColor};font-weight:600;">${escapeHtml(droitStr)}${escapeHtml(meta.primary_forme || meta.base_category)}${escapeHtml(ageStr)}${escapeHtml(h19)}${escapeHtml(indivStr)}</div>
             <div style="color:#93c5fd;font-size:10.5px;">${escapeHtml(pid)}${meta.surface_m2 ? ` · ${formatIntFr(meta.surface_m2)} m²` : ""}</div>`
          );
          return;
        }
        showTooltip(
          e.point,
          `<div><strong>Parcelle ${escapeHtml(pid || "—")}</strong></div>
           <div style="color:#cbd5e1;font-size:10.5px;">Cliquer pour inspecter Majic + INPI</div>`
        );
        return;
      }
    }

    if (canvas) canvas.style.cursor = "";
    hideTooltip();
  });

  map.on("click", (e) => {
    if (destroyed || !styleReady) return;
    const parisHits = map.getLayer("paris-recent-circle")
      ? map.queryRenderedFeatures(
          [[e.point.x - 8, e.point.y - 8], [e.point.x + 8, e.point.y + 8]],
          { layers: ["paris-recent-circle"] }
        )
      : [];
    if (parisHits.length > 0) {
      const idx = Number(parisHits[0].properties?.parisIdx);
      onClickParisPermit?.({ idx, lon: e.lngLat.lng, lat: e.lngLat.lat });
      return;
    }

    const compHits = map.queryRenderedFeatures(
      [[e.point.x - 8, e.point.y - 8], [e.point.x + 8, e.point.y + 8]],
      { layers: ["pat-companies-circle"] }
    );
    if (compHits.length > 0) {
      const idx = Number(compHits[0].properties?.clusterIdx);
      onClickCompanyCluster?.({ idx, lon: e.lngLat.lng, lat: e.lngLat.lat });
      return;
    }

    if (map.getZoom() >= 13.5 && map.getLayer("cadastre-parcelles-fill")) {
      const pHits = map.queryRenderedFeatures(e.point, { layers: ["cadastre-parcelles-fill"] });
      if (pHits.length > 0) {
        const pid = String(pHits[0].properties?.id || pHits[0].id || "").trim().toUpperCase();
        if (PARCEL_ID_RE.test(pid)) {
          const meta = parcelMetaById.get(pid);
          onClickParcel?.({
            parcelId: meta?.parcel_id || pid,
            altParcelId: meta?.alt_parcel_id || (pid !== meta?.parcel_id ? pid : null),
            lon: e.lngLat.lng,
            lat: e.lngLat.lat,
          });
        }
      }
    }
  });

  return {
    map,
    applyMajicParcels,
    setMajicVisible(vis) {
      majicVisible = Boolean(vis);
      if (!majicVisible) clearAppliedParcelStates();
    },
    setSelectedParcel,
    setCompaniesGeoJson,
    setCompaniesVisible(vis) {
      setLayerVisible(["pat-companies-circle", "pat-companies-label"], vis);
    },
    setParisRecentGeoJson,
    setParisRecentVisible(vis) {
      setLayerVisible(["paris-recent-circle", "paris-recent-label"], vis);
    },
    getVisibleMatchedParcels,
    setPermitsVisible(vis) {
      setLayerVisible(["pat-sitadel-permits"], vis);
    },
    setParcelLabelsVisible(vis) {
      setLayerVisible(["cadastre-parcelles-label"], vis);
    },
    setBasemap(isOrtho) {
      setLayerVisible(["ortho-layer"], isOrtho);
    },
    flyTo({ lon, lat, zoom }) {
      map.flyTo({ center: [Number(lon), Number(lat)], zoom: Number(zoom) || 16.2, duration: 750 });
    },
    resize() {
      map.resize();
    },
    destroy() {
      destroyed = true;
      hideTooltip();
      containerEl?.removeEventListener("mouseleave", onDomMouseLeave);
      containerEl?.removeEventListener("click", onAttribInteraction, true);
      try {
        map.remove();
      } catch {
        // noop
      }
    },
  };
}
