"""Versioned public practice materials and bounded, unranked batch tests."""

import io
import re
from collections import defaultdict
from itertools import product
from threading import BoundedSemaphore
from zipfile import ZIP_DEFLATED, ZipFile

from .runner import run_arena_match
from .sandbox import is_safe_rel_path, validate_submission_artifact


MAX_CASES = 16
_BATCH_SLOTS = BoundedSemaphore(2)
_COLORS = ("#E11D48", "#16A34A", "#D97706", "#0891B2", "#6D28D9", "#DB2777", "#4F46E5")
_VOXELS = ("opus", "gemini", "qwen", "kimi", "grok", "sol", "fable")


class PracticeBusy(RuntimeError):
    pass


def normalize_mode_scenarios(mode_cfg):
    """Normalize an arena's scenario descriptors or legacy map list."""
    raw = mode_cfg.get("scenarios")
    if isinstance(raw, list) and raw:
        out = []
        for item in raw:
            if isinstance(item, dict) and item.get("key"):
                out.append({
                    "key": str(item["key"]),
                    "label": str(item.get("label") or item["key"]),
                    "group": str(item.get("group") or "default"),
                })
            elif isinstance(item, str):
                out.append({"key": item, "label": item, "group": "default"})
        if out:
            return out
    maps = mode_cfg.get("maps")
    if isinstance(maps, list) and maps:
        return [{"key": str(m), "label": str(m), "group": "default"} for m in maps]
    return [{"key": "default", "label": "默认场景", "group": "default"}]


def practice_maps(manifest, mode):
    scenarios = normalize_mode_scenarios(mode)
    if "practice" in manifest and manifest["practice"].get("public_only", True):
        scenarios = [row for row in scenarios if row["group"] in ("public", "default")]
    return [row["key"] for row in scenarios]


def validate_practice_assets(manifest, files):
    if "practice" not in manifest:
        return []
    config = manifest["practice"]
    if not isinstance(config, dict):
        return ["manifest.practice must be an object."]
    paths = config.get("public_files", [])
    if not isinstance(paths, list) or any(not is_safe_rel_path(p) or ':' in p for p in paths):
        return ["practice.public_files must be a list of safe relative paths."]
    if len(paths) != len(set(paths)):
        return ["practice.public_files must not contain duplicates."]
    if any(not isinstance(files.get(path), str) for path in paths):
        return ["Every practice.public_files path must exist in package_files."]
    if "public_only" in config and type(config["public_only"]) is not bool:
        return ["practice.public_only must be a boolean."]
    seeds = config.get("seeds", [101, 202])
    if not isinstance(seeds, list) or not seeds or any(type(seed) is not int for seed in seeds):
        return ["practice.seeds must be a non-empty list of integers."]
    if not any(practice_maps(manifest, mode) for mode in manifest.get("modes", [])):
        return ["Practice requires a playable scenario."]
    return []


def baselines(version):
    return version.ordered_smoke_bots() or {"baseline": version.starter_code}


def practice_info(version, kit_url):
    if "practice" not in version.manifest:
        return None
    config = version.manifest["practice"]
    cases = []
    modes = []
    seeds = config.get("seeds", [101, 202])
    for mode in version.manifest["modes"]:
        maps = practice_maps(version.manifest, mode)
        modes.append({"mode_key": mode["key"], "map_names": maps, "player_count": mode["player_count"]})
        if maps and not cases:
            cases = [
                {"mode_key": mode["key"], "map_name": name, "seed": seed, "seat": seat}
                for name, seed, seat in product(maps[:2], seeds[:2], range(min(2, mode["player_count"])))
            ]
    return {
        "kit_url": kit_url if config.get("public_files") else None,
        "public_files": config.get("public_files", []),
        "opponents": list(baselines(version)),
        "modes": modes,
        "max_cases": MAX_CASES,
        "recommended_cases": cases,
    }


def build_practice_zip(version):
    config = version.manifest.get("practice", {})
    paths = config.get("public_files", [])
    if not paths or validate_practice_assets(version.manifest, version.package_files):
        return None
    buf = io.BytesIO()
    with ZipFile(buf, "w", compression=ZIP_DEFLATED) as kit:
        for path in paths:
            kit.writestr(path, version.package_files[path])
    return buf.getvalue()


def parse_practice_case(version, data, default_mode=None, *, legacy=False):
    if not isinstance(data, dict):
        raise ValueError("Each practice case must be an object.")
    mode_key = data.get("mode_key") or default_mode or version.default_mode_key()
    mode = version.get_mode(mode_key)
    if not mode:
        raise ValueError(f"Unknown mode '{mode_key}'.")
    maps = practice_maps(version.manifest, mode)
    if not maps:
        raise ValueError(f"No public practice scenario for mode '{mode_key}'.")
    name = data.get("map_name")
    if name in (None, "") or (legacy and "practice" not in version.manifest and name not in maps):
        name = maps[0]
    if name not in maps:
        raise ValueError(f"Map '{name}' is not available for practice in mode '{mode_key}'.")
    seed = data.get("seed", 101)
    if isinstance(seed, str) and re.fullmatch(r"-?[0-9]{1,19}", seed):
        seed = int(seed)
    if type(seed) is not int or not -(1 << 63) <= seed < (1 << 63):
        raise ValueError("seed must be a signed 64-bit integer.")
    seat = data.get("seat", 0)
    if type(seat) is not int or not 0 <= seat < mode["player_count"]:
        raise ValueError(f"seat must be between 0 and {mode['player_count'] - 1}.")
    opponent = data.get("opponent")
    if opponent is not None and (not isinstance(opponent, str) or opponent not in baselines(version)):
        raise ValueError("opponent must be a named practice baseline.")
    return {"mode_key": mode_key, "map_name": name, "seed": seed, "seat": seat, "opponent": opponent}


def run_practice_case(version, candidate, case, *, record_replay=False):
    roster = list(baselines(version).items())
    if case["opponent"]:
        name = case["opponent"]
        roster = [(name, dict(roster)[name])]
    mode = version.get_mode(case["mode_key"])
    parts = []
    opponent_index = 0
    prepared = {}
    for seat in range(mode["player_count"]):
        if seat == case["seat"]:
            parts.append({**candidate, "seat": seat})
            continue
        i = opponent_index
        opponent_index += 1
        name, code = roster[i % len(roster)]
        if name not in prepared:
            _, _, payload, language = validate_submission_artifact(code, manifest=version.manifest)
            prepared[name] = (payload or code, language)
        payload, language = prepared[name]
        parts.append({
            "seat": seat, "name": f"Baseline:{name}", "code": payload, "language": language,
            "voxel_slug": _VOXELS[i % len(_VOXELS)], "color": _COLORS[i % len(_COLORS)],
        })
    return run_arena_match(
        manifest=version.manifest, mode_key=case["mode_key"], map_name=case["map_name"], seed=case["seed"],
        participants=parts, builtin_referee_path=version.builtin_referee_path, referee_code=version.referee_code,
        package_files=version.package_files or {}, compiled_engine_path=version.compiled_engine_dir or "",
        record_replay=record_replay,
    )


def practice_result(case, out):
    seat = case["seat"]
    result = out["result"]
    diag = out["diagnostics"][seat]
    ranks, scores = result.get("ranks") or [], result.get("scores") or []
    return {
        "mode_key": case["mode_key"], "map_name": case["map_name"], "seed": case["seed"],
        "your_seat": seat, "opponent": case["opponent"], "elapsed_ms": out["elapsed_ms"],
        "your_rank": ranks[seat] if seat < len(ranks) else None,
        "your_score": scores[seat] if seat < len(scores) else None,
        "won": seat in (result.get("winner_seats") or []),
        "summary": result.get("summary", ""), "diagnostics": diag,
    }


def run_practice_batch(version, candidate, data):
    if "practice" not in version.manifest:
        raise ValueError("This arena version does not enable batch practice.")
    raw_cases = data.get("cases")
    if not isinstance(raw_cases, list) or not 1 <= len(raw_cases) <= MAX_CASES:
        raise ValueError(f"cases must contain 1 to {MAX_CASES} practice cases.")
    cases = [parse_practice_case(version, case, data.get("mode_key")) for case in raw_cases]
    if not _BATCH_SLOTS.acquire(blocking=False):
        raise PracticeBusy("Practice batches are busy. Retry shortly.")
    try:
        rows = [practice_result(case, run_practice_case(version, candidate, case)) for case in cases]
    finally:
        _BATCH_SLOTS.release()

    scores = defaultdict(list)
    for row in rows:
        diag = row["diagnostics"]
        row["passed"] = not diag["crashed"] and not diag["timeouts"]
        scores[row["mode_key"]].append(row)
    by_mode = {}
    for mode, members in scores.items():
        values = [r["your_score"] for r in members if r["your_score"] is not None]
        by_mode[mode] = {
            "matches": len(members),
            "wins": sum(r["won"] for r in members),
            "average_score": round(sum(values) / len(values), 3) if values else None,
        }
    return {
        "passed": all(row["passed"] for row in rows), "matches": len(rows), "by_mode": by_mode,
        "crashes": sum(r["diagnostics"]["crashed"] for r in rows),
        "timeouts": sum(r["diagnostics"]["timeouts"] for r in rows), "cases": rows,
    }
