"""Universal, Manifest-Driven Tournament Planner & Async Parallel Executor.

Works for ANY current or future AI-authored arena without game-specific hardcoding:
- Inspects `arena_version.manifest` dynamically to discover modes, scenarios/maps/levels,
  player counts, stochasticity, default seeds, seat-swap & pod-rotation capabilities.
- Supports live Dry-Schedule Planning (`plan_benchmark_tournament`) so the Admin UI shows
  exact match counts, per-model fairness balance, and estimated runtime BEFORE starting.
- Executes tournaments asynchronously via a multi-core ThreadPoolExecutor (since every bot
  runs in an isolated OS child process, threads achieve genuine multi-core parallelism!),
  serializes SQLite persistence cleanly, supports safe Cancel (leaving previous leaderboard
  100% intact!), and atomically promotes the new TournamentRun upon completion.
"""
import itertools
import math
import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple

from django.db import close_old_connections, transaction
from django.utils import timezone

from apps.arenas.models import Arena, ArenaVersion
from apps.matches.models import BenchmarkEntry, LeaderboardSnapshot, Match, MatchParticipant, TournamentRun
from apps.matches.services import SEAT_COLORS, recompute_leaderboard
from engine.runner import run_arena_match, save_replay_gz

_DB_WRITE_LOCK = threading.Lock()
_CANCEL_FLAGS: Dict[int, threading.Event] = {}
_CANCEL_LOCK = threading.Lock()


def normalize_mode_scenarios(mode_cfg: Dict[str, Any]) -> List[Dict[str, str]]:
    """Normalize an arena mode's `scenarios` or legacy `maps` list into uniform descriptors."""
    raw = mode_cfg.get("scenarios")
    if isinstance(raw, list) and raw:
        out = []
        for item in raw:
            if isinstance(item, dict) and item.get("key"):
                out.append(
                    {
                        "key": str(item["key"]),
                        "label": str(item.get("label") or item["key"]),
                        "group": str(item.get("group") or "default"),
                    }
                )
            elif isinstance(item, str):
                out.append({"key": item, "label": item, "group": "default"})
        if out:
            return out

    maps = mode_cfg.get("maps")
    if isinstance(maps, list) and maps:
        return [{"key": str(m), "label": str(m), "group": "default"} for m in maps]

    return [{"key": "default", "label": "默认场景", "group": "default"}]


def build_arena_tournament_schema(arena: Arena) -> Dict[str, Any]:
    """Derive a completely game-agnostic UI configuration schema from ANY ArenaVersion manifest."""
    ver = arena.active_version
    if not ver:
        return {"arena_slug": arena.slug, "modes": [], "stochasticity": "low"}

    manifest = ver.manifest or {}
    policy = manifest.get("benchmark_policy") or {}
    mode_policies = policy.get("modes") or {}
    stochasticity = policy.get("stochasticity", "medium")
    active_count = BenchmarkEntry.objects.filter(arena=arena, status=BenchmarkEntry.STATUS_ACTIVE).count()

    mode_schemas = []
    for idx, m in enumerate(manifest.get("modes", [])):
        mkey = m["key"]
        pc = int(m.get("player_count", 1))
        scenarios = normalize_mode_scenarios(m)
        mp = mode_policies.get(mkey) or {}
        in_policy = mkey in mode_policies

        team_sizes = m.get("team_sizes") or [1] * pc
        is_two_team = len(team_sizes) == 2 and team_sizes[0] == team_sizes[1] and sum(team_sizes) == pc
        default_pairing = mp.get(
            "pairing",
            "solo_suite" if pc == 1 else ("round_robin_swap_seats" if (pc == 2 or is_two_team) else "balanced_pods_seat_rotated"),
        )
        default_maps = mp.get("scenarios") or mp.get("maps") or [s["key"] for s in scenarios]
        valid_keys = {s["key"] for s in scenarios}
        default_maps = [k for k in default_maps if k in valid_keys] or [scenarios[0]["key"]]

        default_seeds = mp.get("seeds")
        if not isinstance(default_seeds, list) or not default_seeds:
            default_seeds = [0] if stochasticity == "none" else [101]

        enabled_default = mp.get("enabled_by_default", in_policy or idx == 0)
        min_roster = 2 if (pc == 2 or is_two_team) else pc
        max_rot = min(24, math.factorial(max(1, pc - 1))) if default_pairing == "balanced_pods_seat_permuted" else pc
        default_rot = min(max_rot, int(mp.get("rotations", min(max_rot, 6 if default_pairing == "balanced_pods_seat_permuted" else 4))))

        mode_schemas.append(
            {
                "key": mkey,
                "label": m.get("label", mkey),
                "player_count": pc,
                "team_sizes": team_sizes,
                "pairing": default_pairing,
                "scenario_label": m.get("scenario_label", "地图 / 场景"),
                "scenarios": scenarios,
                "has_multiple_scenarios": len(scenarios) > 1,
                "supports_swap_seats": (pc == 2 or is_two_team) and default_pairing == "round_robin_swap_seats",
                "supports_rotations": pc >= 3 and default_pairing in ("balanced_pods_seat_rotated", "balanced_pods_seat_permuted"),
                "min_roster_required": min_roster,
                "roster_ready": active_count >= min_roster,
                "defaults": {
                    "enabled": bool(enabled_default and active_count >= min_roster),
                    "scenarios": default_maps,
                    "seeds": [int(s) for s in default_seeds],
                    "swap_seats": bool(mp.get("swap_seats", True)),
                    "rotations": default_rot,
                    "max_pods": int(mp.get("max_pods", 15)),
                },
            }
        )

    # Estimate avg match time in ms from recent completed matches in this arena (fallback 180ms)
    recent = list(
        Match.objects.filter(arena=arena, status=Match.STATUS_COMPLETED)
        .order_by("-id")
        .values_list("result_data", flat=True)[:20]
    )
    elapsed_vals = [int((rd or {}).get("elapsed_ms", 0)) for rd in recent if (rd or {}).get("elapsed_ms")]
    avg_match_ms = int(sum(elapsed_vals) / len(elapsed_vals)) if elapsed_vals else 180

    return {
        "arena_slug": arena.slug,
        "arena_name": arena.name,
        "version_number": ver.version_number,
        "stochasticity": stochasticity,
        "description": policy.get("description", ""),
        "active_roster_count": active_count,
        "recommended_workers": min(4, max(1, os.cpu_count() or 2)),
        "avg_match_ms": avg_match_ms,
        "modes": mode_schemas,
    }


def _build_balanced_pods(entries: List[BenchmarkEntry], pod_size: int, max_pods: int = 15) -> List[List[BenchmarkEntry]]:
    n = len(entries)
    if n < pod_size:
        return []
    if n == pod_size:
        return [list(entries)]

    all_combos = list(itertools.combinations(entries, pod_size))
    cap = max(1, min(int(max_pods or 15), 40))
    if len(all_combos) <= cap:
        return [list(c) for c in all_combos]

    target_pods = min(cap, max(n, (n * 2 + pod_size - 1) // pod_size))
    appear = {e.pk: 0 for e in entries}
    pair_cnt: Dict[Tuple[int, int], int] = {}
    chosen: List[List[BenchmarkEntry]] = []
    used_sets = set()

    for _ in range(target_pods):
        best_combo = None
        best_score = None
        for combo in all_combos:
            key = tuple(e.pk for e in combo)
            if key in used_sets:
                continue
            app_score = sum(appear[e.pk] * 100 for e in combo)
            max_app = max(appear[e.pk] for e in combo) * 50
            pair_score = sum(
                pair_cnt.get((min(a.pk, b.pk), max(a.pk, b.pk)), 0) * 10
                for a, b in itertools.combinations(combo, 2)
            )
            sc = (max_app, app_score, pair_score, key)
            if best_score is None or sc < best_score:
                best_score = sc
                best_combo = combo
        if best_combo is None:
            break
        used_sets.add(tuple(e.pk for e in best_combo))
        chosen.append(list(best_combo))
        for e in best_combo:
            appear[e.pk] += 1
        for a, b in itertools.combinations(best_combo, 2):
            pk_pair = (min(a.pk, b.pk), max(a.pk, b.pk))
            pair_cnt[pk_pair] = pair_cnt.get(pk_pair, 0) + 1

    return chosen


def plan_benchmark_tournament(
    arena: Arena,
    options: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build exact deterministic match schedule from dynamic user options + arena manifest.

    `options` format (all fields optional; falls back to manifest defaults):
    {
      "modes": ["duel", "ffa4"],                        # optional shorthand list of enabled mode keys
      "mode_configs": {                                 # optional granular per-mode overrides
        "duel": {"enabled": True, "scenarios": [...], "seeds": [101, 202], "swap_seats": True},
        "ffa4": {"enabled": True, "scenarios": [...], "seeds": [101], "rotations": 4, "max_pods": 15}
      },
      "workers": 4
    }
    """
    ver = arena.active_version
    if not ver:
        raise ValueError("Arena has no active published version.")

    options = options or {}
    schema = build_arena_tournament_schema(arena)
    active_entries = list(
        BenchmarkEntry.objects.filter(arena=arena, status=BenchmarkEntry.STATUS_ACTIVE)
        .select_related("voxel_asset")
        .order_by("pk")
    )
    if not active_entries:
        raise ValueError("当前没有已交卷的参评模型，请先发券让 AI 提交代码或手动提交。")

    shorthand_modes = options.get("modes")
    mode_configs_in = options.get("mode_configs") or {}

    schedule: List[Dict[str, Any]] = []
    per_mode_counts: Dict[str, int] = {}
    per_entry_counts: Dict[int, int] = {e.pk: 0 for e in active_entries}
    skipped_modes: Dict[str, str] = {}
    resolved_config: Dict[str, Any] = {"mode_configs": {}, "roster_ids": [e.pk for e in active_entries]}

    for ms in schema["modes"]:
        mkey = ms["key"]
        pc = int(ms["player_count"])
        defs = ms["defaults"]
        mc_in = mode_configs_in.get(mkey) or {}

        if shorthand_modes is not None:
            enabled = mkey in shorthand_modes
        elif "enabled" in mc_in:
            enabled = bool(mc_in["enabled"])
        else:
            enabled = bool(defs["enabled"])

        if not enabled:
            continue

        valid_scens = {s["key"] for s in ms["scenarios"]}
        req_scens = mc_in.get("scenarios") or mc_in.get("maps") or defs["scenarios"]
        scenarios = [str(s) for s in req_scens if str(s) in valid_scens]
        if not scenarios:
            skipped_modes[mkey] = "未勾选任何地图 / 场景"
            continue

        # Parse seeds (accepts list of ints or seed_count integer!)
        if "seeds" in mc_in and isinstance(mc_in["seeds"], list) and mc_in["seeds"]:
            seeds = [int(s) for s in mc_in["seeds"][:20]]
        elif "seed_count" in mc_in:
            cnt = max(1, min(10, int(mc_in["seed_count"])))
            seeds = [101 * (i + 1) for i in range(cnt)] if schema["stochasticity"] != "none" else [0]
        else:
            seeds = list(defs["seeds"])

        swap_seats = bool(mc_in.get("swap_seats", defs["swap_seats"]))
        pairing = ms["pairing"]
        team_sizes = ms.get("team_sizes") or [1] * pc
        is_two_team = len(team_sizes) == 2 and team_sizes[0] == team_sizes[1] and sum(team_sizes) == pc
        max_rot = min(24, math.factorial(max(1, pc - 1))) if pairing == "balanced_pods_seat_permuted" else pc
        rotations = max(1, min(max_rot, int(mc_in.get("rotations", defs["rotations"]))))
        max_pods = max(1, min(40, int(mc_in.get("max_pods", defs["max_pods"]))))

        resolved_config["mode_configs"][mkey] = {
            "enabled": True,
            "scenarios": scenarios,
            "seeds": seeds,
            "swap_seats": swap_seats,
            "rotations": rotations,
            "max_pods": max_pods,
        }

        mode_matches = 0
        if pairing == "solo_suite" or pc == 1:
            for entry in active_entries:
                for sc in scenarios:
                    for sd in seeds:
                        schedule.append({"mode_key": mkey, "map_name": sc, "seed": sd, "seats": [entry]})
                        mode_matches += 1
                        per_entry_counts[entry.pk] += 1
        elif pairing == "round_robin_swap_seats" and (pc == 2 or is_two_team):
            if len(active_entries) < 2:
                skipped_modes[mkey] = f"需要至少 2 个已交卷模型（当前 {len(active_entries)} 个）"
                continue
            t_sz = int(team_sizes[0]) if is_two_team else 1
            for a, b in itertools.combinations(active_entries, 2):
                for sc in scenarios:
                    for sd in seeds:
                        schedule.append({"mode_key": mkey, "map_name": sc, "seed": sd, "seats": [a] * t_sz + [b] * t_sz})
                        mode_matches += 1
                        per_entry_counts[a.pk] += 1
                        per_entry_counts[b.pk] += 1
                        if swap_seats:
                            schedule.append({"mode_key": mkey, "map_name": sc, "seed": sd, "seats": [b] * t_sz + [a] * t_sz})
                            mode_matches += 1
                            per_entry_counts[a.pk] += 1
                            per_entry_counts[b.pk] += 1
        elif pairing == "balanced_pods_seat_permuted" and pc >= 3:
            if len(active_entries) < pc:
                skipped_modes[mkey] = f"需要至少 {pc} 个已交卷模型（当前 {len(active_entries)} 个）"
                continue
            pods = _build_balanced_pods(active_entries, pc, max_pods=max_pods)
            for pod in pods:
                # Fix seat 0 and enumerate distinct neighbor/opposite permutations of seats 1..pc-1 (e.g. 3! = 6 on 4P maps)
                seat_orders = [[pod[0], *perm] for perm in itertools.islice(itertools.permutations(pod[1:]), rotations)]
                for sc in scenarios:
                    for sd in seeds:
                        for order in seat_orders:
                            schedule.append({"mode_key": mkey, "map_name": sc, "seed": sd, "seats": order})
                            mode_matches += 1
                            for be in order:
                                per_entry_counts[be.pk] += 1
        elif pairing == "balanced_pods_seat_rotated" and pc >= 3:
            if len(active_entries) < pc:
                skipped_modes[mkey] = f"需要至少 {pc} 个已交卷模型（当前 {len(active_entries)} 个）"
                continue
            pods = _build_balanced_pods(active_entries, pc, max_pods=max_pods)
            for pod in pods:
                for sc in scenarios:
                    for sd in seeds:
                        for rot in range(rotations):
                            rotated = pod[rot:] + pod[:rot]
                            schedule.append({"mode_key": mkey, "map_name": sc, "seed": sd, "seats": rotated})
                            mode_matches += 1
                            for be in rotated:
                                per_entry_counts[be.pk] += 1

        if mode_matches > 0:
            per_mode_counts[mkey] = mode_matches

    workers = max(1, min(6, int(options.get("workers", schema["recommended_workers"]))))
    resolved_config["workers"] = workers
    est_sec = round(len(schedule) * schema["avg_match_ms"] / 1000.0 / max(1, min(workers, max(1, len(schedule)))), 1)

    return {
        "arena_slug": arena.slug,
        "roster_size": len(active_entries),
        "total_matches": len(schedule),
        "per_mode_counts": per_mode_counts,
        "matches_per_entry": {e.label: per_entry_counts[e.pk] for e in active_entries},
        "skipped_modes": skipped_modes,
        "workers": workers,
        "estimated_seconds": est_sec,
        "resolved_config": resolved_config,
        "_schedule": schedule,
        "_entries": active_entries,
    }


def serialize_tournament_run(run: TournamentRun) -> Dict[str, Any]:
    pct = round((run.completed_matches + run.failed_matches) / run.total_matches * 100, 1) if run.total_matches > 0 else 0.0
    return {
        "id": run.pk,
        "arena_slug": run.arena.slug,
        "arena_name": run.arena.name,
        "status": run.status,
        "roster_size": run.roster_size,
        "total_matches": run.total_matches,
        "completed_matches": run.completed_matches,
        "failed_matches": run.failed_matches,
        "superseded_matches": run.superseded_matches,
        "progress_pct": min(100.0, pct),
        "per_mode_progress": run.per_mode_progress,
        "skipped_modes": run.skipped_modes,
        "current_label": run.current_label,
        "config": run.config,
        "error_message": run.error_message,
        "created_at": run.created_at.isoformat(),
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
    }


def _run_one_scheduled_item(
    *,
    manifest: Dict[str, Any],
    builtin_referee_path: str,
    referee_code: str,
    package_files: Dict[str, str],
    compiled_engine_path: str,
    item: Dict[str, Any],
) -> Dict[str, Any]:
    """Pure sandbox execution worker (zero DB access — safe for multi-threaded parallelism!)."""
    seats: List[BenchmarkEntry] = item["seats"]
    participants_payload = [
        {
            "seat": idx,
            "name": be.label,
            "code": be.code,
            "language": be.language,
            "voxel_slug": be.voxel_asset.slug,
            "color": be.accent_color or SEAT_COLORS[idx % len(SEAT_COLORS)],
        }
        for idx, be in enumerate(seats)
    ]
    out = run_arena_match(
        manifest=manifest,
        mode_key=item["mode_key"],
        map_name=item["map_name"],
        seed=item["seed"],
        participants=participants_payload,
        builtin_referee_path=builtin_referee_path,
        referee_code=referee_code,
        package_files=package_files,
        compiled_engine_path=compiled_engine_path,
        record_replay=True,
    )
    return {
        "item": item,
        "participants_payload": participants_payload,
        "out": out,
    }


def _execute_tournament_run_body(run_id: int, schedule: List[Dict[str, Any]], active_entries: List[BenchmarkEntry], workers: int):
    close_old_connections()
    cancel_evt = _CANCEL_FLAGS.get(run_id)
    try:
        run = TournamentRun.objects.select_related("arena", "arena_version", "created_by").get(pk=run_id)
        arena = run.arena
        ver = run.arena_version
        manifest = ver.manifest or {}

        with _DB_WRITE_LOCK:
            run.status = TournamentRun.STATUS_RUNNING
            run.started_at = timezone.now()
            run.save(update_fields=["status", "started_at"])

        per_mode_prog = {
            mkey: {"total": sum(1 for it in schedule if it["mode_key"] == mkey), "completed": 0, "failed": 0}
            for mkey in sorted({it["mode_key"] for it in schedule})
        }
        per_entry_completed = {e.pk: 0 for e in active_entries}
        completed = 0
        failed = 0
        cancelled = False

        # Submit matches in rolling batches so cancellation takes effect promptly!
        idx = 0
        total = len(schedule)
        batch_size = max(1, workers * 2)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            while idx < total:
                if cancel_evt and cancel_evt.is_set():
                    cancelled = True
                    break
                batch = schedule[idx : idx + batch_size]
                idx += len(batch)
                futures = [
                    pool.submit(
                        _run_one_scheduled_item,
                        manifest=manifest,
                        builtin_referee_path=ver.builtin_referee_path,
                        referee_code=ver.referee_code,
                        package_files=ver.package_files or {},
                        compiled_engine_path=ver.compiled_engine_dir or "",
                        item=it,
                    )
                    for it in batch
                ]

                for fut in as_completed(futures):
                    try:
                        payload = fut.result()
                        item = payload["item"]
                        out = payload["out"]
                        pp = payload["participants_payload"]
                        res = out["result"]
                        seats: List[BenchmarkEntry] = item["seats"]

                        # Persist match under SQLite write lock (excluded until tournament commits cleanly!)
                        with _DB_WRITE_LOCK:
                            with transaction.atomic():
                                match = Match.objects.create(
                                    arena=arena,
                                    arena_version=ver,
                                    tournament_run=run,
                                    track=Match.TRACK_BENCHMARK,
                                    mode_key=item["mode_key"],
                                    map_name=item["map_name"],
                                    seed=item["seed"],
                                    status=Match.STATUS_COMPLETED,
                                    is_excluded=True,  # Activated atomically when TournamentRun completes!
                                    excluded_reason=f"Pending TournamentRun #{run.pk} completion",
                                    summary=res.get("summary", "")[:255],
                                    result_data={
                                        "winner_seats": list(res.get("winner_seats") or []),
                                        "winner_team": res.get("winner_team"),
                                        "ranks": res.get("ranks") or [],
                                        "scores": res.get("scores") or [],
                                        "duration_steps": res.get("duration_steps", 0),
                                        "elapsed_ms": out["elapsed_ms"],
                                        "diagnostics": out["diagnostics"],
                                    },
                                    created_by=run.created_by,
                                    completed_at=timezone.now(),
                                )
                                if out["replay"] is not None:
                                    match.replay_path = save_replay_gz(out["replay"], prefix=f"m{match.pk}_{arena.slug}")
                                    match.save(update_fields=["replay_path"])

                                winner_seats = set(res.get("winner_seats") or [])
                                ranks = res.get("ranks") or [1] * len(seats)
                                scores = res.get("scores") or [0.0] * len(seats)
                                stats_list = res.get("stats") or [{} for _ in seats]
                                mode_cfg = ver.get_mode(item["mode_key"]) or {}
                                team_sizes = mode_cfg.get("team_sizes") or [1] * len(seats)
                                seat_teams = []
                                for ti, sz in enumerate(team_sizes):
                                    seat_teams.extend([ti] * sz)

                                for s_idx, be in enumerate(seats):
                                    MatchParticipant.objects.create(
                                        match=match,
                                        seat=s_idx,
                                        team=seat_teams[s_idx] if s_idx < len(seat_teams) else s_idx,
                                        benchmark_entry=be,
                                        display_name=be.label[:80],
                                        voxel_slug=be.voxel_asset.slug,
                                        color=pp[s_idx]["color"],
                                        rank=int(ranks[s_idx]) if s_idx < len(ranks) else 1,
                                        score=float(scores[s_idx]) if s_idx < len(scores) else 0.0,
                                        is_winner=(s_idx in winner_seats),
                                        stats=stats_list[s_idx] if s_idx < len(stats_list) else {},
                                    )
                                    per_entry_completed[be.pk] = per_entry_completed.get(be.pk, 0) + 1

                            completed += 1
                            per_mode_prog[item["mode_key"]]["completed"] += 1
                            run.completed_matches = completed
                            run.failed_matches = failed
                            run.per_mode_progress = per_mode_prog
                            run.current_label = f"{item['mode_key']} · {item['map_name']} · seed {item['seed']}"
                            run.save(update_fields=["completed_matches", "failed_matches", "per_mode_progress", "current_label"])
                    except Exception:
                        failed += 1
                        with _DB_WRITE_LOCK:
                            run.failed_matches = failed
                            run.save(update_fields=["failed_matches"])

        with _DB_WRITE_LOCK:
            if cancelled:
                with transaction.atomic():
                    Match.objects.filter(tournament_run=run).update(
                        is_excluded=True,
                        excluded_reason=f"TournamentRun #{run.pk} cancelled before completion",
                    )
                    run.status = TournamentRun.STATUS_CANCELLED
                    run.completed_at = timezone.now()
                    run.current_label = "已取消（原榜单未受影响）"
                    run.save(update_fields=["status", "completed_at", "current_label"])
            else:
                # Atomically supersede older benchmark matches and promote this TournamentRun's matches!
                with transaction.atomic():
                    superseded_qs = Match.objects.filter(
                        arena=arena,
                        track=Match.TRACK_BENCHMARK,
                        is_excluded=False,
                    ).exclude(tournament_run=run)
                    superseded_cnt = superseded_qs.update(
                        is_excluded=True,
                        excluded_reason=f"Superseded by TournamentRun #{run.pk}",
                    )
                    Match.objects.filter(tournament_run=run).update(is_excluded=False, excluded_reason="")

                    for e in active_entries:
                        e.suite_progress = {
                            "status": "completed",
                            "total": per_entry_completed.get(e.pk, 0),
                            "completed": per_entry_completed.get(e.pk, 0),
                            "failed": 0,
                            "tournament_run_id": run.pk,
                            "tournament_total": total,
                        }
                        e.save(update_fields=["suite_progress"])

                    run.status = TournamentRun.STATUS_COMPLETED
                    run.superseded_matches = superseded_cnt
                    run.completed_at = timezone.now()
                    run.current_label = "已完成"
                    run.save(update_fields=["status", "superseded_matches", "completed_at", "current_label"])

                recompute_leaderboard(arena, LeaderboardSnapshot.TRACK_ADMIN)
    except Exception as exc:
        with _DB_WRITE_LOCK:
            TournamentRun.objects.filter(pk=run_id).update(
                status=TournamentRun.STATUS_FAILED,
                error_message=str(exc),
                completed_at=timezone.now(),
            )
    finally:
        with _CANCEL_LOCK:
            _CANCEL_FLAGS.pop(run_id, None)
        close_old_connections()


def start_benchmark_tournament(
    arena: Arena,
    options: Optional[Dict[str, Any]] = None,
    *,
    triggered_by=None,
    sync: bool = False,
) -> TournamentRun:
    """Create a TournamentRun and start it (asynchronously in background thread, or synchronously when `sync=True`)."""
    if TournamentRun.objects.filter(arena=arena, status__in=[TournamentRun.STATUS_PENDING, TournamentRun.STATUS_RUNNING]).exists():
        raise ValueError("该竞技场已有一场统一开赛正在后台运行中，请等待完成或先取消当前任务。")

    plan = plan_benchmark_tournament(arena, options)
    schedule = plan["_schedule"]
    active_entries = plan["_entries"]
    if not schedule:
        detail = "; ".join(f"{k}: {v}" for k, v in plan["skipped_modes"].items())
        raise ValueError(f"当前配置下没有可运行的对局（{detail or '请至少勾选一个有效模式且满足人数要求'}）。")

    per_mode_init = {
        mkey: {"total": cnt, "completed": 0, "failed": 0}
        for mkey, cnt in plan["per_mode_counts"].items()
    }
    run = TournamentRun.objects.create(
        arena=arena,
        arena_version=arena.active_version,
        status=TournamentRun.STATUS_PENDING,
        config=plan["resolved_config"],
        roster_size=plan["roster_size"],
        total_matches=plan["total_matches"],
        per_mode_progress=per_mode_init,
        skipped_modes=plan["skipped_modes"],
        current_label="准备启动并行沙箱…",
        created_by=triggered_by,
    )

    cancel_evt = threading.Event()
    with _CANCEL_LOCK:
        _CANCEL_FLAGS[run.pk] = cancel_evt

    if sync:
        _execute_tournament_run_body(run.pk, schedule, active_entries, workers=plan["workers"])
        run.refresh_from_db()
    else:
        t = threading.Thread(
            target=_execute_tournament_run_body,
            args=(run.pk, schedule, active_entries, plan["workers"]),
            name=f"tournament_run_{run.pk}",
            daemon=True,
        )
        t.start()

    return run


def cancel_tournament_run(run_id: int) -> TournamentRun:
    run = TournamentRun.objects.select_related("arena").get(pk=run_id)
    if run.status not in (TournamentRun.STATUS_PENDING, TournamentRun.STATUS_RUNNING):
        return run
    with _CANCEL_LOCK:
        evt = _CANCEL_FLAGS.get(run_id)
        if evt:
            evt.set()
    # If process restarted and thread doesn't exist anymore, mark cancelled immediately
    if evt is None:
        run.status = TournamentRun.STATUS_CANCELLED
        run.completed_at = timezone.now()
        run.current_label = "已取消"
        run.save(update_fields=["status", "completed_at", "current_label"])
    return run
