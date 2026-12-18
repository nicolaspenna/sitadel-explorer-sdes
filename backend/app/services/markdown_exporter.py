"""Exporteur Markdown (Obsidian / Mode Agent) strictement traçable pour une fiche projet."""

import json
from typing import Any

from app.core.config import ACTIVE_MILLESIME
from app.schemas.project import DetailCategoryBlock, ProjectSummary


def _yaml_str(val: Any) -> str:
    """Sérialise une valeur scalaire YAML en JSON double-quoté sûr (échappe guillemets/retours ligne)."""
    return json.dumps("" if val is None else str(val), ensure_ascii=False)


def build_agent_markdown(
    dataset: str,
    summary: ProjectSummary,
    kpis: list[dict[str, Any]],
    synthesis_paragraphs: list[str],
    timeline: list[dict[str, Any]],
    applicant: dict[str, Any],
    parcels: list[dict[str, str]],
    categories: list[DetailCategoryBlock],
    traceability: dict[str, Any],
    mixed_sibling: dict[str, Any] | None,
    location_map: dict[str, Any] | None = None,
    company_governance: dict[str, Any] | None = None,
) -> str:
    """Génère une Fiche Synthèse Markdown prête pour Obsidian / Agent (méthode Eliott Meunier)."""
    lines: list[str] = [
        "---",
        "type: fiche-sitadel",
        f"dataset: {dataset}",
        f"millesime: {_yaml_str(ACTIVE_MILLESIME)}",
        f"permit_id: {_yaml_str(summary.permit_id)}",
        f"etat: {_yaml_str(summary.etat_label)}",
        f"commune_insee: {_yaml_str(summary.comm_code)}",
        f"departement: {_yaml_str(summary.dep_code)}",
        f"date_autorisation: {_yaml_str(summary.auth_date)}",
        f"applicant_name: {_yaml_str(applicant.get('denom'))}",
        f"applicant_siren: {_yaml_str(applicant.get('siren'))}",
        f"source_rid: {_yaml_str(traceability['rid'])}",
        "---",
        "",
        f"# Fiche Synthèse Sitadel — {summary.permit_id} ({summary.dataset_label})",
        "",
        "## Indicateurs clés",
    ]
    for kpi in kpis:
        lines.append(f"- **{kpi['label']}** : {kpi['value']} *({kpi['sublabel']})*")

    lines.extend(["", "## Synthèse factuelle"])
    for p in synthesis_paragraphs:
        lines.append(p)

    lines.extend(["", "## Chronologie Sitadel"])
    for ev in timeline:
        mark = "x" if ev.get("done") else " "
        lines.append(f"- [{mark}] **{ev['label']}** : {ev['date']} ({ev['meta']})")

    lines.extend(["", "## Demandeur / Maître d'ouvrage"])
    if applicant["is_anonymized"]:
        lines.append(f"- {applicant['rgpd_notice']}")
    else:
        if applicant.get("denom"):
            lines.append(f"- **Dénomination** : {applicant['denom']}")
        if applicant.get("siren"):
            lines.append(f"- **SIREN** : `{applicant['siren']}`")
        if applicant.get("siret"):
            lines.append(f"- **SIRET** : `{applicant['siret']}`")
        if applicant.get("cj_code"):
            lines.append(f"- **Catégorie juridique (`CJ_DEM`)** : Code {applicant['cj_code']}")
        if applicant.get("ape"):
            sec_suffix = f" ({applicant['ape_section']})" if applicant.get("ape_section") else ""
            lines.append(
                f"- **Activité NAF** : {applicant['ape']} — {applicant['ape_label'] or 'Non trouvée'}{sec_suffix}"
            )
        if applicant.get("postal_code") or applicant.get("localite"):
            ville_txt = f"{applicant.get('postal_code') or ''} {applicant.get('localite') or ''}".strip()
            lines.append(f"- **Localisation demandeur** : {ville_txt}")
        if applicant.get("annuaire_url"):
            lines.append(f"- **Annuaire des Entreprises** : {applicant['annuaire_url']}")
    lines.append(f"- **Recours architecte** : {applicant['rec_archi']}")

    if company_governance and company_governance.get("found"):
        lines.extend(["", "## Dirigeants & Structures mères (INPI / RNE)"])
        comp_links = company_governance.get("links") or {}
        if comp_links.get("google_url"):
            lines.append(f"- **Recherche Google société** : {comp_links['google_url']}")
        if comp_links.get("linkedin_company_url"):
            lines.append(f"- **Recherche LinkedIn société** : {comp_links['linkedin_company_url']}")
        if comp_links.get("inpi_url"):
            lines.append(f"- **Fiche Data INPI** : {comp_links['inpi_url']}")

        moraux = company_governance.get("dirigeants_moraux") or []
        if moraux:
            lines.append(f"### Structures dirigeantes / associées ({len(moraux)})")
            for m in moraux:
                m_links = m.get("links") or {}
                m_siren = f"`{m['siren']}`" if m.get("siren") else "SIREN non précisé"
                lines.append(
                    f"- **{m['denomination']}** — *{m['qualite']}* (SIREN {m_siren})"
                    + (f" · [Google]({m_links['google_url']})" if m_links.get("google_url") else "")
                    + (
                        f" · [LinkedIn]({m_links['linkedin_company_url']})"
                        if m_links.get("linkedin_company_url")
                        else ""
                    )
                    + (f" · [INPI]({m_links['inpi_url']})" if m_links.get("inpi_url") else "")
                )
                parent = m.get("parent_company") or {}
                for pl in parent.get("dirigeants_physiques") or []:
                    pl_links = pl.get("links") or {}
                    birth = f" (né(e) {pl['annee_de_naissance']})" if pl.get("annee_de_naissance") else ""
                    lines.append(
                        f"  - **{pl['full_name']}** — {pl['qualite']}{birth}"
                        + (f" · [Google]({pl_links['google_url']})" if pl_links.get("google_url") else "")
                        + (f" · [LinkedIn]({pl_links['linkedin_url']})" if pl_links.get("linkedin_url") else "")
                    )

        phys = company_governance.get("dirigeants_physiques") or []
        if phys:
            lines.append(f"### Dirigeants directs ({len(phys)})")
            for p in phys:
                p_links = p.get("links") or {}
                birth = f" (né(e) {p['annee_de_naissance']})" if p.get("annee_de_naissance") else ""
                lines.append(
                    f"- **{p['full_name']}** — *{p['qualite']}*{birth}"
                    + (f" · [Google]({p_links['google_url']})" if p_links.get("google_url") else "")
                    + (f" · [LinkedIn]({p_links['linkedin_url']})" if p_links.get("linkedin_url") else "")
                )

    if parcels:
        lines.extend(["", "## Parcelles cadastrales renseignées"])
        lines.append("| # | Section | Numéro |")
        lines.append("| :-: | :--- | :--- |")
        for p in parcels:
            lines.append(f"| {p['index']} | {p['section']} | {p['numero']} |")

    if mixed_sibling:
        lines.extend(
            [
                "",
                f"> **Projet mixte détecté** : le dossier `{summary.permit_id}` existe aussi dans `{mixed_sibling['dataset']}`.",
            ]
        )

    lines.extend(["", "## Champs renseignés par catégorie (100 % traçables SDES)"])
    for cat in categories:
        non_empty = [f for f in cat.fields if not f.is_empty]
        if not non_empty or cat.id == "cadastre":
            continue
        lines.append(f"### {cat.label} ({cat.filled_count}/{cat.total_count})")
        for f in non_empty:
            raw_suffix = f" `[code: {f.raw_value}]`" if f.code_label else ""
            lines.append(f"- **{f.label}** (`{f.name}`) : {f.display_value}{raw_suffix}")

    lines.extend(
        [
            "",
            "## Traçabilité officielle",
            f"- Catalogue SDES : {traceability['catalogue_url']}",
            f"- Requête API DiDo : {traceability['api_query_url']}",
        ]
    )
    if location_map and location_map.get("google_maps_url"):
        lines.append(
            f"- Localisation Google Maps ({location_map['precision_label']}) : {location_map['google_maps_url']}"
        )
    return "\n".join(lines)
