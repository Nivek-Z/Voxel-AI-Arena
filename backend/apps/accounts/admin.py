from django.contrib import admin
from .models import APIKey, UserProfile

admin.site.register(UserProfile)
admin.site.register(APIKey)
