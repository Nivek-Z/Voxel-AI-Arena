"""Export a published Arena's active version (definition, referee, starter, package_files — ZERO matches/scores!)
into `backend/builtin_assets/arenas/<slug>/` so fresh Git clones boot cleanly with empty leaderboards.
"""
import json
import shutil
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.arenas.models import Arena


class Command(BaseCommand):
    help = "Export one or more published arenas (definitions only, no matches/leaderboards) into builtin_assets/arenas/."

    def add_arguments(self, parser):
        parser.add_argument("slugs", nargs="+", help="Arena slugs to export (e.g. bridge battle)")

    def handle(self, *args, **options):
        base_dir = Path(settings.BUILTIN_ASSETS_DIR) / "arenas"
        base_dir.mkdir(parents=True, exist_ok=True)

        for slug in options["slugs"]:
            try:
                arena = Arena.objects.select_related("active_version").get(slug=slug)
            except Arena.DoesNotExist:
                raise CommandError(f"Arena '{slug}' not found.")
            ver = arena.active_version
            if not ver:
                raise CommandError(f"Arena '{slug}' has no active published version.")

            out_dir = base_dir / slug
            if out_dir.exists():
                shutil.rmtree(out_dir)
            out_dir.mkdir(parents=True, exist_ok=True)

            meta = {
                "slug": arena.slug,
                "name": arena.name,
                "summary": arena.summary,
                "category": arena.category,
                "is_builtin": True,
                "version_number": ver.version_number,
                "builtin_referee_path": ver.builtin_referee_path or "",
                "manifest": ver.manifest or {},
                "smoke_bots": ver.ordered_smoke_bots(),
            }
            (out_dir / "arena.json").write_text(
                json.dumps(meta, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            (out_dir / "brief.md").write_text(ver.brief_md or "", encoding="utf-8")
            (out_dir / "starter_code.txt").write_text(ver.starter_code or "", encoding="utf-8")
            if ver.referee_code:
                (out_dir / "referee.py").write_text(ver.referee_code, encoding="utf-8")

            pkg = ver.package_files or {}
            if pkg:
                pkg_root = out_dir / "package_files"
                for rel_path, text_content in sorted(pkg.items()):
                    clean_rel = str(rel_path).replace("\\", "/").lstrip("/")
                    if ".." in Path(clean_rel).parts:
                        continue
                    dst = pkg_root / clean_rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_text(text_content, encoding="utf-8")

            self.stdout.write(
                self.style.SUCCESS(
                    f"Exported arena '{slug}' (v{ver.version_number}, {len(pkg)} package_files) -> {out_dir}"
                )
            )
