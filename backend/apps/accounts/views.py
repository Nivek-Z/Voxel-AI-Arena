from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.contrib.auth.hashers import make_password
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import exceptions, permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .auth import ensure_profile
from .avatars import avatar_url
from .models import APIKey, EmailVerification, UserAvatar, UserProfile
from .serializers import BindEmailForm, ChangePasswordForm, EmailCodeRequest, LoginForm, RegisterForm, ResetPasswordForm
from .verification import EmailSendThrottle, consume_code, email_is_configured, send_code

INVALID_CODE = "验证码无效、已过期或尝试次数过多，请重新获取。"
EMAIL_IN_USE = "该邮箱已绑定账号。"


def bad_request(message):
    return Response({"error": message}, status=status.HTTP_400_BAD_REQUEST)


def serialize_user(user: User, token_obj=None):
    profile = ensure_profile(user)
    return {
        "id": user.pk,
        "username": user.username,
        "display_name": profile.display_name or user.username,
        "email": profile.verified_email,
        "avatar_url": avatar_url(UserAvatar.objects.filter(user=user).values_list("revision", flat=True).first()),
        "role": UserProfile.ROLE_ADMIN if profile.is_admin else UserProfile.ROLE_PLAYER,
        "is_admin": profile.is_admin,
        "scopes": token_obj.scopes if isinstance(token_obj, APIKey) else (["agent", "admin"] if profile.is_admin else ["agent"]),
    }


class RegisterView(APIView):
    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        form = RegisterForm(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        username, email = data["username"], data["email"]
        if User.objects.filter(username=username).exists():
            return bad_request("该用户名已被使用。")
        if UserProfile.objects.filter(verified_email=email).exists():
            return bad_request(EMAIL_IN_USE)

        encoded_password = make_password(data["password"])
        try:
            with transaction.atomic():
                if not consume_code(email, EmailVerification.REGISTER, data["code"]):
                    return bad_request(INVALID_CODE)
                user = User.objects.create(username=username, email=email, password=encoded_password)
                UserProfile.objects.create(
                    user=user, verified_email=email, display_name=data.get("display_name") or username,
                )
                tok_obj, raw_token = APIKey.issue(user, "Web Session", kind=APIKey.KIND_SESSION, scopes=["agent"])
        except IntegrityError:
            return bad_request("用户名或邮箱已被使用。")
        return Response(
            {"user": serialize_user(user, tok_obj), "token": raw_token},
            status=status.HTTP_201_CREATED,
        )


class EmailCodeView(APIView):
    throttle_classes = [EmailSendThrottle]

    def post(self, request):
        form = EmailCodeRequest(data=request.data)
        form.is_valid(raise_exception=True)
        purpose = form.validated_data["purpose"]
        email = form.validated_data.get("email")
        user_id = None

        if purpose in (EmailVerification.CHANGE_PASSWORD, EmailVerification.BIND_EMAIL):
            if not request.user.is_authenticated:
                raise exceptions.NotAuthenticated()
            user_id = request.user.pk
            profile = ensure_profile(request.user)
            if purpose == EmailVerification.CHANGE_PASSWORD:
                email = profile.verified_email
                if not email:
                    return bad_request("请先绑定并验证邮箱。")
            elif profile.verified_email:
                return bad_request("该账号已绑定邮箱。")

        if not email_is_configured():
            return Response({"error": "邮箱发信服务尚未配置。"}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        if purpose == EmailVerification.RESET_PASSWORD:
            user_id = UserProfile.objects.filter(verified_email=email, user__is_active=True).values_list("user_id", flat=True).first()
            if user_id:
                send_code(email, purpose, user_id)
            return Response({"ok": True})

        if purpose != EmailVerification.CHANGE_PASSWORD and UserProfile.objects.filter(verified_email=email).exists():
            return bad_request(EMAIL_IN_USE)
        result = send_code(email, purpose, user_id)
        if result == "cooldown":
            return Response({"error": "请等待 60 秒后再获取验证码。"}, status=status.HTTP_429_TOO_MANY_REQUESTS)
        if result == "failed":
            return Response({"error": "验证码发送失败，请稍后重试。"}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response({"ok": True})


def update_password(user, email, purpose, data):
    encoded_password = make_password(data["password"])
    with transaction.atomic():
        if not consume_code(email, purpose, data["code"], user.pk):
            return bad_request(INVALID_CODE)
        if not User.objects.filter(pk=user.pk, is_active=True, password=user.password).update(password=encoded_password):
            raise exceptions.ValidationError({"error": "账号状态已变更，请重新操作。"})
        APIKey.objects.filter(user=user, kind=APIKey.KIND_SESSION, is_active=True).update(is_active=False)
        EmailVerification.objects.filter(
            user=user, purpose__in=(EmailVerification.RESET_PASSWORD, EmailVerification.CHANGE_PASSWORD),
            consumed_at__isnull=True,
        ).update(consumed_at=timezone.now())
    return Response({"ok": True})


class ResetPasswordView(APIView):
    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        form = ResetPasswordForm(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        profile = UserProfile.objects.select_related("user").filter(verified_email=data["email"], user__is_active=True).first()
        if not profile:
            return bad_request(INVALID_CODE)
        return update_password(profile.user, data["email"], EmailVerification.RESET_PASSWORD, data)


class ChangePasswordView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        form = ChangePasswordForm(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        email = ensure_profile(request.user).verified_email
        if not email:
            return bad_request("请先绑定并验证邮箱。")
        if not request.user.check_password(data["current_password"]):
            return bad_request("当前密码不正确。")
        return update_password(request.user, email, EmailVerification.CHANGE_PASSWORD, data)


class BindEmailView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        form = BindEmailForm(data=request.data)
        form.is_valid(raise_exception=True)
        user = request.user
        data = form.validated_data
        email = data["email"]
        profile = ensure_profile(user)
        if profile.verified_email:
            return bad_request("该账号已绑定邮箱。")
        if not user.check_password(data["current_password"]):
            return bad_request("当前密码不正确。")
        try:
            with transaction.atomic():
                if not consume_code(email, EmailVerification.BIND_EMAIL, data["code"], user.pk):
                    return bad_request(INVALID_CODE)
                if not User.objects.filter(pk=user.pk, is_active=True, password=user.password).update(email=email):
                    raise exceptions.ValidationError({"error": "账号状态已变更，请重新操作。"})
                if not UserProfile.objects.filter(pk=profile.pk, verified_email__isnull=True).update(verified_email=email):
                    raise exceptions.ValidationError({"error": "该账号已绑定邮箱。"})
        except IntegrityError:
            return bad_request(EMAIL_IN_USE)
        profile.verified_email = email
        return Response({"user": serialize_user(user, request.auth)})


class LoginView(APIView):
    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        form = LoginForm(data=request.data)
        form.is_valid(raise_exception=True)
        user = authenticate(request=request, **form.validated_data)
        if not user:
            return Response({"error": "Invalid username or password."}, status=status.HTTP_401_UNAUTHORIZED)
        with transaction.atomic():
            if not User.objects.filter(pk=user.pk, password=user.password, is_active=True).update(last_login=timezone.now()):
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
