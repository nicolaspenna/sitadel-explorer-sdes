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

function renderParisDiagnosticBanner(profile) {
  const pu = profile?.paris_urbanisme;
  const diag = pu?.diagnostic;
  if (!diag) return "";
  const isTarget = Boolean(diag.target_match);
  const cls = isTarget ? "pat-paris-diag pat-paris-diag--target" : "pat-paris-diag";
  const pcBadge =
    diag.pc_count === 0
      ? `<span class="pat-badge pat-badge--sci">0 PC historique</span>`
      : diag.pc_status === "single_old_pc" || diag.pc_status === "old_pc_only"
      ? `<span class="pat-badge pat-badge--old">${diag.pc_count} PC ancien (dernier ${diag.last_pc_year || "—"})</span>`
      : `<span class="pat-badge pat-badge--pc">${diag.pc_count} PC (dernier ${diag.last_pc_year || "—"})</span>`;

  return `
    <div class="${cls}">
      <div class="pat-paris-diag-title">${isTarget ? "🎯 " : ""}${escapeHtml(diag.verdict || diag.pc_status_label || "")}</div>
      <div class="pat-paris-diag-pills">
        ${pcBadge}
        <span class="pat-badge pat-badge--slate">${formatIntFr(diag.historic_total || 0)} dossiers hist. Paris</span>
        <span class="pat-badge pat-badge--orange">${formatIntFr(diag.recent_total || 0)} récents &lt; 6 mois</span>
        ${
          (diag.matched_demandeurs?.length || 0) > 0
            ? `<span class="pat-badge pat-badge--sci">Match demandeur = Majic</span>`
            : ""
        }
      </div>
      ${diag.address_used ? `<div style="font-size:10.5px;opacity:0.85;">Adresse Paris croisée : ${escapeHtml(diag.address_used)}</div>` : ""}
    </div>
  `;
}

function renderOwnersTab(profile) {
  const diagBanner = renderParisDiagnosticBanner(profile);
  const owners = profile.owners || [];
  if (owners.length === 0) {
    return `${diagBanner}<div class="pat-empty">
      Aucun propriétaire personne morale identifié dans la base Majic pour cette parcelle (probable personne physique ou parcelle non référencée).
    </div>`;
  }
  const indivBanner = profile.is_indivision
    ? `<div class="pat-indivision-banner">Indivision / Multi-détention : ${formatIntFr(profile.direct_owners_count || 0)} personnes morales propriétaires directes sur cette parcelle</div>`
    : "";

  const cardsHtml = owners
    .map((o) => {
      const dGroup = o.droit_group || "pleine_propriete";
      const isGest = dGroup === "gestionnaire";
      const isDem = dGroup === "demembrement";
      const isSciOld = !isGest && !isDem && o.category === "sci" && ((o.age_years != null && o.age_years >= 10) || o.held_since_2019);
      const cls = isGest
        ? "pat-card pat-card--gestionnaire"
        : isDem
        ? "pat-card pat-card--demembrement"
        : isSciOld
        ? "pat-card pat-card--sci-old"
        : o.category === "societe"
        ? "pat-card pat-card--societe"
        : "pat-card pat-card--majic";

      const droitBadgeHtml = isGest
        ? `<span class="pat-badge pat-badge--gestionnaire">${escapeHtml(
            o.code_droit === "S"
              ? "Syndic"
              : o.forme_juridique_abregee === "SYCO"
              ? "Syndicat copro"
              : "Gestionnaire"
          )}</span>`
        : isDem
        ? `<span class="pat-badge pat-badge--demembrement">${escapeHtml(o.code_droit_libelle || "Démembrement")}</span>`
        : dGroup === "pleine_propriete"
        ? `<span class="pat-badge pat-badge--sci">Pleine prop.</span>`
        : `<span class="pat-badge pat-badge--slate">${escapeHtml(o.code_droit_libelle || "Bail spécial")}</span>`;

      const ageTxt = o.age_years != null ? `Créée ${formatDateFr(o.date_creation)} (${o.age_years} ans)` : o.date_creation ? `Créée ${formatDateFr(o.date_creation)}` : "";
      const metaBits = [
        o.code_droit_libelle || "",
        o.forme_juridique_abregee || o.forme_juridique_libelle || "",
        o.lot_count ? `${formatIntFr(o.lot_count)} ${o.lot_count > 1 ? "locaux" : "local"}` : "",
        o.contenance_m2 ? `${formatIntFr(o.contenance_m2)} m²` : "",
        ageTxt,
      ].filter(Boolean);
      const dirPhys = o.dirigeants_physiques || [];
      const dirCount = dirPhys.length + (o.dirigeants_moraux?.length || 0);
      const dirLine =
        dirPhys
          .slice(0, 3)
          .map((d) => {
            const nm = d.full_name || d.nom_complet || "";
            if (!nm) return "";
            return d.age_ans != null ? `${nm} (${d.age_ans} ans)` : nm;
          })
          .filter(Boolean)
          .join(", ") || `${dirCount} personne(s) morale(s)`;
      return `
        <article class="${cls}">
          <div class="pat-card-top">
            <span class="po-scope-tag">${escapeHtml(o.scope === "local" ? "Local" : "Parcelle")}</span>
            ${droitBadgeHtml}
            ${!isGest && o.held_since_2019 ? `<span class="pat-badge pat-badge--old">Détenue ≤ 2019</span>` : ""}
            ${!isGest && o.category === "sci" ? `<span class="pat-badge pat-badge--sci">SCI</span>` : ""}
            ${!isGest && o.category === "sccv" ? `<span class="pat-badge pat-badge--sci">SCCV</span>` : ""}
            ${!isGest && o.has_senior_dirigeant ? `<span class="pat-badge pat-badge--senior">Dirigeant ${o.max_dirigeant_age} ans</span>` : ""}
            ${o.is_fictional_siren ? `<span class="pat-badge pat-badge--old">${escapeHtml(o.raw_siren || "U…")} fictif</span>` : ""}
          </div>
          <div class="pat-card-title">${escapeHtml(o.denomination)}</div>
          ${metaBits.length ? `<div class="pat-card-meta">${escapeHtml(metaBits.join(" · "))}</div>` : ""}
          ${o.siren ? `<div class="po-siren-chip">SIREN ${escapeHtml(formatSiren(o.siren))}</div>` : ""}
          ${dirCount > 0 ? `<div class="pat-card-meta">Dirigeants : ${escapeHtml(dirLine)}</div>` : ""}
          ${renderLinks(o.links, o.siren)}
        </article>
      `;
    })
    .join("");

  return `${diagBanner}${indivBanner}${cardsHtml}`;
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
      const agePart = p.age_ans != null ? `${p.age_ans} ans` : "";
      const born = p.annee_de_naissance ? `Né(e) ${p.annee_de_naissance}${agePart ? ` (${agePart})` : ""}` : "";
      const meta = [p.qualite || "", born, p.company_name || ""].filter(Boolean);
      const isGestRel = (p.relation || "").includes("Syndic");
      const isDemRel = (p.relation || "").includes("Démembrement");
      const relCls = isGestRel
        ? "pat-badge--gestionnaire"
        : isDemRel
        ? "pat-badge--demembrement"
        : (p.relation || "").includes("Majic")
        ? "pat-badge--sci"
        : "pat-badge--inpi";
      return `
        <article class="pat-card ${isGestRel ? "pat-card--gestionnaire" : isDemRel ? "pat-card--demembrement" : ""}">
          <div class="pat-card-top">
            <span class="pat-badge ${relCls}">${escapeHtml(p.relation)}</span>
            ${p.age_ans != null && p.age_ans >= 70 ? `<span class="pat-badge pat-badge--senior">${p.age_ans} ans</span>` : ""}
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

function renderParisTab(profile) {
  const pu = profile?.paris_urbanisme;
  if (!pu) {
    return `<div class="pat-empty">Données Paris Open Data disponibles uniquement sur les parcelles de Paris (75).</div>`;
  }
  const diagBanner = renderParisDiagnosticBanner(profile);
  const recents = pu.recent_permits || [];
  const historic = pu.historic_permits || [];

  const recentsHtml =
    recents.length > 0
      ? recents
          .map((r) => {
            const cls = r.is_pc ? "pat-card pat-card--paris-pc" : "pat-card pat-card--paris-recent";
            const meta = [
              r.nom_dossier || "",
              r.date_depot ? `Dépôt ${formatDateFr(r.date_depot)}` : "",
              r.etat || r.libelle || "",
            ].filter(Boolean);
            return `
              <article class="${cls}">
                <div class="pat-card-top">
                  <span class="pat-badge ${r.is_pc ? "pat-badge--pc" : "pat-badge--orange"}">${escapeHtml(r.type_dossier || "Dossier < 6 mois")}</span>
                  ${r.matches_majic_owner ? `<span class="pat-badge pat-badge--sci">= Propriétaire Majic</span>` : ""}
                </div>
                <div class="pat-card-title">${escapeHtml(r.demandeur || "Demandeur non publié")}</div>
                <div class="pat-card-meta">${escapeHtml(r.adresse || "")}</div>
                ${meta.length ? `<div class="pat-card-meta">${escapeHtml(meta.join(" · "))}</div>` : ""}
                ${r.objet ? `<div class="pat-card-meta">${escapeHtml(r.objet)}</div>` : ""}
                ${renderLinks(r.links, null)}
              </article>
            `;
          })
          .join("")
      : `<div class="pat-empty">Aucun dossier d'urbanisme déposé depuis moins de 6 mois dans un rayon de 45 m.</div>`;

  const histHtml =
    historic.length > 0
      ? historic
          .map((h) => {
            const cls = h.is_pc ? "pat-card pat-card--paris-pc" : "pat-card";
            const meta = [
              h.numero_dossier || "",
              h.date_depot ? `Dépôt ${formatDateFr(h.date_depot)}` : h.annee_depot_int ? `Année ${h.annee_depot_int}` : "",
              h.decision_autorite || "",
            ].filter(Boolean);
            return `
              <article class="${cls}">
                <div class="pat-card-top">
                  <span class="pat-badge ${h.is_pc ? "pat-badge--pc" : "pat-badge--slate"}">${escapeHtml(h.type_dossier || "Autorisation")}</span>
                  ${h.annee_depot_int ? `<span class="pat-badge pat-badge--old">${h.annee_depot_int}</span>` : ""}
                </div>
                <div class="pat-card-title">${escapeHtml(h.adresse_complete || h.numero_dossier || "Dossier historique")}</div>
                ${meta.length ? `<div class="pat-card-meta">${escapeHtml(meta.join(" · "))}</div>` : ""}
                ${h.description_travaux ? `<div class="pat-card-meta">${escapeHtml(h.description_travaux)}</div>` : ""}
              </article>
            `;
          })
          .join("")
      : `<div class="pat-empty">Aucun dossier trouvé dans l'historique Paris Open Data pour cette adresse exacte.</div>`;

  const srcLinks = pu.source_urls
    ? `<div class="po-source-foot">
         <span>Paris Open Data v2.1</span>
         <span>
           <a href="${escapeHtml(pu.source_urls.recents)}" target="_blank" rel="noopener noreferrer">&lt; 6 mois &#8599;</a>
           ·
           <a href="${escapeHtml(pu.source_urls.historique)}" target="_blank" rel="noopener noreferrer">Historique &#8599;</a>
         </span>
       </div>`
    : "";

  return `
    ${diagBanner}
    <div class="pat-paris-group-title">Dossiers récents (&lt; 6 mois · Demandeurs nommés) (${recents.length})</div>
    ${recentsHtml}
    <div class="pat-paris-group-title">Historique des autorisations Paris (${historic.length})</div>
    ${histHtml}
    ${srcLinks}
  `;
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

  const hasParis = Boolean(profile.paris_urbanisme);
  const parisTabBtn = document.getElementById("pat-tab-paris");
  const tabsWrap = document.getElementById("pat-drawer-tabs");
  if (parisTabBtn) {
    parisTabBtn.classList.toggle("hidden", !hasParis);
    const ptcParis = document.getElementById("ptc-paris");
    if (ptcParis) ptcParis.textContent = formatIntFr(counts.paris_urbanisme || 0);
  }
  if (tabsWrap) {
    tabsWrap.classList.toggle("pat-drawer-tabs--5", hasParis);
  }

  const effectiveTab = !hasParis && activeTab === "paris" ? "owners" : activeTab;

  document.querySelectorAll("#pat-drawer-tabs .pat-tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === effectiveTab);
    btn.onclick = () => onTabChange?.(btn.dataset.tab);
  });

  if (effectiveTab === "owners") bodyEl.innerHTML = renderOwnersTab(profile);
  else if (effectiveTab === "companies") bodyEl.innerHTML = renderCompaniesTab(profile);
  else if (effectiveTab === "people") bodyEl.innerHTML = renderPeopleTab(profile);
  else if (effectiveTab === "paris") bodyEl.innerHTML = renderParisTab(profile);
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
