"""Validator for Multi-Modal Replay Protocols:
- voxel-scene-v1: Universal 3D Voxel Scene-Graph Replay (actors, props, beams, custom_blocks, tile_updates, iso/side/top)
- metrics-report-v1: Structured benchmark/workload report (for code optimization, algorithm speedups, verification suites)
- custom-html-v1: Sandboxed self-contained HTML viewer + JSON payload (for bespoke 2D Canvas/SVG or original viewer.html)
"""
import math
from typing import Any, Dict, List

PROTOCOL_VOXEL = "voxel-scene-v1"
PROTOCOL_METRICS = "metrics-report-v1"
PROTOCOL_HTML = "custom-html-v1"
PROTOCOL_VERSION = PROTOCOL_VOXEL  # backward-compatible alias
VALID_PROTOCOLS = {PROTOCOL_VOXEL, PROTOCOL_METRICS, PROTOCOL_HTML}

MAX_REPLAY_FRAMES = 4000
MAX_CUSTOM_BLOCKS = 2000
MAX_BEAMS_PER_FRAME = 500
MAX_TILE_UPDATES_PER_FRAME = 1500
MAX_CUSTOM_HTML_BYTES = 524288
VALID_CAMERAS = {"iso", "top", "side"}
VALID_ANIMS = {"idle", "walk", "run", "throw", "attack", "slash", "kick", "dash", "stun", "recall", "jump", "hit", "ko", "victory"}
VALID_FACES = {"open", "tight", "happy"}
VALID_FX_KINDS = {"ring", "burst", "beam", "slash_arc", "text", "shake"}


def _is_finite_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _is_vec3(v: Any) -> bool:
    return isinstance(v, (list, tuple)) and len(v) == 3 and all(_is_finite_num(c) for c in v)


def _validate_result_block(doc: Dict[str, Any], errors: List[str]):
    result = doc.get("result")
    if not isinstance(result, dict):
        errors.append("result must be an object")
    else:
        for rk in ("ranks", "scores"):
            if not isinstance(result.get(rk), list):
                errors.append(f"result.{rk} must be a list")


def _validate_metrics_report(doc: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    for req in ("arena_slug", "mode", "cases", "result"):
        if req not in doc:
            errors.append(f"Missing required field '{req}'")
    if errors:
        return errors

    cases = doc["cases"]
    if not isinstance(cases, list) or not cases:
        errors.append("cases must be a non-empty list")
    elif len(cases) > 500:
        errors.append("cases count exceeds max 500")
    else:
        for i, c in enumerate(cases[:100]):
            if not isinstance(c, dict) or "name" not in c or "passed" not in c:
                errors.append(f"cases[{i}] must contain 'name' and boolean 'passed'")

    _validate_result_block(doc, errors)
    return errors


def _validate_custom_html(doc: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    for req in ("arena_slug", "mode", "result"):
        if req not in doc:
            errors.append(f"Missing required field '{req}'")
    if errors:
        return errors

    html = doc.get("html")
    vt = doc.get("viewer_template")
    vts = doc.get("viewer_templates")
    has_inline = isinstance(html, str) and bool(html.strip())
    has_tpl = isinstance(vt, str) and bool(vt.strip())
    has_tpls = isinstance(vts, list) and len(vts) > 0 and all(isinstance(x, dict) and x.get("path") for x in vts)

    if not (has_inline or has_tpl or has_tpls):
        errors.append("custom-html-v1 requires 'html', 'viewer_template', or 'viewer_templates'")
    elif has_inline and len(html.encode("utf-8")) > MAX_CUSTOM_HTML_BYTES:
        errors.append(f"html exceeds max size {MAX_CUSTOM_HTML_BYTES} bytes")

    _validate_result_block(doc, errors)
    return errors


def validate_replay_document(doc: Dict[str, Any]) -> List[str]:
    """Return list of validation errors (empty list = valid)."""
    if not isinstance(doc, dict):
        return ["Replay root must be a JSON object"]

    proto = doc.get("protocol")
    if proto == PROTOCOL_METRICS:
        return _validate_metrics_report(doc)
    if proto == PROTOCOL_HTML:
        return _validate_custom_html(doc)
    if proto != PROTOCOL_VOXEL:
        return [f"protocol must be one of {sorted(VALID_PROTOCOLS)}"]

    errors: List[str] = []
    for req in ("arena_slug", "mode", "world", "actors_meta", "frames", "result"):
        if req not in doc:
            errors.append(f"Missing required field '{req}'")
    if errors:
        return errors

    world = doc["world"]
    if not isinstance(world, dict):
        errors.append("world must be an object")
    else:
        for dim in ("width", "depth"):
            if not _is_finite_num(world.get(dim)) or world[dim] <= 0 or world[dim] > 200:
                errors.append(f"world.{dim} must be a positive number <= 200")
        if "height" in world and world["height"] is not None:
            if not _is_finite_num(world["height"]) or world["height"] <= 0 or world["height"] > 200:
                errors.append("world.height must be a positive number <= 200")
        if "default_camera" in world and world["default_camera"] is not None:
            if world["default_camera"] not in VALID_CAMERAS:
                errors.append(f"world.default_camera must be one of {sorted(VALID_CAMERAS)}")
        if "custom_blocks" in world and world["custom_blocks"] is not None:
            cblocks = world["custom_blocks"]
            if not isinstance(cblocks, list):
                errors.append("world.custom_blocks must be a list")
            elif len(cblocks) > MAX_CUSTOM_BLOCKS:
                errors.append(f"world.custom_blocks count {len(cblocks)} exceeds max {MAX_CUSTOM_BLOCKS}")
            else:
                for bi, blk in enumerate(cblocks[:200]):
                    if isinstance(blk, dict):
                        for k in ("x", "y", "z", "w", "h", "d"):
                            if not _is_finite_num(blk.get(k)):
                                errors.append(f"world.custom_blocks[{bi}].{k} must be a finite number")
                        for dimk in ("w", "h", "d"):
                            if _is_finite_num(blk.get(dimk)) and blk[dimk] <= 0:
                                errors.append(f"world.custom_blocks[{bi}].{dimk} must be > 0")
                    elif isinstance(blk, (list, tuple)) and len(blk) in (6, 7):
                        if not all(_is_finite_num(v) for v in blk[:6]) or any(v <= 0 for v in blk[3:6]):
                            errors.append(f"world.custom_blocks[{bi}] tuple must be [x,y,z,w>0,h>0,d>0,color?]")
                    else:
                        errors.append(f"world.custom_blocks[{bi}] must be {{x,y,z,w,h,d,color?}} or [x,y,z,w,h,d,color?]")

    actors_meta = doc["actors_meta"]
    if not isinstance(actors_meta, list):
        errors.append("actors_meta must be a list (may be empty [] for avatarless arenas)")
    else:
        for i, a in enumerate(actors_meta):
            if not isinstance(a, dict) or "seat" not in a or "name" not in a:
                errors.append(f"actors_meta[{i}] must contain 'seat' and 'name'")

    frames = doc["frames"]
    if not isinstance(frames, list) or not frames:
        errors.append("frames must be a non-empty list")
    elif len(frames) > MAX_REPLAY_FRAMES:
        errors.append(f"frames count {len(frames)} exceeds max {MAX_REPLAY_FRAMES}")
    else:
        indices = sorted(set([0, len(frames) - 1, len(frames) // 2] + list(range(0, len(frames), max(1, len(frames) // 40)))))
        for idx in indices:
            fr = frames[idx]
            if not isinstance(fr, dict) or "t" not in fr:
                errors.append(f"frames[{idx}] missing 't'")
                continue
            actors = fr.get("actors", [])
            if not isinstance(actors, list):
                errors.append(f"frames[{idx}].actors must be a list")
                continue
            for ai, act in enumerate(actors):
                if not isinstance(act, dict):
                    errors.append(f"frames[{idx}].actors[{ai}] must be an object")
                    continue
                for k in ("seat", "x", "y", "z"):
                    if not _is_finite_num(act.get(k)):
                        errors.append(f"frames[{idx}].actors[{ai}].{k} must be a finite number")
                anim = act.get("anim", "idle")
                if anim not in VALID_ANIMS:
                    errors.append(f"frames[{idx}].actors[{ai}].anim '{anim}' invalid")
            for pi, prop in enumerate(fr.get("props", [])):
                if not isinstance(prop, dict):
                    errors.append(f"frames[{idx}].props[{pi}] must be an object")
                    continue
                if "id" not in prop:
                    errors.append(f"frames[{idx}].props[{pi}] missing 'id'")
                for k in ("x", "y", "z"):
                    if not _is_finite_num(prop.get(k)):
                        errors.append(f"frames[{idx}].props[{pi}].{k} must be a finite number")
            beams = fr.get("beams")
            if beams is not None:
                if not isinstance(beams, list):
                    errors.append(f"frames[{idx}].beams must be a list")
                elif len(beams) > MAX_BEAMS_PER_FRAME:
                    errors.append(f"frames[{idx}].beams count {len(beams)} exceeds max {MAX_BEAMS_PER_FRAME}")
                else:
                    for bi, bm in enumerate(beams):
                        if not isinstance(bm, dict) or not _is_vec3(bm.get("p0")) or not _is_vec3(bm.get("p1")):
                            errors.append(f"frames[{idx}].beams[{bi}] must contain finite vec3 'p0' and 'p1'")
                            continue
                        if "radius" in bm and bm["radius"] is not None:
                            if not _is_finite_num(bm["radius"]) or bm["radius"] <= 0:
                                errors.append(f"frames[{idx}].beams[{bi}].radius must be > 0")
                        if "stress" in bm and bm["stress"] is not None and not _is_finite_num(bm["stress"]):
                            errors.append(f"frames[{idx}].beams[{bi}].stress must be a finite number")
            tile_updates = fr.get("tile_updates")
            if tile_updates is not None:
                if not isinstance(tile_updates, list):
                    errors.append(f"frames[{idx}].tile_updates must be a list")
                elif len(tile_updates) > MAX_TILE_UPDATES_PER_FRAME:
                    errors.append(f"frames[{idx}].tile_updates exceeds max {MAX_TILE_UPDATES_PER_FRAME}")
                else:
                    for ti, tu in enumerate(tile_updates[:100]):
                        if isinstance(tu, (list, tuple)) and len(tu) in (3, 4):
                            if not (isinstance(tu[0], int) and isinstance(tu[1], int)):
                                errors.append(f"frames[{idx}].tile_updates[{ti}] gx/gy must be ints")
                        elif isinstance(tu, dict):
                            if not (isinstance(tu.get("gx"), int) and isinstance(tu.get("gy"), int)):
                                errors.append(f"frames[{idx}].tile_updates[{ti}] gx/gy must be ints")
                        else:
                            errors.append(f"frames[{idx}].tile_updates[{ti}] must be [gx,gy,color,dy?] or {{gx,gy,color,dy?}}")
            for fi, fx in enumerate(fr.get("fx", [])):
                if not isinstance(fx, dict) or fx.get("kind") not in VALID_FX_KINDS:
                    errors.append(f"frames[{idx}].fx[{fi}] invalid kind")

    _validate_result_block(doc, errors)
    return errors
