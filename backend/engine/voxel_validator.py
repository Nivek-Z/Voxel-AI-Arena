"""Validator and normalizer for articulated Voxel Avatar JSON (voxkit-compatible)."""
import json
import re
from typing import Any, Dict, List, Tuple

HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

MAX_CUSTOM_JSON_BYTES = 64 * 1024
MAX_VOXELS = 1800
MAX_SLABS = 160
MAX_PAINTS = 600
MAX_COLORS = 48

ALLOWED_PARTS = {
    "body",
    "head",
    "armA",
    "armB",
    "footA",
    "footB",
    "hairback",
    "tail",
    "tailL",
    "tailR",
    "accessory",
    "face_open",
    "face_tight",
    "face_happy",
}

DEFAULT_PIVOTS = {
    "body": [0.0, 0.0, 0.0],
    "head": [0.0, 0.5, 6.0],
    "armA": [2.5, 0.5, 5.5],
    "armB": [-2.5, 0.5, 5.5],
    "footA": [1.5, 0.5, 3.0],
    "footB": [-1.5, 0.5, 3.0],
    "hairback": [0.0, 3.5, 7.5],
    "tail": [0.0, 3.0, 3.5],
    "tailL": [4.0, 1.5, 9.5],
    "tailR": [-4.0, 1.5, 9.5],
    "accessory": [0.0, 0.5, 11.0],
    "face_open": [0.0, 0.5, 6.0],
    "face_tight": [0.0, 0.5, 6.0],
    "face_happy": [0.0, 0.5, 6.0],
}

FACE_PARTS = {"face_open", "face_tight", "face_happy"}


def _check_hex(val: Any, ctx: str) -> str:
    if not isinstance(val, str) or not HEX_RE.match(val):
        raise ValueError(f"{ctx}: invalid hex color {val!r} (expected #RRGGBB)")
    return val.upper()


def validate_and_normalize_voxel_data(
    raw_data: Dict[str, Any],
    *,
    is_builtin: bool = False,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Validate voxel JSON and return (normalized_data, metadata)."""
    if not isinstance(raw_data, dict):
        raise ValueError("voxel_data must be a JSON object")

    if not is_builtin:
        raw_bytes = len(json.dumps(raw_data, separators=(",", ":")).encode("utf-8"))
        if raw_bytes > MAX_CUSTOM_JSON_BYTES:
            raise ValueError(
                f"voxel_data exceeds maximum size ({raw_bytes} > {MAX_CUSTOM_JSON_BYTES} bytes)"
            )

    parts_in = raw_data.get("parts")
    if not isinstance(parts_in, dict) or not parts_in:
        raise ValueError("voxel_data.parts must be a non-empty object")

    for req in ("body", "head"):
        if req not in parts_in:
            raise ValueError(f"voxel_data.parts must include required part '{req}'")

    unit = float(raw_data.get("unit", 0.07))
    if not (0.03 <= unit <= 0.15):
        raise ValueError("unit must be between 0.03 and 0.15")

    scale = float(raw_data.get("scale", 1.0))
    if not (0.5 <= scale <= 1.6):
        raise ValueError("scale must be between 0.5 and 1.6")

    hz = float(raw_data.get("hz", 6))
    palette_in = raw_data.get("palette") or {}
    if not isinstance(palette_in, dict):
        raise ValueError("palette must be an object mapping names to #RRGGBB colors")
    palette = {str(k)[:32]: _check_hex(v, f"palette.{k}") for k, v in palette_in.items()}

    total_voxels = 0
    total_slabs = 0
    total_paints = 0
    color_counts: Dict[str, int] = {}
    parts_out: Dict[str, Any] = {}

    for part_name, part_val in parts_in.items():
        if part_name not in ALLOWED_PARTS:
            raise ValueError(
                f"Unknown part '{part_name}'. Allowed parts: {sorted(ALLOWED_PARTS)}"
            )
        if not isinstance(part_val, dict):
            raise ValueError(f"parts.{part_name} must be an object")

        pivot_raw = part_val.get("pivot", DEFAULT_PIVOTS.get(part_name, [0.0, 0.0, 0.0]))
        if not isinstance(pivot_raw, list) or len(pivot_raw) != 3:
            raise ValueError(f"parts.{part_name}.pivot must be [x, y, z]")
        pivot = [float(pivot_raw[0]), float(pivot_raw[1]), float(pivot_raw[2])]

        outline = bool(part_val.get("outline", part_name not in FACE_PARTS))

        # Voxels: [[x, y, z, "#RRGGBB"], ...]
        voxels_in = part_val.get("voxels", [])
        if not isinstance(voxels_in, list):
            raise ValueError(f"parts.{part_name}.voxels must be a list")
        voxels_out: List[List[Any]] = []
        seen_coords = set()
        for idx, item in enumerate(voxels_in):
            if not isinstance(item, list) or len(item) != 4:
                raise ValueError(f"parts.{part_name}.voxels[{idx}] must be [x, y, z, color]")
            x, y, z, col = item
            if not (isinstance(x, int) and isinstance(y, int) and isinstance(z, int)):
                raise ValueError(f"parts.{part_name}.voxels[{idx}] coordinates must be integers")
            if not (-14 <= x <= 14 and -14 <= y <= 14 and -2 <= z <= 26):
                raise ValueError(
                    f"parts.{part_name}.voxels[{idx}] ({x},{y},{z}) out of bounds "
                    "(x,y in [-14,14], z in [-2,26])"
                )
            col_hex = palette.get(col, col)
            col_hex = _check_hex(col_hex, f"parts.{part_name}.voxels[{idx}]")
            key = (x, y, z)
            if key in seen_coords:
                continue
            seen_coords.add(key)
            voxels_out.append([x, y, z, col_hex])
            color_counts[col_hex] = color_counts.get(col_hex, 0) + 1
            total_voxels += 1

        # Paint: [[x, y, z, dir_0_to_5, "#RRGGBB"], ...]
        paint_in = part_val.get("paint", [])
        if not isinstance(paint_in, list):
            raise ValueError(f"parts.{part_name}.paint must be a list")
        paint_out: List[List[Any]] = []
        for idx, item in enumerate(paint_in):
            if not isinstance(item, list) or len(item) != 5:
                raise ValueError(f"parts.{part_name}.paint[{idx}] must be [x, y, z, dir, color]")
            x, y, z, d, col = item
            if not (isinstance(x, int) and isinstance(y, int) and isinstance(z, int) and isinstance(d, int) and 0 <= d <= 5):
                raise ValueError(f"parts.{part_name}.paint[{idx}] invalid integer coords/dir")
            col_hex = _check_hex(palette.get(col, col), f"parts.{part_name}.paint[{idx}]")
            paint_out.append([x, y, z, d, col_hex])
            total_paints += 1

        # Slabs: [[x0, x1, y0, y1, z0, z1, "#RRGGBB"], ...]
        slabs_in = part_val.get("slabs", [])
        if not isinstance(slabs_in, list):
            raise ValueError(f"parts.{part_name}.slabs must be a list")
        slabs_out: List[List[Any]] = []
        for idx, item in enumerate(slabs_in):
            if not isinstance(item, list) or len(item) != 7:
                raise ValueError(f"parts.{part_name}.slabs[{idx}] must be [x0,x1,y0,y1,z0,z1,color]")
            x0, x1, y0, y1, z0, z1, col = item
            nums = [float(v) for v in (x0, x1, y0, y1, z0, z1)]
            if nums[0] >= nums[1] or nums[2] >= nums[3] or nums[4] >= nums[5]:
                raise ValueError(f"parts.{part_name}.slabs[{idx}] invalid min>=max bounds")
            if not (-16 <= nums[0] and nums[1] <= 16 and -16 <= nums[2] and nums[3] <= 16 and -2 <= nums[4] and nums[5] <= 28):
                raise ValueError(f"parts.{part_name}.slabs[{idx}] out of bounds")
            col_hex = _check_hex(palette.get(col, col), f"parts.{part_name}.slabs[{idx}]")
            slabs_out.append(nums + [col_hex])
            total_slabs += 1

        parts_out[part_name] = {
            "pivot": pivot,
            "outline": outline,
            "voxels": voxels_out,
            "paint": paint_out,
            "slabs": slabs_out,
        }

    if total_voxels < 8:
        raise ValueError("Voxel avatar must have at least 8 voxels across its parts")
    if total_voxels > MAX_VOXELS:
        raise ValueError(f"Total voxel count {total_voxels} exceeds limit {MAX_VOXELS}")
    if total_slabs > MAX_SLABS:
        raise ValueError(f"Total slab count {total_slabs} exceeds limit {MAX_SLABS}")
    if total_paints > MAX_PAINTS:
        raise ValueError(f"Total paint count {total_paints} exceeds limit {MAX_PAINTS}")
    if len(color_counts) > MAX_COLORS:
        raise ValueError(f"Distinct color count {len(color_counts)} exceeds limit {MAX_COLORS}")

    # Pick most vibrant/frequent non-skin color as primary_color
    skin_set = {"#FFDCC2", "#FFFFFF", "#F5F8FC", "#FFFDFC", "#1E2228"}
    non_skin = [(c, n) for c, n in color_counts.items() if c not in skin_set]
    if non_skin:
        primary_color = max(non_skin, key=lambda kv: kv[1])[0]
    else:
        primary_color = max(color_counts.items(), key=lambda kv: kv[1])[0]

    normalized = {
        "key": str(raw_data.get("key", "custom"))[:48],
        "unit": unit,
        "hz": hz,
        "scale": scale,
        "arm_len": float(raw_data.get("arm_len", 2.5)),
        "hair_swing": float(raw_data.get("hair_swing", 1.0)),
        "tail_rest": float(raw_data.get("tail_rest", 0.0)),
        "palette": palette,
        "parts": parts_out,
    }
    meta = {
        "voxel_count": total_voxels,
        "slab_count": total_slabs,
        "distinct_colors": len(color_counts),
        "primary_color": primary_color,
        "parts": sorted(parts_out.keys()),
    }
    return normalized, meta
