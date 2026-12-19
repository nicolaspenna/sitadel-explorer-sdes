/**
 * Modale Fiche Projet Exhaustive : orchestration, navigation, recherche interne & export Markdown.
 */

import { fetchParcelOwners, fetchProjectDetail } from "./api.js";
import { renderApplicantSideCardHtml, renderGovernanceCardHtml } from "./detailGovernance.js";
import {
  buildCategoriesHtml,
  buildJumpPillsHtml,
  renderHeroHtml,
  renderMapCardHtml,
  renderMixedSiblingCardHtml,
  renderParcelOwnersCardHtml,
  renderParcelOwnersCardInnerHtml,
  renderSynthesisCardHtml,
  renderTimelineCardHtml,
  renderTraceabilityCardHtml,
  renderUpdateDiffCardHtml,
  resolveExactPlmCommCode,
} from "./detailSections.js";
import { copyToClipboard, escapeHtml, formatIntFr } from "./formatters.js";
import { store } from "./state.js";

let detailAbortController = null;
let parcelOwnersAbortController = null;
let currentDetailData = null;
let detailFieldQuery = "";
let activeMapMode = "roadmap";
let detailFetcher = (dataset, permitId, signal) => fetchProjectDetail(dataset, permitId, signal);

export function setDetailFetcher(fn) {
  if (typeof fn === "function") detailFetcher = fn;
}

function setAgentCopyEnabled(enabled) {
  const btn = document.getElementById("btn-copy-agent-md");
  if (btn) btn.disabled = !enabled;
}

function refreshDetailCategories(detail) {
  if (!detail) return;
  const wrap = document.getElementById("detail-categories-wrap");
  const toggleBtn = document.getElementById("btn-toggle-empty-fields");
  if (wrap) {
    wrap.innerHTML = buildCategoriesHtml(detail, detailFieldQuery);
  }
  if (toggleBtn) {
    toggleBtn.textContent = store.showEmptyFields
      ? "Afficher uniquement les renseignées"
      : `Afficher toutes les colonnes (${detail.total_columns}/${detail.total_columns})`;
  }
}

export function closeDetailModal() {
  if (detailAbortController) {
    detailAbortController.abort();
    detailAbortController = null;
  }
  if (parcelOwnersAbortController) {
    parcelOwnersAbortController.abort();
    parcelOwnersAbortController = null;
  }
  currentDetailData = null;
  setAgentCopyEnabled(false);
  document.getElementById("detail-backdrop")?.classList.add("hidden");
  document.getElementById("detail-modal")?.classList.add("hidden");
  document.body.style.overflow = "";
}

function bindDetailEvents(body, detail) {
  const app = detail.applicant;

  body.querySelectorAll("[data-map-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.dataset.mapMode;
      const lm = detail.location_map;
      if (!lm) return;
      activeMapMode = mode;
      body.querySelectorAll("[data-map-mode]").forEach((b) => {
        b.classList.toggle("active", b.dataset.mapMode === mode);
      });
      const iframe = document.getElementById("detail-gmap-iframe");
      const nextUrl =
        mode === "satellite"
          ? lm.embed_url_satellite
          : mode === "hybrid"
          ? lm.embed_url_hybrid
          : lm.embed_url_roadmap;
      if (iframe && nextUrl) iframe.src = nextUrl;
    });
  });

  document.getElementById("btn-copy-map-address")?.addEventListener("click", () => {
    const txt = detail.location_map?.address_display || detail.location_map?.query || "";
    if (txt) copyToClipboard(txt, "Adresse du terrain copiée !");
  });

  document.getElementById("detail-field-search")?.addEventListener("input", (e) => {
    detailFieldQuery = e.target.value;
    refreshDetailCategories(currentDetailData);
  });

  document.getElementById("btn-toggle-empty-fields")?.addEventListener("click", () => {
    store.showEmptyFields = !store.showEmptyFields;
    refreshDetailCategories(currentDetailData);
  });

  body.querySelectorAll("[data-jump-cat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document
        .getElementById(`detail-cat-${btn.dataset.jumpCat}`)
        ?.scrollIntoView({ behavior: "smooth" });
    });
  });

  body.querySelectorAll("[data-copy-text]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const val = btn.dataset.copyText || "";
      if (val) copyToClipboard(val, `Identifiant ${val} copié !`);
    });
  });

  document.getElementById("btn-jump-governance")?.addEventListener("click", () => {
    document.getElementById("detail-governance-card")?.scrollIntoView({ behavior: "smooth" });
  });

  body.querySelectorAll("[data-filter-siren-val]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const sirenVal = btn.dataset.filterSirenVal;
      if (!sirenVal) return;
      closeDetailModal();
      window.dispatchEvent(new CustomEvent("sitadel:filter-siren", { detail: { siren: sirenVal } }));
    });
  });

  document.getElementById("btn-filter-by-siren")?.addEventListener("click", () => {
    if (!app.siren) return;
    closeDetailModal();
    window.dispatchEvent(new CustomEvent("sitadel:filter-siren", { detail: { siren: app.siren } }));
  });

  document.getElementById("btn-copy-raw-json")?.addEventListener("click", () => {
    copyToClipboard(
      JSON.stringify(detail.raw_api_row, null, 2),
      "JSON brut API copié dans le presse-papiers"
    );
  });

  document
    .getElementById("btn-side-copy-md")
    ?.addEventListener("click", () => copyCurrentAgentMarkdown());

  document.getElementById("btn-open-sibling")?.addEventListener("click", () => {
    if (detail.mixed_permit_sibling) {
      openProjectDetailDirect(
        detail.mixed_permit_sibling.dataset,
        detail.mixed_permit_sibling.permit_id
      );
    }
  });
}

function renderDetailBody(detail) {
  const body = document.getElementById("detail-modal-body");
  if (!body) return;

  body.innerHTML = `
    <div class="detail-layout">
      <div class="detail-main-col">
        ${renderHeroHtml(detail)}
        ${renderUpdateDiffCardHtml(detail.update_diff)}
        ${renderSynthesisCardHtml(detail)}
        ${renderGovernanceCardHtml(detail)}
        ${renderParcelOwnersCardHtml(detail, { status: "loading" })}
        ${renderMapCardHtml(detail, activeMapMode)}

        <div class="schema-controls">
          <div class="schema-meter">
            Exhaustivité SDES : <strong>${detail.filled_columns} / ${detail.total_columns}</strong> colonnes renseignées (100 % du schéma officiel exposé)
          </div>
          <div class="schema-actions">
            <input
              type="search"
              id="detail-field-search"
              class="detail-field-search"
              value="${escapeHtml(detailFieldQuery)}"
              placeholder="Rechercher parmi les ${detail.total_columns} colonnes (SIREN, SURF, CADASTRE...)"
              aria-label="Rechercher parmi toutes les colonnes de la fiche"
            />
            <button type="button" class="btn-toggle-empty" id="btn-toggle-empty-fields">
              ${
                store.showEmptyFields
                  ? "Afficher uniquement les renseignées"
                  : `Afficher toutes les colonnes (${detail.total_columns}/${detail.total_columns})`
              }
            </button>
          </div>
        </div>

        <div class="cat-jump-pills" id="detail-jump-pills">${buildJumpPillsHtml(detail)}</div>
        <div id="detail-categories-wrap">${buildCategoriesHtml(detail, detailFieldQuery)}</div>

        <details class="detail-card">
          <summary style="cursor:pointer; font-weight:700;">
            Voir les données brutes API DiDo (JSON — ${detail.total_columns} clés)
          </summary>
          <div style="margin-top:8px;">
            <button type="button" class="btn-nav-step" id="btn-copy-raw-json">Copier le JSON brut</button>
          </div>
          <pre class="raw-json-pre">${escapeHtml(JSON.stringify(detail.raw_api_row, null, 2))}</pre>
        </details>
      </div>

      <div class="detail-side-col">
        ${renderApplicantSideCardHtml(detail)}
        ${renderMixedSiblingCardHtml(detail)}
        ${renderTimelineCardHtml(detail)}
        ${renderTraceabilityCardHtml(detail)}
      </div>
    </div>
  `;

  bindDetailEvents(body, detail);
  loadDetailParcelOwners(detail);
}

function bindParcelOwnersCardEvents(cardEl, detail) {
  cardEl.querySelectorAll("[data-copy-siren]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const siren = btn.dataset.copySiren || "";
      if (siren) copyToClipboard(siren, `SIREN ${siren} copié !`);
    });
  });
  cardEl.querySelector("#btn-retry-parcel-owners")?.addEventListener("click", () => {
    loadDetailParcelOwners(detail);
  });
}

async function loadDetailParcelOwners(detail) {
  if (parcelOwnersAbortController) {
    parcelOwnersAbortController.abort();
    parcelOwnersAbortController = null;
  }
  const cardEl = document.getElementById("detail-parcel-owners-card");
  if (!cardEl || !detail) return;

  const commCode = resolveExactPlmCommCode(detail.summary?.comm_code, detail.summary?.permit_id);
  const validParcels = (Array.isArray(detail.cadastral_parcels) ? detail.cadastral_parcels : []).filter(
    (p) => p && p.section && p.section !== "—" && p.numero && p.numero !== "—"
  );
  if (!commCode || validParcels.length === 0) {
    cardEl.innerHTML = renderParcelOwnersCardInnerHtml(detail, { status: "idle" });
    return;
  }

  const parcelSpecs = validParcels
    .slice(0, 3)
    .map((p) => `${commCode}:${String(p.section).trim()}:${String(p.numero).trim()}`);
  const applicantSiren = detail.applicant_card?.siren || detail.summary?.applicant_siren || null;

  cardEl.innerHTML = renderParcelOwnersCardInnerHtml(detail, { status: "loading" });
  const ac = new AbortController();
  parcelOwnersAbortController = ac;

  try {
    const data = await fetchParcelOwners({ parcels: parcelSpecs, applicantSiren }, ac.signal);
    if (ac.signal.aborted || currentDetailData !== detail) return;
    const liveCard = document.getElementById("detail-parcel-owners-card");
    if (!liveCard) return;
    liveCard.innerHTML = renderParcelOwnersCardInnerHtml(detail, { status: "ready", data });
    bindParcelOwnersCardEvents(liveCard, detail);
  } catch (err) {
    if (err.name === "AbortError" || currentDetailData !== detail) return;
    const liveCard = document.getElementById("detail-parcel-owners-card");
    if (!liveCard) return;
    liveCard.innerHTML = renderParcelOwnersCardInnerHtml(detail, {
      status: "error",
      message: err.message,
    });
    bindParcelOwnersCardEvents(liveCard, detail);
  }
}

export async function copyCurrentAgentMarkdown() {
  if (!currentDetailData?.agent_markdown) return;
  await copyToClipboard(
    currentDetailData.agent_markdown,
    "Fiche Synthèse Markdown (mode Agent) copiée !"
  );
}

export async function openProjectDetailByIndex(flatIndex) {
  const items = store.searchResult?.items || [];
  if (flatIndex < 0 || flatIndex >= items.length) return;
  store.activeDetailIndex = flatIndex;

  const prevBtn = document.getElementById("btn-prev-project");
  const nextBtn = document.getElementById("btn-next-project");
  const posEl = document.getElementById("detail-nav-pos");
  if (prevBtn) prevBtn.disabled = flatIndex <= 0;
  if (nextBtn) nextBtn.disabled = flatIndex >= items.length - 1;
  if (posEl) posEl.textContent = `Projet ${flatIndex + 1} / ${formatIntFr(items.length)}`;

  const item = items[flatIndex];
  await openProjectDetailDirect(item.dataset, item.permit_id, true, item);
}

export async function openProjectDetailDirect(dataset, permitId, keepIndex = false, contextItem = null) {
  detailFieldQuery = "";
  activeMapMode = "roadmap";
  currentDetailData = null;
  setAgentCopyEnabled(false);

  if (!keepIndex) {
    store.activeDetailIndex = -1;
    const prevBtn = document.getElementById("btn-prev-project");
    const nextBtn = document.getElementById("btn-next-project");
    const posEl = document.getElementById("detail-nav-pos");
    if (prevBtn) prevBtn.disabled = true;
    if (nextBtn) nextBtn.disabled = true;
    if (posEl) posEl.textContent = `${dataset} · ${permitId}`;
  }

  document.getElementById("detail-backdrop")?.classList.remove("hidden");
  document.getElementById("detail-modal")?.classList.remove("hidden");
  document.body.style.overflow = "hidden";

  const body = document.getElementById("detail-modal-body");
  if (body) {
    body.innerHTML = `<div class="detail-card"><p>Chargement de la fiche exhaustive (${escapeHtml(permitId)})…</p></div>`;
  }

  if (detailAbortController) detailAbortController.abort();
  detailAbortController = new AbortController();

  try {
    const detail = await detailFetcher(dataset, permitId, detailAbortController.signal, contextItem);
    currentDetailData = detail;
    setAgentCopyEnabled(Boolean(detail?.agent_markdown));
    renderDetailBody(detail);
  } catch (err) {
    if (err.name === "AbortError") return;
    currentDetailData = null;
    setAgentCopyEnabled(false);
    if (body) {
      body.innerHTML = `<div class="detail-card"><h3>Erreur de chargement</h3><p>${escapeHtml(err.message)}</p></div>`;
    }
  }
}
