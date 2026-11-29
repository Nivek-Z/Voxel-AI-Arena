from django.utils import timezone
from rest_framework import authentication, exceptions, permissions

from .models import APIKey, UserProfile


def ensure_profile(user):
    profile, _ = UserProfile.objects.get_or_create(
        user=user,
        defaults={
            "role": UserProfile.ROLE_ADMIN if (user.is_staff or user.is_superuser) else UserProfile.ROLE_PLAYER,
            "display_name": user.username,
        },
    )
    return profile


class APIKeyOrTokenAuthentication(authentication.BaseAuthentication):
    keyword = "Bearer"
    track_usage = True

    def authenticate(self, request):
        raw = None
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            raw = auth_header[7:].strip()
        elif request.headers.get("X-API-Key"):
            raw = request.headers.get("X-API-Key").strip()

        if not raw:
            return None

        # Benchmark ticket tokens (`vaa_bt_...`) are least-privilege single-slot tokens:
        # they MUST NOT authenticate as a user/admin on general endpoints.
        # Ticket endpoints resolve them explicitly via resolve_benchmark_ticket().
        if raw.startswith("vaa_bt_"):
            return None

        key_hash = APIKey.hash_raw(raw)
        try:
            api_key = APIKey.objects.select_related("user").get(key_hash=key_hash, is_active=True)
        except APIKey.DoesNotExist:
            raise exceptions.AuthenticationFailed("Invalid or revoked API key / token.")

        if not api_key.user.is_active:
            raise exceptions.AuthenticationFailed("User account is disabled.")

        if self.track_usage:
            APIKey.objects.filter(pk=api_key.pk).update(last_used_at=timezone.now())
        ensure_profile(api_key.user)
        return (api_key.user, api_key)


class IsAdminUserOrKey(permissions.BasePermission):
    message = "Admin role and admin scope required."

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated:
            return False
        profile = ensure_profile(user)
        if not profile.is_admin:
            return False
        token = request.auth
        if isinstance(token, APIKey) and not token.has_scope("admin"):
            return False
        return True


def custom_exception_handler(exc, context):
    from rest_framework.views import exception_handler

    response = exception_handler(exc, context)
    if response is not None and isinstance(response.data, dict):
        if "detail" in response.data and "error" not in response.data:
            response.data = {
                "error": str(response.data["detail"]),
                "status": response.status_code,
            }
    return response
