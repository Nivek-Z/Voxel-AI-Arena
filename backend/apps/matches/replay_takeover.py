import logging
import time
from threading import Lock, Timer
from uuid import uuid4

from django.db.models import Q
from rest_framework import serializers
from rest_framework.exceptions import APIException, NotFound, ValidationError

from apps.arenas.models import Arena
from apps.characters.models import AICharacter, VoxelAsset
from apps.matches.models import Match
from engine.runner import play_arena_match

logger = logging.getLogger(__name__)

IDLE_TIMEOUT = 45
MAX_LIFETIME = 300
MAX_SESSIONS = 4
BOOMERANG_REFEREE = "engine.builtin_arenas.boomerang.referee:BoomerangReferee"
SUPPORTED_ARENAS = {
    "boomerang": BOOMERANG_REFEREE,
    "boomerang-reference": BOOMERANG_REFEREE,
    "pixel-snake": "",
}

_sessions = {}
_sessions_lock = Lock()


class TakeoverUnavailable(APIException):
    status_code = 409


class TakeoverStartForm(serializers.Serializer):
    seat = serializers.IntegerField(min_value=0, required=False)
    character_slug = serializers.SlugField(max_length=80, required=False)


class SnakeInput(serializers.Serializer):
    direction = serializers.ChoiceField(choices=("", "U", "D", "L", "R"))


class BoomerangInput(serializers.Serializer):
    x = serializers.IntegerField(min_value=-1000, max_value=1000)
    y = serializers.IntegerField(min_value=-1000, max_value=1000)
    action = serializers.IntegerField(min_value=0, max_value=4)
    aim_x = serializers.IntegerField(min_value=-1000, max_value=1000)
    aim_y = serializers.IntegerField(min_value=-1000, max_value=1000)


class TakeoverStepForm(serializers.Serializer):
    step = serializers.IntegerField(min_value=0)
    input = serializers.DictField()


def takeover_options(match, participants):
    arena = match.arena
    version = match.arena_version
    if (
        arena.slug not in SUPPORTED_ARENAS or arena.status != Arena.STATUS_PUBLISHED
        or version.builtin_referee_path != SUPPORTED_ARENAS[arena.slug]
        or version.manifest.get("interaction_model") != "realtime_tick"
        or match.status != Match.STATUS_COMPLETED or not match.replay_path
    ):
        return None
    mode = version.get_mode(match.mode_key)
    if not mode or not participants or [p.seat for p in participants] != list(range(int(mode["player_count"]))):
        return None

    available = set(match.participants.filter(
        (Q(submission_id__isnull=False) & ~Q(submission__code=""))
        | (Q(submission_id__isnull=True, benchmark_entry_id__isnull=False) & ~Q(benchmark_entry__code=""))
    ).values_list("seat", flat=True))
    missing = {p.seat for p in participants} - available
    seats = [
        {"seat": p.seat, "name": p.display_name, "color": p.color}
        for p in participants if not (missing - {p.seat})
    ]
    if not seats:
        return None
    options = {"arena": arena.slug, "seats": seats}
    if arena.slug == "boomerang-reference":
        options["aim_mode"] = "pointer"
    return options


def _line_input(arena, data):
    if arena == "pixel-snake":
        form = SnakeInput(data=data)
        form.is_valid(raise_exception=True)
        return form.validated_data["direction"]
    form = BoomerangInput(data=data)
    form.is_valid(raise_exception=True)
    values = form.validated_data
    return " ".join(str(values[key]) for key in ("x", "y", "action", "aim_x", "aim_y")) + " 0"


class TakeoverSession:
    def __init__(self, user_id, arena, driver):
        self.id = uuid4()
        self.user_id = user_id
        self.arena = arena
        self._driver = driver
        self._lock = Lock()
        self._created = self._last_active = time.monotonic()
        self._closed = False
        self._timer = None
        self._step = 0
        self._last_output = None

    def _close(self):
        self._closed = True
        if self._timer:
            self._timer.cancel()
        try:
            self._driver.close()
        finally:
            with _sessions_lock:
                _sessions.pop(self.id, None)

    def close(self):
        with self._lock:
            if not self._closed:
                self._close()

    def _schedule_expiry(self, delay):
        self._timer = Timer(delay, self._expire)
        self._timer.daemon = True
        self._timer.start()

    def _expire(self):
        with self._lock:
            if self._closed:
                return
            remaining = min(self._last_active + IDLE_TIMEOUT, self._created + MAX_LIFETIME) - time.monotonic()
            if remaining <= 0:
                self._close()
            else:
                self._schedule_expiry(remaining)

    def open(self):
        with self._lock:
            try:
                initial = next(self._driver)
            except Exception:
                self._close()
                logger.exception("Unable to start replay takeover for %s", self.arena)
                raise TakeoverUnavailable("这场回放暂时无法开始接手体验。") from None
            self._last_active = time.monotonic()
            self._schedule_expiry(IDLE_TIMEOUT)
            return initial

    def advance(self, step, player_input):
        with self._lock:
            now = time.monotonic()
            if self._closed or now >= min(self._last_active + IDLE_TIMEOUT, self._created + MAX_LIFETIME):
                if not self._closed:
                    self._close()
                raise NotFound("这次体验已结束或过期，请返回回放重新开始。")
            if step == self._step - 1:
                return self._last_output
            if step != self._step:
                raise TakeoverUnavailable("体验进度已变更，请重新打开回放。")

            action = _line_input(self.arena, player_input)
            self._last_active = now
            try:
                output = self._driver.send(action)
                self._step += 1
                output["step"] = self._step
                if output["done"]:
                    try:
                        next(self._driver)
                    except StopIteration as finished:
                        result = finished.value["result"]
                        output["result"] = {key: result[key] for key in ("summary", "scores", "ranks") if key in result}
                    self._close()
                self._last_output = output
                return output
            except Exception:
                self._close()
                logger.exception("Replay takeover stopped for %s", self.arena)
                raise TakeoverUnavailable("体验对局中断，请返回回放重试。") from None


def start_takeover(match, user, data):
    participants = list(match.participants.select_related("submission", "benchmark_entry"))
    options = takeover_options(match, participants)
    if not options:
        raise TakeoverUnavailable("这场回放暂不支持接手体验。")

    choices = [p["seat"] for p in options["seats"]]
    seat = data.get("seat", choices[0] if len(choices) == 1 else None)
    if seat not in choices:
        raise ValidationError({"error": "请选择一个可接手的席位。"})

    is_boomerang = SUPPORTED_ARENAS[match.arena.slug] == BOOMERANG_REFEREE
    character = None
    if data.get("character_slug") and is_boomerang:
        character = AICharacter.objects.select_related("voxel_asset").filter(
            owner=user, slug=data["character_slug"],
        ).first()
        if not character:
            raise ValidationError({"error": "请选择你自己的体素角色。"})

    roster = []
    for p in participants:
        bot = p.submission or p.benchmark_entry
        if p.seat != seat and (bot is None or not bot.code):
            raise TakeoverUnavailable("原局有席位的策略已不可用。")
        roster.append({
            "name": (character.name if character else f"{p.display_name}（你）") if p.seat == seat else p.display_name,
            "code": "" if p.seat == seat else bot.code,
            "language": "" if p.seat == seat else bot.language,
            "voxel_slug": character.voxel_asset.slug if character and p.seat == seat else p.voxel_slug,
            "color": p.color,
        })

    version = match.arena_version
    driver = play_arena_match(
        human_seat=seat, manifest=version.manifest, mode_key=match.mode_key,
        map_name=match.map_name, seed=match.seed, participants=roster,
        builtin_referee_path=version.builtin_referee_path, referee_code=version.referee_code,
        package_files=version.package_files,
    )
    session = TakeoverSession(user.pk, match.arena.slug, driver)
    with _sessions_lock:
        if any(active.user_id == user.pk for active in _sessions.values()):
            raise TakeoverUnavailable("你已有一场体验进行中，请先结束该场体验。")
        if len(_sessions) >= MAX_SESSIONS:
            raise TakeoverUnavailable("体验席位已满，请稍后再试。")
        _sessions[session.id] = session

    initial = session.open()
    setup = initial["setup"]
    voxel_models = {}
    if is_boomerang:
        slugs = {p["voxel_slug"] for p in roster}
        voxel_models = dict(VoxelAsset.objects.filter(slug__in=slugs).values_list("slug", "voxel_data"))
    return {
        "id": session.id, "seat": seat, "roster": [p["name"] for p in roster],
        "mode": match.mode_key, "map_name": match.map_name, "tick_rate": setup["tick_rate"],
        "world": setup["world"], "actors_meta": setup["actors_meta"], "prop_defs": setup["prop_defs"],
        "frame": initial["frame"], "voxel_models": voxel_models, "step": 0,
    }


def user_takeover(session_id, user_id):
    with _sessions_lock:
        session = _sessions.get(session_id)
    if not session or session.user_id != user_id:
        raise NotFound("这次体验已结束或过期，请返回回放重新开始。")
    return session
