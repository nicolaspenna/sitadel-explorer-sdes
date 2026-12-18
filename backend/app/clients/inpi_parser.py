"""Parsing pur des dirigeants RNE/INPI et génération des liens de prospection Google/LinkedIn/INPI."""

from typing import Any
from urllib.parse import quote_plus

from app.core.utils import clean_siren, strip_accents_lower


def _role_priority(qualite: str | None) -> int:
    """Trie les dirigeants par rôle opérationnel (Gérant/Président/DG en premier) sans en exclure aucun."""
    q = strip_accents_lower(qualite or "")
    if not q:
        return 4
    if "commissaire" in q or "liquidateur" in q:
        return 5
    if "vice-president" in q or "directeur general delegue" in q:
        return 1
    if any(k in q for k in ("gerant", "president", "directeur general", "pdg", "p.d.g")):
        return 0
    if "directeur" in q:
        return 1
    if "associe" in q:
        return 2
    if any(k in q for k in ("administrateur", "membre")):
        return 3
    return 4


def build_company_links(
    name: str, siren: str | None = None, city: str | None = None
) -> dict[str, str | None]:
    """Génère les liens de prospection Google, LinkedIn, Data INPI et Annuaire pour une structure."""
    clean_name = (name or "").strip()
    clean_city = (city or "").strip()
    siren_clean = clean_siren(siren)
    base_label = clean_name or (siren_clean or "")
    google_q = " ".join(
        p for p in (f'"{clean_name}"' if clean_name else (siren_clean or ""), clean_city) if p
    ).strip()
    li_keywords = base_label
    g_li_q = f"site:linkedin.com {google_q}".strip()

    return {
        "google_url": f"https://www.google.com/search?q={quote_plus(google_q)}" if google_q else None,
        "linkedin_company_url": (
            f"https://www.linkedin.com/search/results/companies/?keywords={quote_plus(li_keywords)}"
            if li_keywords
            else None
        ),
        "google_linkedin_url": (
            f"https://www.google.com/search?q={quote_plus(g_li_q)}" if google_q else None
        ),
        "inpi_url": f"https://data.inpi.fr/entreprises/{siren_clean}" if siren_clean else None,
        "annuaire_url": (
            f"https://annuaire-entreprises.data.gouv.fr/entreprise/{siren_clean}"
            if siren_clean
            else None
        ),
    }


def build_person_links(full_name: str, company_name: str | None = None) -> dict[str, str]:
    """Génère les liens Google et LinkedIn ciblés pour un dirigeant humain."""
    clean_person = full_name.strip()
    clean_comp = (company_name or "").strip()
    google_q = f'"{clean_person}" "{clean_comp}"' if clean_comp else f'"{clean_person}"'
    li_q = f"{clean_person} {clean_comp}".strip()
    g_li_q = f"site:linkedin.com/in {google_q}"

    return {
        "google_url": f"https://www.google.com/search?q={quote_plus(google_q)}",
        "linkedin_url": f"https://www.linkedin.com/search/results/people/?keywords={quote_plus(li_q)}",
        "google_linkedin_url": f"https://www.google.com/search?q={quote_plus(g_li_q)}",
    }


def parse_dirigeants(
    raw_dirigeants: list[dict[str, Any]],
    company_name: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Sépare et trie 100 % des dirigeants RNE en (personnes_physiques, personnes_morales)."""
    phys_indexed: list[tuple[int, int, dict[str, Any]]] = []
    moraux_indexed: list[tuple[int, int, dict[str, Any]]] = []

    for idx, d in enumerate(raw_dirigeants or []):
        if not isinstance(d, dict):
            continue
        dtype = str(d.get("type_dirigeant") or "").strip().lower()
        qualite = str(d.get("qualite") or "").strip() or "Mandataire"
        is_moral = "morale" in dtype or (
            bool(d.get("siren") or d.get("denomination")) and not d.get("nom")
        )

        if is_moral:
            parent_siren = clean_siren(d.get("siren"))
            denom = str(d.get("denomination") or "").strip() or (
                f"SIREN {parent_siren}" if parent_siren else "Structure dirigeante"
            )
            entry: dict[str, Any] = {
                "type_dirigeant": "personne morale",
                "siren": parent_siren,
                "denomination": denom,
                "qualite": qualite,
                "forme_juridique": d.get("forme_juridique"),
                "nom_greffe": d.get("nom_greffe"),
                "links": build_company_links(denom, parent_siren),
                "parent_company": None,
            }
            moraux_indexed.append((_role_priority(qualite), idx, entry))
        else:
            prenoms = str(d.get("prenoms") or "").strip()
            nom = str(d.get("nom") or "").strip()
            full_name = f"{prenoms} {nom}".strip()
            has_identity = bool(full_name)
            display_name = full_name if has_identity else "Dirigeant (identité non publiée)"
            links = build_person_links(full_name, company_name) if has_identity else {}
            entry = {
                "type_dirigeant": "personne physique",
                "nom": nom or None,
                "prenoms": prenoms or None,
                "full_name": display_name,
                "qualite": qualite,
                "annee_de_naissance": d.get("annee_de_naissance"),
                "date_de_naissance": d.get("date_de_naissance"),
                "nationalite": d.get("nationalite"),
                "links": links,
            }
            phys_indexed.append((_role_priority(qualite), idx, entry))

    phys_indexed.sort(key=lambda t: (t[0], t[1]))
    moraux_indexed.sort(key=lambda t: (t[0], t[1]))
    return [t[2] for t in phys_indexed], [t[2] for t in moraux_indexed]


def build_parent_company_payload(
    parent_siren: str,
    p_raw: dict[str, Any],
    fallback_denom: str,
) -> dict[str, Any]:
    """Construit l'objet structuré d'une société mère (niveau 2 RNE/INPI)."""
    p_name = str(
        p_raw.get("nom_complet") or p_raw.get("nom_raison_sociale") or fallback_denom
    ).strip()
    p_siege = p_raw.get("siege") or {}
    p_phys, p_moraux = parse_dirigeants(p_raw.get("dirigeants") or [], p_name)
    return {
        "siren": parent_siren,
        "nom_complet": p_name,
        "nature_juridique": p_raw.get("nature_juridique"),
        "etat_administratif": p_raw.get("etat_administratif"),
        "date_creation": p_raw.get("date_creation"),
        "date_mise_a_jour_rne": p_raw.get("date_mise_a_jour_rne"),
        "siege_adresse": p_siege.get("adresse"),
        "siege_postal_code": p_siege.get("code_postal"),
        "siege_commune": p_siege.get("libelle_commune"),
        "links": build_company_links(p_name, parent_siren, p_siege.get("libelle_commune")),
        "dirigeants_physiques": p_phys,
        "dirigeants_moraux": p_moraux,
        "total_dirigeants": len(p_phys) + len(p_moraux),
    }
