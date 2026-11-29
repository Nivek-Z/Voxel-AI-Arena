from django.contrib.auth.models import User
from rest_framework import serializers

from .models import EmailVerification
from .verification import PURPOSE_LABELS


class EmailField(serializers.EmailField):
    def to_internal_value(self, data):
        return super().to_internal_value(data).lower()


class EmailCodeRequest(serializers.Serializer):
    purpose = serializers.ChoiceField(choices=PURPOSE_LABELS)
    email = EmailField(max_length=254, required=False)

    def validate(self, attrs):
        if attrs["purpose"] != EmailVerification.CHANGE_PASSWORD and "email" not in attrs:
            raise serializers.ValidationError({"email": "请输入邮箱地址。"})
        return attrs


class VerificationForm(serializers.Serializer):
    code = serializers.RegexField(r"\A[0-9]{6}\Z", error_messages={"invalid": "请输入 6 位邮箱验证码。"})


class PasswordForm(VerificationForm):
    password = serializers.CharField(min_length=8, max_length=128, trim_whitespace=False)


class RegisterForm(PasswordForm):
    username = serializers.CharField(min_length=2, max_length=32)
    display_name = serializers.CharField(max_length=64, allow_blank=True, required=False)
    email = EmailField(max_length=254)

    def validate_username(self, value):
        value = User.normalize_username(value)
        if len(value) > 32:
            raise serializers.ValidationError("用户名最多 32 个字符。")
        return value


class LoginForm(serializers.Serializer):
    username = serializers.CharField()
    password = serializers.CharField(trim_whitespace=False)


class ResetPasswordForm(PasswordForm):
    email = EmailField(max_length=254)


class ChangePasswordForm(PasswordForm):
    current_password = serializers.CharField(trim_whitespace=False)


class BindEmailForm(VerificationForm):
    email = EmailField(max_length=254)
    current_password = serializers.CharField(trim_whitespace=False)
