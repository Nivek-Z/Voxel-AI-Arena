import hashlib
import secrets
from django.contrib.auth.models import User
from django.db import models

from apps.arenas.models import Arena, ArenaVersion, Submission
from apps.characters.models import AICharacter, VoxelAsset


class BenchmarkEntry(models.Model):
    STATUS_PENDING = "pending_submission"
    STATUS_RUNNING = "running"
    STATUS_ACTIVE = "active"
    STATUS_DELETED = "deleted"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending AI Submission"),
        (STATUS_RUNNING, "Running"),
        (STATUS_ACTIVE, "Active"),
        (STATUS_DELETED, "Deleted"),
    ]

    arena = models.ForeignKey(Arena, on_delete=models.CASCADE, related_name="benchmark_entries")
    arena_version = models.ForeignKey(ArenaVersion, on_delete=models.CASCADE, related_name="benchmark_entries")
    label = models.CharField(max_length=80)
    model_name = models.CharField(max_length=80)
    harness_name = models.CharField(max_length=80)
    prompt_version = models.CharField(max_length=64, default="v1")
    prompt_hash = models.CharField(max_length=64, blank=True)
    voxel_asset = models.ForeignKey(VoxelAsset, on_delete=models.PROTECT, related_name="benchmark_entries")
    accent_color = models.CharField(max_length=16, default="#0F62FE")
    language = models.CharField(max_length=24, default="python", blank=True)  # python | cpp | json | bundle
    code = models.TextField(blank=True, default="")
    code_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)
    code_bytes = models.IntegerField(default=0)
    notes = models.CharField(max_length=240, blank=True)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default=STATUS_ACTIVE, db_index=True)
    allow_custom_voxel = models.BooleanField(default=False)
    ticket_prefix = models.CharField(max_length=24, blank=True, db_index=True)
    ticket_hash = models.CharField(max_length=64, blank=True, db_index=True)
    ticket_consumed_at = models.DateTimeField(null=True, blank=True)
    suite_progress = models.JSONField(default=dict)
    rerun_of = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="reruns")
    deleted_at = models.DateTimeField(null=True, blank=True)
    delete_reason = models.CharField(max_length=240, blank=True)
    deleted_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="deleted_benchmarks")
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="created_benchmarks")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    @classmethod
    def hash_ticket(cls, raw_ticket: str) -> str:
        return hashlib.sha256(raw_ticket.encode("utf-8")).hexdigest()

    def issue_ticket(self) -> str:
        raw = "vaa_bt_" + secrets.token_urlsafe(32)
        self.ticket_prefix = raw[:16]
        self.ticket_hash = self.hash_ticket(raw)
        self.ticket_consumed_at = None
        self.save(update_fields=["ticket_prefix", "ticket_hash", "ticket_consumed_at"])
        return raw

    def save(self, *args, **kwargs):
        encoded = (self.code or "").encode("utf-8")
        self.code_bytes = len(encoded)
        self.code_hash = hashlib.sha256(encoded).hexdigest() if encoded else ""
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"[{self.arena.slug}] {self.label} ({self.model_name} + {self.harness_name})"


class TournamentRun(models.Model):
    """Persistent, game-agnostic record of a Full-Roster Admin Benchmark Tournament.

    Tracks dynamic manifest-driven configuration (selected modes, maps/scenarios, seeds,
    seat rotations, custom overrides) and live async execution progress.
    """
    STATUS_PENDING = "pending"
    STATUS_RUNNING = "running"
    STATUS_COMPLETED = "completed"
    STATUS_CANCELLED = "cancelled"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_RUNNING, "Running"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_CANCELLED, "Cancelled"),
        (STATUS_FAILED, "Failed"),
    ]

    arena = models.ForeignKey(Arena, on_delete=models.CASCADE, related_name="tournament_runs")
    arena_version = models.ForeignKey(ArenaVersion, on_delete=models.CASCADE, related_name="tournament_runs")
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING, db_index=True)
    config = models.JSONField(default=dict)  # selected modes, scenarios, seeds, swap_seats, rotations, max_pods, roster_ids
    roster_size = models.IntegerField(default=0)
    total_matches = models.IntegerField(default=0)
    completed_matches = models.IntegerField(default=0)
    failed_matches = models.IntegerField(default=0)
    superseded_matches = models.IntegerField(default=0)
    per_mode_progress = models.JSONField(default=dict)  # {mode_key: {total, completed, failed}}
    skipped_modes = models.JSONField(default=dict)
    current_label = models.CharField(max_length=160, blank=True)
    error_message = models.TextField(blank=True)
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="tournament_runs")
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"TournamentRun #{self.pk} [{self.arena.slug}] ({self.status} {self.completed_matches}/{self.total_matches})"


class PlayerEvalRun(models.Model):
    """Persistent, game-agnostic record of a Player's Anchor Evaluation Run (with live async progress).

    Evaluates a player's latest active Submission against the Official Admin Benchmark roster
    (for PvP arenas) or the official scenario suite (for solo/engineering arenas).
    On completion, atomically supersedes the character's older player_ranked matches and updates
    the Player Leaderboard cleanly. Safe cancellation preserves the previous leaderboard score.
    """
    STATUS_PENDING = "pending"
    STATUS_RUNNING = "running"
    STATUS_COMPLETED = "completed"
    STATUS_CANCELLED = "cancelled"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_RUNNING, "Running"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_CANCELLED, "Cancelled"),
        (STATUS_FAILED, "Failed"),
    ]

    arena = models.ForeignKey(Arena, on_delete=models.CASCADE, related_name="player_eval_runs")
    arena_version = models.ForeignKey(ArenaVersion, on_delete=models.CASCADE, related_name="player_eval_runs")
    character = models.ForeignKey(AICharacter, on_delete=models.CASCADE, related_name="eval_runs")
    submission = models.ForeignKey(Submission, on_delete=models.CASCADE, related_name="eval_runs")
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING, db_index=True)
    config = models.JSONField(default=dict)  # modes, scenarios, seeds, anchor_ids, workers
    anchor_count = models.IntegerField(default=0)
    total_matches = models.IntegerField(default=0)
    completed_matches = models.IntegerField(default=0)
    failed_matches = models.IntegerField(default=0)
    superseded_matches = models.IntegerField(default=0)
    per_mode_progress = models.JSONField(default=dict)
    skipped_modes = models.JSONField(default=dict)
    current_label = models.CharField(max_length=160, blank=True)
    error_message = models.TextField(blank=True)
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="player_eval_runs")
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"PlayerEvalRun #{self.pk} [{self.arena.slug}] {self.character.name} ({self.status} {self.completed_matches}/{self.total_matches})"


class Match(models.Model):
    TRACK_PLAYER = "player_ranked"
    TRACK_CHALLENGE = "player_vs_official"
    TRACK_BENCHMARK = "admin_benchmark"
    TRACK_DRY_RUN = "dry_run"
    TRACK_CHOICES = [
        (TRACK_PLAYER, "Player Ranked"),
        (TRACK_CHALLENGE, "Player vs Official Benchmark"),
        (TRACK_BENCHMARK, "Admin Benchmark"),
        (TRACK_DRY_RUN, "Dry Run"),
    ]

    STATUS_PENDING = "pending"
    STATUS_RUNNING = "running"
    STATUS_COMPLETED = "completed"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_RUNNING, "Running"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_FAILED, "Failed"),
    ]

    arena = models.ForeignKey(Arena, on_delete=models.CASCADE, related_name="matches")
    arena_version = models.ForeignKey(ArenaVersion, on_delete=models.CASCADE, related_name="matches")
    tournament_run = models.ForeignKey(
        TournamentRun,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="matches",
    )
    player_eval_run = models.ForeignKey(
        PlayerEvalRun,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="matches",
    )
    track = models.CharField(max_length=24, choices=TRACK_CHOICES, db_index=True)
    mode_key = models.CharField(max_length=32, db_index=True)
    map_name = models.CharField(max_length=64, default="default")
    seed = models.BigIntegerField(default=0)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING, db_index=True)
    is_excluded = models.BooleanField(default=False, db_index=True)
    excluded_reason = models.CharField(max_length=160, blank=True)
    replay_path = models.CharField(max_length=255, blank=True)
    summary = models.CharField(max_length=255, blank=True)
    result_data = models.JSONField(default=dict)
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="triggered_matches")
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Match #{self.pk} [{self.arena.slug}/{self.mode_key}] ({self.track})"


class MatchParticipant(models.Model):
    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name="participants")
    seat = models.IntegerField()
    team = models.IntegerField(default=0)
    character = models.ForeignKey(AICharacter, null=True, blank=True, on_delete=models.SET_NULL, related_name="match_participations")
    submission = models.ForeignKey(Submission, null=True, blank=True, on_delete=models.SET_NULL, related_name="match_participations")
    benchmark_entry = models.ForeignKey(BenchmarkEntry, null=True, blank=True, on_delete=models.SET_NULL, related_name="match_participations")
    display_name = models.CharField(max_length=80)
    voxel_slug = models.CharField(max_length=64, default="deepseek")
    color = models.CharField(max_length=16, default="#0F62FE")
    rank = models.IntegerField(default=0)
    score = models.FloatField(default=0.0)
    is_winner = models.BooleanField(default=False)
    stats = models.JSONField(default=dict)

    class Meta:
        ordering = ["seat"]
        unique_together = [("match", "seat")]

    def __str__(self) -> str:
        return f"Match #{self.match_id} Seat {self.seat}: {self.display_name}"


class LeaderboardSnapshot(models.Model):
    TRACK_PLAYER = "player"
    TRACK_ADMIN = "admin"
    TRACK_CHOICES = [
        (TRACK_PLAYER, "Player"),
        (TRACK_ADMIN, "Admin Benchmark"),
    ]

    arena = models.ForeignKey(Arena, on_delete=models.CASCADE, related_name="leaderboard_snapshots")
    track = models.CharField(max_length=16, choices=TRACK_CHOICES, db_index=True)
    mode_key = models.CharField(max_length=32, db_index=True)  # "overall" or specific mode_key
    rating_engine = models.CharField(max_length=48, default="elo")
    entries = models.JSONField(default=list)
    match_count = models.IntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("arena", "track", "mode_key")]
        ordering = ["arena", "track", "mode_key"]

    def __str__(self) -> str:
        return f"Leaderboard {self.arena.slug} [{self.track}/{self.mode_key}]"
