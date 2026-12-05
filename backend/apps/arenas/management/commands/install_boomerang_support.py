"""Install the original Episode 11 sources and an optional public Boomerang practice kit."""

import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.arenas.models import Arena, ArenaVersion
from apps.characters.models import VoxelAsset
from apps.matches.models import BenchmarkEntry, PlayerEvalRun, TournamentRun
from apps.matches.tournament import start_benchmark_tournament
from engine.arena_gate import validate_arena_version
from engine.runner import run_arena_match
from engine.sandbox import BotProcess, find_cxx_compiler, validate_submission_artifact


REFERENCE_SLUG = "boomerang-reference"
REFERENCE_NAME = "回旋镖 · 原版参照"
CPP_LIMIT = 128 * 1024
CPP_SDK = {"files": ["dart.hpp"], "std": "c++17"}
CPP_CLOCK = """// Narrow clock interface used by the original SDK. Keep the system headers out of
// the entrant's translation unit while preserving the original Windows CPU timer.
#ifdef _WIN32
namespace clock_detail {
struct FileTime { unsigned long low, high; };
extern "C" __declspec(dllimport) void* __stdcall GetCurrentThread();
extern "C" __declspec(dllimport) int __stdcall GetThreadTimes(
    void*, FileTime*, FileTime*, FileTime*, FileTime*);
}
#endif

inline i64 thread_cpu_100ns() {
#ifdef _WIN32
    using namespace clock_detail;
    FileTime created, exited, kernel, user;
    if (!GetThreadTimes(GetCurrentThread(), &created, &exited, &kernel, &user)) return -1;
    auto ticks = [](FileTime f) { return (u64(f.high) << 32) | f.low; };
    return i64(ticks(kernel) + ticks(user));
#else
    return -1;
#endif
}
"""


def load_public_kit(root, revision):
    header = (root / "dart.hpp").read_text(encoding="utf-8")
    win_block = header.index("#ifdef _WIN32\n#ifndef NOMINMAX")
    namespace = header.index("namespace dart {", win_block)
    clock = header.index("inline i64 thread_cpu_100ns()", namespace)
    engine_version = header.index("constexpr const char* ENGINE_VERSION", clock)
    header = header[:win_block] + header[namespace:clock] + CPP_CLOCK + "\n" + header[engine_version:]
    files = {
        "dart.hpp": header,
        "player.cpp": (root / "template.cpp").read_text(encoding="utf-8"),
        "rules.md": (root / "RULES.md").read_text(encoding="utf-8"),
        "LICENSE": (root / "LICENSE").read_text(encoding="utf-8"),
    }
    maps = Path(settings.BUILTIN_ASSETS_DIR) / "maps" / "boomerang"
    for name in ("twinlakes", "yinyang", "hourglass", "canyon"):
        files[f"maps/{name}.txt"] = (maps / f"{name}.txt").read_text(encoding="utf-8")
    files["README.md"] = (
        "# 回旋镖选手包\n\n"
        "用 C++17 编译 player.cpp，同目录保留 dart.hpp。可在策略内使用规则引擎推演。\n"
        "本机编译检查命令为 `g++ -std=c++17 -O2 player.cpp -o player`。\n"
        "将 player.cpp 的内容作为 code，language 传 cpp，通过评测券执行批量试跑。\n"
        "包内也复制了标准 Python 模板。试跑使用平台裁判、公开地图和选定陪练。\n\n"
        f"SDK 来自 chen-006/meow-ai-arena 的 {revision}，随附 MIT 许可。\n"
        "Windows 计时接口与原版相同，以窄接口声明替代系统头文件。\n"
    )
    return files


def configured_manifest(base, public_files, revision):
    manifest = deepcopy(base)
    manifest.setdefault("limits", {})["max_code_bytes"] = max(
        manifest.get("limits", {}).get("max_code_bytes", 0), CPP_LIMIT
    )
    sdk = manifest.setdefault("cpp_sdk", {})
    sdk.setdefault("std", CPP_SDK["std"])
    sdk["files"] = list(dict.fromkeys([*sdk.get("files", []), *CPP_SDK["files"]]))
    manifest["practice"] = {
        "public_files": sorted(public_files),
        "public_only": True,
        "seeds": [101, 202],
        "upstream_revision": revision,
    }
    return manifest


def sdk_smoke(version, candidate):
    parts = [
        {"name": "C++ SDK starter", "code": candidate, "language": "cpp"},
        {"name": "Python starter", "code": version.starter_code, "language": "python"},
    ]
    out = run_arena_match(
        manifest=version.manifest,
        mode_key="duel",
        map_name="twinlakes",
        seed=202,
        participants=parts,
        builtin_referee_path=version.builtin_referee_path,
        referee_code=version.referee_code,
        package_files=version.package_files,
        compiled_engine_path=version.compiled_engine_dir,
        record_replay=False,
    )
    faults = [row for row in out["diagnostics"] if row["crashed"] or row["timeouts"]]
    if faults:
        raise CommandError(f"C++ practice kit smoke test failed: {faults}")
    return {"check": "public_cpp_kit", "ok": True, "detail": "Published starter compiled and completed a duel."}


def install_practice(arena, kit, revision):
    active = arena.active_version
    public_files = {**kit, "starter.py": active.starter_code}
    manifest = configured_manifest(active.manifest, public_files, revision)
    package = {**active.package_files, **public_files}
    if active.manifest == manifest and active.package_files == package:
        return active

    if (
        TournamentRun.objects.filter(arena=arena, status__in=["pending", "running"]).exists()
        or PlayerEvalRun.objects.filter(arena=arena, status__in=["pending", "running"]).exists()
    ):
        raise CommandError("Finish active Boomerang runs before publishing the practice version.")

    next_number = (arena.versions.aggregate(number=Max("version_number"))["number"] or 0) + 1
    version = ArenaVersion(
        arena=arena,
        version_number=next_number,
        status=ArenaVersion.STATUS_DRAFT,
        manifest=manifest,
        brief_md=active.brief_md.replace(
            "**单文件 Python 3 程序**（≤ 64KB，仅限安全标准库）",
            "**单文件 Python 3 或 C++17 程序**（≤ 128 KiB，C++ 可引用公开选手包的 dart.hpp）",
        ),
        starter_code=active.starter_code,
        referee_code=active.referee_code,
        builtin_referee_path=active.builtin_referee_path,
        compiled_engine_dir=active.compiled_engine_dir,
        package_files=package,
        smoke_bots=active.ordered_smoke_bots(),
    )
    version.smoke_bot_order = list(version.smoke_bots)
    ok, report, sample_path = validate_arena_version(version)
    if not ok:
        failed = [entry for entry in report.get("checks", []) if not entry["ok"]]
        raise CommandError(f"Boomerang practice version failed validation: {failed}")
    report["checks"].append(sdk_smoke(version, public_files["player.cpp"]))
    version.validation_report = report
    version.sample_replay_path = sample_path

    with transaction.atomic():
        locked = Arena.objects.select_for_update().get(pk=arena.pk)
        if locked.active_version_id != active.pk:
            raise CommandError("Boomerang changed while practice validation was running.")
        arena.versions.filter(status=ArenaVersion.STATUS_PUBLISHED).update(status=ArenaVersion.STATUS_ARCHIVED)
        version.status = ArenaVersion.STATUS_PUBLISHED
        version.published_at = timezone.now()
        version.save()
        locked.active_version = version
        locked.save(update_fields=["active_version", "updated_at"])
    return version


def compile_member(member):
    metadata, code, manifest, files = member
    ok, errors, payload, language = validate_submission_artifact(code, manifest=manifest, language="cpp")
    if not ok:
        raise CommandError(f"{metadata['model']}: {errors}")
    bot = BotProcess(payload, language=language, cpp_sdk=manifest["cpp_sdk"], package_files=files)
    try:
        if not bot.start():
            raise CommandError(f"{metadata['model']}: {bot.error_reason}")
    finally:
        bot.close()


def install_reference(base, roster, root):
    revision = roster["revision"]
    manifest = deepcopy(base.manifest)
    manifest.update(slug=REFERENCE_SLUG, name=REFERENCE_NAME, upstream_roster_revision=revision)
    files = base.package_files
    members = [
        (metadata, (root / metadata["path"]).read_bytes().decode("utf-8"), manifest, files)
        for metadata in roster["players"]
    ]
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(compile_member, members))

    with transaction.atomic():
        arena, _ = Arena.objects.get_or_create(
            slug=REFERENCE_SLUG,
            defaults={
                "name": REFERENCE_NAME,
                "summary": "第 11 集 13 份原版公开程序在本平台的实测参照。",
                "category": "action",
                "is_builtin": True,
                "status": Arena.STATUS_PUBLISHED,
            },
        )
        arena = Arena.objects.select_for_update().select_related("active_version").get(pk=arena.pk)
        version = arena.active_version
        if version and version.manifest.get("upstream_roster_revision") != revision:
            raise CommandError("The reference arena already belongs to another revision.")
        if not version:
            version = ArenaVersion.objects.create(
                arena=arena,
                version_number=1,
                status=ArenaVersion.STATUS_PUBLISHED,
                manifest=manifest,
                brief_md=base.brief_md,
                starter_code=base.starter_code,
                builtin_referee_path=base.builtin_referee_path,
                referee_code=base.referee_code,
                compiled_engine_dir=base.compiled_engine_dir,
                package_files=files,
                smoke_bots=base.ordered_smoke_bots(),
                validation_report=base.validation_report,
                published_at=timezone.now(),
            )
            arena.active_version = version
            arena.save(update_fields=["active_version", "updated_at"])

        for metadata, code, _, _ in members:
            label = metadata["model"] + " · 原版"
            entry, created = BenchmarkEntry.objects.get_or_create(
                arena=arena,
                label=label,
                defaults={
                    "arena_version": version,
                    "model_name": metadata["model"],
                    "harness_name": metadata["harness"],
                    "prompt_version": f"ep11-{revision[:8]}",
                    "voxel_asset": VoxelAsset.objects.get(slug=metadata["voxel"]),
                    "language": "cpp",
                    "code": code,
                    "notes": "meow-ai-arena 第 11 集原版公开代码（MIT），本地实测。",
                    "status": BenchmarkEntry.STATUS_ACTIVE,
                    "suite_progress": {"status": "ready_for_tournament"},
                },
            )
            if not created and (entry.code != code or entry.arena_version_id != version.pk):
                raise CommandError(f"{label} already exists with different source.")
    return arena, len(members)


class Command(BaseCommand):
    help = "Install Boomerang practice support and import the 13 original Episode 11 bots."

    def add_arguments(self, parser):
        parser.add_argument("--run-reference", action="store_true", help="Run a local reference tournament.")
        parser.add_argument("--workers", type=int, help="Parallel matches in the reference tournament.")

    def handle(self, *args, **options):
        if not find_cxx_compiler():
            raise CommandError("Configure SANDBOX_CXX before installing the Boomerang SDK.")
        root = Path(settings.BUILTIN_ASSETS_DIR) / "boomerang_upstream"
        roster = json.loads((root / "roster.json").read_text(encoding="utf-8"))
        if len(roster["players"]) != 13:
            raise CommandError("Expected the 13 official Episode 11 submissions.")
        arena = Arena.objects.select_related("active_version").get(slug="boomerang")
        version = install_practice(arena, load_public_kit(root, roster["revision"]), roster["revision"])
        self.stdout.write(f"Boomerang practice v{version.version_number} published.")
        reference, count = install_reference(version, roster, root)
        self.stdout.write(f"{count} imported originals available in {reference.slug}.")
        if options["run_reference"]:
            config = {"modes": ["duel", "ffa4"]}
            if options["workers"] is not None:
                config["workers"] = options["workers"]
            self.stdout.write("Starting the local reference tournament.")
            run = start_benchmark_tournament(reference, config, sync=True)
            if run.status != TournamentRun.STATUS_COMPLETED or run.failed_matches:
                raise CommandError(f"Reference run #{run.pk} {run.status}: {run.error_message or run.failed_matches}")
            self.stdout.write(
                f"Reference run #{run.pk} completed {run.completed_matches}/{run.total_matches} matches."
            )
