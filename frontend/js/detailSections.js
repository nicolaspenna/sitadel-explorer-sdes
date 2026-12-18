/**
 * Constructeurs de sections HTML pour la fiche projet (Hero, Synthèse, Carte Google Maps, Catégories, Chronologie).
 */

import { escapeHtml } from "./formatters.js";
import { store } from "./state.js";

function iconSvg(kind) {
  if (kind === "home") {
    return `<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/></svg>`;
  }
  if (kind === "building") {
    return `<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="4" y="2" width="16" height="20" rx="2"/><path d="M9 22v-4h6v4"/><path d="M8 6h.01M16 6h.01M12 6h.01M12 10h.01M12 14h.01M16 10h.01M16 14h.01M8 10h.01M8 14h.01"/></svg>`;
  }
  if (kind === "land") {
    return `<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 22v-7"/><path d="M9 9a3 3 0 0 1 6 0c0 2-3 3-3 3s-3-1-3-3z"/><path d="M4 22h16"/></svg>`;
  }
  if (kind === "demolish") {
    return `<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>`;
  }
  if (kind === "calendar") {
    return `<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="18" height="18" rx="2" ry="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>`;
  }
  return `<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M9 21V9"/></svg>`;
}

export function buildJumpPillsHtml(detail) {
  return detail.categories
    .map(
      (cat) => `
      <button type="button" class="cat-jump-pill" data-jump-cat="${cat.id}">
        ${escapeHtml(cat.label)} (${cat.filled_count}/${cat.total_count})
      </button>
    `
    )
    .join("");
}

export function buildCategoriesHtml(detail, detailFieldQuery) {
  const qNorm = detailFieldQuery.trim().toLowerCase();
  const hasSearch = qNorm.length > 0;

  const blocks = detail.categories
    .map((cat) => {
      if (cat.id === "cadastre" && !store.showEmptyFields && !hasSearch) {
        return `
          <div class="detail-card" id="detail-cat-${cat.id}">
            <h3>${escapeHtml(cat.label)} (${detail.cadastral_parcels.length} parcelle(s) renseignée(s))</h3>
            ${
              detail.cadastral_parcels.length
                ? `<table class="parcel-table">
                    <thead><tr><th>#</th><th>Section cadastrale</th><th>Numéro de parcelle</th></tr></thead>
                    <tbody>
                      ${detail.cadastral_parcels
                        .map(
                          (p) =>
                            `<tr><td>${escapeHtml(p.index)}</td><td class="mono-cell">${escapeHtml(p.section)}</td><td class="mono-cell">${escapeHtml(p.numero)}</td></tr>`
                        )
                        .join("")}
                    </tbody>
                  </table>`
                : `<p class="synthesis-p">Aucune référence cadastrale renseignée sur ce dossier.</p>`
            }
          </div>
        `;
      }

      const baseFields =
        hasSearch || store.showEmptyFields
          ? cat.fields
          : cat.fields.filter((f) => !f.is_empty);

      const visibleFields = hasSearch
        ? baseFields.filter((f) => {
            const hay = `${f.name} ${f.label} ${f.display_value} ${f.code_label || ""} ${f.raw_value ?? ""}`.toLowerCase();
            return hay.includes(qNorm);
          })
        : baseFields;

      if (!visibleFields.length) return "";

      return `
        <div class="detail-card" id="detail-cat-${cat.id}">
          <h3>${escapeHtml(cat.label)} <span class="facet-option-count">(${cat.filled_count}/${cat.total_count} renseignés)</span></h3>
          <div class="cat-fields-grid">
            ${visibleFields
              .map(
                (f) => `
              <div class="field-row ${f.is_empty ? "is-empty" : ""}" title="${escapeHtml(f.observations || "")}">
                <div class="field-label-line">
                  <span>${escapeHtml(f.label)}</span>
                  <span class="field-tech-name">${escapeHtml(f.name)}</span>
                </div>
                <div class="field-value-line">
                  <span>${escapeHtml(f.display_value)}</span>
                  ${
                    f.code_label && f.raw_value !== null && f.raw_value !== undefined
                      ? `<span class="field-raw-badge">code: ${escapeHtml(String(f.raw_value))}</span>`
                      : ""
                  }
                </div>
                ${f.note ? `<div class="field-note">${escapeHtml(f.note)}</div>` : ""}
              </div>
            `
              )
              .join("")}
          </div>
        </div>
      `;
    })
    .filter(Boolean)
    .join("");

  return (
    blocks ||
    `<div class="detail-card"><p class="synthesis-p">Aucun champ ne correspond à « ${escapeHtml(detailFieldQuery)} ».</p></div>`
  );
}

export function renderHeroHtml(detail) {
  const s = detail.summary;
  const locDisplay = s.commune_name || s.localite || `Commune ${s.comm_code || ""}`;
  const locHeader = `${locDisplay}${s.postal_code ? ` (${s.postal_code})` : ""}${s.dep_label ? ` — ${s.dep_label}` : ""}`;

  return `
    <div class="detail-hero-wrap">
      <div class="detail-hero" style="background: linear-gradient(135deg, #0f172a 0%, ${escapeHtml(s.accent_color)} 135%);">
        <div class="detail-hero-badges">
          <span class="hero-pill">${escapeHtml(s.dataset_label)}</span>
          ${s.permit_type_label ? `<span class="hero-pill">${escapeHtml(s.permit_type_label)}</span>` : ""}
          <span class="badge-status badge-status--${s.etat_code ?? 2}">${escapeHtml(s.etat_label)}</span>
        </div>
        <h1 id="detail-modal-title">${escapeHtml(locHeader)}</h1>
        <div class="detail-hero-sub">${escapeHtml(s.address_line || "Adresse précise non renseignée")}</div>
        <div class="detail-hero-id">
          <span>Dossier n° ${escapeHtml(s.permit_id)}</span>
          <span>· INSEE ${escapeHtml(s.comm_code || "—")}</span>
        </div>
      </div>

      <div class="kpi-strip">
        ${detail.kpis
          .map(
            (kpi) => `
          <div class="kpi-box">
            <div class="kpi-icon">${iconSvg(kpi.icon)}</div>
            <div class="kpi-lbl">${escapeHtml(kpi.label)}</div>
            <div class="kpi-val">${escapeHtml(kpi.value)}</div>
          </div>
        `
          )
          .join("")}
      </div>
    </div>
  `;
}

export function renderSynthesisCardHtml(detail) {
  return `
    <div class="detail-card">
      <h2>${escapeHtml(detail.synthesis_title)}</h2>
      ${detail.synthesis_paragraphs
        .map((p) => `<p class="synthesis-p">${escapeHtml(p)}</p>`)
        .join("")}
    </div>
  `;
}

export function renderUpdateDiffCardHtml(updateDiff) {
  if (!updateDiff) return "";
  const isNew = updateDiff.change_type === "new";
  if (isNew) {
    return `
      <div class="detail-card detail-diff-card detail-diff-card--new" id="detail-diff-card">
        <div class="detail-diff-head">
          <h3>Nouveau projet — Millésime ${escapeHtml(updateDiff.millesime)}</h3>
          <span class="diff-pill diff-pill--new">Nouveau vs ${escapeHtml(updateDiff.prev_millesime)}</span>
        </div>
        <p class="synthesis-p">${escapeHtml(updateDiff.change_summary || "Dossier absent du millésime précédent.")}</p>
      </div>
    `;
  }

  const fields = updateDiff.changed_fields || [];
  return `
    <div class="detail-card detail-diff-card detail-diff-card--updated" id="detail-diff-card">
      <div class="detail-diff-head">
        <h3>Évolutions détectées (${escapeHtml(updateDiff.prev_millesime)} &rarr; ${escapeHtml(updateDiff.millesime)})</h3>
        <span class="diff-pill diff-pill--updated">${fields.length} champ(s) modifié(s)</span>
      </div>
      ${
        fields.length
          ? `
        <table class="detail-diff-table">
          <thead>
            <tr>
              <th>Colonne</th>
              <th>Millésime ${escapeHtml(updateDiff.prev_millesime)}</th>
              <th>Millésime ${escapeHtml(updateDiff.millesime)}</th>
            </tr>
          </thead>
          <tbody>
            ${fields
              .map(
                (f) => `
              <tr>
                <td>
                  <strong>${escapeHtml(f.label)}</strong>
                  <div class="field-tech-name">${escapeHtml(f.col)}</div>
                </td>
                <td><span class="detail-diff-old">${escapeHtml(f.old_display)}</span></td>
                <td><span class="detail-diff-new">${escapeHtml(f.new_display)}</span></td>
              </tr>
            `
              )
              .join("")}
          </tbody>
        </table>
      `
          : `<p class="synthesis-p">${escapeHtml(updateDiff.change_summary || "Mise à jour enregistrée.")}</p>`
      }
    </div>
  `;
}

export function renderMapCardHtml(detail, activeMapMode) {
  const lm = detail.location_map;
  const s = detail.summary;
  if (!lm || !lm.available) {
    return `
      <div class="detail-card">
        <h3>Localisation du terrain — Google Maps</h3>
        <p class="synthesis-p">Coordonnées territoriales insuffisantes pour générer une carte sur ce dossier.</p>
      </div>
    `;
  }

  const modeUrls = {
    roadmap: lm.embed_url_roadmap,
    satellite: lm.embed_url_satellite,
    hybrid: lm.embed_url_hybrid,
  };
  const currentUrl = modeUrls[activeMapMode] || lm.embed_url_roadmap;

  return `
    <div class="detail-card detail-map-card" id="detail-map-card">
      <div class="map-card-head">
        <div class="map-card-titles">
          <h3>Localisation du terrain — Google Maps</h3>
          <span class="map-precision-badge map-precision--${escapeHtml(lm.precision)}">
            ${escapeHtml(lm.precision_label)}
          </span>
        </div>
        <div class="map-mode-switch" role="group" aria-label="Mode de vue Google Maps">
          <button type="button" class="map-mode-btn ${activeMapMode === "roadmap" ? "active" : ""}" data-map-mode="roadmap">Plan</button>
          <button type="button" class="map-mode-btn ${activeMapMode === "satellite" ? "active" : ""}" data-map-mode="satellite">Satellite</button>
          <button type="button" class="map-mode-btn ${activeMapMode === "hybrid" ? "active" : ""}" data-map-mode="hybrid">Hybride</button>
        </div>
      </div>

      <div class="detail-map-frame-wrap">
        <iframe
          id="detail-gmap-iframe"
          class="detail-map-iframe"
          src="${escapeHtml(currentUrl)}"
          title="Localisation Google Maps du terrain (${escapeHtml(s.permit_id)})"
          loading="lazy"
          referrerpolicy="no-referrer-when-downgrade"
          allowfullscreen
        ></iframe>
      </div>

      <div class="detail-map-footer">
        <div class="detail-map-meta">
          <div><strong>Adresse / Zone ciblée :</strong> ${escapeHtml(lm.address_display || lm.query)}</div>
          ${lm.parcel_preview ? `<div class="mono-cell">Parcelles cadastrales : ${escapeHtml(lm.parcel_preview)}</div>` : ""}
        </div>
        <div class="detail-map-actions">
          <button type="button" class="btn-nav-step" id="btn-copy-map-address">Copier l'adresse</button>
          <a class="btn-map-external" href="${escapeHtml(lm.google_maps_url)}" target="_blank" rel="noopener noreferrer">
            Ouvrir dans Google Maps &#8599;
          </a>
        </div>
      </div>
    </div>
  `;
}

export function renderMixedSiblingCardHtml(detail) {
  if (!detail.mixed_permit_sibling) return "";
  return `
    <div class="detail-card" style="border-left: 4px solid var(--brand-blue);">
      <h3>Projet mixte détecté</h3>
      <p class="synthesis-p">
        Ce numéro de dossier (${escapeHtml(detail.summary.permit_id)}) est également présent dans le fichier
        <strong>${escapeHtml(detail.mixed_permit_sibling.dataset_label)}</strong>.
      </p>
      <button type="button" class="btn-pm btn-pm--primary" id="btn-open-sibling">
        Ouvrir la fiche ${escapeHtml(detail.mixed_permit_sibling.dataset_label)}
      </button>
    </div>
  `;
}

export function renderTimelineCardHtml(detail) {
  return `
    <div class="detail-card">
      <h3>Chronologie Sitadel</h3>
      <div class="timeline-list">
        ${detail.timeline
          .map(
            (ev) => `
          <div class="tl-item ${ev.done ? "done" : ""} ${ev.cancelled ? "cancelled" : ""}">
            <div class="tl-lbl">${escapeHtml(ev.label)}</div>
            <div class="tl-date">${escapeHtml(ev.date)}</div>
            <div class="tl-meta">${escapeHtml(ev.meta)}</div>
          </div>
        `
          )
          .join("")}
      </div>
    </div>
  `;
}

export function renderTraceabilityCardHtml(detail) {
  return `
    <div class="detail-card">
      <h3>Traçabilité officielle SDES</h3>
      <div class="applicant-meta">
        <div><strong>Millésime :</strong> ${escapeHtml(detail.traceability.millesime)}</div>
        <div><strong>RID :</strong> <span class="mono-cell">${escapeHtml(detail.traceability.rid)}</span></div>
        <div><a href="${escapeHtml(detail.traceability.catalogue_url)}" target="_blank" rel="noopener noreferrer">Voir sur le catalogue SDES ↗</a></div>
        <div><a href="${escapeHtml(detail.traceability.api_query_url)}" target="_blank" rel="noopener noreferrer">Requête directe API DiDo ↗</a></div>
      </div>
    </div>
  `;
}
