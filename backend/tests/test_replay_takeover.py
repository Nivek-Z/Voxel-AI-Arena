from copy import deepcopy
from importlib import import_module
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import connection
from rest_framework.test import APIClient

from apps.accounts.models import APIKey
from apps.arenas.models import Arena, ArenaVersion
from apps.characters.models import AICharacter, VoxelAsset
from apps.matches import replay_takeover
from apps.matches.models import BenchmarkEntry, LeaderboardSnapshot, Match
from apps.matches.services import execute_and_persist_match
from engine.runner import save_replay_gz


def web_client(user):
    _, token = APIKey.issue(user, "Test browser", kind=APIKey.KIND_SESSION)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return client


@pytest.fixture
def arenas(db, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    settings.REPLAYS_DIR = tmp_path / "replays"
    call_command("seed_platform", skip_matches=True)
    yield
    for session in list(replay_takeover._sessions.values()):
        session.close()


def original_match(slug, mode, map_name, seats):
    if slug == "boomerang-reference":
        base = Arena.objects.get(slug="boomerang").active_version
        arena = Arena.objects.create(slug=slug, name="回旋镖 · 原版参照", status=Arena.STATUS_PUBLISHED)
        arena.active_version = ArenaVersion.objects.create(
            arena=arena, status=ArenaVersion.STATUS_PUBLISHED,
            manifest={**base.manifest, "slug": slug}, starter_code=base.starter_code,
            builtin_referee_path=base.builtin_referee_path,
        )
        arena.save(update_fields=["active_version"])
    else:
        arena = Arena.objects.get(slug=slug)
    if slug == "pixel-snake":
        # Existing installs can publish a newer version through the admin UI.
        arena.is_builtin = False
        arena.save(update_fields=["is_builtin"])
    version = arena.active_version
    version.manifest = deepcopy(version.manifest)
    version.manifest["limits"]["max_steps"] = 4
    version.save(update_fields=["manifest"])
    voxel = VoxelAsset.objects.get(slug="deepseek")
    roster = []
    for seat in range(seats):
        benchmark = BenchmarkEntry.objects.create(
            arena=arena, arena_version=version, voxel_asset=voxel, label=f"Official {seat}",
            model_name=f"Model {seat}", harness_name="Test", code=version.starter_code,
        )
        roster.append({
            "name": benchmark.label, "benchmark_entry": benchmark, "code": benchmark.code,
            "language": "python", "voxel_slug": voxel.slug,
        })
    return execute_and_persist_match(
        arena=arena, version=version, track=Match.TRACK_BENCHMARK,
        mode_key=mode, map_name=map_name, seed=137, seat_specs=roster,
    )


@pytest.mark.parametrize("slug,mode,map_name,seats,chosen", [
    ("pixel-snake", "duel", "board", 2, 0),
    ("pixel-snake", "ffa4", "board", 4, 2),
    ("boomerang", "duel", "twinlakes", 2, 1),
    ("boomerang", "ffa4", "twinlakes", 4, 3),
    ("boomerang-reference", "duel", "twinlakes", 2, 0),
])
def test_takeover_reuses_seats_and_does_not_rank(arenas, slug, mode, map_name, seats, chosen):
    original = original_match(slug, mode, map_name, seats)
    client = web_client(User.objects.get(username="alice"))
    other = web_client(User.objects.get(username="bob"))
    source_url = f"/api/v1/matches/{original.pk}/replay"
    open_url = f"/api/v1/matches/{original.pk}/takeover"
    source = client.get(source_url).data
    assert [entry["seat"] for entry in source["takeover"]["seats"]] == list(range(seats))
    assert source["takeover"].get("aim_mode") == ("pointer" if slug == "boomerang-reference" else None)
    assert APIClient().post(open_url, {"seat": chosen}, format="json").status_code in (401, 403)
    _, token = APIKey.issue(User.objects.get(username="alice"), "Test agent")
    agent = APIClient(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert agent.post(open_url, {"seat": chosen}, format="json").status_code == 403
    assert client.post(open_url, {}, format="json").status_code == 400

    payload = {"seat": chosen}
    if slug != "pixel-snake":
        character = AICharacter.objects.create(
            name="My avatar", slug="my-avatar", owner=User.objects.get(username="alice"),
            voxel_asset=VoxelAsset.objects.get(slug="sol"),
        )
        payload["character_slug"] = character.slug
        assert other.post(open_url, payload, format="json").status_code == 400

    for track in (LeaderboardSnapshot.TRACK_ADMIN, LeaderboardSnapshot.TRACK_PLAYER):
        LeaderboardSnapshot.objects.update_or_create(
            arena=original.arena, track=track, mode_key=mode,
            defaults={"entries": [{"entity_id": 1, "name": "Original score", "rating": 10}], "match_count": 1},
        )
    board_before = list(LeaderboardSnapshot.objects.values_list("pk", "entries", "match_count"))
    match_count = Match.objects.count()
    opened = client.post(open_url, payload, format="json")
    assert opened.status_code == 201, opened.data
    session = opened.json()
    session_url = f"/api/v1/replay-takeovers/{session['id']}"
    assert session["seat"] == chosen
    assert session["roster"][chosen] != f"Official {chosen}"
    assert session["mode"] == mode and session["map_name"] == map_name
    assert other.delete(session_url).status_code == 404
    assert client.post(open_url, payload, format="json").status_code == 409
    if slug == "pixel-snake":
        initial = source["replay"]["payload"]["frames"][0]
        assert session["frame"] == initial
        direction = "U" if chosen == 0 else "D"
        action = {"direction": direction}
        assert client.post(session_url, {"step": 0, "input": {"direction": "bad"}}, format="json").status_code == 400
    else:
        assert session["actors_meta"][chosen]["voxel_slug"] == "sol"
        assert "sol" in session["voxel_models"]
        if slug == "boomerang-reference":
            # Walk to the right while throwing toward the bottom of the map.
            action = {"x": 1000, "y": 0, "action": 1, "aim_x": 0, "aim_y": 1000}
        else:
            action = {"x": 1000, "y": 0, "action": 0, "aim_x": 1000, "aim_y": 0}
    step = {"step": 0, "input": action}
    response = client.post(session_url, step, format="json")
    assert response.status_code == 200, response.data
    new_frame = response.json()["frame"]
    if slug == "pixel-snake":
        x, y = initial["bodies"][chosen][0]
        assert new_frame["bodies"][chosen][0] == [x, y + (-1 if direction == "U" else 1)]
        for opposing_seat in set(range(seats)) - {chosen}:
            assert new_frame["bodies"][opposing_seat] == source["replay"]["payload"]["frames"][1]["bodies"][opposing_seat]
        action = {"direction": ""}
    else:
        player_before = next(a for a in session["frame"]["actors"] if a["seat"] == chosen)
        player_after = next(a for a in new_frame["actors"] if a["seat"] == chosen)
        assert player_after["x"] > player_before["x"]
    assert client.post(session_url, step, format="json").data == response.data

    if slug == "boomerang-reference":
        action = {"x": 0, "y": 0, "action": 0, "aim_x": 1000, "aim_y": 0}
    while not response.data["done"]:
        response = client.post(session_url, {"step": response.data["step"], "input": action}, format="json")
        assert response.status_code == 200, response.data
    if slug == "boomerang-reference":
        final_frame = response.data["frame"]
        dart = next(prop for prop in final_frame["props"] if prop["id"] == f"dart_{chosen}")
        player = next(actor for actor in final_frame["actors"] if actor["seat"] == chosen)
        assert dart["trail"]
        assert abs(dart["x"] - player["x"]) < 0.3
        assert dart["z"] > player["z"] + 0.4
    assert len(response.data["result"]["ranks"]) == seats
    assert client.delete(session_url).status_code == 404
    assert Match.objects.count() == match_count
    assert list(LeaderboardSnapshot.objects.values_list("pk", "entries", "match_count")) == board_before
    assert client.get(source_url).data["replay"] == source["replay"]


def test_archived_builtins_leave_public_list_but_keep_old_replay(arenas):
    assert set(Arena.objects.values_list("slug", flat=True)) == {"boomerang", "pixel-snake"}
    viewer = "<html><body>Archived replay</body></html>"
    for slug in ("battle", "bridge"):
        arena = Arena.objects.create(slug=slug, name=slug, is_builtin=(slug == "battle"), status=Arena.STATUS_PUBLISHED)
        version = ArenaVersion.objects.create(arena=arena, package_files={"viewer/index.html": viewer})
        arena.active_version = version
        arena.save(update_fields=["active_version"])
        original = Match.objects.create(
            arena=arena, arena_version=version, track=Match.TRACK_BENCHMARK, mode_key="duel",
            status=Match.STATUS_COMPLETED, replay_path=save_replay_gz({"result": {"summary": "Original"}}),
        )
    migration = import_module("apps.arenas.migrations.0004_archive_heavy_builtins")
    migration.archive_heavy_arenas(apps, SimpleNamespace(connection=connection))
    client = APIClient()
    assert {entry["slug"] for entry in client.get("/api/v1/arenas").data["arenas"]} == {"boomerang", "pixel-snake"}
    assert client.get("/api/v1/matches").data["matches"] == []
    replay = client.get(f"/api/v1/matches/{original.pk}/replay")
    assert replay.status_code == 200
    assert replay.data["match"]["arena_archived"] is True
    assert replay.data["takeover"] is None
    asset = client.get(f"{replay.data['viewer_assets_base']}viewer/index.html")
    assert asset.status_code == 200
    assert asset.content.decode() == viewer
    assert client.get("/api/v1/matches?limit=invalid").status_code == 400


def test_takeover_only_offers_seats_that_can_replace_a_missing_bot(arenas):
    original = original_match("pixel-snake", "duel", "board", 2)
    client = web_client(User.objects.get(username="alice"))
    source_url = f"/api/v1/matches/{original.pk}/replay"
    open_url = f"/api/v1/matches/{original.pk}/takeover"

    missing = original.participants.get(seat=1).benchmark_entry_id
    BenchmarkEntry.objects.filter(pk=missing).update(code="")
    assert [entry["seat"] for entry in client.get(source_url).data["takeover"]["seats"]] == [1]
    assert client.post(open_url, {"seat": 0}, format="json").status_code == 400
    opened = client.post(open_url, {}, format="json")
    assert opened.status_code == 201
    assert opened.data["seat"] == 1
    assert client.delete(f"/api/v1/replay-takeovers/{opened.data['id']}").status_code == 204

    BenchmarkEntry.objects.filter(arena=original.arena).update(code="")
    assert client.get(source_url).data["takeover"] is None
