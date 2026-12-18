"""Normalisation cadastrale et géocodage hybride (Cadastre Etalab -> BAN -> Centroïde commune)."""

import asyncio
import math
import re
from typing import Any

from app.clients.geo_client import GeoClient
from app.core.utils import repair_display_text, to_float
from app.schemas.project import ProjectSummary

_PLM_PARENT_COMMUNES: dict[str, str] = {
    **{f"751{i:02d}": "75056" for i in range(1, 21)},
    **{f"6938{i}": "69123" for i in range(1, 10)},
    **{f"132{i:02d}": "13055" for i in range(1, 17)},
}


def normalize_section(sec_raw: Any) -> tuple[str, str] | None:
    """Normalise une section cadastrale Sitadel en `(préfixe_3, section_2)`."""
    if sec_raw is None:
        return None
    cleaned = re.sub(r"\s+", "", str(sec_raw)).upper()
    if not cleaned or not cleaned.isalnum() or set(cleaned) == {"0"}:
        return None

    if len(cleaned) == 1:
        return ("000", f"0{cleaned}")
    if len(cleaned) == 2:
        return ("000", cleaned)
    if len(cleaned) == 3 and cleaned.startswith("0"):
        return ("000", cleaned[1:])
    if len(cleaned) == 4 and cleaned[:3].isdigit():
        return (cleaned[:3], f"0{cleaned[3]}")
    if len(cleaned) == 5 and cleaned[:3].isdigit():
        return (cleaned[:3], cleaned[3:])
    return None


def normalize_parcel_number(num_raw: Any) -> str | None:
    """Extrait les chiffres d'un numéro de parcelle et le formate sur 4 caractères (`zfill(4)`)."""
    if num_raw is None:
        return None
    if isinstance(num_raw, float):
        if not math.isfinite(num_raw):
            return None
        raw_str = str(int(num_raw))
    else:
        raw_str = str(num_raw)

    digits = "".join(ch for ch in raw_str if ch.isdigit())
    if not digits:
        return None
    if len(digits) > 4:
        stripped = digits.lstrip("0")
        if not stripped or len(stripped) > 4:
            return None
        digits = stripped

    num4 = digits.zfill(4)
    return None if num4 == "0000" else num4


def extract_parcel_lookup_key(
    comm_code: Any, sec_raw: Any, num_raw: Any
) -> tuple[str, str, str, str] | None:
    """Retourne `(parcel_id14, comm, sec_norm, num4)` ou `None` si la référence est invalide."""
    comm = str(comm_code or "").strip().upper()
    if len(comm) != 5 or not comm.isalnum():
        return None
    sec = normalize_section(sec_raw)
    num4 = normalize_parcel_number(num_raw)
    if sec is None or num4 is None:
        return None

    prefix, sec2 = sec
    parcel_id14 = f"{comm}{prefix}{sec2}{num4}"
    sec_norm = sec2.lstrip("0") or "0"
    return (parcel_id14, comm, sec_norm, num4)


def build_parcel_id(comm_code: Any, sec_raw: Any, num_raw: Any) -> str | None:
    """Construit l'identifiant parcellaire national sur 14 caractères (`comm+pref+sec2+num4`)."""
    extracted = extract_parcel_lookup_key(comm_code, sec_raw, num_raw)
    return extracted[0] if extracted is not None else None


def format_ban_address(row: dict[str, Any]) -> str:
    """Assemble `ADR_NUM_TER` (sans zéros de tête) et `ADR_LIBVOIE_TER` ou `ADR_LIEUDIT_TER`."""
    num_raw = str(row.get("ADR_NUM_TER") or "").strip()
    num = num_raw.lstrip("0")
    voie = " ".join(str(repair_display_text(row.get("ADR_LIBVOIE_TER")) or "").split())
    lieudit = " ".join(str(repair_display_text(row.get("ADR_LIEUDIT_TER")) or "").split())

    if voie:
        return f"{num} {voie}".strip() if num else voie
    if lieudit:
        return f"{num} {lieudit}".strip() if num else lieudit
    return ""


def _haversine_meters(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """Calcule la distance géodésique approximative en mètres entre deux points WGS84."""
    earth_radius = 6371000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi * 0.5) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda * 0.5) ** 2
    )
    return 2.0 * earth_radius * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _extract_row_parcel_keys(
    raw_row: dict[str, Any], comm_code: str
) -> list[tuple[tuple[str, str, str, str], bool]]:
    """Extrait les clés cadastrales valides (indices 1..25) et indique si un préfixe explicite était présent."""
    keys: list[tuple[tuple[str, str, str, str], bool]] = []
    for i in range(1, 26):
        sec_raw = raw_row.get(f"SEC_CADASTRE{i}")
        num_raw = raw_row.get(f"NUM_CADASTRE{i}")
        extracted = extract_parcel_lookup_key(comm_code, sec_raw, num_raw)
        if extracted is None:
            continue
        compact_sec = re.sub(r"\s+", "", str(sec_raw or "")).upper()
        explicit_prefix = len(compact_sec) >= 4 and compact_sec[:3].isdigit()
        keys.append((extracted, explicit_prefix))
    return keys


def _valid_candidates(
    matches: dict[tuple[str, str, str], Any], key3: tuple[str, str, str]
) -> list[dict[str, Any]]:
    """Normalise la réponse de `store.lookup_cadastre_matches` en liste de candidats valides."""
    raw = matches.get(key3)
    if raw is None:
        return []
    items = [raw] if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    valid: list[dict[str, Any]] = []
    for cand in items:
        if not isinstance(cand, dict):
            continue
        lon = to_float(cand.get("lon"))
        lat = to_float(cand.get("lat"))
        if lon is None or lat is None or not (math.isfinite(lon) and math.isfinite(lat)):
            continue
        valid.append({**cand, "lon": lon, "lat": lat})
    return valid


def _resolve_commune_centroid(
    centroids: dict[str, dict[str, Any]], comm_code: str
) -> tuple[float, float] | None:
    """Résout le centroïde d'une commune (avec repli arrondissement PLM vers ville mère)."""
    entry = centroids.get(comm_code)
    if not isinstance(entry, dict):
        parent = _PLM_PARENT_COMMUNES.get(comm_code)
        entry = centroids.get(parent) if parent else None
    if not isinstance(entry, dict):
        return None
    lon = to_float(entry.get("lon"))
    lat = to_float(entry.get("lat"))
    if lon is None or lat is None or not (math.isfinite(lon) and math.isfinite(lat)):
        return None
    return (lon, lat)


def _build_permit_record(
    dataset: str,
    raw_row: dict[str, Any],
    summary: ProjectSummary,
    *,
    lon: float,
    lat: float,
    geo_precision: str,
    geo_confidence: float,
    parcel_id: str | None,
) -> dict[str, Any]:
    """Assemble un enregistrement plat prêt pour `MapGeoStore.upsert_permits`."""
    auth_date = summary.auth_date
    auth_year = (
        int(auth_date[:4])
        if auth_date and len(auth_date) >= 4 and auth_date[:4].isdigit()
        else summary.an_depot
    )
    auth_month = auth_date[5:7] if auth_date and len(auth_date) >= 7 else None
    rec_archi = (
        1 if summary.rec_archi is True else 0 if summary.rec_archi is False else None
    )
    is_company = (
        1
        if (
            not summary.is_anonymized_applicant
            and (summary.applicant_siren or summary.applicant_name)
        )
        else 0
    )
    comm_val = summary.comm_code or (
        str(raw_row.get("COMM")).strip() if raw_row.get("COMM") else None
    )

    return {
        "dataset": dataset,
        "permit_id": summary.permit_id,
        "lon": lon,
        "lat": lat,
        "geo_precision": geo_precision,
        "geo_confidence": geo_confidence,
        "parcel_id": parcel_id,
        "section_id": parcel_id[:10] if parcel_id else None,
        "reg_code": summary.reg_code,
        "dep_code": summary.dep_code,
        "comm_code": comm_val,
        "postal_code": summary.postal_code,
        "localite": summary.localite,
        "permit_type": summary.permit_type,
        "etat_code": summary.etat_code,
        "etat_label": summary.etat_label,
        "auth_date": auth_date,
        "auth_year": auth_year,
        "auth_month": auth_month,
        "doc_date": summary.doc_date,
        "daact_date": summary.daact_date,
        "depot_date": summary.depot_date,
        "nature_code": summary.nature_code,
        "destination_code": summary.destination_code,
        "zone_op_code": summary.zone_op_code,
        "rec_archi": rec_archi,
        "agrivoltaique": summary.agrivoltaique,
        "applicant_name": summary.applicant_name,
        "applicant_siren": summary.applicant_siren,
        "applicant_siret": summary.applicant_siret,
        "is_company": is_company,
        "nb_logements": summary.nb_logements,
        "surface_principale": summary.surface_principale,
        "superficie_terrain": summary.superficie_terrain,
        "address_line": summary.address_line,
        "summary_json": summary.model_dump_json(),
    }


async def geocode_records_hybrid(
    geo_client: GeoClient,
    store: Any,
    normalized_rows: list[tuple[str, dict[str, Any], ProjectSummary]],
    *,
    use_cadastre_communes: bool = False,
) -> list[dict[str, Any]]:
    """Géocode un lot de permis Sitadel selon la cascade Cadastre -> BAN -> Centroïde commune."""
    if not normalized_rows:
        return []

    row_meta: list[dict[str, Any]] = []
    unique_keys_set: set[tuple[str, str, str]] = set()
    comm_set: set[str] = set()

    for dataset, raw_row, summary in normalized_rows:
        comm_code = str(summary.comm_code or raw_row.get("COMM") or "").strip().upper()
        parcel_keys = _extract_row_parcel_keys(raw_row, comm_code)
        for extracted, _ in parcel_keys:
            unique_keys_set.add((extracted[1], extracted[2], extracted[3]))
            comm_set.add(extracted[1])

        primary_parcel_id = parcel_keys[0][0][0] if parcel_keys else None
        ban_addr = format_ban_address(raw_row)
        postal_code = str(summary.postal_code or raw_row.get("ADR_CODPOST_TER") or "").strip()
        row_meta.append(
            {
                "dataset": dataset,
                "raw_row": raw_row,
                "summary": summary,
                "comm_code": comm_code,
                "postal_code": postal_code,
                "parcel_keys": parcel_keys,
                "primary_parcel_id": primary_parcel_id,
                "ban_addr": ban_addr,
            }
        )

    unique_keys = list(unique_keys_set)
    matches: dict[tuple[str, str, str], Any] = (
        await store.lookup_cadastre_matches(unique_keys)
        if store is not None and unique_keys
        else {}
    )

    if use_cadastre_communes and store is not None and comm_set:
        comm_list = sorted(comm_set)
        cached_comms = set(await store.get_cached_cadastre_communes(comm_list) or ())
        missing_comms = [c for c in comm_list if c not in cached_comms]
        if missing_comms:
            cadastre_sem = asyncio.Semaphore(3)
            save_lock = asyncio.Lock()

            async def _fetch_and_save_commune(comm: str) -> None:
                async with cadastre_sem:
                    parcels = await geo_client.fetch_commune_cadastre_parcels(comm)
                async with save_lock:
                    await store.save_commune_cadastre(comm, parcels)

            await asyncio.gather(*(_fetch_and_save_commune(c) for c in missing_comms))
            matches = await store.lookup_cadastre_matches(unique_keys)

    # Identifie les correspondances cadastrales et les lignes nécessitant la BAN
    matched_candidates: list[tuple[list[dict[str, Any]], str, bool] | None] = [
        None
    ] * len(row_meta)
    ban_items: list[dict[str, str]] = []

    for idx, meta in enumerate(row_meta):
        chosen: tuple[list[dict[str, Any]], str, bool] | None = None
        for extracted, explicit_prefix in meta["parcel_keys"]:
            key3 = (extracted[1], extracted[2], extracted[3])
            cands = _valid_candidates(matches, key3)
            if cands:
                chosen = (cands, extracted[0], explicit_prefix)
                break

        matched_candidates[idx] = chosen
        needs_ban = False
        if chosen is None:
            needs_ban = bool(meta["ban_addr"])
        else:
            cands, parcel_id14, explicit_prefix = chosen
            if len(cands) > 1:
                exact_pref = (
                    [c for c in cands if c.get("parcel_id") == parcel_id14]
                    if explicit_prefix
                    else []
                )
                if len(exact_pref) == 1:
                    matched_candidates[idx] = (exact_pref, parcel_id14, explicit_prefix)
                elif meta["ban_addr"]:
                    needs_ban = True

        if needs_ban:
            ban_items.append(
                {
                    "key": str(idx),
                    "addr": meta["ban_addr"],
                    "citycode": meta["comm_code"],
                    "postcode": meta["postal_code"],
                }
            )

    ban_results = (
        await geo_client.batch_geocode_addresses(ban_items) if ban_items else {}
    )

    resolved_geo: list[tuple[float, float, str, float, str | None] | None] = [
        None
    ] * len(row_meta)
    unresolved_indices: list[int] = []

    for idx, meta in enumerate(row_meta):
        chosen = matched_candidates[idx]
        ban_hit = ban_results.get(str(idx))

        if chosen is not None:
            cands, parcel_id14, _ = chosen
            if len(cands) == 1:
                cand = cands[0]
                resolved_geo[idx] = (
                    cand["lon"],
                    cand["lat"],
                    "parcel",
                    1.0,
                    str(cand.get("parcel_id") or parcel_id14),
                )
                continue

            # Plusieurs candidats parcellaires (préfixes différents) : désambiguïsation par BAN si proche
            if ban_hit is not None:
                best_cand = min(
                    cands,
                    key=lambda c: _haversine_meters(
                        ban_hit["lon"], ban_hit["lat"], c["lon"], c["lat"]
                    ),
                )
                best_dist = _haversine_meters(
                    ban_hit["lon"], ban_hit["lat"], best_cand["lon"], best_cand["lat"]
                )
                if best_dist <= 3000.0:
                    conf = round(max(0.75, 1.0 - best_dist / 10000.0), 3)
                    resolved_geo[idx] = (
                        best_cand["lon"],
                        best_cand["lat"],
                        "parcel",
                        conf,
                        str(best_cand.get("parcel_id") or parcel_id14),
                    )
                    continue
                if ban_hit.get("result_type") != "municipality" and float(
                    ban_hit.get("score") or 0.0
                ) >= 0.5:
                    resolved_geo[idx] = (
                        ban_hit["lon"],
                        ban_hit["lat"],
                        "address",
                        float(ban_hit.get("score") or 0.0),
                        meta["primary_parcel_id"],
                    )
                    continue
                resolved_geo[idx] = (
                    best_cand["lon"],
                    best_cand["lat"],
                    "parcel",
                    0.5,
                    str(best_cand.get("parcel_id") or parcel_id14),
                )
                continue

            cand0 = cands[0]
            resolved_geo[idx] = (
                cand0["lon"],
                cand0["lat"],
                "parcel",
                0.6,
                str(cand0.get("parcel_id") or parcel_id14),
            )
            continue

        if ban_hit is not None:
            resolved_geo[idx] = (
                ban_hit["lon"],
                ban_hit["lat"],
                "address",
                float(ban_hit.get("score") or 0.0),
                meta["primary_parcel_id"],
            )
            continue

        unresolved_indices.append(idx)

    if unresolved_indices:
        centroids = await geo_client.fetch_commune_centroids()
        for idx in unresolved_indices:
            meta = row_meta[idx]
            coords = _resolve_commune_centroid(centroids, meta["comm_code"])
            if coords is None:
                continue
            resolved_geo[idx] = (
                coords[0],
                coords[1],
                "commune",
                0.25,
                meta["primary_parcel_id"],
            )

    records: list[dict[str, Any]] = []
    for idx, meta in enumerate(row_meta):
        geo = resolved_geo[idx]
        if geo is None:
            continue
        lon, lat, precision, confidence, parcel_id = geo
        records.append(
            _build_permit_record(
                meta["dataset"],
                meta["raw_row"],
                meta["summary"],
                lon=lon,
                lat=lat,
                geo_precision=precision,
                geo_confidence=confidence,
                parcel_id=parcel_id,
            )
        )
    return records
