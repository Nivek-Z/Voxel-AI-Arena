from django.db.models import Q
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.auth import APIKeyOrTokenAuthentication, ensure_profile
from apps.accounts.avatars import avatar_url
from apps.accounts.models import APIKey
from apps.arenas.models import Arena
from apps.characters.models import AICharacter, VoxelAsset
from apps.matches.models import BenchmarkEntry, LeaderboardSnapshot, Match, PlayerEvalRun
from apps.matches.player_eval import (
    cancel_player_eval_run,
    plan_player_evaluation,
    serialize_player_eval_run,
    start_player_eval_run,
)
from apps.matches.replay_takeover import (
    TakeoverStartForm,
    TakeoverStepForm,
    start_takeover,
    takeover_options,
    user_takeover,
)
from apps.matches.services import (
    recompute_leaderboard,
    run_challenge_official_benchmark,
)
from apps.matches.ticket_views import extract_raw_ticket
from engine.runner import load_replay_gz
from engine.scoring import resolve_leaderboard_schema


def _request_access_role(request):
    """Classify caller for anti-leak replay isolation:
    - 'ticket': single-use Benchmark Ticket (`vaa_bt_...`) — NEVER allowed to inspect historical matches/replays.
    - 'player_api_key': non-admin programmatic API key — may inspect ONLY its own characters' matches/replays,
      strictly blocked from Admin Benchmark or other contestants' replays to prevent blueprint/strategy copying.
    - 'admin': staff / admin user or admin-scoped API key — unrestricted access.
    - 'browser': human web spectator or session-authenticated browser user.
    """
    if extract_raw_ticket(request):
        return "ticket"
    user = getattr(request, "user", None)
    auth = getattr(request, "auth", None)
    if user and user.is_authenticated:
        prof = ensure_profile(user)
        if isinstance(auth, APIKey):
            if prof.is_admin and auth.has_scope("admin"):
                return "admin"
            return "browser" if auth.kind == APIKey.KIND_SESSION else "player_api_key"
        if prof.is_admin:
            return "admin"
        return "browser"
    return "browser"


def _can_view_match_replay(request, m: Match):
    """Return (allowed: bool, reason: str) for reading a match's replay payload."""
    role = _request_access_role(request)
    if role == "admin":
        return True, ""
    if role == "ticket":
        return False, "Benchmark tickets cannot access match replays to prevent solution leakage."
    if role == "player_api_key":
        if m.track == Match.TRACK_BENCHMARK:
            return False, "API keys cannot access Admin Benchmark replays to prevent baseline solution leakage."
        owns_participant = m.participants.filter(character__owner=request.user).exists()
        if not owns_participant:
            return False, "API keys can only access replays for matches involving your own characters."
        return True, ""

    # Browser spectator / session user: honor optional arena manifest replay_policy
    ver = m.arena_version
    policy = ((ver.manifest or {}).get("replay_policy") if ver else None) or "public_web"
    if policy == "owner_and_admin_only":
        if not (request.user and request.user.is_authenticated):
            return False, "This arena restricts replay viewing to match participants and admins."
        if m.track == Match.TRACK_BENCHMARK or not m.participants.filter(character__owner=request.user).exists():
            return False, "This arena restricts replay viewing to match participants and admins."
    return True, ""


def serialize_match(m: Match):
    return {
        "id": m.pk,
        "arena_slug": m.arena.slug,
        "arena_name": m.arena.name,
        "arena_archived": m.arena.status == Arena.STATUS_ARCHIVED,
        "track": m.track,
        "mode_key": m.mode_key,
        "map_name": m.map_name,
        "seed": m.seed,
        "status": m.status,
        "is_excluded": m.is_excluded,
        "excluded_reason": m.excluded_reason,
        "summary": m.summary,
        "has_replay": bool(m.replay_path),
        "duration_steps": (m.result_data or {}).get("duration_steps", 0),
        "elapsed_ms": (m.result_data or {}).get("elapsed_ms", 0),
        "created_at": m.created_at.isoformat(),
        "participants": [
            {
                "seat": p.seat,
                "team": p.team,
                "display_name": p.display_name,
                "character_slug": p.character.slug if p.character else None,
                "benchmark_entry_id": p.benchmark_entry_id,
                "voxel_slug": p.voxel_slug,
                "color": p.color,
                "rank": p.rank,
                "score": p.score,
                "is_winner": p.is_winner,
                "stats": p.stats,
            }
            for p in m.participants.all()
        ],
    }


def _player_leaderboard_entries(entries):
    characters = {
        char_id: {"name": name, "avatar_url": avatar_url(revision)}
        for char_id, name, revision in AICharacter.objects.filter(
            pk__in=[row["entity_id"] for row in entries],
        ).values_list("pk", "name", "owner__avatar__revision")
    }

    def annotate_standings(view, identity):
        return {
            **view,
            "shadow_standings": [
                {**standing, **identity} if standing.get("is_player") else standing
                for standing in view.get("shadow_standings", [])
            ],
        }

    updated = []
    for row in entries:
        identity = characters.get(row["entity_id"], {"avatar_url": None})
        current = {**annotate_standings(row, identity), **identity}
        if "mode_shadows" in row:
            current["mode_shadows"] = {
                mode: annotate_standings(view, identity) for mode, view in row["mode_shadows"].items()
            }
        updated.append(current)
    return updated


class ArenaLeaderboardView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request, slug: str):
        try:
            arena = Arena.objects.select_related("active_version").get(slug=slug, status=Arena.STATUS_PUBLISHED)
        except Arena.DoesNotExist:
            return Response({"error": "Arena not found."}, status=status.HTTP_404_NOT_FOUND)

        track = request.query_params.get("track", "player")
        if track not in (LeaderboardSnapshot.TRACK_PLAYER, LeaderboardSnapshot.TRACK_ADMIN):
            return Response({"error": "track must be 'player' or 'admin'."}, status=status.HTTP_400_BAD_REQUEST)

        mode_key = request.query_params.get("mode", "overall")
        snap = LeaderboardSnapshot.objects.filter(arena=arena, track=track, mode_key=mode_key).first()
        if snap is None:
            snaps = recompute_leaderboard(arena, track)
            snap = snaps.get(mode_key) or snaps.get("overall")

        ver = arena.active_version
        manifest = ver.manifest if ver else {}
        modes = manifest.get("modes", [])
        available_modes = (
            [{"key": "overall", "label": "综合总榜"}] if len(modes) > 1 else []
        ) + [
            {"key": m["key"], "label": m.get("label", m["key"]), "player_count": m["player_count"]}
            for m in modes
        ]

        eff_mode_key = snap.mode_key if snap else mode_key
        eff_engine = snap.rating_engine if snap else "bradley_terry"
        is_overall = eff_mode_key == "overall" and len(modes) > 1
        mode_cfg = (
            ver.get_mode(modes[0]["key"]) if (ver and len(modes) == 1) else (ver.get_mode(eff_mode_key) if ver and not is_overall else None)
        )
        lb_schema = resolve_leaderboard_schema(
            manifest,
            mode_cfg,
            engine_name=eff_engine,
            track=track,
            is_overall=is_overall,
        )

        entries = snap.entries if snap else []
        if track == LeaderboardSnapshot.TRACK_PLAYER and entries:
            entries = _player_leaderboard_entries(entries)

        return Response(
            {
                "arena_slug": arena.slug,
                "track": track,
                "mode_key": eff_mode_key,
                "rating_engine": eff_engine,
                "leaderboard_schema": lb_schema,
                "match_count": snap.match_count if snap else 0,
                "updated_at": snap.updated_at.isoformat() if snap else None,
                "available_modes": available_modes,
                "benchmark_policy": (manifest.get("benchmark_policy", {}) if ver else {}),
                "player_policy": (manifest.get("player_policy", {}) if ver else {}),
                "entries": entries,
            }
        )


class ArenaBenchmarkListView(APIView):
    """Public list of active Admin Benchmark entries (and deleted history for admins)."""
    permission_classes = [permissions.AllowAny]

    def get(self, request, slug: str):
        try:
            arena = Arena.objects.get(slug=slug)
        except Arena.DoesNotExist:
            return Response({"error": "Arena not found."}, status=status.HTTP_404_NOT_FOUND)

        include_deleted = request.query_params.get("include_deleted") in ("1", "true")
        include_pending = request.query_params.get("include_pending") in ("1", "true") or include_deleted
        qs = BenchmarkEntry.objects.filter(arena=arena).select_related("voxel_asset", "deleted_by")
        if not include_deleted and not include_pending:
            qs = qs.filter(status=BenchmarkEntry.STATUS_ACTIVE)
        elif not include_deleted and include_pending:
            qs = qs.filter(status__in=[BenchmarkEntry.STATUS_ACTIVE, BenchmarkEntry.STATUS_PENDING, BenchmarkEntry.STATUS_RUNNING])

        return Response(
            {
                "arena_slug": arena.slug,
                "entries": [
                    {
                        "id": e.pk,
                        "label": e.label,
                        "model_name": e.model_name,
                        "harness_name": e.harness_name,
                        "prompt_version": e.prompt_version,
                        "voxel_slug": e.voxel_asset.slug,
                        "accent_color": e.accent_color,
                        "code_hash": e.code_hash[:12] if e.code_hash else "",
                        "code_bytes": e.code_bytes,
                        "status": e.status,
                        "allow_custom_voxel": e.allow_custom_voxel,
                        "ticket_prefix": e.ticket_prefix if e.status == BenchmarkEntry.STATUS_PENDING else "",
                        "suite_progress": e.suite_progress,
                        "rerun_of_id": e.rerun_of_id,
                        "delete_reason": e.delete_reason,
                        "deleted_at": e.deleted_at.isoformat() if e.deleted_at else None,
                        "created_at": e.created_at.isoformat(),
                    }
                    for e in qs
                ],
            }
        )


class PlayerEvalPlanView(APIView):
    """Preview exact match count, official anchors, and estimated time before launching Player Evaluation."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, slug: str):
        try:
            arena = Arena.objects.select_related("active_version").get(slug=slug, status=Arena.STATUS_PUBLISHED)
        except Arena.DoesNotExist:
            return Response({"error": "Arena not found."}, status=status.HTTP_404_NOT_FOUND)

        char_slug = (request.data.get("character_slug") or "").strip()
        try:
            ch = AICharacter.objects.select_related("voxel_asset").get(slug=char_slug, owner=request.user)
        except AICharacter.DoesNotExist:
            return Response({"error": f"Character '{char_slug}' not found under your account."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            plan = plan_player_evaluation(arena, ch, request.data)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response({k: v for k, v in plan.items() if not k.startswith("_")})


class PlayerEvalRunListCreateView(APIView):
    """Start an async (or sync) Player Anchor Evaluation Run and list recent runs for this user & arena."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, slug: str):
        runs = (
            PlayerEvalRun.objects.filter(arena__slug=slug, character__owner=request.user)
            .select_related("arena", "character", "submission")
            .order_by("-created_at")[:15]
        )
        return Response({"runs": [serialize_player_eval_run(r) for r in runs]})

    def post(self, request, slug: str):
        try:
            arena = Arena.objects.select_related("active_version").get(slug=slug, status=Arena.STATUS_PUBLISHED)
        except Arena.DoesNotExist:
            return Response({"error": "Arena not found."}, status=status.HTTP_404_NOT_FOUND)

        char_slug = (request.data.get("character_slug") or "").strip()
        try:
            ch = AICharacter.objects.select_related("voxel_asset").get(slug=char_slug, owner=request.user)
        except AICharacter.DoesNotExist:
            return Response({"error": f"Character '{char_slug}' not found under your account."}, status=status.HTTP_400_BAD_REQUEST)

        sync = bool(request.data.get("sync", False))
        try:
            run = start_player_eval_run(arena, ch, request.data, triggered_by=request.user, sync=sync)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        payload = {
            "run": serialize_player_eval_run(run),
            "poll_url": f"/api/v1/player-eval-runs/{run.pk}",
            "cancel_url": f"/api/v1/player-eval-runs/{run.pk}/cancel",
        }
        return Response(payload, status=status.HTTP_200_OK if sync else status.HTTP_202_ACCEPTED)


class PlayerEvalRunDetailView(APIView):
    """Poll live progress of a PlayerEvalRun."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, run_id: int):
        try:
            run = PlayerEvalRun.objects.select_related("arena", "character", "submission").get(pk=run_id)
        except PlayerEvalRun.DoesNotExist:
            return Response({"error": "PlayerEvalRun not found."}, status=status.HTTP_404_NOT_FOUND)
        if run.character.owner_id != request.user.pk and not request.user.is_staff:
            return Response({"error": "Permission denied."}, status=status.HTTP_403_FORBIDDEN)
        return Response({"run": serialize_player_eval_run(run)})


class PlayerEvalRunCancelView(APIView):
    """Safely cancel an in-flight PlayerEvalRun without altering the previous leaderboard score."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, run_id: int):
        try:
            run = PlayerEvalRun.objects.select_related("arena", "character", "submission").get(pk=run_id)
        except PlayerEvalRun.DoesNotExist:
            return Response({"error": "PlayerEvalRun not found."}, status=status.HTTP_404_NOT_FOUND)
        if run.character.owner_id != request.user.pk and not request.user.is_staff:
            return Response({"error": "Permission denied."}, status=status.HTTP_403_FORBIDDEN)
        run = cancel_player_eval_run(run_id)
        return Response({"run": serialize_player_eval_run(run), "notice": "已请求取消，原玩家榜分数保持不变。"})


class ChallengeBenchmarkView(APIView):
    """Player challenges an official Admin Benchmark model (unranked entertainment, never affects either board)."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, slug: str):
        try:
            arena = Arena.objects.select_related("active_version").get(slug=slug, status=Arena.STATUS_PUBLISHED)
        except Arena.DoesNotExist:
            return Response({"error": "Arena not found."}, status=status.HTTP_404_NOT_FOUND)

        char_slug = (request.data.get("character_slug") or "").strip()
        entry_id = request.data.get("benchmark_entry_id")
        try:
            ch = AICharacter.objects.select_related("voxel_asset").get(slug=char_slug, owner=request.user)
        except AICharacter.DoesNotExist:
            return Response({"error": f"Character '{char_slug}' not found under your account."}, status=status.HTTP_400_BAD_REQUEST)

        if entry_id:
            try:
                be = BenchmarkEntry.objects.select_related("voxel_asset").get(pk=entry_id, arena=arena, status=BenchmarkEntry.STATUS_ACTIVE)
            except BenchmarkEntry.DoesNotExist:
                return Response({"error": "Benchmark entry not found."}, status=status.HTTP_404_NOT_FOUND)
        else:
            be = BenchmarkEntry.objects.select_related("voxel_asset").filter(arena=arena, status=BenchmarkEntry.STATUS_ACTIVE).first()
            if not be:
                return Response({"error": "No active Admin Benchmark entries in this arena yet."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            match = run_challenge_official_benchmark(
                arena=arena,
                character=ch,
                benchmark_entry=be,
                mode_key=request.data.get("mode_key") or None,
                map_name=request.data.get("map_name") or None,
                seed=request.data.get("seed"),
                triggered_by=request.user,
            )
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        match = Match.objects.prefetch_related("participants__character").get(pk=match.pk)
        return Response(
            {
                "match": serialize_match(match),
                "ranked": False,
                "notice": "Challenge matches are for fun & benchmarking your bot; they do not affect Player or Admin leaderboards.",
                "replay_url": f"/api/v1/matches/{match.pk}/replay",
            },
            status=status.HTTP_201_CREATED,
        )


class MatchListView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        role = _request_access_role(request)
        if role == "ticket":
            return Response(
                {"error": "Benchmark tickets cannot browse historical matches to prevent solution leakage."},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            limit = min(100, max(1, int(request.query_params.get("limit", 30))))
        except ValueError:
            return Response({"error": "limit must be an integer."}, status=status.HTTP_400_BAD_REQUEST)

        qs = (
            Match.objects.select_related("arena").prefetch_related("participants__character")
            .exclude(track=Match.TRACK_DRY_RUN).exclude(arena__status=Arena.STATUS_ARCHIVED)
        )
        if role == "player_api_key":
            if request.query_params.get("track") == Match.TRACK_BENCHMARK:
                return Response(
                    {"error": "API keys cannot query Admin Benchmark matches to prevent solution leakage."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            qs = qs.exclude(track=Match.TRACK_BENCHMARK).filter(participants__character__owner=request.user)

        if request.query_params.get("arena"):
            qs = qs.filter(arena__slug=request.query_params["arena"])
        if request.query_params.get("track"):
            qs = qs.filter(track=request.query_params["track"])
        if request.query_params.get("mode"):
            qs = qs.filter(mode_key=request.query_params["mode"])
        if request.query_params.get("map"):
            qs = qs.filter(map_name=request.query_params["map"])
        if request.query_params.get("character"):
            qs = qs.filter(participants__character__slug=request.query_params["character"])

        # Combo filter: ALL specified characters must participate in the match
        chars_csv = (request.query_params.get("characters") or "").strip()
        if chars_csv:
            for cslug in [s.strip() for s in chars_csv.split(",") if s.strip()]:
                qs = qs.filter(participants__character__slug=cslug)

        # Combo filter: ALL specified Admin Benchmark entries must participate in the match
        benches_csv = (request.query_params.get("benchmark_entries") or "").strip()
        if benches_csv:
            for raw_id in [s.strip() for s in benches_csv.split(",") if s.strip()]:
                if raw_id.isdigit():
                    qs = qs.filter(participants__benchmark_entry_id=int(raw_id))

        # Keyword search across participant names, map name, summary
        q_text = (request.query_params.get("q") or "").strip()
        if q_text:
            qs = qs.filter(
                Q(participants__display_name__icontains=q_text)
                | Q(map_name__icontains=q_text)
                | Q(summary__icontains=q_text)
            )

        if request.query_params.get("include_excluded") not in ("1", "true"):
            qs = qs.filter(is_excluded=False)

        qs = qs.distinct()
        total = qs.count()
        return Response({"total": total, "matches": [serialize_match(m) for m in qs[:limit]]})


class MatchDetailView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request, match_id: int):
        try:
            m = Match.objects.select_related("arena", "arena_version").prefetch_related("participants__character").get(pk=match_id)
        except Match.DoesNotExist:
            return Response({"error": "Match not found."}, status=status.HTTP_404_NOT_FOUND)
        allowed, reason = _can_view_match_replay(request, m)
        if not allowed:
            return Response({"error": reason}, status=status.HTTP_403_FORBIDDEN)
        return Response({"match": serialize_match(m)})


class MatchReplayView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request, match_id: int):
        try:
            m = Match.objects.select_related("arena", "arena_version").prefetch_related("participants__character").get(pk=match_id)
        except Match.DoesNotExist:
            return Response({"error": "Match not found."}, status=status.HTTP_404_NOT_FOUND)
        allowed, reason = _can_view_match_replay(request, m)
        if not allowed:
            return Response({"error": reason}, status=status.HTTP_403_FORBIDDEN)
        if not m.replay_path:
            return Response({"error": "This match has no stored replay."}, status=status.HTTP_404_NOT_FOUND)

        replay = load_replay_gz(m.replay_path)
        # Bundle participant voxel models right inside response so 3D Theater renders in 1 round-trip
        needed_slugs = {a.get("voxel_slug", "deepseek") for a in replay.get("actors_meta", [])}
        voxels_map = {}
        for va in VoxelAsset.objects.filter(slug__in=needed_slugs):
            voxels_map[va.slug] = va.voxel_data

        return Response(
            {
                "match": serialize_match(m),
                "replay": replay,
                "voxel_models": voxels_map,
                "viewer_assets_base": f"/api/v1/arenas/versions/{m.arena_version_id}/assets/",
                "takeover": takeover_options(m, list(m.participants.all())),
            }
        )


class ReplayTakeoverStartView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, match_id):
        try:
            match = Match.objects.select_related("arena", "arena_version").get(pk=match_id)
        except Match.DoesNotExist:
            return Response({"error": "对局不存在。"}, status=status.HTTP_404_NOT_FOUND)
        allowed, reason = _can_view_match_replay(request, match)
        if not allowed:
            return Response({"error": reason}, status=status.HTTP_403_FORBIDDEN)
        form = TakeoverStartForm(data=request.data)
        form.is_valid(raise_exception=True)
        return Response(start_takeover(match, request.user, form.validated_data), status=status.HTTP_201_CREATED)


class ReplayTakeoverAuthentication(APIKeyOrTokenAuthentication):
    track_usage = False


class ReplayTakeoverView(APIView):
    authentication_classes = [ReplayTakeoverAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, session_id):
        session = user_takeover(session_id, request.user.pk)
        form = TakeoverStepForm(data=request.data)
        form.is_valid(raise_exception=True)
        return Response(session.advance(form.validated_data["step"], form.validated_data["input"]))

    def delete(self, request, session_id):
        user_takeover(session_id, request.user.pk).close()
        return Response(status=status.HTTP_204_NO_CONTENT)
