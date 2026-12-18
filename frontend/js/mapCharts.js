/**
 * Graphiques Chart.js de la barre latérale Carte (série mensuelle + répartition par état).
 */

import { formatIntFr } from "./formatters.js";

const ETAT_COLORS = {
  2: "#0369a1",
  5: "#b45309",
  6: "#15803d",
  4: "#b91c1c",
};

let lineChartInstance = null;
let etatChartInstance = null;

function formatMonthShort(ym) {
  if (!ym || typeof ym !== "string") return "";
  const parts = ym.split("-");
  if (parts.length !== 2) return ym;
  return `${parts[1]}/${parts[0].slice(2)}`;
}

function showEmptyState(canvas, message) {
  const parent = canvas?.parentElement;
  if (!parent) return;
  canvas.classList.add("hidden");
  let emptyEl = parent.querySelector(".map-chart-empty");
  if (!emptyEl) {
    emptyEl = document.createElement("div");
    emptyEl.className = "map-chart-empty";
    parent.appendChild(emptyEl);
  }
  emptyEl.textContent = message;
  emptyEl.classList.remove("hidden");
}

function clearEmptyState(canvas) {
  const parent = canvas?.parentElement;
  if (!parent) return;
  canvas.classList.remove("hidden");
  const emptyEl = parent.querySelector(".map-chart-empty");
  if (emptyEl) emptyEl.remove();
}

function destroyExistingChart(canvas, localRef) {
  if (localRef) {
    try {
      localRef.destroy();
    } catch {
      // ignore stale instance cleanup error
    }
  }
  const ChartCtor = typeof window !== "undefined" ? window.Chart : null;
  if (ChartCtor && typeof ChartCtor.getChart === "function" && canvas) {
    try {
      ChartCtor.getChart(canvas)?.destroy();
    } catch {
      // ignore registry lookup error
    }
  }
}

/**
 * Affiche la courbe mensuelle des autorisations indexées dans le périmètre courant.
 */
export function renderMonthlyLineChart(canvasId, timelineMonthly = []) {
  const canvas = typeof document !== "undefined" ? document.getElementById(canvasId) : null;
  if (!canvas) return null;

  destroyExistingChart(canvas, lineChartInstance);
  lineChartInstance = null;

  const series = Array.isArray(timelineMonthly) ? timelineMonthly : [];
  const ChartCtor = typeof window !== "undefined" ? window.Chart : null;
  if (!series.length) {
    showEmptyState(canvas, "Aucune donnée mensuelle sur ce périmètre / filtre.");
    return null;
  }
  if (!ChartCtor) {
    showEmptyState(canvas, "Bibliothèque graphique indisponible.");
    return null;
  }

  clearEmptyState(canvas);

  const labels = series.map((pt) => formatMonthShort(pt.month));
  const counts = series.map((pt) => Number(pt.count || 0));

  lineChartInstance = new ChartCtor(canvas, {
    type: "line",
    data: {
      labels,
      datasets: [
        {
          label: "Autorisations",
          data: counts,
          borderColor: "#0077cc",
          backgroundColor: "rgba(0, 119, 204, 0.14)",
          borderWidth: 2,
          pointRadius: series.length > 24 ? 0 : 2.5,
          pointHoverRadius: 4,
          fill: true,
          tension: 0.28,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            title: (items) => {
              const idx = items[0]?.dataIndex ?? 0;
              return series[idx]?.month || items[0]?.label || "";
            },
            label: (ctx) => {
              const pt = series[ctx.dataIndex] || {};
              const parts = [`${formatIntFr(pt.count || 0)} permis`];
              if (pt.logements) parts.push(`${formatIntFr(pt.logements)} lgts`);
              if (pt.surface) parts.push(`${formatIntFr(Math.round(pt.surface))} m²`);
              return parts.join(" · ");
            },
          },
        },
      },
      scales: {
        x: {
          grid: { display: false },
          ticks: {
            maxRotation: 0,
            autoSkip: true,
            maxTicksLimit: 6,
            font: { size: 10 },
            color: "#64748b",
          },
        },
        y: {
          beginAtZero: true,
          ticks: {
            precision: 0,
            maxTicksLimit: 4,
            font: { size: 10 },
            color: "#64748b",
          },
          grid: { color: "rgba(203, 213, 225, 0.45)" },
        },
      },
    },
  });

  return lineChartInstance;
}

/**
 * Affiche la répartition horizontale par état d'avancement Sitadel.
 */
export function renderEtatBarChart(canvasId, distributionEtat = []) {
  const canvas = typeof document !== "undefined" ? document.getElementById(canvasId) : null;
  if (!canvas) return null;

  destroyExistingChart(canvas, etatChartInstance);
  etatChartInstance = null;

  const rows = Array.isArray(distributionEtat) ? distributionEtat : [];
  const ChartCtor = typeof window !== "undefined" ? window.Chart : null;
  if (!rows.length) {
    showEmptyState(canvas, "Aucun état d'avancement sur ce périmètre / filtre.");
    return null;
  }
  if (!ChartCtor) {
    showEmptyState(canvas, "Bibliothèque graphique indisponible.");
    return null;
  }

  clearEmptyState(canvas);

  const labels = rows.map((r) => r.etat_label || `État ${r.etat_code}`);
  const counts = rows.map((r) => Number(r.count || 0));
  const colors = rows.map((r) => ETAT_COLORS[Number(r.etat_code)] || "#475569");

  etatChartInstance = new ChartCtor(canvas, {
    type: "bar",
    data: {
      labels,
      datasets: [
        {
          label: "Dossiers",
          data: counts,
          backgroundColor: colors,
          borderRadius: 4,
          barThickness: 15,
        },
      ],
    },
    options: {
      indexAxis: "y",
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            label: (ctx) => `${formatIntFr(ctx.parsed.x || 0)} dossiers`,
          },
        },
      },
      scales: {
        x: {
          beginAtZero: true,
          ticks: {
            precision: 0,
            maxTicksLimit: 4,
            font: { size: 10 },
            color: "#64748b",
          },
          grid: { color: "rgba(203, 213, 225, 0.45)" },
        },
        y: {
          grid: { display: false },
          ticks: {
            font: { size: 11, weight: "600" },
            color: "#0f172a",
          },
        },
      },
    },
  });

  return etatChartInstance;
}
