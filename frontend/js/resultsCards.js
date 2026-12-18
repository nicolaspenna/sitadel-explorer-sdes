/**
 * Rendu des Vignettes (cartes) et aperçus dirigeants RNE / INPI partagés avec le tableau.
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
import { store } from "./state.js";

export function formatPrimaryKpi(item) {
  if (item.dataset === "logements") {
    const n = item.nb_logements;
    return {
      val: n !== null && n !== undefined ? `${formatIntFr(n)} lgt${n > 1 ? "s" : ""}` : "—",
      lbl: "Logements créés",
    };
  }
  if (item.dataset === "locaux") {
    return {
      val:
        item.surface_principale !== null
          ? `${formatIntFr(Math.round(item.surface_principale))} m²`
          : "—",
      lbl: "Surface locaux",
    };
  }
  if (item.dataset === "amenager") {
    return {
      val:
        item.superficie_terrain !== null
          ? `${formatIntFr(Math.round(item.superficie_terrain))} m²`
          : "—",
      lbl: "Surface terrain",
    };
  }
  return {
    val:
      item.emprise_sol_supprimee !== null
        ? `${formatIntFr(Math.round(item.emprise_sol_supprimee))} m²`
        : "—",
    lbl: "Emprise démolie",
  };
}

export function formatSecondaryKpi(item) {
  if (item.dataset === "logements") {
    return {
      val:
        item.surface_principale !== null
          ? `${formatIntFr(Math.round(item.surface_principale))} m²`
          : "—",
      lbl: "Surface habitation",
    };
  }
  if (item.dataset === "locaux") {
    return {
      val: item.destination_label || "—",
      lbl: "Destination",
    };
  }
  if (item.dataset === "amenager") {
    return {
      val:
        item.emprise_sol_creee !== null
          ? `${formatIntFr(Math.round(item.emprise_sol_creee))} m²`
          : "—",
      lbl: "Emprise créée",
    };
  }
  return {
    val:
      item.superficie_terrain !== null
        ? `${formatIntFr(Math.round(item.superficie_terrain))} m²`
        : "—",
    lbl: "Surface terrain",
  };
}

export function buildGovernancePreviewInner(siren) {
  if (!siren) return "";
  if (!(siren in store.companiesBySiren)) {
    return `<span class="gov-loading">Dirigeants RNE en cours...</span>`;
  }
  const gov = store.companiesBySiren[siren];
  if (!gov || !gov.found) {
    return `<span class="gov-loading">Fiche RNE non publiée · Google / LinkedIn ci-dessus</span>`;
  }
  const moraux = gov.dirigeants_moraux || [];
  const phys = gov.dirigeants_physiques || [];
  const sccvTag = gov.is_sccv ? `<span class="gov-preview-tag">SCCV</span>` : "";
  const lines = [];

  if (moraux.length > 0) {
    const mPreview = moraux
      .slice(0, 2)
      .map((m) => `${m.denomination} (${m.qualite})`)
      .join(" ; ");
    const mExtra = moraux.length > 2 ? ` +${moraux.length - 2} autre(s)` : "";
    lines.push(
      `<div class="gov-preview-line">${sccvTag}<span class="gov-preview-tag gov-preview-tag--moral">Structure${
        moraux.length > 1 ? "s" : ""
      }</span> <span>${escapeHtml(mPreview + mExtra)}</span></div>`
    );
  }

  if (phys.length > 0) {
    const pPreview = phys
      .slice(0, 2)
      .map((p) => `${p.full_name} (${p.qualite})`)
      .join(" ; ");
    const pExtra = phys.length > 2 ? ` +${phys.length - 2} autre(s)` : "";
    lines.push(
      `<div class="gov-preview-line">${!moraux.length ? sccvTag : ""}<span class="gov-preview-tag gov-preview-tag--phys">Dirigeant${
        phys.length > 1 ? "s" : ""
      }</span> <span>${escapeHtml(pPreview + pExtra)}</span></div>`
    );
  }

  if (!lines.length) {
    return `<div class="gov-preview-line">${sccvTag}<span class="gov-loading">Aucun dirigeant publié RNE</span></div>`;
  }
  return lines.join("");
}

function buildExtraChipsHtml(item) {
  const chips = [];
  if (
    item.superficie_terrain !== null &&
    item.superficie_terrain !== undefined &&
    item.dataset !== "amenager" &&
    item.dataset !== "demolir"
  ) {
    chips.push(`Terrain ${formatIntFr(Math.round(item.superficie_terrain))} m²`);
  }
  if (item.dataset === "logements" && (item.nb_logements_ind || item.nb_logements_col)) {
    chips.push(
      `${formatIntFr(item.nb_logements_ind || 0)} ind. / ${formatIntFr(item.nb_logements_col || 0)} col.`
    );
  }
  if (item.nb_logements_demolis) {
    chips.push(`${formatIntFr(item.nb_logements_demolis)} lgt(s) dém.`);
  }
  if (item.surface_demolie) {
    chips.push(`Démoli ${formatIntFr(Math.round(item.surface_demolie))} m²`);
  }
  if (item.rec_archi !== null && item.rec_archi !== undefined) {
    chips.push(`Archi : ${item.rec_archi ? "Oui" : "Non"}`);
  }
  if (item.agrivoltaique === 1) {
    chips.push("Photovoltaïque");
  }
  if (item.nb_niv_max) {
    chips.push(`Niv. max ${item.nb_niv_max}`);
  }
  if (item.cadastre_parcel_1) {
    chips.push(`Cadastre ${item.cadastre_parcel_1}`);
  }
  if (item.depot_date) {
    chips.push(`Dépôt ${formatDateFr(item.depot_date)}`);
  }
  if (item.doc_date) {
    chips.push(`DOC ${formatDateFr(item.doc_date)}`);
  }
  if (item.daact_date) {
    chips.push(`DAACT ${formatDateFr(item.daact_date)}`);
  }
  if (!chips.length) return "";
  return `<div class="card-extra-meta">${chips.map((c) => `<span class="meta-chip">${escapeHtml(c)}</span>`).join("")}</div>`;
}

function renderCardCompanyBox(item) {
  if (item.is_anonymized_applicant) {
    return `
      <div class="card-company-box is-anon">
        <span class="anon-pill">Particulier / Anonymisé (RGPD)</span>
      </div>
    `;
  }

  const rawSiren = extractSiren(item);
  const sirenFmt = formatSiren(rawSiren);
  const siretFmt = formatSiret(item.applicant_siret);
  const nafPart = item.applicant_ape
    ? `NAF ${item.applicant_ape}${item.applicant_ape_label ? ` · ${item.applicant_ape_label}` : ""}`
    : "";
  const cityPart = [item.applicant_postal_code, item.applicant_localite].filter(Boolean).join(" ");
  const subInfo = [nafPart, cityPart].filter(Boolean).join(" · ");
  const quickUrls = buildQuickCompanyUrls(item.applicant_name, rawSiren, item.applicant_localite);

  return `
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
          <span class="siren-badge" title="${siretFmt ? `SIRET : ${escapeHtml(siretFmt)}` : "Numéro SIREN"}">
            SIREN ${escapeHtml(sirenFmt)}
          </span>
          <button
            type="button"
            class="btn-inline-mini"
            data-copy-text="${escapeHtml(rawSiren)}"
            title="Copier le SIREN ${escapeHtml(rawSiren)}"
          >Copier</button>
          <button
            type="button"
            class="btn-inline-mini btn-inline-mini--blue"
            data-filter-siren="${escapeHtml(rawSiren)}"
            title="Voir tous les permis de ce SIREN"
          >Filtrer</button>
          <a
            class="btn-inline-link"
            href="${escapeHtml(quickUrls.googleUrl)}"
            target="_blank"
            rel="noopener noreferrer"
            title="Rechercher cette structure sur Google"
          >Google &#8599;</a>
          <a
            class="btn-inline-link btn-inline-link--li"
            href="${escapeHtml(quickUrls.linkedinUrl)}"
            target="_blank"
            rel="noopener noreferrer"
            title="Rechercher cette structure sur LinkedIn"
          >LinkedIn &#8599;</a>
        </div>
      `
          : ""
      }
      ${item.applicant_siret ? `<div class="card-company-sub mono-cell">SIRET ${escapeHtml(siretFmt)}</div>` : ""}
      ${subInfo ? `<div class="card-company-sub" title="${escapeHtml(subInfo)}">${escapeHtml(subInfo)}</div>` : ""}
      ${
        rawSiren
          ? `<div class="card-governance-preview" data-gov-siren="${escapeHtml(rawSiren)}">${buildGovernancePreviewInner(
              rawSiren
            )}</div>`
          : ""
      }
    </div>
  `;
}

export function renderCardHtml(item, flatIndex) {
  const k1 = formatPrimaryKpi(item);
  const k2 = formatSecondaryKpi(item);
  const locHeadline = item.localite
    ? `${item.localite}${item.postal_code ? ` (${item.postal_code})` : ""}`
    : `Commune ${item.comm_code || "?"}`;
  const depText = item.dep_label ? ` · ${item.dep_label} (${item.dep_code})` : "";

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
          <span class="badge-ds">${escapeHtml(item.dataset_label)}</span>
          ${item.permit_type ? `<span class="badge-type">${escapeHtml(item.permit_type)}</span>` : ""}
        </div>
        <span class="badge-status badge-status--${item.etat_code ?? 2}">${escapeHtml(item.etat_label)}</span>
      </div>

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

      ${buildExtraChipsHtml(item)}
      ${renderCardCompanyBox(item)}

      <div class="card-footer">
        <span class="card-id">Aut. ${escapeHtml(formatDateFr(item.auth_date))}</span>
        <span class="card-id">${escapeHtml(item.permit_id)} · INSEE ${escapeHtml(item.comm_code || "—")}</span>
      </div>
    </article>
  `;
}
