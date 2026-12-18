/**
 * Orchestration de la zone résultats : pills actives, skeletons/erreurs, groupement et pagination.
 */

import { copyToClipboard, escapeHtml, formatIntFr } from "./formatters.js";
import { buildGovernancePreviewInner, renderCardHtml } from "./resultsCards.js";
import {
  computeNextSort,
  disconnectTableNavObserver,
  renderTableHtml,
  wireTableHorizontalNavigation,
} from "./resultsTable.js";
import { buildActiveFilterPills, store } from "./state.js";

export function renderActivePills(onTriggerSearch, onResetAll) {
  const bar = document.getElementById("active-pills-bar");
  if (!bar) return;
  const pills = buildActiveFilterPills();
  if (!pills.length) {
    bar.classList.add("hidden");
    bar.innerHTML = "";
    return;
  }

  bar.classList.remove("hidden");
  bar.innerHTML = `
    ${pills
      .map(
        (p, idx) => `
      <span class="filter-pill">
        <span>${escapeHtml(p.label)}</span>
        <button type="button" data-remove-pill="${idx}" title="Retirer ce filtre">&times;</button>
      </span>
    `
      )
      .join("")}
    <button type="button" class="btn-reset-pills" id="btn-pills-reset">Tout réinitialiser</button>
  `;

  bar.querySelectorAll("[data-remove-pill]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.removePill);
      pills[idx]?.clear();
      store.filters.page = 1;
      onTriggerSearch();
    });
  });

  document.getElementById("btn-pills-reset")?.addEventListener("click", onResetAll);
}

export function renderWarnings(warnings) {
  const el = document.getElementById("warnings-banner");
  if (!el) return;
  if (!warnings || warnings.length === 0) {
    el.classList.add("hidden");
    el.innerHTML = "";
    return;
  }
  el.classList.remove("hidden");
  el.innerHTML = warnings.map((w) => `<div>• ${escapeHtml(w)}</div>`).join("");
}

export function renderLoadingSkeleton() {
  disconnectTableNavObserver();
  const container = document.getElementById("results-container");
  if (!container) return;
  container.innerHTML = `
    <div class="skeleton-grid">
      ${Array.from({ length: 6 }, () => `<div class="skeleton-card"></div>`).join("")}
    </div>
  `;
}

export function renderErrorState(message, onRetry) {
  disconnectTableNavObserver();
  const container = document.getElementById("results-container");
  const summaryEl = document.getElementById("results-summary");
  const nav = document.getElementById("pagination-bar");
  if (summaryEl) {
    summaryEl.textContent = "Erreur lors du chargement des autorisations.";
  }
  if (nav) nav.innerHTML = "";
  if (!container) return;

  container.innerHTML = `
    <div class="empty-state error-state">
      <h3>Impossible de charger les résultats</h3>
      <p>${escapeHtml(message || "L'API SDES ou le serveur local n'a pas répondu.")}</p>
      <button type="button" class="btn-pm btn-pm--primary" style="max-width: 220px; margin: 0 auto;" id="btn-retry-search">
        Réessayer
      </button>
    </div>
  `;
  document.getElementById("btn-retry-search")?.addEventListener("click", () => {
    if (onRetry) onRetry();
  });
}

export function hydrateGovernancePreviews(errorFallback = false) {
  document.querySelectorAll("[data-gov-siren]").forEach((el) => {
    const siren = el.dataset.govSiren;
    if (!siren) return;
    if (errorFallback && !(siren in store.companiesBySiren)) {
      el.innerHTML = `<span class="gov-loading">Ouvrir la fiche pour consulter le RNE</span>`;
      return;
    }
    el.innerHTML = buildGovernancePreviewInner(siren);
  });
  const resultsContainer = document.getElementById("results-container");
  if (resultsContainer) {
    wireTableHorizontalNavigation(resultsContainer);
  }
}

function getGroupKeyAndLabel(item, groupBy) {
  if (groupBy === "dataset") return { key: item.dataset, label: item.dataset_label };
  if (groupBy === "etat") return { key: String(item.etat_code ?? ""), label: item.etat_label };
  if (groupBy === "departement") {
    return {
      key: item.dep_code || "?",
      label: item.dep_label
        ? `${item.dep_label} (${item.dep_code})`
        : `Département ${item.dep_code || "?"}`,
    };
  }
  if (groupBy === "commune") {
    return {
      key: item.comm_code || item.localite || "?",
      label: item.localite
        ? `${item.localite} (${item.postal_code || item.comm_code || ""})`
        : `Commune INSEE ${item.comm_code || "?"}`,
    };
  }
  if (groupBy === "year") {
    const y = item.auth_date ? item.auth_date.slice(0, 4) : "Non datée";
    return { key: y, label: `Autorisations ${y}` };
  }
  if (groupBy === "nature") {
    const lbl = item.destination_label || item.nature_label || item.dataset_label;
    return { key: lbl, label: lbl };
  }
  return { key: "all", label: "Tous" };
}

export function renderResults(onOpenDetail, onSortChange, onResetAll) {
  const container = document.getElementById("results-container");
  const summaryEl = document.getElementById("results-summary");
  const data = store.searchResult;
  document.body.classList.toggle("view-rows", store.viewMode === "rows");
  if (!container || !summaryEl || !data) return;

  const hasItems = data.items.length > 0;
  const startIdx = !hasItems || data.total === 0 ? 0 : (data.page - 1) * data.page_size + 1;
  const endIdx = !hasItems ? 0 : Math.min(data.total, startIdx + data.items.length - 1);
  const approxPrefix = data.total_is_approximate ? "≈ " : "";

  const dsBreakdown =
    Object.keys(data.dataset_counts || {}).length > 1
      ? " (" +
        Object.entries(data.dataset_counts)
          .map(([k, v]) => `${store.metadata?.datasets[k]?.short_label || k}: ${formatIntFr(v)}`)
          .join(" · ") +
        ")"
      : "";

  summaryEl.innerHTML = `
    Affichage <strong>${formatIntFr(startIdx)}–${formatIntFr(endIdx)}</strong> sur
    <strong>${approxPrefix}${formatIntFr(data.total)}</strong> autorisation(s)${escapeHtml(dsBreakdown)}
  `;

  if (!hasItems) {
    disconnectTableNavObserver();
    container.innerHTML = `
      <div class="empty-state">
        <h3>Aucune autorisation d'urbanisme trouvée</h3>
        <p>Essayez d'élargir la période, de changer de commune ou de réinitialiser les filtres actifs.</p>
        <button type="button" class="btn-pm btn-pm--primary" style="max-width: 240px; margin: 0 auto;" id="btn-empty-reset">
          Réinitialiser la recherche
        </button>
      </div>
    `;
    document.getElementById("btn-empty-reset")?.addEventListener("click", onResetAll);
    return;
  }

  const indexed = data.items.map((item, idx) => ({ item, flatIndex: idx }));

  if (store.groupBy === "none") {
    container.innerHTML =
      store.viewMode === "cards"
        ? `<div class="cards-grid">${indexed.map(({ item, flatIndex }) => renderCardHtml(item, flatIndex)).join("")}</div>`
        : renderTableHtml(indexed);
  } else {
    const groupsMap = new Map();
    for (const entry of indexed) {
      const { key, label } = getGroupKeyAndLabel(entry.item, store.groupBy);
      if (!groupsMap.has(key)) groupsMap.set(key, { label, entries: [] });
      groupsMap.get(key).entries.push(entry);
    }

    container.innerHTML = [...groupsMap.values()]
      .map((grp) => {
        const inner =
          store.viewMode === "cards"
            ? `<div class="cards-grid">${grp.entries.map(({ item, flatIndex }) => renderCardHtml(item, flatIndex)).join("")}</div>`
            : renderTableHtml(grp.entries);
        return `
          <details class="group-section" open>
            <summary>
              <span>${escapeHtml(grp.label)}</span>
              <span class="group-count-pill">${grp.entries.length} projet(s) sur cette page</span>
            </summary>
            <div class="group-body">${inner}</div>
          </details>
        `;
      })
      .join("");
  }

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
      if (!siren) return;
      window.dispatchEvent(new CustomEvent("sitadel:filter-siren", { detail: { siren } }));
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

export function renderPagination(onPageChange) {
  const nav = document.getElementById("pagination-bar");
  const data = store.searchResult;
  if (!nav || !data || data.total_pages <= 1) {
    if (nav) nav.innerHTML = "";
    return;
  }

  const cur = data.page;
  const totalPages = Math.min(data.total_pages, 5000);
  const pages = new Set([1, totalPages, cur - 2, cur - 1, cur, cur + 1, cur + 2]);
  const sorted = [...pages].filter((p) => p >= 1 && p <= totalPages).sort((a, b) => a - b);

  let html = `<button type="button" class="page-btn" data-page="${cur - 1}" ${cur <= 1 ? "disabled" : ""}>&larr; Précédent</button>`;
  let prev = 0;
  for (const p of sorted) {
    if (prev && p - prev > 1) {
      html += `<span style="padding: 0 4px; color: var(--text-muted);">…</span>`;
    }
    html += `<button type="button" class="page-btn ${p === cur ? "active" : ""}" data-page="${p}">${formatIntFr(p)}</button>`;
    prev = p;
  }
  html += `<button type="button" class="page-btn" data-page="${cur + 1}" ${cur >= totalPages ? "disabled" : ""}>Suivant &rarr;</button>`;

  nav.innerHTML = html;
  nav.querySelectorAll("[data-page]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const p = Number(btn.dataset.page);
      if (p >= 1 && p <= totalPages && p !== cur) {
        onPageChange(p);
      }
    });
  });
}
