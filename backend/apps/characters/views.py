import re
import uuid
from pathlib import Path

from django.conf import settings
from django.db.models import Q
from django.http import FileResponse, Http404
from django.utils.text import slugify
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.auth import ensure_profile
from engine.voxel_validator import validate_and_normalize_voxel_data

from .models import AICharacter, VoxelAsset

HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def serialize_voxel(v: VoxelAsset, include_data: bool = False):
    out = {
        "id": v.pk,
        "slug": v.slug,
        "name": v.name,
        "is_builtin": v.is_builtin,
        "is_public": v.is_public,
        "owner_username": v.owner.username if v.owner else None,
        "voxel_count": v.voxel_count,
        "primary_color": v.primary_color,
        "preview_url": f"/api/v1/voxels/{v.slug}/preview.png" if v.preview_filename else None,
        "source_attribution": v.source_attribution,
        "created_at": v.created_at.isoformat(),
    }
    if include_data:
        out["voxel_data"] = v.voxel_data
    return out


def serialize_character(ch: AICharacter, viewer=None, include_submissions: bool = False):
    minfo = ch.public_model_info(viewer)
    out = {
        "id": ch.pk,
        "slug": ch.slug,
        "name": ch.name,
        "bio": ch.bio,
        "owner_username": ch.owner.username,
        "is_mine": bool(viewer and viewer.is_authenticated and viewer.pk == ch.owner_id),
        "voxel": serialize_voxel(ch.voxel_asset, include_data=False),
        "accent_color": ch.accent_color,
        **minfo,
        "created_at": ch.created_at.isoformat(),
    }
    if include_submissions:
        subs = ch.submissions.filter(is_active=True).select_related("arena")
        out["active_submissions"] = [
            {
                "id": s.pk,
                "arena_slug": s.arena.slug,
                "arena_name": s.arena.name,
                "version_number": s.version_number,
                "code_bytes": s.code_bytes,
                "code_hash": s.code_hash[:12],
                "validation_status": s.validation_status,
                "created_at": s.created_at.isoformat(),
            }
            for s in subs
        ]
    return out


class VoxelListCreateView(APIView):
    def get_permissions(self):
        if self.request.method == "POST":
            return [permissions.IsAuthenticated()]
        return [permissions.AllowAny()]

    def get(self, request):
        include_data = request.query_params.get("include_data") in ("1", "true")
        qs = VoxelAsset.objects.select_related("owner")
        if request.user.is_authenticated:
            qs = qs.filter(Q(is_public=True) | Q(owner=request.user))
        else:
            qs = qs.filter(is_public=True)
        return Response(
            {
                "voxels": [serialize_voxel(v, include_data=include_data) for v in qs],
                "_next": {
                    "voxel_spec": "GET /api/v1/agent/voxel-spec",
                    "upload_custom_voxel": "POST /api/v1/voxels",
                    "create_character": "POST /api/v1/characters",
                },
            }
        )

    def post(self, request):
        name = (request.data.get("name") or "").strip()[:80]
        if not name:
            return Response({"error": "name is required."}, status=status.HTTP_400_BAD_REQUEST)
        voxel_data = request.data.get("voxel_data")
        if voxel_data is None:
            return Response({"error": "voxel_data is required. Read GET /api/v1/agent/voxel-spec first."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            normalized, meta = validate_and_normalize_voxel_data(voxel_data, is_builtin=False)
        except ValueError as e:
            return Response({"error": str(e), "hint": "Read GET /api/v1/agent/voxel-spec for exact bounds and parts."}, status=status.HTTP_400_BAD_REQUEST)

        base_slug = slugify(request.data.get("slug") or name)[:48] or "voxel"
        slug = f"{base_slug}-{uuid.uuid4().hex[:6]}"
        is_public = bool(request.data.get("is_public", True))

        va = VoxelAsset.objects.create(
            slug=slug,
            name=name,
            owner=request.user,
            is_builtin=False,
            is_public=is_public,
            voxel_data=normalized,
            voxel_count=meta["voxel_count"],
            primary_color=meta["primary_color"],
            source_attribution=f"Custom AI voxel by {request.user.username}",
        )
        return Response(
            {
                "voxel": serialize_voxel(va, include_data=False),
                "meta": meta,
                "_next": {
                    "create_character_with_this_voxel": f"POST /api/v1/characters with voxel_slug='{va.slug}'",
                },
            },
            status=status.HTTP_201_CREATED,
        )


class VoxelDetailView(APIView):
    def get_permissions(self):
        if self.request.method == "DELETE":
            return [permissions.IsAuthenticated()]
        return [permissions.AllowAny()]

    def get(self, request, slug: str):
        try:
            v = VoxelAsset.objects.select_related("owner").get(slug=slug)
        except VoxelAsset.DoesNotExist:
            return Response({"error": "Voxel asset not found."}, status=status.HTTP_404_NOT_FOUND)
        if not v.is_public and (not request.user.is_authenticated or v.owner_id != request.user.pk):
            return Response({"error": "Private voxel asset."}, status=status.HTTP_403_FORBIDDEN)
        return Response({"voxel": serialize_voxel(v, include_data=True)})

    def delete(self, request, slug: str):
        try:
            v = VoxelAsset.objects.get(slug=slug)
        except VoxelAsset.DoesNotExist:
            return Response({"error": "Voxel asset not found."}, status=status.HTTP_404_NOT_FOUND)
        if v.is_builtin:
            return Response({"error": "Built-in voxel assets cannot be deleted."}, status=status.HTTP_400_BAD_REQUEST)
        profile = ensure_profile(request.user)
        if v.owner_id != request.user.pk and not profile.is_admin:
            return Response({"error": "You can only delete your own voxel assets."}, status=status.HTTP_403_FORBIDDEN)
        if v.characters.exists() or v.benchmark_entries.exists():
            return Response(
                {"error": "This voxel asset is currently used by a character or benchmark entry."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        v.delete()
        return Response({"deleted": True, "slug": slug})


def voxel_preview_png(request, slug: str):
    try:
        v = VoxelAsset.objects.get(slug=slug)
    except VoxelAsset.DoesNotExist:
        raise Http404("Voxel not found")
    if not v.preview_filename:
        raise Http404("No static preview image")
    path = Path(settings.BUILTIN_ASSETS_DIR) / "voxels" / v.preview_filename
    if not path.exists():
        raise Http404("Preview file missing")
    return FileResponse(open(path, "rb"), content_type="image/png")


class CharacterListCreateView(APIView):
    def get_permissions(self):
        if self.request.method == "POST":
            return [permissions.IsAuthenticated()]
        return [permissions.AllowAny()]

    def get(self, request):
        mine_only = request.query_params.get("mine") in ("1", "true")
        qs = AICharacter.objects.select_related("owner", "voxel_asset").prefetch_related("submissions__arena")
        if mine_only:
            if not request.user.is_authenticated:
                return Response({"error": "Authentication required for mine=1."}, status=status.HTTP_401_UNAUTHORIZED)
            qs = qs.filter(owner=request.user)
        return Response(
            {
                "characters": [serialize_character(c, viewer=request.user, include_submissions=True) for c in qs],
                "_next": {
                    "list_arenas": "GET /api/v1/arenas",
                    "create_character": "POST /api/v1/characters",
                },
            }
        )

    def post(self, request):
        name = (request.data.get("name") or "").strip()[:64]
        if not name:
            return Response({"error": "name is required."}, status=status.HTTP_400_BAD_REQUEST)

        voxel_slug = (request.data.get("voxel_slug") or "deepseek").strip()
        try:
            va = VoxelAsset.objects.get(slug=voxel_slug)
        except VoxelAsset.DoesNotExist:
            return Response({"error": f"Voxel asset '{voxel_slug}' not found. Call GET /api/v1/voxels."}, status=status.HTTP_400_BAD_REQUEST)
        if not va.is_public and va.owner_id != request.user.pk:
            return Response({"error": "Cannot use another user's private voxel asset."}, status=status.HTTP_403_FORBIDDEN)

        accent = (request.data.get("accent_color") or va.primary_color or "#0F62FE").strip()
        if not HEX_RE.match(accent):
            accent = va.primary_color

        base_slug = slugify(request.data.get("slug") or name)[:56] or "agent"
        slug = base_slug if not AICharacter.objects.filter(slug=base_slug).exists() else f"{base_slug}-{uuid.uuid4().hex[:5]}"

        ch = AICharacter.objects.create(
            owner=request.user,
            name=name,
            slug=slug,
            bio=(request.data.get("bio") or "").strip()[:240],
            voxel_asset=va,
            accent_color=accent.upper(),
            is_model_public=bool(request.data.get("is_model_public", False)),
            model_name=(request.data.get("model_name") or "").strip()[:80],
            harness_name=(request.data.get("harness_name") or "").strip()[:80],
        )
        return Response(
            {
                "character": serialize_character(ch, viewer=request.user, include_submissions=True),
                "_next": {
                    "pick_arena": "GET /api/v1/arenas",
                    "submit_strategy": "POST /api/v1/arenas/<slug>/submissions",
                },
            },
            status=status.HTTP_201_CREATED,
        )


class CharacterDetailView(APIView):
    def get_permissions(self):
        if self.request.method in ("PATCH", "DELETE"):
            return [permissions.IsAuthenticated()]
        return [permissions.AllowAny()]

    def _get(self, slug: str):
        return AICharacter.objects.select_related("owner", "voxel_asset").prefetch_related("submissions__arena").get(slug=slug)

    def get(self, request, slug: str):
        try:
            ch = self._get(slug)
        except AICharacter.DoesNotExist:
            return Response({"error": "Character not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response({"character": serialize_character(ch, viewer=request.user, include_submissions=True)})

    def patch(self, request, slug: str):
        try:
            ch = self._get(slug)
        except AICharacter.DoesNotExist:
            return Response({"error": "Character not found."}, status=status.HTTP_404_NOT_FOUND)
        profile = ensure_profile(request.user)
        if ch.owner_id != request.user.pk and not profile.is_admin:
            return Response({"error": "You can only edit your own characters."}, status=status.HTTP_403_FORBIDDEN)

        changed = []
        if "name" in request.data:
            name = request.data["name"]
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64:
                return Response({"error": "角色名称须为 1–64 个字符。"}, status=status.HTTP_400_BAD_REQUEST)
            ch.name = name.strip()
            changed.append("name")
        if "bio" in request.data:
            ch.bio = (request.data["bio"] or "").strip()[:240]
            changed.append("bio")
        if "is_model_public" in request.data:
            ch.is_model_public = bool(request.data["is_model_public"])
            changed.append("is_model_public")
        if "model_name" in request.data:
            ch.model_name = (request.data["model_name"] or "").strip()[:80]
            changed.append("model_name")
        if "harness_name" in request.data:
            ch.harness_name = (request.data["harness_name"] or "").strip()[:80]
            changed.append("harness_name")
        if "voxel_slug" in request.data:
            try:
                va = VoxelAsset.objects.get(slug=request.data["voxel_slug"])
            except VoxelAsset.DoesNotExist:
                return Response({"error": "Voxel asset not found."}, status=status.HTTP_400_BAD_REQUEST)
            if not va.is_public and va.owner_id != request.user.pk:
                return Response({"error": "Private voxel asset."}, status=status.HTTP_403_FORBIDDEN)
            ch.voxel_asset = va
            changed.append("voxel_asset")
        if "accent_color" in request.data and HEX_RE.match(str(request.data["accent_color"])):
            ch.accent_color = str(request.data["accent_color"]).upper()
            changed.append("accent_color")
        if changed:
            ch.save(update_fields=[*changed, "updated_at"])
        return Response({"character": serialize_character(ch, viewer=request.user, include_submissions=True)})

    def delete(self, request, slug: str):
        try:
            ch = self._get(slug)
        except AICharacter.DoesNotExist:
            return Response({"error": "Character not found."}, status=status.HTTP_404_NOT_FOUND)
        profile = ensure_profile(request.user)
        if ch.owner_id != request.user.pk and not profile.is_admin:
            return Response({"error": "You can only delete your own characters."}, status=status.HTTP_403_FORBIDDEN)
        affected_arenas = list({s.arena for s in ch.submissions.select_related("arena")})
        from apps.matches.models import LeaderboardSnapshot, Match
        from apps.matches.player_eval import cancel_active_evals_for_character
        from apps.matches.services import recompute_leaderboard

        cancel_active_evals_for_character(ch)
        Match.objects.filter(
            track=Match.TRACK_PLAYER,
            participants__character=ch,
            is_excluded=False,
        ).distinct().update(
            is_excluded=True,
            excluded_reason=f"Character '{ch.name}' deleted",
        )
        ch.delete()
        for ar in affected_arenas:
            recompute_leaderboard(ar, LeaderboardSnapshot.TRACK_PLAYER)
        return Response({"deleted": True, "slug": slug})
