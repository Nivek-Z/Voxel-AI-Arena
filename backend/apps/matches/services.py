"""Core match execution, matchmaking, dual-track leaderboards, and contamination-free Admin Benchmarks."""
import itertools
import random
from typing import Any, Dict, List, Optional

from django.db import transaction
from django.utils import timezone

from apps.arenas.models import Arena, ArenaVersion, Submission
from apps.characters.models import AICharacter
from apps.matches.models import BenchmarkEntry, LeaderboardSnapshot, Match, MatchParticipant
from engine.runner import run_arena_match, save_replay_gz
from engine.scoring import (
    compute_composite_leaderboard,
    default_higher_is_better,
    extract_scenario_bests,
    is_numeric_engine,
    is_relative_engine,
    merge_player_and_reference_rows,
    resolve_leaderboard_schema,
    run_rating_engine,
)

SEAT_COLORS = [
    "#0F62FE", "#E11D48", "#16A34A", "#D97706",
    "#7C3AED", "#0891B2", "#DB2777", "#4F46E5",
    "#EA580C", "#059669", "#2563EB", "#9333EA",
    "#CA8A04", "#DC2626", "#0D9488", "#6366F1",
]


def execute_and_persist_match(
    *,
    arena: Arena,
    version: ArenaVersion,
    track: str,
    mode_key: str,
    map_name: str,
    seed: int,
    seat_specs: List[Dict[str, Any]],
    created_by=None,
    record_replay: bool = True,
) -> Match:
    """Execute one match in the sandbox and persist Match + MatchParticipant + compressed Replay.

    Each item in `seat_specs` has:
      - name, code, voxel_slug, color (optional)
      - character (optional AICharacter)
      - submission (optional Submission)
      - benchmark_entry (optional BenchmarkEntry)
    """
    participants_payload = []
    for idx, sp in enumerate(seat_specs):
        participants_payload.append(
            {
                "seat": idx,
                "name": sp["name"],
                "code": sp["code"],
                "language": sp.get("language") or "",
                "voxel_slug": sp.get("voxel_slug", "deepseek"),
                "color": sp.get("color") or SEAT_COLORS[idx % len(SEAT_COLORS)],
            }
        )

    match = Match.objects.create(
        arena=arena,
        arena_version=version,
        track=track,
        mode_key=mode_key,
        map_name=map_name,
        seed=seed,
        status=Match.STATUS_RUNNING,
        created_by=created_by,
    )

    try:
        out = run_arena_match(
            manifest=version.manifest,
            mode_key=mode_key,
            map_name=map_name,
            seed=seed,
            participants=participants_payload,
            builtin_referee_path=version.builtin_referee_path,
            referee_code=version.referee_code,
            package_files=version.package_files or {},
            compiled_engine_path=version.compiled_engine_dir or "",
            record_replay=record_replay,
        )
        res = out["result"]
        replay_path = ""
        if record_replay and out["replay"] is not None:
            replay_path = save_replay_gz(out["replay"], prefix=f"m{match.pk}_{arena.slug}")

        winner_seats = set(res.get("winner_seats") or [])
        ranks = res.get("ranks") or [1] * len(seat_specs)
        scores = res.get("scores") or [0.0] * len(seat_specs)
        stats_list = res.get("stats") or [{} for _ in seat_specs]

        with transaction.atomic():
            match.status = Match.STATUS_COMPLETED
            match.replay_path = replay_path
            match.summary = res.get("summary", "")[:255]
            match.result_data = {
                "winner_seats": list(winner_seats),
                "winner_team": res.get("winner_team"),
                "ranks": ranks,
                "scores": scores,
                "duration_steps": res.get("duration_steps", 0),
                "elapsed_ms": out["elapsed_ms"],
                "diagnostics": out["diagnostics"],
            }
            match.completed_at = timezone.now()
            match.save()

            mode_cfg = version.get_mode(mode_key) or {}
            team_sizes = mode_cfg.get("team_sizes") or [1] * len(seat_specs)
            seat_teams = []
            for ti, sz in enumerate(team_sizes):
                seat_teams.extend([ti] * sz)

            for idx, sp in enumerate(seat_specs):
                MatchParticipant.objects.create(
                    match=match,
                    seat=idx,
                    team=seat_teams[idx] if idx < len(seat_teams) else idx,
                    character=sp.get("character"),
                    submission=sp.get("submission"),
                    benchmark_entry=sp.get("benchmark_entry"),
                    display_name=sp["name"][:80],
                    voxel_slug=sp.get("voxel_slug", "deepseek"),
                    color=participants_payload[idx]["color"],
                    rank=int(ranks[idx]) if idx < len(ranks) else 1,
                    score=float(scores[idx]) if idx < len(scores) else 0.0,
                    is_winner=(idx in winner_seats),
                    stats=stats_list[idx] if idx < len(stats_list) else {},
                )
    except Exception as e:
        match.status = Match.STATUS_FAILED
        match.summary = f"Execution error: {e}"[:255]
        match.save()
        raise

    return match


def _build_shadow_standings(
    shadow_rows: List[Dict[str, Any]],
    *,
    player_key: str,
    orig_official_ratings: Dict[int, float],
    decimals: int,
    higher_is_better: bool,
) -> Dict[str, Any]:
    """Extract the player's own row and a clean K+1 shadow standings breakdown showing
    how this player AND every official benchmark model ranked when re-scored together.
    """
    player_row = None
    standings: List[Dict[str, Any]] = []
    player_rank = None
    active_count = 0
    officials_total = 0
    officials_beaten = 0

    for row in shadow_rows:
        rk = str(row["entity_id"])
        is_pl = rk == player_key
        raw_id = int(rk.split(":", 1)[1]) if ":" in rk else row["entity_id"]
        has_played = int(row.get("matches", 0)) > 0
        if has_played:
            active_count += 1
        if is_pl:
            player_row = {
                **row,
                "entity_id": raw_id,
                "row_key": player_key,
                "is_reference": False,
            }
            if has_played:
                player_rank = int(row["rank"])
        else:
            if has_played:
                officials_total += 1

        orig_r = None if is_pl else orig_official_ratings.get(raw_id)
        cur_r = float(row.get("rating", 0.0))
        delta = round(cur_r - float(orig_r), decimals) if (orig_r is not None and has_played) else None
        entry_summary: Dict[str, Any] = {
            "rank": int(row["rank"]) if has_played else None,
            "is_player": is_pl,
            "entity_type": "character" if is_pl else "benchmark_entry",
            "entity_id": raw_id,
            "row_key": rk,
            "name": row.get("name", ""),
            "slug": row.get("slug"),
            "model_name": row.get("model_name"),
            "harness_name": row.get("harness_name"),
            "accent_color": row.get("accent_color") or "#0F62FE",
            "rating": row.get("rating", 0.0),
            "official_rating": orig_r,
            "rating_delta": delta,
            "ci_low": row.get("ci_low"),
            "ci_high": row.get("ci_high"),
            "matches": int(row.get("matches", 0)),
            "wins": int(row.get("wins", 0)),
            "draws": int(row.get("draws", 0)),
            "losses": int(row.get("losses", 0)),
            "win_rate": row.get("win_rate", 0.0),
            "avg_score": row.get("avg_score", 0.0),
            "extra_metrics": row.get("extra_metrics") or {},
        }
        if "sub_ratings" in row:
            entry_summary["sub_ratings"] = row["sub_ratings"]
        if "scenario_scores" in row:
            entry_summary["scenario_scores"] = row["scenario_scores"]
        standings.append(entry_summary)

    if player_rank is not None:
        for s in standings:
            if not s["is_player"] and s["rank"] is not None and s["rank"] > player_rank:
                officials_beaten += 1

    return {
        "player_row": player_row,
        "shadow_rank": player_rank,
        "shadow_total": active_count,
        "officials_total": officials_total,
        "officials_beaten": officials_beaten,
        "shadow_standings": standings,
    }


def _recenter_bt_shadow_rows(
    shadow_rows: List[Dict[str, Any]],
    *,
    player_key: str,
    orig_official_ratings: Dict[int, float],
    decimals: int,
) -> List[Dict[str, Any]]:
    """For translation-invariant Bradley-Terry engines, preserve the K official models'
    mean rating so players remain on the exact same Elo scale across independent K+1 runs
    while preserving 100% of pairwise differences and rock-paper-scissors shifts!
    """
    orig_vals = []
    cur_vals = []
    for r in shadow_rows:
        rk = str(r["entity_id"])
        if rk == player_key or int(r.get("matches", 0)) <= 0:
            continue
        raw_id = int(rk.split(":", 1)[1]) if ":" in rk else r["entity_id"]
        if raw_id in orig_official_ratings:
            orig_vals.append(float(orig_official_ratings[raw_id]))
            cur_vals.append(float(r["rating"]))
    if not orig_vals:
        return shadow_rows
    shift = (sum(orig_vals) / len(orig_vals)) - (sum(cur_vals) / len(cur_vals))
    if abs(shift) < 1e-6:
        return shadow_rows
    out = []
    for r in shadow_rows:
        nr = dict(r)
        if int(nr.get("matches", 0)) > 0:
            val = float(nr["rating"]) + shift
            nr["rating"] = int(round(val)) if decimals == 0 else round(val, decimals)
            if nr.get("ci_low") is not None:
                nr["ci_low"] = round(float(nr["ci_low"]) + shift, decimals)
            if nr.get("ci_high") is not None:
                nr["ci_high"] = round(float(nr["ci_high"]) + shift, decimals)
        out.append(nr)
    return out


def _sort_player_only_rows(rows: List[Dict[str, Any]], *, higher_is_better: bool = True) -> List[Dict[str, Any]]:
    """Sort players-only leaderboard rows cleanly (played first, then rating, then wins)."""
    def _key(r: Dict[str, Any]):
        played = 1 if int(r.get("matches", 0)) > 0 else 0
        rating = float(r.get("rating", 0.0))
        signed = rating if higher_is_better else -rating
        return (played, signed, int(r.get("officials_beaten", 0)), int(r.get("wins", 0)), -int(r.get("losses", 0)))

    ordered = sorted(rows, key=_key, reverse=True)
    for idx, r in enumerate(ordered, start=1):
        r["rank"] = idx
        r["player_rank"] = idx
        r["is_reference"] = False
    return ordered


def recompute_leaderboard(arena: Arena, track: str, *, _sync_player: bool = True) -> Dict[str, LeaderboardSnapshot]:
    """Recompute all mode sub-leaderboards + overall composite for `track` ('player' | 'admin').

    Design guarantees:
    - Strictly ignores `is_excluded=True`, `player_vs_official`, and `dry_run` matches.
    - `track == 'admin'`: Pure official benchmark tournament (ONLY `Match.TRACK_BENCHMARK` matches).
      Completely unaffected by any player submissions or player evaluations.
    - `track == 'player'`: Independent K+1 Shadow Tournament per player!
      * Players NEVER PvP against each other; each player is evaluated ONLY against the official
        benchmark roster (PvP) or official scenario suite (Solo).
      * For each active player character `ch`, we merge the official benchmark base matches with
        `ch`'s active-submission matches into an isolated (K+1)-contestant tournament and run
        the EXACT same rating engine & overall composite as the Official Admin track.
      * The Player Leaderboard displays ONLY player rows ranked by their shadow-tournament score,
        and attaches `shadow_rank`, `shadow_total`, `officials_beaten`, `officials_total`, and
        full `shadow_standings` (showing how every official model re-ranked in that player's K+1 run)
        so clicking any player reveals the complete official-vs-player re-ranking breakdown!
    - Whenever `track == 'admin'` is recomputed, automatically resyncs `track == 'player'`.
    """
    version = arena.active_version
    if not version:
        return {}

    manifest = version.manifest or {}
    modes = manifest.get("modes", [])
    is_player_track = track == LeaderboardSnapshot.TRACK_PLAYER

    # Load active official benchmark catalog (needed for BOTH admin track and player K+1 shadow runs!)
    admin_entity_meta: Dict[int, Dict[str, Any]] = {}
    for be in BenchmarkEntry.objects.filter(arena=arena, status=BenchmarkEntry.STATUS_ACTIVE).select_related("voxel_asset"):
        admin_entity_meta[be.pk] = {
            "entity_type": "benchmark_entry",
            "name": be.label,
            "model_name": be.model_name,
            "harness_name": be.harness_name,
            "prompt_version": be.prompt_version,
            "voxel_slug": be.voxel_asset.slug,
            "accent_color": be.accent_color,
            "code_hash": be.code_hash[:12],
            "rerun_of_id": be.rerun_of_id,
            "created_at": be.created_at.isoformat(),
        }

    # ------------------------------------------------------------------
    # TRACK A: ADMIN BENCHMARK LEADERBOARD (pure official models only)
    # ------------------------------------------------------------------
    if not is_player_track:
        snapshots: Dict[str, LeaderboardSnapshot] = {}
        mode_tables_for_composite: Dict[str, List[Dict[str, Any]]] = {}
        mode_directions: Dict[str, bool] = {}
        total_matches_all = 0

        for mode_cfg in modes:
            mkey = mode_cfg["key"]
            pc = int(mode_cfg.get("player_count", 1))
            engine_name = mode_cfg.get("rating_engine", "bradley_terry" if pc >= 2 else "numeric_score")
            schema = resolve_leaderboard_schema(manifest, mode_cfg, engine_name=engine_name, track=track)
            hib = bool(schema["higher_is_better"])
            mode_directions[mkey] = hib
            extra_cols = schema.get("extra_columns") or []
            decimals = int(schema.get("decimals", 1))

            qs = (
                Match.objects.filter(
                    arena=arena,
                    track=Match.TRACK_BENCHMARK,
                    mode_key=mkey,
                    status=Match.STATUS_COMPLETED,
                    is_excluded=False,
                )
                .prefetch_related("participants")
                .order_by("created_at", "pk")
            )
            match_records = []
            for m in qs:
                m_parts = list(m.participants.all())
                winner_seats = set((m.result_data or {}).get("winner_seats") or [])
                is_draw = len(winner_seats) == 0 and len(m_parts) > 1
                parts_data = []
                for p in m_parts:
                    if p.benchmark_entry_id is None or p.benchmark_entry_id not in admin_entity_meta:
                        continue
                    parts_data.append(
                        {
                            "role": "benchmark",
                            "entity_id": p.benchmark_entry_id,
                            "rank": p.rank,
                            "score": p.score,
                            "is_winner": p.is_winner and not is_draw,
                            "is_draw": is_draw,
                            "stats": p.stats or {},
                        }
                    )
                if parts_data:
                    match_records.append(
                        {
                            "match_id": m.pk,
                            "map_name": m.map_name,
                            "seed": m.seed,
                            "participants": parts_data,
                        }
                    )

            raw_rows = run_rating_engine(
                engine_name,
                match_records,
                admin_entity_meta,
                higher_is_better=hib,
                extra_columns=extra_cols,
                decimals=decimals,
                mode_cfg=mode_cfg,
            )
            mode_tables_for_composite[mkey] = raw_rows
            total_matches_all += len(match_records)
            final_rows = [{**r, "is_reference": False, "row_key": f"bench:{r['entity_id']}"} for r in raw_rows]
            snap, _ = LeaderboardSnapshot.objects.update_or_create(
                arena=arena,
                track=track,
                mode_key=mkey,
                defaults={
                    "rating_engine": engine_name,
                    "entries": final_rows,
                    "match_count": len(match_records),
                },
            )
            snapshots[mkey] = snap

        overall_cfg = manifest.get("overall_ranking") or {}
        weights = overall_cfg.get("weights") or {m["key"]: 1.0 for m in modes}
        overall_strategy = overall_cfg.get("strategy", "weighted_average")

        if len(modes) == 1:
            only_key = modes[0]["key"]
            overall_rows = snapshots[only_key].entries if only_key in snapshots else []
            overall_engine = snapshots[only_key].rating_engine if only_key in snapshots else "elo"
        else:
            overall_hib = bool(overall_cfg.get("higher_is_better", True))
            if len(set(mode_directions.values())) == 1:
                overall_hib = next(iter(mode_directions.values()))
            overall_schema = resolve_leaderboard_schema(
                manifest, None, engine_name="composite", track=track, is_overall=True
            )
            comp_rows = compute_composite_leaderboard(
                mode_tables_for_composite,
                weights,
                strategy=overall_strategy,
                mode_directions=mode_directions,
                higher_is_better=overall_hib,
                decimals=int(overall_schema.get("decimals", 1)),
                extra_columns=overall_schema.get("extra_columns") or [],
            )
            overall_rows = [{**r, "is_reference": False, "row_key": f"bench:{r['entity_id']}"} for r in comp_rows]
            overall_engine = "composite"

        overall_snap, _ = LeaderboardSnapshot.objects.update_or_create(
            arena=arena,
            track=track,
            mode_key="overall",
            defaults={
                "rating_engine": overall_engine,
                "entries": overall_rows,
                "match_count": total_matches_all,
            },
        )
        snapshots["overall"] = overall_snap

        if _sync_player:
            recompute_leaderboard(arena, LeaderboardSnapshot.TRACK_PLAYER, _sync_player=False)
        return snapshots

    # ------------------------------------------------------------------
    # TRACK B: PLAYER LEADERBOARD (Independent K+1 Shadow Tournament per Player!)
    # ------------------------------------------------------------------
    existing_admin = {
        s.mode_key: s
        for s in LeaderboardSnapshot.objects.filter(arena=arena, track=LeaderboardSnapshot.TRACK_ADMIN)
    }
    if not existing_admin:
        existing_admin = recompute_leaderboard(arena, LeaderboardSnapshot.TRACK_ADMIN, _sync_player=False)

    orig_official_ratings_by_mode: Dict[str, Dict[int, float]] = {}
    for mk, snap in existing_admin.items():
        orig_official_ratings_by_mode[mk] = {
            int(r["entity_id"]): float(r["rating"])
            for r in (snap.entries or [])
            if int(r.get("matches", 0)) > 0
        }

    # Load active player submissions
    player_meta_by_char: Dict[int, Dict[str, Any]] = {}
    active_sub_by_char: Dict[int, int] = {}
    for sub in (
        Submission.objects.filter(arena=arena, is_active=True, validation_status=Submission.STATUS_PASSED)
        .select_related("character", "character__voxel_asset", "character__owner")
    ):
        ch = sub.character
        active_sub_by_char[ch.pk] = sub.pk
        player_meta_by_char[ch.pk] = {
            "entity_type": "character",
            "name": ch.name,
            "slug": ch.slug,
            "owner_username": ch.owner.username,
            "voxel_slug": ch.voxel_asset.slug,
            "accent_color": ch.accent_color,
            "is_model_public": ch.is_model_public,
            "model_name": ch.model_name if ch.is_model_public else "Hidden",
            "harness_name": ch.harness_name if ch.is_model_public else "Hidden",
            "submission_version": sub.version_number,
            "submission_id": sub.pk,
        }

    # Preload official base matches & per-player matches per mode (zero redundant DB queries!)
    admin_records_by_mode: Dict[str, List[Dict[str, Any]]] = {m["key"]: [] for m in modes}
    player_records_by_char_mode: Dict[int, Dict[str, List[Dict[str, Any]]]] = {
        cid: {m["key"]: [] for m in modes} for cid in player_meta_by_char
    }
    mode_meta_cfg: Dict[str, Dict[str, Any]] = {}
    mode_directions: Dict[str, bool] = {}

    for mode_cfg in modes:
        mkey = mode_cfg["key"]
        pc = int(mode_cfg.get("player_count", 1))
        base_engine = mode_cfg.get("rating_engine", "bradley_terry" if pc >= 2 else "numeric_score")
        schema = resolve_leaderboard_schema(manifest, mode_cfg, engine_name=base_engine, track=track)
        hib = bool(schema["higher_is_better"])
        mode_directions[mkey] = hib
        mode_meta_cfg[mkey] = {
            "mode_cfg": mode_cfg,
            "engine_name": base_engine,
            "hib": hib,
            "extra_cols": schema.get("extra_columns") or [],
            "decimals": int(schema.get("decimals", 1)),
            "label": mode_cfg.get("label", mkey),
        }

        # Official base matches (reused read-only inside every player's K+1 shadow tournament!)
        admin_qs = (
            Match.objects.filter(
                arena=arena,
                track=Match.TRACK_BENCHMARK,
                mode_key=mkey,
                status=Match.STATUS_COMPLETED,
                is_excluded=False,
            )
            .prefetch_related("participants")
            .order_by("created_at", "pk")
        )
        for m in admin_qs:
            m_parts = list(m.participants.all())
            winner_seats = set((m.result_data or {}).get("winner_seats") or [])
            is_draw = len(winner_seats) == 0 and len(m_parts) > 1
            parts_data = []
            valid_admin = True
            for p in m_parts:
                if p.benchmark_entry_id is None or p.benchmark_entry_id not in admin_entity_meta:
                    valid_admin = False
                    break
                parts_data.append(
                    {
                        "role": "benchmark",
                        "entity_id": f"bench:{p.benchmark_entry_id}",
                        "rank": p.rank,
                        "score": p.score,
                        "is_winner": p.is_winner and not is_draw,
                        "is_draw": is_draw,
                        "stats": p.stats or {},
                    }
                )
            if valid_admin and parts_data:
                admin_records_by_mode[mkey].append(
                    {
                        "match_id": m.pk,
                        "map_name": m.map_name,
                        "seed": m.seed,
                        "participants": parts_data,
                    }
                )

        # Player evaluation matches (strictly active submission & NO player-vs-player mixing!)
        player_qs = (
            Match.objects.filter(
                arena=arena,
                track=Match.TRACK_PLAYER,
                mode_key=mkey,
                status=Match.STATUS_COMPLETED,
                is_excluded=False,
            )
            .prefetch_related("participants")
            .order_by("created_at", "pk")
        )
        for m in player_qs:
            m_parts = list(m.participants.all())
            char_ids = {p.character_id for p in m_parts if p.character_id is not None}
            # Enforce strict "no player-vs-player" isolation: exactly 1 active player character per eval match
            if len(char_ids) != 1:
                continue
            cid = next(iter(char_ids))
            active_sid = active_sub_by_char.get(cid)
            if active_sid is None:
                continue
            winner_seats = set((m.result_data or {}).get("winner_seats") or [])
            is_draw = len(winner_seats) == 0 and len(m_parts) > 1
            parts_data = []
            valid_match = True
            for p in m_parts:
                if p.character_id is not None:
                    if p.submission_id is not None and p.submission_id != active_sid:
                        valid_match = False
                        break
                    parts_data.append(
                        {
                            "role": "player",
                            "entity_id": f"char:{cid}",
                            "rank": p.rank,
                            "score": p.score,
                            "is_winner": p.is_winner and not is_draw,
                            "is_draw": is_draw,
                            "stats": p.stats or {},
                        }
                    )
                elif p.benchmark_entry_id is not None:
                    if p.benchmark_entry_id not in admin_entity_meta:
                        valid_match = False
                        break
                    parts_data.append(
                        {
                            "role": "benchmark",
                            "entity_id": f"bench:{p.benchmark_entry_id}",
                            "rank": p.rank,
                            "score": p.score,
                            "is_winner": p.is_winner and not is_draw,
                            "is_draw": is_draw,
                            "stats": p.stats or {},
                        }
                    )
            if valid_match and parts_data:
                player_records_by_char_mode[cid][mkey].append(
                    {
                        "match_id": m.pk,
                        "map_name": m.map_name,
                        "seed": m.seed,
                        "participants": parts_data,
                    }
                )

    # Run independent K+1 Shadow Tournament for each active player character!
    overall_cfg = manifest.get("overall_ranking") or {}
    weights = overall_cfg.get("weights") or {m["key"]: 1.0 for m in modes}
    overall_strategy = overall_cfg.get("strategy", "weighted_average")
    overall_hib = bool(overall_cfg.get("higher_is_better", True))
    if len(set(mode_directions.values())) == 1:
        overall_hib = next(iter(mode_directions.values()))
    overall_schema = resolve_leaderboard_schema(
        manifest, None, engine_name="composite", track=track, is_overall=True
    )
    overall_decimals = int(overall_schema.get("decimals", 1))
    overall_extra_cols = overall_schema.get("extra_columns") or []

    mode_player_rows: Dict[str, List[Dict[str, Any]]] = {m["key"]: [] for m in modes}
    overall_player_rows: List[Dict[str, Any]] = []
    mode_player_match_counts: Dict[str, int] = {m["key"]: 0 for m in modes}
    total_player_matches = 0

    for cid, pmeta in player_meta_by_char.items():
        pkey = f"char:{cid}"
        shadow_entity_meta = {
            **{f"bench:{bid}": bmeta for bid, bmeta in admin_entity_meta.items()},
            pkey: pmeta,
        }
        ch_shadow_tables_for_comp: Dict[str, List[Dict[str, Any]]] = {}
        ch_mode_shadows: Dict[str, Dict[str, Any]] = {}
        ch_total_matches = 0

        for mode_cfg in modes:
            mkey = mode_cfg["key"]
            mc = mode_meta_cfg[mkey]
            eng = mc["engine_name"]
            hib = mc["hib"]
            dec = mc["decimals"]
            p_recs = player_records_by_char_mode[cid][mkey]
            mode_player_match_counts[mkey] += len(p_recs)
            total_player_matches += len(p_recs)
            ch_total_matches += len(p_recs)

            if p_recs:
                combined_recs = admin_records_by_mode[mkey] + p_recs
                shadow_rows = run_rating_engine(
                    eng,
                    combined_recs,
                    shadow_entity_meta,
                    higher_is_better=hib,
                    extra_columns=mc["extra_cols"],
                    decimals=dec,
                    mode_cfg=mode_cfg,
                )
                if eng in ("bradley_terry", "bradley_terry_ffa"):
                    shadow_rows = _recenter_bt_shadow_rows(
                        shadow_rows,
                        player_key=pkey,
                        orig_official_ratings=orig_official_ratings_by_mode.get(mkey) or {},
                        decimals=dec,
                    )
                ch_shadow_tables_for_comp[mkey] = shadow_rows
                sb = _build_shadow_standings(
                    shadow_rows,
                    player_key=pkey,
                    orig_official_ratings=orig_official_ratings_by_mode.get(mkey) or {},
                    decimals=dec,
                    higher_is_better=hib,
                )
                prow = sb["player_row"]
                prow["shadow_rank"] = sb["shadow_rank"]
                prow["shadow_total"] = sb["shadow_total"]
                prow["officials_total"] = sb["officials_total"]
                prow["officials_beaten"] = sb["officials_beaten"]
                prow["shadow_standings"] = sb["shadow_standings"]
                ch_mode_shadows[mkey] = {
                    "label": mc["label"],
                    "rating_engine": eng,
                    "higher_is_better": hib,
                    "shadow_rank": sb["shadow_rank"],
                    "shadow_total": sb["shadow_total"],
                    "officials_total": sb["officials_total"],
                    "officials_beaten": sb["officials_beaten"],
                    "shadow_standings": sb["shadow_standings"],
                }
            else:
                # Unrated in this mode: preserve admin base table in composite, give player 0-match placeholder
                if admin_records_by_mode[mkey]:
                    base_admin_only = run_rating_engine(
                        eng,
                        admin_records_by_mode[mkey],
                        shadow_entity_meta,
                        higher_is_better=hib,
                        extra_columns=mc["extra_cols"],
                        decimals=dec,
                        mode_cfg=mode_cfg,
                    )
                    ch_shadow_tables_for_comp[mkey] = base_admin_only
                else:
                    ch_shadow_tables_for_comp[mkey] = []
                prow = {
                    **pmeta,
                    "entity_id": cid,
                    "row_key": pkey,
                    "is_reference": False,
                    "matches": 0,
                    "wins": 0,
                    "draws": 0,
                    "losses": 0,
                    "total_score": 0.0,
                    "total_kills": 0,
                    "win_rate": 0.0,
                    "avg_score": 0.0,
                    "rating": 0.0 if (is_numeric_engine(eng) or eng == "win_rate") else 1500.0,
                    "ci_low": None,
                    "ci_high": None,
                    "extra_metrics": {},
                    "shadow_rank": None,
                    "shadow_total": len(admin_entity_meta),
                    "officials_total": len(admin_entity_meta),
                    "officials_beaten": 0,
                    "shadow_standings": [],
                }
            mode_player_rows[mkey].append(prow)

        if len(modes) > 1:
            if ch_total_matches > 0:
                comp_shadow = compute_composite_leaderboard(
                    ch_shadow_tables_for_comp,
                    weights,
                    strategy=overall_strategy,
                    mode_directions=mode_directions,
                    higher_is_better=overall_hib,
                    decimals=overall_decimals,
                    extra_columns=overall_extra_cols,
                )
                sb_ov = _build_shadow_standings(
                    comp_shadow,
                    player_key=pkey,
                    orig_official_ratings=orig_official_ratings_by_mode.get("overall") or {},
                    decimals=overall_decimals,
                    higher_is_better=True if overall_strategy == "normalized_percentile" else overall_hib,
                )
                ov_row = sb_ov["player_row"]
                ov_row["shadow_rank"] = sb_ov["shadow_rank"]
                ov_row["shadow_total"] = sb_ov["shadow_total"]
                ov_row["officials_total"] = sb_ov["officials_total"]
                ov_row["officials_beaten"] = sb_ov["officials_beaten"]
                ov_row["shadow_standings"] = sb_ov["shadow_standings"]
                ov_row["mode_shadows"] = ch_mode_shadows
            else:
                ov_row = {
                    **pmeta,
                    "entity_id": cid,
                    "row_key": pkey,
                    "is_reference": False,
                    "matches": 0,
                    "wins": 0,
                    "draws": 0,
                    "losses": 0,
                    "total_score": 0.0,
                    "total_kills": 0,
                    "win_rate": 0.0,
                    "avg_score": 0.0,
                    "rating": 0.0 if overall_strategy in ("weighted_sum", "normalized_percentile") else 0.0,
                    "ci_low": None,
                    "ci_high": None,
                    "extra_metrics": {},
                    "sub_ratings": {},
                    "shadow_rank": None,
                    "shadow_total": len(admin_entity_meta),
                    "officials_total": len(admin_entity_meta),
                    "officials_beaten": 0,
                    "shadow_standings": [],
                    "mode_shadows": {},
                }
            overall_player_rows.append(ov_row)

    snapshots: Dict[str, LeaderboardSnapshot] = {}
    for mode_cfg in modes:
        mkey = mode_cfg["key"]
        mc = mode_meta_cfg[mkey]
        sorted_rows = _sort_player_only_rows(mode_player_rows[mkey], higher_is_better=mc["hib"])
        snap, _ = LeaderboardSnapshot.objects.update_or_create(
            arena=arena,
            track=track,
            mode_key=mkey,
            defaults={
                "rating_engine": mc["engine_name"],
                "entries": sorted_rows,
                "match_count": mode_player_match_counts[mkey],
            },
        )
        snapshots[mkey] = snap

    if len(modes) == 1:
        only_key = modes[0]["key"]
        overall_rows = snapshots[only_key].entries if only_key in snapshots else []
        overall_engine = snapshots[only_key].rating_engine if only_key in snapshots else "elo"
    else:
        overall_rows = _sort_player_only_rows(
            overall_player_rows,
            higher_is_better=True if overall_strategy == "normalized_percentile" else overall_hib,
        )
        overall_engine = "composite"

    overall_snap, _ = LeaderboardSnapshot.objects.update_or_create(
        arena=arena,
        track=track,
        mode_key="overall",
        defaults={
            "rating_engine": overall_engine,
            "entries": overall_rows,
            "match_count": total_player_matches,
        },
    )
    snapshots["overall"] = overall_snap
    return snapshots


def run_random_player_pk(
    *,
    arena: Arena,
    character: AICharacter,
    mode_key: Optional[str] = None,
    map_name: Optional[str] = None,
    seed: Optional[int] = None,
    triggered_by=None,
) -> Match:
    version = arena.active_version
    if not version:
        raise ValueError("Arena has no active published version.")

    if not mode_key:
        mode_key = version.default_mode_key()
    mode_cfg = version.get_mode(mode_key)
    if not mode_cfg:
        raise ValueError(f"Unknown mode '{mode_key}' for arena '{arena.slug}'.")

    my_sub = Submission.objects.filter(
        arena=arena,
        character=character,
        is_active=True,
        validation_status=Submission.STATUS_PASSED,
    ).first()
    if not my_sub:
        raise ValueError(f"Character '{character.name}' has no active valid submission for arena '{arena.slug}'.")

    player_count = int(mode_cfg["player_count"])
    maps = mode_cfg.get("maps") or ["default"]
    chosen_map = map_name if (map_name and map_name in maps) else random.choice(maps)
    chosen_seed = int(seed) if seed is not None else random.randint(1, 999999)

    seat_specs = [
        {
            "name": character.name,
            "code": my_sub.code,
            "language": my_sub.language,
            "voxel_slug": character.voxel_asset.slug,
            "color": character.accent_color,
            "character": character,
            "submission": my_sub,
        }
    ]

    if player_count > 1:
        pool = list(
            Submission.objects.filter(
                arena=arena,
                is_active=True,
                validation_status=Submission.STATUS_PASSED,
            )
            .exclude(character=character)
            .select_related("character", "character__voxel_asset")
        )
        if len(pool) < player_count - 1:
            raise ValueError(
                f"Not enough player opponents in '{arena.slug}' for mode '{mode_key}' "
                f"(need {player_count - 1}, found {len(pool)})."
            )
        opponents = random.sample(pool, player_count - 1)
        for opp in opponents:
            seat_specs.append(
                {
                    "name": opp.character.name,
                    "code": opp.code,
                    "language": opp.language,
                    "voxel_slug": opp.character.voxel_asset.slug,
                    "color": opp.character.accent_color,
                    "character": opp.character,
                    "submission": opp,
                }
            )
        random.shuffle(seat_specs)

    match = execute_and_persist_match(
        arena=arena,
        version=version,
        track=Match.TRACK_PLAYER,
        mode_key=mode_key,
        map_name=chosen_map,
        seed=chosen_seed,
        seat_specs=seat_specs,
        created_by=triggered_by,
        record_replay=True,
    )
    recompute_leaderboard(arena, LeaderboardSnapshot.TRACK_PLAYER)
    return match


def run_challenge_official_benchmark(
    *,
    arena: Arena,
    character: AICharacter,
    benchmark_entry: BenchmarkEntry,
    mode_key: Optional[str] = None,
    map_name: Optional[str] = None,
    seed: Optional[int] = None,
    triggered_by=None,
) -> Match:
    """Player challenges an Admin Benchmark entry for fun/practice.
    Produces a saved 3D replay, and intentionally does NOT count toward Player or Admin Leaderboards!
    """
    version = arena.active_version
    if not version:
        raise ValueError("Arena has no active published version.")
    if benchmark_entry.arena_id != arena.pk or benchmark_entry.status != BenchmarkEntry.STATUS_ACTIVE:
        raise ValueError("Selected benchmark entry is not active in this arena.")

    my_sub = Submission.objects.filter(
        arena=arena,
        character=character,
        is_active=True,
        validation_status=Submission.STATUS_PASSED,
    ).first()
    if not my_sub:
        raise ValueError(f"Character '{character.name}' has no active submission for '{arena.slug}'.")

    if not mode_key:
        mode_key = version.default_mode_key()
    mode_cfg = version.get_mode(mode_key)
    if not mode_cfg:
        raise ValueError(f"Unknown mode '{mode_key}'.")

    player_count = int(mode_cfg["player_count"])
    maps = mode_cfg.get("maps") or ["default"]
    chosen_map = map_name if (map_name and map_name in maps) else random.choice(maps)
    chosen_seed = int(seed) if seed is not None else random.randint(1, 999999)

    seat_specs = [
        {
            "name": character.name,
            "code": my_sub.code,
            "language": my_sub.language,
            "voxel_slug": character.voxel_asset.slug,
            "color": character.accent_color,
            "character": character,
            "submission": my_sub,
        },
        {
            "name": f"[官模] {benchmark_entry.label}",
            "code": benchmark_entry.code,
            "language": benchmark_entry.language,
            "voxel_slug": benchmark_entry.voxel_asset.slug,
            "color": benchmark_entry.accent_color,
            "benchmark_entry": benchmark_entry,
        },
    ]

    if player_count == 1:
        seat_specs = seat_specs[:1]
    elif player_count > 2:
        others = list(
            BenchmarkEntry.objects.filter(arena=arena, status=BenchmarkEntry.STATUS_ACTIVE)
            .exclude(pk=benchmark_entry.pk)
            .select_related("voxel_asset")
        )
        while len(seat_specs) < player_count:
            fill = others[(len(seat_specs) - 2) % len(others)] if others else benchmark_entry
            seat_specs.append(
                {
                    "name": f"[官模] {fill.label}",
                    "code": fill.code,
                    "language": fill.language,
                    "voxel_slug": fill.voxel_asset.slug,
                    "color": fill.accent_color,
                    "benchmark_entry": fill,
                }
            )

    return execute_and_persist_match(
        arena=arena,
        version=version,
        track=Match.TRACK_CHALLENGE,
        mode_key=mode_key,
        map_name=chosen_map,
        seed=chosen_seed,
        seat_specs=seat_specs,
        created_by=triggered_by,
        record_replay=True,
    )


def _build_balanced_pods(entries: List[BenchmarkEntry], pod_size: int) -> List[List[BenchmarkEntry]]:
    """Build globally balanced pods of size `pod_size` where every entry appears equally often
    and pairwise co-occurrence is balanced as evenly as possible.
    """
    n = len(entries)
    if n < pod_size:
        return []
    if n == pod_size:
        return [list(entries)]

    all_combos = list(itertools.combinations(entries, pod_size))
    # If total combinations is small (e.g. N=5 -> 5 pods, N=6 -> 15 pods), use exact all-combinations for perfect symmetry!
    if len(all_combos) <= 15:
        return [list(c) for c in all_combos]

    # For larger N (7+), greedily choose balanced pods so every entry appears >= 2 times and pair overlap is minimized
    target_pods = max(n, (n * 2 + pod_size - 1) // pod_size)
    target_pods = min(target_pods, 16)
    appear = {e.pk: 0 for e in entries}
    pair_cnt: Dict[tuple, int] = {}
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


def run_full_benchmark_tournament(
    arena: Arena,
    *,
    triggered_by=None,
    mode_keys: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Run a clean, symmetric Full-Roster Admin Benchmark Tournament across ALL active entries.

    - Excludes any previous `admin_benchmark` matches for this arena so the leaderboard reflects
      one unified, uncontaminated, balanced evaluation of the exact current roster.
    - Runs every mode defined in `benchmark_policy` (1v1 full round-robin swap-seats,
      4P FFA globally balanced pods with seat rotations, solo deterministic suites, etc.).
    """
    version = arena.active_version
    if not version:
        raise ValueError("Arena has no active published version.")

    active_entries = list(
        BenchmarkEntry.objects.filter(arena=arena, status=BenchmarkEntry.STATUS_ACTIVE)
        .select_related("voxel_asset")
        .order_by("pk")
    )
    if not active_entries:
        raise ValueError("当前没有已交卷的参评模型，请先发券让 AI 提交代码或手动提交。")

    policy = (version.manifest or {}).get("benchmark_policy") or {}
    mode_policies = policy.get("modes") or {}
    if not mode_policies:
        first_mode = version.manifest.get("modes", [{}])[0]
        mkey = first_mode.get("key", "default")
        pc = int(first_mode.get("player_count", 1))
        mode_policies = {
            mkey: {
                "pairing": "solo_suite" if pc == 1 else ("round_robin_swap_seats" if pc == 2 else "balanced_pods_seat_rotated"),
                "maps": (first_mode.get("maps") or ["default"])[:1],
                "seeds": [101],
                "rotations": min(pc, 4),
            }
        }

    def _to_spec(be: BenchmarkEntry) -> Dict[str, Any]:
        return {
            "name": be.label,
            "code": be.code,
            "language": be.language,
            "voxel_slug": be.voxel_asset.slug,
            "color": be.accent_color,
            "benchmark_entry": be,
        }

    schedule: List[Dict[str, Any]] = []
    skipped_modes: Dict[str, str] = {}

    for mkey, mp in mode_policies.items():
        if mode_keys and mkey not in mode_keys:
            continue
        mode_cfg = version.get_mode(mkey)
        if not mode_cfg:
            continue
        pc = int(mode_cfg["player_count"])
        pairing = mp.get("pairing", "solo_suite" if pc == 1 else "round_robin_swap_seats")
        maps = mp.get("maps") or (mode_cfg.get("maps") or ["default"])[:1]
        seeds = mp.get("seeds") or [101]

        if pairing == "solo_suite" or pc == 1:
            for entry in active_entries:
                for mname in maps:
                    for sd in seeds:
                        schedule.append({"mode_key": mkey, "map_name": mname, "seed": sd, "seats": [entry]})
        elif pairing == "round_robin_swap_seats" and pc == 2:
            if len(active_entries) < 2:
                skipped_modes[mkey] = f"需要至少 2 个已交卷模型（当前 {len(active_entries)} 个）"
                continue
            for a, b in itertools.combinations(active_entries, 2):
                for mname in maps:
                    for sd in seeds:
                        schedule.append({"mode_key": mkey, "map_name": mname, "seed": sd, "seats": [a, b]})
                        schedule.append({"mode_key": mkey, "map_name": mname, "seed": sd, "seats": [b, a]})
        elif pairing == "balanced_pods_seat_rotated" and pc >= 3:
            if len(active_entries) < pc:
                skipped_modes[mkey] = f"需要至少 {pc} 个已交卷模型（当前 {len(active_entries)} 个）"
                continue
            rotations = min(pc, int(mp.get("rotations", pc)))
            pods = _build_balanced_pods(active_entries, pc)
            for pod in pods:
                for mname in maps:
                    for sd in seeds:
                        for rot in range(rotations):
                            rotated = pod[rot:] + pod[:rot]
                            schedule.append({"mode_key": mkey, "map_name": mname, "seed": sd, "seats": rotated})

    if not schedule:
        detail = "; ".join(f"{k}: {v}" for k, v in skipped_modes.items())
        raise ValueError(f"参评模型数量不足，尚无法开赛（{detail or '请至少提交 2 个模型'}）。")

    # Supersede previous admin_benchmark matches cleanly before running the new full-roster tournament
    superseded_qs = Match.objects.filter(
        arena=arena,
        track=Match.TRACK_BENCHMARK,
        is_excluded=False,
    )
    if mode_keys:
        superseded_qs = superseded_qs.filter(mode_key__in=mode_keys)
    superseded_count = superseded_qs.update(
        is_excluded=True,
        excluded_reason="Superseded by new full-roster benchmark tournament",
    )

    completed = 0
    failed = 0
    per_entry_counts = {e.pk: 0 for e in active_entries}
    per_mode_counts: Dict[str, int] = {}

    for item in schedule:
        try:
            execute_and_persist_match(
                arena=arena,
                version=version,
                track=Match.TRACK_BENCHMARK,
                mode_key=item["mode_key"],
                map_name=item["map_name"],
                seed=item["seed"],
                seat_specs=[_to_spec(be) for be in item["seats"]],
                created_by=triggered_by,
                record_replay=True,
            )
            completed += 1
            per_mode_counts[item["mode_key"]] = per_mode_counts.get(item["mode_key"], 0) + 1
            for be in item["seats"]:
                per_entry_counts[be.pk] = per_entry_counts.get(be.pk, 0) + 1
        except Exception:
            failed += 1

    for e in active_entries:
        e.suite_progress = {
            "status": "completed",
            "total": per_entry_counts[e.pk],
            "completed": per_entry_counts[e.pk],
            "failed": 0,
            "tournament_total": len(schedule),
        }
        e.save(update_fields=["suite_progress"])

    recompute_leaderboard(arena, LeaderboardSnapshot.TRACK_ADMIN)
    return {
        "arena_slug": arena.slug,
        "roster_size": len(active_entries),
        "total_matches": len(schedule),
        "completed": completed,
        "failed": failed,
        "superseded_matches": superseded_count,
        "per_mode_counts": per_mode_counts,
        "skipped_modes": skipped_modes,
    }


def delete_benchmark_entry_and_recompute(entry: BenchmarkEntry, admin_user, reason: str = "") -> Dict[str, Any]:
    """Soft-delete an Admin BenchmarkEntry (active or pending), invalidate any ticket, exclude all its matches, and recompute Admin Leaderboard cleanly."""
    with transaction.atomic():
        entry.status = BenchmarkEntry.STATUS_DELETED
        entry.ticket_hash = ""
        entry.deleted_at = timezone.now()
        entry.deleted_by = admin_user
        entry.delete_reason = (reason or "Deleted by admin for rerun")[:240]
        entry.save(update_fields=["status", "ticket_hash", "deleted_at", "deleted_by", "delete_reason"])

        affected_qs = Match.objects.filter(
            arena=entry.arena,
            track=Match.TRACK_BENCHMARK,
            participants__benchmark_entry=entry,
            is_excluded=False,
        ).distinct()
        excluded_count = affected_qs.update(
            is_excluded=True,
            excluded_reason=f"BenchmarkEntry #{entry.pk} ({entry.label}) deleted for rerun",
        )

    recompute_leaderboard(entry.arena, LeaderboardSnapshot.TRACK_ADMIN)
    return {
        "deleted_entry_id": entry.pk,
        "excluded_matches": excluded_count,
        "leaderboard_recomputed": True,
    }
