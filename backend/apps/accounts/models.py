import hashlib
import secrets
from django.contrib.auth.models import User
from django.db import models


class UserProfile(models.Model):
    ROLE_PLAYER = "player"
    ROLE_ADMIN = "admin"
    ROLE_CHOICES = [
        (ROLE_PLAYER, "Player"),
        (ROLE_ADMIN, "Admin"),
    ]

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    role = models.CharField(max_length=16, choices=ROLE_CHOICES, default=ROLE_PLAYER)
    display_name = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def is_admin(self) -> bool:
        return self.role == self.ROLE_ADMIN or self.user.is_staff or self.user.is_superuser

    def __str__(self) -> str:
        return f"{self.user.username} ({self.role})"


class APIKey(models.Model):
    KIND_SESSION = "session"
    KIND_AGENT = "agent"
    KIND_CHOICES = [
        (KIND_SESSION, "Browser Session"),
        (KIND_AGENT, "External Harness API Key"),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="api_keys")
    name = models.CharField(max_length=80)
    kind = models.CharField(max_length=16, choices=KIND_CHOICES, default=KIND_AGENT)
    prefix = models.CharField(max_length=20, db_index=True)
    key_hash = models.CharField(max_length=64, unique=True)
    scopes = models.JSONField(default=list)  # e.g. ["agent"] or ["agent", "admin"]
    is_active = models.BooleanField(default=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @classmethod
    def hash_raw(cls, raw_key: str) -> str:
        return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

    @classmethod
    def issue(cls, user: User, name: str, kind: str = KIND_AGENT, scopes=None):
        if scopes is None:
            is_adm = hasattr(user, "profile") and user.profile.is_admin or user.is_staff
            scopes = ["agent", "admin"] if is_adm else ["agent"]
        tag = "vaa_sk_" if kind == cls.KIND_AGENT else "vaa_tok_"
        raw = tag + secrets.token_urlsafe(32)
        obj = cls.objects.create(
            user=user,
            name=name,
            kind=kind,
            prefix=raw[:16],
            key_hash=cls.hash_raw(raw),
            scopes=scopes,
        )
        return obj, raw

    def has_scope(self, scope: str) -> bool:
        return scope in (self.scopes or [])

    def __str__(self) -> str:
        return f"{self.name} ({self.prefix}...)"
