"""Constructeurs de sections structurées pour la fiche projet détaillée (KPIs, synthèse, carte, demandeur)."""

import re
from typing import Any
from urllib.parse import quote_plus

from app.core.config import DATASETS
from app.core.utils import clean_siren, fmt_date_fr, fmt_number_fr, to_float, to_int
from app.dictionaries.loader import DictionaryRegistry
from app.schemas.project import ProjectSummary


def build_cadastral_parcels(raw_row: dict[str, Any]) -> list[dict[str, str]]:
    """Extrait les parcelles cadastrales non vides (SEC_CADASTRE1..25 / NUM_CADASTRE1..25)."""
    parcels: list[dict[str, str]] = []
    for i in range(1, 26):
        sec = raw_row.get(f"SEC_CADASTRE{i}")
        num = raw_row.get(f"NUM_CADASTRE{i}")
        sec_str = str(sec).strip() if sec is not None and str(sec).strip() != "" else ""
        num_str = str(num).strip() if num is not None and str(num).strip() != "" else ""
        if sec_str or num_str:
            parcels.append(
                {
                    "index": str(i),
                    "section": sec_str or "—",
                    "numero": num_str or "—",
                }
            )
    return parcels


def build_kpis(
    dataset: str, row: dict[str, Any], summary: ProjectSummary
) -> list[dict[str, Any]]:
    """Construit la bande des 3 indicateurs clés selon le type de permis."""
    terrain_txt = fmt_number_fr(summary.superficie_terrain, "m²")
    if dataset == "logements":
        lgts = to_int(row.get("NB_LGT_TOT_CREES"))
        hab = to_float(row.get("SURF_HAB_CREEE"))
        return [
            {
                "icon": "home",
                "label": "Logements créés",
                "value": fmt_number_fr(lgts, "lgt" if lgts == 1 else "lgts"),
                "sublabel": summary.nature_label or "Création de logements",
            },
            {
                "icon": "area",
                "label": "Surface habitation créée",
                "value": fmt_number_fr(hab, "m²"),
                "sublabel": "Surface de plancher neuve",
            },
            {
                "icon": "land",
                "label": "Superficie du terrain",
                "value": terrain_txt,
                "sublabel": summary.zone_op_label or "Terrain",
            },
        ]
    if dataset == "locaux":
        loc_cree = to_float(row.get("SURF_LOC_CREEE"))
        return [
            {
                "icon": "building",
                "label": "Surface locaux créée",
                "value": fmt_number_fr(loc_cree, "m²"),
                "sublabel": summary.destination_label or "Non résidentiel",
            },
            {
                "icon": "layers",
                "label": "Destination principale",
                "value": summary.destination_label or "Non renseignée",
                "sublabel": summary.nature_label or "Projet non résidentiel",
            },
            {
                "icon": "land",
                "label": "Superficie du terrain",
                "value": terrain_txt,
                "sublabel": summary.zone_op_label or "Terrain",
            },
        ]
    if dataset == "amenager":
        emp_cree = to_float(row.get("EMPRISE_SOL_CREEE"))
        return [
            {
                "icon": "land",
                "label": "Superficie du terrain",
                "value": terrain_txt,
                "sublabel": "Surface foncière déclarée",
            },
            {
                "icon": "area",
                "label": "Emprise au sol créée",
                "value": fmt_number_fr(emp_cree, "m²"),
                "sublabel": summary.zone_op_label or "Aménagement",
            },
            {
                "icon": "calendar",
                "label": "Autorisation initiale",
                "value": fmt_date_fr(summary.auth_date),
                "sublabel": summary.etat_label,
            },
        ]
    emp_sup = to_float(row.get("EMPRISE_SOL_SUPPRIMEE"))
    return [
        {
            "icon": "demolish",
            "label": "Emprise au sol supprimée",
            "value": fmt_number_fr(emp_sup, "m²"),
            "sublabel": "Permis de démolir",
        },
        {
            "icon": "land",
            "label": "Superficie du terrain",
            "value": terrain_txt,
            "sublabel": summary.zone_op_label or "Terrain",
        },
        {
            "icon": "calendar",
            "label": "Autorisation initiale",
            "value": fmt_date_fr(summary.auth_date),
            "sublabel": summary.etat_label,
        },
    ]


def build_synthesis(
    dataset: str,
    row: dict[str, Any],
    summary: ProjectSummary,
    parcels: list[dict[str, str]],
    sibling_dataset: str | None,
) -> tuple[str, list[str]]:
    """Génère les 3 paragraphes de synthèse factuelle strictement d'après les colonnes non vides."""
    loc_display = summary.commune_name or summary.localite or f"Commune {summary.comm_code}"
    title = f"À propos de ce projet à {loc_display}"
    paragraphs: list[str] = []

    type_txt = summary.permit_type_label or summary.dataset_label
    addr_bits = [b for b in (summary.address_line, summary.postal_code, loc_display) if b]
    addr_txt = " — ".join(addr_bits) if addr_bits else f"commune code INSEE {summary.comm_code}"
    dep_txt = f" ({summary.dep_label}, {summary.reg_label})" if summary.dep_label else ""
    paragraphs.append(
        f"Le dossier n° {summary.permit_id} ({type_txt}) a fait l'objet d'une autorisation initiale le "
        f"{fmt_date_fr(summary.auth_date)} dans la commune de {loc_display}{dep_txt}. "
        f"Il est actuellement enregistré dans Sitadel à l'état « {summary.etat_label} » (localisation : {addr_txt})."
    )

    if dataset == "logements":
        details = []
        tot = to_int(row.get("NB_LGT_TOT_CREES"))
        ind = to_int(row.get("NB_LGT_IND_CREES"))
        col = to_int(row.get("NB_LGT_COL_CREES"))
        dem = to_int(row.get("NB_LGT_DEMOLIS"))
        hab = to_float(row.get("SURF_HAB_CREEE"))
        if tot is not None:
            details.append(
                f"{tot} logement(s) créé(s) (dont {ind or 0} individuel(s) et {col or 0} collectif(s))"
            )
        if dem:
            details.append(f"{dem} logement(s) démoli(s)")
        if hab is not None:
            details.append(f"{fmt_number_fr(hab, 'm²')} de surface d'habitation neuve")
        if summary.nature_label:
            details.append(f"nature qualifiée : {summary.nature_label.lower()}")
        if details:
            paragraphs.append("Consistance déclarée : " + " ; ".join(details) + ".")
    elif dataset == "locaux":
        parts = []
        if summary.destination_label:
            parts.append(f"destination principale « {summary.destination_label} »")
        if summary.nature_label:
            parts.append(f"nature « {summary.nature_label.lower()} »")
        loc_c = to_float(row.get("SURF_LOC_CREEE"))
        loc_t = to_float(row.get("SURF_LOC_ISSUE_TRANSFO"))
        loc_d = to_float(row.get("SURF_LOC_DEMOLIE"))
        if loc_c:
            parts.append(f"{fmt_number_fr(loc_c, 'm²')} de locaux créés")
        if loc_t:
            parts.append(f"{fmt_number_fr(loc_t, 'm²')} issus de transformation")
        if loc_d:
            parts.append(f"{fmt_number_fr(loc_d, 'm²')} démolis")
        if parts:
            paragraphs.append("Programme non résidentiel : " + ", ".join(parts) + ".")
    elif dataset == "amenager":
        parts = []
        if summary.superficie_terrain is not None:
            parts.append(
                f"superficie de terrain déclarée de {fmt_number_fr(summary.superficie_terrain, 'm²')}"
            )
        if summary.emprise_sol_creee:
            parts.append(
                f"emprise au sol créée de {fmt_number_fr(summary.emprise_sol_creee, 'm²')}"
            )
        if summary.zone_op_label:
            parts.append(f"zone opératoire : {summary.zone_op_label}")
        if parts:
            paragraphs.append("Opération d'aménagement : " + ", ".join(parts) + ".")
    else:
        parts = []
        if summary.emprise_sol_supprimee is not None:
            parts.append(
                f"emprise au sol supprimée de {fmt_number_fr(summary.emprise_sol_supprimee, 'm²')}"
            )
        if summary.superficie_terrain is not None:
            parts.append(
                f"superficie de terrain de {fmt_number_fr(summary.superficie_terrain, 'm²')}"
            )
        if parts:
            paragraphs.append("Opération de démolition : " + ", ".join(parts) + ".")

    extra_notes = []
    if summary.applicant_name:
        naf_txt = (
            f" (activité {summary.applicant_ape} — {summary.applicant_ape_label})"
            if summary.applicant_ape_label
            else ""
        )
        siren_txt = f", SIREN {summary.applicant_siren}" if summary.applicant_siren else ""
        extra_notes.append(
            f"Maître d'ouvrage identifié en tant que personne morale : {summary.applicant_name}{siren_txt}{naf_txt}"
        )
    else:
        extra_notes.append(
            "Demandeur non diffusé en open data (personne physique, entreprise individuelle ou non retrouvé dans Sirène)"
        )

    if parcels:
        parcel_preview = ", ".join(f"{p['section']} {p['numero']}" for p in parcels[:5])
        suffix = f" (+{len(parcels) - 5} autre(s))" if len(parcels) > 5 else ""
        extra_notes.append(
            f"{len(parcels)} parcelle(s) cadastrale(s) renseignée(s) : {parcel_preview}{suffix}"
        )

    if sibling_dataset:
        extra_notes.append(
            f"Ce numéro de dossier existe également dans le fichier « {DATASETS[sibling_dataset].short_label} » (projet mixte logements + locaux)"
        )

    if extra_notes:
        paragraphs.append(" · ".join(extra_notes) + ".")

    return title, paragraphs


def build_timeline(
    dataset: str, row: dict[str, Any], summary: ProjectSummary
) -> list[dict[str, Any]]:
    """Construit la chronologie Sitadel (Dépôt, Autorisation, DOC, DAACT, DPC)."""
    cfg = DATASETS[dataset]
    events: list[dict[str, Any]] = [
        {
            "label": "Dépôt du dossier",
            "date": fmt_date_fr(row.get("DR_DEPOT")),
            "meta": f"Année de dépôt : {row.get('AN_DEPOT') or '—'}",
            "done": bool(row.get("DR_DEPOT")),
        },
        {
            "label": "Autorisation initiale",
            "date": fmt_date_fr(row.get("DATE_REELLE_AUTORISATION")),
            "meta": f"DPC autorisation : {row.get('DPC_AUT') or '—'}",
            "done": bool(row.get("DATE_REELLE_AUTORISATION")),
        },
    ]
    if cfg.has_doc_daact:
        events.append(
            {
                "label": "Ouverture de chantier (DOC)",
                "date": fmt_date_fr(row.get("DATE_REELLE_DOC")),
                "meta": f"DPC DOC : {row.get('DPC_DOC') or '—'}",
                "done": bool(row.get("DATE_REELLE_DOC")),
            }
        )
        events.append(
            {
                "label": "Achèvement des travaux (DAACT)",
                "date": fmt_date_fr(row.get("DATE_REELLE_DAACT")),
                "meta": "Sous-déclaration ~1/3 selon note SDES",
                "done": bool(row.get("DATE_REELLE_DAACT")),
            }
        )
    events.append(
        {
            "label": f"Dernière mise à jour Sitadel ({summary.etat_label})",
            "date": str(row.get("DPC_DERN") or "—"),
            "meta": "DPC dernière mise à jour",
            "done": True,
            "cancelled": summary.etat_code == 4,
        }
    )
    return events


def build_location_map(
    summary: ProjectSummary, parcels: list[dict[str, str]]
) -> dict[str, Any]:
    """Construit les URLs Google Maps (embed & externe) depuis les seuls champs officiels du terrain."""
    commune_part = (summary.commune_name or summary.localite or "").strip()
    dep_part = (summary.dep_label or "").strip()
    postal_part = (summary.postal_code or "").strip()
    addr_part = (summary.address_line or "").strip()

    if addr_part:
        precision = "address"
        precision_label = "Adresse déclarée du terrain (Sitadel)"
        zoom = 17
        parts = [p for p in (addr_part, postal_part, commune_part or dep_part, "France") if p]
    else:
        precision = "commune"
        precision_label = "Centre commune (voie non précisée dans Sitadel)"
        zoom = 13
        parts = [
            p for p in (postal_part, commune_part or summary.comm_code or "", dep_part, "France") if p
        ]

    query = ", ".join(dict.fromkeys(parts)) if any(p != "France" for p in parts) else ""
    parcel_preview = (
        ", ".join(f"{p['section']} {p['numero']}".strip() for p in parcels[:3])
        if parcels
        else None
    )
    address_display = ", ".join(
        dict.fromkeys(p for p in (addr_part, postal_part, commune_part, dep_part) if p)
    )

    if not query:
        return {
            "available": False,
            "precision": precision,
            "precision_label": precision_label,
            "zoom": zoom,
            "query": "",
            "address_display": address_display,
            "parcel_preview": parcel_preview,
            "google_maps_url": None,
            "embed_url_roadmap": None,
            "embed_url_satellite": None,
            "embed_url_hybrid": None,
        }

    encoded = quote_plus(query)
    return {
        "available": True,
        "precision": precision,
        "precision_label": precision_label,
        "zoom": zoom,
        "query": query,
        "address_display": address_display,
        "parcel_preview": parcel_preview,
        "google_maps_url": f"https://www.google.com/maps/search/?api=1&query={encoded}",
        "embed_url_roadmap": f"https://maps.google.com/maps?q={encoded}&hl=fr&t=m&z={zoom}&ie=UTF8&iwloc=&output=embed",
        "embed_url_satellite": f"https://maps.google.com/maps?q={encoded}&hl=fr&t=k&z={zoom}&ie=UTF8&iwloc=&output=embed",
        "embed_url_hybrid": f"https://maps.google.com/maps?q={encoded}&hl=fr&t=h&z={zoom}&ie=UTF8&iwloc=&output=embed",
    }


def build_applicant_card(
    registry: DictionaryRegistry,
    dataset: str,
    row: dict[str, Any],
    summary: ProjectSummary,
) -> dict[str, Any]:
    """Construit le bloc Demandeur / Maître d'ouvrage avec SIREN normalisé et repli SIRET[:9]."""
    cj_val = row.get("CJ_DEM")
    cj_trans = registry.translate_value(dataset, "CJ_DEM", cj_val)
    raw_siret = row.get("SIRET_DEM")
    siret_clean = re.sub(r"\s+", "", str(raw_siret)) if raw_siret not in (None, "") else None
    siren_clean = clean_siren(row.get("SIREN_DEM")) or clean_siren(
        siret_clean[:9] if siret_clean else None
    )
    naf_entry = (
        registry.naf_codes.get(str(summary.applicant_ape)) if summary.applicant_ape else None
    )
    ape_section = (
        f"Section {naf_entry.section_code} — {naf_entry.section_name}"
        if naf_entry
        else None
    )
    annuaire_url = (
        f"https://annuaire-entreprises.data.gouv.fr/entreprise/{siren_clean}"
        if siren_clean
        else None
    )
    return {
        "is_anonymized": summary.is_anonymized_applicant,
        "denom": summary.applicant_name,
        "siren": siren_clean,
        "siret": siret_clean,
        "ape": summary.applicant_ape,
        "ape_label": summary.applicant_ape_label,
        "ape_section": ape_section,
        "cj_code": cj_val,
        "cj_note": cj_trans.get("note"),
        "postal_code": summary.applicant_postal_code or row.get("CODPOST_DEM"),
        "localite": summary.applicant_localite
        or (
            registry.translate_value(dataset, "LOCALITE_DEM", row.get("LOCALITE_DEM"))["display"]
            if row.get("LOCALITE_DEM")
            else None
        ),
        "rec_archi": registry.translate_value(dataset, "REC_ARCHI", row.get("REC_ARCHI"))[
            "display"
        ],
        "annuaire_url": annuaire_url,
        "rgpd_notice": (
            "Identité masquée en open data conformément à l'arrêté du 16 mars 2021 "
            "(personne physique, entreprise individuelle ou non retrouvé dans Sirène)."
        )
        if summary.is_anonymized_applicant
        else None,
    }
