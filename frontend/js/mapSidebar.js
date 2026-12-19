/**
 * Rendu du panneau latéral gauche de la carte (synthèse territoriale & inspection point/parcelle).
 */

import { hydratePageCompanies } from "./companyHydrator.js";
import { renderCompactParcelOwnersHtml } from "./detailSections.js";
import {
  buildQuickCompanyUrls,
  copyToClipboard,
  escapeHtml,
  extractSiren,
  formatDateFr,
  formatIntFr,
  formatSiren,
} from "./formatters.js";
import { renderEtatBarChart, renderMonthlyLineChart } from "./mapCharts.js";
import {
  buildGovernancePreviewInner,
  formatPrimaryKpi,
  formatSecondaryKpi,
} from "./resultsCards.js";
import { store } from "./state.js";

const DATASET_META = {
  logements: { label: "Logements", accent: "#2563eb" },
  locaux: { label: "Locaux", accent: "#0f766e" },
  amenager: { label: "Aménagement", accent: "#b45309" },
  demolir: { label: "Démolition", accent: "#be123c" },
};

const PRECISION_SHORT = {
  parcel: "Parcelle",
  address: "Adresse BAN",
  commune: "Approximatif commune",
};

function inferDepCodeFromComm(commCode) {
  const c = String(commCode || "").trim().toUpperCase();
  if (c.length < 2) return "";
  if (c.startsWith("97") || c.startsWith("98")) return c.slice(0, 3);
  return c.slice(0, 2);
}

function resolveDepartementLabel(depCode) {
  const deps = store.metadata?.referentiels?.departements;
  if (Array.isArray(deps)) {
    const match = deps.find((d) => String(d.code).toUpperCase() === String(depCode).toUpperCase());
    if (match) return `${match.name} (${match.code})`;
  }
  return `Département ${depCode}`;
}

function buildTerritoryBreadcrumbs(level, code, label) {
  const crumbs = [{ level: "france", code: null, label: "France" }];
  if (level === "region" && code) {
    crumbs.push({ level: "region", code, label: label || `Région ${code}` });
  } else if (level === "departement" && code) {
    crumbs.push({ level: "departement", code, label: label || resolveDepartementLabel(code) });
  } else if (level === "commune" && code) {
    const depCode = inferDepCodeFromComm(code);
    if (depCode) {
      crumbs.push({
        level: "departement",
        code: depCode,
        label: resolveDepartementLabel(depCode),
      });
    }
    crumbs.push({ level: "commune", code, label: label || `Commune ${code}` });
  } else if (level === "parcelle" && code) {
    const commCode = String(code).slice(0, 5);
    const depCode = inferDepCodeFromComm(commCode);
    if (depCode) {
      crumbs.push({
        level: "departement",
        code: depCode,
        label: resolveDepartementLabel(depCode),
      });
    }
    if (commCode) {
      crumbs.push({ level: "commune", code: commCode, label: `Commune ${commCode}` });
    }
    crumbs.push({ level: "parcelle", code, label: label || `Parcelle ${code}` });
  }
  return crumbs;
}

function renderBreadcrumbHtml(crumbs) {
  return crumbs
    .map((c, idx) => {
      const isLast = idx === crumbs.length - 1;
      const sep = idx > 0 ? `<span class="map-bc-sep" aria-hidden="true">&rsaquo;</span>` : "";
      if (isLast) {
        return `${sep}<span class="map-bc-current">${escapeHtml(c.label)}</span>`;
      }
      return `${sep}<button type="button" class="map-bc-btn" data-bc-level="${escapeHtml(
        c.level
      )}" data-bc-code="${escapeHtml(c.code || "")}" data-bc-label="${escapeHtml(
        c.label
      )}">${escapeHtml(c.label)}</button>`;
    })
    .join("");
}

function bindBreadcrumbEvents(container, onClick) {
  if (!container || typeof onClick !== "function") return;
  container.querySelectorAll("[data-bc-level]").forEach((btn) => {
    btn.addEventListener("click", () => {
      onClick({
        level: btn.dataset.bcLevel || "france",
        code: btn.dataset.bcCode || null,
        label: btn.dataset.bcLabel || "France entière",
      });
    });
  });
}

export function refreshInspectGovernancePreviews(errorFallback = false) {
  const list = document.getElementById("map-inspect-list");
  if (!list) return;
  list.querySelectorAll("[data-gov-siren]").forEach((el) => {
    const siren = el.dataset.govSiren;
    if (!siren) return;
    if (errorFallback && !(siren in store.companiesBySiren)) {
      el.innerHTML = `<span class="gov-loading">Ouvrir la fiche pour consulter le RNE</span>`;
      return;
    }
    el.innerHTML = buildGovernancePreviewInner(siren);
  });
}

/**
 * Rendu du panneau gauche en mode Synthèse Territoriale (France / Région / Département / Commune).
 */
export function renderTerritorySidebar({
  level = "france",
  code = null,
  label = "France entière",
  stats = null,
  status = null,
  filterCount = 0,
  onBreadcrumbClick,
  onHydrateClick,
  onRefreshGovernance,
}) {
  const bcEl = document.getElementById("map-sidebar-breadcrumb");
  const titleEl = document.getElementById("map-sidebar-title");
  const subEl = document.getElementById("map-sidebar-subtitle");
  const bodyEl = document.getElementById("map-sidebar-body");

  const crumbs = buildTerritoryBreadcrumbs(level, code, label);
  if (bcEl) {
    bcEl.innerHTML = renderBreadcrumbHtml(crumbs);
    bindBreadcrumbEvents(bcEl, onBreadcrumbClick);
  }

  if (titleEl) {
    titleEl.textContent = label || "France entière";
  }

  const totalFiltered = Number(stats?.total ?? 0);
  const indexedTotal = Number(status?.total ?? 0);
  if (subEl) {
    const filterInfo =
      filterCount > 0 ? ` · ${filterCount} filtre${filterCount > 1 ? "s" : ""} actif${filterCount > 1 ? "s" : ""}` : "";
    subEl.textContent = `${formatIntFr(totalFiltered)} autorisation${
      totalFiltered > 1 ? "s" : ""
    } visible${totalFiltered > 1 ? "s" : ""}${filterInfo}`;
  }

  if (!bodyEl) return;

  const byPrec = stats?.by_precision || status?.by_precision || {};
  const byDs = stats?.by_dataset || {};
  const maxDsCount = Math.max(
    1,
    ...Object.keys(DATASET_META).map((k) => Number(byDs[k] || 0))
  );
  const dateSpan =
    status?.min_auth_date || status?.max_auth_date
      ? `Période indexée : ${formatDateFr(status.min_auth_date)} → ${formatDateFr(
          status.max_auth_date
        )}`
      : "Aucune autorisation géolocalisée dans la base locale";
  const isEmptyScope = indexedTotal === 0 || totalFiltered === 0;

  const dsRowsHtml = Object.entries(DATASET_META)
    .map(([dsKey, meta]) => {
      const cnt = Number(byDs[dsKey] || 0);
      const pct = totalFiltered > 0 ? Math.max(cnt > 0 ? 4 : 0, Math.round((cnt / maxDsCount) * 100)) : 0;
      return `
        <tr>
          <td>
            <span class="map-ds-name">
              <span class="ds-dot ds-dot--${dsKey}"></span>
              <span>${escapeHtml(meta.label)}</span>
            </span>
          </td>
          <td class="map-ds-bar-cell">
            <div class="map-ds-bar-track">
              <div class="map-ds-bar-fill" style="width: ${pct}%; background: ${meta.accent}"></div>
            </div>
          </td>
          <td class="map-ds-count">${formatIntFr(cnt)}</td>
        </tr>
      `;
    })
    .join("");

  bodyEl.innerHTML = `
    <div class="map-coverage-banner ${isEmptyScope ? "is-empty" : ""}">
      <div class="map-coverage-top">
        <span class="map-coverage-badge">
          ${indexedTotal > 0 ? `${formatIntFr(indexedTotal)} dossiers indexés` : "Index spatial vide"}
        </span>
      </div>
      <div class="map-coverage-meta">
        ${escapeHtml(dateSpan)}
        ${
          totalFiltered === 0
            ? "<br />Aucun dossier ne correspond aux critères dans l'index local : chargez les dossiers depuis l'API DiDo SDES."
            : ""
        }
      </div>
      <div class="map-coverage-precision">
        <span class="map-prec-chip">Parcelle : ${formatIntFr(byPrec.parcel || 0)}</span>
        <span class="map-prec-chip">Adresse BAN : ${formatIntFr(byPrec.address || 0)}</span>
        <span class="map-prec-chip">Commune : ${formatIntFr(byPrec.commune || 0)}</span>
      </div>
      <button type="button" id="btn-hydrate-banner" class="btn-pm btn-pm--primary map-btn-sm">
        Charger l'historique SDES (DiDo)
      </button>
    </div>

    <div class="map-kpi-grid" id="map-kpi-grid">
      <div class="map-kpi-card">
        <div class="map-kpi-head">
          <span class="map-kpi-lbl">Autorisations</span>
          <span class="map-help-wrap">
            <button type="button" class="map-help-btn" aria-label="Explication compteur autorisations">?</button>
            <span class="map-help-tip">Nombre total de dossiers indexés correspondant aux filtres actifs sur ce territoire.</span>
          </span>
        </div>
        <div class="map-kpi-val">${formatIntFr(totalFiltered)}</div>
        <div class="map-kpi-sub">${formatIntFr(stats?.companies_count ?? 0)} sociétés (SIREN)</div>
      </div>

      <div class="map-kpi-card">
        <div class="map-kpi-head">
          <span class="map-kpi-lbl">Volumes cumulés</span>
          <span class="map-help-wrap">
            <button type="button" class="map-help-btn" aria-label="Explication volumes cumulés">?</button>
            <span class="map-help-tip">Somme des logements créés (NB_LGT_TOT_CREES) et de la surface principale créée (habitation, locaux ou emprise).</span>
          </span>
        </div>
        <div class="map-kpi-val">${formatIntFr(stats?.sum_logements ?? 0)} lgts</div>
        <div class="map-kpi-sub">${formatIntFr(Math.round(stats?.sum_surface_m2 ?? 0))} m² créés</div>
      </div>
    </div>

    <div class="map-panel-card">
      <h2 class="map-panel-title">Répartition par fichier Sitadel</h2>
      <table class="map-ds-table" aria-label="Ventilation des 4 fichiers Sitadel">
        <tbody>${dsRowsHtml}</tbody>
      </table>
    </div>

    <div class="map-panel-card">
      <h2 class="map-panel-title">Évolution mensuelle</h2>
      <div class="map-chart-box">
        <canvas id="map-linechart" aria-label="Graphique mensuel des autorisations"></canvas>
      </div>
    </div>

    <div class="map-panel-card">
      <h2 class="map-panel-title">État d'avancement</h2>
      <div class="map-chart-box map-chart-box--bar">
        <canvas id="map-barchart" aria-label="Répartition par état d'avancement"></canvas>
      </div>
    </div>
  `;

  document.getElementById("btn-hydrate-banner")?.addEventListener("click", () => {
    if (typeof onHydrateClick === "function") onHydrateClick();
  });

  renderMonthlyLineChart("map-linechart", stats?.timeline_monthly || []);
  renderEtatBarChart("map-barchart", stats?.distribution_etat || []);

  if (typeof onRefreshGovernance === "function") {
    onRefreshGovernance();
  }
}

function buildPrecisionBadgeHtml(item) {
  const prec = String(item?.geo_precision || "commune");
  const shortLabel = PRECISION_SHORT[prec] || prec;
  const fullLabel = item?.geo_precision_label || shortLabel;
  const cls =
    prec === "parcel"
      ? "geo-prec-badge--parcel"
      : prec === "address"
      ? "geo-prec-badge--address"
      : "geo-prec-badge--commune";
  return `<span class="geo-prec-badge ${cls}" title="${escapeHtml(fullLabel)}">${escapeHtml(
    shortLabel
  )}</span>`;
}

function buildMapPermitCardHtml(item, idx) {
  const dsKey = item.dataset || "logements";
  const dsMeta = DATASET_META[dsKey] || DATASET_META.logements;
  const accent = item.accent_color || dsMeta.accent;
  const dsLabel = item.dataset_label || dsMeta.label;
  const k1 = formatPrimaryKpi(item);
  const k2 = formatSecondaryKpi(item);
  const locHeadline = item.localite
    ? `${item.localite}${item.postal_code ? ` (${item.postal_code})` : ""}`
    : `Commune ${item.comm_code || "—"}`;

  const rawSiren = extractSiren(item);
  const sirenFmt = formatSiren(rawSiren);
  const quickUrls = buildQuickCompanyUrls(item.applicant_name, rawSiren, item.applicant_localite);

  let companyHtml = "";
  if (item.is_anonymized_applicant || (!item.applicant_name && !rawSiren)) {
    companyHtml = `
      <div class="card-company-box is-anon">
        <span class="anon-pill">Particulier / Anonymisé (RGPD)</span>
      </div>
    `;
  } else {
    companyHtml = `
      <div class="card-company-box">
        <div class="card-company-top">
          <span class="card-company-name" title="${escapeHtml(item.applicant_name || "")}">
            ${escapeHtml(item.applicant_name || "Personne morale")}
          </span>
        </div>
        ${
          rawSiren
            ? `
          <div class="card-company-ids">
            <span class="siren-badge">SIREN ${escapeHtml(sirenFmt)}</span>
            <button type="button" class="btn-inline-mini" data-copy-text="${escapeHtml(
              rawSiren
            )}" title="Copier le SIREN">Copier</button>
            <a class="btn-inline-link" href="${escapeHtml(
              quickUrls.googleUrl
            )}" target="_blank" rel="noopener noreferrer">Google &#8599;</a>
            <a class="btn-inline-link btn-inline-link--li" href="${escapeHtml(
              quickUrls.linkedinUrl
            )}" target="_blank" rel="noopener noreferrer">LinkedIn &#8599;</a>
          </div>
          <div class="card-governance-preview" data-gov-siren="${escapeHtml(
            rawSiren
          )}">${buildGovernancePreviewInner(rawSiren)}</div>
        `
            : ""
        }
      </div>
    `;
  }

  return `
    <article class="map-permit-card" style="--card-accent: ${escapeHtml(accent)}">
      <div class="map-permit-head">
        <div class="card-badges">
          <span class="badge-ds" style="background:${escapeHtml(accent)}">${escapeHtml(
            dsLabel
          )}</span>
          ${item.permit_type ? `<span class="badge-type">${escapeHtml(item.permit_type)}</span>` : ""}
        </div>
        <span class="badge-status badge-status--${item.etat_code ?? 2}">${escapeHtml(
          item.etat_label || "Autorisé"
        )}</span>
      </div>

      <div class="map-permit-prec-row">
        ${buildPrecisionBadgeHtml(item)}
        ${item.parcel_id ? `<span class="map-parcel-chip">${escapeHtml(item.parcel_id)}</span>` : ""}
        ${
          item.distance_m !== undefined && item.distance_m !== null
            ? `<span class="map-parcel-chip">${formatIntFr(Math.round(item.distance_m))} m</span>`
            : ""
        }
      </div>

      <div>
        <div class="map-permit-loc">${escapeHtml(locHeadline)}</div>
        <div class="map-permit-addr">${escapeHtml(
          item.address_line || item.nature_label || "Adresse terrain non précisée"
        )}</div>
      </div>

      <div class="map-permit-metrics">
        <div>
          <span class="card-metric-val">${escapeHtml(k1.val)}</span>
          <span class="card-metric-lbl">${escapeHtml(k1.lbl)}</span>
        </div>
        <div>
          <span class="card-metric-val">${escapeHtml(k2.val)}</span>
          <span class="card-metric-lbl">${escapeHtml(k2.lbl)}</span>
        </div>
      </div>

      ${companyHtml}

      <div class="map-permit-foot">
        <span>Aut. ${escapeHtml(formatDateFr(item.auth_date))}</span>
        <span>${escapeHtml(item.permit_id || "")}</span>
      </div>

      <button type="button" class="btn-map-detail" data-open-inspect-idx="${idx}">
        Voir la fiche complète
      </button>
    </article>
  `;
}

/**
 * Rendu du panneau gauche en mode Inspection d'un point ou d'une parcelle cliquée.
 */
export function renderInspectSidebar({
  inspectResult = null,
  activeParcelId = null,
  metaContext = null,
  onBackToTerritory,
  onZoomCluster,
  onOpenDetail,
}) {
  const bcEl = document.getElementById("map-sidebar-breadcrumb");
  const titleEl = document.getElementById("map-sidebar-title");
  const subEl = document.getElementById("map-sidebar-subtitle");
  const bodyEl = document.getElementById("map-sidebar-body");

  const items = Array.isArray(inspectResult?.items) ? inspectResult.items : [];
  const total = Number(inspectResult?.total ?? items.length);
  const parcelLabel = activeParcelId || inspectResult?.parcel_id || items[0]?.parcel_id || null;
  const clusterCount = Number(metaContext?.cnt || 0);

  if (bcEl) {
    bcEl.innerHTML = `
      <button type="button" class="map-bc-btn" id="bc-back-territory">Territoire</button>
      <span class="map-bc-sep" aria-hidden="true">&rsaquo;</span>
      <span class="map-bc-current">${parcelLabel ? `Parcelle ${escapeHtml(parcelLabel)}` : "Point inspecté"}</span>
    `;
    document.getElementById("bc-back-territory")?.addEventListener("click", () => {
      if (typeof onBackToTerritory === "function") onBackToTerritory();
    });
  }

  if (titleEl) {
    if (parcelLabel) {
      titleEl.textContent = `Parcelle ${parcelLabel}`;
    } else if (items[0]?.localite) {
      titleEl.textContent = `Point · ${items[0].localite}`;
    } else {
      titleEl.textContent = "Point inspecté";
    }
  }

  if (subEl) {
    const clusterSuffix =
      clusterCount > total ? ` (groupe de ${formatIntFr(clusterCount)} sur la tuile)` : "";
    subEl.textContent = `${formatIntFr(total)} permis dans le filtre actif${clusterSuffix}`;
  }

  if (!bodyEl) return;

  const cadastreBanner = inspectResult?.comm_cadastre_upgraded
    ? `<div class="map-inspect-notice map-inspect-notice--cadastre">
        Cadastre Etalab téléchargé : les permis de la commune ont été repositionnés sur leurs centroïdes parcellaires.
       </div>`
    : "";

  const clusterBanner =
    clusterCount > 1
      ? `<div class="map-inspect-notice">
          Ce marqueur agrège <strong>${formatIntFr(clusterCount)}</strong> autorisation${
          clusterCount > 1 ? "s" : ""
        } à ce niveau de zoom. Zoomez pour séparer chaque parcelle.
         </div>`
      : "";

  const cardsHtml = items.length
    ? items.map((item, idx) => buildMapPermitCardHtml(item, idx)).join("")
    : `<div class="map-chart-empty">
        Aucun permis ne correspond au filtre actif sur ce point ou cette parcelle.
       </div>`;

  bodyEl.innerHTML = `
    <div class="map-inspect-actions">
      <button type="button" id="btn-back-territory" class="btn-pm btn-pm--secondary map-btn-sm">
        &larr; Retour aux statistiques territoire
      </button>
      ${
        clusterCount > 1
          ? `<button type="button" id="btn-zoom-cluster" class="btn-pm btn-pm--primary map-btn-sm">
              Zoomer sur ce groupe (${formatIntFr(clusterCount)})
             </button>`
          : ""
      }
    </div>
    ${cadastreBanner}
    ${clusterBanner}
    <div id="map-parcel-owners-slot"></div>
    <div id="map-inspect-list" class="map-inspect-list">
      ${cardsHtml}
    </div>
  `;

  document.getElementById("btn-back-territory")?.addEventListener("click", () => {
    if (typeof onBackToTerritory === "function") onBackToTerritory();
  });

  document.getElementById("btn-zoom-cluster")?.addEventListener("click", () => {
    if (typeof onZoomCluster === "function") onZoomCluster(metaContext);
  });

  const listEl = document.getElementById("map-inspect-list");
  listEl?.querySelectorAll("[data-open-inspect-idx]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.openInspectIdx);
      const item = items[idx];
      if (item && typeof onOpenDetail === "function") {
        onOpenDetail(item, idx, items);
      }
    });
  });

  listEl?.querySelectorAll("[data-copy-text]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const val = btn.dataset.copyText || "";
      if (val) copyToClipboard(val, `SIREN ${val} copié !`);
    });
  });

  hydratePageCompanies(items, (err) => refreshInspectGovernancePreviews(err));
}

/**
 * Met à jour l'encart compact « Propriétaire personne morale » dans le panneau d'inspection Carte.
 */
export function updateMapParcelOwnersSlot(state) {
  const slot = document.getElementById("map-parcel-owners-slot");
  if (!slot) return;
  slot.innerHTML = renderCompactParcelOwnersHtml(state);
  slot.querySelectorAll("[data-copy-siren]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const siren = btn.dataset.copySiren || "";
      if (siren) copyToClipboard(siren, `SIREN ${siren} copié !`);
    });
  });
}
