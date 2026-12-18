/**
 * Point d'entrée frontend Sitadel Explorer : initialisation, événements, debounce et orchestration API.
 */

import {
  applyAdvancedDrawer,
  clearAdvancedDrawer,
  closeAdvancedDrawer,
  filterAdvancedDrawer,
  openAdvancedDrawer,
} from "./advancedDrawer.js";
import { fetchHistograms, fetchMetadata, fetchProjects } from "./api.js";
import { hydratePageCompanies } from "./companyHydrator.js";
import {
  closeDetailModal,
  copyCurrentAgentMarkdown,
  openProjectDetailByIndex,
} from "./detailDrawer.js";
import {
  renderDynamicFacets,
  renderHistogramError,
  renderHistogramSkeleton,
  renderOdometer,
  renderVerticalDateBars,
  syncSidebarInputsFromState,
} from "./filters.js";
import { copyToClipboard } from "./formatters.js";
import { initLocationAutocomplete } from "./locationAutocomplete.js";
import {
  hydrateGovernancePreviews,
  renderActivePills,
  renderErrorState,
  renderLoadingSkeleton,
  renderPagination,
  renderResults,
  renderWarnings,
} from "./results.js";
import {
  ALL_DATASETS,
  createDefaultFilters,
  hydrateStateFromUrl,
  serializeApiQuery,
  store,
  syncUrlWithState,
} from "./state.js";

let searchAbort = null;
let histAbort = null;
let searchDebounceTimer = null;

function syncLayoutModeClasses() {
  document.body.classList.toggle("view-rows", store.viewMode === "rows");
  document.body.classList.toggle("sidebar-collapsed", store.sidebarCollapsed);
  const collapseBtn = document.getElementById("btn-toggle-sidebar-collapse");
  if (collapseBtn) {
    collapseBtn.classList.toggle("active", store.sidebarCollapsed);
    collapseBtn.innerHTML = store.sidebarCollapsed
      ? "&#9703; Afficher filtres"
      : "&#9703; Masquer filtres";
  }
}

function updateDatasetTabCounts() {
  if (!store.metadata?.datasets) return;
  let sumAll = 0;
  for (const dsKey of ALL_DATASETS) {
    const count = store.metadata.datasets[dsKey]?.rows;
    if (typeof count === "number") sumAll += count;
    const badge = document.querySelector(`[data-ds-count="${dsKey}"]`);
    if (badge && typeof count === "number") {
      badge.textContent =
        count >= 1_000_000 ? `${(count / 1_000_000).toFixed(2)}M` : `${Math.round(count / 1000)}k`;
    }
  }
  const allBadge = document.querySelector('[data-ds-count="all"]');
  if (allBadge && sumAll > 0) {
    allBadge.textContent = `${(sumAll / 1_000_000).toFixed(2)}M`;
  }
}

async function runSearchAndHistograms({ refreshHistograms = true } = {}) {
  syncSidebarInputsFromState();
  syncUrlWithState();
  const carteLink = document.getElementById("nav-link-carte");
  if (carteLink) {
    carteLink.href = `/carte${window.location.search || ""}`;
  }
  renderActivePills(triggerSearchImmediate, resetAllFilters);

  const searchQs = serializeApiQuery(store.filters, { includePagination: true });
  const histQs = serializeApiQuery(store.filters, { includePagination: false });

  if (searchAbort) searchAbort.abort();
  searchAbort = new AbortController();

  store.loadingSearch = true;
  renderLoadingSkeleton();
  renderOdometer(store.searchResult?.total ?? 0, true);

  const searchPromise = fetchProjects(searchQs, searchAbort.signal)
    .then((data) => {
      store.searchResult = data;
      store.loadingSearch = false;
      renderOdometer(data.total, false);
      renderWarnings(data.warnings);
      renderResults(openProjectDetailByIndex, handleSortChange, resetAllFilters);
      renderPagination(handlePageChange);
      hydratePageCompanies(data.items, (isErrorFallback) =>
        hydrateGovernancePreviews(isErrorFallback)
      );
    })
    .catch((err) => {
      if (err.name === "AbortError") return;
      store.loadingSearch = false;
      store.searchResult = null;
      renderOdometer(0, false);
      renderWarnings([`Erreur API : ${err.message}`]);
      renderErrorState(err.message, () => triggerSearchImmediate({ refreshHistograms: false }));
    });

  let histPromise = Promise.resolve();
  if (refreshHistograms) {
    if (histAbort) histAbort.abort();
    histAbort = new AbortController();
    store.loadingHistograms = true;
    const skelYear = store.filters.years.length === 1 ? store.filters.years[0] : 2026;
    renderHistogramSkeleton(skelYear);
    histPromise = fetchHistograms(histQs, histAbort.signal)
      .then((hist) => {
        store.histograms = hist;
        store.loadingHistograms = false;
        renderVerticalDateBars(hist, triggerSearchImmediate);
        renderDynamicFacets(hist, triggerSearchImmediate);
        renderActivePills(triggerSearchImmediate, resetAllFilters);
      })
      .catch((err) => {
        if (err.name === "AbortError") return;
        store.loadingHistograms = false;
        renderHistogramError(triggerSearchImmediate);
      });
  }

  await Promise.allSettled([searchPromise, histPromise]);
}

function triggerSearchImmediate(opts = { refreshHistograms: true }) {
  clearTimeout(searchDebounceTimer);
  runSearchAndHistograms(opts);
}

function triggerSearchDebounced(delayMs = 320, opts = { refreshHistograms: true }) {
  clearTimeout(searchDebounceTimer);
  searchDebounceTimer = setTimeout(() => runSearchAndHistograms(opts), delayMs);
}

function handleSortChange(nextSort) {
  store.filters.sortBy = nextSort;
  store.filters.page = 1;
  triggerSearchImmediate({ refreshHistograms: false });
}

function handlePageChange(nextPage) {
  store.filters.page = nextPage;
  triggerSearchImmediate({ refreshHistograms: false });
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function resetAllFilters() {
  const activeDatasets = [...store.filters.datasets];
  store.filters = createDefaultFilters();
  store.filters.datasets = activeDatasets;
  triggerSearchImmediate({ refreshHistograms: true });
}

function bindEvents() {
  document.querySelectorAll(".ds-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const ds = btn.dataset.dataset;
      store.filters.datasets = ds === "all" ? [...ALL_DATASETS] : [ds];
      store.filters.destinationPrincipale = [];
      store.filters.adv = {};
      store.filters.page = 1;
      triggerSearchImmediate({ refreshHistograms: true });
    });
  });

  const searchInput = document.getElementById("search-input");
  const searchClear = document.getElementById("search-clear");
  searchInput?.addEventListener("input", () => {
    store.filters.q = searchInput.value.trim();
    store.filters.page = 1;
    searchClear?.classList.toggle("hidden", !store.filters.q);
    triggerSearchDebounced(350);
  });
  searchClear?.addEventListener("click", () => {
    store.filters.q = "";
    store.filters.page = 1;
    triggerSearchImmediate();
  });
  document.getElementById("q-mode")?.addEventListener("change", (e) => {
    store.filters.qMode = e.target.value;
    if (store.filters.q) {
      store.filters.page = 1;
      triggerSearchImmediate();
    }
  });

  initLocationAutocomplete(() => triggerSearchImmediate());

  document
    .getElementById("sort-select")
    ?.addEventListener("change", (e) => handleSortChange(e.target.value));
  document.getElementById("page-size-select")?.addEventListener("change", (e) => {
    store.filters.pageSize = Number(e.target.value);
    store.filters.page = 1;
    triggerSearchImmediate({ refreshHistograms: false });
  });

  document.getElementById("group-by-select")?.addEventListener("change", (e) => {
    store.groupBy = e.target.value;
    syncUrlWithState();
    renderResults(openProjectDetailByIndex, handleSortChange, resetAllFilters);
  });

  document.querySelectorAll(".view-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      store.viewMode = btn.dataset.view;
      syncLayoutModeClasses();
      syncSidebarInputsFromState();
      syncUrlWithState();
      renderResults(openProjectDetailByIndex, handleSortChange, resetAllFilters);
    });
  });

  document.getElementById("btn-toggle-sidebar-collapse")?.addEventListener("click", () => {
    store.sidebarCollapsed = !store.sidebarCollapsed;
    syncLayoutModeClasses();
  });

  document.getElementById("btn-copy-url")?.addEventListener("click", () => {
    syncUrlWithState();
    copyToClipboard(window.location.href, "Lien de recherche copié !");
  });
  document.getElementById("btn-reset-all")?.addEventListener("click", resetAllFilters);
  document.getElementById("clear-years-btn")?.addEventListener("click", () => {
    store.filters.years = [];
    store.filters.page = 1;
    triggerSearchImmediate();
  });
  document.getElementById("clear-months-btn")?.addEventListener("click", () => {
    store.filters.months = [];
    store.filters.page = 1;
    triggerSearchImmediate();
  });

  const bindDateInput = (id, key) => {
    document.getElementById(id)?.addEventListener("change", (e) => {
      store.filters[key] = e.target.value;
      if (e.target.value) {
        store.filters.years = [];
        store.filters.months = [];
      }
      store.filters.page = 1;
      triggerSearchImmediate();
    });
  };
  bindDateInput("date-from-input", "dateFrom");
  bindDateInput("date-to-input", "dateTo");

  const bindNumInput = (id, key) => {
    document.getElementById(id)?.addEventListener("input", (e) => {
      store.filters[key] = e.target.value.trim();
      store.filters.page = 1;
      triggerSearchDebounced(450);
    });
  };
  bindNumInput("min-logements", "minLogements");
  bindNumInput("max-logements", "maxLogements");
  bindNumInput("min-surface", "minSurface");
  bindNumInput("max-surface", "maxSurface");
  bindNumInput("min-terrain", "minTerrain");
  bindNumInput("max-terrain", "maxTerrain");

  document.querySelectorAll("[data-rec-archi]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const v = btn.dataset.recArchi;
      store.filters.recArchi = v === "" ? null : v === "true";
      store.filters.page = 1;
      triggerSearchImmediate();
    });
  });
  document.querySelectorAll("[data-agri]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const v = btn.dataset.agri;
      store.filters.agrivoltaique = v === "" ? null : Number(v);
      store.filters.page = 1;
      triggerSearchImmediate();
    });
  });

  document.getElementById("btn-open-advanced")?.addEventListener("click", openAdvancedDrawer);
  document.getElementById("btn-close-adv")?.addEventListener("click", closeAdvancedDrawer);
  document.getElementById("adv-backdrop")?.addEventListener("click", closeAdvancedDrawer);
  document.getElementById("adv-col-filter")?.addEventListener("input", (e) => {
    filterAdvancedDrawer(e.target.value);
  });
  document.getElementById("btn-apply-adv")?.addEventListener("click", () => {
    store.filters.adv = applyAdvancedDrawer();
    store.filters.page = 1;
    closeAdvancedDrawer();
    triggerSearchImmediate();
  });
  document.getElementById("btn-clear-adv")?.addEventListener("click", () => {
    clearAdvancedDrawer();
    store.filters.page = 1;
    closeAdvancedDrawer();
    triggerSearchImmediate();
  });

  document.getElementById("btn-mobile-filters")?.addEventListener("click", () => {
    document.getElementById("filter-sidebar")?.classList.add("mobile-open");
  });
  document.getElementById("btn-close-mobile-filters")?.addEventListener("click", () => {
    document.getElementById("filter-sidebar")?.classList.remove("mobile-open");
  });

  document.getElementById("btn-close-detail")?.addEventListener("click", closeDetailModal);
  document.getElementById("detail-backdrop")?.addEventListener("click", closeDetailModal);
  document.getElementById("btn-copy-agent-md")?.addEventListener("click", copyCurrentAgentMarkdown);
  document.getElementById("btn-prev-project")?.addEventListener("click", () => {
    if (store.activeDetailIndex > 0) openProjectDetailByIndex(store.activeDetailIndex - 1);
  });
  document.getElementById("btn-next-project")?.addEventListener("click", () => {
    const len = store.searchResult?.items?.length || 0;
    if (store.activeDetailIndex >= 0 && store.activeDetailIndex < len - 1) {
      openProjectDetailByIndex(store.activeDetailIndex + 1);
    }
  });

  window.addEventListener("sitadel:filter-siren", (e) => {
    const siren = e?.detail?.siren;
    if (!siren) return;
    closeDetailModal();
    store.filters.q = String(siren);
    store.filters.qMode = "siren";
    store.filters.page = 1;
    triggerSearchImmediate({ refreshHistograms: true });
  });

  document.addEventListener("keydown", (e) => {
    const modalOpen = !document.getElementById("detail-modal")?.classList.contains("hidden");
    const advOpen = !document.getElementById("adv-drawer")?.classList.contains("hidden");
    const isTyping = Boolean(e.target?.closest("input, textarea, select, [contenteditable]"));

    if (e.key === "Escape") {
      if (modalOpen) closeDetailModal();
      else if (advOpen) closeAdvancedDrawer();
    } else if (!isTyping && modalOpen && e.key === "ArrowLeft" && store.activeDetailIndex > 0) {
      openProjectDetailByIndex(store.activeDetailIndex - 1);
    } else if (!isTyping && modalOpen && e.key === "ArrowRight") {
      const len = store.searchResult?.items?.length || 0;
      if (store.activeDetailIndex >= 0 && store.activeDetailIndex < len - 1) {
        openProjectDetailByIndex(store.activeDetailIndex + 1);
      }
    }
  });
}

async function init() {
  hydrateStateFromUrl();
  syncLayoutModeClasses();
  bindEvents();
  try {
    store.metadata = await fetchMetadata();
    document.getElementById("millesime-badge").textContent =
      store.metadata.active_millesime || "2026-11";
    updateDatasetTabCounts();
  } catch (err) {
    renderWarnings([`Impossible de charger les métadonnées backend : ${err.message}`]);
  }
  await runSearchAndHistograms({ refreshHistograms: true });
}

init();
