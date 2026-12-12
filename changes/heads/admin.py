from django.contrib import admin

from .models import Head, HeadImage, HeadReading


class ReadingInline(admin.TabularInline):
    model = HeadReading
    extra = 0


@admin.register(Head)
class HeadAdmin(admin.ModelAdmin):
    list_display = ("label", "laser_side", "yellow_led", "monitoring_side",
                    "channel", "bell", "note")
    inlines = [ReadingInline]


@admin.register(HeadReading)
class HeadReadingAdmin(admin.ModelAdmin):
    list_display = ("head", "taken_at", "stage", "channel", "boot", "boot_ma",
                    "drive_pct", "laser_ma", "green_out", "strokes",
                    "pt_v_lit", "pt_v_dark", "result")
    list_filter = ("stage", "result", "head")


@admin.register(HeadImage)
class HeadImageAdmin(admin.ModelAdmin):
    list_display = ("head", "taken_at", "channel", "caption", "size_bytes")
    list_filter = ("head",)
    exclude = ("png",)
    readonly_fields = ("size_bytes",)
