from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .auth import ensure_profile
from .models import APIKey, UserProfile


def serialize_user(user: User, token_obj=None):
    profile = ensure_profile(user)
    return {
        "id": user.pk,
        "username": user.username,
        "display_name": profile.display_name or user.username,
        "role": UserProfile.ROLE_ADMIN if profile.is_admin else UserProfile.ROLE_PLAYER,
        "is_admin": profile.is_admin,
        "scopes": token_obj.scopes if isinstance(token_obj, APIKey) else (["agent", "admin"] if profile.is_admin else ["agent"]),
    }


class RegisterView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        username = (request.data.get("username") or "").strip()
        password = request.data.get("password") or ""
        display_name = (request.data.get("display_name") or username).strip()

        if len(username) < 2 or len(username) > 32:
            return Response({"error": "username must be 2–32 characters."}, status=status.HTTP_400_BAD_REQUEST)
        if len(password) < 4:
            return Response({"error": "password must be at least 4 characters."}, status=status.HTTP_400_BAD_REQUEST)
        if User.objects.filter(username=username).exists():
            return Response({"error": "username already exists."}, status=status.HTTP_400_BAD_REQUEST)

        user = User.objects.create_user(username=username, password=password)
        profile = ensure_profile(user)
        profile.display_name = display_name[:64]
        profile.save()

        tok_obj, raw_token = APIKey.issue(user, "Web Session", kind=APIKey.KIND_SESSION, scopes=["agent"])
        return Response(
            {"user": serialize_user(user, tok_obj), "token": raw_token},
            status=status.HTTP_201_CREATED,
        )


class LoginView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        username = (request.data.get("username") or "").strip()
        password = request.data.get("password") or ""
        user = authenticate(username=username, password=password)
        if not user:
            return Response({"error": "Invalid username or password."}, status=status.HTTP_401_UNAUTHORIZED)
        profile = ensure_profile(user)
        scopes = ["agent", "admin"] if profile.is_admin else ["agent"]
        tok_obj, raw_token = APIKey.issue(user, "Web Session", kind=APIKey.KIND_SESSION, scopes=scopes)
        return Response({"user": serialize_user(user, tok_obj), "token": raw_token})


class LogoutView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        if isinstance(request.auth, APIKey) and request.auth.kind == APIKey.KIND_SESSION:
            request.auth.is_active = False
            request.auth.save(update_fields=["is_active"])
        return Response({"ok": True})


class MeView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        return Response({"user": serialize_user(request.user, request.auth)})


class APIKeyListCreateView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        keys = APIKey.objects.filter(user=request.user, kind=APIKey.KIND_AGENT, is_active=True).order_by("-created_at")
        return Response(
            {
                "api_keys": [
                    {
                        "id": k.pk,
                        "name": k.name,
                        "prefix": k.prefix,
                        "scopes": k.scopes,
                        "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None,
                        "created_at": k.created_at.isoformat(),
                    }
                    for k in keys
                ]
            }
        )

    def post(self, request):
        name = (request.data.get("name") or "Harness API Key").strip()[:80]
        profile = ensure_profile(request.user)
        req_scopes = request.data.get("scopes")
        if req_scopes and isinstance(req_scopes, list):
            scopes = [s for s in req_scopes if s in ("agent", "admin")]
            if "admin" in scopes and not profile.is_admin:
                return Response({"error": "Only admin users can issue admin-scoped keys."}, status=status.HTTP_403_FORBIDDEN)
            if not scopes:
                scopes = ["agent"]
        else:
            scopes = ["agent", "admin"] if profile.is_admin else ["agent"]

        key_obj, raw_key = APIKey.issue(request.user, name, kind=APIKey.KIND_AGENT, scopes=scopes)
        return Response(
            {
                "id": key_obj.pk,
                "name": key_obj.name,
                "prefix": key_obj.prefix,
                "scopes": key_obj.scopes,
                "api_key": raw_key,
                "notice": "Save this API key now — it will not be shown again.",
            },
            status=status.HTTP_201_CREATED,
        )


class APIKeyRevokeView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def delete(self, request, key_id: int):
        try:
            key = APIKey.objects.get(pk=key_id, user=request.user, kind=APIKey.KIND_AGENT)
        except APIKey.DoesNotExist:
            return Response({"error": "API key not found."}, status=status.HTTP_404_NOT_FOUND)
        key.is_active = False
        key.save(update_fields=["is_active"])
        return Response({"revoked": True, "id": key_id})
