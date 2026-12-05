"""Universal, Manifest-Driven Player Anchor Evaluation Planner & Async Parallel Executor.

Instead of noisy random player-vs-player matchmaking:
- For PvP arenas (player_count >= 2): evaluates a player's latest submission against the
  Official Admin Benchmark roster (stratified up to `max_anchors`) so every player is measured
  against the exact same calibrated ruler and appears directly alongside Admin reference lines.
- For Solo / Engineering arenas (player_count == 1): runs the player's latest submission
  across the arena's standardized scenario suite so players and Admin models compare apples-to-apples.
- Executes asynchronously in parallel via ThreadPoolExecutor with live progress polling, safe
  cancellation (preserving prior score), and atomic overwrite of previous scores upon completion.
"""
import itertools
import math
import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional

from django.db import connections, transaction
from django.utils import timezone

from apps.arenas.models import Arena, Submission
from apps.characters.models import AICharacter
from apps.matches.models import BenchmarkEntry, LeaderboardSnapshot, Match, MatchParticipant, PlayerEvalRun
from apps.matches.services import SEAT_COLORS, recompute_leaderboard
from apps.matches.tournament import _DB_WRITE_LOCK, normalize_mode_scenarios
from engine.runner import run_arena_match, save_replay_gz

_EVAL_CANCEL_FLAGS: Dict[int, threading.Event] = {}
_EVAL_CANCEL_LOCK = threading.Lock()


def _select_stratified_anchors(arena: Arena, max_anchors: int = 6) -> List[BenchmarkEntry]:
    """Select up to `max_anchors` active Admin Benchmark entries, ordered & stratified
    evenly across the Admin Overall Leaderboard so the skill ladder is well covered.
    """
    active = list(
        BenchmarkEntry.objects.filter(arena=arena, status=BenchmarkEntry.STATUS_ACTIVE)
        .select_related("voxel_asset")
        .order_by("pk")
    )
    if not active:
        return []

    by_id = {e.pk: e for e in active}
    overall_snap = LeaderboardSnapshot.objects.filter(
        arena=arena, track=LeaderboardSnapshot.TRACK_ADMIN, mode_key="overall"
    ).first()

    ordered: List[BenchmarkEntry] = []
    seen = set()
    if overall_snap and overall_snap.entries:
        for row in overall_snap.entries:
            eid = row.get("entity_id")
            if eid in by_id and eid not in seen:
                ordered.append(by_id[eid])
                seen.add(eid)
    for e in active:
        if e.pk not in seen:
            ordered.append(e)

    cap = max(1, min(int(max_anchors or 6), 12))
    if len(ordered) <= cap:
        return ordered

    # Stratify evenly from top to bottom (always including #1 and bottom anchor)
    if cap == 1:
        return [ordered[0]]
    chosen: List[BenchmarkEntry] = []
    used_idx = set()
    for i in range(cap):
        pos = round(i * (len(ordered) - 1) / (cap - 1))
        while pos in used_idx and pos + 1 < len(ordered):
            pos += 1
        used_idx.add(pos)
        chosen.append(ordered[pos])
    return chosen


def _build_anchor_pods(anchors: List[BenchmarkEntry], need: int, max_pods: int = 4) -> List[List[BenchmarkEntry]]:
    """Choose balanced subsets of `need` anchors (e.g. 3 anchors for a 4P FFA pod with 1 player)."""
    if len(anchors) < need:
        return []
    combos = list(itertools.combinations(anchors, need))
    cap = max(1, min(int(max_pods or 4), 12))
    if len(combos) <= cap:
        return [list(c) for c in combos]

    appear = {a.pk: 0 for a in anchors}
    chosen: List[List[BenchmarkEntry]] = []
    used = set()
    for _ in range(cap):
        best = None
        best_sc = None
        for c in combos:
            key = tuple(a.pk for a in c)
            if key in used:
                continue
            sc = (max(appear[a.pk] for a in c), sum(appear[a.pk] for a in c), key)
            if best_sc is None or sc < best_sc:
                best_sc = sc
                best = c
        if best is None:
            break
        used.add(tuple(a.pk for a in best))
        chosen.append(list(best))
        for a in best:
            appear[a.pk] += 1
    return chosen


def plan_player_evaluation(
    arena: Arena,
    character: AICharacter,
    options: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build deterministic match schedule evaluating `character`'s latest submission
    against the Official Admin Benchmark anchors (PvP) or official scenario suite (Solo).
    """
    ver = arena.active_version
    if not ver:
        raise ValueError("该竞技场尚未发布有效版本。")

    sub = Submission.objects.filter(
        arena=arena,
        character=character,
        is_active=True,
        validation_status=Submission.STATUS_PASSED,
    ).first()
    if not sub:
        raise ValueError(f"角色「{character.name}」尚未在「{arena.name}」提交通过校验的策略代码。")

    options = options or {}
    manifest = ver.manifest or {}
    b_policy = manifest.get("benchmark_policy") or {}
    p_policy = manifest.get("player_policy") or {}
    stochasticity = p_policy.get("stochasticity", b_policy.get("stochasticity", "medium"))
    max_anchors = int(p_policy.get("max_anchors", 6))

    anchors = _select_stratified_anchors(arena, max_anchors=max_anchors)
    req_modes = options.get("modes")  # optional list of mode keys to evaluate

    b_modes = b_policy.get("modes") or {}
    p_modes = p_policy.get("modes") or {}

    schedule: List[Dict[str, Any]] = []
    per_mode_counts: Dict[str, int] = {}
    skipped_modes: Dict[str, str] = {}
    evaluated_modes: List[str] = []

    for idx, m in enumerate(manifest.get("modes", [])):
        mkey = m["key"]
        pc = int(m.get("player_count", 1))
        team_sizes = m.get("team_sizes") or [1] * pc
        scenarios = normalize_mode_scenarios(m)
        valid_keys = {s["key"] for s in scenarios}

        pm = p_modes.get(mkey) or {}
        bm = b_modes.get(mkey) or {}

        if req_modes is not None:
            enabled = mkey in req_modes
        elif "enabled_by_default" in pm:
            enabled = bool(pm["enabled_by_default"])
        elif mkey in p_modes:
            enabled = True
        elif "enabled_by_default" in bm:
            enabled = bool(bm["enabled_by_default"])
        elif mkey in b_modes:
            enabled = True
        else:
            enabled = idx == 0

        if not enabled:
            continue

        # Choose standardized scenarios: player_policy > public scenarios > benchmark_policy[:2] > first scenario
        if pm.get("scenarios") or pm.get("maps"):
            sc_list = [str(k) for k in (pm.get("scenarios") or pm.get("maps")) if str(k) in valid_keys]
        elif pc == 1:
            # Solo/engineering arenas run ALL policy/mode scenarios so scores match Admin benchmarks 1:1
            bm_sc = bm.get("scenarios") or bm.get("maps")
            sc_list = [str(k) for k in bm_sc if str(k) in valid_keys] if bm_sc else [s["key"] for s in scenarios]
        else:
            pub = [s["key"] for s in scenarios if s.get("group") == "public"]
            if pub:
                sc_list = pub[:3]
            else:
                bm_sc = bm.get("scenarios") or bm.get("maps") or [s["key"] for s in scenarios]
                sc_list = [str(k) for k in bm_sc if str(k) in valid_keys][:2]
        if not sc_list:
            sc_list = [scenarios[0]["key"]]

        seeds_raw = pm.get("seeds")
        if isinstance(seeds_raw, list) and seeds_raw:
            seeds = [int(s) for s in seeds_raw[:10]]
        elif pc == 1 and isinstance(bm.get("seeds"), list) and bm.get("seeds"):
            seeds = [int(s) for s in bm["seeds"][:10]]
        else:
            seeds = [0] if stochasticity == "none" else [101]

        swap_seats = bool(pm.get("swap_seats", bm.get("swap_seats", True)))
        pairing = pm.get("pairing", bm.get("pairing", "balanced_pods_seat_rotated"))
        max_rot = min(24, math.factorial(max(1, pc - 1))) if pairing == "balanced_pods_seat_permuted" else pc
        rotations = max(1, min(max_rot, int(pm.get("rotations", min(max_rot, 3 if pairing == "balanced_pods_seat_permuted" else 2)))))
        max_pods = max(1, min(12, int(pm.get("max_pods", 4))))

        mode_cnt = 0
        if pc == 1:
            for sc in sc_list:
                for sd in seeds:
                    schedule.append({"mode_key": mkey, "map_name": sc, "seed": sd, "seats": [{"role": "player"}]})
                    mode_cnt += 1
        elif len(team_sizes) == 2 and team_sizes[0] == team_sizes[1]:
            # Covers 1v1 ([1,1]) AND homogeneous Team vs Team (e.g. 2v2 [2,2], 4v4 [4,4])!
            if not anchors:
                skipped_modes[mkey] = "管理员尚未发布官模基准模型，暂无法对标评测"
                continue
            t_sz = int(team_sizes[0])
            for anc in anchors:
                for sc in sc_list:
                    for sd in seeds:
                        seats_ab = [{"role": "player"}] * t_sz + [{"role": "anchor", "anchor": anc}] * t_sz
                        schedule.append({"mode_key": mkey, "map_name": sc, "seed": sd, "seats": seats_ab})
                        mode_cnt += 1
                        if swap_seats:
                            seats_ba = [{"role": "anchor", "anchor": anc}] * t_sz + [{"role": "player"}] * t_sz
                            schedule.append({"mode_key": mkey, "map_name": sc, "seed": sd, "seats": seats_ba})
                            mode_cnt += 1
        else:
            # Multi-player FFA (e.g. 4P FFA): 1 player + (pc - 1) official anchors per pod
            need = pc - 1
            if len(anchors) < need:
                skipped_modes[mkey] = f"需要至少 {need} 个官模基准（当前 {len(anchors)} 个）"
                continue
            pods = _build_anchor_pods(anchors, need, max_pods=max_pods)
            for pod in pods:
                anchor_seats = [{"role": "anchor", "anchor": anc} for anc in pod]
                if pairing == "balanced_pods_seat_permuted":
                    seat_orders = [
                        [{"role": "player"}, *perm]
                        for perm in itertools.islice(itertools.permutations(anchor_seats), rotations)
                    ]
                else:
                    base_seats = [{"role": "player"}] + anchor_seats
                    seat_orders = [base_seats[rot:] + base_seats[:rot] for rot in range(rotations)]
                for sc in sc_list:
                    for sd in seeds:
                        for order in seat_orders:
                            schedule.append({"mode_key": mkey, "map_name": sc, "seed": sd, "seats": order})
                            mode_cnt += 1

        if mode_cnt > 0:
            per_mode_counts[mkey] = mode_cnt
            evaluated_modes.append(mkey)

    workers = max(1, min(4, int(options.get("workers", min(4, max(1, os.cpu_count() or 2))))))

    recent = list(
        Match.objects.filter(arena=arena, status=Match.STATUS_COMPLETED)
        .order_by("-id")
        .values_list("result_data", flat=True)[:20]
    )
    elapsed_vals = [int((rd or {}).get("elapsed_ms", 0)) for rd in recent if (rd or {}).get("elapsed_ms")]
    avg_ms = int(sum(elapsed_vals) / len(elapsed_vals)) if elapsed_vals else 180
    est_sec = round(len(schedule) * avg_ms / 1000.0 / max(1, min(workers, max(1, len(schedule)))), 1)

    return {
        "arena_slug": arena.slug,
        "arena_name": arena.name,
        "character_slug": character.slug,
        "character_name": character.name,
        "submission_version": sub.version_number,
        "anchor_count": len(anchors),
        "anchors": [{"id": a.pk, "label": a.label, "accent_color": a.accent_color} for a in anchors],
        "evaluated_modes": evaluated_modes,
        "total_matches": len(schedule),
        "per_mode_counts": per_mode_counts,
        "skipped_modes": skipped_modes,
        "workers": workers,
        "estimated_seconds": est_sec,
        "resolved_config": {
            "evaluated_modes": evaluated_modes,
            "anchor_ids": [a.pk for a in anchors],
            "workers": workers,
            "submission_id": sub.pk,
            "submission_version": sub.version_number,
        },
        "_schedule": schedule,
        "_submission": sub,
        "_anchors": anchors,
    }


def serialize_player_eval_run(run: PlayerEvalRun) -> Dict[str, Any]:
    pct = round((run.completed_matches + run.failed_matches) / run.total_matches * 100, 1) if run.total_matches > 0 else 0.0
    return {
        "id": run.pk,
        "arena_slug": run.arena.slug,
        "arena_name": run.arena.name,
        "character_slug": run.character.slug,
        "character_name": run.character.name,
        "submission_version": run.submission.version_number,
        "status": run.status,
        "anchor_count": run.anchor_count,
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


def _run_one_eval_item(
    *,
    manifest: Dict[str, Any],
    builtin_referee_path: str,
    referee_code: str,
    package_files: Dict[str, str],
    compiled_engine_path: str,
    character: AICharacter,
    submission: Submission,
    item: Dict[str, Any],
) -> Dict[str, Any]:
    participants_payload = []
    for idx, seat in enumerate(item["seats"]):
        if seat["role"] == "player":
            participants_payload.append(
                {
                    "seat": idx,
                    "name": character.name,
                    "code": submission.code,
                    "language": submission.language,
                    "voxel_slug": character.voxel_asset.slug,
                    "color": character.accent_color or SEAT_COLORS[idx % len(SEAT_COLORS)],
                }
            )
        else:
            anc: BenchmarkEntry = seat["anchor"]
            participants_payload.append(
                {
                    "seat": idx,
                    "name": f"[官模] {anc.label}",
                    "code": anc.code,
                    "language": anc.language,
                    "voxel_slug": anc.voxel_asset.slug,
                    "color": anc.accent_color or SEAT_COLORS[idx % len(SEAT_COLORS)],
                }
            )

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
    return {"item": item, "participants_payload": participants_payload, "out": out}


def _execute_player_eval_body(
    run_id: int, schedule: List[Dict[str, Any]], workers: int, *, background: bool = False
):
    cancel_evt = _EVAL_CANCEL_FLAGS.get(run_id)
    try:
        run = PlayerEvalRun.objects.select_related(
            "arena", "arena_version", "character", "character__voxel_asset", "submission", "created_by"
        ).get(pk=run_id)
        arena = run.arena
        ver = run.arena_version
        character = run.character
        submission = run.submission
        manifest = ver.manifest or {}

        with _DB_WRITE_LOCK:
            run.status = PlayerEvalRun.STATUS_RUNNING
            run.started_at = timezone.now()
            run.save(update_fields=["status", "started_at"])

        per_mode_prog = {
            mkey: {"total": sum(1 for it in schedule if it["mode_key"] == mkey), "completed": 0, "failed": 0}
            for mkey in sorted({it["mode_key"] for it in schedule})
        }
        completed = 0
        failed = 0
        cancelled = False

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
                        _run_one_eval_item,
                        manifest=manifest,
                        builtin_referee_path=ver.builtin_referee_path,
                        referee_code=ver.referee_code,
                        package_files=ver.package_files or {},
                        compiled_engine_path=ver.compiled_engine_dir or "",
                        character=character,
                        submission=submission,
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
                        seats = item["seats"]

                        with _DB_WRITE_LOCK:
                            # If character was deleted or superseded by newer submission mid-run, abort cleanly!
                            if not AICharacter.objects.filter(pk=character.pk).exists() or not Submission.objects.filter(
                                pk=submission.pk, is_active=True
                            ).exists():
                                cancelled = True
                                continue

                            with transaction.atomic():
                                match = Match.objects.create(
                                    arena=arena,
                                    arena_version=ver,
                                    player_eval_run=run,
                                    track=Match.TRACK_PLAYER,
                                    mode_key=item["mode_key"],
                                    map_name=item["map_name"],
                                    seed=item["seed"],
                                    status=Match.STATUS_COMPLETED,
                                    is_excluded=True,  # Activated atomically on completion!
                                    excluded_reason=f"Pending PlayerEvalRun #{run.pk} completion",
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

                                for s_idx, seat in enumerate(seats):
                                    is_pl = seat["role"] == "player"
                                    anc = None if is_pl else seat["anchor"]
                                    MatchParticipant.objects.create(
                                        match=match,
                                        seat=s_idx,
                                        team=seat_teams[s_idx] if s_idx < len(seat_teams) else s_idx,
                                        character=character if is_pl else None,
                                        submission=submission if is_pl else None,
                                        benchmark_entry=anc,
                                        display_name=pp[s_idx]["name"][:80],
                                        voxel_slug=pp[s_idx]["voxel_slug"],
                                        color=pp[s_idx]["color"],
                                        rank=int(ranks[s_idx]) if s_idx < len(ranks) else 1,
                                        score=float(scores[s_idx]) if s_idx < len(scores) else 0.0,
                                        is_winner=(s_idx in winner_seats),
                                        stats=stats_list[s_idx] if s_idx < len(stats_list) else {},
                                    )

                            completed += 1
                            per_mode_prog[item["mode_key"]]["completed"] += 1
                            opp_names = [
                                s["anchor"].label for s in seats if s["role"] == "anchor"
                            ]
                            opp_tag = f" vs {opp_names[0]}" if len(opp_names) == 1 else (f" vs {len(opp_names)}官模" if opp_names else "")
                            run.completed_matches = completed
                            run.failed_matches = failed
                            run.per_mode_progress = per_mode_prog
                            run.current_label = f"{item['mode_key']} · {item['map_name']}{opp_tag}"[:160]
                            run.save(update_fields=["completed_matches", "failed_matches", "per_mode_progress", "current_label"])
                    except Exception:
                        failed += 1
                        with _DB_WRITE_LOCK:
                            PlayerEvalRun.objects.filter(pk=run_id).update(failed_matches=failed)

        with _DB_WRITE_LOCK:
            if not PlayerEvalRun.objects.filter(pk=run_id).exists():
                return
            if cancelled or (cancel_evt and cancel_evt.is_set()):
                with transaction.atomic():
                    Match.objects.filter(player_eval_run=run).update(
                        is_excluded=True,
                        excluded_reason=f"PlayerEvalRun #{run.pk} cancelled before completion",
                    )
                    run.status = PlayerEvalRun.STATUS_CANCELLED
                    run.completed_at = timezone.now()
                    run.current_label = "已取消（原分数未受影响）"
                    run.save(update_fields=["status", "completed_at", "current_label"])
            else:
                evaluated_modes = (run.config or {}).get("evaluated_modes") or list(per_mode_prog.keys())
                with transaction.atomic():
                    # Atomically overwrite this character's previous player_ranked matches for evaluated modes!
                    superseded_qs = (
                        Match.objects.filter(
                            arena=arena,
                            track=Match.TRACK_PLAYER,
                            mode_key__in=evaluated_modes,
                            participants__character=character,
                            is_excluded=False,
                        )
                        .exclude(player_eval_run=run)
                        .distinct()
                    )
                    superseded_cnt = superseded_qs.update(
                        is_excluded=True,
                        excluded_reason=f"Superseded by PlayerEvalRun #{run.pk}",
                    )
                    Match.objects.filter(player_eval_run=run).update(is_excluded=False, excluded_reason="")

                    run.status = PlayerEvalRun.STATUS_COMPLETED
                    run.superseded_matches = superseded_cnt
                    run.completed_at = timezone.now()
                    run.current_label = "评测完成，榜单已更新"
                    run.save(update_fields=["status", "superseded_matches", "completed_at", "current_label"])

                recompute_leaderboard(arena, LeaderboardSnapshot.TRACK_PLAYER)
    except Exception as exc:
        with _DB_WRITE_LOCK:
            PlayerEvalRun.objects.filter(pk=run_id).update(
                status=PlayerEvalRun.STATUS_FAILED,
                error_message=str(exc),
                completed_at=timezone.now(),
            )
    finally:
        with _EVAL_CANCEL_LOCK:
            _EVAL_CANCEL_FLAGS.pop(run_id, None)
        if background:
            connections.close_all()


def start_player_eval_run(
    arena: Arena,
    character: AICharacter,
    options: Optional[Dict[str, Any]] = None,
    *,
    triggered_by=None,
    sync: bool = False,
) -> PlayerEvalRun:
    """Create and launch an async (or sync) PlayerEvalRun for `character`'s active submission."""
    if PlayerEvalRun.objects.filter(
        arena=arena,
        character=character,
        status__in=[PlayerEvalRun.STATUS_PENDING, PlayerEvalRun.STATUS_RUNNING],
    ).exists():
        raise ValueError(f"角色「{character.name}」当前已有评测任务正在运行，请等待完成或先取消。")

    plan = plan_player_evaluation(arena, character, options)
    schedule = plan["_schedule"]
    sub: Submission = plan["_submission"]
    if not schedule:
        detail = "; ".join(f"{k}: {v}" for k, v in plan["skipped_modes"].items())
        raise ValueError(f"当前无法启动评测（{detail or '管理员尚未发布官模基准模型'}）。")

    per_mode_init = {
        mkey: {"total": cnt, "completed": 0, "failed": 0}
        for mkey, cnt in plan["per_mode_counts"].items()
    }
    run = PlayerEvalRun.objects.create(
        arena=arena,
        arena_version=arena.active_version,
        character=character,
        submission=sub,
        status=PlayerEvalRun.STATUS_PENDING,
        config=plan["resolved_config"],
        anchor_count=plan["anchor_count"],
        total_matches=plan["total_matches"],
        per_mode_progress=per_mode_init,
        skipped_modes=plan["skipped_modes"],
        current_label="准备启动评测沙箱…",
        created_by=triggered_by,
    )

    cancel_evt = threading.Event()
    with _EVAL_CANCEL_LOCK:
        _EVAL_CANCEL_FLAGS[run.pk] = cancel_evt

    if sync:
        _execute_player_eval_body(run.pk, schedule, workers=plan["workers"])
        run.refresh_from_db()
    else:
        t = threading.Thread(
            target=_execute_player_eval_body,
            args=(run.pk, schedule, plan["workers"]),
            kwargs={"background": True},
            name=f"player_eval_run_{run.pk}",
            daemon=True,
        )
        transaction.on_commit(t.start)

    return run


def cancel_player_eval_run(run_id: int) -> PlayerEvalRun:
    run = PlayerEvalRun.objects.select_related("arena", "character", "submission").get(pk=run_id)
    if run.status not in (PlayerEvalRun.STATUS_PENDING, PlayerEvalRun.STATUS_RUNNING):
        return run
    with _EVAL_CANCEL_LOCK:
        evt = _EVAL_CANCEL_FLAGS.get(run_id)
        if evt:
            evt.set()
    if evt is None:
        run.status = PlayerEvalRun.STATUS_CANCELLED
        run.completed_at = timezone.now()
        run.current_label = "已取消"
        run.save(update_fields=["status", "completed_at", "current_label"])
    return run


def cancel_active_evals_for_character(character: AICharacter, arena: Optional[Arena] = None):
    """Cancel any in-flight PlayerEvalRuns for a character (e.g. on new submission or deletion)."""
    qs = PlayerEvalRun.objects.filter(
        character=character,
        status__in=[PlayerEvalRun.STATUS_PENDING, PlayerEvalRun.STATUS_RUNNING],
    )
    if arena is not None:
        qs = qs.filter(arena=arena)
    for r in qs:
        cancel_player_eval_run(r.pk)
