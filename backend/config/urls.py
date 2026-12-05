import mimetypes
from pathlib import Path

from django.conf import settings
from django.contrib import admin
from django.http import FileResponse, HttpResponse, JsonResponse
from django.urls import path, re_path
from django.views.generic import RedirectView

from apps.arenas.models import ArenaVersion

from apps.accounts.avatars import AvatarUploadView, avatar_image
from apps.accounts.views import (
    APIKeyListCreateView,
    APIKeyRevokeView,
    BindEmailView,
    ChangePasswordView,
    EmailCodeView,
    LoginView,
    LogoutView,
    MeView,
    RegisterView,
    ResetPasswordView,
)
from apps.arenas.agent_views import (
    AdminArenaAuthoringSpecView,
    AdminArenaDraftDetailView,
    AdminArenaDraftListCreateView,
    AdminArenaDraftPreviewReplayView,
    AdminArenaDraftPublishView,
    AdminArenaDraftValidateView,
    AdminArenaVersionPromptView,
    AdminBenchmarkCreateView,
    AdminBenchmarkDeleteView,
    AgentGuideView,
    AgentVoxelSpecView,
)
from apps.arenas.views import (
    ArenaBriefView,
    ArenaDetailView,
    ArenaDryRunView,
    ArenaListView,
    ArenaPracticeKitView,
    ArenaStarterView,
    SubmissionListCreateView,
)
from apps.characters.views import (
    CharacterDetailView,
    CharacterListCreateView,
    VoxelDetailView,
    VoxelListCreateView,
    voxel_preview_png,
)
from apps.matches.ticket_views import (
    AdminBenchmarkDeleteAndRerunSlotView,
    AdminBenchmarkPlanView,
    AdminBenchmarkRunTournamentView,
    AdminBenchmarkSlotCreateView,
    AdminBenchmarkSlotReissueView,
    AdminBenchmarkTournamentSchemaView,
    AdminTournamentRunCancelView,
    AdminTournamentRunDetailView,
    BenchmarkTicketDryRunView,
    BenchmarkTicketInfoView,
    BenchmarkTicketPracticeKitView,
    BenchmarkTicketSubmitView,
)
from apps.matches.views import (
    ArenaBenchmarkListView,
    ArenaLeaderboardView,
    ChallengeBenchmarkView,
    MatchDetailView,
    MatchListView,
    MatchReplayView,
    PlayerEvalPlanView,
    PlayerEvalRunCancelView,
    PlayerEvalRunDetailView,
    PlayerEvalRunListCreateView,
    ReplayTakeoverStartView,
    ReplayTakeoverView,
)


def spa_index(request):
    index_path = Path(settings.FRONTEND_DIST) / "index.html"
    if index_path.exists():
        return FileResponse(open(index_path, "rb"), content_type="text/html; charset=utf-8")
    return HttpResponse(
        "<h1>Voxel AI Arena API</h1><p>Frontend not built yet. Visit <a href='/api/v1/agent/guide'>/api/v1/agent/guide</a>.</p>",
        content_type="text/html; charset=utf-8",
    )


def spa_asset(request, filepath: str):
    target = (Path(settings.FRONTEND_DIST) / "assets" / filepath).resolve()
    assets_root = (Path(settings.FRONTEND_DIST) / "assets").resolve()
    if str(target).startswith(str(assets_root)) and target.is_file():
        ctype = "application/javascript" if target.suffix == ".js" else ("text/css" if target.suffix == ".css" else "application/octet-stream")
        return FileResponse(open(target, "rb"), content_type=ctype)
    return HttpResponse(status=404)


def spa_public_file(request, filename: str):
    if "/" in filename or "\\" in filename or ".." in filename:
        return HttpResponse(status=404)
    target = (Path(settings.FRONTEND_DIST) / filename).resolve()
    dist_root = Path(settings.FRONTEND_DIST).resolve()
    if str(target).startswith(str(dist_root)) and target.is_file():
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if target.suffix.lower() == ".svg":
            ctype = "image/svg+xml"
        resp = FileResponse(open(target, "rb"), content_type=ctype)
        resp["Cache-Control"] = "public, max-age=3600"
        return resp
    return HttpResponse(status=404)


def spa_favicon(request):
    return spa_public_file(request, "favicon.svg")


def three_runtime_asset(request, filepath: str):
    """Serve platform-hosted Three.js ES modules & postprocessing addons for pluggable arena viewers."""
    three_root = (Path(settings.PROJECT_ROOT) / "frontend" / "node_modules" / "three").resolve()
    target = (three_root / filepath).resolve()
    if str(target).startswith(str(three_root)) and target.is_file():
        ctype = "application/javascript; charset=utf-8" if target.suffix in (".js", ".mjs") else (mimetypes.guess_type(str(target))[0] or "application/octet-stream")
        resp = FileResponse(open(target, "rb"), content_type=ctype)
        resp["Cache-Control"] = "public, max-age=86400"
        return resp
    return HttpResponse(status=404)


def arena_version_viewer_asset(request, version_id: int, filepath: str):
    """Serve read-only viewer HTML/JS/CSS/JSON assets strictly under `viewer/` in ArenaVersion.package_files."""
    norm_path = str(filepath or "").replace("\\", "/").lstrip("/")
    path_parts = Path(norm_path).parts
    if not norm_path.startswith("viewer/") or ".." in path_parts:
        return HttpResponse(status=403)
    try:
        ver = ArenaVersion.objects.only("package_files").get(pk=version_id)
    except ArenaVersion.DoesNotExist:
        return HttpResponse(status=404)
    pkg = ver.package_files or {}
    content = pkg.get(norm_path)
    if content is None:
        return HttpResponse(status=404)
    ext = Path(norm_path).suffix.lower()
    if ext not in (".html", ".htm", ".js", ".mjs", ".css", ".svg", ".json"):
        return HttpResponse(status=403)
    ctype = {
        ".html": "text/html; charset=utf-8",
        ".htm": "text/html; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".mjs": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".svg": "image/svg+xml",
        ".json": "application/json; charset=utf-8",
    }[ext]
    resp = HttpResponse(content, content_type=ctype)
    resp["X-Frame-Options"] = "SAMEORIGIN"
    return resp


def api_not_found(request, path_rest: str = ""):
    return JsonResponse({"error": f"API endpoint '/api/{path_rest}' not found."}, status=404)


account_password_settings = RedirectView.as_view(url="/?account=password")

urlpatterns = [
    path("django-admin/password_change/", account_password_settings, name="account-password-settings"),
    path("django-admin/auth/user/<path:object_id>/password/", account_password_settings),
    path("django-admin/", admin.site.urls),
    # Auth & API Keys
    path("api/v1/auth/register", RegisterView.as_view()),
    path("api/v1/auth/login", LoginView.as_view()),
    path("api/v1/auth/logout", LogoutView.as_view()),
    path("api/v1/auth/me", MeView.as_view()),
    path("api/v1/auth/email-code", EmailCodeView.as_view()),
    path("api/v1/auth/email/bind", BindEmailView.as_view()),
    path("api/v1/auth/password/reset", ResetPasswordView.as_view()),
    path("api/v1/auth/password/change", ChangePasswordView.as_view()),
    path("api/v1/auth/avatar", AvatarUploadView.as_view()),
    path("api/v1/avatars/<uuid:revision>.png", avatar_image),
    path("api/v1/auth/api-keys", APIKeyListCreateView.as_view()),
    path("api/v1/auth/api-keys/<int:key_id>", APIKeyRevokeView.as_view()),
    # Progressive Disclosure Agent Entrypoints
    path("api/v1/agent/guide", AgentGuideView.as_view()),
    path("api/v1/agent/voxel-spec", AgentVoxelSpecView.as_view()),
    # Voxels & Characters
    path("api/v1/voxels", VoxelListCreateView.as_view()),
    path("api/v1/voxels/<slug:slug>", VoxelDetailView.as_view()),
    path("api/v1/voxels/<slug:slug>/preview.png", voxel_preview_png),
    path("api/v1/characters", CharacterListCreateView.as_view()),
    path("api/v1/characters/<slug:slug>", CharacterDetailView.as_view()),
    # Arenas, Progressive Brief/Starter, Dry-Run, Submissions
    path("api/v1/arenas", ArenaListView.as_view()),
    path("api/v1/arenas/<slug:slug>", ArenaDetailView.as_view()),
    path("api/v1/arenas/<slug:slug>/brief", ArenaBriefView.as_view()),
    path("api/v1/arenas/<slug:slug>/starter", ArenaStarterView.as_view()),
    path("api/v1/arenas/<slug:slug>/practice-kit.zip", ArenaPracticeKitView.as_view()),
    path("api/v1/arenas/<slug:slug>/dry-run", ArenaDryRunView.as_view()),
    path("api/v1/arenas/<slug:slug>/submissions", SubmissionListCreateView.as_view()),
    # Leaderboards, Player Anchor Evaluation, Challenges, Replays
    path("api/v1/arenas/<slug:slug>/leaderboard", ArenaLeaderboardView.as_view()),
    path("api/v1/arenas/<slug:slug>/benchmarks", ArenaBenchmarkListView.as_view()),
    path("api/v1/arenas/<slug:slug>/player-eval/plan", PlayerEvalPlanView.as_view()),
    path("api/v1/arenas/<slug:slug>/player-eval", PlayerEvalRunListCreateView.as_view()),
    path("api/v1/player-eval-runs/<int:run_id>", PlayerEvalRunDetailView.as_view()),
    path("api/v1/player-eval-runs/<int:run_id>/cancel", PlayerEvalRunCancelView.as_view()),
    path("api/v1/arenas/<slug:slug>/matches/challenge-benchmark", ChallengeBenchmarkView.as_view()),
    path("api/v1/matches", MatchListView.as_view()),
    path("api/v1/matches/<int:match_id>", MatchDetailView.as_view()),
    path("api/v1/matches/<int:match_id>/replay", MatchReplayView.as_view()),
    path("api/v1/matches/<int:match_id>/takeover", ReplayTakeoverStartView.as_view()),
    path("api/v1/replay-takeovers/<uuid:session_id>", ReplayTakeoverView.as_view()),
    # Least-privilege Admin Benchmark Tickets (for external tested AI)
    path("api/v1/benchmark-ticket", BenchmarkTicketInfoView.as_view()),
    path("api/v1/benchmark-ticket/practice-kit.zip", BenchmarkTicketPracticeKitView.as_view()),
    path("api/v1/benchmark-ticket/dry-run", BenchmarkTicketDryRunView.as_view()),
    path("api/v1/benchmark-ticket/submit", BenchmarkTicketSubmitView.as_view()),
    # Admin: AI Arena Authoring Gate & Benchmark Suite Management
    path("api/v1/admin/arena-authoring-spec", AdminArenaAuthoringSpecView.as_view()),
    path("api/v1/admin/arenas/drafts", AdminArenaDraftListCreateView.as_view()),
    path("api/v1/admin/arenas/drafts/<int:version_id>", AdminArenaDraftDetailView.as_view()),
    path("api/v1/admin/arenas/drafts/<int:version_id>/validate", AdminArenaDraftValidateView.as_view()),
    path("api/v1/admin/arenas/drafts/<int:version_id>/preview-replay", AdminArenaDraftPreviewReplayView.as_view()),
    path("api/v1/admin/arenas/drafts/<int:version_id>/publish", AdminArenaDraftPublishView.as_view()),
    path("api/v1/admin/arenas/versions/<int:version_id>/prompt", AdminArenaVersionPromptView.as_view()),
    path("api/v1/admin/arenas/<slug:slug>/benchmark-slots", AdminBenchmarkSlotCreateView.as_view()),
    path("api/v1/admin/arenas/<slug:slug>/benchmarks/tournament-schema", AdminBenchmarkTournamentSchemaView.as_view()),
    path("api/v1/admin/arenas/<slug:slug>/benchmarks/plan", AdminBenchmarkPlanView.as_view()),
    path("api/v1/admin/arenas/<slug:slug>/benchmarks/run-tournament", AdminBenchmarkRunTournamentView.as_view()),
    path("api/v1/admin/tournaments/<int:run_id>", AdminTournamentRunDetailView.as_view()),
    path("api/v1/admin/tournaments/<int:run_id>/cancel", AdminTournamentRunCancelView.as_view()),
    path("api/v1/admin/benchmarks/<int:entry_id>/reissue-ticket", AdminBenchmarkSlotReissueView.as_view()),
    path("api/v1/admin/benchmarks/<int:entry_id>/delete-and-rerun-slot", AdminBenchmarkDeleteAndRerunSlotView.as_view()),
    path("api/v1/admin/arenas/<slug:slug>/benchmarks", AdminBenchmarkCreateView.as_view()),
    path("api/v1/admin/benchmarks/<int:entry_id>", AdminBenchmarkDeleteView.as_view()),
    # Hosted Three.js runtime & pluggable ArenaVersion viewer assets
    path("runtime/three/<path:filepath>", three_runtime_asset),
    path("api/v1/arenas/versions/<int:version_id>/assets/<path:filepath>", arena_version_viewer_asset),
    re_path(r"^api/(?P<path_rest>.*)$", api_not_found),
    # Built Vue SPA assets & fallback
    path("favicon.svg", spa_favicon),
    path("favicon.ico", spa_favicon),
    path("fish-closed.png", spa_public_file, {"filename": "fish-closed.png"}),
    path("fish-open.png", spa_public_file, {"filename": "fish-open.png"}),
    re_path(r"^assets/(?P<filepath>.+)$", spa_asset),
    re_path(r"^(?!api/|django-admin/|runtime/).*$", spa_index),
]
