/**
 * Rendu du mode Lignes (tableau dense élargi + double ascenseur horizontal synchronisé).
 */

import {
  buildQuickCompanyUrls,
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
import { store } from "./state.js";

const ASC_DEFAULT_SORT_FIELDS = new Set(["commune", "permit_id", "etat"]);
let tableNavResizeObserver = null;

export function computeNextSort(field, currentSort) {
  if (ASC_DEFAULT_SORT_FIELDS.has(field)) {
    return currentSort === field ? `-${field}` : field;
  }
  return currentSort === `-${field}` ? field : `-${field}`;
}

export function disconnectTableNavObserver() {
  if (tableNavResizeObserver) {
    tableNavResizeObserver.disconnect();
    tableNavResizeObserver = null;
  }
}

export function renderTableHtml(indexedItems) {
  const sortArrow = (field) => {
    if (store.filters.sortBy === `-${field}`) return " ↓";
    if (store.filters.sortBy === field) return " ↑";
    return "";
  };

  return `
    <div class="table-shell">
      <div class="table-top-nav hidden">
        <button type="button" class="table-scroll-btn" data-scroll-dir="-1" title="Défiler à gauche" aria-label="Défiler le tableau vers la gauche">&lsaquo;</button>
        <div class="table-top-scroll" aria-label="Ascenseur horizontal supérieur">
          <div class="table-top-scroll-inner"></div>
        </div>
        <button type="button" class="table-scroll-btn" data-scroll-dir="1" title="Défiler à droite" aria-label="Défiler le tableau vers la droite">&rsaquo;</button>
        <span class="table-scroll-hint">Shift + molette</span>
      </div>
      <div class="table-wrap">
        <table class="results-table">
          <thead>
            <tr>
              <th class="col-ds">Fichier</th>
              <th class="sortable col-id" data-sort="permit_id">N° Dossier${sortArrow("permit_id")}</th>
              <th class="sortable col-etat" data-sort="etat">État${sortArrow("etat")}</th>
              <th class="sortable col-loc" data-sort="commune">Localité / Adresse &amp; Cadastre${sortArrow("commune")}</th>
              <th class="sortable col-dates" data-sort="auth_date">Dates (Aut. / Dépôt / DOC)${sortArrow("auth_date")}</th>
              <th class="sortable col-kpi" data-sort="surface">Métrique clé${sortArrow("surface")}</th>
              <th class="col-terrain">Terrain &amp; Archi.</th>
              <th class="col-applicant">Demandeur / NAF &amp; Dirigeants RNE</th>
              <th class="col-siren">SIREN / SIRET</th>
            </tr>
          </thead>
          <tbody>
            ${indexedItems
              .map(({ item, flatIndex }) => {
                const k1 = formatPrimaryKpi(item);
                const k2 = formatSecondaryKpi(item);
                const loc = item.localite
                  ? `${item.localite} (${item.postal_code || item.dep_code || ""})`
                  : `${item.comm_code || "?"} (${item.dep_code || ""})`;
                const rawSiren = extractSiren(item);
                const sirenFmt = formatSiren(rawSiren);
                const siretFmt = formatSiret(item.applicant_siret);
                const subDates = [
                  item.depot_date ? `Dép. ${formatDateFr(item.depot_date)}` : "",
                  item.doc_date ? `DOC ${formatDateFr(item.doc_date)}` : "",
                  item.daact_date ? `DAACT ${formatDateFr(item.daact_date)}` : "",
                ]
                  .filter(Boolean)
                  .join(" · ");
                const terrainTxt =
                  item.superficie_terrain !== null && item.superficie_terrain !== undefined
                    ? `${formatIntFr(Math.round(item.superficie_terrain))} m²`
                    : "—";
                const archiTxt =
                  item.rec_archi !== null && item.rec_archi !== undefined
                    ? `Archi : ${item.rec_archi ? "Oui" : "Non"}`
                    : "";
                const applicantLine = item.is_anonymized_applicant
                  ? "Anonymisé (RGPD)"
                  : item.applicant_name || "Personne morale";
                const applicantSub = [
                  item.applicant_ape ? `NAF ${item.applicant_ape}` : "",
                  item.applicant_ape_label || "",
                  [item.applicant_postal_code, item.applicant_localite].filter(Boolean).join(" "),
                ]
                  .filter(Boolean)
                  .join(" · ");

                const quickUrls = rawSiren
                  ? buildQuickCompanyUrls(item.applicant_name, rawSiren, item.applicant_localite)
                  : null;

                return `
                  <tr data-open-detail="${flatIndex}">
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
                      ${item.cadastre_parcel_1 ? `<div class="table-sub mono-cell">Cadastre : ${escapeHtml(item.cadastre_parcel_1)}</div>` : ""}
                    </td>
                    <td class="mono-cell col-dates">
                      <strong>${escapeHtml(formatDateFr(item.auth_date))}</strong>
                      ${subDates ? `<div class="table-sub table-sub--wrap">${escapeHtml(subDates)}</div>` : ""}
                    </td>
                    <td class="col-kpi">
                      <strong>${escapeHtml(k1.val)}</strong>
                      <div class="table-sub">${escapeHtml(k2.val)}</div>
                    </td>
                    <td class="col-terrain">
                      <div>${escapeHtml(terrainTxt)}</div>
                      ${archiTxt ? `<div class="table-sub">${escapeHtml(archiTxt)}</div>` : ""}
                    </td>
                    <td class="col-applicant">
                      <strong>${escapeHtml(applicantLine)}</strong>
                      ${applicantSub ? `<div class="table-sub table-sub--wrap" title="${escapeHtml(applicantSub)}">${escapeHtml(applicantSub)}</div>` : ""}
                      ${rawSiren ? `<div class="table-sub table-sub--wrap" data-gov-siren="${escapeHtml(rawSiren)}">${buildGovernancePreviewInner(rawSiren)}</div>` : ""}
                    </td>
                    <td class="col-siren">
                      ${
                        rawSiren
                          ? `
                        <div class="table-siren-cell">
                          <span class="siren-badge">${escapeHtml(sirenFmt)}</span>
                          <div class="table-siren-actions">
                            <button type="button" class="btn-inline-mini" data-copy-text="${escapeHtml(rawSiren)}" title="Copier le SIREN">Copier</button>
                            <button type="button" class="btn-inline-mini btn-inline-mini--blue" data-filter-siren="${escapeHtml(rawSiren)}" title="Filtrer par ce SIREN">Filtrer</button>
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

export function wireTableHorizontalNavigation(container) {
  if (!container) return;
  const shells = [...container.querySelectorAll(".table-shell")];
  disconnectTableNavObserver();
  if (!shells.length) return;

  const syncFns = [];
  if (typeof ResizeObserver !== "undefined") {
    tableNavResizeObserver = new ResizeObserver(() => {
      syncFns.forEach((fn) => fn());
    });
  }

  shells.forEach((shell) => {
    const topNav = shell.querySelector(".table-top-nav");
    const topScroll = shell.querySelector(".table-top-scroll");
    const inner = shell.querySelector(".table-top-scroll-inner");
    const wrap = shell.querySelector(".table-wrap");
    const table = shell.querySelector(".results-table");
    if (!topNav || !topScroll || !inner || !wrap || !table) return;

    const syncWidth = () => {
      const tableWidth = table.scrollWidth;
      const clientWidth = wrap.clientWidth;
      inner.style.width = `${tableWidth}px`;
      topNav.classList.toggle("hidden", tableWidth <= clientWidth + 2);
      topScroll.scrollLeft = wrap.scrollLeft;
    };
    syncFns.push(syncWidth);

    if (tableNavResizeObserver) {
      tableNavResizeObserver.observe(wrap);
      tableNavResizeObserver.observe(table);
    }

    if (shell.dataset.navWired !== "1") {
      shell.dataset.navWired = "1";
      let syncingTop = false;
      let syncingBottom = false;

      topScroll.addEventListener("scroll", () => {
        if (syncingTop) return;
        syncingBottom = true;
        wrap.scrollLeft = topScroll.scrollLeft;
        requestAnimationFrame(() => {
          syncingBottom = false;
        });
      });

      wrap.addEventListener("scroll", () => {
        if (syncingBottom) return;
        syncingTop = true;
        topScroll.scrollLeft = wrap.scrollLeft;
        requestAnimationFrame(() => {
          syncingTop = false;
        });
      });

      shell.querySelectorAll("[data-scroll-dir]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const dir = Number(btn.dataset.scrollDir) || 1;
          wrap.scrollBy({ left: dir * 320, behavior: "smooth" });
        });
      });

      wrap.addEventListener(
        "wheel",
        (e) => {
          if (e.shiftKey && Math.abs(e.deltaY) > Math.abs(e.deltaX)) {
            e.preventDefault();
            wrap.scrollLeft += e.deltaY;
          }
        },
        { passive: false }
      );
    }

    requestAnimationFrame(syncWidth);
  });
}
