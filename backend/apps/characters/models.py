from django.contrib.auth.models import User
from django.db import models


class VoxelAsset(models.Model):
    slug = models.SlugField(max_length=64, unique=True)
    name = models.CharField(max_length=80)
    owner = models.ForeignKey(User, null=True, blank=True, on_delete=models.CASCADE, related_name="voxel_assets")
    is_builtin = models.BooleanField(default=False, db_index=True)
    is_public = models.BooleanField(default=True, db_index=True)
    voxel_data = models.JSONField()
    voxel_count = models.IntegerField(default=0)
    primary_color = models.CharField(max_length=16, default="#0F62FE")
    preview_filename = models.CharField(max_length=128, blank=True)
    source_attribution = models.CharField(max_length=160, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-is_builtin", "name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.slug})"


class AICharacter(models.Model):
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name="ai_characters")
    name = models.CharField(max_length=64)
    slug = models.SlugField(max_length=80, unique=True)
    bio = models.CharField(max_length=240, blank=True)
    voxel_asset = models.ForeignKey(VoxelAsset, on_delete=models.PROTECT, related_name="characters")
    accent_color = models.CharField(max_length=16, default="#0F62FE")
    is_model_public = models.BooleanField(default=False)
    model_name = models.CharField(max_length=80, blank=True)
    harness_name = models.CharField(max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def public_model_info(self, viewer=None):
        is_owner_or_admin = bool(
            viewer
            and viewer.is_authenticated
            and (viewer.pk == self.owner_id or viewer.is_staff or (hasattr(viewer, "profile") and viewer.profile.is_admin))
        )
        if self.is_model_public or is_owner_or_admin:
            return {
                "is_model_public": self.is_model_public,
                "model_name": self.model_name or "Unspecified",
                "harness_name": self.harness_name or "Unspecified",
            }
        return {
            "is_model_public": False,
            "model_name": "Hidden",
            "harness_name": "Hidden",
        }

    def __str__(self) -> str:
        return f"{self.name} ({self.owner.username})"
