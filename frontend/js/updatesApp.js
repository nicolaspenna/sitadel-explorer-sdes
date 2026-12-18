/**
 * Point d'entrée de la page Suivi actualisation (/suivi-actualisation).
 */

import {
  fetchUpdateProjectDetail,
  fetchProjectDetail,
  fetchUpdatesProjects,
  fetchUpdatesStatus,
  fetchUpdatesSummary,
  triggerUpdatesSync,
} from "./api.js";
import { hydratePageCompanies } from "./companyHydrator.js";
import {
  closeDetailModal,
  copyCurrentAgentMarkdown,
  openProjectDetailByIndex,
  setDetailFetcher,
} from "./detailDrawer.js";
import { renderOdometer } from "./filters.js";
import { copyToClipboard, escapeHtml, formatDateFr, formatIntFr, showToast } from "./formatters.js";
import { initLocationAutocomplete } from "./locationAutocomplete.js";
import {
  hydrateGovernancePreviews,
  renderErrorState,
  renderLoadingSkeleton,
  renderPagination,
} from "./results.js";
import { ALL_DATASETS, store } from "./state.js";
import { UPDATE_TAG_META, renderUpdateKpis, renderUpdatesResults } from "./updatesRender.js";

const updatesFilters = {
  millesime: "",
  datasets: [...ALL_DATASETS],
  changeType: "",
  updateTags: [],
  companiesOnly: false,
};

let statusSnapshot = null;
let summarySnapshot = null;
let searchAbort = null;
let syncPollTimer = null;
let searchDebounce = null;

function buildUpdatesQueryString({ includePagination = true } = {}) {
  const sp = new URLSearchParams();
  if (updatesFilters.millesime) sp.set("millesime", updatesFilters.millesime);
  sp.set(
    "datasets",
    updatesFilters.datasets.length === ALL_DATASETS.length
      ? "all"
      : updatesFilters.datasets.join(",")
  );
  if (updatesFilters.changeType) sp.set("change_type", updatesFilters.changeType);
  if (updatesFilters.updateTags.length) sp.set("update_tags", updatesFilters.updateTags.join(","));
  if (updatesFilters.companiesOnly) sp.set("companies_only", "true");

  const f = store.filters;
  if (f.q) {
    sp.set("q", f.q);
    if (f.qMode && f.qMode !== "auto") sp.set("q_mode", f.qMode);
  }
  const regs = f.locations.filter((l) => l.kind === "region").map((l) => l.code);
  const deps = f.locations.filter((l) => l.kind === "departement").map((l) => l.code);
  const comms = f.locations.filter((l) => l.kind === "commune").map((l) => l.code);
  const postals = f.locations.filter((l) => l.kind === "postal_code").map((l) => l.code);
  if (regs.length) sp.set("reg_codes", regs.join(","));
  if (deps.length) sp.set("dep_codes", deps.join(","));
  if (comms.length) sp.set("comm_codes", comms.join(","));
  if (postals.length) sp.set("postal_code", postals[0]);

  if (f.etats.length) sp.set("etats", f.etats.join(","));
  if (f.minLogements !== "") sp.set("min_logements", f.minLogements);
  if (f.maxLogements !== "") sp.set("max_logements", f.maxLogements);
  if (f.minSurface !== "") sp.set("min_surface", f.minSurface);
  if (f.maxSurface !== "") sp.set("max_surface", f.maxSurface);

  if (includePagination) {
    sp.set("sort_by", f.sortBy);
    sp.set("page", String(f.page));
    sp.set("page_size", String(f.pageSize));
  }
  return sp.toString();
}

function hydrateUpdatesFromUrl() {
  const sp = new URLSearchParams(window.location.search);
  updatesFilters.millesime = sp.get("millesime") || "";
  const ds = sp.get("datasets");
  if (!ds || ds === "all") {
    updatesFilters.datasets = [...ALL_DATASETS];
  } else {
    const valid = ds.split(",").filter((d) => ALL_DATASETS.includes(d));
    updatesFilters.datasets = valid.length ? valid : [...ALL_DATASETS];
  }
  updatesFilters.changeType = ["new", "updated"].includes(sp.get("change_type") || "")
    ? sp.get("change_type")
    : "";
  updatesFilters.updateTags = (sp.get("update_tags") || "")
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean);
  updatesFilters.companiesOnly = sp.get("companies_only") === "true";

  store.filters.q = (sp.get("q") || "").trim();
  store.filters.qMode = sp.get("q_mode") || "auto";
  if (sp.get("etats")) {
    store.filters.etats = sp
      .get("etats")
      .split(",")
      .map((x) => Number(x))
      .filter((n) => Number.isInteger(n));
  }
  store.filters.minLogements = sp.get("min_logements") || "";
  store.filters.maxLogements = sp.get("max_logements") || "";
  store.filters.minSurface = sp.get("min_surface") || "";
  store.filters.maxSurface = sp.get("max_surface") || "";
  store.filters.sortBy = sp.get("sort_by") || "-auth_date";
  store.filters.page = Math.max(1, Math.min(5000, Number(sp.get("page")) || 1));
  const ps = Number(sp.get("page_size")) || 20;
  store.filters.pageSize = [10, 20, 50, 100].includes(ps) ? ps : 20;
  store.viewMode = sp.get("view") === "rows" ? "rows" : "cards";

  const locRaw = sp.get("loc_labels");
  if (locRaw) {
    try {
      const parsed = JSON.parse(locRaw);
      if (Array.isArray(parsed)) store.filters.locations = parsed;
    } catch {
      // ignorer
    }
  }
}

function syncUpdatesUrl() {
  const qs = buildUpdatesQueryString({ includePagination: true });
  const sp = new URLSearchParams(qs);
  if (store.viewMode !== "cards") sp.set("view", store.viewMode);
  if (store.filters.locations.length) {
    sp.set("loc_labels", JSON.stringify(store.filters.locations));
  }
  window.history.replaceState(null, "", `${window.location.pathname}?${sp.toString()}`);

  const exportLink = document.getElementById("btn-export-csv");
  if (exportLink) {
    exportLink.href = `/api/updates/export.csv?${buildUpdatesQueryString({ includePagination: false })}`;
  }
}

function syncSidebarControls() {
  document.querySelectorAll("#updates-dataset-tabs .ds-tab").forEach((btn) => {
    const key = btn.dataset.dataset;
    const isAll = updatesFilters.datasets.length === ALL_DATASETS.length;
    btn.classList.toggle("active", key === "all" ? isAll : !isAll && updatesFilters.datasets.includes(key));
  });

  document.querySelectorAll("#move-toggle-group button").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.changeType === updatesFilters.changeType);
  });

  document.getElementById("companies-only-checkbox").checked = updatesFilters.companiesOnly;
  document.getElementById("clear-tags-btn")?.classList.toggle("hidden", !updatesFilters.updateTags.length);
  document.getElementById("clear-etats-btn")?.classList.toggle("hidden", !store.filters.etats.length);

  document.querySelectorAll("[data-upd-etat]").forEach((cb) => {
    cb.checked = store.filters.etats.includes(Number(cb.dataset.updEtat));
  });

  document.getElementById("search-input").value = store.filters.q;
  document.getElementById("search-clear")?.classList.toggle("hidden", !store.filters.q);
  document.getElementById("q-mode").value = store.filters.qMode;
  document.getElementById("sort-select").value = store.filters.sortBy;
  document.getElementById("page-size-select").value = String(store.filters.pageSize);
  document.getElementById("min-logements").value = store.filters.minLogements;
  document.getElementById("max-logements").value = store.filters.maxLogements;
  document.getElementById("min-surface").value = store.filters.minSurface;
  document.getElementById("max-surface").value = store.filters.maxSurface;

  document.querySelectorAll(".view-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.view === store.viewMode);
  });
  document.body.classList.toggle("view-rows", store.viewMode === "rows");
  document.body.classList.toggle("sidebar-collapsed", store.sidebarCollapsed);
  const collapseBtn = document.getElementById("btn-toggle-sidebar-collapse");
  if (collapseBtn) {
    collapseBtn.classList.toggle("active", store.sidebarCollapsed);
    collapseBtn.innerHTML = store.sidebarCollapsed ? "&#9703; Afficher filtres" : "&#9703; Masquer filtres";
  }
}

function renderActiveUpdatePills() {
  const bar = document.getElementById("active-pills-bar");
  if (!bar) return;
  const pills = [];
  if (updatesFilters.changeType === "new") {
    pills.push({ label: "Mouvement : Nouveaux projets", clear: () => (updatesFilters.changeType = "") });
  } else if (updatesFilters.changeType === "updated") {
    pills.push({ label: "Mouvement : Projets actualisés", clear: () => (updatesFilters.changeType = "") });
  }
  for (const tag of updatesFilters.updateTags) {
    const lbl = UPDATE_TAG_META.find((t) => t.key === tag)?.label || tag;
    pills.push({
      label: `Nature : ${lbl}`,
      clear: () => (updatesFilters.updateTags = updatesFilters.updateTags.filter((x) => x !== tag)),
    });
  }
  if (updatesFilters.companiesOnly) {
    pills.push({ label: "Personnes morales (SIREN)", clear: () => (updatesFilters.companiesOnly = false) });
  }
  if (store.filters.q) {
    pills.push({ label: `Recherche : "${store.filters.q}"`, clear: () => (store.filters.q = "") });
  }
  for (const loc of store.filters.locations) {
    pills.push({
      label: loc.label,
      clear: () => {
        store.filters.locations = store.filters.locations.filter(
          (x) => !(x.kind === loc.kind && x.code === loc.code)
        );
      },
    });
  }
  for (const code of store.filters.etats) {
    pills.push({
      label: `État : ${code}`,
      clear: () => (store.filters.etats = store.filters.etats.filter((x) => x !== code)),
    });
  }
  if (store.filters.minLogements || store.filters.maxLogements) {
    pills.push({
      label: `Logements : ${store.filters.minLogements || "0"} – ${store.filters.maxLogements || "∞"}`,
      clear: () => {
        store.filters.minLogements = "";
        store.filters.maxLogements = "";
      },
    });
  }
  if (store.filters.minSurface || store.filters.maxSurface) {
    pills.push({
      label: `Surface : ${store.filters.minSurface || "0"} – ${store.filters.maxSurface || "∞"} m²`,
      clear: () => {
        store.filters.minSurface = "";
        store.filters.maxSurface = "";
      },
    });
  }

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
        <button type="button" data-remove-upill="${idx}" title="Retirer">&times;</button>
      </span>
    `
      )
      .join("")}
    <button type="button" class="btn-reset-pills" id="btn-upills-reset">Tout réinitialiser</button>
  `;
  bar.querySelectorAll("[data-remove-upill]").forEach((btn) => {
    btn.addEventListener("click", () => {
      pills[Number(btn.dataset.removeUpill)]?.clear();
      store.filters.page = 1;
      triggerSearch();
    });
  });
  document.getElementById("btn-upills-reset")?.addEventListener("click", resetFilters);
}

function renderTagsFacet(tagCounts = {}) {
  const list = document.getElementById("tags-facet-list");
  if (!list) return;
  const selected = new Set(updatesFilters.updateTags);
  list.innerHTML = UPDATE_TAG_META.map((t) => {
    const cnt = tagCounts[t.key] ?? 0;
    return `
      <label class="facet-option">
        <input type="checkbox" data-upd-tag="${escapeHtml(t.key)}" ${selected.has(t.key) ? "checked" : ""} />
        <span class="facet-option-label">${escapeHtml(t.label)}</span>
        <span class="facet-option-count">(${formatIntFr(cnt)})</span>
      </label>
    `;
  }).join("");

  list.querySelectorAll("[data-upd-tag]").forEach((cb) => {
    cb.addEventListener("change", () => {
      const k = cb.dataset.updTag;
      updatesFilters.updateTags = cb.checked
        ? [...new Set([...updatesFilters.updateTags, k])]
        : updatesFilters.updateTags.filter((x) => x !== k);
      store.filters.page = 1;
      triggerSearch();
    });
  });
}

function renderStatusHeader(status) {
  statusSnapshot = status;
  const select = document.getElementById("updates-millesime-select");
  const liveBox = document.getElementById("updates-live-status");
  const badge = document.getElementById("updates-millesime-badge");
  const syncBtn = document.getElementById("btn-sync-updates");
  const progWrap = document.getElementById("sync-progress-wrap");

  const runs = (status.runs || []).filter((r) => r.status === "completed");
  if (select) {
    if (runs.length) {
      if (!updatesFilters.millesime || !runs.some((r) => r.millesime === updatesFilters.millesime)) {
        updatesFilters.millesime = runs[0].millesime;
      }
      select.innerHTML = runs
        .map((r) => {
          const dtTxt = r.date_diffusion ? ` · diffusé ${formatDateFr(r.date_diffusion.slice(0, 10))}` : "";
          return `<option value="${escapeHtml(r.millesime)}" ${
            r.millesime === updatesFilters.millesime ? "selected" : ""
          }>${escapeHtml(r.millesime)} vs ${escapeHtml(r.prev_millesime)}${escapeHtml(dtTxt)} (${formatIntFr(r.total_count)})</option>`;
        })
        .join("");
    } else {
      select.innerHTML = `<option value="">Aucune archive locale</option>`;
    }
  }

  const activeRun = runs.find((r) => r.millesime === updatesFilters.millesime);
  if (badge) {
    badge.textContent = activeRun ? `${activeRun.millesime} vs ${activeRun.prev_millesime}` : "Non synchronisé";
  }

  if (liveBox) {
    const liveMills = status.live_millesimes?.millesimes || [];
    if (status.pending_transition) {
      const p = status.pending_transition;
      liveBox.innerHTML = `
        <span class="updates-status-pill updates-status-pill--pending">Nouveau millésime détecté : ${escapeHtml(p.millesime)} (vs ${escapeHtml(p.prev_millesime)})</span>
        <span>En ligne sur DiDo : ${escapeHtml(liveMills.join(", ") || "—")}</span>
      `;
      if (syncBtn) syncBtn.textContent = `Archiver ${p.millesime} vs ${p.prev_millesime}`;
    } else if (liveMills.length) {
      liveBox.innerHTML = `
        <span class="updates-status-pill updates-status-pill--ok">À jour avec l'API SDES</span>
        <span>Millésimes en ligne sur DiDo : <strong>${escapeHtml(liveMills.join(", "))}</strong></span>
      `;
      if (syncBtn) syncBtn.textContent = `Re-synchroniser ${liveMills[0]}`;
    } else {
      liveBox.innerHTML = `
        <span class="updates-status-pill updates-status-pill--offline">Consultation archive hors-ligne</span>
        <span>${escapeHtml(status.live_error || "API DiDo injoignable")}</span>
      `;
    }
  }

  const job = status.sync_job || {};
  const isRunning = job.status === "running";
  if (syncBtn) syncBtn.disabled = isRunning;
  if (progWrap) {
    progWrap.classList.toggle("hidden", !isRunning);
    if (isRunning) {
      document.getElementById("sync-progress-label").textContent = job.step_label || "Synchronisation...";
      document.getElementById("sync-progress-pct").textContent = `${job.percent || 0} %`;
      document.getElementById("sync-progress-fill").style.width = `${job.percent || 0}%`;
    }
  }
}

async function refreshSummary() {
  if (!updatesFilters.millesime) {
    summarySnapshot = null;
    renderUpdateKpis(null, "", [], handleKpiClick);
    return;
  }
  try {
    summarySnapshot = await fetchUpdatesSummary(updatesFilters.millesime);
    renderUpdateKpis(
      summarySnapshot,
      updatesFilters.changeType,
      updatesFilters.updateTags,
      handleKpiClick
    );
  } catch {
    // non bloquant
  }
}

function handleKpiClick(kpiId) {
  if (kpiId === "all") {
    updatesFilters.changeType = "";
    updatesFilters.updateTags = [];
  } else if (kpiId === "new" || kpiId === "updated") {
    updatesFilters.changeType = kpiId;
    updatesFilters.updateTags = [];
  } else if (kpiId.startsWith("tag:")) {
    const t = kpiId.slice(4);
    updatesFilters.updateTags = updatesFilters.updateTags.includes(t) ? [] : [t];
    updatesFilters.changeType = "";
  } else if (kpiId === "companies") {
    updatesFilters.companiesOnly = !updatesFilters.companiesOnly;
  }
  store.filters.page = 1;
  triggerSearch();
}

async function runUpdatesSearch() {
  syncSidebarControls();
  syncUpdatesUrl();
  renderActiveUpdatePills();
  renderUpdateKpis(
    summarySnapshot,
    updatesFilters.changeType,
    updatesFilters.updateTags,
    handleKpiClick
  );

  if (searchAbort) searchAbort.abort();
  searchAbort = new AbortController();

  renderLoadingSkeleton();
  renderOdometer(store.searchResult?.total ?? 0, true);

  try {
    const data = await fetchUpdatesProjects(
      buildUpdatesQueryString({ includePagination: true }),
      searchAbort.signal
    );
    store.searchResult = data;
    renderOdometer(data.total, false);

    // Mise à jour compteurs onglets & facettes
    const dsCounts = data.dataset_counts || {};
    const allTotal = Object.values(dsCounts).reduce((a, b) => a + Number(b || 0), 0);
    const allBadge = document.querySelector('[data-uds-count="all"]');
    if (allBadge) allBadge.textContent = formatIntFr(allTotal);
    for (const ds of ALL_DATASETS) {
      const b = document.querySelector(`[data-uds-count="${ds}"]`);
      if (b) b.textContent = formatIntFr(dsCounts[ds] || 0);
    }

    renderTagsFacet(data.tag_counts || {});
    renderUpdatesResults(
      data,
      openProjectDetailByIndex,
      (nextSort) => {
        store.filters.sortBy = nextSort;
        store.filters.page = 1;
        triggerSearch();
      },
      resetFilters,
      handleStartSync
    );
    renderPagination((nextPage) => {
      store.filters.page = nextPage;
      triggerSearch();
      window.scrollTo({ top: 0, behavior: "smooth" });
    });
    hydratePageCompanies(data.items, (err) => hydrateGovernancePreviews(err));
  } catch (err) {
    if (err.name === "AbortError") return;
    store.searchResult = null;
    renderOdometer(0, false);
    renderErrorState(err.message, () => triggerSearch());
  }
}

function triggerSearch() {
  clearTimeout(searchDebounce);
  runUpdatesSearch();
}

function triggerSearchDebounced(delayMs = 280) {
  clearTimeout(searchDebounce);
  searchDebounce = setTimeout(() => runUpdatesSearch(), delayMs);
}

function resetFilters() {
  const curMil = updatesFilters.millesime;
  const curDs = [...updatesFilters.datasets];
  updatesFilters.millesime = curMil;
  updatesFilters.datasets = curDs;
  updatesFilters.changeType = "";
  updatesFilters.updateTags = [];
  updatesFilters.companiesOnly = false;
  store.filters.q = "";
  store.filters.qMode = "auto";
  store.filters.locations = [];
  store.filters.etats = [];
  store.filters.minLogements = "";
  store.filters.maxLogements = "";
  store.filters.minSurface = "";
  store.filters.maxSurface = "";
  store.filters.page = 1;
  triggerSearch();
}

async function handleStartSync() {
  try {
    const res = await triggerUpdatesSync();
    if (res.sync_job) {
      renderStatusHeader({ ...(statusSnapshot || {}), sync_job: res.sync_job });
    }
    showToast("Synchronisation du millésime lancée en arrière-plan…");
    startSyncPolling();
  } catch (err) {
    showToast(`Impossible de lancer la synchronisation : ${err.message}`);
  }
}

function startSyncPolling() {
  clearInterval(syncPollTimer);
  syncPollTimer = setInterval(async () => {
    try {
      const st = await fetchUpdatesStatus(false);
      renderStatusHeader(st);
      const jobStatus = st.sync_job?.status;
      if (jobStatus && jobStatus !== "running") {
        clearInterval(syncPollTimer);
        if (jobStatus === "completed") {
          updatesFilters.millesime = st.sync_job.millesime || updatesFilters.millesime;
          showToast("Nouveau millésime archivé avec succès !");
          await refreshSummary();
          await runUpdatesSearch();
        } else if (jobStatus === "failed") {
          showToast(`Erreur de synchronisation : ${st.sync_job.error || "inconnue"}`);
        }
      }
    } catch {
      // ignorer erreur ponctuelle de polling
    }
  }, 1500);
}

function bindEvents() {
  document.querySelectorAll("#updates-dataset-tabs .ds-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const ds = btn.dataset.dataset;
      updatesFilters.datasets = ds === "all" ? [...ALL_DATASETS] : [ds];
      store.filters.page = 1;
      triggerSearch();
    });
  });

  document.getElementById("updates-millesime-select")?.addEventListener("change", async (e) => {
    updatesFilters.millesime = e.target.value;
    store.filters.page = 1;
    await refreshSummary();
    await runUpdatesSearch();
  });

  document.getElementById("btn-refresh-status")?.addEventListener("click", async () => {
    const st = await fetchUpdatesStatus(true);
    renderStatusHeader(st);
    showToast(
      st.pending_transition
        ? `Nouveau millésime disponible : ${st.pending_transition.millesime}`
        : "Aucun nouveau millésime en attente sur DiDo."
    );
  });

  document.getElementById("btn-sync-updates")?.addEventListener("click", handleStartSync);

  document.querySelectorAll("#move-toggle-group button").forEach((btn) => {
    btn.addEventListener("click", () => {
      updatesFilters.changeType = btn.dataset.changeType || "";
      store.filters.page = 1;
      triggerSearch();
    });
  });

  document.getElementById("clear-tags-btn")?.addEventListener("click", () => {
    updatesFilters.updateTags = [];
    store.filters.page = 1;
    triggerSearch();
  });

  document.getElementById("companies-only-checkbox")?.addEventListener("change", (e) => {
    updatesFilters.companiesOnly = e.target.checked;
    store.filters.page = 1;
    triggerSearch();
  });

  document.querySelectorAll("[data-upd-etat]").forEach((cb) => {
    cb.addEventListener("change", () => {
      const code = Number(cb.dataset.updEtat);
      store.filters.etats = cb.checked
        ? [...new Set([...store.filters.etats, code])]
        : store.filters.etats.filter((x) => x !== code);
      store.filters.page = 1;
      triggerSearch();
    });
  });

  document.getElementById("clear-etats-btn")?.addEventListener("click", () => {
    store.filters.etats = [];
    store.filters.page = 1;
    triggerSearch();
  });

  const searchInput = document.getElementById("search-input");
  const searchClear = document.getElementById("search-clear");
  searchInput?.addEventListener("input", () => {
    store.filters.q = searchInput.value.trim();
    store.filters.page = 1;
    searchClear?.classList.toggle("hidden", !store.filters.q);
    triggerSearchDebounced(260);
  });
  searchClear?.addEventListener("click", () => {
    store.filters.q = "";
    store.filters.page = 1;
    triggerSearch();
  });
  document.getElementById("q-mode")?.addEventListener("change", (e) => {
    store.filters.qMode = e.target.value;
    if (store.filters.q) {
      store.filters.page = 1;
      triggerSearch();
    }
  });

  initLocationAutocomplete(() => triggerSearch());

  const bindNum = (id, key) => {
    document.getElementById(id)?.addEventListener("input", (e) => {
      store.filters[key] = e.target.value.trim();
      store.filters.page = 1;
      triggerSearchDebounced(320);
    });
  };
  bindNum("min-logements", "minLogements");
  bindNum("max-logements", "maxLogements");
  bindNum("min-surface", "minSurface");
  bindNum("max-surface", "maxSurface");

  document.getElementById("sort-select")?.addEventListener("change", (e) => {
    store.filters.sortBy = e.target.value;
    store.filters.page = 1;
    triggerSearch();
  });
  document.getElementById("page-size-select")?.addEventListener("change", (e) => {
    store.filters.pageSize = Number(e.target.value);
    store.filters.page = 1;
    triggerSearch();
  });

  document.querySelectorAll(".view-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      store.viewMode = btn.dataset.view;
      syncSidebarControls();
      syncUpdatesUrl();
      renderUpdatesResults(
        store.searchResult,
        openProjectDetailByIndex,
        (nextSort) => {
          store.filters.sortBy = nextSort;
          store.filters.page = 1;
          triggerSearch();
        },
        resetFilters,
        handleStartSync
      );
    });
  });

  document.getElementById("btn-toggle-sidebar-collapse")?.addEventListener("click", () => {
    store.sidebarCollapsed = !store.sidebarCollapsed;
    syncSidebarControls();
  });

  document.getElementById("btn-copy-url")?.addEventListener("click", () => {
    syncUpdatesUrl();
    copyToClipboard(window.location.href, "Lien de suivi copié !");
  });
  document.getElementById("btn-reset-all")?.addEventListener("click", resetFilters);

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
    triggerSearch();
  });

  document.addEventListener("keydown", (e) => {
    const modalOpen = !document.getElementById("detail-modal")?.classList.contains("hidden");
    const isTyping = Boolean(e.target?.closest("input, textarea, select, [contenteditable]"));
    if (e.key === "Escape" && modalOpen) {
      closeDetailModal();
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
  setDetailFetcher((dataset, permitId, signal, contextItem) => {
    const mil = contextItem?.millesime || updatesFilters.millesime;
    if (mil && contextItem?.millesime) {
      return fetchUpdateProjectDetail(mil, dataset, permitId, signal);
    }
    return fetchProjectDetail(dataset, permitId, signal);
  });

  hydrateUpdatesFromUrl();
  bindEvents();

  try {
    const st = await fetchUpdatesStatus(false);
    renderStatusHeader(st);
    if (st.sync_job?.status === "running") {
      startSyncPolling();
    }
  } catch (err) {
    showToast(`Erreur statut actualisations : ${err.message}`);
  }

  await refreshSummary();
  await runUpdatesSearch();
}

init();
