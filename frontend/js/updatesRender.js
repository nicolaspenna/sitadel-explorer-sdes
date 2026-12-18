/**
 * Rendu de la page Suivi actualisation (KPIs, badges Nouveau/Actualisé, diffs Avant->Après, vignettes & tableau).
 */

import {
  buildQuickCompanyUrls,
  copyToClipboard,
  escapeHtml,
  extractSiren,
  formatDateFr,
  formatIntFr,
  formatSiren,
  formatSiret,
} from "./formatters.js";
import {
  buildGovernancePreviewInner,
  formatPrimaryKpi,
  formatSecondaryKpi,
} from "./resultsCards.js";
import {
  computeNextSort,
  disconnectTableNavObserver,
  wireTableHorizontalNavigation,
} from "./resultsTable.js";
import { store } from "./state.js";

export const UPDATE_TAG_META = [
  { key: "etat", label: "Changement d'état" },
  { key: "doc", label: "Ouverture chantier (DOC)" },
  { key: "daact", label: "Achèvement (DAACT)" },
  { key: "annulation", label: "Annulation / Retrait" },
  { key: "volumes", label: "Volumes & Surfaces" },
  { key: "demandeur", label: "Demandeur / SIREN" },
  { key: "autre", label: "Autres modifications" },
];

const TAG_SHORT = Object.fromEntries(UPDATE_TAG_META.map((t) => [t.key, t.label]));

export function renderUpdateKpis(summary, activeChangeType, activeTags, onKpiClick) {
  const container = document.getElementById("updates-kpi-strip");
  if (!container) return;
  if (!summary || !summary.millesime) {
    container.innerHTML = "";
    return;
  }

  const byTag = summary.by_tag || {};
  const cards = [
    {
      id: "all",
      val: formatIntFr(summary.total),
      lbl: "Total mouvements",
      sub: `Millésime ${summary.millesime}`,
      active: !activeChangeType && !activeTags.length,
    },
    {
      id: "new",
      val: formatIntFr(summary.new_count),
      lbl: "Nouveaux projets",
      sub: "Apparus ce mois-ci",
      active: activeChangeType === "new" && !activeTags.length,
    },
    {
      id: "updated",
      val: formatIntFr(summary.updated_count),
      lbl: "Projets actualisés",
      sub: "Évolution vs mois précédent",
      active: activeChangeType === "updated" && !activeTags.length,
    },
    {
      id: "tag:doc",
      val: formatIntFr(byTag.doc || 0),
      lbl: "Ouvertures chantier (DOC)",
      sub: "Mises en chantier déclarées",
      active: activeTags.includes("doc"),
    },
    {
      id: "tag:daact",
      val: formatIntFr(byTag.daact || 0),
      lbl: "Achèvements (DAACT)",
      sub: "Travaux déclarés terminés",
      active: activeTags.includes("daact"),
    },
    {
      id: "tag:annulation",
      val: formatIntFr(byTag.annulation || 0),
      lbl: "Annulations",
      sub: "Passés à Annulé",
      active: activeTags.includes("annulation"),
    },
    {
      id: "companies",
      val: formatIntFr(summary.companies_count),
      lbl: "Sociétés identifiées",
      sub: `${formatIntFr(Math.round(summary.sum_surface_m2 || 0))} m² · ${formatIntFr(summary.sum_logements || 0)} lgts`,
      active: false,
    },
  ];

  container.innerHTML = cards
    .map(
      (c) => `
      <button type="button" class="updates-kpi-card ${c.active ? "active" : ""}" data-kpi-id="${escapeHtml(c.id)}">
        <span class="updates-kpi-val">${escapeHtml(c.val)}</span>
        <span class="updates-kpi-lbl">${escapeHtml(c.lbl)}</span>
        <span class="updates-kpi-sub">${escapeHtml(c.sub)}</span>
      </button>
    `
    )
    .join("");

  container.querySelectorAll("[data-kpi-id]").forEach((btn) => {
    btn.addEventListener("click", () => onKpiClick(btn.dataset.kpiId));
  });
}

function renderDiffBadgeAndTagsHtml(item) {
  const isNew = item.change_type === "new";
  const badge = isNew
    ? `<span class="diff-pill diff-pill--new">NOUVEAU</span>`
    : `<span class="diff-pill diff-pill--updated">ACTUALISÉ (${item.changed_count})</span>`;
  const tagsHtml = (item.update_tags || []).length
    ? `<div class="tag-pill-row">${item.update_tags
        .map((t) => `<span class="tag-pill tag-pill--${escapeHtml(t)}">${escapeHtml(TAG_SHORT[t] || t)}</span>`)
        .join("")}</div>`
    : "";
  return { badge, tagsHtml };
}

function renderCardDiffStripHtml(item) {
  if (item.change_type === "new") {
    return `
      <div class="card-diff-strip card-diff-strip--new">
        <strong>Nouveau dossier (${escapeHtml(item.millesime)})</strong>
        <div>${escapeHtml(item.change_summary || "Absent du millésime précédent")}</div>
      </div>
    `;
  }

  const meaningful = (item.changed_fields || []).filter((f) => f.col !== "DPC_DERN");
  const lines = (meaningful.length ? meaningful : item.changed_fields || []).slice(0, 3);
  const hiddenCount = Math.max(0, (item.changed_count || 0) - lines.length);

  return `
    <div class="card-diff-strip">
      ${lines
        .map(
          (f) => `
        <div class="diff-line">
          <span class="diff-col-lbl">${escapeHtml(f.label)}</span>
          <span class="diff-vals">
            <span class="diff-old">${escapeHtml(f.old_display)}</span>
            <span class="diff-arrow">&rarr;</span>
            <span class="diff-new">${escapeHtml(f.new_display)}</span>
          </span>
        </div>
      `
        )
        .join("")}
      ${hiddenCount > 0 ? `<div class="gov-loading">+${hiddenCount} autre(s) colonne(s) modifiée(s)</div>` : ""}
    </div>
  `;
}

function renderUpdateCardHtml(item, flatIndex) {
  const k1 = formatPrimaryKpi(item);
  const k2 = formatSecondaryKpi(item);
  const { badge, tagsHtml } = renderDiffBadgeAndTagsHtml(item);
  const locHeadline = item.localite
    ? `${item.localite}${item.postal_code ? ` (${item.postal_code})` : ""}`
    : `Commune ${item.comm_code || "?"}`;
  const depText = item.dep_label ? ` · ${item.dep_label} (${item.dep_code})` : "";

  const rawSiren = extractSiren(item);
  const sirenFmt = formatSiren(rawSiren);
  const quickUrls = rawSiren
    ? buildQuickCompanyUrls(item.applicant_name, rawSiren, item.applicant_localite)
    : null;

  return `
    <article
      class="project-card"
      style="--card-accent: ${escapeHtml(item.accent_color)}"
      data-open-detail="${flatIndex}"
      tabindex="0"
      role="button"
    >
      <div class="card-top">
        <div class="card-badges">
          ${badge}
          <span class="badge-ds">${escapeHtml(item.dataset_label)}</span>
          ${item.permit_type ? `<span class="badge-type">${escapeHtml(item.permit_type)}</span>` : ""}
        </div>
        <span class="badge-status badge-status--${item.etat_code ?? 2}">${escapeHtml(item.etat_label)}</span>
      </div>

      ${tagsHtml}
      ${renderCardDiffStripHtml(item)}

      <div>
        <div class="card-location">${escapeHtml(locHeadline)}${escapeHtml(depText)}</div>
        <div class="card-address">${escapeHtml(item.address_line || item.nature_label || "Adresse non précisée")}</div>
      </div>

      <div class="card-metrics">
        <div>
          <span class="card-metric-val">${escapeHtml(k1.val)}</span>
          <span class="card-metric-lbl">${escapeHtml(k1.lbl)}</span>
        </div>
        <div>
          <span class="card-metric-val">${escapeHtml(k2.val)}</span>
          <span class="card-metric-lbl">${escapeHtml(k2.lbl)}</span>
        </div>
      </div>

      ${
        item.is_anonymized_applicant
          ? `<div class="card-company-box is-anon"><span class="anon-pill">Particulier / Anonymisé (RGPD)</span></div>`
          : `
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
              <button type="button" class="btn-inline-mini" data-copy-text="${escapeHtml(rawSiren)}">Copier</button>
              <button type="button" class="btn-inline-mini btn-inline-mini--blue" data-filter-siren="${escapeHtml(rawSiren)}">Filtrer</button>
              <a class="btn-inline-link" href="${escapeHtml(quickUrls.googleUrl)}" target="_blank" rel="noopener noreferrer">Google &#8599;</a>
              <a class="btn-inline-link btn-inline-link--li" href="${escapeHtml(quickUrls.linkedinUrl)}" target="_blank" rel="noopener noreferrer">LinkedIn &#8599;</a>
            </div>
            <div class="card-governance-preview" data-gov-siren="${escapeHtml(rawSiren)}">${buildGovernancePreviewInner(rawSiren)}</div>
          `
              : ""
          }
        </div>
      `
      }

      <div class="card-footer">
        <span class="card-id">Aut. ${escapeHtml(formatDateFr(item.auth_date))}</span>
        <span class="card-id">${escapeHtml(item.permit_id)} · INSEE ${escapeHtml(item.comm_code || "—")}</span>
      </div>
    </article>
  `;
}

function renderUpdateTableHtml(items) {
  const sortArrow = (field) => {
    if (store.filters.sortBy === `-${field}`) return " ↓";
    if (store.filters.sortBy === field) return " ↑";
    return "";
  };

  return `
    <div class="table-shell">
      <div class="table-top-nav hidden">
        <button type="button" class="table-scroll-btn" data-scroll-dir="-1" title="Défiler à gauche">&lsaquo;</button>
        <div class="table-top-scroll" aria-label="Ascenseur horizontal supérieur">
          <div class="table-top-scroll-inner"></div>
        </div>
        <button type="button" class="table-scroll-btn" data-scroll-dir="1" title="Défiler à droite">&rsaquo;</button>
        <span class="table-scroll-hint">Shift + molette</span>
      </div>
      <div class="table-wrap">
        <table class="results-table">
          <thead>
            <tr>
              <th class="sortable col-diff" data-sort="changed_count">Mouvement &amp; Évolutions${sortArrow("changed_count")}</th>
              <th class="col-ds">Fichier</th>
              <th class="sortable col-id" data-sort="permit_id">N° Dossier${sortArrow("permit_id")}</th>
              <th class="sortable col-etat" data-sort="etat">État${sortArrow("etat")}</th>
              <th class="sortable col-loc" data-sort="commune">Localité / Adresse${sortArrow("commune")}</th>
              <th class="sortable col-dates" data-sort="auth_date">Dates (Aut. / DOC / DAACT)${sortArrow("auth_date")}</th>
              <th class="sortable col-kpi" data-sort="surface">Métrique clé${sortArrow("surface")}</th>
              <th class="col-applicant">Demandeur &amp; Dirigeants RNE</th>
              <th class="col-siren">SIREN / SIRET</th>
            </tr>
          </thead>
          <tbody>
            ${items
              .map((item, flatIndex) => {
                const { badge, tagsHtml } = renderDiffBadgeAndTagsHtml(item);
                const k1 = formatPrimaryKpi(item);
                const k2 = formatSecondaryKpi(item);
                const loc = item.localite
                  ? `${item.localite} (${item.postal_code || item.dep_code || ""})`
                  : `${item.comm_code || "?"} (${item.dep_code || ""})`;
                const rawSiren = extractSiren(item);
                const sirenFmt = formatSiren(rawSiren);
                const siretFmt = formatSiret(item.applicant_siret);
                const quickUrls = rawSiren
                  ? buildQuickCompanyUrls(item.applicant_name, rawSiren, item.applicant_localite)
                  : null;
                const meaningful = (item.changed_fields || []).filter((f) => f.col !== "DPC_DERN");
                const diffLines = (meaningful.length ? meaningful : item.changed_fields || []).slice(0, 3);
                const subDates = [
                  item.doc_date ? `DOC ${formatDateFr(item.doc_date)}` : "",
                  item.daact_date ? `DAACT ${formatDateFr(item.daact_date)}` : "",
                ]
                  .filter(Boolean)
                  .join(" · ");
                const applicantLine = item.is_anonymized_applicant
                  ? "Anonymisé (RGPD)"
                  : item.applicant_name || "Personne morale";

                return `
                  <tr data-open-detail="${flatIndex}">
                    <td class="col-diff">
                      <div style="display:flex;align-items:center;gap:5px;flex-wrap:wrap;">${badge}</div>
                      ${tagsHtml}
                      <div class="table-sub table-sub--wrap" style="margin-top:4px;">
                        ${
                          item.change_type === "new"
                            ? escapeHtml(item.change_summary)
                            : diffLines
                                .map(
                                  (f) =>
                                    `<div><strong>${escapeHtml(f.label)}</strong> : <span class="diff-old">${escapeHtml(f.old_display)}</span> &rarr; <span class="diff-new">${escapeHtml(f.new_display)}</span></div>`
                                )
                                .join("")
                        }
                      </div>
                    </td>
                    <td class="col-ds">
                      <span class="badge-ds" style="background: ${escapeHtml(item.accent_color)}">${escapeHtml(item.dataset_label)}</span>
                      ${item.permit_type ? `<div class="table-sub">${escapeHtml(item.permit_type)}</div>` : ""}
                    </td>
                    <td class="mono-cell col-id">
                      <strong>${escapeHtml(item.permit_id)}</strong>
                      <div class="table-sub">INSEE ${escapeHtml(item.comm_code || "—")}</div>
                    </td>
                    <td class="col-etat"><span class="badge-status badge-status--${item.etat_code ?? 2}">${escapeHtml(item.etat_label)}</span></td>
                    <td class="col-loc">
                      <strong>${escapeHtml(loc)}</strong>
                      <div class="table-sub table-sub--wrap">${escapeHtml(item.address_line || "")}</div>
                    </td>
                    <td class="mono-cell col-dates">
                      <strong>${escapeHtml(formatDateFr(item.auth_date))}</strong>
                      ${subDates ? `<div class="table-sub table-sub--wrap">${escapeHtml(subDates)}</div>` : ""}
                    </td>
                    <td class="col-kpi">
                      <strong>${escapeHtml(k1.val)}</strong>
                      <div class="table-sub">${escapeHtml(k2.val)}</div>
                    </td>
                    <td class="col-applicant">
                      <strong>${escapeHtml(applicantLine)}</strong>
                      ${rawSiren ? `<div class="table-sub table-sub--wrap" data-gov-siren="${escapeHtml(rawSiren)}">${buildGovernancePreviewInner(rawSiren)}</div>` : ""}
                    </td>
                    <td class="col-siren">
                      ${
                        rawSiren
                          ? `
                        <div class="table-siren-cell">
                          <span class="siren-badge">${escapeHtml(sirenFmt)}</span>
                          <div class="table-siren-actions">
                            <button type="button" class="btn-inline-mini" data-copy-text="${escapeHtml(rawSiren)}">Copier</button>
                            <button type="button" class="btn-inline-mini btn-inline-mini--blue" data-filter-siren="${escapeHtml(rawSiren)}">Filtrer</button>
                            <a class="btn-inline-link" href="${escapeHtml(quickUrls.googleUrl)}" target="_blank" rel="noopener noreferrer">G&#8599;</a>
                            <a class="btn-inline-link btn-inline-link--li" href="${escapeHtml(quickUrls.linkedinUrl)}" target="_blank" rel="noopener noreferrer">in&#8599;</a>
                          </div>
                        </div>
                        ${siretFmt ? `<div class="table-sub mono-cell">SIRET ${escapeHtml(siretFmt)}</div>` : ""}
                      `
                          : `<span class="table-sub">—</span>`
                      }
                    </td>
                  </tr>
                `;
              })
              .join("")}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

export function renderUpdatesResults(data, onOpenDetail, onSortChange, onResetAll, onTriggerSync) {
  const container = document.getElementById("results-container");
  const summaryEl = document.getElementById("results-summary");
  document.body.classList.toggle("view-rows", store.viewMode === "rows");
  if (!container || !summaryEl || !data) return;

  if (!data.millesime) {
    disconnectTableNavObserver();
    summaryEl.textContent = "Aucun millésime archivé localement pour le moment.";
    container.innerHTML = `
      <div class="empty-state">
        <h3>Aucune archive d'actualisation enregistrée</h3>
        <p>Cliquez sur <strong>Synchroniser le dernier millésime</strong> ci-dessus pour capturer le différentiel complet depuis l'API officielle DiDo.</p>
        <button type="button" class="btn-sync-action" id="btn-empty-sync">
          Lancer la synchronisation initiale
        </button>
      </div>
    `;
    document.getElementById("btn-empty-sync")?.addEventListener("click", onTriggerSync);
    return;
  }

  const hasItems = data.items.length > 0;
  const startIdx = !hasItems || data.total === 0 ? 0 : (data.page - 1) * data.page_size + 1;
  const endIdx = !hasItems ? 0 : Math.min(data.total, startIdx + data.items.length - 1);

  summaryEl.innerHTML = `
    Affichage <strong>${formatIntFr(startIdx)}–${formatIntFr(endIdx)}</strong> sur
    <strong>${formatIntFr(data.total)}</strong> projet(s)
    (<strong>${formatIntFr(data.new_count)}</strong> nouveau(x) ·
    <strong>${formatIntFr(data.updated_count)}</strong> actualisé(s))
  `;

  if (!hasItems) {
    disconnectTableNavObserver();
    container.innerHTML = `
      <div class="empty-state">
        <h3>Aucun projet correspondant aux filtres</h3>
        <p>Essayez d'élargir le type d'actualisation, la localisation ou réinitialisez les filtres.</p>
        <button type="button" class="btn-pm btn-pm--primary" style="max-width: 240px; margin: 0 auto;" id="btn-empty-reset">
          Réinitialiser la recherche
        </button>
      </div>
    `;
    document.getElementById("btn-empty-reset")?.addEventListener("click", onResetAll);
    return;
  }

  container.innerHTML =
    store.viewMode === "cards"
      ? `<div class="cards-grid">${data.items.map((it, idx) => renderUpdateCardHtml(it, idx)).join("")}</div>`
      : renderUpdateTableHtml(data.items);

  container.querySelectorAll("[data-copy-text]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const val = btn.dataset.copyText || "";
      if (val) copyToClipboard(val, `Identifiant ${val} copié !`);
    });
  });

  container.querySelectorAll("[data-filter-siren]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const siren = btn.dataset.filterSiren || "";
      if (siren) {
        window.dispatchEvent(new CustomEvent("sitadel:filter-siren", { detail: { siren } }));
      }
    });
  });

  container.querySelectorAll("[data-open-detail]").forEach((el) => {
    const open = (e) => {
      if (e?.target?.closest("button, a")) return;
      onOpenDetail(Number(el.dataset.openDetail));
    };
    el.addEventListener("click", open);
    el.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        open();
      }
    });
  });

  container.querySelectorAll("th.sortable").forEach((th) => {
    th.addEventListener("click", () => {
      const nextSort = computeNextSort(th.dataset.sort, store.filters.sortBy);
      onSortChange(nextSort);
    });
  });

  wireTableHorizontalNavigation(container);
}
