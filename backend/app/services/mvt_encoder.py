"""Encodeur pur Python Mapbox Vector Tile (MVT) v2.1 pour couches géométriques Point."""

import math
import struct
from typing import Any

_MAX_MERCATOR_LAT = 85.05112878
_MVT_BUFFER_PX = 256
_INT64_MIN = -(1 << 63)
_INT64_MAX = (1 << 63) - 1


def _encode_varint(value: int) -> bytes:
    """Encode un entier en varint Protobuf non signé (ou int64 complément à deux)."""
    buf = bytearray()
    v = value & 0xFFFFFFFFFFFFFFFF
    while v >= 0x80:
        buf.append((v & 0x7F) | 0x80)
        v >>= 7
    buf.append(v)
    return bytes(buf)


def _encode_length_delimited(tag_byte: bytes, payload: bytes) -> bytes:
    """Préfixe un champ length-delimited Protobuf par son tag et sa longueur varint."""
    return tag_byte + _encode_varint(len(payload)) + payload


def _zigzag32(n: int) -> int:
    """Encode un entier signé 32 bits selon ZigZag MVT (`0->0, -1->1, 1->2...`)."""
    return ((n << 1) ^ (n >> 31)) & 0xFFFFFFFF


def lonlat_to_tile_px(
    lon: float,
    lat: float,
    z: int,
    x: int,
    y: int,
    extent: int = 4096,
) -> tuple[int, int]:
    """Projette `(lon, lat)` WGS84 en coordonnées pixels locales d'une tuile Web Mercator `(z, x, y)`."""
    n = float(1 << z)
    lat_clamped = max(-_MAX_MERCATOR_LAT, min(_MAX_MERCATOR_LAT, float(lat)))
    lat_rad = math.radians(lat_clamped)

    x_tile = ((float(lon) + 180.0) / 360.0) * n
    y_tile = (1.0 - math.asinh(math.tan(lat_rad)) / math.pi) * 0.5 * n

    px = round((x_tile - x) * extent)
    py = round((y_tile - y) * extent)
    return px, py


def tile_xyz_to_bbox(
    z: int,
    x: int,
    y: int,
    buffer_ratio: float = 0.03,
) -> tuple[float, float, float, float]:
    """Calcule l'emprise WGS84 `(min_lon, min_lat, max_lon, max_lat)` d'une tuile avec marge."""
    n = float(1 << z)
    x_min = x - buffer_ratio
    x_max = x + 1.0 + buffer_ratio
    y_top = max(0.0, y - buffer_ratio)
    y_bottom = min(n, y + 1.0 + buffer_ratio)

    min_lon = max(-180.0, (x_min / n) * 360.0 - 180.0)
    max_lon = min(180.0, (x_max / n) * 360.0 - 180.0)
    max_lat = math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * y_top / n))))
    min_lat = math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * y_bottom / n))))
    return (min_lon, min_lat, max_lon, max_lat)


def _encode_mvt_value(val: Any) -> tuple[tuple[str, Any], bytes] | None:
    """Sérialise une propriété Python en message `Tile.Value` MVT v2 et sa clé de déduplication."""
    if val is None:
        return None
    if isinstance(val, bool):
        encoded = b"\x38" + (b"\x01" if val else b"\x00")
        return (("bool", val), encoded)
    if isinstance(val, int):
        if _INT64_MIN <= val <= _INT64_MAX:
            return (("int", val), b"\x20" + _encode_varint(val))
        text = str(val)
        raw = text.encode("utf-8")
        return (("str", text), _encode_length_delimited(b"\x0a", raw))
    if isinstance(val, float):
        if not math.isfinite(val):
            return None
        return (("double", val), b"\x19" + struct.pack("<d", val))

    text = val if isinstance(val, str) else str(val)
    raw = text.encode("utf-8")
    return (("str", text), _encode_length_delimited(b"\x0a", raw))


def encode_points_mvt(
    layer_name: str,
    features: list[dict[str, Any]],
    z: int,
    x: int,
    y: int,
    extent: int = 4096,
) -> bytes:
    """Encode une couche de points en tuile vectorielle binaire Mapbox Vector Tile v2.1."""
    if not features:
        return b""

    min_px = -_MVT_BUFFER_PX
    max_px = extent + _MVT_BUFFER_PX

    keys: list[str] = []
    key_indices: dict[str, int] = {}
    values_encoded: list[bytes] = []
    value_indices: dict[tuple[str, Any], int] = {}
    encoded_features: list[bytes] = []

    for feat in features:
        lon = feat.get("lon")
        lat = feat.get("lat")
        if lon is None or lat is None:
            continue
        lon_f = float(lon)
        lat_f = float(lat)
        if not (math.isfinite(lon_f) and math.isfinite(lat_f)):
            continue

        px, py = lonlat_to_tile_px(lon_f, lat_f, z, x, y, extent=extent)
        if not (min_px <= px <= max_px and min_px <= py <= max_px):
            continue

        tags: list[int] = []
        props = feat.get("props") or {}
        for raw_key, raw_val in props.items():
            encoded_val = _encode_mvt_value(raw_val)
            if encoded_val is None:
                continue
            dedup_key, val_msg = encoded_val

            key_str = str(raw_key)
            k_idx = key_indices.get(key_str)
            if k_idx is None:
                k_idx = len(keys)
                keys.append(key_str)
                key_indices[key_str] = k_idx

            v_idx = value_indices.get(dedup_key)
            if v_idx is None:
                v_idx = len(values_encoded)
                values_encoded.append(val_msg)
                value_indices[dedup_key] = v_idx

            tags.append(k_idx)
            tags.append(v_idx)

        feat_parts: list[bytes] = []
        fid = feat.get("id")
        if fid is not None:
            feat_parts.append(b"\x08" + _encode_varint(int(fid)))
        if tags:
            tags_payload = b"".join(_encode_varint(t) for t in tags)
            feat_parts.append(_encode_length_delimited(b"\x12", tags_payload))
        feat_parts.append(b"\x18\x01")  # type = 1 (POINT)
        geom_payload = (
            _encode_varint(9)
            + _encode_varint(_zigzag32(px))
            + _encode_varint(_zigzag32(py))
        )
        feat_parts.append(_encode_length_delimited(b"\x22", geom_payload))

        encoded_features.append(_encode_length_delimited(b"\x12", b"".join(feat_parts)))

    if not encoded_features:
        return b""

    name_bytes = layer_name.encode("utf-8")
    layer_parts: list[bytes] = [
        b"\x78\x02",  # tag 15: version = 2
        _encode_length_delimited(b"\x0a", name_bytes),  # tag 1: name
    ]
    layer_parts.extend(encoded_features)  # tag 2: features
    for key_str in keys:
        layer_parts.append(_encode_length_delimited(b"\x1a", key_str.encode("utf-8")))  # tag 3: keys
    for val_msg in values_encoded:
        layer_parts.append(_encode_length_delimited(b"\x22", val_msg))  # tag 4: values
    layer_parts.append(b"\x28" + _encode_varint(extent))  # tag 5: extent

    layer_bytes = b"".join(layer_parts)
    return _encode_length_delimited(b"\x1a", layer_bytes)  # Tile tag 3: layers
