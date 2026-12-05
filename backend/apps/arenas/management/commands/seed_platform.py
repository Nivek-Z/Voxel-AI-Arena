"""Idempotent bootstrap command: imports 13 MIT voxel avatars, creates Boomerang arena,
demo users/API keys, starter characters, player PK matches, and Admin Benchmark suite.
"""
import json
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.accounts.auth import ensure_profile
from apps.accounts.models import APIKey, UserProfile
from apps.arenas.models import Arena, ArenaVersion, Submission
from apps.characters.models import AICharacter, VoxelAsset
from apps.matches.models import BenchmarkEntry, LeaderboardSnapshot, Match
from apps.matches.player_eval import start_player_eval_run
from apps.matches.services import (
    recompute_leaderboard,
    run_challenge_official_benchmark,
    run_full_benchmark_tournament,
)
from engine.arena_gate import validate_arena_version
from engine.builtin_arenas.boomerang.package import (
    BOOMERANG_BRIEF_MD,
    BOOMERANG_MANIFEST,
    BOOMERANG_SMOKE_BOTS,
    BOOMERANG_STARTER_BOT,
)
from engine.voxel_validator import validate_and_normalize_voxel_data

BUILTIN_VOXEL_NAMES = {
    "astra": "Astra (星环)",
    "deepseek": "DeepSeek (鲸鱼)",
    "doubao": "豆包 (Seed)",
    "fable": "Fable (学者)",
    "gemini": "Gemini (双子)",
    "gemini_s": "小 Gemini",
    "glm": "GLM (智谱)",
    "grok": "Grok (黑金)",
    "kimi": "Kimi (月牙)",
    "mimo": "MiMo (猫耳)",
    "opus": "Opus (火狐)",
    "qwen": "千问 (团扇)",
    "sol": "Sol (薄荷)",
}


class Command(BaseCommand):
    help = "Seed Voxel AI Arena with MIT voxel avatars, Boomerang Brawl arena, demo accounts, and initial matches."

    def add_arguments(self, parser):
        parser.add_argument("--skip-matches", action="store_true", help="Only import assets & arena without running initial matches.")

    def handle(self, *args, **options):
        # 1. Users & API keys
        admin_user, created = User.objects.get_or_create(
            username="admin",
            defaults={"email": "admin@voxelarena.local", "is_staff": True, "is_superuser": True},
        )
        if created:
            admin_user.set_password("admin123")
            admin_user.save()
        prof = ensure_profile(admin_user)
        prof.role = UserProfile.ROLE_ADMIN
        prof.display_name = "Arena Admin"
        prof.save()

        players = []
        for uname, dname in [("alice", "Alice"), ("bob", "Bob"), ("charlie", "Charlie"), ("diana", "Diana")]:
            u, c = User.objects.get_or_create(username=uname, defaults={"email": f"{uname}@voxelarena.local"})
            if c:
                u.set_password("player123")
                u.save()
            p = ensure_profile(u)
            p.display_name = dname
            p.save()
            players.append(u)

        if not APIKey.objects.filter(user=admin_user, kind=APIKey.KIND_AGENT).exists():
            _, raw_admin_key = APIKey.issue(admin_user, "Default Admin Harness Key", APIKey.KIND_AGENT, ["agent", "admin"])
            self.stdout.write(self.style.SUCCESS(f"Admin API Key: {raw_admin_key}"))
        if not APIKey.objects.filter(user=players[0], kind=APIKey.KIND_AGENT).exists():
            _, raw_p_key = APIKey.issue(players[0], "Alice Harness Key", APIKey.KIND_AGENT, ["agent"])
            self.stdout.write(self.style.SUCCESS(f"Alice API Key: {raw_p_key}"))

        # 2. Import 13 MIT built-in voxel avatars
        voxels_dir = Path(settings.BUILTIN_ASSETS_DIR) / "voxels"
        imported_voxels = {}
        for jpath in sorted(voxels_dir.glob("*.json")):
            slug = jpath.stem
            raw = json.loads(jpath.read_text(encoding="utf-8"))
            norm, meta = validate_and_normalize_voxel_data(raw, is_builtin=True)
            png_name = f"{slug}_正面.png"
            has_png = (voxels_dir / png_name).exists()
            va, _ = VoxelAsset.objects.update_or_create(
                slug=slug,
                defaults={
                    "name": BUILTIN_VOXEL_NAMES.get(slug, slug.title()),
                    "owner": None,
                    "is_builtin": True,
                    "is_public": True,
                    "voxel_data": norm,
                    "voxel_count": meta["voxel_count"],
                    "primary_color": meta["primary_color"],
                    "preview_filename": png_name if has_png else "",
                    "source_attribution": "chen-006/meow-ai-arena (MIT)",
                },
            )
            imported_voxels[slug] = va
        self.stdout.write(self.style.SUCCESS(f"Imported {len(imported_voxels)} built-in MIT voxel avatars."))

        # 3. Create built-in Boomerang arena (preserve Admin edits on subsequent runs!)
        arena, _ = Arena.objects.get_or_create(
            slug="boomerang",
            defaults={
                "name": "回旋镖大作战",
                "summary": "移植自 meow-ai-arena 第11集：0.2秒反应延迟、回旋弧线、挥砍格挡、踢击落坑与渐进塌陷的体素动作对抗。",
                "category": "action",
                "is_builtin": True,
                "status": Arena.STATUS_PUBLISHED,
                "created_by": admin_user,
            },
        )
        ver, v_created = ArenaVersion.objects.get_or_create(
            arena=arena,
            version_number=1,
            defaults={
                "status": ArenaVersion.STATUS_PUBLISHED,
                "manifest": BOOMERANG_MANIFEST,
                "brief_md": BOOMERANG_BRIEF_MD,
                "starter_code": BOOMERANG_STARTER_BOT,
                "builtin_referee_path": "engine.builtin_arenas.boomerang.referee:BoomerangReferee",
                "smoke_bots": BOOMERANG_SMOKE_BOTS,
                "created_by": admin_user,
                "published_by": admin_user,
                "published_at": timezone.now(),
            },
        )
        if not ver.validation_report or not ver.validation_report.get("passed"):
            ok, report, sample_path = validate_arena_version(ver)
            ver.validation_report = report
            ver.sample_replay_path = sample_path
            ver.save(update_fields=["validation_report", "sample_replay_path"])
            self.stdout.write(f"Boomerang self-gate validation passed={ok}")

        if arena.active_version_id is None:
            arena.active_version = ver
            arena.save(update_fields=["active_version"])

        # 3.5. Import any bundled file-based arenas under builtin_assets/arenas/<slug>/ (empty leaderboards!)
        arenas_dir = Path(settings.BUILTIN_ASSETS_DIR) / "arenas"
        if arenas_dir.is_dir():
            for adir in sorted(p for p in arenas_dir.iterdir() if p.is_dir() and (p / "arena.json").is_file()):
                meta = json.loads((adir / "arena.json").read_text(encoding="utf-8"))
                a_slug = meta["slug"]
                if Arena.objects.filter(slug=a_slug, active_version__isnull=False).exists():
                    continue
                brief_md = (adir / "brief.md").read_text(encoding="utf-8") if (adir / "brief.md").is_file() else ""
                starter_code = (
                    (adir / "starter_code.txt").read_text(encoding="utf-8")
                    if (adir / "starter_code.txt").is_file()
                    else ""
                )
                referee_code = (
                    (adir / "referee.py").read_text(encoding="utf-8") if (adir / "referee.py").is_file() else ""
                )
                pkg_files = {}
                pkg_root = adir / "package_files"
                if pkg_root.is_dir():
                    for fpath in sorted(pkg_root.rglob("*")):
                        if fpath.is_file() and not fpath.name.startswith("."):
                            rel = fpath.relative_to(pkg_root).as_posix()
                            pkg_files[rel] = fpath.read_text(encoding="utf-8")

                b_arena, _ = Arena.objects.get_or_create(
                    slug=a_slug,
                    defaults={
                        "name": meta.get("name", a_slug),
                        "summary": meta.get("summary", ""),
                        "category": meta.get("category", "strategy"),
                        "is_builtin": bool(meta.get("is_builtin", True)),
                        "status": Arena.STATUS_PUBLISHED,
                        "created_by": admin_user,
                    },
                )
                b_ver, _ = ArenaVersion.objects.get_or_create(
                    arena=b_arena,
                    version_number=1,
                    defaults={
                        "status": ArenaVersion.STATUS_PUBLISHED,
                        "manifest": meta.get("manifest") or {},
                        "brief_md": brief_md,
                        "starter_code": starter_code,
                        "referee_code": referee_code,
                        "builtin_referee_path": meta.get("builtin_referee_path") or "",
                        "smoke_bots": meta.get("smoke_bots") or {},
                        "package_files": pkg_files,
                        "validation_report": {"passed": True, "source": "bundled_arena_package"},
                        "created_by": admin_user,
                        "published_by": admin_user,
                        "published_at": timezone.now(),
                    },
                )
                b_arena.status = Arena.STATUS_PUBLISHED
                b_arena.active_version = b_ver
                b_arena.save(update_fields=["status", "active_version"])
                self.stdout.write(
                    self.style.SUCCESS(
                        f"Imported bundled arena '{a_slug}' ({len(pkg_files)} package_files, empty leaderboard)."
                    )
                )

        if options["skip_matches"]:
            return

        # 4. Seed Player Characters & Submissions
        bot_codes = list(BOOMERANG_SMOKE_BOTS.values())
        char_specs = [
            (players[0], "Vanguard-01", "vanguard-01", "deepseek", True, "Gemini 3 Pro", "Antigravity", bot_codes[0]),
            (players[1], "Phantom-X", "phantom-x", "kimi", False, "Claude Sonnet 4.5", "Claude Code", bot_codes[1]),
            (players[2], "Storm-Blade", "storm-blade", "opus", True, "GPT-5.2", "Codex CLI", bot_codes[2]),
            (players[3], "Zen-Orbit", "zen-orbit", "qwen", False, "Qwen 3 Coder", "OpenCode", bot_codes[3]),
        ]
        chars = []
        for owner, cname, cslug, vslug, pub, mname, hname, code in char_specs:
            va = imported_voxels[vslug]
            ch, _ = AICharacter.objects.get_or_create(
                slug=cslug,
                defaults={
                    "owner": owner,
                    "name": cname,
                    "bio": f"Built-in starter competitor ({cname})",
                    "voxel_asset": va,
                    "accent_color": va.primary_color,
                    "is_model_public": pub,
                    "model_name": mname,
                    "harness_name": hname,
                },
            )
            chars.append(ch)
            if not Submission.objects.filter(character=ch, arena=arena, is_active=True).exists():
                Submission.objects.create(
                    character=ch,
                    arena=arena,
                    arena_version=ver,
                    version_number=1,
                    code=code,
                    notes="Initial strategy",
                    is_active=True,
                    validation_status=Submission.STATUS_PASSED,
                    validation_report={"passed": True},
                )

        # 5. Seed Admin Benchmark Entries FIRST so players evaluate against calibrated official anchors!
        if not BenchmarkEntry.objects.filter(arena=arena, status=BenchmarkEntry.STATUS_ACTIVE).exists():
            self.stdout.write("Running Admin Benchmark multi-match suite (1v1 + 4P FFA)...")
            bench_specs = [
                ("Gemini 4 + Antigravity", "Gemini 4 Pro", "Antigravity", "gemini", bot_codes[0]),
                ("Claude Opus + Claude Code", "Claude Opus 4.5", "Claude Code", "opus", bot_codes[1]),
                ("GPT-5.2 + Codex", "GPT-5.2", "Codex CLI", "sol", bot_codes[2]),
                ("DeepSeek-R1 + OpenCode", "DeepSeek-R1", "OpenCode", "deepseek", bot_codes[3]),
            ]
            created_entries = []
            for label, mname, hname, vslug, code in bench_specs:
                va = imported_voxels[vslug]
                be = BenchmarkEntry.objects.create(
                    arena=arena,
                    arena_version=ver,
                    label=label,
                    model_name=mname,
                    harness_name=hname,
                    prompt_version="dartfu-v3-std",
                    voxel_asset=va,
                    accent_color=va.primary_color,
                    code=code,
                    created_by=admin_user,
                )
                created_entries.append(be)

            # Run one unified full-roster tournament across all 4 models!
            run_full_benchmark_tournament(arena, triggered_by=admin_user)

            # 6. Run Player Anchor Evaluation against Official Benchmarks!
            if not Match.objects.filter(arena=arena, track=Match.TRACK_PLAYER, status=Match.STATUS_COMPLETED).exists():
                self.stdout.write("Running Player Anchor Evaluation against official benchmarks...")
                for ch in chars:
                    start_player_eval_run(arena, ch, triggered_by=ch.owner, sync=True)

            # One sample Player-vs-Official challenge match (does NOT count in either leaderboard!)
            run_challenge_official_benchmark(
                arena=arena,
                character=chars[0],
                benchmark_entry=created_entries[0],
                mode_key="duel",
                map_name="twinlakes",
                seed=777,
                triggered_by=players[0],
            )

        recompute_leaderboard(arena, LeaderboardSnapshot.TRACK_ADMIN)
        self.stdout.write(self.style.SUCCESS("Voxel AI Arena seed completed successfully."))
