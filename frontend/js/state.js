/**
 * Gestion centralisée de l'état de recherche, de la synchronisation URL et des préférences d'affichage.
 */

export const ALL_DATASETS = ["logements", "locaux", "amenager", "demolir"];

export const VALID_Q_MODES = ["auto", "permit_id", "applicant", "address", "siren"];
export const VALID_LOC_KINDS = ["region", "departement", "commune", "postal_code"];
export const VALID_SORT_KEYS = [
  "-auth_date",
  "auth_date",
  "-surface",
  "surface",
  "-logements",
  "logements",
  "-terrain",
  "commune",
  "-commune",
  "permit_id",
  "-permit_id",
  "etat",
  "-etat",
];
export const VALID_GROUP_BY = [
  "none",
  "dataset",
  "etat",
  "departement",
  "commune",
  "year",
  "nature",
];

export function createDefaultFilters() {
  return {
    datasets: ["logements"],
    q: "",
    qMode: "auto",
    locations: [], // [{ kind: 'region'|'departement'|'commune'|'postal_code', code, label }]
    years: [],
    months: [],
    dateFrom: "",
    dateTo: "",
    etats: [],
    typeDau: [],
    natureProjet: [],
    destinationPrincipale: [],
    zoneOp: [],
    recArchi: null, // null | true | false
    agrivoltaique: null, // null | 1 | 0
    minLogements: "",
    maxLogements: "",
    minSurface: "",
    maxSurface: "",
    minTerrain: "",
    maxTerrain: "",
    adv: {}, // { COL_NAME: { op, value, min, max } }
    sortBy: "-auth_date",
    page: 1,
    pageSize: 20,
  };
}

export const store = {
  metadata: null,
  filters: createDefaultFilters(),
  viewMode: "cards", // 'cards' | 'rows'
  sidebarCollapsed: false,
  groupBy: "none",
  showEmptyFields: false,
  searchResult: null,
  histograms: null,
  companiesBySiren: {},
  loadingSearch: false,
  loadingHistograms: false,
  activeDetailIndex: -1,
};

export function serializeApiQuery(filters = store.filters, { includePagination = true } = {}) {
  const sp = new URLSearchParams();
  if (filters.datasets.length === 4) {
    sp.set("datasets", "all");
  } else {
    sp.set("datasets", filters.datasets.join(","));
  }

  if (filters.q) {
    sp.set("q", filters.q);
    if (filters.qMode && filters.qMode !== "auto") {
      sp.set("q_mode", filters.qMode);
    }
  }

  const regs = filters.locations.filter((l) => l.kind === "region").map((l) => l.code);
  const deps = filters.locations.filter((l) => l.kind === "departement").map((l) => l.code);
  const comms = filters.locations.filter((l) => l.kind === "commune").map((l) => l.code);
  const postals = filters.locations.filter((l) => l.kind === "postal_code").map((l) => l.code);

  if (regs.length) sp.set("reg_codes", regs.join(","));
  if (deps.length) sp.set("dep_codes", deps.join(","));
  if (comms.length) sp.set("comm_codes", comms.join(","));
  if (postals.length) sp.set("postal_code", postals[0]);

  if (filters.years.length) sp.set("years", filters.years.join(","));
  if (filters.months.length) sp.set("months", filters.months.join(","));
  if (filters.dateFrom) sp.set("date_from", filters.dateFrom);
  if (filters.dateTo) sp.set("date_to", filters.dateTo);

  if (filters.etats.length) sp.set("etats", filters.etats.join(","));
  if (filters.typeDau.length) sp.set("type_dau", filters.typeDau.join(","));
  if (filters.natureProjet.length) sp.set("nature_projet", filters.natureProjet.join(","));
  if (filters.destinationPrincipale.length) {
    sp.set("destination_principale", filters.destinationPrincipale.join(","));
  }
  if (filters.zoneOp.length) sp.set("zone_op", filters.zoneOp.join(","));
  if (filters.recArchi !== null) sp.set("rec_archi", String(filters.recArchi));
  if (filters.agrivoltaique !== null) sp.set("agrivoltaique", String(filters.agrivoltaique));

  if (filters.minLogements !== "") sp.set("min_logements", filters.minLogements);
  if (filters.maxLogements !== "") sp.set("max_logements", filters.maxLogements);
  if (filters.minSurface !== "") sp.set("min_surface", filters.minSurface);
  if (filters.maxSurface !== "") sp.set("max_surface", filters.maxSurface);
  if (filters.minTerrain !== "") sp.set("min_terrain", filters.minTerrain);
  if (filters.maxTerrain !== "") sp.set("max_terrain", filters.maxTerrain);

  if (filters.adv && Object.keys(filters.adv).length > 0) {
    sp.set("adv", JSON.stringify(filters.adv));
  }

  if (includePagination) {
    sp.set("sort_by", filters.sortBy);
    sp.set("page", String(filters.page));
    sp.set("page_size", String(filters.pageSize));
  }
  return sp.toString();
}

export function syncUrlWithState() {
  if (typeof window === "undefined") return;
  const qs = serializeApiQuery(store.filters, { includePagination: true });
  const sp = new URLSearchParams(qs);
  if (store.viewMode !== "cards") sp.set("view", store.viewMode);
  if (store.groupBy !== "none") sp.set("group", store.groupBy);
  if (store.filters.locations.length) {
    sp.set("loc_labels", JSON.stringify(store.filters.locations));
  }
  const nextUrl = `${window.location.pathname}?${sp.toString()}`;
  window.history.replaceState(null, "", nextUrl);
}

export function hydrateStateFromUrl(
  searchString = typeof window !== "undefined" ? window.location.search : ""
) {
  const sp = new URLSearchParams(searchString);
  const f = createDefaultFilters();

  const ds = sp.get("datasets");
  if (ds === "all") {
    f.datasets = [...ALL_DATASETS];
  } else if (ds) {
    const valid = ds.split(",").filter((d) => ALL_DATASETS.includes(d));
    if (valid.length) f.datasets = [...new Set(valid)];
  }

  f.q = (sp.get("q") || "").trim();
  const rawQMode = sp.get("q_mode") || "auto";
  f.qMode = VALID_Q_MODES.includes(rawQMode) ? rawQMode : "auto";

  const locLabelsRaw = sp.get("loc_labels");
  if (locLabelsRaw) {
    try {
      const parsed = JSON.parse(locLabelsRaw);
      if (Array.isArray(parsed)) {
        const seenLoc = new Set();
        for (const item of parsed) {
          if (
            item &&
            typeof item === "object" &&
            !Array.isArray(item) &&
            VALID_LOC_KINDS.includes(item.kind) &&
            typeof item.code === "string" &&
            item.code.trim() !== ""
          ) {
            const code = item.code.trim();
            const key = `${item.kind}:${code}`;
            if (seenLoc.has(key)) continue;
            seenLoc.add(key);
            f.locations.push({
              kind: item.kind,
              code,
              label: typeof item.label === "string" && item.label.trim() ? item.label : code,
            });
          }
        }
      }
    } catch {
      // Ignorer un JSON corrompu dans l'URL
    }
  } else {
    const pushCodes = (param, kind, prefix) => {
      const val = sp.get(param);
      if (!val) return;
      for (const c of val.split(",").map((x) => x.trim()).filter(Boolean)) {
        f.locations.push({ kind, code: c, label: `${prefix} ${c}` });
      }
    };
    pushCodes("reg_codes", "region", "Région");
    pushCodes("dep_codes", "departement", "Dép.");
    pushCodes("comm_codes", "commune", "Commune");
    if (sp.get("postal_code")) {
      const pc = sp.get("postal_code").trim();
      if (pc) f.locations.push({ kind: "postal_code", code: pc, label: `CP ${pc}` });
    }
  }

  const parseNums = (key) =>
    (sp.get(key) || "")
      .split(",")
      .map((x) => Number(x))
      .filter((n) => Number.isInteger(n) && n > 0);

  if (sp.get("years")) {
    f.years = [...new Set(parseNums("years").filter((y) => y >= 2013 && y <= 2026))].sort(
      (a, b) => a - b
    );
  }
  if (sp.get("months")) {
    f.months = [
      ...new Set(
        sp
          .get("months")
          .split(",")
          .map((m) => m.trim().padStart(2, "0"))
          .filter((m) => /^(0[1-9]|1[0-2])$/.test(m))
      ),
    ].sort();
  }
  f.dateFrom = /^\d{4}-\d{2}-\d{2}$/.test(sp.get("date_from") || "") ? sp.get("date_from") : "";
  f.dateTo = /^\d{4}-\d{2}-\d{2}$/.test(sp.get("date_to") || "") ? sp.get("date_to") : "";

  if (sp.get("etats")) f.etats = [...new Set(parseNums("etats"))];
  if (sp.get("type_dau")) {
    f.typeDau = [
      ...new Set(
        sp
          .get("type_dau")
          .split(",")
          .map((t) => t.trim().toUpperCase())
          .filter(Boolean)
      ),
    ];
  }
  if (sp.get("nature_projet")) f.natureProjet = [...new Set(parseNums("nature_projet"))];
  if (sp.get("destination_principale")) {
    f.destinationPrincipale = [...new Set(parseNums("destination_principale"))];
  }
  if (sp.get("zone_op")) f.zoneOp = [...new Set(parseNums("zone_op"))];

  if (sp.get("rec_archi") === "true") f.recArchi = true;
  else if (sp.get("rec_archi") === "false") f.recArchi = false;

  if (sp.get("agrivoltaique") === "1") f.agrivoltaique = 1;
  else if (sp.get("agrivoltaique") === "0") f.agrivoltaique = 0;

  f.minLogements = sp.get("min_logements") || "";
  f.maxLogements = sp.get("max_logements") || "";
  f.minSurface = sp.get("min_surface") || "";
  f.maxSurface = sp.get("max_surface") || "";
  f.minTerrain = sp.get("min_terrain") || "";
  f.maxTerrain = sp.get("max_terrain") || "";

  if (sp.get("adv")) {
    try {
      const parsed = JSON.parse(sp.get("adv"));
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        const cleanAdv = {};
        for (const [colName, val] of Object.entries(parsed)) {
          if (val && typeof val === "object" && !Array.isArray(val) && colName.trim() !== "") {
            cleanAdv[colName] = val;
          }
        }
        f.adv = cleanAdv;
      }
    } catch {
      // Ignorer
    }
  }

  const rawSort = sp.get("sort_by") || "-auth_date";
  f.sortBy = VALID_SORT_KEYS.includes(rawSort) ? rawSort : "-auth_date";

  const rawPage = Number(sp.get("page"));
  f.page = Number.isInteger(rawPage) && rawPage >= 1 ? Math.min(rawPage, 5000) : 1;

  const ps = Number(sp.get("page_size")) || 20;
  f.pageSize = [10, 20, 50, 100].includes(ps) ? ps : 20;

  const rawGroup = sp.get("group") || "none";
  store.filters = f;
  store.viewMode = sp.get("view") === "rows" ? "rows" : "cards";
  store.groupBy = VALID_GROUP_BY.includes(rawGroup) ? rawGroup : "none";
}

export function buildActiveFilterPills() {
  const f = store.filters;
  const pills = [];

  if (f.q) {
    pills.push({ id: "q", label: `Recherche : "${f.q}"`, clear: () => (f.q = "") });
  }
  for (const loc of f.locations) {
    pills.push({
      id: `loc:${loc.kind}:${loc.code}`,
      label: loc.label,
      clear: () => {
        f.locations = f.locations.filter((x) => !(x.kind === loc.kind && x.code === loc.code));
      },
    });
  }
  if (f.years.length) {
    pills.push({
      id: "years",
      label: `Années : ${f.years.join(", ")}`,
      clear: () => (f.years = []),
    });
  }
  if (f.months.length) {
    pills.push({
      id: "months",
      label: `Mois : ${f.months.join(", ")}`,
      clear: () => (f.months = []),
    });
  }
  if (f.dateFrom || f.dateTo) {
    pills.push({
      id: "dateRange",
      label: `Période : ${f.dateFrom || "…"} → ${f.dateTo || "…"}`,
      clear: () => {
        f.dateFrom = "";
        f.dateTo = "";
      },
    });
  }

  const facetLabelLookup = (groupKey, code) => {
    const grp = store.histograms?.facets?.find((g) => g.key === groupKey);
    const opt = grp?.options?.find((o) => String(o.value) === String(code));
    return opt?.label || String(code);
  };

  for (const code of f.etats) {
    pills.push({
      id: `etat:${code}`,
      label: `État : ${facetLabelLookup("etats", code)}`,
      clear: () => (f.etats = f.etats.filter((x) => x !== code)),
    });
  }
  for (const code of f.typeDau) {
    pills.push({
      id: `type:${code}`,
      label: `Type : ${code}`,
      clear: () => (f.typeDau = f.typeDau.filter((x) => x !== code)),
    });
  }
  for (const code of f.natureProjet) {
    pills.push({
      id: `nat:${code}`,
      label: `Nature : ${facetLabelLookup("nature_projet", code)}`,
      clear: () => (f.natureProjet = f.natureProjet.filter((x) => x !== code)),
    });
  }
  for (const code of f.destinationPrincipale) {
    pills.push({
      id: `dest:${code}`,
      label: `Dest. : ${facetLabelLookup("destination_principale", code)}`,
      clear: () => (f.destinationPrincipale = f.destinationPrincipale.filter((x) => x !== code)),
    });
  }
  for (const code of f.zoneOp) {
    pills.push({
      id: `zone:${code}`,
      label: `Zone : ${facetLabelLookup("zone_op", code)}`,
      clear: () => (f.zoneOp = f.zoneOp.filter((x) => x !== code)),
    });
  }
  if (f.recArchi !== null) {
    pills.push({
      id: "rec_archi",
      label: `Architecte : ${f.recArchi ? "Oui" : "Non"}`,
      clear: () => (f.recArchi = null),
    });
  }
  if (f.agrivoltaique !== null) {
    pills.push({
      id: "agri",
      label: `Photovoltaïque : ${f.agrivoltaique === 1 ? "Oui" : "Non"}`,
      clear: () => (f.agrivoltaique = null),
    });
  }
  if (f.minLogements !== "" || f.maxLogements !== "") {
    pills.push({
      id: "lgts",
      label: `Logements : ${f.minLogements || "0"} – ${f.maxLogements || "∞"}`,
      clear: () => {
        f.minLogements = "";
        f.maxLogements = "";
      },
    });
  }
  if (f.minSurface !== "" || f.maxSurface !== "") {
    pills.push({
      id: "surf",
      label: `Surface : ${f.minSurface || "0"} – ${f.maxSurface || "∞"} m²`,
      clear: () => {
        f.minSurface = "";
        f.maxSurface = "";
      },
    });
  }
  if (f.minTerrain !== "" || f.maxTerrain !== "") {
    pills.push({
      id: "terrain",
      label: `Terrain : ${f.minTerrain || "0"} – ${f.maxTerrain || "∞"} m²`,
      clear: () => {
        f.minTerrain = "";
        f.maxTerrain = "";
      },
    });
  }
  for (const [col, flt] of Object.entries(f.adv || {})) {
    const valTxt =
      flt.min !== undefined || flt.max !== undefined
        ? `${flt.min ?? "…"} → ${flt.max ?? "…"}`
        : `${flt.op}:${flt.value}`;
    pills.push({
      id: `adv:${col}`,
      label: `${col} (${valTxt})`,
      clear: () => {
        delete f.adv[col];
      },
    });
  }
  return pills;
}
