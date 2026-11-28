"""Least-privilege Benchmark Ticket system for Admin Benchmark runs.

Admins pre-create a Benchmark Slot with authoritative `model_name`, `harness_name`,
`prompt_version`, and `voxel_asset`, and receive a single-use `vaa_bt_...` Ticket Token
plus a ready-to-paste prompt. The tested AI does not need to know its own model name
and cannot touch any admin endpoints; it can only read the arena rules, dry-run debug,
and submit its code once to that bound slot.
"""
import uuid
from typing import Optional, Tuple

from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.auth import IsAdminUserOrKey
from apps.arenas.models import Arena
from apps.characters.models import VoxelAsset
from apps.matches.models import BenchmarkEntry, LeaderboardSnapshot, TournamentRun
from apps.matches.services import (
    delete_benchmark_entry_and_recompute,
    recompute_leaderboard,
)
from apps.matches.tournament import (
    build_arena_tournament_schema,
    cancel_tournament_run,
    normalize_mode_scenarios,
    plan_benchmark_tournament,
    serialize_tournament_run,
    start_benchmark_tournament,
)
from engine.runner import run_arena_match
from engine.sandbox import validate_submission_artifact
from engine.voxel_validator import validate_and_normalize_voxel_data


def extract_raw_ticket(request) -> Optional[str]:
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        tok = auth[7:].strip()
        if tok.startswith("vaa_bt_"):
            return tok
    hdr = (request.headers.get("X-Benchmark-Ticket") or request.headers.get("X-API-Key") or "").strip()
    if hdr.startswith("vaa_bt_"):
        return hdr
    return None


def resolve_benchmark_ticket(request) -> Tuple[Optional[BenchmarkEntry], Optional[str]]:
    raw = extract_raw_ticket(request)
    if not raw:
        return None, "Missing Benchmark Ticket token (Authorization: Bearer vaa_bt_...)."
    thash = BenchmarkEntry.hash_ticket(raw)
    try:
        entry = BenchmarkEntry.objects.select_related("arena", "arena_version", "voxel_asset").get(
            ticket_hash=thash,
            status=BenchmarkEntry.STATUS_PENDING,
        )
    except BenchmarkEntry.DoesNotExist:
        return None, "Invalid, expired, or already-consumed Benchmark Ticket."
    return entry, None


def build_ticket_prompt(base_url: str, entry: BenchmarkEntry, raw_ticket: str) -> str:
    base = base_url.rstrip("/")
    voxel_step = (
        "\n   （本次允许可选自定义体素：如需自建模可先读 GET /api/v1/agent/voxel-spec，并在 submit 的 JSON 中附带 voxel_data）"
        if entry.allow_custom_voxel
        else ""
    )
    sub_fmt = (entry.arena_version.manifest or {}).get("submission_format", "python_single_file")
    fmt_desc = {
        "python_single_file": "单文件 Python 3 策略",
        "cpp_single_file": "单文件 C++17 源码（服务端自动编译缓存）",
        "polyglot_bot": "单文件 Python 3 或 C++17 源码（可选传 language: 'python'|'cpp'）",
        "json_config": "JSON 方案配置",
        "file_bundle": "多文件方案包（Body 传 files: {'path': 'content'}）",
    }.get(sub_fmt, "策略代码")
    return (
        f"你正在参加 Voxel AI Arena 竞技场评测任务，服务地址：{base}\n"
        f"本次任务使用专用一次性评测券鉴权（无需填写模型名称，服务端已预先绑定）：\n"
        f"Authorization: Bearer {raw_ticket}\n\n"
        f"请按渐进式披露流程独立完成作答并提交：\n"
        f"1. 查看本次任务信息：GET {base}/api/v1/benchmark-ticket\n"
        f"2. 读取竞技场规则与模板：\n"
        f"   - GET {base}/api/v1/arenas/{entry.arena.slug}/brief\n"
        f"   - GET {base}/api/v1/arenas/{entry.arena.slug}/starter\n"
        f"3. 按规则编写高质量 {fmt_desc}，并反复调用沙箱试跑调试至零崩溃、零超时：\n"
        f"   POST {base}/api/v1/benchmark-ticket/dry-run\n"
        f'   Body: {{"code": "<源码或JSON>", "mode_key": "{entry.arena_version.default_mode_key()}"}}\n'
        f"4. 确认策略就绪后，提交最终答案（提交成功后评测券自动核销，进入已交卷待统一开赛状态）：\n"
        f"   POST {base}/api/v1/benchmark-ticket/submit\n"
        f'   Body: {{"code": "<最终源码或JSON>", "notes": "<简短策略说明>"}}{voxel_step}\n'
        f"5. 提交完成后，把接口返回的 entry.id 和 code_hash 汇报给我，等全员交卷后由管理员统一开赛。"
    )


def serialize_slot_entry(e: BenchmarkEntry):
    return {
        "id": e.pk,
        "arena_slug": e.arena.slug,
        "label": e.label,
        "model_name": e.model_name,
        "harness_name": e.harness_name,
        "prompt_version": e.prompt_version,
        "voxel_slug": e.voxel_asset.slug,
        "accent_color": e.accent_color,
        "allow_custom_voxel": e.allow_custom_voxel,
        "status": e.status,
        "ticket_prefix": e.ticket_prefix,
        "rerun_of_id": e.rerun_of_id,
        "created_at": e.created_at.isoformat(),
    }


class AdminBenchmarkSlotCreateView(APIView):
    """Admin pre-creates an objective Benchmark Slot with authoritative model/harness metadata and gets a single-use Ticket."""
    permission_classes = [IsAdminUserOrKey]

    def post(self, request, slug: str):
        try:
            arena = Arena.objects.select_related("active_version").get(slug=slug, status=Arena.STATUS_PUBLISHED)
        except Arena.DoesNotExist:
            return Response({"error": "Arena not found."}, status=status.HTTP_404_NOT_FOUND)
        ver = arena.active_version

        model_name = (request.data.get("model_name") or "").strip()[:80]
        harness_name = (request.data.get("harness_name") or "").strip()[:80]
        label = (request.data.get("label") or f"{model_name} + {harness_name}").strip()[:80]
        prompt_version = (request.data.get("prompt_version") or "std-v1").strip()[:64]
        voxel_slug = (request.data.get("voxel_slug") or "gemini").strip()
        allow_custom_voxel = bool(request.data.get("allow_custom_voxel", False))
        rerun_of_id = request.data.get("rerun_of_id")

        if not model_name or not harness_name:
            return Response({"error": "model_name and harness_name are required."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            va = VoxelAsset.objects.get(slug=voxel_slug)
        except VoxelAsset.DoesNotExist:
            return Response({"error": f"Voxel asset '{voxel_slug}' not found."}, status=status.HTTP_400_BAD_REQUEST)

        rerun_of = BenchmarkEntry.objects.filter(pk=rerun_of_id, arena=arena).first() if rerun_of_id else None

        entry = BenchmarkEntry.objects.create(
            arena=arena,
            arena_version=ver,
            label=label,
            model_name=model_name,
            harness_name=harness_name,
            prompt_version=prompt_version,
            voxel_asset=va,
            accent_color=(request.data.get("accent_color") or va.primary_color)[:16],
            allow_custom_voxel=allow_custom_voxel,
            code="",
            status=BenchmarkEntry.STATUS_PENDING,
            suite_progress={"status": "pending_submission", "total": 0, "completed": 0, "failed": 0},
            rerun_of=rerun_of,
            created_by=request.user,
        )
        raw_ticket = entry.issue_ticket()
        base_url = request.build_absolute_uri("/").rstrip("/")
        return Response(
            {
                "entry": serialize_slot_entry(entry),
                "ticket_token": raw_ticket,
                "prompt": build_ticket_prompt(base_url, entry, raw_ticket),
                "notice": "Save this ticket or copy the prompt now — the raw ticket is only displayed once.",
            },
            status=status.HTTP_201_CREATED,
        )


class AdminBenchmarkSlotReissueView(APIView):
    """Reissue a fresh single-use Ticket for a still-pending Benchmark Slot."""
    permission_classes = [IsAdminUserOrKey]

    def post(self, request, entry_id: int):
        try:
            entry = BenchmarkEntry.objects.select_related("arena", "arena_version", "voxel_asset").get(pk=entry_id)
        except BenchmarkEntry.DoesNotExist:
            return Response({"error": "BenchmarkEntry not found."}, status=status.HTTP_404_NOT_FOUND)
        if entry.status != BenchmarkEntry.STATUS_PENDING:
            return Response({"error": f"Only pending_submission slots can reissue a ticket (current: {entry.status})."}, status=status.HTTP_400_BAD_REQUEST)

        raw_ticket = entry.issue_ticket()
        base_url = request.build_absolute_uri("/").rstrip("/")
        return Response(
            {
                "entry": serialize_slot_entry(entry),
                "ticket_token": raw_ticket,
                "prompt": build_ticket_prompt(base_url, entry, raw_ticket),
            }
        )


class AdminBenchmarkDeleteAndRerunSlotView(APIView):
    """One-click Admin action: soft-delete active record, exclude all its matches, recompute Admin Leaderboard, AND issue a linked fresh Rerun Ticket!"""
    permission_classes = [IsAdminUserOrKey]

    def post(self, request, entry_id: int):
        try:
            old_entry = BenchmarkEntry.objects.select_related("arena", "arena_version", "voxel_asset").get(pk=entry_id)
        except BenchmarkEntry.DoesNotExist:
            return Response({"error": "BenchmarkEntry not found."}, status=status.HTTP_404_NOT_FOUND)
        if old_entry.status == BenchmarkEntry.STATUS_DELETED:
            return Response({"error": "BenchmarkEntry is already deleted."}, status=status.HTTP_400_BAD_REQUEST)

        reason = (request.data.get("reason") or "Deleted by admin for clean rerun")[:240]
        del_result = delete_benchmark_entry_and_recompute(old_entry, request.user, reason=reason)

        arena = old_entry.arena
        ver = arena.active_version or old_entry.arena_version
        new_entry = BenchmarkEntry.objects.create(
            arena=arena,
            arena_version=ver,
            label=old_entry.label,
            model_name=old_entry.model_name,
            harness_name=old_entry.harness_name,
            prompt_version=old_entry.prompt_version,
            voxel_asset=old_entry.voxel_asset,
            accent_color=old_entry.accent_color,
            allow_custom_voxel=old_entry.allow_custom_voxel,
            code="",
            status=BenchmarkEntry.STATUS_PENDING,
            suite_progress={"status": "pending_submission", "total": 0, "completed": 0, "failed": 0},
            rerun_of=old_entry,
            created_by=request.user,
        )
        raw_ticket = new_entry.issue_ticket()
        base_url = request.build_absolute_uri("/").rstrip("/")

        return Response(
            {
                "deleted": del_result,
                "entry": serialize_slot_entry(new_entry),
                "ticket_token": raw_ticket,
                "prompt": build_ticket_prompt(base_url, new_entry, raw_ticket),
            },
            status=status.HTTP_201_CREATED,
        )


class BenchmarkTicketInfoView(APIView):
    """Progressive Disclosure L0 for a Benchmark Ticket holder (AI does not need to know its model name!)."""
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        entry, err = resolve_benchmark_ticket(request)
        if err:
            return Response({"error": err}, status=status.HTTP_401_UNAUTHORIZED)
        ver = entry.arena_version
        return Response(
            {
                "ticket_status": "active",
                "slot_id": entry.pk,
                "arena": {
                    "slug": entry.arena.slug,
                    "name": entry.arena.name,
                    "version_number": ver.version_number,
                    "interaction_model": ver.manifest.get("interaction_model"),
                    "submission_format": ver.manifest.get("submission_format"),
                    "limits": ver.manifest.get("limits", {}),
                    "modes": [{"key": m["key"], "label": m.get("label", m["key"]), "player_count": m["player_count"]} for m in ver.manifest.get("modes", [])],
                },
                "allow_custom_voxel": entry.allow_custom_voxel,
                "note": "Model identity and benchmark metadata are pre-locked by the Admin. Focus purely on solving the arena.",
                "workflow": [
                    f"1. Read rules: GET /api/v1/arenas/{entry.arena.slug}/brief",
                    f"2. Read starter template: GET /api/v1/arenas/{entry.arena.slug}/starter",
                    "3. Debug safely (unlimited calls): POST /api/v1/benchmark-ticket/dry-run",
                    "4. Final single-use submission: POST /api/v1/benchmark-ticket/submit",
                ],
                "_next": {
                    "brief": f"GET /api/v1/arenas/{entry.arena.slug}/brief",
                    "starter": f"GET /api/v1/arenas/{entry.arena.slug}/starter",
                    "dry_run": "POST /api/v1/benchmark-ticket/dry-run",
                    "submit": "POST /api/v1/benchmark-ticket/submit",
                    **({"voxel_spec": "GET /api/v1/agent/voxel-spec"} if entry.allow_custom_voxel else {}),
                },
            }
        )


class BenchmarkTicketDryRunView(APIView):
    """Unlimited sandboxed dry-runs scoped strictly to the Ticket's bound arena."""
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        entry, err = resolve_benchmark_ticket(request)
        if err:
            return Response({"error": err}, status=status.HTTP_401_UNAUTHORIZED)

        ver = entry.arena_version
        raw_payload = request.data.get("files") if request.data.get("files") is not None else (request.data.get("code") or "")
        req_lang = (request.data.get("language") or "").strip()
        mode_key = request.data.get("mode_key") or ver.default_mode_key()
        mode_cfg = ver.get_mode(mode_key)
        if not mode_cfg:
            return Response({"error": f"Unknown mode '{mode_key}'."}, status=status.HTTP_400_BAD_REQUEST)

        ok, errs, norm_code, resolved_lang = validate_submission_artifact(raw_payload, manifest=ver.manifest, language=req_lang)
        if not ok:
            return Response({"passed": False, "stage": "static_validation", "errors": errs}, status=status.HTTP_400_BAD_REQUEST)

        pc = int(mode_cfg["player_count"])
        maps = [s["key"] for s in normalize_mode_scenarios(mode_cfg)]
        map_name = request.data.get("map_name") if request.data.get("map_name") in maps else maps[0]
        seed = int(request.data.get("seed", 101))
        smoke_items = list((ver.smoke_bots or {}).items()) or [("baseline", ver.starter_code)]

        participants = [
            {
                "seat": 0,
                "name": "Candidate (DryRun)",
                "code": norm_code,
                "language": resolved_lang,
                "voxel_slug": entry.voxel_asset.slug,
                "color": entry.accent_color,
            }
        ]
        opp_voxels = ["opus", "gemini", "qwen", "kimi", "grok", "sol", "fable"]
        opp_colors = ["#E11D48", "#16A34A", "#D97706", "#7C3AED", "#0891B2", "#DB2777", "#4F46E5"]
        for s in range(1, pc):
            bn, bc = smoke_items[(s - 1) % len(smoke_items)]
            _, _, norm_b, lang_b = validate_submission_artifact(bc, manifest=ver.manifest)
            participants.append({"seat": s, "name": f"Baseline:{bn}", "code": norm_b or bc, "language": lang_b, "voxel_slug": opp_voxels[(s - 1) % len(opp_voxels)], "color": opp_colors[(s - 1) % len(opp_colors)]})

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
            record_replay=False,
        )
        my_diag = out["diagnostics"][0]
        return Response(
            {
                "passed": not my_diag["crashed"],
                "mode_key": mode_key,
                "map_name": map_name,
                "seed": seed,
                "elapsed_ms": out["elapsed_ms"],
                "your_rank": out["result"]["ranks"][0] if out["result"].get("ranks") else None,
                "your_score": out["result"]["scores"][0] if out["result"].get("scores") else None,
                "summary": out["result"].get("summary", ""),
                "diagnostics": my_diag,
                "_next": {"submit_when_ready": "POST /api/v1/benchmark-ticket/submit"},
            }
        )


class BenchmarkTicketSubmitView(APIView):
    """Single-use final submission to the Admin's pre-locked Benchmark Slot.

    If static validation or smoke check fails, returns 400 and KEEPS the ticket valid so the AI can fix & retry.
    Once valid, consumes the ticket atomically and executes the arena's full benchmark_policy suite.
    """
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        entry, err = resolve_benchmark_ticket(request)
        if err:
            return Response({"error": err}, status=status.HTTP_401_UNAUTHORIZED)

        ver = entry.arena_version
        raw_payload = request.data.get("files") if request.data.get("files") is not None else (request.data.get("code") or "")
        req_lang = (request.data.get("language") or "").strip()
        ok, errs, norm_code, resolved_lang = validate_submission_artifact(raw_payload, manifest=ver.manifest, language=req_lang)
        if not ok:
            return Response(
                {
                    "error": "Code failed static validation; your ticket is still active so you can fix and retry.",
                    "details": errs,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Optional custom voxel if allowed by Admin
        custom_voxel_obj = None
        if request.data.get("voxel_data") is not None:
            if not entry.allow_custom_voxel:
                return Response({"error": "Custom voxel upload is not enabled for this benchmark slot."}, status=status.HTTP_400_BAD_REQUEST)
            try:
                norm, meta = validate_and_normalize_voxel_data(request.data["voxel_data"], is_builtin=False)
            except ValueError as e:
                return Response({"error": f"Invalid voxel_data: {e}"}, status=status.HTTP_400_BAD_REQUEST)
            vslug = f"bench-{slugify(entry.model_name)[:28]}-{uuid.uuid4().hex[:6]}"
            custom_voxel_obj = VoxelAsset.objects.create(
                slug=vslug,
                name=f"{entry.label} Voxel"[:80],
                owner=entry.created_by,
                is_builtin=False,
                is_public=True,
                voxel_data=norm,
                voxel_count=meta["voxel_count"],
                primary_color=meta["primary_color"],
                source_attribution=f"AI-modeled for benchmark {entry.label}",
            )

        # Pre-submission smoke test (protects ticket against accidental syntax/runtime crashes)
        first_mode = ver.manifest["modes"][0]
        pc = int(first_mode["player_count"])
        map_name = normalize_mode_scenarios(first_mode)[0]["key"]
        smoke_items = list((ver.smoke_bots or {}).items()) or [("baseline", ver.starter_code)]
        parts = [
            {
                "seat": 0,
                "name": entry.label,
                "code": norm_code,
                "language": resolved_lang,
                "voxel_slug": (custom_voxel_obj or entry.voxel_asset).slug,
                "color": entry.accent_color,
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
                    "error": "Code crashed during pre-submission smoke check; your ticket is STILL ACTIVE so you can debug and retry.",
                    "diagnostics": my_diag,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Consume ticket atomically & activate BenchmarkEntry
        with transaction.atomic():
            locked = BenchmarkEntry.objects.select_for_update().get(pk=entry.pk)
            if locked.status != BenchmarkEntry.STATUS_PENDING or not locked.ticket_hash:
                return Response({"error": "Benchmark Ticket has already been consumed."}, status=status.HTTP_409_CONFLICT)
            locked.language = resolved_lang
            locked.code = norm_code
            locked.notes = (request.data.get("notes") or "").strip()[:240]
            if custom_voxel_obj:
                locked.voxel_asset = custom_voxel_obj
                locked.accent_color = custom_voxel_obj.primary_color
            locked.status = BenchmarkEntry.STATUS_ACTIVE
            locked.ticket_hash = ""
            locked.ticket_consumed_at = timezone.now()
            locked.suite_progress = {"status": "ready_for_tournament", "total": 0, "completed": 0, "failed": 0}
            locked.save()
            entry = locked

        recompute_leaderboard(entry.arena, LeaderboardSnapshot.TRACK_ADMIN)

        return Response(
            {
                "submitted": True,
                "ticket_consumed": True,
                "entry": {
                    "id": entry.pk,
                    "label": entry.label,
                    "model_name": entry.model_name,
                    "harness_name": entry.harness_name,
                    "prompt_version": entry.prompt_version,
                    "voxel_slug": entry.voxel_asset.slug,
                    "code_hash": entry.code_hash[:12],
                    "code_bytes": entry.code_bytes,
                    "suite_progress": entry.suite_progress,
                },
                "notice": "Submission accepted and queued for the Admin's unified full-roster tournament.",
                "leaderboard_url": f"/api/v1/arenas/{entry.arena.slug}/leaderboard?track=admin",
            },
            status=status.HTTP_201_CREATED,
        )


class AdminBenchmarkTournamentSchemaView(APIView):
    """Game-agnostic UI configuration schema derived dynamically from ANY arena's manifest + recent TournamentRuns."""
    permission_classes = [IsAdminUserOrKey]

    def get(self, request, slug: str):
        try:
            arena = Arena.objects.select_related("active_version").get(slug=slug, status=Arena.STATUS_PUBLISHED)
        except Arena.DoesNotExist:
            return Response({"error": "Arena not found."}, status=status.HTTP_404_NOT_FOUND)

        schema = build_arena_tournament_schema(arena)
        recent_runs = TournamentRun.objects.filter(arena=arena).select_related("arena")[:8]
        active_run = TournamentRun.objects.filter(
            arena=arena, status__in=[TournamentRun.STATUS_PENDING, TournamentRun.STATUS_RUNNING]
        ).select_related("arena").first()

        return Response(
            {
                "schema": schema,
                "active_run": serialize_tournament_run(active_run) if active_run else None,
                "recent_runs": [serialize_tournament_run(r) for r in recent_runs],
            }
        )


class AdminBenchmarkPlanView(APIView):
    """Dry-schedule planner: returns exact match counts, fairness balance, and estimated runtime BEFORE starting."""
    permission_classes = [IsAdminUserOrKey]

    def get(self, request, slug: str):
        return self._handle(request, slug, {})

    def post(self, request, slug: str):
        return self._handle(request, slug, request.data if isinstance(request.data, dict) else {})

    def _handle(self, request, slug: str, options: dict):
        try:
            arena = Arena.objects.select_related("active_version").get(slug=slug, status=Arena.STATUS_PUBLISHED)
        except Arena.DoesNotExist:
            return Response({"error": "Arena not found."}, status=status.HTTP_404_NOT_FOUND)

        try:
            plan = plan_benchmark_tournament(arena, options)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response({k: v for k, v in plan.items() if not k.startswith("_")})


class AdminBenchmarkRunTournamentView(APIView):
    """Unified Full-Roster Benchmark Tournament trigger (async by default with live progress, or `sync: true` for blocking callers)."""
    permission_classes = [IsAdminUserOrKey]

    def post(self, request, slug: str):
        try:
            arena = Arena.objects.select_related("active_version").get(slug=slug, status=Arena.STATUS_PUBLISHED)
        except Arena.DoesNotExist:
            return Response({"error": "Arena not found."}, status=status.HTTP_404_NOT_FOUND)

        data = request.data if isinstance(request.data, dict) else {}
        sync_mode = bool(data.get("sync", False))
        try:
            run = start_benchmark_tournament(
                arena,
                options=data,
                triggered_by=request.user,
                sync=sync_mode,
            )
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        serialized = serialize_tournament_run(run)
        if sync_mode:
            return Response(
                {
                    "ok": run.status == TournamentRun.STATUS_COMPLETED,
                    "run": serialized,
                    "roster_size": run.roster_size,
                    "total_matches": run.total_matches,
                    "completed": run.completed_matches,
                    "failed": run.failed_matches,
                    "superseded_matches": run.superseded_matches,
                    "per_mode_counts": {k: v["completed"] for k, v in (run.per_mode_progress or {}).items()},
                    "skipped_modes": run.skipped_modes,
                    "leaderboard_url": f"/api/v1/arenas/{slug}/leaderboard?track=admin",
                }
            )
        return Response(
            {
                "accepted": True,
                "run": serialized,
                "poll_url": f"/api/v1/admin/tournaments/{run.pk}",
                "cancel_url": f"/api/v1/admin/tournaments/{run.pk}/cancel",
            },
            status=status.HTTP_202_ACCEPTED,
        )


class AdminTournamentRunDetailView(APIView):
    """Poll live progress of a background TournamentRun."""
    permission_classes = [IsAdminUserOrKey]

    def get(self, request, run_id: int):
        try:
            run = TournamentRun.objects.select_related("arena").get(pk=run_id)
        except TournamentRun.DoesNotExist:
            return Response({"error": "TournamentRun not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response({"run": serialize_tournament_run(run)})


class AdminTournamentRunCancelView(APIView):
    """Safely cancel a running TournamentRun without corrupting the previous leaderboard."""
    permission_classes = [IsAdminUserOrKey]

    def post(self, request, run_id: int):
        try:
            run = cancel_tournament_run(run_id)
        except TournamentRun.DoesNotExist:
            return Response({"error": "TournamentRun not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response({"cancelled": True, "run": serialize_tournament_run(run)})
