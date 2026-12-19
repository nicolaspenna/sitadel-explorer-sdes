/**
 * Rendu du tiroir latéral droit Patrimoine (style Pappers Immobilier : 4 onglets croisés).
 */

import { copyToClipboard, escapeHtml, formatDateFr, formatIntFr, formatSiren } from "./formatters.js";

function renderLinks(links, siren) {
  const parts = [];
  if (siren) {
    parts.push(`<button type="button" class="po-link-btn" data-copy-siren="${escapeHtml(siren)}">Copier</button>`);
  }
  if (links?.google_url) {
    parts.push(`<a class="po-link-pill" href="${escapeHtml(links.google_url)}" target="_blank" rel="noopener noreferrer">Google &#8599;</a>`);
  }
  if (links?.linkedin_company_url) {
    parts.push(`<a class="po-link-pill" href="${escapeHtml(links.linkedin_company_url)}" target="_blank" rel="noopener noreferrer">LinkedIn &#8599;</a>`);
  }
  if (links?.inpi_url) {
    parts.push(`<a class="po-link-pill" href="${escapeHtml(links.inpi_url)}" target="_blank" rel="noopener noreferrer">INPI &#8599;</a>`);
  }
  if (links?.annuaire_url) {
    parts.push(`<a class="po-link-pill" href="${escapeHtml(links.annuaire_url)}" target="_blank" rel="noopener noreferrer">Annuaire &#8599;</a>`);
  }
  return parts.length ? `<div class="po-links">${parts.join("")}</div>` : "";
}

function renderOwnersTab(profile) {
  const owners = profile.owners || [];
  if (owners.length === 0) {
    return `<div class="pat-empty">
      Aucun propriétaire personne morale identifié dans la base Majic pour cette parcelle (probable personne physique ou parcelle non référencée).
    </div>`;
  }
  return owners
    .map((o) => {
      const isSciOld = o.category === "sci" && ((o.age_years != null && o.age_years >= 10) || o.held_since_2019);
      const cls = isSciOld ? "pat-card pat-card--sci-old" : "pat-card pat-card--majic";
      const ageTxt = o.age_years != null ? `Créée ${formatDateFr(o.date_creation)} (${o.age_years} ans)` : o.date_creation ? `Créée ${formatDateFr(o.date_creation)}` : "";
      const metaBits = [
        o.code_droit_libelle || "",
        o.forme_juridique_abregee || o.forme_juridique_libelle || "",
        o.lot_count ? `${formatIntFr(o.lot_count)} ${o.lot_count > 1 ? "locaux" : "local"}` : "",
        o.contenance_m2 ? `${formatIntFr(o.contenance_m2)} m²` : "",
        ageTxt,
      ].filter(Boolean);
      const dirCount = (o.dirigeants_physiques?.length || 0) + (o.dirigeants_moraux?.length || 0);
      return `
        <article class="${cls}">
          <div class="pat-card-top">
            <span class="po-scope-tag">${escapeHtml(o.scope === "local" ? "Local" : "Parcelle")}</span>
            ${o.held_since_2019 ? `<span class="pat-badge pat-badge--old">Détenue ≤ 2019</span>` : ""}
            ${o.category === "sci" ? `<span class="pat-badge pat-badge--sci">SCI</span>` : ""}
            ${o.category === "sccv" ? `<span class="pat-badge pat-badge--sci">SCCV</span>` : ""}
            ${o.is_fictional_siren ? `<span class="pat-badge pat-badge--old">${escapeHtml(o.raw_siren || "U…")} fictif</span>` : ""}
          </div>
          <div class="pat-card-title">${escapeHtml(o.denomination)}</div>
          ${metaBits.length ? `<div class="pat-card-meta">${escapeHtml(metaBits.join(" · "))}</div>` : ""}
          ${o.siren ? `<div class="po-siren-chip">SIREN ${escapeHtml(formatSiren(o.siren))}</div>` : ""}
          ${
            dirCount > 0
              ? `<div class="pat-card-meta">Dirigeants : ${escapeHtml(
                  (o.dirigeants_physiques || [])
                    .slice(0, 2)
                    .map((d) => d.full_name || d.nom_complet || "")
                    .filter(Boolean)
                    .join(", ") || `${dirCount} personne(s) morale(s)`
                )}</div>`
              : ""
          }
          ${renderLinks(o.links, o.siren)}
        </article>
      `;
    })
    .join("");
}

function renderCompaniesTab(profile) {
  const list = profile.companies_at_address || [];
  if (list.length === 0) {
    return `<div class="pat-empty">Aucune entreprise domiciliée trouvée à cette adresse dans l'API RNE / INPI (rayon 40 m).</div>`;
  }
  return list
    .map((c) => {
      const ageTxt = c.age_years != null ? `Créée ${formatDateFr(c.date_creation)} (${c.age_years} ans)` : "";
      const meta = [c.nature_juridique ? `NJ ${c.nature_juridique}` : "", c.activite_principale || "", ageTxt, c.etat_administratif === "C" ? "Cessée" : "Active"].filter(Boolean);
      return `
        <article class="pat-card pat-card--inpi">
          <div class="pat-card-top">
            ${c.is_majic_owner ? `<span class="pat-badge pat-badge--sci">= Propriétaire Majic</span>` : `<span class="pat-badge pat-badge--inpi">Domiciliée INPI</span>`}
            ${c.category === "sci" ? `<span class="pat-badge pat-badge--old">SCI</span>` : ""}
            ${c.category === "sccv" ? `<span class="pat-badge pat-badge--sci">SCCV</span>` : ""}
          </div>
          <div class="pat-card-title">${escapeHtml(c.denomination)}</div>
          <div class="pat-card-meta">${escapeHtml(c.adresse || "")}</div>
          ${meta.length ? `<div class="pat-card-meta">${escapeHtml(meta.join(" · "))}</div>` : ""}
          <div class="po-siren-chip">SIREN ${escapeHtml(formatSiren(c.siren))}</div>
          ${renderLinks(c.links, c.siren)}
        </article>
      `;
    })
    .join("");
}

function renderPeopleTab(profile) {
  const list = profile.linked_people || [];
  if (list.length === 0) {
    return `<div class="pat-empty">Aucun dirigeant publié dans le RNE pour les structures rattachées à cette parcelle.</div>`;
  }
  return list
    .map((p) => {
      const born = p.annee_de_naissance ? `Né(e) ${p.annee_de_naissance}` : "";
      const meta = [p.qualite || "", born, p.company_name || ""].filter(Boolean);
      return `
        <article class="pat-card">
          <div class="pat-card-top">
            <span class="pat-badge ${p.relation.includes("Majic") ? "pat-badge--sci" : "pat-badge--inpi"}">${escapeHtml(p.relation)}</span>
            ${p.type === "morale" ? `<span class="pat-badge pat-badge--slate">Personne morale</span>` : ""}
          </div>
          <div class="pat-card-title">${escapeHtml(p.nom_complet)}</div>
          <div class="pat-card-meta">${escapeHtml(meta.join(" · "))}</div>
          ${renderLinks(p.links, p.type === "morale" ? p.company_siren : null)}
        </article>
      `;
    })
    .join("");
}

function renderPermitsTab(profile) {
  const list = profile.permits || [];
  if (list.length === 0) {
    return `<div class="pat-empty">Aucun permis Sitadel indexé sur cette parcelle dans l'onglet Carte.</div>`;
  }
  return list
    .map((it, idx) => {
      return `
        <article class="pat-card pat-card--permit">
          <div class="pat-card-top">
            <span class="pat-badge pat-badge--blue">${escapeHtml(it.dataset_label || it.dataset)}</span>
            <span class="pat-badge pat-badge--slate">${escapeHtml(it.etat_label || "")}</span>
          </div>
          <div class="pat-card-title">${escapeHtml(it.permit_id)} · ${escapeHtml(it.applicant_name || "Particulier")}</div>
          <div class="pat-card-meta">${escapeHtml(it.address_line || it.localite || "")} · Aut. ${escapeHtml(formatDateFr(it.auth_date))}</div>
          <button type="button" class="btn-map-detail" data-pat-open-permit="${idx}">Voir la fiche complète</button>
        </article>
      `;
    })
    .join("");
}

export function renderPatrimoineDrawer({
  profile,
  activeTab = "owners",
  onTabChange,
  onClose,
  onOpenPermit,
}) {
  const drawer = document.getElementById("pat-drawer");
  const titleEl = document.getElementById("pat-drawer-title");
  const kickerEl = document.getElementById("pat-drawer-kicker");
  const subEl = document.getElementById("pat-drawer-sub");
  const bodyEl = document.getElementById("pat-drawer-body");
  if (!drawer || !bodyEl) return;

  drawer.classList.remove("hidden");
  document.getElementById("btn-close-pat-drawer")?.addEventListener("click", () => onClose?.(), { once: true });

  if (!profile) {
    if (kickerEl) kickerEl.textContent = "Parcelle cadastrale";
    if (titleEl) titleEl.textContent = "Chargement…";
    if (subEl) subEl.textContent = "Interrogation Majic + RNE/INPI + Sitadel";
    bodyEl.innerHTML = `<div class="pat-empty">Chargement de la fiche parcelle…</div>`;
    return;
  }

  if (kickerEl) {
    kickerEl.textContent = profile.found_majic
      ? `Majic ${profile.millesime_majic || 2026}${profile.held_since_2019 ? " · Détenue ≤ 2019" : ""}`
      : "Parcelle cadastrale (aucune PM Majic)";
  }
  if (titleEl) titleEl.textContent = profile.parcel_id || profile.address || "Adresse";
  if (subEl) subEl.textContent = profile.address_hint || `Section ${profile.section || "—"} · n° ${profile.numero || "—"}`;

  const counts = profile.counts || {};
  document.getElementById("ptc-owners").textContent = formatIntFr(counts.owners || 0);
  document.getElementById("ptc-companies").textContent = formatIntFr(counts.companies || 0);
  document.getElementById("ptc-people").textContent = formatIntFr(counts.people || 0);
  document.getElementById("ptc-permits").textContent = formatIntFr(counts.permits || 0);

  document.querySelectorAll("#pat-drawer-tabs .pat-tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === activeTab);
    btn.onclick = () => onTabChange?.(btn.dataset.tab);
  });

  if (activeTab === "owners") bodyEl.innerHTML = renderOwnersTab(profile);
  else if (activeTab === "companies") bodyEl.innerHTML = renderCompaniesTab(profile);
  else if (activeTab === "people") bodyEl.innerHTML = renderPeopleTab(profile);
  else bodyEl.innerHTML = renderPermitsTab(profile);

  if (profile.source_url) {
    bodyEl.insertAdjacentHTML(
      "beforeend",
      `<div class="po-source-foot"><span>Sources : Majic FPMU &amp; RNE / INPI</span><a href="${escapeHtml(profile.source_url)}" target="_blank" rel="noopener noreferrer">data.gouv.fr &#8599;</a></div>`
    );
  }

  bodyEl.querySelectorAll("[data-copy-siren]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const s = btn.dataset.copySiren || "";
      if (s) copyToClipboard(s, `SIREN ${s} copié !`);
    });
  });

  bodyEl.querySelectorAll("[data-pat-open-permit]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.patOpenPermit);
      const item = profile.permits?.[idx];
      if (item) onOpenPermit?.(item, idx, profile.permits);
    });
  });
}

export function closePatrimoineDrawer() {
  document.getElementById("pat-drawer")?.classList.add("hidden");
}
