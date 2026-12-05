import hashlib
from django.contrib.auth.models import User
from django.db import models

from apps.characters.models import AICharacter


class Arena(models.Model):
    STATUS_DRAFT = "draft"
    STATUS_PUBLISHED = "published"
    STATUS_ARCHIVED = "archived"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Draft"),
        (STATUS_PUBLISHED, "Published"),
        (STATUS_ARCHIVED, "Archived"),
    ]

    slug = models.SlugField(max_length=64, unique=True)
    name = models.CharField(max_length=80)
    summary = models.CharField(max_length=240)
    category = models.CharField(max_length=32, default="action")
    is_builtin = models.BooleanField(default=False)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_DRAFT, db_index=True)
    active_version = models.ForeignKey(
        "ArenaVersion",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="created_arenas")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_builtin", "name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.slug})"


class ArenaVersion(models.Model):
    STATUS_DRAFT = "draft"
    STATUS_VALIDATED = "validated"
    STATUS_FAILED = "failed"
    STATUS_PUBLISHED = "published"
    STATUS_ARCHIVED = "archived"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Draft"),
        (STATUS_VALIDATED, "Validated"),
        (STATUS_FAILED, "Failed"),
        (STATUS_PUBLISHED, "Published"),
        (STATUS_ARCHIVED, "Archived"),
    ]

    arena = models.ForeignKey(Arena, on_delete=models.CASCADE, related_name="versions")
    version_number = models.IntegerField(default=1)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_DRAFT, db_index=True)
    manifest = models.JSONField(default=dict)
    brief_md = models.TextField()
    starter_code = models.TextField()
    referee_code = models.TextField(blank=True)
    builtin_referee_path = models.CharField(max_length=160, blank=True)
    package_files = models.JSONField(default=dict, blank=True)  # {rel_path: text_content} for C++ engine sources, SDK headers, workloads, viewer.html
    compiled_engine_dir = models.CharField(max_length=255, blank=True)
    smoke_bots = models.JSONField(default=dict)  # {name: code_or_bundle}
    smoke_bot_order = models.JSONField(default=list, editable=False)
    validation_report = models.JSONField(default=dict)
    sample_replay_path = models.CharField(max_length=255, blank=True)
    sample_replays = models.JSONField(default=dict, blank=True)  # {mode_key: rel_replay_path} for multi-mode preview!
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="arena_versions")
    published_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="published_arena_versions")
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("arena", "version_number")]
        ordering = ["-version_number"]

    def save(self, *args, **kwargs):
        update_fields = kwargs.get("update_fields")
        if self._state.adding or (update_fields is not None and "smoke_bots" in update_fields):
            self.smoke_bot_order = list(self.smoke_bots) if isinstance(self.smoke_bots, dict) else []
            if update_fields is not None:
                kwargs["update_fields"] = set(update_fields) | {"smoke_bot_order"}
        super().save(*args, **kwargs)

    def ordered_smoke_bots(self):
        bots = self.smoke_bots or {}
        ordered = {name: bots[name] for name in self.smoke_bot_order if name in bots}
        ordered.update(bots)
        return ordered

    def get_mode(self, mode_key: str):
        for m in self.manifest.get("modes", []):
            if m.get("key") == mode_key:
                return m
        return None

    def default_mode_key(self) -> str:
        modes = self.manifest.get("modes", [])
        return modes[0]["key"] if modes else "default"

    def __str__(self) -> str:
        return f"{self.arena.slug} v{self.version_number} ({self.status})"


class Submission(models.Model):
    STATUS_PASSED = "passed"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_PASSED, "Passed"),
        (STATUS_FAILED, "Failed"),
    ]

    character = models.ForeignKey(AICharacter, on_delete=models.CASCADE, related_name="submissions")
    arena = models.ForeignKey(Arena, on_delete=models.CASCADE, related_name="submissions")
    arena_version = models.ForeignKey(ArenaVersion, on_delete=models.CASCADE, related_name="submissions")
    version_number = models.IntegerField(default=1)
    language = models.CharField(max_length=24, default="python", blank=True)  # python | cpp | json | bundle
    code = models.TextField()
    code_hash = models.CharField(max_length=64, db_index=True)
    code_bytes = models.IntegerField(default=0)
    notes = models.CharField(max_length=240, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    validation_status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PASSED)
    validation_report = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        encoded = (self.code or "").encode("utf-8")
        self.code_bytes = len(encoded)
        self.code_hash = hashlib.sha256(encoded).hexdigest()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.character.name} @ {self.arena.slug} r{self.version_number}"
