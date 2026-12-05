from django.contrib import admin
from .models import Arena, ArenaVersion, Submission

admin.site.register(Arena)
admin.site.register(Submission)


@admin.register(ArenaVersion)
class ArenaVersionAdmin(admin.ModelAdmin):
    def save_model(self, request, obj, form, change):
        if "smoke_bots" in form.changed_data and isinstance(obj.smoke_bots, dict):
            obj.smoke_bot_order = list(obj.smoke_bots)
        super().save_model(request, obj, form, change)
