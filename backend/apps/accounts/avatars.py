import uuid
from io import BytesIO

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from PIL import Image, ImageOps
from rest_framework import permissions, status
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import UserAvatar

MAX_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000
AVATAR_SIZE = (256, 256)


def avatar_url(revision):
    return f"/api/v1/avatars/{revision}.png" if revision else None


class AvatarUploadView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [MultiPartParser]

    def post(self, request):
        upload = request.FILES.get("avatar")
        if not upload or upload.size > MAX_UPLOAD_BYTES:
            return Response({"error": "请选择不超过 2 MB 的头像图片。"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            with Image.open(upload, formats=("JPEG", "PNG", "WEBP")) as source:
                if source.width * source.height > MAX_IMAGE_PIXELS:
                    return Response({"error": "头像图片不能超过 1600 万像素。"}, status=status.HTTP_400_BAD_REQUEST)
                image = ImageOps.fit(ImageOps.exif_transpose(source).convert("RGBA"), AVATAR_SIZE, Image.Resampling.LANCZOS)
                image.info.clear()
                output = BytesIO()
                image.save(output, format="PNG")
        except (OSError, ValueError, Image.DecompressionBombError):
            return Response({"error": "请选择有效的 JPG、PNG 或 WebP 图片。"}, status=status.HTTP_400_BAD_REQUEST)

        avatar, _ = UserAvatar.objects.update_or_create(
            user=request.user, defaults={"revision": uuid.uuid4(), "image": output.getvalue()},
        )
        return Response({"avatar_url": avatar_url(avatar.revision)})


def avatar_image(request, revision):
    avatar = get_object_or_404(UserAvatar, revision=revision)
    return HttpResponse(
        bytes(avatar.image), content_type="image/png", headers={"Cache-Control": "public, max-age=3600"},
    )
