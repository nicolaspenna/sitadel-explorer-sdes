/**
 * Constantes visuelles et constructeurs de couches MapLibre GL JS pour Sitadel Explorer.
 */

export const DATASET_COLORS = {
  logements: "#2563eb",
  locaux: "#0f766e",
  amenager: "#b45309",
  demolir: "#be123c",
};

export const NATURE_COLORS = {
  1: "#2563eb",
  2: "#ea580c",
  fallback: "#64748b",
};

export const ETAT_COLORS = {
  2: "#2563eb",
  5: "#059669",
  6: "#7c3aed",
  4: "#dc2626",
  fallback: "#64748b",
};

export const PERMIT_SOURCE_ID = "sitadel-permits";
export const PERMIT_LAYER_ID = "sitadel-points-circle";
export const PERMIT_CLUSTER_BADGE_ID = "sitadel-points-count";
export const PERMIT_SELECTED_SOURCE_ID = "sitadel-selected-point";
export const PERMIT_SELECTED_LAYER_ID = "sitadel-points-selected";

/**
 * Construit l'expression MapLibre `["match", ...]` pour colorer les points Sitadel.
 * @param {"dataset"|"nature"|"nature_code"|"etat"|"etat_code"} [colorMode="dataset"]
 * @returns {Array}
 */
export function buildPointColorExpression(colorMode = "dataset") {
  if (colorMode === "nature" || colorMode === "nature_code") {
    return [
      "match",
      ["to-number", ["get", "nature_code"], 0],
      1,
      NATURE_COLORS[1],
      2,
      NATURE_COLORS[2],
      NATURE_COLORS.fallback,
    ];
  }

  if (colorMode === "etat" || colorMode === "etat_code") {
    return [
      "match",
      ["to-number", ["get", "etat_code"], 0],
      2,
      ETAT_COLORS[2],
      5,
      ETAT_COLORS[5],
      6,
      ETAT_COLORS[6],
      4,
      ETAT_COLORS[4],
      ETAT_COLORS.fallback,
    ];
  }

  return [
    "match",
    ["coalesce", ["get", "dataset"], ""],
    "logements",
    DATASET_COLORS.logements,
    "locaux",
    DATASET_COLORS.locaux,
    "amenager",
    DATASET_COLORS.amenager,
    "demolir",
    DATASET_COLORS.demolir,
    "#64748b",
  ];
}

/**
 * Retourne les 3 couches MapLibre des permis Sitadel (cercles, badges de densité, sélection).
 * @param {"dataset"|"nature"|"nature_code"|"etat"|"etat_code"} [colorMode="dataset"]
 * @returns {Array<Object>}
 */
export function buildPermitLayers(colorMode = "dataset") {
  return [
    {
      id: PERMIT_LAYER_ID,
      type: "circle",
      source: PERMIT_SOURCE_ID,
      "source-layer": "permits",
      paint: {
        "circle-color": buildPointColorExpression(colorMode),
        "circle-radius": [
          "interpolate",
          ["linear"],
          ["zoom"],
          5,
          ["case", [">", ["coalesce", ["get", "cnt"], 1], 1], 4.5, 3],
          10,
          ["case", [">", ["coalesce", ["get", "cnt"], 1], 1], 6.5, 4.5],
          14,
          6.5,
          17,
          8,
        ],
        "circle-stroke-color": "#ffffff",
        "circle-stroke-width": 1.2,
        "circle-opacity": 0.88,
      },
    },
    {
      id: PERMIT_CLUSTER_BADGE_ID,
      type: "symbol",
      source: PERMIT_SOURCE_ID,
      "source-layer": "permits",
      filter: [">", ["coalesce", ["get", "cnt"], 1], 1],
      maxzoom: 13,
      layout: {
        "text-field": ["to-string", ["get", "cnt"]],
        "text-font": ["Noto Sans Bold"],
        "text-size": 10,
        "text-allow-overlap": false,
      },
      paint: {
        "text-color": "#ffffff",
        "text-halo-color": "rgba(15, 23, 42, 0.35)",
        "text-halo-width": 0.75,
      },
    },
    {
      id: PERMIT_SELECTED_LAYER_ID,
      type: "circle",
      source: PERMIT_SELECTED_SOURCE_ID,
      paint: {
        "circle-color": "#e11953",
        "circle-radius": 11,
        "circle-stroke-width": 2.5,
        "circle-stroke-color": "#ffffff",
        "circle-opacity": 0.35,
      },
    },
  ];
}
