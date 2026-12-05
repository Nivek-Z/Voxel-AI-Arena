"""Automated Validation Gate for Admin AI-authored Draft Arenas.

Prevents an external AI from breaking the platform, uploading unsafe referees,
producing non-deterministic scores, or emitting replays that the frontend viewers cannot render.
Supports Python/C++ bots, multi-file bundles, native C++ simulation engines, and multi-modal replays.
"""
import hashlib
from typing import Any, Dict, List, Tuple

from .practice import validate_practice_assets
from .replay_schema import validate_replay_document
from .runner import REFEREE_ALLOWED_IMPORTS, run_arena_match, save_replay_gz
from .sandbox import (
    compile_arena_native_engine,
    validate_python_code,
    validate_submission_artifact,
)

VALID_RATING_ENGINES = {
    "elo",
    "ffa_elo",
    "bradley_terry",
    "bradley_terry_ffa",
    "anchored_bradley_terry",
    "anchored_bradley_terry_ffa",
    "win_rate",
    "numeric_score",
    "numeric_score_mean",
    "numeric_score_sum",
    "numeric_score_max",
    "numeric_score_min",
    "numeric_score_geomean",
    "scenario_relative_cost_log2",
    "scenario_relative_ratio",
    "scenario_relative_minmax",
}
VALID_INTERACTION_MODELS = {"realtime_tick", "single_shot", "benchmark_suite"}
VALID_SUBMISSION_FORMATS = {"python_single_file", "cpp_single_file", "polyglot_bot", "json_config", "file_bundle"}
SEAT_COLORS = [
    "#0F62FE", "#E11D48", "#16A34A", "#D97706",
    "#7C3AED", "#0891B2", "#DB2777", "#4F46E5",
    "#EA580C", "#059669", "#2563EB", "#9333EA",
    "#CA8A04", "#DC2626", "#0D9488", "#6366F1",
]
DEFAULT_VOXELS = ["deepseek", "opus", "gemini", "qwen", "kimi", "grok", "sol", "fable", "astra", "doubao", "glm", "mimo", "gemini_s"]


def validate_manifest(manifest: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    if not isinstance(manifest, dict):
        return ["manifest must be a JSON object"]

    if manifest.get("interaction_model", "realtime_tick") not in VALID_INTERACTION_MODELS:
        errors.append(f"interaction_model must be one of {sorted(VALID_INTERACTION_MODELS)}")
    if manifest.get("submission_format", "python_single_file") not in VALID_SUBMISSION_FORMATS:
        errors.append(f"submission_format must be one of {sorted(VALID_SUBMISSION_FORMATS)}")

    modes = manifest.get("modes")
    if not isinstance(modes, list) or not modes:
        errors.append("manifest.modes must be a non-empty list")
    else:
        seen_keys = set()
        for idx, m in enumerate(modes):
            if not isinstance(m, dict):
                errors.append(f"modes[{idx}] must be an object")
                continue
            key = m.get("key")
            if not key or not isinstance(key, str):
                errors.append(f"modes[{idx}].key is required")
            elif key in seen_keys:
                errors.append(f"Duplicate mode key '{key}'")
            seen_keys.add(key)

            pc = m.get("player_count")
            if not isinstance(pc, int) or not (1 <= pc <= 32):
                errors.append(f"modes[{idx}].player_count must be an integer between 1 and 32")

            re_name = m.get("rating_engine", "elo")
            if re_name not in VALID_RATING_ENGINES:
                errors.append(f"modes[{idx}].rating_engine '{re_name}' invalid; allowed: {sorted(VALID_RATING_ENGINES)}")

            pre_name = m.get("player_rating_engine", re_name)
            if pre_name not in VALID_RATING_ENGINES:
                errors.append(f"modes[{idx}].player_rating_engine '{pre_name}' invalid")

    limits = manifest.get("limits", {})
    if limits and not isinstance(limits, dict):
        errors.append("manifest.limits must be an object")
    elif isinstance(limits, dict):
        if int(limits.get("max_code_bytes", 65536)) > 2 * 1024 * 1024:
            errors.append("limits.max_code_bytes cannot exceed 2097152")
        if int(limits.get("max_steps", 800)) > 10000:
            errors.append("limits.max_steps cannot exceed 10000")

    return errors


def validate_arena_version(version) -> Tuple[bool, Dict[str, Any], str]:
    """Run full safety + compilation + determinism + replay-protocol verification on an ArenaVersion.

    Returns: (passed: bool, report: dict, sample_replay_path: str)
    """
    checks: List[Dict[str, Any]] = []
    passed = True
    sample_replay_path = ""
    sample_replays: Dict[str, str] = {}

    def record(name: str, ok: bool, detail: Any):
        nonlocal passed
        if not ok:
            passed = False
        checks.append({"check": name, "ok": ok, "detail": detail})

    # 1. Manifest check
    manifest_errors = validate_manifest(version.manifest)
    record("manifest_schema", len(manifest_errors) == 0, manifest_errors or "Manifest valid")
    if not manifest_errors and "practice" in version.manifest:
        practice_errors = validate_practice_assets(version.manifest, version.package_files or {})
        record("public_practice_assets", not practice_errors, practice_errors or "Practice files and scenario are valid.")

    # 2. Brief & starter presence
    record(
        "brief_and_starter",
        bool((version.brief_md or "").strip() and (version.starter_code or "").strip()),
        "OK" if ((version.brief_md or "").strip() and (version.starter_code or "").strip()) else "brief_md and starter_code are required",
    )

    # 3. Security AST check on referee_code (if custom)
    if not version.builtin_referee_path:
        ok_ref, ref_errs = validate_python_code(
            version.referee_code,
            max_bytes=262144,
            allow_extra_imports=REFEREE_ALLOWED_IMPORTS,
        )
        record("referee_ast_security", ok_ref, ref_errs or "Referee passed AST sandbox audit")
    else:
        record("referee_ast_security", True, f"Built-in referee: {version.builtin_referee_path}")

    # 3.5. Optional native C++ simulation engine compilation
    compiled_engine_path = ""
    if (version.manifest or {}).get("native_engine"):
        ok_ne, ne_path, ne_err = compile_arena_native_engine(version)
        record("native_engine_compile", ok_ne, ne_err or f"Compiled native C++ engine: {ne_path}")
        if ok_ne:
            compiled_engine_path = ne_path
            version.compiled_engine_dir = ne_path

    # 4. Smoke bots & starter check
    ok_st, st_errs, norm_starter, starter_lang = validate_submission_artifact(version.starter_code, manifest=version.manifest)
    record("starter_validation", ok_st, st_errs or "Starter code valid")

    smoke_bots = version.smoke_bots or {}
    if not isinstance(smoke_bots, dict):
        record("smoke_bots_security", False, "smoke_bots must be a JSON object mapping {bot_name: code_or_bundle}")
        return False, {"passed": False, "checks": checks}, ""
    explicit_smoke_bots = bool(smoke_bots)
    smoke_bots = version.ordered_smoke_bots() or {"starter_a": version.starter_code, "starter_b": version.starter_code}

    bot_items = list(smoke_bots.items())
    smoke_errs = []
    normalized_bots: List[Tuple[str, str, str]] = []
    for bname, bcode in bot_items:
        ok_b, errs_b, norm_b, lang_b = validate_submission_artifact(bcode, manifest=version.manifest)
        if not ok_b:
            smoke_errs.append(f"{bname}: {'; '.join(errs_b)}")
        else:
            normalized_bots.append((bname, norm_b, lang_b))
    record("smoke_bots_security", len(smoke_errs) == 0, smoke_errs or f"{len(bot_items)} smoke bot(s) clean")

    # 4.5. Starter Anti-Leak check: prevent publishing a full reference/optimized solution as starter_code!
    if ok_st and len(smoke_errs) == 0:
        starter_hash = hashlib.sha256((norm_starter or "").encode("utf-8")).hexdigest()
        starter_bytes = len((version.starter_code or "").encode("utf-8"))
        matched_smoke = [
            bname for bname, nb, _ in normalized_bots
            if hashlib.sha256((nb or "").encode("utf-8")).hexdigest() == starter_hash
        ]
        sub_fmt = (version.manifest or {}).get("submission_format", "python_single_file")
        leak_errs: List[str] = []
        if explicit_smoke_bots and matched_smoke and starter_bytes >= 2500 and (
            sub_fmt in ("file_bundle", "json_config") or len(normalized_bots) >= 2
        ):
            leak_errs.append(
                f"starter_code ({starter_bytes} bytes) is identical to reference smoke_bot(s) {matched_smoke}. "
                "starter_code MUST be a minimal format-demo template, never a strong reference solution!"
            )
        # For large solo-mode starters (or when anti_cheat.max_starter_score is configured), verify starter doesn't ace solo mode
        anti_cheat = (version.manifest or {}).get("anti_cheat") or {}
        max_starter_score = anti_cheat.get("max_starter_score")
        solo_modes = [m for m in (version.manifest or {}).get("modes", []) if int(m.get("player_count", 1)) == 1]
        if not leak_errs and solo_modes and (max_starter_score is not None or starter_bytes >= 2500):
            threshold = float(max_starter_score) if max_starter_score is not None else 60.0
            first_solo = solo_modes[0]
            raw_sc = first_solo.get("scenarios") or first_solo.get("maps") or ["default"]
            first_map = raw_sc[0]["key"] if isinstance(raw_sc[0], dict) else str(raw_sc[0])
            try:
                st_run = run_arena_match(
                    manifest=version.manifest,
                    mode_key=first_solo["key"],
                    map_name=first_map,
                    seed=42,
                    participants=[{
                        "seat": 0,
                        "name": "starter_audit",
                        "code": norm_starter,
                        "language": starter_lang,
                        "voxel_slug": DEFAULT_VOXELS[0],
                        "color": SEAT_COLORS[0],
                    }],
                    builtin_referee_path=version.builtin_referee_path,
                    referee_code=version.referee_code,
                    package_files=version.package_files or {},
                    compiled_engine_path=compiled_engine_path,
                    record_replay=False,
                )
                st_scores = st_run["result"].get("scores") or [0.0]
                st_score = float(st_scores[0]) if st_scores else 0.0
                if st_score >= threshold:
                    leak_errs.append(
                        f"starter_code scored {st_score:.2f} (>= {threshold:.1f}) on solo mode '{first_solo['key']}/{first_map}'. "
                        "Downgrade starter_code to a minimal format-demo template so contestants cannot copy a passing solution."
                    )
            except Exception as e:
                leak_errs.append(f"starter_code failed solo anti-leak execution check: {e}")
        record(
            "starter_anti_leak",
            len(leak_errs) == 0,
            leak_errs or f"Starter template clean ({starter_bytes} bytes, no baseline solution leak detected)",
        )

    if not passed:
        return False, {"passed": False, "checks": checks}, ""

    # 5. Live smoke execution + determinism + replay schema verification per mode
    for mode in version.manifest.get("modes", []):
        mkey = mode["key"]
        pc = int(mode["player_count"])
        raw_scenarios = mode.get("scenarios") or mode.get("maps") or ["default"]
        first_sc = raw_scenarios[0]
        map_name = first_sc["key"] if isinstance(first_sc, dict) else str(first_sc)

        participants = []
        for s in range(pc):
            bname, bcode, blang = normalized_bots[s % len(normalized_bots)]
            participants.append(
                {
                    "seat": s,
                    "name": f"{bname}_{s}",
                    "code": bcode,
                    "language": blang,
                    "voxel_slug": DEFAULT_VOXELS[s % len(DEFAULT_VOXELS)],
                    "color": SEAT_COLORS[s % len(SEAT_COLORS)],
                }
            )

        try:
            run1 = run_arena_match(
                manifest=version.manifest,
                mode_key=mkey,
                map_name=map_name,
                seed=42,
                participants=participants,
                builtin_referee_path=version.builtin_referee_path,
                referee_code=version.referee_code,
                package_files=version.package_files or {},
                compiled_engine_path=compiled_engine_path,
                record_replay=True,
            )
            run2 = run_arena_match(
                manifest=version.manifest,
                mode_key=mkey,
                map_name=map_name,
                seed=42,
                participants=participants,
                builtin_referee_path=version.builtin_referee_path,
                referee_code=version.referee_code,
                package_files=version.package_files or {},
                compiled_engine_path=compiled_engine_path,
                record_replay=False,
            )
        except Exception as e:
            record(f"mode_{mkey}_execution", False, f"Referee crashed during smoke run: {e}")
            continue

        # Determinism check (skip strict score equality for timing-based benchmark_suite modes!)
        is_timing_bench = (version.manifest or {}).get("interaction_model") == "benchmark_suite"
        det_ok = run1["result"].get("ranks") == run2["result"].get("ranks") and (
            is_timing_bench or run1["result"].get("scores") == run2["result"].get("scores")
        )
        record(
            f"mode_{mkey}_determinism",
            det_ok,
            {
                "run1_ranks": run1["result"].get("ranks"),
                "run2_ranks": run2["result"].get("ranks"),
                "elapsed_ms": run1["elapsed_ms"],
            },
        )

        # Replay schema check (supports voxel-scene-v1, metrics-report-v1, and custom-html-v1)
        replay_errs = validate_replay_document(run1["replay"])
        rep_doc = run1["replay"] or {}
        if rep_doc.get("protocol") == "custom-html-v1":
            pkg = version.package_files or {}
            if rep_doc.get("viewer_template"):
                tpl_path = str(rep_doc["viewer_template"]).split("?", 1)[0]
                if tpl_path not in pkg:
                    replay_errs.append(f"viewer_template '{tpl_path}' missing from package_files")
            for vt in rep_doc.get("viewer_templates") or []:
                if isinstance(vt, dict) and vt.get("path"):
                    vt_path = str(vt["path"]).split("?", 1)[0]
                    if vt_path not in pkg:
                        replay_errs.append(f"viewer_templates path '{vt_path}' missing from package_files")
        proto = rep_doc.get("protocol", "unknown")
        record(
            f"mode_{mkey}_replay_protocol",
            len(replay_errs) == 0,
            replay_errs or f"Valid {proto} replay",
        )

        if len(replay_errs) == 0:
            saved_p = save_replay_gz(run1["replay"], prefix=f"preview_{version.arena.slug}_{mkey}")
            sample_replays[mkey] = saved_p
            if not sample_replay_path:
                sample_replay_path = saved_p

    version.sample_replays = sample_replays
    return passed, {
        "passed": passed,
        "checks": checks,
        "sample_replay_path": sample_replay_path,
        "sample_replays": sample_replays,
    }, sample_replay_path
