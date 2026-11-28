from django.db import transaction
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.characters.models import AICharacter
from apps.matches.models import BenchmarkEntry, LeaderboardSnapshot, Match
from apps.matches.player_eval import cancel_active_evals_for_character
from apps.matches.services import recompute_leaderboard
from apps.matches.tournament import normalize_mode_scenarios
from engine.runner import run_arena_match, save_replay_gz
from engine.sandbox import validate_submission_artifact

from .models import Arena, Submission


def serialize_arena_summary(arena: Arena):
    ver = arena.active_version
    manifest = ver.manifest if ver else {}
    active_players = Submission.objects.filter(arena=arena, is_active=True, validation_status=Submission.STATUS_PASSED).count()
    active_benchmarks = BenchmarkEntry.objects.filter(arena=arena, status=BenchmarkEntry.STATUS_ACTIVE).count()
    match_count = Match.objects.filter(arena=arena, status=Match.STATUS_COMPLETED, is_excluded=False).exclude(track=Match.TRACK_DRY_RUN).count()
    return {
        "id": arena.pk,
        "slug": arena.slug,
        "name": arena.name,
        "summary": arena.summary,
        "category": arena.category,
        "is_builtin": arena.is_builtin,
        "status": arena.status,
        "version_id": ver.pk if ver else None,
        "version_number": ver.version_number if ver else None,
        "interaction_model": manifest.get("interaction_model", "realtime_tick"),
        "submission_format": manifest.get("submission_format", "python_single_file"),
        "accepted_languages": manifest.get("accepted_languages", []),
        "bundle_schema": manifest.get("bundle_schema", {}),
        "has_native_engine": bool(manifest.get("native_engine")),
        "avatar_mode": manifest.get("avatar_mode", "voxel"),
        "modes": [
            {
                "key": m["key"],
                "label": m.get("label", m["key"]),
                "player_count": m["player_count"],
                "rating_engine": m.get("rating_engine", "elo"),
                "player_rating_engine": m.get("player_rating_engine", m.get("rating_engine", "elo")),
                "higher_is_better": m.get("higher_is_better"),
                "scenario_label": m.get("scenario_label", "地图 / 关卡"),
                "maps": [s["key"] for s in normalize_mode_scenarios(m)],
                "scenarios": normalize_mode_scenarios(m),
                "leaderboard_schema": m.get("leaderboard_schema", {}),
            }
            for m in manifest.get("modes", [])
        ],
        "leaderboard_schema": manifest.get("leaderboard_schema", {}),
        "benchmark_policy": manifest.get("benchmark_policy", {}),
        "player_policy": manifest.get("player_policy", {}),
        "overall_ranking": manifest.get("overall_ranking", {}),
        "limits": manifest.get("limits", {}),
        "counts": {
            "player_submissions": active_players,
            "admin_benchmarks": active_benchmarks,
            "matches": match_count,
        },
        "created_at": arena.created_at.isoformat(),
    }


class ArenaListView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        arenas = Arena.objects.filter(status=Arena.STATUS_PUBLISHED, active_version__isnull=False).select_related("active_version")
        return Response(
            {
                "arenas": [serialize_arena_summary(a) for a in arenas],
                "_next": {
                    "read_arena_brief": "GET /api/v1/arenas/<slug>/brief",
                    "view_leaderboard": "GET /api/v1/arenas/<slug>/leaderboard?track=player|admin",
                },
            }
        )


class ArenaDetailView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request, slug: str):
        try:
            arena = Arena.objects.select_related("active_version").get(slug=slug, status=Arena.STATUS_PUBLISHED)
        except Arena.DoesNotExist:
            return Response({"error": "Arena not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(
            {
                "arena": serialize_arena_summary(arena),
                "_next": {
                    "read_rules_brief": f"GET /api/v1/arenas/{slug}/brief",
                    "get_starter_template": f"GET /api/v1/arenas/{slug}/starter",
                    "leaderboard": f"GET /api/v1/arenas/{slug}/leaderboard?track=player",
                },
            }
        )


class ArenaBriefView(APIView):
    """Progressive Disclosure Level 2: Full rules, I/O contract, and limits for ONE arena."""
    permission_classes = [permissions.AllowAny]

    def get(self, request, slug: str):
        try:
            arena = Arena.objects.select_related("active_version").get(slug=slug, status=Arena.STATUS_PUBLISHED)
        except Arena.DoesNotExist:
            return Response({"error": "Arena not found."}, status=status.HTTP_404_NOT_FOUND)
        ver = arena.active_version
        return Response(
            {
                "arena_slug": arena.slug,
                "name": arena.name,
                "version_number": ver.version_number,
                "interaction_model": ver.manifest.get("interaction_model"),
                "submission_format": ver.manifest.get("submission_format"),
                "limits": ver.manifest.get("limits", {}),
                "modes": ver.manifest.get("modes", []),
                "brief_md": ver.brief_md,
                "_next": {
                    "fetch_starter_template": f"GET /api/v1/arenas/{slug}/starter",
                    "test_without_ranking": f"POST /api/v1/arenas/{slug}/dry-run",
                    "submit_strategy": f"POST /api/v1/arenas/{slug}/submissions",
                },
            }
        )


class ArenaStarterView(APIView):
    """Progressive Disclosure Level 3: Runnable starter template."""
    permission_classes = [permissions.AllowAny]

    def get(self, request, slug: str):
        try:
            arena = Arena.objects.select_related("active_version").get(slug=slug, status=Arena.STATUS_PUBLISHED)
        except Arena.DoesNotExist:
            return Response({"error": "Arena not found."}, status=status.HTTP_404_NOT_FOUND)
        ver = arena.active_version
        return Response(
            {
                "arena_slug": arena.slug,
                "version_number": ver.version_number,
                "submission_format": ver.manifest.get("submission_format", "python_single_file"),
                "starter_code": ver.starter_code,
                "_next": {
                    "dry_run_test": f"POST /api/v1/arenas/{slug}/dry-run with {{code, mode_key?}}",
                    "submit": f"POST /api/v1/arenas/{slug}/submissions with {{character_slug, code}}",
                },
            }
        )


class ArenaDryRunView(APIView):
    """Run 1 sandboxed test match without affecting rankings; returns full diagnostics for AI iteration."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, slug: str):
        try:
            arena = Arena.objects.select_related("active_version").get(slug=slug, status=Arena.STATUS_PUBLISHED)
        except Arena.DoesNotExist:
            return Response({"error": "Arena not found."}, status=status.HTTP_404_NOT_FOUND)

        ver = arena.active_version
        raw_payload = request.data.get("files") if request.data.get("files") is not None else (request.data.get("code") or "")
        req_lang = (request.data.get("language") or "").strip()
        mode_key = request.data.get("mode_key") or ver.default_mode_key()
        mode_cfg = ver.get_mode(mode_key)
        if not mode_cfg:
            return Response({"error": f"Unknown mode '{mode_key}'."}, status=status.HTTP_400_BAD_REQUEST)

        ok, errs, norm_code, resolved_lang = validate_submission_artifact(
            raw_payload, manifest=ver.manifest, language=req_lang
        )
        if not ok:
            return Response({"passed": False, "stage": "static_validation", "errors": errs}, status=status.HTTP_400_BAD_REQUEST)

        pc = int(mode_cfg["player_count"])
        maps = [s["key"] for s in normalize_mode_scenarios(mode_cfg)]
        map_name = request.data.get("map_name") if request.data.get("map_name") in maps else maps[0]
        seed = int(request.data.get("seed", 101))

        smoke_items = list((ver.smoke_bots or {}).items()) or [("baseline", ver.starter_code)]
        voxel_slug = request.data.get("voxel_slug") or "deepseek"

        participants = [
            {
                "seat": 0,
                "name": "YourBot (DryRun)",
                "code": norm_code,
                "language": resolved_lang,
                "voxel_slug": voxel_slug,
                "color": "#0F62FE",
            }
        ]
        opp_voxels = ["opus", "gemini", "qwen", "kimi", "grok", "sol", "fable"]
        opp_colors = ["#E11D48", "#16A34A", "#D97706", "#7C3AED", "#0891B2", "#DB2777", "#4F46E5"]
        for s in range(1, pc):
            bname, bcode = smoke_items[(s - 1) % len(smoke_items)]
            _, _, norm_b, lang_b = validate_submission_artifact(bcode, manifest=ver.manifest)
            participants.append(
                {
                    "seat": s,
                    "name": f"Baseline:{bname}",
                    "code": norm_b or bcode,
                    "language": lang_b,
                    "voxel_slug": opp_voxels[(s - 1) % len(opp_voxels)],
                    "color": opp_colors[(s - 1) % len(opp_colors)],
                }
            )

        out = run_arena_match(
            manifest=ver.manifest,
            mode_key=mode_key,
            map_name=map_name,
            seed=seed,
            participants=participants,
            builtin_referee_path=ver.builtin_referee_path,
            referee_code=ver.referee_code,
            package_files=ver.package_files or {},
            compiled_engine_path=ver.compiled_engine_dir or "",
            record_replay=True,
        )
        my_diag = out["diagnostics"][0]
        passed = not my_diag["crashed"]

        return Response(
            {
                "passed": passed,
                "mode_key": mode_key,
                "map_name": map_name,
                "seed": seed,
                "elapsed_ms": out["elapsed_ms"],
                "your_seat": 0,
                "your_rank": out["result"]["ranks"][0] if out["result"].get("ranks") else None,
                "your_score": out["result"]["scores"][0] if out["result"].get("scores") else None,
                "summary": out["result"].get("summary", ""),
                "diagnostics": my_diag,
                "result": out["result"],
                "_next": {
                    "submit_when_ready": f"POST /api/v1/arenas/{slug}/submissions",
                },
            }
        )


class SubmissionListCreateView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, slug: str):
        subs = (
            Submission.objects.filter(arena__slug=slug, character__owner=request.user)
            .select_related("character", "arena_version")
            .order_by("-created_at")[:50]
        )
        return Response(
            {
                "submissions": [
                    {
                        "id": s.pk,
                        "character_slug": s.character.slug,
                        "character_name": s.character.name,
                        "arena_version": s.arena_version.version_number,
                        "version_number": s.version_number,
                        "code_bytes": s.code_bytes,
                        "code_hash": s.code_hash[:12],
                        "notes": s.notes,
                        "is_active": s.is_active,
                        "validation_status": s.validation_status,
                        "created_at": s.created_at.isoformat(),
                    }
                    for s in subs
                ]
            }
        )

    def post(self, request, slug: str):
        try:
            arena = Arena.objects.select_related("active_version").get(slug=slug, status=Arena.STATUS_PUBLISHED)
        except Arena.DoesNotExist:
            return Response({"error": "Arena not found."}, status=status.HTTP_404_NOT_FOUND)

        ver = arena.active_version
        char_slug = (request.data.get("character_slug") or "").strip()
        try:
            character = AICharacter.objects.get(slug=char_slug, owner=request.user)
        except AICharacter.DoesNotExist:
            return Response(
                {"error": f"Character '{char_slug}' not found under your account. Create one via POST /api/v1/characters."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        raw_payload = request.data.get("files") if request.data.get("files") is not None else (request.data.get("code") or "")
        req_lang = (request.data.get("language") or "").strip()
        ok, errs, norm_code, resolved_lang = validate_submission_artifact(
            raw_payload, manifest=ver.manifest, language=req_lang
        )
        if not ok:
            return Response(
                {"error": "Submission failed security/format validation.", "details": errs},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Quick 1-match smoke verification against baseline before accepting
        smoke_items = list((ver.smoke_bots or {}).items()) or [("baseline", ver.starter_code)]
        first_mode = ver.manifest["modes"][0]
        pc = int(first_mode["player_count"])
        map_name = normalize_mode_scenarios(first_mode)[0]["key"]
        parts = [
            {
                "seat": 0,
                "name": character.name,
                "code": norm_code,
                "language": resolved_lang,
                "voxel_slug": character.voxel_asset.slug,
                "color": character.accent_color,
            }
        ]
        for s in range(1, pc):
            bn, bc = smoke_items[(s - 1) % len(smoke_items)]
            _, _, norm_b, lang_b = validate_submission_artifact(bc, manifest=ver.manifest)
            parts.append({"seat": s, "name": bn, "code": norm_b or bc, "language": lang_b, "voxel_slug": "opus", "color": "#E11D48"})

        smoke_out = run_arena_match(
            manifest=ver.manifest,
            mode_key=first_mode["key"],
            map_name=map_name,
            seed=7,
            participants=parts,
            builtin_referee_path=ver.builtin_referee_path,
            referee_code=ver.referee_code,
            package_files=ver.package_files or {},
            compiled_engine_path=ver.compiled_engine_dir or "",
            record_replay=False,
        )
        my_diag = smoke_out["diagnostics"][0]
        if my_diag["crashed"]:
            return Response(
                {
                    "error": "Submission crashed during pre-submission smoke check.",
                    "diagnostics": my_diag,
                    "hint": "Use POST /api/v1/arenas/{slug}/dry-run to debug.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Cancel any in-flight evaluation of the older version & clear stale version's ranked matches immediately!
        cancel_active_evals_for_character(character, arena=arena)
        with transaction.atomic():
            prev_ver = Submission.objects.filter(character=character, arena=arena).count()
            Submission.objects.filter(character=character, arena=arena, is_active=True).update(is_active=False)
            sub = Submission.objects.create(
                character=character,
                arena=arena,
                arena_version=ver,
                version_number=prev_ver + 1,
                language=resolved_lang,
                code=norm_code,
                notes=(request.data.get("notes") or "").strip()[:240],
                is_active=True,
                validation_status=Submission.STATUS_PASSED,
                validation_report={"passed": True, "language": resolved_lang, "smoke_elapsed_ms": smoke_out["elapsed_ms"], "timeouts": my_diag["timeouts"]},
            )
            cleared_matches = (
                Match.objects.filter(
                    arena=arena,
                    track=Match.TRACK_PLAYER,
                    participants__character=character,
                    is_excluded=False,
                )
                .distinct()
                .update(
                    is_excluded=True,
                    excluded_reason=f"Superseded by submission v{sub.version_number}",
                )
            )

        recompute_leaderboard(arena, LeaderboardSnapshot.TRACK_PLAYER)
        return Response(
            {
                "submission": {
                    "id": sub.pk,
                    "character_slug": character.slug,
                    "arena_slug": arena.slug,
                    "version_number": sub.version_number,
                    "language": sub.language,
                    "code_bytes": sub.code_bytes,
                    "code_hash": sub.code_hash[:12],
                    "validation_status": sub.validation_status,
                },
                "cleared_previous_matches": cleared_matches,
                "_next": {
                    "run_player_evaluation": f"POST /api/v1/arenas/{slug}/player-eval with {{character_slug: '{character.slug}'}}",
                    "challenge_official_model": f"POST /api/v1/arenas/{slug}/matches/challenge-benchmark",
                    "view_leaderboard": f"GET /api/v1/arenas/{slug}/leaderboard?track=player",
                },
            },
            status=status.HTTP_201_CREATED,
        )
