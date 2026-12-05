"""Progressive Disclosure Agent Entrypoints + Admin AI Arena Authoring & Benchmark Control."""
import textwrap

from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.auth import IsAdminUserOrKey, ensure_profile
from apps.arenas.models import Arena, ArenaVersion
from apps.characters.models import AICharacter, VoxelAsset
from apps.matches.models import BenchmarkEntry, LeaderboardSnapshot
from apps.matches.services import (
    delete_benchmark_entry_and_recompute,
    recompute_leaderboard,
)
from engine.arena_gate import validate_arena_version
from engine.runner import load_replay_gz
from engine.sandbox import is_safe_rel_path, validate_submission_artifact
from engine.voxel_validator import ALLOWED_PARTS, DEFAULT_PIVOTS, MAX_CUSTOM_JSON_BYTES, MAX_VOXELS

EXAMPLE_MINIMAL_REFEREE = textwrap.dedent(
    '''
    import math

    class ArenaReferee:
        """Minimal reference arena: 2-player King of the Hill (move toward center to score)."""
        def setup(self, mode_key, map_name, seed, participants):
            self.n = len(participants)
            self.participants = participants
            self.pos = [[-4.0 + i * 8.0, 0.0] for i in range(self.n)]
            self.scores = [0.0] * self.n
            self.t = 0
            self.max_t = 60
            return {
                "headers": [f"SEAT {i} {self.n} {seed}\\n" for i in range(self.n)],
                "world": {
                    "width": 12.0, "depth": 12.0, "cell_size": 1.0,
                    "sky_color": "#DCEEFB", "floor_color": "#94C860", "wall_color": "#D4C29A",
                    "grass_color": "#4E9A4E", "pit_color": "#4B7DA8",
                    "grid": {"nx": 12, "ny": 12, "cells": [[0]*12 for _ in range(12)], "collapse_waves": [[-1]*12 for _ in range(12)]},
                },
                "actors_meta": [
                    {"seat": i, "name": p["name"], "team": i, "color": p["color"], "voxel_slug": p["voxel_slug"]}
                    for i, p in enumerate(participants)
                ],
                "prop_defs": {},
                "tick_rate": 10,
                "theme": "meadow",
            }

        def observe(self, seat):
            parts = [str(self.t)] + [f"{self.pos[i][0]:.2f} {self.pos[i][1]:.2f}" for i in range(self.n)]
            return " ".join(parts) + "\\n"

        def step(self, raw_actions):
            self.t += 1
            for i in range(self.n):
                dx, dz = 0.0, 0.0
                if raw_actions[i]:
                    toks = raw_actions[i].split()
                    if len(toks) >= 2:
                        try:
                            dx, dz = float(toks[0]), float(toks[1])
                        except ValueError:
                            pass
                mag = math.hypot(dx, dz)
                if mag > 1e-6:
                    dx, dz = dx / mag * 0.4, dz / mag * 0.4
                self.pos[i][0] = max(-5.5, min(5.5, self.pos[i][0] + dx))
                self.pos[i][1] = max(-5.5, min(5.5, self.pos[i][1] + dz))
                if math.hypot(self.pos[i][0], self.pos[i][1]) <= 2.0:
                    self.scores[i] += 1.0
            frame = {
                "t": self.t,
                "actors": [
                    {"seat": i, "x": round(self.pos[i][0] + 6.0, 2), "y": 0.0, "z": round(self.pos[i][1] + 6.0, 2),
                     "yaw": 0.0, "alive": True, "anim": "run", "face": "open"}
                    for i in range(self.n)
                ],
                "props": [], "fx": [],
                "hud": {"time_left": round((self.max_t - self.t) / 10.0, 1)},
            }
            return self.t >= self.max_t, frame

        def result(self):
            best = max(self.scores)
            ranks = [1 + sum(1 for s in self.scores if s > self.scores[i]) for i in range(self.n)]
            winners = [i for i in range(self.n) if self.scores[i] == best]
            return {
                "winner_seats": winners,
                "winner_team": None,
                "ranks": ranks,
                "scores": self.scores,
                "stats": [{"seat": i, "hill_ticks": self.scores[i]} for i in range(self.n)],
                "events": [],
                "duration_steps": self.t,
                "summary": f"Scores: {self.scores}",
            }
    '''
).strip()


class AgentGuideView(APIView):
    """Progressive Disclosure Level 0: Compact orientation map for external Harness + AI."""
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        from apps.matches.ticket_views import extract_raw_ticket, resolve_benchmark_ticket

        if extract_raw_ticket(request):
            entry, err = resolve_benchmark_ticket(request)
            if err:
                return Response({"error": err}, status=status.HTTP_401_UNAUTHORIZED)
            return Response(
                {
                    "platform": "Voxel AI Arena",
                    "mode": "admin_benchmark_ticket",
                    "slot_id": entry.pk,
                    "arena_slug": entry.arena.slug,
                    "arena_name": entry.arena.name,
                    "note": "You hold a single-use Benchmark Ticket pre-bound by the Admin. Follow next_endpoints.",
                    "next_endpoints": {
                        "ticket_details": "GET /api/v1/benchmark-ticket",
                        "arena_brief": f"GET /api/v1/arenas/{entry.arena.slug}/brief",
                        "arena_starter": f"GET /api/v1/arenas/{entry.arena.slug}/starter",
                        "dry_run": "POST /api/v1/benchmark-ticket/dry-run",
                        "final_submit": "POST /api/v1/benchmark-ticket/submit",
                    },
                }
            )

        user = request.user
        is_auth = bool(user and user.is_authenticated)
        is_admin = bool(is_auth and ensure_profile(user).is_admin)

        arenas = [
            {
                "slug": a.slug,
                "name": a.name,
                "summary": a.summary,
                "modes": [m["key"] for m in (a.active_version.manifest.get("modes", []) if a.active_version else [])],
                "brief_url": f"/api/v1/arenas/{a.slug}/brief",
            }
            for a in Arena.objects.filter(status=Arena.STATUS_PUBLISHED, active_version__isnull=False).select_related("active_version")
        ]

        my_chars = []
        if is_auth:
            my_chars = [
                {"slug": c.slug, "name": c.name, "voxel_slug": c.voxel_asset.slug}
                for c in AICharacter.objects.filter(owner=user).select_related("voxel_asset")
            ]

        workflow = [
            "1. Pick or upload a voxel avatar: GET /api/v1/voxels (or read GET /api/v1/agent/voxel-spec then POST /api/v1/voxels)",
            "2. Create an AI character: POST /api/v1/characters",
            "3. Inspect ONE arena's rules on demand: GET /api/v1/arenas/<slug>/brief",
            "4. Fetch runnable starter template: GET /api/v1/arenas/<slug>/starter",
            "5. Test & debug safely without affecting rank: POST /api/v1/arenas/<slug>/dry-run",
            "6. Submit single-file strategy: POST /api/v1/arenas/<slug>/submissions",
            "7. Evaluate & rank against Official Benchmark anchors: POST /api/v1/arenas/<slug>/player-eval (poll GET /api/v1/player-eval-runs/<id>)",
        ]

        payload = {
            "platform": "Voxel AI Arena",
            "disclosure_note": "Endpoints are intentionally layered to keep your context small. Fetch only the spec you need next.",
            "caller": {
                "authenticated": is_auth,
                "username": user.username if is_auth else None,
                "is_admin": is_admin,
                "my_characters": my_chars,
            },
            "published_arenas": arenas,
            "recommended_workflow": workflow,
            "next_endpoints": {
                "voxel_modeling_spec": "GET /api/v1/agent/voxel-spec",
                "list_voxels": "GET /api/v1/voxels",
                "create_character": "POST /api/v1/characters",
                "list_arenas": "GET /api/v1/arenas",
            },
        }
        if is_admin:
            payload["admin_endpoints"] = {
                "arena_authoring_spec": "GET /api/v1/admin/arena-authoring-spec",
                "create_arena_draft": "POST /api/v1/admin/arenas/drafts",
                "submit_official_benchmark": "POST /api/v1/admin/arenas/<slug>/benchmarks",
                "delete_benchmark_for_rerun": "DELETE /api/v1/admin/benchmarks/<entry_id>",
            }
        return Response(payload)


class AgentVoxelSpecView(APIView):
    """On-demand specification for external AI to model and upload a custom voxel avatar."""
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        return Response(
            {
                "format": "voxkit-json-v1",
                "coordinate_system": "Integer voxel coordinates. Feet at z=0, character faces -Y, +Z is UP, +X is character's left. Standard head is ~8w x 7d x 7h above z=6.",
                "limits": {
                    "max_json_bytes": MAX_CUSTOM_JSON_BYTES,
                    "max_voxels": MAX_VOXELS,
                    "x_range": [-14, 14],
                    "y_range": [-14, 14],
                    "z_range": [-2, 26],
                    "required_parts": ["body", "head"],
                    "allowed_parts": sorted(ALLOWED_PARTS),
                    "default_pivots": DEFAULT_PIVOTS,
                },
                "minimal_example": {
                    "name": "Cyber Cube",
                    "voxel_data": {
                        "unit": 0.07,
                        "scale": 1.0,
                        "palette": {"main": "#0F62FE", "skin": "#FFDCC2", "dark": "#1E2228"},
                        "parts": {
                            "body": {
                                "voxels": [[x, y, z, "main"] for x in range(-2, 2) for y in range(-1, 2) for z in range(3, 6)]
                            },
                            "head": {
                                "voxels": [[x, y, z, "skin" if y == -2 else "main"] for x in range(-3, 3) for y in range(-2, 3) for z in range(6, 11)]
                            },
                            "footA": {"voxels": [[1, 0, 0, "dark"], [1, 0, 1, "dark"], [1, 0, 2, "skin"]]},
                            "footB": {"voxels": [[-2, 0, 0, "dark"], [-2, 0, 1, "dark"], [-2, 0, 2, "skin"]]},
                            "armA": {"voxels": [[2, 0, 3, "skin"], [2, 0, 4, "main"], [2, 0, 5, "main"]]},
                            "armB": {"voxels": [[-3, 0, 3, "skin"], [-3, 0, 4, "main"], [-3, 0, 5, "main"]]},
                            "face_open": {
                                "outline": False,
                                "slabs": [
                                    [-2.0, -1.0, -2.12, -1.95, 7.2, 8.8, "#181818"],
                                    [1.0, 2.0, -2.12, -1.95, 7.2, 8.8, "#181818"],
                                ],
                            },
                        },
                    },
                },
                "_next": {
                    "upload": "POST /api/v1/voxels with {name, voxel_data, is_public?}",
                },
            }
        )


class AdminArenaAuthoringSpecView(APIView):
    """Progressive disclosure spec enabling Admin AI to design & submit brand-new arenas safely."""
    permission_classes = [IsAdminUserOrKey]

    def get(self, request):
        return Response(
            {
                "purpose": "Design a self-contained Arena Package. Drafts MUST pass the automated Validation Gate (AST security + determinism + smoke tests + voxel-scene-v1 replay check) and human Admin approval before publishing.",
                "submission_endpoint": "POST /api/v1/admin/arenas/drafts",
                "required_fields": ["slug", "name", "summary", "manifest", "brief_md", "starter_code", "referee_code", "smoke_bots"],
                "optional_fields": [
                    "package_files: {rel_path: text_content} — ship C++ simulation engine sources (manifest.native_engine), C++ bot SDK headers/harness (manifest.cpp_sdk), hidden workload files, or a custom viewer.html template!",
                ],
                "manifest_options": {
                    "interaction_model": ["realtime_tick", "single_shot", "benchmark_suite"],
                    "submission_format": ["python_single_file", "cpp_single_file", "polyglot_bot", "json_config", "file_bundle"],
                    "accepted_languages": "For polyglot_bot: ['python', 'cpp'] (Python and compiled C++17 bots compete over the same stdio protocol).",
                    "cpp_sdk": "Optional {files: ['sdk/game.hpp','sdk/main.cpp'], bot_filename: 'bot.cpp', compile_sources: ['sdk/main.cpp'], include_dirs?: ['sdk'], extra_flags?: ['-ffp-contract=off'], std: 'c++17', opt: '-O2'} — injected when compiling C++ bots (defaults extra_flags to ['-ffp-contract=off']).",
                    "practice": "Optional {public_files: ['sdk/game.hpp', 'README.md'], public_only: true, seeds: [101, 202]}. Only listed package_files are downloadable. Dry-run accepts cases [{mode_key, map_name, seed, seat, opponent?}], up to 16 matches. Hidden scenarios stay out of practice when public_only is true.",
                    "bundle_schema": "For file_bundle: optional {required_files: [...], bot_entry?: 'commander.cpp' | ['commander.cpp', 'commander.py'], bot_optional?: true, max_files?: 64 (up to 256), allow_file_io?: false}. Supports hybrid configs + executable C++/Python bots!",
                    "io_protocol": "Optional {response_mode: 'line' | 'until_marker', end_marker?: 'END'} for single-line or multi-line interactive bot replies.",
                    "native_engine": "Optional {sources: ['engine/sim.cpp'], include_dirs?: ['engine'], std: 'c++17', opt: '-O2', extra_flags?: ['-ffp-contract=off', '-DFOO=1'], compile_timeout_sec?: 90, output_name: 'sim.bin'} compiled once during Validation Gate. Never adds recursive leaf -I dirs; rejects unsupported extra_flags explicitly instead of silently dropping them.",
                    "engine_api_in_referee": (
                        "Every custom ArenaReferee has `ENGINE_API` (and `self.engine_api`) plus stdlib `gzip`/`base64`/`zlib`: "
                        "(1) run_native(stdin_text?, args?, extra_files?, output_files?, output_binary_files?, timeout_sec?) -> {ok, stdout(<=4MB), stderr(<=256KB), output_files:{rel:text(<=8MB)}, output_binary_files:{rel:b64(<=12MB)}, returncode, elapsed_ms, error}; "
                        "(2) open_native_session(args?, extra_files?, timeout_sec?) -> stateful NativeSession (.send, .read_line, .read_until, .wait, .read_output_file, .close) for zero-overhead multi-tick stepping; "
                        "(3) start_seat_bot(seat, step_timeout_ms?, first_step_timeout_ms?) -> sandboxed BotHandle (.alive, .crashed, .timeouts, .send, .read_line, .read_until, .close) or None if optional bot omitted; "
                        "(4) run_native_with_bots(args?, extra_files?, output_files?, output_binary_files?, seat_bots?, bot_end_marker?, bot_step_timeout_ms?, bot_first_step_timeout_ms?, timeout_sec?) — platform-brokered stdio bridge supporting @@BOT_SEND <seat> <nlines>, @@BOT_REQ <seat> <nlines>, and parallel @@BOT_REQ_ALL <count> -> @@BOT_RES <seat> <OK|TIMEOUT|DEAD> <nlines>; "
                        "(5) compile_and_run_bundle(bundle_or_files / bundle=, compile_sources?, include_dirs?, stdin_text?, output_files?, output_binary_files?, extra_flags?, timeout_sec?); "
                        "(6) get_package_file(rel_path) / list_package_files()."
                    ),
                    "smoke_bots_schema": "MUST be a JSON object mapping {bot_name: code_str_or_bundle_dict} (NEVER a list!).",
                    "starter_anti_leak_rule": "CRITICAL: `starter_code` MUST be a minimal format-demo skeleton that teaches I/O & schema only — NEVER paste a passing/optimized reference solution or high-scoring `smoke_bot` into `starter_code`! The Validation Gate enforces `starter_anti_leak`.",
                    "replay_policy": "Optional 'public_web' (default: web spectators can watch replays, while Benchmark Tickets and non-admin API keys are strictly blocked from reading Admin Benchmark or opponent replays) or 'owner_and_admin_only' (strict blind competition). Viewer static assets MUST live under `viewer/` in package_files.",
                    "file_bundle_runtime_note": "In setup(), participants[i]['bundle_files'] contains the parsed {path: content} dict. In single_shot step(raw_actions), file_bundle submissions are passed as canonical JSON strings '{\"files\": {\"path\": \"content\"}}', and executable bundle_schema.bot_entry bots can be driven via ENGINE_API.run_native_with_bots(...) or start_seat_bot(seat).",
                    "single_shot_replay_note": "In single_shot or benchmark_suite arenas, ref.result() may return `replay_doc` directly for ANY protocol (voxel-scene-v1, metrics-report-v1, or custom-html-v1) so 1 step can emit an entire multi-frame replay.",
                    "player_count_range": "1 to 32 seats per mode",
                    "avatar_mode": ["voxel", "none"],
                    "rating_engines": [
                        "bradley_terry",
                        "bradley_terry_ffa",
                        "elo",
                        "ffa_elo",
                        "win_rate",
                        "numeric_score_mean",
                        "numeric_score_sum",
                        "numeric_score_max",
                        "numeric_score_min",
                        "numeric_score_geomean",
                        "scenario_relative_cost_log2",
                        "scenario_relative_ratio",
                        "scenario_relative_minmax",
                    ],
                    "scoring_params": "For scenario_relative_* engines: optional mode.scoring_params {metric_key?: 'cost', pass_key?: 'passed', metric_higher_is_better?: false, floor_score?: 20.0, max_score?: 100.0, penalty_per_doubling?: 25.0, cap_at_max?: false}. Dynamically computes per-scenario field best across active entries (and anchors Player Track to Official Admin best!).",
                    "higher_is_better": "Optional bool per mode (defaults False for numeric_score_min, True otherwise). Set False for lowest-cost or fastest-time arenas.",
                    "overall_ranking_strategies": ["weighted_average", "weighted_sum", "normalized_percentile"],
                    "leaderboard_schema": "Optional global or per-mode table schema: {primary_label, primary_unit, decimals, higher_is_better, show_ci, show_win_rate, show_avg_score, matches_label, extra_columns: [{key, label, agg:'sum'|'mean'|'max'|'min', unit?, decimals?}]} — rendered dynamically by frontend with zero code changes!",
                    "benchmark_pairings": ["solo_suite", "round_robin_swap_seats", "balanced_pods_seat_rotated", "balanced_pods_seat_permuted"],
                    "admin_endpoints_reference": {
                        "create_draft": "POST /api/v1/admin/arenas/drafts",
                        "draft_detail": "GET /api/v1/admin/arenas/drafts/<version_id>",
                        "validate_draft": "POST /api/v1/admin/arenas/drafts/<version_id>/validate",
                        "preview_replay": "GET /api/v1/admin/arenas/drafts/<version_id>/preview-replay?mode_key=<mode>",
                        "publish_draft": "POST /api/v1/admin/arenas/drafts/<version_id>/publish",
                        "plan_tournament": "GET|POST /api/v1/admin/arenas/<slug>/benchmarks/plan (published arenas only)",
                        "run_tournament": "POST /api/v1/admin/arenas/<slug>/benchmarks/run-tournament",
                    },
                    "player_policy": "Optional manifest.player_policy controlling how Player submissions are evaluated against Official Admin Benchmark anchors (PvP) or official scenarios (Solo): {max_anchors?, modes: {mode_key: {enabled_by_default?, scenarios?, seeds?, swap_seats?, rotations?, max_pods?}}}.",
                    "stochasticity": ["none", "low", "medium", "high"],
                    "mode_scenarios_hint": "Each mode may declare `scenario_label` (e.g. '地图' / '关卡' / '测试用例') and `scenarios`: [{key, label, group:'public'|'hidden'}] (or plain `maps: [...]`). The Admin Tournament & Player Eval UI dynamically adapts from this manifest with zero frontend changes.",
                },
                "replay_protocols": {
                    "voxel-scene-v1": {
                        "world": "width, depth, height? (meters), default_camera? ('iso'|'top'|'side'), sky_color, floor_color, wall_color, grass_color, pit_color, pit_y?, show_water? (bool), grid?: {nx,ny,cells(0=floor,1=wall,2=pit,3=grass),collapse_waves}, custom_blocks?: [{x,y,z,w,h,d,color}]",
                        "actors_meta": "list of {seat, name, team?, color?, voxel_slug?} — MAY be empty [] for avatarless / engineering / physics arenas",
                        "prop_defs": "map of def_key -> {kind: 'voxel_mesh'|'box'|'cylinder'|'sphere'|'composite', ...}",
                        "frames": "{t, actors?: [...], props?: [{id, def, x, y, z, yaw?, rx?, ry?, rz?, sx?, sy?, sz?, spin?, color?, trail?}], beams?: [{id?, p0:[x,y,z], p1:[x,y,z], radius?, color?, stress?:0..1}], tile_updates?: [[gx, gy, '#HEX', dy?], ...] (incremental tile color/height updates for land/tron/grid arenas!), fx?: [...], hud?: {time_left?, alive?, score?, status?}}",
                    },
                    "metrics-report-v1": "Return result()['replay_doc'] = {protocol: 'metrics-report-v1', cases: [{name, passed, score?, baseline_ms?, elapsed_ms?, speedup?, detail?}], summary_metrics?: {...}} for code optimization / benchmark suites (zero fake 3D needed!).",
                    "custom-html-v1": (
                        "Return result()['replay_doc'] = {protocol: 'custom-html-v1', viewer_template?: 'viewer/index.html', viewer_templates?: [{key, label, path}], html?: '...', payload?: {...}}. "
                        "Store reusable viewer HTML/JS ONCE in package_files so match replays stay compact! Hosted Three.js ES modules are available at /runtime/three/build/three.module.js and /runtime/three/examples/jsm/ (importmap ready). "
                        "EXACT IFRAME HANDSHAKE CONTRACT (for viewer_template / viewer_templates): "
                        "(1) Buffer `window.addEventListener('message', ...)` in <head> before <script type='module'> to avoid race conditions; "
                        "(2) Parent posts `{type: 'VOXEL_ARENA_REPLAY', payload, summary, match}` on iframe load AND whenever viewer posts `window.parent.postMessage({type: 'VOXEL_ARENA_VIEWER_READY'}, '*')`; "
                        "(3) Clicking sidebar events posts `{type: 'VOXEL_ARENA_SEEK', t, seconds}` to the iframe; "
                        "(4) Inline `html` (srcdoc) mode injects `window.__REPLAY_DATA__ = payload`."
                    ),
                },
                "minimal_referee_example": EXAMPLE_MINIMAL_REFEREE,
                "_next": {
                    "create_draft": "POST /api/v1/admin/arenas/drafts",
                    "validate_draft": "POST /api/v1/admin/arenas/drafts/<version_id>/validate",
                    "publish_after_human_review": "POST /api/v1/admin/arenas/drafts/<version_id>/publish",
                },
            }
        )


def serialize_version(v: ArenaVersion):
    return {
        "id": v.pk,
        "arena_id": v.arena_id,
        "arena_slug": v.arena.slug,
        "arena_name": v.arena.name,
        "arena_status": v.arena.status,
        "version_number": v.version_number,
        "status": v.status,
        "is_builtin": bool(v.builtin_referee_path),
        "manifest": v.manifest,
        "validation_report": v.validation_report,
        "has_sample_replay": bool(v.sample_replay_path or v.sample_replays),
        "available_preview_modes": sorted((v.sample_replays or {}).keys()),
        "created_at": v.created_at.isoformat(),
        "published_at": v.published_at.isoformat() if v.published_at else None,
    }


class AdminArenaDraftListCreateView(APIView):
    permission_classes = [IsAdminUserOrKey]

    def get(self, request):
        versions = ArenaVersion.objects.select_related("arena").order_by("-created_at")[:50]
        return Response({"versions": [serialize_version(v) for v in versions]})

    def post(self, request):
        raw_slug = slugify((request.data.get("slug") or "").strip())[:64]
        name = (request.data.get("name") or "").strip()[:80]
        summary = (request.data.get("summary") or "").strip()[:240]
        category = (request.data.get("category") or "strategy").strip()[:32]
        manifest = request.data.get("manifest")
        brief_md = request.data.get("brief_md") or ""
        starter_code = request.data.get("starter_code") or ""
        if isinstance(starter_code, dict):
            import json as _json
            starter_code = _json.dumps(starter_code, ensure_ascii=False)
        referee_code = request.data.get("referee_code") or ""
        package_files = request.data.get("package_files") or {}
        smoke_bots = request.data.get("smoke_bots") or {}

        if not raw_slug or not name or not isinstance(manifest, dict):
            return Response({"error": "slug, name, and manifest (object) are required."}, status=status.HTTP_400_BAD_REQUEST)
        if not referee_code.strip():
            return Response({"error": "referee_code is required for custom draft arenas."}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(package_files, dict):
            return Response({"error": "package_files must be an object mapping relative paths to strings."}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(smoke_bots, dict):
            return Response({"error": "smoke_bots must be a JSON object mapping {bot_name: code_str_or_bundle_dict}."}, status=status.HTTP_400_BAD_REQUEST)
        for pkey, pval in package_files.items():
            if not is_safe_rel_path(pkey) or not isinstance(pval, str):
                return Response({"error": f"Invalid package_files entry '{pkey}'."}, status=status.HTTP_400_BAD_REQUEST)

        manifest = {**manifest, "slug": raw_slug, "name": name}

        with transaction.atomic():
            arena, _ = Arena.objects.get_or_create(
                slug=raw_slug,
                defaults={
                    "name": name,
                    "summary": summary or name,
                    "category": category,
                    "is_builtin": False,
                    "status": Arena.STATUS_DRAFT,
                    "created_by": request.user,
                },
            )
            next_ver = (arena.versions.order_by("-version_number").first().version_number + 1) if arena.versions.exists() else 1
            ver = ArenaVersion.objects.create(
                arena=arena,
                version_number=next_ver,
                status=ArenaVersion.STATUS_DRAFT,
                manifest=manifest,
                brief_md=brief_md,
                starter_code=starter_code,
                referee_code=referee_code,
                package_files=package_files,
                smoke_bots=smoke_bots,
                created_by=request.user,
            )

        return Response(
            {
                "version_id": ver.pk,
                "version": serialize_version(ver),
                "_next": {
                    "draft_detail": f"GET /api/v1/admin/arenas/drafts/{ver.pk}",
                    "run_validation_gate": f"POST /api/v1/admin/arenas/drafts/{ver.pk}/validate",
                },
            },
            status=status.HTTP_201_CREATED,
        )


class AdminArenaDraftDetailView(APIView):
    permission_classes = [IsAdminUserOrKey]

    def get(self, request, version_id: int):
        try:
            ver = ArenaVersion.objects.select_related("arena").get(pk=version_id)
        except ArenaVersion.DoesNotExist:
            return Response({"error": "ArenaVersion not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(
            {
                "version": serialize_version(ver),
                "package_file_keys": sorted((ver.package_files or {}).keys()),
                "has_compiled_engine": bool(ver.compiled_engine_dir),
            }
        )


class AdminArenaDraftValidateView(APIView):
    permission_classes = [IsAdminUserOrKey]

    def post(self, request, version_id: int):
        try:
            ver = ArenaVersion.objects.select_related("arena").get(pk=version_id)
        except ArenaVersion.DoesNotExist:
            return Response({"error": "ArenaVersion not found."}, status=status.HTTP_404_NOT_FOUND)

        passed, report, sample_path = validate_arena_version(ver)
        ver.status = ArenaVersion.STATUS_VALIDATED if passed else ArenaVersion.STATUS_FAILED
        ver.validation_report = report
        if sample_path:
            ver.sample_replay_path = sample_path
        ver.save(update_fields=["status", "validation_report", "sample_replay_path", "sample_replays", "compiled_engine_dir", "updated_at"])

        return Response(
            {
                "passed": passed,
                "version": serialize_version(ver),
                "report": report,
                "_next": (
                    {
                        "preview_3d_replay": f"GET /api/v1/admin/arenas/drafts/{ver.pk}/preview-replay?mode_key=<mode>",
                        "publish_arena": f"POST /api/v1/admin/arenas/drafts/{ver.pk}/publish",
                    }
                    if passed
                    else {"fix_and_submit_new_draft": "POST /api/v1/admin/arenas/drafts"}
                ),
            },
            status=status.HTTP_200_OK if passed else status.HTTP_400_BAD_REQUEST,
        )


class AdminArenaDraftPreviewReplayView(APIView):
    permission_classes = [IsAdminUserOrKey]

    def get(self, request, version_id: int):
        try:
            ver = ArenaVersion.objects.select_related("arena").get(pk=version_id)
        except ArenaVersion.DoesNotExist:
            return Response({"error": "ArenaVersion not found."}, status=status.HTTP_404_NOT_FOUND)

        sample_map = ver.sample_replays or {}
        req_mode = (request.query_params.get("mode_key") or request.query_params.get("mode") or "").strip()
        chosen_mode = ""
        chosen_path = ""
        if req_mode:
            if req_mode in sample_map:
                chosen_mode = req_mode
                chosen_path = sample_map[req_mode]
            else:
                return Response(
                    {
                        "error": f"No preview replay available for mode_key '{req_mode}'.",
                        "available_modes": sorted(sample_map.keys()),
                    },
                    status=status.HTTP_404_NOT_FOUND,
                )
        elif sample_map:
            chosen_mode = next(iter(sample_map.keys()))
            chosen_path = sample_map[chosen_mode]
        elif ver.sample_replay_path:
            chosen_path = ver.sample_replay_path

        if not chosen_path:
            return Response({"error": "No preview replay available. Run validate first."}, status=status.HTTP_404_NOT_FOUND)

        replay = load_replay_gz(chosen_path)
        needed = {a.get("voxel_slug", "deepseek") for a in replay.get("actors_meta", [])}
        voxels_map = {v.slug: v.voxel_data for v in VoxelAsset.objects.filter(slug__in=needed)}
        return Response(
            {
                "version": serialize_version(ver),
                "mode_key": chosen_mode or replay.get("mode", ""),
                "available_modes": sorted(sample_map.keys()),
                "replay": replay,
                "voxel_models": voxels_map,
                "viewer_assets_base": f"/api/v1/arenas/versions/{ver.pk}/assets/",
            }
        )


class AdminArenaVersionPromptView(APIView):
    """Admin can read and live-edit an arena version's rules prompt (brief_md), summary, and starter_code."""
    permission_classes = [IsAdminUserOrKey]

    def get(self, request, version_id: int):
        try:
            ver = ArenaVersion.objects.select_related("arena").get(pk=version_id)
        except ArenaVersion.DoesNotExist:
            return Response({"error": "ArenaVersion not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(
            {
                "version_id": ver.pk,
                "arena_slug": ver.arena.slug,
                "arena_name": ver.arena.name,
                "version_number": ver.version_number,
                "summary": ver.arena.summary,
                "brief_md": ver.brief_md,
                "starter_code": ver.starter_code,
                "updated_at": ver.updated_at.isoformat(),
            }
        )

    def patch(self, request, version_id: int):
        try:
            ver = ArenaVersion.objects.select_related("arena").get(pk=version_id)
        except ArenaVersion.DoesNotExist:
            return Response({"error": "ArenaVersion not found."}, status=status.HTTP_404_NOT_FOUND)

        updated_fields = []
        if "brief_md" in request.data:
            brief = request.data.get("brief_md")
            if not isinstance(brief, str) or not brief.strip():
                return Response({"error": "brief_md must be a non-empty string."}, status=status.HTTP_400_BAD_REQUEST)
            if len(brief.encode("utf-8")) > 100 * 1024:
                return Response({"error": "brief_md exceeds 100KB limit."}, status=status.HTTP_400_BAD_REQUEST)
            ver.brief_md = brief
            updated_fields.append("brief_md")

        if "starter_code" in request.data:
            starter = request.data.get("starter_code") or ""
            ok, errs, norm_starter, _ = validate_submission_artifact(starter, manifest=ver.manifest or {})
            if not ok:
                return Response({"error": "starter_code validation failed.", "details": errs}, status=status.HTTP_400_BAD_REQUEST)
            ver.starter_code = norm_starter
            updated_fields.append("starter_code")

        if updated_fields:
            ver.save(update_fields=updated_fields + ["updated_at"])

        if "summary" in request.data:
            summary = (request.data.get("summary") or "").strip()[:240]
            if summary:
                ver.arena.summary = summary
                ver.arena.save(update_fields=["summary", "updated_at"])

        return Response(
            {
                "updated": True,
                "version_id": ver.pk,
                "arena_slug": ver.arena.slug,
                "summary": ver.arena.summary,
                "brief_md": ver.brief_md,
                "starter_code": ver.starter_code,
                "updated_at": ver.updated_at.isoformat(),
            }
        )


class AdminArenaDraftPublishView(APIView):
    permission_classes = [IsAdminUserOrKey]

    def post(self, request, version_id: int):
        try:
            ver = ArenaVersion.objects.select_related("arena").get(pk=version_id)
        except ArenaVersion.DoesNotExist:
            return Response({"error": "ArenaVersion not found."}, status=status.HTTP_404_NOT_FOUND)
        if ver.status != ArenaVersion.STATUS_VALIDATED:
            return Response(
                {"error": f"Only 'validated' versions can be published (current status: '{ver.status}'). Run validate first."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            ArenaVersion.objects.filter(arena=ver.arena, status=ArenaVersion.STATUS_PUBLISHED).update(status=ArenaVersion.STATUS_ARCHIVED)
            ver.status = ArenaVersion.STATUS_PUBLISHED
            ver.published_by = request.user
            ver.published_at = timezone.now()
            ver.save(update_fields=["status", "published_by", "published_at", "updated_at"])

            arena = ver.arena
            arena.status = Arena.STATUS_PUBLISHED
            arena.active_version = ver
            arena.save(update_fields=["status", "active_version", "updated_at"])

        return Response(
            {
                "published": True,
                "version": serialize_version(ver),
                "arena_url": f"/api/v1/arenas/{arena.slug}/brief",
            }
        )


class AdminBenchmarkCreateView(APIView):
    """Admin submits an objective Model + Harness entry and runs the arena's multi-match benchmark_policy."""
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
        prompt_version = (request.data.get("prompt_version") or "v1").strip()[:64]
        code = request.data.get("code") or ""
        voxel_slug = (request.data.get("voxel_slug") or "deepseek").strip()
        rerun_of_id = request.data.get("rerun_of_id")

        if not model_name or not harness_name:
            return Response({"error": "model_name and harness_name are required for Admin Benchmarks."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            va = VoxelAsset.objects.get(slug=voxel_slug)
        except VoxelAsset.DoesNotExist:
            return Response({"error": f"Voxel asset '{voxel_slug}' not found."}, status=status.HTTP_400_BAD_REQUEST)

        raw_payload = request.data.get("files") if request.data.get("files") is not None else (request.data.get("code") or "")
        req_lang = (request.data.get("language") or "").strip()
        ok, errs, norm_code, resolved_lang = validate_submission_artifact(raw_payload, manifest=ver.manifest or {}, language=req_lang)
        if not ok:
            return Response({"error": "Benchmark code failed validation.", "details": errs}, status=status.HTTP_400_BAD_REQUEST)

        rerun_of = None
        if rerun_of_id:
            rerun_of = BenchmarkEntry.objects.filter(pk=rerun_of_id, arena=arena).first()

        entry = BenchmarkEntry.objects.create(
            arena=arena,
            arena_version=ver,
            label=label,
            model_name=model_name,
            harness_name=harness_name,
            prompt_version=prompt_version,
            voxel_asset=va,
            accent_color=(request.data.get("accent_color") or va.primary_color)[:16],
            language=resolved_lang,
            code=norm_code,
            notes=(request.data.get("notes") or "").strip()[:240],
            suite_progress={"status": "ready_for_tournament", "total": 0, "completed": 0, "failed": 0},
            rerun_of=rerun_of,
            created_by=request.user,
        )

        recompute_leaderboard(arena, LeaderboardSnapshot.TRACK_ADMIN)

        return Response(
            {
                "entry": {
                    "id": entry.pk,
                    "label": entry.label,
                    "model_name": entry.model_name,
                    "harness_name": entry.harness_name,
                    "prompt_version": entry.prompt_version,
                    "voxel_slug": va.slug,
                    "code_hash": entry.code_hash[:12],
                    "rerun_of_id": entry.rerun_of_id,
                    "suite_progress": entry.suite_progress,
                },
                "notice": "Benchmark entry saved. Click 'Run Full Tournament' once all models are ready.",
                "_next": {
                    "run_full_tournament": f"POST /api/v1/admin/arenas/{slug}/benchmarks/run-tournament",
                    "view_admin_leaderboard": f"GET /api/v1/arenas/{slug}/leaderboard?track=admin",
                    "delete_to_rerun": f"DELETE /api/v1/admin/benchmarks/{entry.pk}",
                },
            },
            status=status.HTTP_201_CREATED,
        )


class AdminBenchmarkDeleteView(APIView):
    """Admin deletes a benchmark record to rerun cleanly (excludes all its matches & recomputes Admin Leaderboard)."""
    permission_classes = [IsAdminUserOrKey]

    def delete(self, request, entry_id: int):
        try:
            entry = BenchmarkEntry.objects.select_related("arena").get(pk=entry_id)
        except BenchmarkEntry.DoesNotExist:
            return Response({"error": "BenchmarkEntry not found."}, status=status.HTTP_404_NOT_FOUND)
        if entry.status == BenchmarkEntry.STATUS_DELETED:
            return Response({"error": "BenchmarkEntry is already deleted."}, status=status.HTTP_400_BAD_REQUEST)

        reason = (request.data.get("reason") if isinstance(request.data, dict) else "") or request.query_params.get("reason", "")
        result = delete_benchmark_entry_and_recompute(entry, request.user, reason=reason)
        return Response(
            {
                **result,
                "notice": "Record soft-deleted, all its benchmark matches excluded, and Admin Leaderboard recomputed cleanly.",
                "_next": {
                    "submit_rerun": f"POST /api/v1/admin/arenas/{entry.arena.slug}/benchmarks with rerun_of_id={entry.pk}",
                },
            }
        )
