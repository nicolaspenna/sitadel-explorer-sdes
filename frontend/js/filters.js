/**
 * Barre latérale Parking-Moto : Odomètre, Histogrammes verticaux (années & mois), Facettes dynamiques.
 */

import { escapeHtml, formatIntFr } from "./formatters.js";
import { store } from "./state.js";

const expandedFacetGroups = new Set();

const SKELETON_MONTH_LABELS = [
  "Jan", "Fév", "Mar", "Avr", "Mai", "Jun",
  "Jul", "Aoû", "Sep", "Oct", "Nov", "Déc",
];

export function renderOdometer(total, isLoading = false) {
  const container = document.getElementById("odometer-digits");
  if (!container) return;
  container.classList.toggle("loading", isLoading);
  const safeVal = Math.max(0, Number(total) || 0);
  const digits = String(safeVal).padStart(7, "0").split("");
  container.innerHTML = digits.map((d) => `<span class="odo-digit">${d}</span>`).join("");
}

export function renderHistogramSkeleton(targetYear = 2026) {
  const yearsEl = document.getElementById("years-barchart");
  const monthsEl = document.getElementById("months-barchart");
  const monthsTitleEl = document.getElementById("months-chart-title");
  if (monthsTitleEl) {
    monthsTitleEl.textContent = `DATE PAR MOIS (${targetYear})`;
  }
  if (yearsEl) {
    const years = Array.from({ length: 14 }, (_, i) => String(2013 + i).slice(2));
    yearsEl.innerHTML = years
      .map((lbl, idx) => {
        const pct = 28 + ((idx * 17) % 52);
        return `<span class="vbar-col skeleton" aria-hidden="true"><span class="vbar-track"><span class="vbar-fill" style="height: ${pct}%"></span></span><span class="vbar-lbl">${lbl}</span></span>`;
      })
      .join("");
  }
  if (monthsEl) {
    monthsEl.innerHTML = SKELETON_MONTH_LABELS
      .map((lbl, idx) => {
        const pct = 26 + ((idx * 19) % 54);
        return `<span class="vbar-col skeleton" aria-hidden="true"><span class="vbar-track"><span class="vbar-fill" style="height: ${pct}%"></span></span><span class="vbar-lbl">${lbl}</span></span>`;
      })
      .join("");
  }
}

export function renderHistogramError(onTriggerSearch) {
  if (store.histograms) {
    renderVerticalDateBars(store.histograms, onTriggerSearch);
    renderDynamicFacets(store.histograms, onTriggerSearch);
    return;
  }
  const yearsEl = document.getElementById("years-barchart");
  const monthsEl = document.getElementById("months-barchart");
  if (yearsEl) yearsEl.innerHTML = `<span class="gov-loading">Indisponible</span>`;
  if (monthsEl) monthsEl.innerHTML = `<span class="gov-loading">Indisponible</span>`;
}

export function renderVerticalDateBars(histograms, onTriggerSearch) {
  const yearsEl = document.getElementById("years-barchart");
  const monthsEl = document.getElementById("months-barchart");
  const monthsTitleEl = document.getElementById("months-chart-title");
  const clearYearsBtn = document.getElementById("clear-years-btn");
  const clearMonthsBtn = document.getElementById("clear-months-btn");

  if (!yearsEl || !monthsEl) return;

  const selectedYears = new Set(store.filters.years.map(String));
  const selectedMonths = new Set(store.filters.months);
  clearYearsBtn?.classList.toggle("hidden", selectedYears.size === 0);
  clearMonthsBtn?.classList.toggle("hidden", selectedMonths.size === 0);

  const years = histograms?.years || [];
  const maxYear = Math.max(1, ...years.map((y) => y.count));
  const hasYearSelection = selectedYears.size > 0;

  yearsEl.innerHTML = years
    .map((bucket) => {
      const pct = bucket.count > 0 ? Math.max(8, Math.round((bucket.count / maxYear) * 100)) : 2;
      const isActive = selectedYears.has(bucket.key);
      const cls = [
        "vbar-col",
        isActive ? "active" : "",
        hasYearSelection && !isActive ? "has-selection" : "",
        bucket.count === 0 ? "zero" : "",
      ]
        .filter(Boolean)
        .join(" ");
      const shortYear = bucket.key.slice(2);
      return `
        <button
          type="button"
          class="${cls}"
          data-year="${bucket.key}"
          title="${bucket.label} : ${formatIntFr(bucket.count)} autorisation(s)"
        >
          <span class="vbar-track">
            <span class="vbar-fill" style="height: ${pct}%"></span>
          </span>
          <span class="vbar-lbl">${shortYear}</span>
        </button>
      `;
    })
    .join("");

  yearsEl.querySelectorAll(".vbar-col").forEach((btn) => {
    btn.addEventListener("click", () => {
      const y = Number(btn.dataset.year);
      if (store.filters.years.includes(y)) {
        store.filters.years = store.filters.years.filter((x) => x !== y);
      } else {
        store.filters.years = [...store.filters.years, y].sort((a, b) => a - b);
      }
      store.filters.dateFrom = "";
      store.filters.dateTo = "";
      store.filters.page = 1;
      onTriggerSearch();
    });
  });

  const targetYear = histograms?.month_target_year || 2026;
  if (monthsTitleEl) monthsTitleEl.textContent = `DATE PAR MOIS (${targetYear})`;

  const months = histograms?.months || [];
  const maxMonth = Math.max(1, ...months.map((m) => m.count));
  const hasMonthSelection = selectedMonths.size > 0;

  monthsEl.innerHTML = months
    .map((bucket) => {
      const pct = bucket.count > 0 ? Math.max(8, Math.round((bucket.count / maxMonth) * 100)) : 2;
      const isActive = selectedMonths.has(bucket.key);
      const cls = [
        "vbar-col",
        isActive ? "active" : "",
        hasMonthSelection && !isActive ? "has-selection" : "",
        bucket.count === 0 ? "zero" : "",
      ]
        .filter(Boolean)
        .join(" ");
      return `
        <button
          type="button"
          class="${cls}"
          data-month="${bucket.key}"
          title="${bucket.label} ${targetYear} : ${formatIntFr(bucket.count)} autorisation(s)"
        >
          <span class="vbar-track">
            <span class="vbar-fill" style="height: ${pct}%"></span>
          </span>
          <span class="vbar-lbl">${bucket.label.slice(0, 3)}</span>
        </button>
      `;
    })
    .join("");

  monthsEl.querySelectorAll(".vbar-col").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mm = btn.dataset.month;
      if (store.filters.months.includes(mm)) {
        store.filters.months = store.filters.months.filter((x) => x !== mm);
      } else {
        store.filters.months = [...store.filters.months, mm].sort();
        if (store.filters.years.length === 0 && targetYear) {
          store.filters.years = [targetYear];
        }
      }
      store.filters.dateFrom = "";
      store.filters.dateTo = "";
      store.filters.page = 1;
      onTriggerSearch();
    });
  });
}

export function renderDynamicFacets(histograms, onTriggerSearch) {
  const container = document.getElementById("dynamic-facets-container");
  if (!container) return;

  const groups = histograms?.facets || [];
  const selectedByGroup = {
    etats: new Set(store.filters.etats.map(String)),
    type_dau: new Set(store.filters.typeDau),
    nature_projet: new Set(store.filters.natureProjet.map(String)),
    destination_principale: new Set(store.filters.destinationPrincipale.map(String)),
    zone_op: new Set(store.filters.zoneOp.map(String)),
  };

  container.innerHTML = groups
    .map((group) => {
      const isExpanded = expandedFacetGroups.has(group.key);
      const selected = selectedByGroup[group.key] || new Set();
      const visibleOptions = isExpanded ? group.options : group.options.slice(0, 4);
      const hasMore = group.options.length > 4;

      return `
        <div class="facet-block" data-facet-group="${group.key}">
          <div class="facet-header">
            <span class="facet-title">${escapeHtml(group.label)}</span>
            ${
              selected.size > 0
                ? `<button type="button" class="facet-clear" data-clear-group="${group.key}">Effacer</button>`
                : ""
            }
          </div>
          <div class="facet-list">
            ${visibleOptions
              .map((opt) => {
                const checked = selected.has(String(opt.value)) ? "checked" : "";
                const countTxt =
                  opt.count !== null && opt.count !== undefined ? `(${formatIntFr(opt.count)})` : "";
                return `
                  <label class="facet-option" title="${escapeHtml(opt.label)}">
                    <input type="checkbox" data-group="${group.key}" value="${escapeHtml(opt.value)}" ${checked} />
                    <span class="facet-option-label">${escapeHtml(opt.label)}</span>
                    <span class="facet-option-count">${countTxt}</span>
                  </label>
                `;
              })
              .join("")}
          </div>
          ${
            hasMore
              ? `<button type="button" class="btn-voir-plus" data-toggle-more="${group.key}">
                  ${isExpanded ? "VOIR MOINS ▲" : "VOIR PLUS ▼"}
                </button>`
              : ""
          }
        </div>
      `;
    })
    .join("");

  container.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
    cb.addEventListener("change", () => {
      const grp = cb.dataset.group;
      const val = cb.value;
      const toggleInt = (arr) => {
        const n = Number(val);
        return cb.checked ? [...new Set([...arr, n])] : arr.filter((x) => x !== n);
      };
      if (grp === "etats") store.filters.etats = toggleInt(store.filters.etats);
      else if (grp === "type_dau") {
        store.filters.typeDau = cb.checked
          ? [...new Set([...store.filters.typeDau, val])]
          : store.filters.typeDau.filter((x) => x !== val);
      } else if (grp === "nature_projet") {
        store.filters.natureProjet = toggleInt(store.filters.natureProjet);
      } else if (grp === "destination_principale") {
        store.filters.destinationPrincipale = toggleInt(store.filters.destinationPrincipale);
      } else if (grp === "zone_op") {
        store.filters.zoneOp = toggleInt(store.filters.zoneOp);
      }
      store.filters.page = 1;
      onTriggerSearch();
    });
  });

  container.querySelectorAll("[data-toggle-more]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = btn.dataset.toggleMore;
      if (expandedFacetGroups.has(key)) expandedFacetGroups.delete(key);
      else expandedFacetGroups.add(key);
      renderDynamicFacets(store.histograms, onTriggerSearch);
    });
  });

  container.querySelectorAll("[data-clear-group]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const grp = btn.dataset.clearGroup;
      if (grp === "etats") store.filters.etats = [];
      else if (grp === "type_dau") store.filters.typeDau = [];
      else if (grp === "nature_projet") store.filters.natureProjet = [];
      else if (grp === "destination_principale") store.filters.destinationPrincipale = [];
      else if (grp === "zone_op") store.filters.zoneOp = [];
      store.filters.page = 1;
      onTriggerSearch();
    });
  });
}

export function syncSidebarInputsFromState() {
  const f = store.filters;

  document.querySelectorAll(".ds-tab").forEach((btn) => {
    const key = btn.dataset.dataset;
    const isAll = f.datasets.length === 4;
    const active = key === "all" ? isAll : !isAll && f.datasets.includes(key);
    btn.classList.toggle("active", active);
  });

  const hasLogements = f.datasets.includes("logements");
  document.getElementById("range-logements-group")?.classList.toggle("hidden", !hasLogements);

  const surfLabel = document.getElementById("range-surface-label");
  if (surfLabel) {
    if (f.datasets.length === 1) {
      const ds = f.datasets[0];
      surfLabel.textContent =
        ds === "logements"
          ? "Surface habitation créée (m²)"
          : ds === "locaux"
          ? "Surface locaux créée (m²)"
          : ds === "amenager"
          ? "Emprise au sol créée (m²)"
          : "Emprise au sol supprimée (m²)";
    } else {
      surfLabel.textContent = "Surface principale / emprise (m²)";
    }
  }

  document.getElementById("search-input").value = f.q;
  document.getElementById("search-clear").classList.toggle("hidden", !f.q);
  document.getElementById("q-mode").value = f.qMode;
  document.getElementById("sort-select").value = f.sortBy;

  document.getElementById("date-from-input").value = f.dateFrom;
  document.getElementById("date-to-input").value = f.dateTo;

  document.getElementById("min-logements").value = f.minLogements;
  document.getElementById("max-logements").value = f.maxLogements;
  document.getElementById("min-surface").value = f.minSurface;
  document.getElementById("max-surface").value = f.maxSurface;
  document.getElementById("min-terrain").value = f.minTerrain;
  document.getElementById("max-terrain").value = f.maxTerrain;

  document.querySelectorAll("[data-rec-archi]").forEach((b) => {
    const expected = f.recArchi === null ? "" : String(f.recArchi);
    b.classList.toggle("active", b.dataset.recArchi === expected);
  });

  document.querySelectorAll("[data-agri]").forEach((b) => {
    const expected = f.agrivoltaique === null ? "" : String(f.agrivoltaique);
    b.classList.toggle("active", b.dataset.agri === expected);
  });

  const advCount = Object.keys(f.adv || {}).length;
  const advBadge = document.getElementById("adv-count-badge");
  advBadge.textContent = String(advCount);
  advBadge.classList.toggle("hidden", advCount === 0);

  document.getElementById("page-size-select").value = String(f.pageSize);
  document.getElementById("group-by-select").value = store.groupBy;
  document.querySelectorAll(".view-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.view === store.viewMode);
  });
}
