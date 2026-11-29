"""Game-agnostic, Polyglot Arena Runner supporting built-in and AI-authored referees,
Python/C++ bots, hybrid multi-file bundles (configs + executable bots),
stateful native C++ simulation engines, and multi-modal replays.
"""
import gzip
import importlib
import json
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from django.conf import settings

from .sandbox import (
    BotProcess,
    SAFE_BOT_IMPORTS,
    SafeEngineRunner,
    normalize_bundle_payload,
    resolve_bundle_bot_entry,
    validate_python_code,
    validate_submission_artifact,
)

REFEREE_ALLOWED_IMPORTS = SAFE_BOT_IMPORTS | {"typing", "dataclasses", "base64", "gzip"}


def load_referee_class(
    builtin_path: str = "",
    referee_code: str = "",
    *,
    engine_api: Optional[SafeEngineRunner] = None,
):
    """Load ArenaReferee class from either a built-in module path or validated AI-authored code."""
    if builtin_path:
        mod_path, cls_name = builtin_path.split(":")
        mod = importlib.import_module(mod_path)
        return getattr(mod, cls_name)

    ok, errors = validate_python_code(
        referee_code,
        max_bytes=262144,
        allow_extra_imports=REFEREE_ALLOWED_IMPORTS,
    )
    if not ok:
        raise ValueError("Referee security validation failed: " + "; ".join(errors))

    import builtins as _b

    def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
        root = name.split(".")[0]
        if level != 0 or root not in REFEREE_ALLOWED_IMPORTS:
            raise ImportError(f"Referee sandbox blocked import: {name}")
        return _b.__import__(name, globals, locals, fromlist, level)

    safe_builtins = {
        k: getattr(_b, k)
        for k in dir(_b)
        if k not in ("open", "eval", "exec", "compile", "breakpoint", "__import__", "memoryview")
    }
    safe_builtins["__import__"] = _safe_import

    namespace: Dict[str, Any] = {
        "__builtins__": safe_builtins,
        "__name__": "custom_arena_referee",
        "ENGINE_API": engine_api or SafeEngineRunner(),
    }
    exec(compile(referee_code, "<arena_referee>", "exec"), namespace)
    cls = namespace.get("ArenaReferee")
    if cls is None:
        raise ValueError("referee_code must define class 'ArenaReferee'")
    for method in ("setup", "observe", "step", "result"):
        if not callable(getattr(cls, method, None)):
            raise ValueError(f"ArenaReferee must implement method '{method}'")
    return cls


def save_replay_gz(replay_doc: Dict[str, Any], prefix: str = "match") -> str:
    """Save replay JSON compressed with gzip under MEDIA_ROOT/replays and return relative path."""
    replays_dir: Path = settings.REPLAYS_DIR
    replays_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{prefix}_{uuid.uuid4().hex[:12]}.json.gz"
    abs_path = replays_dir / filename
    raw = json.dumps(replay_doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    with gzip.open(abs_path, "wb", compresslevel=6) as f:
        f.write(raw)
    return f"replays/{filename}"


def load_replay_gz(rel_path: str) -> Dict[str, Any]:
    abs_path = Path(settings.MEDIA_ROOT) / rel_path
    with gzip.open(abs_path, "rb") as f:
        return json.loads(f.read().decode("utf-8"))


def run_arena_match(**kwargs) -> Dict[str, Any]:
    """Run the referee and bots to completion without an external seat."""
    driver = _arena_match(**kwargs)
    try:
        next(driver)
    except StopIteration as finished:
        return finished.value
    finally:
        driver.close()
    raise RuntimeError("Automated matches cannot pause for seat input.")


def play_arena_match(*, human_seat: int, **kwargs):
    """Yield the initial state and accept one action with each generator resume."""
    return _arena_match(human_seat=human_seat, record_replay=False, **kwargs)


def _arena_match(
    *,
    manifest: Dict[str, Any],
    mode_key: str,
    map_name: str,
    seed: int,
    participants: List[Dict[str, Any]],
    builtin_referee_path: str = "",
    referee_code: str = "",
    package_files: Optional[Dict[str, str]] = None,
    compiled_engine_path: str = "",
    record_replay: bool = True,
    human_seat: Optional[int] = None,
):
    """Execute one complete sandboxed match for ANY arena conforming to the Universal Arena Contract.

    Supports:
    - Single-file Python / C++ / Polyglot interactive bots (`realtime_tick` & `single_shot`)
    - Pure `json_config` and multi-file `file_bundle` submissions
    - Hybrid `file_bundle` (configs + executable `bundle_schema.bot_entry`) in BOTH `realtime_tick`
      AND `single_shot` (via `ENGINE_API.run_native_with_bots` / `ENGINE_API.start_seat_bot` / `open_native_session`)!
    - Single-line AND multi-line (`io_protocol.response_mode == 'until_marker'`) bot responses!
    """
    t0 = time.monotonic()
    interaction_model = manifest.get("interaction_model", "realtime_tick")
    submission_format = manifest.get("submission_format", "python_single_file")
    bundle_schema = manifest.get("bundle_schema") or {}
    has_bundle_bot = bool(
        submission_format == "file_bundle"
        and (bundle_schema.get("bot_entry") or bundle_schema.get("bot_entries"))
    )

    # Pre-parse bundle_files onto a shallow copy of participants so setup() can inspect formations/configs immediately
    enriched_participants: List[Dict[str, Any]] = []
    for p in participants:
        ep = dict(p)
        if submission_format == "file_bundle":
            bfiles, _, _ = normalize_bundle_payload(p.get("code", ""))
            ep["bundle_files"] = bfiles or {}
        enriched_participants.append(ep)

    engine_api = SafeEngineRunner(
        native_engine_path=compiled_engine_path,
        package_files=package_files or {},
        manifest=manifest,
        participants=enriched_participants,
    )
    ref_cls = load_referee_class(
        builtin_path=builtin_referee_path,
        referee_code=referee_code,
        engine_api=engine_api,
    )
    ref = ref_cls()
    setattr(ref, "engine_api", engine_api)

    limits = manifest.get("limits", {})
    step_timeout_ms = int(limits.get("step_timeout_ms", 150))
    first_step_timeout_ms = int(limits.get("first_step_timeout_ms", 1500))
    max_memory_mb = int(limits.get("max_memory_mb", 128))
    max_cpu_sec = int(limits.get("max_cpu_sec", 30))
    max_steps = int(limits.get("max_steps", 800))

    io_proto = manifest.get("io_protocol") or {}
    response_mode = str(io_proto.get("response_mode") or "line")
    end_marker = str(io_proto.get("end_marker") or "END")

    frames: List[Dict[str, Any]] = []
    diagnostics: List[Dict[str, Any]] = [
        {"seat": i, "name": p["name"], "timeouts": 0, "crashed": False, "error": "", "stderr": []}
        for i, p in enumerate(enriched_participants)
    ]

    def _append_frame(frame_or_list):
        if not record_replay or not frame_or_list:
            return
        if isinstance(frame_or_list, list):
            frames.extend(frame_or_list)
        else:
            frames.append(frame_or_list)

    try:
        setup_info = ref.setup(mode_key, map_name, seed, enriched_participants) or {}
        headers: List[str] = setup_info.get("headers", ["" for _ in enriched_participants])
        world: Dict[str, Any] = setup_info.get("world") or {"width": 12.0, "depth": 12.0}
        actors_meta: List[Dict[str, Any]] = setup_info.get("actors_meta", [])
        prop_defs: Dict[str, Any] = setup_info.get("prop_defs", {})
        tick_rate: int = int(setup_info.get("tick_rate", 20))
        theme: str = str(setup_info.get("theme", "default"))

        if setup_info.get("initial_frame") and record_replay:
            frames.append(setup_info["initial_frame"])

        # Case 1: Declarative payloads (json_config, benchmark_suite, or single_shot file_bundle)
        # Note: single_shot file_bundle WITH bot_entry can invoke ENGINE_API.run_native_with_bots() / start_seat_bot() inside step()!
        use_declarative = (
            submission_format == "json_config"
            or interaction_model == "benchmark_suite"
            or (submission_format == "file_bundle" and (not has_bundle_bot or interaction_model == "single_shot"))
        )
        if human_seat is not None and (use_declarative or interaction_model != "realtime_tick"):
            raise ValueError("This match does not accept per-step player input.")

        if use_declarative:
            payloads: List[str] = []
            for i, p in enumerate(enriched_participants):
                ok, errs, norm_code, _ = validate_submission_artifact(
                    p["code"],
                    manifest=manifest,
                    language=p.get("language") or "",
                )
                if not ok:
                    diagnostics[i]["crashed"] = True
                    diagnostics[i]["error"] = "; ".join(errs)
                    payloads.append("{}")
                else:
                    payloads.append(norm_code)
            for _ in range(max(1, max_steps)):
                over, frame = ref.step(payloads)
                _append_frame(frame)
                if over:
                    break
        else:
            # Case 2: Interactive sandboxed BotProcesses (single-file Python/C++/Polyglot OR realtime_tick hybrid file_bundle!)
            procs: List[Optional[BotProcess]] = []
            try:
                for i, p in enumerate(enriched_participants):
                    if i == human_seat:
                        procs.append(None)
                        continue
                    ok, errs, norm_code, lang = validate_submission_artifact(
                        p["code"],
                        manifest=manifest,
                        language=p.get("language") or "",
                    )
                    if not ok:
                        diagnostics[i]["crashed"] = True
                        diagnostics[i]["error"] = "; ".join(errs)
                        procs.append(None)
                        continue

                    bfiles = None
                    bot_entry = ""
                    if submission_format == "file_bundle":
                        bfiles = p.get("bundle_files") or {}
                        entry_path, entry_lang = resolve_bundle_bot_entry(bfiles, bundle_schema)
                        if not entry_path or not entry_lang:
                            # Optional bot_entry omitted cleanly (referee runs default AI)
                            procs.append(None)
                            continue
                        bot_entry = entry_path
                        lang = entry_lang
                        norm_code = bfiles.get(entry_path, "")

                    bp = BotProcess(
                        norm_code,
                        language=lang,
                        bundle_files=bfiles,
                        bot_entry=bot_entry,
                        cpp_sdk=manifest.get("cpp_sdk") or {},
                        package_files=package_files or {},
                        max_memory_mb=max_memory_mb,
                        max_cpu_sec=max_cpu_sec,
                        step_timeout_ms=step_timeout_ms,
                        first_step_timeout_ms=first_step_timeout_ms,
                    )
                    if bp.start():
                        if i < len(headers) and headers[i]:
                            bp.send(headers[i])
                        procs.append(bp)
                    else:
                        diagnostics[i]["crashed"] = True
                        diagnostics[i]["error"] = bp.error_reason
                        procs.append(None)

                max_timeouts_before_retire = int(limits.get("max_timeouts", 20))
                if human_seat is not None:
                    if any((bp is None or not bp.alive) for i, bp in enumerate(procs) if i != human_seat):
                        raise RuntimeError("A replay opponent could not start.")
                    # Custom tick referees may provide a full board snapshot for live views.
                    snapshot = getattr(ref, "snapshot", None)
                    experience_frame = getattr(ref, "experience_frame", None)

                    def player_frame(frame):
                        if callable(experience_frame):
                            return experience_frame(human_seat, frame)
                        return snapshot() if callable(snapshot) else frame

                    human_action = yield {"setup": setup_info, "frame": player_frame(setup_info.get("initial_frame", {}))}

                for _step in range(max_steps):
                    actions: List[Optional[str]] = [None] * len(enriched_participants)
                    if human_seat is not None:
                        actions[human_seat] = human_action
                    if interaction_model != "single_shot" or _step == 0:
                        active_seats = []
                        for i, bp in enumerate(procs):
                            if bp is None or not bp.alive:
                                continue
                            obs_text = ref.observe(i)
                            if obs_text is None:
                                continue
                            if bp.send(obs_text):
                                active_seats.append(i)

                        for i in active_seats:
                            bp = procs[i]
                            assert bp is not None
                            if response_mode == "until_marker":
                                resp_txt, timed_out = bp.read_until(end_marker=end_marker)
                            else:
                                resp_txt, timed_out = bp.read_line()
                            if timed_out:
                                diagnostics[i]["timeouts"] = bp.timeouts
                                if bp.timeouts >= max_timeouts_before_retire:
                                    bp.close()
                                    diagnostics[i]["crashed"] = True
                                    diagnostics[i]["error"] = f"Retired after {bp.timeouts} timeouts"
                                actions[i] = ""
                            elif resp_txt is None:
                                diagnostics[i]["crashed"] = True
                                diagnostics[i]["error"] = bp.error_reason
                                diagnostics[i]["stderr"] = bp.stderr_tail
                                actions[i] = None
                            else:
                                actions[i] = resp_txt

                    over, frame = ref.step(actions)
                    _append_frame(frame)
                    if human_seat is not None:
                        human_action = yield {
                            "frame": player_frame(frame),
                            "done": over or _step + 1 >= max_steps,
                        }
                    if over:
                        break

                for i, bp in enumerate(procs):
                    if bp is not None:
                        diagnostics[i]["timeouts"] = bp.timeouts
                        if bp.crashed:
                            diagnostics[i]["crashed"] = True
                            diagnostics[i]["error"] = bp.error_reason
                            diagnostics[i]["stderr"] = bp.stderr_tail
            finally:
                for bp in procs:
                    if bp is not None:
                        bp.close()

        res = ref.result()
    finally:
        # Merge any ENGINE_API-managed bot diagnostics (e.g. run_native_with_bots / start_seat_bot) before cleanup
        for seat_idx, bdiag in engine_api.collect_bot_diagnostics().items():
            if 0 <= seat_idx < len(diagnostics):
                diagnostics[seat_idx]["timeouts"] = max(diagnostics[seat_idx]["timeouts"], int(bdiag.get("timeouts", 0)))
                if bdiag.get("crashed"):
                    diagnostics[seat_idx]["crashed"] = True
                    if not diagnostics[seat_idx]["error"]:
                        diagnostics[seat_idx]["error"] = str(bdiag.get("error", ""))
                if bdiag.get("stderr") and not diagnostics[seat_idx]["stderr"]:
                    diagnostics[seat_idx]["stderr"] = list(bdiag["stderr"])
        engine_api.cleanup()

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    res["elapsed_ms"] = elapsed_ms
    res["diagnostics"] = diagnostics

    # Allow referee to report seat-level crashes (e.g., C++ bundle compile/runtime failure)
    for i, rd in enumerate(res.get("seat_errors") or []):
        if i < len(diagnostics) and rd:
            diagnostics[i]["crashed"] = True
            diagnostics[i]["error"] = str(rd)

    replay_doc = None
    if record_replay:
        result_summary = {
            "winner_seats": res.get("winner_seats", []),
            "winner_team": res.get("winner_team"),
            "ranks": res.get("ranks", []),
            "scores": res.get("scores", []),
            "summary": res.get("summary", ""),
            "duration_steps": res.get("duration_steps", len(frames)),
            "elapsed_ms": elapsed_ms,
        }
        if isinstance(res.get("replay_doc"), dict):
            replay_doc = {
                "arena_slug": manifest.get("slug", "unknown"),
                "mode": mode_key,
                "map_name": map_name,
                "seed": seed,
                **res["replay_doc"],
                "result": res["replay_doc"].get("result") or result_summary,
            }
        else:
            replay_doc = {
                "protocol": "voxel-scene-v1",
                "arena_slug": manifest.get("slug", "unknown"),
                "mode": mode_key,
                "map_name": map_name,
                "seed": seed,
                "theme": theme,
                "tick_rate": tick_rate,
                "world": world,
                "actors_meta": actors_meta,
                "prop_defs": prop_defs,
                "frames": frames,
                "events": res.get("events", []),
                "result": result_summary,
            }

    return {
        "result": res,
        "replay": replay_doc,
        "diagnostics": diagnostics,
        "elapsed_ms": elapsed_ms,
    }
