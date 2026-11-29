import re
from datetime import timedelta
from io import BytesIO

import pytest
from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from apps.accounts.models import APIKey, EmailVerification
from apps.arenas.models import Arena, ArenaVersion
from apps.characters.models import AICharacter, VoxelAsset
from apps.matches.models import LeaderboardSnapshot, Match

AUTH = "/api/v1/auth/"


@pytest.fixture
def mail_client(db, settings):
    settings.EMAIL_HOST_USER = "sender@example.com"
    settings.EMAIL_HOST_PASSWORD = "test-smtp-password"
    settings.DEFAULT_FROM_EMAIL = settings.EMAIL_HOST_USER
    cache.clear()
    return APIClient()


def post(client, endpoint, data):
    return client.post(f"{AUTH}{endpoint}", data, format="json")


def get_code(client, purpose, email=None):
    data = {"purpose": purpose, **({"email": email} if email else {})}
    assert post(client, "email-code", data).status_code == 200
    return re.search(r"\b[0-9]{6}\b", mail.outbox[-1].body).group()


def login(client, username, password):
    result = post(client, "login", {"username": username, "password": password})
    assert result.status_code == 200
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {result.data['token']}")
    return result.data


def test_registration_and_password_verification(mail_client):
    client = mail_client
    email = "PLAYER@example.com"
    registration = {"username": "player", "password": "first-password", "email": email}
    assert post(client, "register", registration).status_code == 400
    assert not User.objects.exists()

    register_code = get_code(client, "register", email)
    assert mail.outbox[-1].to == [email.lower()]
    assert post(client, "email-code", {"purpose": "register", "email": email}).status_code == 429
    assert post(client, "password/reset", {"email": email, "code": register_code, "password": "unverified-password"}).status_code == 400
    created = post(client, "register", {**registration, "code": register_code})
    assert created.status_code == 201
    assert created.data["user"]["email"] == email.lower()
    assert created.data["user"]["avatar_url"] is None
    assert post(client, "register", {**registration, "username": "duplicate", "code": register_code}).status_code == 400

    login(client, "player", "first-password")
    anonymous = APIClient()
    count = len(mail.outbox)
    assert post(anonymous, "email-code", {"purpose": "reset_password", "email": "unknown@example.com"}).data == {"ok": True}
    assert len(mail.outbox) == count
    reset_code = get_code(anonymous, "reset_password", email)
    change_code = get_code(client, "change_password")
    assert mail.outbox[-1].to == [email.lower()]
    change = {"current_password": "first-password", "password": "second-password"}
    assert post(client, "password/change", change).status_code == 400
    wrong_code = "000000" if change_code != "000000" else "111111"
    assert post(client, "password/change", {**change, "code": wrong_code}).status_code == 400
    assert post(client, "password/change", {**change, "code": change_code}).status_code == 200
    assert client.get(f"{AUTH}me").status_code in (401, 403)
    assert not User.objects.get(username="player").api_keys.filter(is_active=True).exists()

    reset = {"email": email, "code": reset_code, "password": "third-password"}
    assert post(anonymous, "password/reset", reset).status_code == 400
    EmailVerification.objects.filter(purpose="reset_password").update(sent_at=timezone.now() - timedelta(minutes=1))
    reset["code"] = get_code(anonymous, "reset_password", email)
    assert post(anonymous, "password/reset", reset).status_code == 200
    assert post(anonymous, "password/reset", reset).status_code == 400
    login(client, "player", "third-password")


def test_legacy_binding_limits_and_failed_delivery(mail_client, settings, monkeypatch):
    client = mail_client
    email = "legacy@example.com"
    User.objects.create_user("legacy", email, "legacy-password")
    user = login(client, "legacy", "legacy-password")["user"]
    assert user["email"] is None
    assert post(client, "email-code", {"purpose": "change_password"}).status_code == 400
    settings.EMAIL_HOST_PASSWORD = ""
    assert post(client, "email-code", {"purpose": "bind_email", "email": email}).status_code == 503
    settings.EMAIL_HOST_PASSWORD = "configured"
    with monkeypatch.context() as patch:
        patch.setattr("apps.accounts.verification.send_mail", lambda *args: 0)
        assert post(client, "email-code", {"purpose": "bind_email", "email": email}).status_code == 503
    code = get_code(client, "bind_email", email)
    other = APIClient()
    User.objects.create_user("other", password="other-password")
    login(other, "other", "other-password")
    assert post(other, "email/bind", {"email": email, "current_password": "other-password", "code": code}).status_code == 400

    payload = {"email": email, "current_password": "legacy-password"}
    wrong_code = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert post(client, "email/bind", {**payload, "code": wrong_code}).status_code == 400
    assert post(client, "email/bind", {**payload, "code": code}).status_code == 400
    verification = EmailVerification.objects.get(purpose="bind_email")
    assert verification.attempts == 5
    EmailVerification.objects.filter(pk=verification.pk).update(attempts=0, expires_at=timezone.now() - timedelta(seconds=1))
    assert post(client, "email/bind", {**payload, "code": code}).status_code == 400
    EmailVerification.objects.filter(pk=verification.pk).update(sent_at=timezone.now() - timedelta(minutes=1))
    payload["code"] = get_code(client, "bind_email", email)
    assert post(client, "email/bind", payload).data["user"]["email"] == email
    assert post(client, "email/bind", payload).status_code == 400


@pytest.mark.django_db
def test_character_rename_and_avatar_on_existing_player_snapshot():
    owner = User.objects.create_user("owner", password="owner-password")
    User.objects.create_user("visitor", password="visitor-password")
    voxel = VoxelAsset.objects.create(slug="voxel", name="Voxel", voxel_data={})
    character = AICharacter.objects.create(owner=owner, name="Old", slug="stable-slug", voxel_asset=voxel)
    arena = Arena.objects.create(slug="test", name="Test", status=Arena.STATUS_PUBLISHED)
    standings = [{"name": "Old", "is_player": True}, {"name": "Official", "is_player": False}]
    snapshot = LeaderboardSnapshot.objects.create(arena=arena, track="player", mode_key="overall", entries=[{
        "entity_id": character.pk, "name": "Old", "rating": 123, "slug": character.slug,
        "shadow_standings": standings, "mode_shadows": {"duel": {"shadow_standings": standings}},
    }])
    public = APIClient()
    owner_client = APIClient()
    login(owner_client, "owner", "owner-password")
    visitor = APIClient()
    login(visitor, "visitor", "visitor-password")
    board_endpoint = "/api/v1/arenas/test/leaderboard"
    character_endpoint = f"/api/v1/characters/{character.slug}"
    assert public.get(board_endpoint).data["entries"][0]["avatar_url"] is None
    assert visitor.patch(character_endpoint, {"name": "Other"}, format="json").status_code == 403
    assert owner_client.patch(character_endpoint, {"name": "   "}, format="json").status_code == 400
    assert owner_client.patch(character_endpoint, {"name": " 新角色 "}, format="json").data["character"]["name"] == "新角色"

    def upload(color, client=owner_client):
        output = BytesIO()
        Image.new("RGB", (40, 20), color).save(output, format="PNG")
        file = SimpleUploadedFile("avatar.png", output.getvalue(), content_type="image/png")
        return client.post(f"{AUTH}avatar", {"avatar": file}, format="multipart")

    assert upload("red", public).status_code in (401, 403)
    invalid = SimpleUploadedFile("fake.png", b"not an image", content_type="image/png")
    assert owner_client.post(f"{AUTH}avatar", {"avatar": invalid}, format="multipart").status_code == 400
    first_url = upload("red").data["avatar_url"]
    avatar_url = upload("blue").data["avatar_url"]
    assert first_url != avatar_url
    assert public.get(first_url).status_code == 404
    avatar = public.get(avatar_url)
    assert avatar["Content-Type"] == "image/png"
    with Image.open(BytesIO(avatar.content)) as image:
        assert image.size == (256, 256)
        assert image.getpixel((0, 0)) == (0, 0, 255, 255)
    row = public.get(board_endpoint).data["entries"][0]
    assert (row["name"], row["avatar_url"], row["rating"], row["slug"]) == ("新角色", avatar_url, 123, "stable-slug")
    assert row["shadow_standings"][0]["name"] == "新角色"
    assert row["mode_shadows"]["duel"]["shadow_standings"][0]["avatar_url"] == avatar_url
    assert "avatar_url" not in row["shadow_standings"][1]
    assert owner_client.get(f"{AUTH}me").data["user"]["avatar_url"] == avatar_url
    snapshot.refresh_from_db()
    assert snapshot.entries[0]["name"] == "Old"


@pytest.mark.django_db
def test_browser_session_keeps_public_match_access():
    user = User.objects.create_user("spectator", password="spectator-password")
    arena = Arena.objects.create(slug="test", name="Test", status=Arena.STATUS_PUBLISHED)
    version = ArenaVersion.objects.create(arena=arena)
    match = Match.objects.create(arena=arena, arena_version=version, track=Match.TRACK_BENCHMARK, mode_key="duel", seed=1)
    browser = APIClient()
    login(browser, user.username, "spectator-password")
    _, token = APIKey.issue(user, "Test agent")
    agent = APIClient()
    agent.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert browser.get(f"/api/v1/matches/{match.pk}").status_code == 200
    assert agent.get(f"/api/v1/matches/{match.pk}").status_code == 403
    version.manifest = {"replay_policy": "owner_and_admin_only"}
    version.save(update_fields=["manifest"])
    assert browser.get(f"/api/v1/matches/{match.pk}").status_code == 403
