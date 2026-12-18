/**
 * Rendu RNE / INPI (dirigeants, sociétés mères niveau 2) et fiche Demandeur / Maître d'ouvrage.
 */

import {
  buildQuickCompanyUrls,
  escapeHtml,
  formatSiren,
  formatSiret,
} from "./formatters.js";

function renderPersonRowHtml(p) {
  const links = p.links || {};
  return `
    <div class="gov-person-row">
      <div class="gov-person-info">
        <div class="gov-person-name">${escapeHtml(p.full_name)}</div>
        <div class="gov-person-meta">
          <span class="gov-role-pill">${escapeHtml(p.qualite || "Dirigeant")}</span>
          ${p.annee_de_naissance ? `<span>Né(e) ${escapeHtml(p.annee_de_naissance)}</span>` : ""}
        </div>
      </div>
      <div class="gov-person-links">
        ${
          links.google_url
            ? `<a class="gov-link-btn" href="${escapeHtml(links.google_url)}" target="_blank" rel="noopener noreferrer">Google &#8599;</a>`
            : ""
        }
        ${
          links.linkedin_url
            ? `<a class="gov-link-btn gov-link-btn--li" href="${escapeHtml(links.linkedin_url)}" target="_blank" rel="noopener noreferrer">LinkedIn &#8599;</a>`
            : ""
        }
        ${
          links.google_linkedin_url
            ? `<a class="gov-link-btn" href="${escapeHtml(links.google_linkedin_url)}" target="_blank" rel="noopener noreferrer" title="Recherche Google ciblée sur LinkedIn">Google &#8594; LI &#8599;</a>`
            : ""
        }
      </div>
    </div>
  `;
}

function renderParentStructureCardHtml(m) {
  const links = m.links || {};
  const parent = m.parent_company;
  const pLeaders = parent?.dirigeants_physiques || [];
  const pMoraux = parent?.dirigeants_moraux || [];
  const sirenClean = m.siren || "";
  const primaryLeaders = pLeaders.slice(0, 6);
  const extraLeaders = pLeaders.slice(6);

  return `
    <div class="gov-parent-card">
      <div class="gov-parent-head">
        <div class="gov-parent-title-wrap">
          <div class="gov-parent-name">${escapeHtml(m.denomination)}</div>
          <span class="gov-role-pill gov-role-pill--strong">${escapeHtml(m.qualite || "Mandataire")}</span>
        </div>
        ${
          sirenClean
            ? `
          <div class="gov-parent-ids">
            <span class="siren-badge">SIREN ${escapeHtml(formatSiren(sirenClean))}</span>
            <button type="button" class="btn-copy-chip" data-copy-text="${escapeHtml(sirenClean)}" title="Copier SIREN">Copier</button>
            <button type="button" class="btn-copy-chip btn-copy-chip--blue" data-filter-siren-val="${escapeHtml(sirenClean)}" title="Voir les permis Sitadel de cette structure">Permis Sitadel</button>
          </div>
        `
            : ""
        }
      </div>

      ${
        parent?.siege_adresse || parent?.date_creation
          ? `
        <div class="gov-parent-meta">
          ${parent.siege_adresse ? `<span>${escapeHtml(parent.siege_adresse)}</span>` : ""}
          ${parent.date_creation ? `<span> · Créée le ${escapeHtml(parent.date_creation)}</span>` : ""}
        </div>
      `
          : ""
      }

      <div class="gov-links-row">
        ${links.google_url ? `<a class="gov-link-btn" href="${escapeHtml(links.google_url)}" target="_blank" rel="noopener noreferrer">Google &#8599;</a>` : ""}
        ${links.linkedin_company_url ? `<a class="gov-link-btn gov-link-btn--li" href="${escapeHtml(links.linkedin_company_url)}" target="_blank" rel="noopener noreferrer">LinkedIn &#8599;</a>` : ""}
        ${links.google_linkedin_url ? `<a class="gov-link-btn" href="${escapeHtml(links.google_linkedin_url)}" target="_blank" rel="noopener noreferrer">Google &#8594; LI &#8599;</a>` : ""}
        ${links.inpi_url ? `<a class="gov-link-btn gov-link-btn--inpi" href="${escapeHtml(links.inpi_url)}" target="_blank" rel="noopener noreferrer">Data INPI &#8599;</a>` : ""}
        ${links.annuaire_url ? `<a class="gov-link-btn" href="${escapeHtml(links.annuaire_url)}" target="_blank" rel="noopener noreferrer">Annuaire &#8599;</a>` : ""}
      </div>

      ${
        pLeaders.length
          ? `
        <div class="gov-subleaders-box">
          <div class="gov-subleaders-title">
            Dirigeants de cette structure mère (${pLeaders.length})
          </div>
          <div class="gov-persons-list">
            ${primaryLeaders.map(renderPersonRowHtml).join("")}
          </div>
          ${
            extraLeaders.length
              ? `
            <details class="gov-more-leaders">
              <summary>Voir les ${extraLeaders.length} autre(s) mandataire(s)</summary>
              <div class="gov-persons-list" style="margin-top:8px;">
                ${extraLeaders.map(renderPersonRowHtml).join("")}
              </div>
            </details>
          `
              : ""
          }
        </div>
      `
          : parent
          ? `<div class="gov-empty-note">Aucun dirigeant personne physique publié au RNE pour cette structure mère (voir Data INPI / Google).</div>`
          : ""
      }

      ${
        pMoraux.length
          ? `
        <div class="gov-lvl2-note">
          Holding(s) niveau 2 : ${pMoraux
            .map((h) => `${escapeHtml(h.denomination)}${h.siren ? ` (${escapeHtml(h.siren)})` : ""} — ${escapeHtml(h.qualite)}`)
            .join(" ; ")}
        </div>
      `
          : ""
      }
    </div>
  `;
}

export function renderGovernanceCardHtml(detail) {
  const app = detail.applicant;
  const gov = detail.company_governance;
  if (app?.is_anonymized && !gov?.found) return "";
  if (!app?.siren && !gov) return "";

  const sirenClean = gov?.siren || app?.siren || "";
  const compName = gov?.nom_complet || app?.denom || `SIREN ${sirenClean}`;
  const quickFallback = buildQuickCompanyUrls(compName, sirenClean, "");
  const fallbackInpi = sirenClean ? `https://data.inpi.fr/entreprises/${encodeURIComponent(sirenClean)}` : "";
  const fallbackAnnuaire = sirenClean
    ? `https://annuaire-entreprises.data.gouv.fr/entreprise/${encodeURIComponent(sirenClean)}`
    : "";

  const links = gov?.links || {
    google_url: quickFallback.googleUrl,
    linkedin_company_url: quickFallback.linkedinUrl,
    inpi_url: fallbackInpi,
    annuaire_url: fallbackAnnuaire,
  };

  if (!gov || !gov.found) {
    return `
      <div class="detail-card detail-gov-card" id="detail-governance-card">
        <div class="gov-header">
          <div>
            <h3>Dirigeants &amp; Structures derrière la société (RNE / INPI)</h3>
            <p class="synthesis-p">Fiche RNE/INPI non retrouvée automatiquement sur ce SIREN (${escapeHtml(sirenClean)}).</p>
          </div>
        </div>
        <div class="gov-links-row">
          ${links.google_url ? `<a class="gov-link-btn" href="${escapeHtml(links.google_url)}" target="_blank" rel="noopener noreferrer">Google &#8599;</a>` : ""}
          ${links.linkedin_company_url ? `<a class="gov-link-btn gov-link-btn--li" href="${escapeHtml(links.linkedin_company_url)}" target="_blank" rel="noopener noreferrer">LinkedIn &#8599;</a>` : ""}
          ${links.inpi_url ? `<a class="gov-link-btn gov-link-btn--inpi" href="${escapeHtml(links.inpi_url)}" target="_blank" rel="noopener noreferrer">Data INPI &#8599;</a>` : ""}
          ${links.annuaire_url ? `<a class="gov-link-btn" href="${escapeHtml(links.annuaire_url)}" target="_blank" rel="noopener noreferrer">Annuaire &#8599;</a>` : ""}
        </div>
      </div>
    `;
  }

  const moraux = gov.dirigeants_moraux || [];
  const phys = gov.dirigeants_physiques || [];
  const primaryPhys = phys.slice(0, 10);
  const extraPhys = phys.slice(10);

  return `
    <div class="detail-card detail-gov-card" id="detail-governance-card">
      <div class="gov-header">
        <div>
          <div class="gov-title-row">
            <h3>Dirigeants &amp; Structures derrière la société (RNE / INPI)</h3>
            ${gov.is_sccv ? `<span class="gov-sccv-badge">SCCV</span>` : ""}
          </div>
          <div class="gov-meta-line">
            <strong>${escapeHtml(gov.nom_complet || compName)}</strong>
            ${gov.date_creation ? ` · Créée le ${escapeHtml(gov.date_creation)}` : ""}
            ${gov.date_mise_a_jour_rne ? ` · MAJ RNE ${escapeHtml(gov.date_mise_a_jour_rne)}` : ""}
            ${gov.siege_adresse ? ` · Siège : ${escapeHtml(gov.siege_adresse)}` : ""}
          </div>
        </div>
      </div>

      <div class="gov-links-row">
        ${links.google_url ? `<a class="gov-link-btn" href="${escapeHtml(links.google_url)}" target="_blank" rel="noopener noreferrer">Google société &#8599;</a>` : ""}
        ${links.linkedin_company_url ? `<a class="gov-link-btn gov-link-btn--li" href="${escapeHtml(links.linkedin_company_url)}" target="_blank" rel="noopener noreferrer">LinkedIn société &#8599;</a>` : ""}
        ${links.google_linkedin_url ? `<a class="gov-link-btn" href="${escapeHtml(links.google_linkedin_url)}" target="_blank" rel="noopener noreferrer">Google &#8594; LinkedIn &#8599;</a>` : ""}
        ${links.inpi_url ? `<a class="gov-link-btn gov-link-btn--inpi" href="${escapeHtml(links.inpi_url)}" target="_blank" rel="noopener noreferrer">Data INPI &#8599;</a>` : ""}
        ${links.annuaire_url ? `<a class="gov-link-btn" href="${escapeHtml(links.annuaire_url)}" target="_blank" rel="noopener noreferrer">Annuaire &#8599;</a>` : ""}
      </div>

      ${
        moraux.length
          ? `
        <div class="gov-section">
          <h4 class="gov-section-title">
            Structures dirigeantes / associées — Personnes morales (${moraux.length})
          </h4>
          <div class="gov-parents-list">
            ${moraux.map(renderParentStructureCardHtml).join("")}
          </div>
        </div>
      `
          : ""
      }

      ${
        phys.length
          ? `
        <div class="gov-section">
          <h4 class="gov-section-title">
            Dirigeants directs — Personnes physiques (${phys.length})
          </h4>
          <div class="gov-persons-list">
            ${primaryPhys.map(renderPersonRowHtml).join("")}
          </div>
          ${
            extraPhys.length
              ? `
            <details class="gov-more-leaders">
              <summary>Voir les ${extraPhys.length} autre(s) dirigeant(s)</summary>
              <div class="gov-persons-list" style="margin-top:8px;">
                ${extraPhys.map(renderPersonRowHtml).join("")}
              </div>
            </details>
          `
              : ""
          }
        </div>
      `
          : ""
      }

      ${
        !moraux.length && !phys.length
          ? `<p class="synthesis-p">Aucun mandataire (personne physique ou morale) publié au RNE pour ce SIREN. Consultez Data INPI ou Google ci-dessus.</p>`
          : ""
      }

      <div class="gov-source-foot">Source : ${escapeHtml(gov.source_label || "RNE / INPI via API Recherche d'Entreprises")}</div>
    </div>
  `;
}

export function renderApplicantSideCardHtml(detail) {
  const app = detail.applicant;
  const sirenFmt = formatSiren(app.siren);
  const siretFmt = formatSiret(app.siret);
  const quickFallback = buildQuickCompanyUrls(app.denom, app.siren, app.localite);

  return `
    <div class="detail-card">
      <div class="applicant-box-title">
        ${app.is_anonymized ? "Demandeur protégé (RGPD)" : escapeHtml(app.denom || "Personne morale")}
      </div>
      <div class="applicant-meta">
        ${
          app.is_anonymized
            ? `<div>${escapeHtml(app.rgpd_notice)}</div>`
            : `
              <div class="applicant-id-row">
                <span><strong>SIREN :</strong></span>
                ${
                  app.siren
                    ? `<span class="siren-badge">${escapeHtml(sirenFmt)}</span>
                       <button type="button" class="btn-copy-chip" data-copy-text="${escapeHtml(app.siren)}" title="Copier le SIREN">Copier</button>`
                    : `<span>—</span>`
                }
              </div>
              <div class="applicant-id-row">
                <span><strong>SIRET :</strong></span>
                ${
                  app.siret
                    ? `<span class="mono-cell">${escapeHtml(siretFmt)}</span>
                       <button type="button" class="btn-copy-chip" data-copy-text="${escapeHtml(app.siret)}" title="Copier le SIRET">Copier</button>`
                    : `<span>—</span>`
                }
              </div>
              <div>
                <strong>NAF / APE :</strong> ${escapeHtml(app.ape ? `${app.ape} — ${app.ape_label || "Code NAF"}` : "—")}
                ${app.ape_section ? `<div class="tl-meta">${escapeHtml(app.ape_section)}</div>` : ""}
              </div>
              <div>
                <strong>Cat. juridique :</strong> ${escapeHtml(app.cj_code ? `Code ${app.cj_code}` : "—")}
                ${app.cj_note ? `<div class="tl-meta">${escapeHtml(app.cj_note)}</div>` : ""}
              </div>
            `
        }
        ${app.localite || app.postal_code ? `<div><strong>Ville demandeur :</strong> ${escapeHtml(`${app.postal_code || ""} ${app.localite || ""}`.trim())}</div>` : ""}
        <div><strong>Recours architecte :</strong> ${escapeHtml(app.rec_archi)}</div>
      </div>

      ${
        !app.is_anonymized && app.siren
          ? `
        <div class="applicant-actions">
          ${
            detail.company_governance?.found
              ? `
            <button type="button" class="btn-nav-step" id="btn-jump-governance">
              Voir ${(detail.company_governance.dirigeants_moraux || []).length} structure(s) &middot; ${
                  (detail.company_governance.dirigeants_physiques || []).length +
                  (detail.company_governance.resolved_parent_leaders_count || 0)
                } dirigeant(s) &#8595;
            </button>
          `
              : ""
          }
          <button type="button" class="btn-pm btn-pm--primary" id="btn-filter-by-siren">
            Voir tous les permis de ce SIREN
          </button>
          <div class="applicant-links-grid">
            <a class="btn-annuaire-link" href="${escapeHtml(
              detail.company_governance?.links?.google_url || quickFallback.googleUrl
            )}" target="_blank" rel="noopener noreferrer">Google &#8599;</a>
            <a class="btn-annuaire-link" href="${escapeHtml(
              detail.company_governance?.links?.linkedin_company_url || quickFallback.linkedinUrl
            )}" target="_blank" rel="noopener noreferrer">LinkedIn &#8599;</a>
            <a class="btn-annuaire-link" href="https://data.inpi.fr/entreprises/${escapeHtml(app.siren)}" target="_blank" rel="noopener noreferrer">Data INPI &#8599;</a>
            <a class="btn-annuaire-link" href="${escapeHtml(app.annuaire_url)}" target="_blank" rel="noopener noreferrer">Annuaire &#8599;</a>
          </div>
        </div>
      `
          : ""
      }

      <button type="button" class="btn-seloger-action" id="btn-side-copy-md">
        Exporter Fiche Synthèse (Markdown)
      </button>
    </div>
  `;
}
