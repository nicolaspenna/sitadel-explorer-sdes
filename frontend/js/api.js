/**
 * Client HTTP vers le backend FastAPI Sitadel Explorer (/api/*).
 */

async function requestJson(url, options = {}) {
  const res = await fetch(url, options);
  if (!res.ok) {
    let msg = `Erreur HTTP ${res.status}`;
    try {
      const err = await res.json();
      msg = err.message || msg;
    } catch {
      // ignore parse failure
    }
    const error = new Error(msg);
    error.status = res.status;
    throw error;
  }
  return res.json();
}

export function fetchMetadata() {
  return requestJson("/api/metadata");
}

export function suggestLocations(q, signal) {
  const qs = new URLSearchParams({ q });
  return requestJson(`/api/locations/suggest?${qs.toString()}`, { signal });
}

export function fetchProjects(queryString, signal) {
  return requestJson(`/api/projects?${queryString}`, { signal });
}

export function fetchHistograms(queryString, signal) {
  return requestJson(`/api/projects/histograms?${queryString}`, { signal });
}

export function fetchProjectDetail(dataset, permitId, signal) {
  return requestJson(
    `/api/projects/${encodeURIComponent(dataset)}/${encodeURIComponent(permitId)}`,
    { signal }
  );
}

export function fetchCompaniesBatch(sirens, signal) {
  const qs = new URLSearchParams({ sirens: sirens.join(",") });
  return requestJson(`/api/companies/batch?${qs.toString()}`, { signal });
}

export function fetchCompanyGovernance(siren, signal) {
  return requestJson(`/api/companies/${encodeURIComponent(siren)}`, { signal });
}

export function fetchUpdatesStatus(refresh = false, signal) {
  const qs = new URLSearchParams({ refresh: refresh ? "true" : "false" });
  return requestJson(`/api/updates/status?${qs.toString()}`, { signal });
}

export function triggerUpdatesSync(millesime = null, prevMillesime = null) {
  const body = {};
  if (millesime) body.millesime = millesime;
  if (prevMillesime) body.prev_millesime = prevMillesime;
  return requestJson("/api/updates/sync", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function fetchUpdatesSummary(millesime = null, signal) {
  const qs = new URLSearchParams();
  if (millesime) qs.set("millesime", millesime);
  return requestJson(`/api/updates/summary?${qs.toString()}`, { signal });
}

export function fetchUpdatesProjects(queryString, signal) {
  return requestJson(`/api/updates/projects?${queryString}`, { signal });
}

export function fetchUpdateProjectDetail(millesime, dataset, permitId, signal) {
  return requestJson(
    `/api/updates/projects/${encodeURIComponent(millesime)}/${encodeURIComponent(dataset)}/${encodeURIComponent(permitId)}`,
    { signal }
  );
}

export function fetchMapStatus(signal) {
  return requestJson("/api/map/status", { signal });
}

export function fetchMapStats(queryString, signal) {
  return requestJson(`/api/map/stats?${queryString}`, { signal });
}

export function fetchMapChoropleth(queryString, signal) {
  return requestJson(`/api/map/choropleth?${queryString}`, { signal });
}

export function fetchMapInspect(queryString, signal) {
  return requestJson(`/api/map/inspect?${queryString}`, { signal });
}

export function fetchMapGeoSuggest(q, signal) {
  const qs = new URLSearchParams({ q });
  return requestJson(`/api/map/search-geo?${qs.toString()}`, { signal });
}

export function triggerMapHydrate(queryString, maxRows = 2500, bbox = null) {
  const sp = new URLSearchParams(queryString);
  sp.set("max_rows", String(maxRows));
  if (Array.isArray(bbox) && bbox.length === 4 && bbox.every((v) => Number.isFinite(Number(v)))) {
    sp.set("bbox", bbox.map((v) => Number(v).toFixed(5)).join(","));
  }
  return requestJson(`/api/map/hydrate?${sp.toString()}`, { method: "POST" });
}

export function triggerMapCommuneUpgrade(commCode) {
  return requestJson(`/api/map/upgrade-commune/${encodeURIComponent(commCode)}`, {
    method: "POST",
  });
}

export function fetchParcelOwners(
  { parcelId = null, commCode = null, section = null, numero = null, parcels = null, applicantSiren = null } = {},
  signal
) {
  const qs = new URLSearchParams();
  if (Array.isArray(parcels) && parcels.length > 0) {
    qs.set("parcels", parcels.join(","));
  } else if (parcelId) {
    qs.set("parcel_id", parcelId);
  } else if (commCode && section && numero) {
    qs.set("comm_code", commCode);
    qs.set("section", section);
    qs.set("numero", String(numero));
  }
  if (applicantSiren) {
    qs.set("applicant_siren", applicantSiren);
  }
  return requestJson(`/api/parcels/owners?${qs.toString()}`, { signal });
}

export function fetchPatrimoineCommune(commCode, queryString = "", signal) {
  const suffix = queryString ? `?${queryString}` : "";
  return requestJson(`/api/patrimoine/commune/${encodeURIComponent(commCode)}${suffix}`, { signal });
}

export function fetchPatrimoineCompanies(queryString, signal) {
  return requestJson(`/api/patrimoine/companies?${queryString}`, { signal });
}

export function fetchPatrimoineParcel(parcelId, queryString = "", signal) {
  const suffix = queryString ? `?${queryString}` : "";
  return requestJson(`/api/patrimoine/parcel/${encodeURIComponent(parcelId)}${suffix}`, { signal });
}

export function fetchPatrimoineSearch(q, signal) {
  const qs = new URLSearchParams({ q });
  return requestJson(`/api/patrimoine/search?${qs.toString()}`, { signal });
}

export function fetchParisRecentPermits(queryString = "", signal) {
  const suffix = queryString ? `?${queryString}` : "";
  return requestJson(`/api/paris/recent${suffix}`, { signal });
}

export function scanParisTargets(parcels, signal) {
  return requestJson("/api/paris/scan-targets", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ parcels }),
    signal,
  });
}
