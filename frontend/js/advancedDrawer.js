/**
 * Tiroir latéral Filtres Avancés (10 catégories officielles) avec préservation de saisie lors du filtrage.
 */

import { escapeHtml } from "./formatters.js";
import { store } from "./state.js";

let draftAdv = {};

function cloneAdv(src) {
  const copy = {};
  for (const [k, v] of Object.entries(src || {})) {
    if (v && typeof v === "object") copy[k] = { ...v };
  }
  return copy;
}

export function syncDraftFromDom() {
  const body = document.getElementById("adv-drawer-body");
  if (!body) return draftAdv;

  const grouped = new Map();
  body.querySelectorAll("[data-adv-col]").forEach((el) => {
    const colName = el.dataset.advCol;
    if (!colName) return;
    if (!grouped.has(colName)) grouped.set(colName, []);
    grouped.get(colName).push(el);
  });

  for (const [colName, els] of grouped.entries()) {
    const boolEl = els.find((e) => e.dataset.advRole === "bool");
    if (boolEl) {
      if (boolEl.value) draftAdv[colName] = { op: "in", value: boolEl.value };
      else delete draftAdv[colName];
      continue;
    }

    const eqSel = els.find((e) => e.dataset.advRole === "eq-select");
    if (eqSel) {
      if (eqSel.value !== "") draftAdv[colName] = { op: "eq", value: eqSel.value };
      else delete draftAdv[colName];
      continue;
    }

    const minEl = els.find((e) => e.dataset.advRole === "min");
    const maxEl = els.find((e) => e.dataset.advRole === "max");
    if (minEl || maxEl) {
      const minV = minEl?.value?.trim() || "";
      const maxV = maxEl?.value?.trim() || "";
      if (minV || maxV) {
        draftAdv[colName] = {
          op: "range",
          ...(minV ? { min: minV } : {}),
          ...(maxV ? { max: maxV } : {}),
        };
      } else {
        delete draftAdv[colName];
      }
      continue;
    }

    const opEl = els.find((e) => e.dataset.advRole === "op");
    const valEl = els.find((e) => e.dataset.advRole === "val");
    const val = valEl?.value?.trim() || "";
    if (val) {
      draftAdv[colName] = { op: opEl?.value || "eq", value: val };
    } else {
      delete draftAdv[colName];
    }
  }
  return draftAdv;
}

export function renderAdvancedDrawer(filterText = "") {
  const body = document.getElementById("adv-drawer-body");
  const subtitle = document.getElementById("adv-drawer-subtitle");
  if (!body || !store.metadata) return;

  const activeDs = store.filters.datasets;
  const dsLabels = activeDs.map((k) => store.metadata.datasets[k]?.short_label || k).join(", ");
  subtitle.textContent = `Variables officielles filtrables pour : ${dsLabels}`;

  const colsByName = new Map();
  for (const dsKey of activeDs) {
    const dsMeta = store.metadata.datasets[dsKey];
    if (!dsMeta) continue;
    for (const col of dsMeta.columns) {
      if (!colsByName.has(col.name)) colsByName.set(col.name, col);
    }
  }

  const queryNorm = filterText.trim().toLowerCase();
  const categories = store.metadata.categories || [];

  const html = categories
    .map((cat) => {
      const catCols = cat.columns
        .map((cName) => colsByName.get(cName))
        .filter(Boolean)
        .filter((col) => {
          if (!queryNorm) return true;
          return (
            col.name.toLowerCase().includes(queryNorm) ||
            col.label.toLowerCase().includes(queryNorm)
          );
        });

      if (!catCols.length) return "";
      const activeInCat = catCols.filter((c) => Boolean(draftAdv[c.name])).length;

      return `
        <details class="adv-cat" ${queryNorm || activeInCat > 0 || cat.order <= 2 ? "open" : ""}>
          <summary>
            <span class="adv-cat-title">
              <span class="adv-cat-chevron" aria-hidden="true">&#9656;</span>
              <span>${cat.order}. ${escapeHtml(cat.label)}</span>
            </span>
            <span class="facet-option-count">${activeInCat > 0 ? `${activeInCat} actif(s) · ` : ""}${catCols.length} var.</span>
          </summary>
          <div class="adv-cat-fields">
            ${catCols
              .map((col) => {
                const cur = draftAdv[col.name] || {};
                const op = cur.op || (col.options?.length ? "eq" : col.type === "string" ? "contains" : "eq");
                let controlHtml = "";

                if (col.type === "boolean") {
                  controlHtml = `
                    <select data-adv-col="${col.name}" data-adv-role="bool">
                      <option value="">— Indifférent —</option>
                      <option value="true" ${String(cur.value) === "true" ? "selected" : ""}>Oui</option>
                      <option value="false" ${String(cur.value) === "false" ? "selected" : ""}>Non</option>
                    </select>
                  `;
                } else if (col.options && col.options.length > 0) {
                  controlHtml = `
                    <select data-adv-col="${col.name}" data-adv-role="eq-select">
                      <option value="">— Toutes valeurs —</option>
                      ${col.options
                        .map(
                          (o) =>
                            `<option value="${escapeHtml(o.value)}" ${
                              String(cur.value ?? "") === String(o.value) ? "selected" : ""
                            }>${escapeHtml(o.label)} (${escapeHtml(o.value)})</option>`
                        )
                        .join("")}
                    </select>
                  `;
                } else if (col.filters.includes("gte") && col.filters.includes("lte")) {
                  const inputType = col.type === "date" ? "date" : "number";
                  controlHtml = `
                    <input type="${inputType}" placeholder="Min" data-adv-col="${col.name}" data-adv-role="min" value="${escapeHtml(cur.min ?? "")}" />
                    <input type="${inputType}" placeholder="Max" data-adv-col="${col.name}" data-adv-role="max" value="${escapeHtml(cur.max ?? "")}" />
                  `;
                } else {
                  const allowedOps = col.filters.filter((x) =>
                    ["eq", "contains", "startsWith", "endsWith", "in"].includes(x)
                  );
                  controlHtml = `
                    <select data-adv-col="${col.name}" data-adv-role="op">
                      ${allowedOps
                        .map((o) => `<option value="${o}" ${op === o ? "selected" : ""}>${o}</option>`)
                        .join("")}
                    </select>
                    <input type="text" placeholder="Valeur..." data-adv-col="${col.name}" data-adv-role="val" value="${escapeHtml(cur.value ?? "")}" />
                  `;
                }

                return `
                  <div class="adv-field-row">
                    <div class="adv-field-head">
                      <strong>${escapeHtml(col.label)}${col.unit ? ` (${escapeHtml(col.unit)})` : ""}</strong>
                      <span class="adv-field-name">${escapeHtml(col.name)}</span>
                    </div>
                    <div class="adv-field-controls">${controlHtml}</div>
                  </div>
                `;
              })
              .join("")}
          </div>
        </details>
      `;
    })
    .join("");

  body.innerHTML =
    html || `<p class="empty-state">Aucune variable ne correspond à "${escapeHtml(filterText)}".</p>`;
}

export function openAdvancedDrawer() {
  draftAdv = cloneAdv(store.filters.adv);
  renderAdvancedDrawer(document.getElementById("adv-col-filter")?.value || "");
  document.getElementById("adv-backdrop")?.classList.remove("hidden");
  document.getElementById("adv-drawer")?.classList.remove("hidden");
}

export function closeAdvancedDrawer() {
  document.getElementById("adv-backdrop")?.classList.add("hidden");
  document.getElementById("adv-drawer")?.classList.add("hidden");
}

export function filterAdvancedDrawer(filterText) {
  syncDraftFromDom();
  renderAdvancedDrawer(filterText);
}

export function applyAdvancedDrawer() {
  syncDraftFromDom();
  return cloneAdv(draftAdv);
}

export function clearAdvancedDrawer() {
  draftAdv = {};
  store.filters.adv = {};
  renderAdvancedDrawer(document.getElementById("adv-col-filter")?.value || "");
}
