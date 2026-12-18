/**
 * Moteur cartographique MapLibre GL JS pour Sitadel Explorer :
 * gestion caméra, tuiles vectorielles MVT, choroplèthes dynamiques, cadastre et tooltips.
 */

import { escapeHtml, formatIntFr } from "./formatters.js";
import {
  DATASET_COLORS,
  PERMIT_LAYER_ID,
  PERMIT_SELECTED_SOURCE_ID,
  PERMIT_SOURCE_ID,
  buildPointColorExpression,
} from "./mapLayers.js";
import {
  CADASTRE_HIGHLIGHT_LAYER_IDS,
  CADASTRE_LAYER_IDS,
  CHOROPLETH_LAYER_IDS,
  buildPermitTileUrl,
  buildSitadelMapStyle,
} from "./mapStyle.js";

const DATASET_LABELS = {
  logements: "Logements",
  locaux: "Locaux",
  amenager: "Aménagement",
  demolir: "Démolition",
};

const PRECISION_LABELS = {
  parcel: "Parcelle cadastrale",
  address: "Adresse BAN",
  commune: "Centroïde commune (approx.)",
};

const CHOROPLETH_STOPS = [
  { t: 0.0, rgb: [16, 185, 129] },
  { t: 0.35, rgb: [245, 158, 11] },
  { t: 0.7, rgb: [37, 99, 235] },
  { t: 1.0, rgb: [225, 25, 83] },
];

const COMM_CODE_RE = /^\d[\dAB]\d{3}$/i;

function interpolateChoroplethColor(ratio) {
  const t = Math.max(0, Math.min(1, Number(ratio) || 0));
  for (let i = 0; i < CHOROPLETH_STOPS.length - 1; i += 1) {
    const a = CHOROPLETH_STOPS[i];
    const b = CHOROPLETH_STOPS[i + 1];
    if (t <= b.t || i === CHOROPLETH_STOPS.length - 2) {
      const span = b.t - a.t;
      const localT = span <= 0 ? 0 : Math.max(0, Math.min(1, (t - a.t) / span));
      const r = Math.round(a.rgb[0] + (b.rgb[0] - a.rgb[0]) * localT);
      const g = Math.round(a.rgb[1] + (b.rgb[1] - a.rgb[1]) * localT);
      const bl = Math.round(a.rgb[2] + (b.rgb[2] - a.rgb[2]) * localT);
      return `#${r.toString(16).padStart(2, "0")}${g.toString(16).padStart(2, "0")}${bl.toString(16).padStart(2, "0")}`;
    }
  }
  return "#e11953";
}

function normalizeItemsMap(itemsMap) {
  const out = {};
  if (!itemsMap) return out;
  const entries = itemsMap instanceof Map ? itemsMap.entries() : Object.entries(itemsMap);
  for (const [rawCode, rawVal] of entries) {
    const code = String(rawCode || "").trim();
    if (!code) continue;
    if (typeof rawVal === "number") {
      out[code] = { count: Number.isFinite(rawVal) ? rawVal : 0, logements: 0, surface: 0 };
    } else if (rawVal && typeof rawVal === "object") {
      out[code] = {
        count: Number(rawVal.count) || 0,
        logements: Number(rawVal.logements) || 0,
        surface: Number(rawVal.surface) || 0,
      };
    }
  }
  return out;
}

function buildPointTooltipHtml(props) {
  const ds = String(props.dataset || "");
  const dsLabel = DATASET_LABELS[ds] || ds || "Autorisation";
  const dsColor = DATASET_COLORS[ds] || "#64748b";
  const cnt = Number(props.cnt) || 1;
  const precLabel = PRECISION_LABELS[props.geo_precision] || "";
  const dot = `<span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${escapeHtml(dsColor)};margin-right:6px;vertical-align:middle;"></span>`;

  if (cnt > 1) {
    const sampleId = props.permit_id ? ` · ex. ${escapeHtml(props.permit_id)}` : "";
    return `
      <div class="map-tt-title">${dot}<strong>${formatIntFr(cnt)} autorisations</strong></div>
      <div class="map-tt-sub">${escapeHtml(dsLabel)}${sampleId}</div>
      <div class="map-tt-hint">Cliquer pour inspecter ou zoomer</div>
    `;
  }

  const parcelSuffix = props.parcel_id ? ` · Parcelle ${escapeHtml(props.parcel_id)}` : "";
  const companyTag = Number(props.is_company) === 1 ? " · Entreprise" : "";
  return `
    <div class="map-tt-title">${dot}<strong>${escapeHtml(props.permit_id || "Dossier Sitadel")}</strong></div>
    <div class="map-tt-sub">${escapeHtml(dsLabel)}${parcelSuffix}${companyTag}</div>
    ${precLabel ? `<div class="map-tt-meta">${escapeHtml(precLabel)}</div>` : ""}
  `;
}

function buildTerritoryTooltipHtml(nom, code, entry, fallbackCount = 0) {
  const count = entry?.count ?? fallbackCount ?? 0;
  const titleLabel = code && nom && nom !== code ? `${nom} (${code})` : nom || code;
  const details = [];
  if (entry?.logements > 0) details.push(`${formatIntFr(entry.logements)} lgts`);
  if (entry?.surface > 0) details.push(`${formatIntFr(Math.round(entry.surface))} m²`);

  return `
    <div class="map-tt-title"><strong>${escapeHtml(titleLabel)}</strong></div>
    <div class="map-tt-sub">${formatIntFr(count)} autorisation${Number(count) > 1 ? "s" : ""}</div>
    ${details.length ? `<div class="map-tt-meta">${escapeHtml(details.join(" · "))}</div>` : ""}
  `;
}

/**
 * Initialise et pilote l'instance MapLibre GL JS de la page Carte.
 * @param {Object} options
 */
export function createMapEngine({
  containerId,
  tooltipId,
  initialView,
  initialTileQuery = "",
  colorMode = "dataset",
  showChoropleth = true,
  showCadastre = true,
  onInspectPoint,
  onSelectTerritory,
  onCameraChange,
  onCommuneNeedsUpgrade,
}) {
  const maplibregl = globalThis.maplibregl;
  if (!maplibregl) {
    throw new Error("MapLibre GL JS (window.maplibregl) n'est pas chargé.");
  }

  const initLat = Number.isFinite(Number(initialView?.lat)) ? Number(initialView.lat) : 46.6;
  const initLng = Number.isFinite(Number(initialView?.lng)) ? Number(initialView.lng) : 2.3;
  const initZoom = Number.isFinite(Number(initialView?.zoom)) ? Number(initialView.zoom) : 5.5;

  const map = new maplibregl.Map({
    container: containerId,
    style: buildSitadelMapStyle(initialTileQuery, colorMode),
    center: [initLng, initLat],
    zoom: initZoom,
    minZoom: 4,
    maxZoom: 18.5,
    attributionControl: false,
  });

  const tooltipEl =
    typeof document !== "undefined" && tooltipId ? document.getElementById(tooltipId) : null;

  let destroyed = false;
  let styleReady = false;
  let userToggledAttribution = false;
  let currentTileQuery = String(initialTileQuery || "");
  let currentColorMode = colorMode || "dataset";
  let currentIsOrtho = false;
  let currentChoroplethVisible = Boolean(showChoropleth);
  let currentCadastreVisible = Boolean(showCadastre);
  let currentHighlightedParcelId = "";
  let currentHighlightedPointData = { type: "FeatureCollection", features: [] };

  const choroplethItemsByLevel = { departement: {}, commune: {} };
  const pendingChoropleth = {};
  const pendingChoroplethDirty = { departements: false, communes: false };

  function collapseAttributionOnce() {
    if (destroyed || userToggledAttribution) return;
    const el = map.getContainer?.()?.querySelector(".maplibregl-ctrl-attrib");
    if (!el) return;
    el.classList.remove("maplibregl-compact-show");
    el.removeAttribute?.("open");
    const btn = el.querySelector?.(".maplibregl-ctrl-attrib-button");
    btn?.setAttribute?.("aria-expanded", "false");
  }

  if (typeof maplibregl.NavigationControl === "function") {
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-left");
  }
  if (typeof maplibregl.GeolocateControl === "function") {
    map.addControl(
      new maplibregl.GeolocateControl({
        positionOptions: { enableHighAccuracy: true },
        trackUserLocation: false,
      }),
      "top-left"
    );
  }
  if (typeof maplibregl.ScaleControl === "function") {
    map.addControl(new maplibregl.ScaleControl({ maxWidth: 110, unit: "metric" }), "bottom-left");
  }
  if (typeof maplibregl.AttributionControl === "function") {
    map.addControl(new maplibregl.AttributionControl({ compact: true }), "bottom-right");
    collapseAttributionOnce();
  }

  function hideTooltip() {
    if (!tooltipEl) return;
    tooltipEl.classList.add("hidden");
    tooltipEl.style.display = "none";
    tooltipEl.innerHTML = "";
  }

  function showTooltipAt(point, html) {
    if (!tooltipEl || destroyed) return;
    tooltipEl.innerHTML = html;
    tooltipEl.classList.remove("hidden");
    tooltipEl.style.display = "block";

    const containerEl = map.getContainer?.();
    const cw = containerEl?.clientWidth || 0;
    const ch = containerEl?.clientHeight || 0;
    const tw = tooltipEl.offsetWidth || 220;
    const th = tooltipEl.offsetHeight || 72;

    let left = (point?.x || 0) + 14;
    let top = (point?.y || 0) + 14;
    if (cw > 0 && left + tw + 10 > cw) {
      left = Math.max(8, (point?.x || 0) - tw - 12);
    }
    if (ch > 0 && top + th + 10 > ch) {
      top = Math.max(8, (point?.y || 0) - th - 12);
    }
    tooltipEl.style.left = `${Math.round(left)}px`;
    tooltipEl.style.top = `${Math.round(top)}px`;
  }

  function isLayerVisible(layerId) {
    try {
      if (!map.getLayer(layerId)) return false;
      return map.getLayoutProperty(layerId, "visibility") !== "none";
    } catch {
      return false;
    }
  }

  function applyLayerVisibility(layerIds, visible) {
    if (destroyed) return;
    const vis = visible ? "visible" : "none";
    for (const id of layerIds) {
      try {
        if (map.getLayer(id)) {
          map.setLayoutProperty(id, "visibility", vis);
        }
      } catch {
        // Style non encore initialisé : réappliqué sur load/styledata
      }
    }
  }

  function applyChoroplethToSource(sourceLayer) {
    const payload = pendingChoropleth[sourceLayer];
    if (!payload || destroyed) return false;
    try {
      if (!map.getSource("decoupage-administratif")) return false;
      map.removeFeatureState({ source: "decoupage-administratif", sourceLayer });

      const { itemsMap, bounds } = payload;
      const denom = Math.max(1, bounds.max - bounds.min);
      for (const [code, entry] of Object.entries(itemsMap)) {
        if (!entry || entry.count <= 0) continue;
        const ratio = (entry.count - bounds.min) / denom;
        const fillColor = interpolateChoroplethColor(ratio);
        map.setFeatureState(
          { source: "decoupage-administratif", sourceLayer, id: code },
          { fillColor, count: entry.count }
        );
      }
      pendingChoroplethDirty[sourceLayer] = false;
      return true;
    } catch {
      return false;
    }
  }

  function applyParcelHighlight(parcelId) {
    if (destroyed) return;
    const filter = ["==", ["get", "id"], parcelId];
    for (const id of CADASTRE_HIGHLIGHT_LAYER_IDS) {
      try {
        if (map.getLayer(id)) {
          map.setFilter(id, filter);
        }
      } catch {
        // Ignorer avant chargement du style
      }
    }
  }

  function applyPointHighlight(data) {
    if (destroyed) return;
    try {
      const src = map.getSource(PERMIT_SELECTED_SOURCE_ID);
      if (src && typeof src.setData === "function") {
        src.setData(data);
      }
    } catch {
      // Ignorer avant chargement du style
    }
  }

  function syncPendingState() {
    if (destroyed) return;
    applyLayerVisibility(["ortho-layer"], currentIsOrtho);
    applyLayerVisibility(CHOROPLETH_LAYER_IDS, currentChoroplethVisible);
    applyLayerVisibility(CADASTRE_LAYER_IDS, currentCadastreVisible);
    applyParcelHighlight(currentHighlightedParcelId);
    applyPointHighlight(currentHighlightedPointData);

    try {
      if (map.getLayer(PERMIT_LAYER_ID)) {
        map.setPaintProperty(
          PERMIT_LAYER_ID,
          "circle-color",
          buildPointColorExpression(currentColorMode)
        );
      }
    } catch {
      // Ignorer avant chargement du style
    }

    if (currentTileQuery !== String(initialTileQuery || "")) {
      updateTiles(currentTileQuery);
    }

    for (const sl of ["departements", "communes"]) {
      if (pendingChoroplethDirty[sl]) {
        applyChoroplethToSource(sl);
      }
    }
  }

  map.on("styledata", () => {
    styleReady = true;
    applyLayerVisibility(["ortho-layer"], currentIsOrtho);
    applyLayerVisibility(CHOROPLETH_LAYER_IDS, currentChoroplethVisible);
    applyLayerVisibility(CADASTRE_LAYER_IDS, currentCadastreVisible);
    for (const sl of ["departements", "communes"]) {
      if (pendingChoroplethDirty[sl]) {
        applyChoroplethToSource(sl);
      }
    }
    collapseAttributionOnce();
  });

  map.on("load", () => {
    styleReady = true;
    syncPendingState();
    collapseAttributionOnce();
  });

  map.once?.("idle", collapseAttributionOnce);

  map.on("sourcedata", (e) => {
    if (destroyed) return;
    collapseAttributionOnce();
    if (e.sourceId === "decoupage-administratif") {
      for (const sl of ["departements", "communes"]) {
        if (pendingChoroplethDirty[sl]) {
          applyChoroplethToSource(sl);
        }
      }
    }
  });

  // Purge systématique du tooltip lors de toute interaction caméra ou sortie souris
  map.on("movestart", hideTooltip);
  map.on("zoomstart", hideTooltip);
  map.on("dragstart", hideTooltip);
  map.on("mouseleave", hideTooltip);
  map.on("mouseout", hideTooltip);
  map.on("mouseleave", PERMIT_LAYER_ID, hideTooltip);

  const containerEl = map.getContainer?.();
  const onDomMouseLeave = () => hideTooltip();
  const onAttribInteraction = (ev) => {
    if (ev.target?.closest?.(".maplibregl-ctrl-attrib-button")) {
      userToggledAttribution = true;
    }
  };
  containerEl?.addEventListener("mouseleave", onDomMouseLeave);
  containerEl?.addEventListener("click", onAttribInteraction, true);

  function queryPointHitsNear(point, pad = 8) {
    if (!point || !isLayerVisible(PERMIT_LAYER_ID)) return [];
    const bbox = [
      [point.x - pad, point.y - pad],
      [point.x + pad, point.y + pad],
    ];
    return map.queryRenderedFeatures(bbox, { layers: [PERMIT_LAYER_ID] });
  }

  map.on("mousemove", (e) => {
    if (destroyed) return;
    if (map.isMoving?.() || map.isZooming?.()) {
      hideTooltip();
      return;
    }

    const canvas = map.getCanvas?.();

    // 1. Priorité aux points Sitadel (zone de tolérance ±8px pour éviter les clics/survols manqués)
    const pointHits = queryPointHitsNear(e.point, 8);
    if (pointHits.length > 0) {
      if (canvas) canvas.style.cursor = "pointer";
      showTooltipAt(e.point, buildPointTooltipHtml(pointHits[0].properties || {}));
      return;
    }

    // 2. Sinon choroplèthe active (commune ou département)
    const zoom = map.getZoom();
    const choroCandidates = (
      zoom >= 8
        ? ["communes-choropleth-fill", "departements-choropleth-fill"]
        : ["departements-choropleth-fill"]
    ).filter(isLayerVisible);

    if (choroCandidates.length > 0) {
      const choroHits = map.queryRenderedFeatures(e.point, { layers: choroCandidates });
      if (choroHits.length > 0) {
        const feat = choroHits[0];
        const level = feat.layer?.id === "communes-choropleth-fill" ? "commune" : "departement";
        const props = feat.properties || {};
        const code = String(props.code ?? feat.id ?? "").trim();
        const nom = String(props.nom || code || "").trim();
        if (code) {
          if (canvas) canvas.style.cursor = "pointer";
          const entry = choroplethItemsByLevel[level]?.[code];
          showTooltipAt(e.point, buildTerritoryTooltipHtml(nom, code, entry, feat.state?.count));
          return;
        }
      }
    }

    hideTooltip();
    if (canvas) {
      const onParcel =
        zoom >= 14 &&
        isLayerVisible("cadastre-parcelles-fill") &&
        map.queryRenderedFeatures(e.point, { layers: ["cadastre-parcelles-fill"] }).length > 0;
      canvas.style.cursor = onParcel ? "pointer" : "";
    }
  });

  map.on("click", (e) => {
    if (destroyed) return;
    const zoom = map.getZoom();

    // 1. Points Sitadel (hitbox élargie ±9px : fonctionne même Cadastre désactivé ou léger décalage BAN)
    const pointHits = queryPointHitsNear(e.point, 9);
    if (pointHits.length > 0) {
      const feat = pointHits[0];
      const props = feat.properties || {};
      const coords = feat.geometry?.type === "Point" ? feat.geometry.coordinates : null;
      const ptLon =
        Array.isArray(coords) && Number.isFinite(Number(coords[0]))
          ? Number(coords[0])
          : e.lngLat.lng;
      const ptLat =
        Array.isArray(coords) && Number.isFinite(Number(coords[1]))
          ? Number(coords[1])
          : e.lngLat.lat;
      onInspectPoint?.({
        dataset: props.dataset || "",
        permitId: props.permit_id || "",
        parcelId: props.parcel_id || null,
        lon: ptLon,
        lat: ptLat,
        cnt: Number(props.cnt) || 1,
        isApproximate: props.geo_precision === "commune",
        zoom,
      });
      return;
    }

    // 2. Parcelles cadastrales (zoom >= 14)
    if (zoom >= 14 && isLayerVisible("cadastre-parcelles-fill")) {
      const parcelHits = map.queryRenderedFeatures(e.point, {
        layers: ["cadastre-parcelles-fill"],
      });
      if (parcelHits.length > 0) {
        const feat = parcelHits[0];
        const props = feat.properties || {};
        const parcelId = String(props.id ?? feat.id ?? "").trim();
        if (parcelId) {
          onInspectPoint?.({
            parcelId,
            lon: e.lngLat.lng,
            lat: e.lngLat.lat,
            zoom,
          });
          return;
        }
      }
    }

    // 3. Choroplèthe communes (zoom >= 8) ou départements (zoom < 8.5)
    if (zoom >= 8 && isLayerVisible("communes-choropleth-fill")) {
      const commHits = map.queryRenderedFeatures(e.point, {
        layers: ["communes-choropleth-fill"],
      });
      if (commHits.length > 0) {
        const feat = commHits[0];
        const props = feat.properties || {};
        const code = String(props.code ?? feat.id ?? "").trim();
        if (code) {
          onSelectTerritory?.({
            level: "commune",
            code,
            label: props.nom || code,
            lon: e.lngLat.lng,
            lat: e.lngLat.lat,
            zoom,
          });
          return;
        }
      }
    }

    if (zoom < 8.5 && isLayerVisible("departements-choropleth-fill")) {
      const depHits = map.queryRenderedFeatures(e.point, {
        layers: ["departements-choropleth-fill"],
      });
      if (depHits.length > 0) {
        const feat = depHits[0];
        const props = feat.properties || {};
        const code = String(props.code ?? feat.id ?? "").trim();
        if (code) {
          onSelectTerritory?.({
            level: "departement",
            code,
            label: props.nom || code,
            lon: e.lngLat.lng,
            lat: e.lngLat.lat,
            zoom,
          });
        }
      }
    }
  });

  function detectCenterCommCode() {
    const el = map.getContainer?.();
    const cx = (el?.clientWidth || 0) / 2;
    const cy = (el?.clientHeight || 0) / 2;
    if (cx <= 0 || cy <= 0) return "";

    const polygonLayers = ["cadastre-parcelles-fill", "communes-choropleth-fill"].filter(
      isLayerVisible
    );
    const nearbyLayers = [
      "cadastre-sections-line",
      "communes-line",
      PERMIT_LAYER_ID,
    ].filter(isLayerVisible);

    const extractComm = (feats) => {
      for (const feat of feats) {
        const props = feat.properties || {};
        const candidate = String(
          props.commune ||
            props.comm_code ||
            props.code ||
            (typeof props.id === "string" ? props.id.slice(0, 5) : "")
        )
          .trim()
          .toUpperCase();
        if (COMM_CODE_RE.test(candidate)) return candidate;
      }
      return "";
    };

    if (polygonLayers.length > 0) {
      const hit = extractComm(map.queryRenderedFeatures([cx, cy], { layers: polygonLayers }));
      if (hit) return hit;
    }

    if (nearbyLayers.length > 0) {
      const box = [
        [cx - 28, cy - 28],
        [cx + 28, cy + 28],
      ];
      const hit = extractComm(map.queryRenderedFeatures(box, { layers: nearbyLayers }));
      if (hit) return hit;
    }

    return "";
  }

  function getCamera() {
    const center = map.getCenter();
    const b = map.getBounds();
    return {
      lat: center.lat,
      lng: center.lng,
      zoom: map.getZoom(),
      bbox: [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()],
    };
  }

  map.on("moveend", () => {
    if (destroyed) return;
    const cam = getCamera();
    onCameraChange?.(cam);

    if (cam.zoom >= 13.5 && typeof onCommuneNeedsUpgrade === "function") {
      const commCode = detectCenterCommCode();
      if (commCode) {
        onCommuneNeedsUpgrade(commCode);
      }
    }
  });

  function updateTiles(qs = "") {
    currentTileQuery = String(qs || "");
    if (destroyed) return;
    try {
      const src = map.getSource(PERMIT_SOURCE_ID);
      if (src && typeof src.setTiles === "function") {
        src.setTiles([buildPermitTileUrl(currentTileQuery)]);
      }
    } catch {
      // Réappliqué sur "load"
    }
  }

  function setColorMode(mode = "dataset") {
    currentColorMode = mode || "dataset";
    if (destroyed) return;
    try {
      if (map.getLayer(PERMIT_LAYER_ID)) {
        map.setPaintProperty(
          PERMIT_LAYER_ID,
          "circle-color",
          buildPointColorExpression(currentColorMode)
        );
      }
    } catch {
      // Réappliqué sur "load"
    }
  }

  function setBasemap(isOrtho) {
    currentIsOrtho = Boolean(isOrtho);
    applyLayerVisibility(["ortho-layer"], currentIsOrtho);
  }

  function setChoroplethVisible(v) {
    currentChoroplethVisible = Boolean(v);
    if (!currentChoroplethVisible) hideTooltip();
    applyLayerVisibility(CHOROPLETH_LAYER_IDS, currentChoroplethVisible);
  }

  function setCadastreVisible(v) {
    currentCadastreVisible = Boolean(v);
    applyLayerVisibility(CADASTRE_LAYER_IDS, currentCadastreVisible);
  }

  function applyChoroplethStates(level, itemsMap, bounds) {
    const normLevel = level === "commune" || level === "communes" ? "commune" : "departement";
    const sourceLayer = normLevel === "commune" ? "communes" : "departements";
    const normalizedItems = normalizeItemsMap(itemsMap);

    let min = Number.isFinite(Number(bounds?.min)) ? Number(bounds.min) : null;
    let max = Number.isFinite(Number(bounds?.max)) ? Number(bounds.max) : null;
    if (min === null || max === null) {
      const counts = Object.values(normalizedItems)
        .map((it) => it.count)
        .filter((c) => c > 0);
      min = counts.length ? Math.min(...counts) : 0;
      max = counts.length ? Math.max(...counts) : 0;
    }

    choroplethItemsByLevel[normLevel] = normalizedItems;
    pendingChoropleth[sourceLayer] = {
      level: normLevel,
      itemsMap: normalizedItems,
      bounds: { min, max },
    };
    pendingChoroplethDirty[sourceLayer] = true;

    if (styleReady || map.getSource?.("decoupage-administratif")) {
      applyChoroplethToSource(sourceLayer);
    }
  }

  function highlightParcel(parcelId) {
    currentHighlightedParcelId = String(parcelId || "").trim().toUpperCase();
    applyParcelHighlight(currentHighlightedParcelId);
  }

  function highlightPoint(lon, lat) {
    const hasCoords =
      lon !== null &&
      lat !== null &&
      lon !== undefined &&
      lat !== undefined &&
      lon !== "" &&
      lat !== "" &&
      Number.isFinite(Number(lon)) &&
      Number.isFinite(Number(lat));

    currentHighlightedPointData = hasCoords
      ? {
          type: "FeatureCollection",
          features: [
            {
              type: "Feature",
              geometry: { type: "Point", coordinates: [Number(lon), Number(lat)] },
              properties: {},
            },
          ],
        }
      : { type: "FeatureCollection", features: [] };

    applyPointHighlight(currentHighlightedPointData);
  }

  function flyTo({ lon, lat, zoom }) {
    if (destroyed) return;
    if (!Number.isFinite(Number(lon)) || !Number.isFinite(Number(lat))) return;
    const opts = {
      center: [Number(lon), Number(lat)],
      essential: true,
      duration: 750,
    };
    if (Number.isFinite(Number(zoom))) {
      opts.zoom = Number(zoom);
    }
    map.flyTo(opts);
  }

  function resize() {
    if (destroyed) return;
    map.resize();
  }

  function destroy() {
    if (destroyed) return;
    destroyed = true;
    hideTooltip();
    containerEl?.removeEventListener("mouseleave", onDomMouseLeave);
    containerEl?.removeEventListener("click", onAttribInteraction, true);
    try {
      map.remove();
    } catch {
      // Ignorer si déjà démonté
    }
  }

  return {
    map,
    updateTiles,
    setColorMode,
    setBasemap,
    setChoroplethVisible,
    setCadastreVisible,
    applyChoroplethStates,
    highlightParcel,
    highlightPoint,
    flyTo,
    getCamera,
    resize,
    destroy,
  };
}
