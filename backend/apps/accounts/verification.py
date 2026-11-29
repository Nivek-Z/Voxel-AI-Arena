import logging
import secrets
from datetime import timedelta
from smtplib import SMTPException

from django.conf import settings
from django.core.mail import send_mail
from django.db.models import F
from django.utils import timezone
from django.utils.crypto import salted_hmac
from rest_framework.throttling import SimpleRateThrottle

from .models import EmailVerification

logger = logging.getLogger(__name__)

CODE_TTL = timedelta(minutes=10)
SEND_COOLDOWN = timedelta(seconds=60)
MAX_ATTEMPTS = 5
PURPOSE_LABELS = {
    EmailVerification.REGISTER: "注册账号",
    EmailVerification.RESET_PASSWORD: "重置密码",
    EmailVerification.CHANGE_PASSWORD: "修改密码",
    EmailVerification.BIND_EMAIL: "绑定邮箱",
}


class EmailSendThrottle(SimpleRateThrottle):
    rate = "20/hour"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": "email-code", "ident": request.META.get("REMOTE_ADDR")}


def email_is_configured():
    return bool(
        settings.EMAIL_HOST and settings.EMAIL_HOST_USER and settings.EMAIL_HOST_PASSWORD
        and settings.DEFAULT_FROM_EMAIL and not (settings.EMAIL_USE_SSL and settings.EMAIL_USE_TLS)
    )


def _hash_code(email, purpose, user_id, code):
    return salted_hmac("accounts.email-code", f"{purpose}:{user_id}:{email}:{code}", algorithm="sha256").hexdigest()


def send_code(email, purpose, user_id=None):
    now = timezone.now()
    code = f"{secrets.randbelow(1_000_000):06d}"
    values = {
        "user_id": user_id,
        "code_hash": _hash_code(email, purpose, user_id, code),
        "sent_at": now,
        "expires_at": now + CODE_TTL,
        "consumed_at": None,
        "attempts": 0,
    }
    verification, created = EmailVerification.objects.get_or_create(email=email, purpose=purpose, defaults=values)
    scope = EmailVerification.objects.filter(pk=verification.pk)
    if not created and not scope.filter(sent_at__lte=now - SEND_COOLDOWN).update(**values):
        return "cooldown"

    action = PURPOSE_LABELS[purpose]
    try:
        sent = send_mail(
            f"Voxel AI Arena · {action}验证码",
            f"你正在{action}。验证码为 {code}，10 分钟内有效，仅可使用一次。\n\n如果这不是你的操作，可以忽略这封邮件。",
            settings.DEFAULT_FROM_EMAIL,
            [email],
        )
        if sent:
            return "sent"
    except (OSError, SMTPException) as exc:
        logger.warning("Email verification delivery failed (%s)", type(exc).__name__)
    scope.filter(sent_at=now).delete()
    return "failed"


def consume_code(email, purpose, code, user_id=None):
    now = timezone.now()
    available = EmailVerification.objects.filter(
        email=email, purpose=purpose, user_id=user_id, consumed_at__isnull=True,
        expires_at__gt=now, attempts__lt=MAX_ATTEMPTS,
    )
    digest = _hash_code(email, purpose, user_id, code)
    if available.filter(code_hash=digest).update(consumed_at=now):
        return True
    available.exclude(code_hash=digest).update(attempts=F("attempts") + 1)
    return False
