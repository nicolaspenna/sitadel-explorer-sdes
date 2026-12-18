/**
 * Style MapLibre GL JS v8 unifié pour Sitadel Explorer (OpenMapTiles, Etalab, IGN Orthophotos, MVT Sitadel).
 */

import {
  PERMIT_SELECTED_SOURCE_ID,
  PERMIT_SOURCE_ID,
  buildPermitLayers,
} from "./mapLayers.js";

export const CHOROPLETH_LAYER_IDS = [
  "departements-choropleth-fill",
  "communes-choropleth-fill",
];

export const CADASTRE_HIGHLIGHT_LAYER_IDS = [
  "cadastre-parcelles-highlight-fill",
  "cadastre-parcelles-highlight",
];

export const CADASTRE_LAYER_IDS = [
  "cadastre-sections-line",
  "cadastre-sections-label",
  "cadastre-parcelles-fill",
  "cadastre-parcelles-line",
  "cadastre-parcelles-highlight-fill",
  "cadastre-parcelles-highlight",
  "cadastre-batiments-fill",
  "cadastre-parcelles-label",
];

/**
 * Construit l'URL paramétrée des tuiles vectorielles locales Sitadel.
 * @param {string} [tileQuery=""]
 * @returns {string}
 */
export function buildPermitTileUrl(tileQuery = "") {
  const origin =
    typeof window !== "undefined" && window.location?.origin ? window.location.origin : "";
  const cleanQuery = String(tileQuery || "").replace(/^\?/, "");
  return `${origin}/api/map/tiles/{z}/{x}/{y}.pbf?${cleanQuery}`;
}

/**
 * Construit l'objet Style MapLibre GL JS v8 complet.
 * @param {string} [initialTileQuery=""]
 * @param {"dataset"|"nature"|"nature_code"|"etat"|"etat_code"} [colorMode="dataset"]
 * @returns {Object}
 */
export function buildSitadelMapStyle(initialTileQuery = "", colorMode = "dataset") {
  return {
    version: 8,
    name: "Sitadel Explorer",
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
        promoteId: { departements: "code", communes: "code" },
      },
      cadastre: {
        type: "vector",
        url: "https://openmaptiles.geo.data.gouv.fr/data/cadastre.json",
        promoteId: { parcelles: "id", sections: "id" },
      },
      [PERMIT_SOURCE_ID]: {
        type: "vector",
        tiles: [buildPermitTileUrl(initialTileQuery)],
        minzoom: 0,
        maxzoom: 16,
      },
      [PERMIT_SELECTED_SOURCE_ID]: {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      },
    },
    layers: [
      {
        id: "bg",
        type: "background",
        paint: {
          "background-color": "#f4f6f9",
        },
      },
      {
        id: "landuse-residential",
        type: "fill",
        source: "openmaptiles",
        "source-layer": "landuse",
        minzoom: 9,
        filter: [
          "in",
          ["get", "class"],
          ["literal", ["residential", "suburb", "neighbourhood"]],
        ],
        paint: {
          "fill-color": "#eceff4",
          "fill-opacity": 0.65,
        },
      },
      {
        id: "landuse-industrial-commercial",
        type: "fill",
        source: "openmaptiles",
        "source-layer": "landuse",
        minzoom: 10,
        filter: [
          "in",
          ["get", "class"],
          ["literal", ["industrial", "commercial", "retail"]],
        ],
        paint: {
          "fill-color": "#e9edf2",
          "fill-opacity": 0.7,
        },
      },
      {
        id: "park",
        type: "fill",
        source: "openmaptiles",
        "source-layer": "park",
        minzoom: 7,
        paint: {
          "fill-color": "#e2efe3",
          "fill-opacity": 0.7,
        },
      },
      {
        id: "water",
        type: "fill",
        source: "openmaptiles",
        "source-layer": "water",
        paint: {
          "fill-color": "#d4e6f6",
        },
      },
      {
        id: "waterway",
        type: "line",
        source: "openmaptiles",
        "source-layer": "waterway",
        minzoom: 8,
        paint: {
          "line-color": "#bcdaf2",
          "line-width": ["interpolate", ["linear"], ["zoom"], 8, 0.6, 14, 2.2],
        },
      },
      {
        id: "building",
        type: "fill",
        source: "openmaptiles",
        "source-layer": "building",
        minzoom: 15,
        paint: {
          "fill-color": "#e2e8f0",
          "fill-opacity": 0.75,
          "fill-outline-color": "#cbd5e1",
        },
      },
      {
        id: "transportation-minor-casing",
        type: "line",
        source: "openmaptiles",
        "source-layer": "transportation",
        minzoom: 12,
        filter: [
          "in",
          ["get", "class"],
          ["literal", ["minor", "service", "track", "street"]],
        ],
        layout: {
          "line-cap": "round",
          "line-join": "round",
        },
        paint: {
          "line-color": "#dfe5ed",
          "line-width": ["interpolate", ["linear"], ["zoom"], 12, 1.4, 16, 5.2],
        },
      },
      {
        id: "transportation-minor",
        type: "line",
        source: "openmaptiles",
        "source-layer": "transportation",
        minzoom: 12,
        filter: [
          "in",
          ["get", "class"],
          ["literal", ["minor", "service", "track", "street"]],
        ],
        layout: {
          "line-cap": "round",
          "line-join": "round",
        },
        paint: {
          "line-color": "#ffffff",
          "line-width": ["interpolate", ["linear"], ["zoom"], 12, 0.8, 16, 3.8],
        },
      },
      {
        id: "transportation-secondary",
        type: "line",
        source: "openmaptiles",
        "source-layer": "transportation",
        minzoom: 8,
        filter: ["in", ["get", "class"], ["literal", ["secondary", "tertiary"]]],
        layout: {
          "line-cap": "round",
          "line-join": "round",
        },
        paint: {
          "line-color": "#ffffff",
          "line-width": ["interpolate", ["linear"], ["zoom"], 8, 0.7, 14, 3.5, 17, 6.5],
        },
      },
      {
        id: "transportation-primary",
        type: "line",
        source: "openmaptiles",
        "source-layer": "transportation",
        minzoom: 6,
        filter: ["in", ["get", "class"], ["literal", ["primary", "trunk"]]],
        layout: {
          "line-cap": "round",
          "line-join": "round",
        },
        paint: {
          "line-color": "#fde68a",
          "line-width": ["interpolate", ["linear"], ["zoom"], 6, 0.8, 12, 2.5, 16, 6],
        },
      },
      {
        id: "transportation-motorway",
        type: "line",
        source: "openmaptiles",
        "source-layer": "transportation",
        minzoom: 5,
        filter: ["==", ["get", "class"], "motorway"],
        layout: {
          "line-cap": "round",
          "line-join": "round",
        },
        paint: {
          "line-color": "#fdba74",
          "line-width": ["interpolate", ["linear"], ["zoom"], 5, 1, 12, 3, 16, 7],
        },
      },
      {
        id: "boundary-country",
        type: "line",
        source: "openmaptiles",
        "source-layer": "boundary",
        filter: [
          "all",
          ["==", ["get", "admin_level"], 2],
          ["!=", ["get", "maritime"], 1],
        ],
        paint: {
          "line-color": "#64748b",
          "line-width": 1.4,
          "line-dasharray": [4, 2],
        },
      },
      {
        id: "ortho-layer",
        type: "raster",
        source: "raster-tiles",
        layout: {
          visibility: "none",
        },
        paint: {
          "raster-opacity": 1,
        },
      },
      {
        id: "departements-choropleth-fill",
        type: "fill",
        source: "decoupage-administratif",
        "source-layer": "departements",
        maxzoom: 8.5,
        paint: {
          "fill-color": ["coalesce", ["feature-state", "fillColor"], "rgba(0,0,0,0)"],
          "fill-opacity": 0.42,
        },
      },
      {
        id: "departements-line",
        type: "line",
        source: "decoupage-administratif",
        "source-layer": "departements",
        paint: {
          "line-color": "#64748b",
          "line-width": 1,
        },
      },
      {
        id: "communes-choropleth-fill",
        type: "fill",
        source: "decoupage-administratif",
        "source-layer": "communes",
        minzoom: 8,
        maxzoom: 13,
        paint: {
          "fill-color": ["coalesce", ["feature-state", "fillColor"], "rgba(0,0,0,0)"],
          "fill-opacity": 0.42,
        },
      },
      {
        id: "communes-line",
        type: "line",
        source: "decoupage-administratif",
        "source-layer": "communes",
        minzoom: 8.5,
        paint: {
          "line-color": "#94a3b8",
          "line-width": 0.7,
        },
      },
      {
        id: "cadastre-sections-line",
        type: "line",
        source: "cadastre",
        "source-layer": "sections",
        minzoom: 12.5,
        maxzoom: 15.5,
        paint: {
          "line-color": "#d97706",
          "line-width": 1.2,
          "line-opacity": 0.65,
          "line-dasharray": [3, 2],
        },
      },
      {
        id: "cadastre-sections-label",
        type: "symbol",
        source: "cadastre",
        "source-layer": "sections",
        minzoom: 12.5,
        maxzoom: 15.5,
        layout: {
          "text-field": ["get", "code"],
          "text-font": ["Noto Sans Bold"],
          "text-size": 12,
        },
        paint: {
          "text-color": "#92400e",
          "text-halo-color": "rgba(255, 255, 255, 0.92)",
          "text-halo-width": 1.5,
        },
      },
      {
        id: "cadastre-parcelles-fill",
        type: "fill",
        source: "cadastre",
        "source-layer": "parcelles",
        minzoom: 14,
        paint: {
          "fill-color": "#f59e0b",
          "fill-opacity": 0.04,
        },
      },
      {
        id: "cadastre-parcelles-line",
        type: "line",
        source: "cadastre",
        "source-layer": "parcelles",
        minzoom: 14,
        paint: {
          "line-color": "#d97706",
          "line-width": ["interpolate", ["linear"], ["zoom"], 14, 0.5, 17, 1.1],
          "line-opacity": 0.65,
        },
      },
      {
        id: "cadastre-parcelles-highlight-fill",
        type: "fill",
        source: "cadastre",
        "source-layer": "parcelles",
        minzoom: 14,
        filter: ["==", ["get", "id"], ""],
        paint: {
          "fill-color": "#e11953",
          "fill-opacity": 0.18,
        },
      },
      {
        id: "cadastre-parcelles-highlight",
        type: "line",
        source: "cadastre",
        "source-layer": "parcelles",
        minzoom: 14,
        filter: ["==", ["get", "id"], ""],
        paint: {
          "line-color": "#e11953",
          "line-width": 2.5,
        },
      },
      {
        id: "cadastre-batiments-fill",
        type: "fill",
        source: "cadastre",
        "source-layer": "batiments",
        minzoom: 16,
        paint: {
          "fill-color": "#64748b",
          "fill-opacity": 0.22,
          "fill-outline-color": "#475569",
        },
      },
      {
        id: "cadastre-parcelles-label",
        type: "symbol",
        source: "cadastre",
        "source-layer": "parcelles",
        minzoom: 16,
        layout: {
          "text-field": ["get", "numero"],
          "text-font": ["Noto Sans Regular"],
          "text-size": 10,
          "text-allow-overlap": false,
        },
        paint: {
          "text-color": "#78350f",
          "text-halo-color": "rgba(255, 255, 255, 0.9)",
          "text-halo-width": 1.2,
        },
      },
      {
        id: "transportation-name",
        type: "symbol",
        source: "openmaptiles",
        "source-layer": "transportation_name",
        minzoom: 13,
        layout: {
          "symbol-placement": "line",
          "text-field": [
            "coalesce",
            ["get", "name:fr"],
            ["get", "name:latin"],
            ["get", "name"],
          ],
          "text-font": ["Noto Sans Regular"],
          "text-size": ["interpolate", ["linear"], ["zoom"], 13, 10, 17, 12.5],
          "text-max-angle": 30,
        },
        paint: {
          "text-color": "#334155",
          "text-halo-color": "rgba(255, 255, 255, 0.92)",
          "text-halo-width": 1.6,
        },
      },
      {
        id: "place-neighborhoods",
        type: "symbol",
        source: "openmaptiles",
        "source-layer": "place",
        minzoom: 11,
        filter: [
          "in",
          ["get", "class"],
          ["literal", ["suburb", "neighbourhood", "village", "hamlet"]],
        ],
        layout: {
          "text-field": [
            "coalesce",
            ["get", "name:fr"],
            ["get", "name:latin"],
            ["get", "name"],
          ],
          "text-font": ["Noto Sans Bold"],
          "text-size": ["interpolate", ["linear"], ["zoom"], 11, 10.5, 15, 13],
        },
        paint: {
          "text-color": "#1e293b",
          "text-halo-color": "rgba(255, 255, 255, 0.94)",
          "text-halo-width": 1.8,
        },
      },
      {
        id: "place-cities",
        type: "symbol",
        source: "openmaptiles",
        "source-layer": "place",
        minzoom: 5,
        filter: ["in", ["get", "class"], ["literal", ["city", "town"]]],
        layout: {
          "text-field": [
            "coalesce",
            ["get", "name:fr"],
            ["get", "name:latin"],
            ["get", "name"],
          ],
          "text-font": ["Noto Sans Bold"],
          "text-size": ["interpolate", ["linear"], ["zoom"], 5, 10.5, 10, 12.5, 14, 15],
        },
        paint: {
          "text-color": "#0f172a",
          "text-halo-color": "rgba(255, 255, 255, 0.95)",
          "text-halo-width": 2,
        },
      },
      ...buildPermitLayers(colorMode),
    ],
  };
}
