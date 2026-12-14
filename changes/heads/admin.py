from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html

from . import constants as C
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


def _picture(obj, max_px, lazy):
    """An <img> of a saved picture (the same PNG the head's page shows, heads:image_png),
    linked to its full size page (heads:image).  Both pages are as open as the head pages."""
    png = reverse("heads:image_png", args=[obj.pk])
    page = reverse("heads:image", args=[obj.pk])
    return format_html(
        '<a href="{}"><img src="{}" alt="Graph picture of head {}"{} '
        'style="max-width:{}px;max-height:{}px;height:auto;border:1px solid #999"></a>',
        page, png, obj.head.label, format_html(' loading="lazy"') if lazy else "",
        max_px, max_px)


@admin.register(HeadImage)
class HeadImageAdmin(admin.ModelAdmin):
    list_display = ("thumbnail", "head", "taken_at", "channel", "caption", "size_bytes")
    list_filter = ("head",)
    exclude = ("png",)
    readonly_fields = ("picture", "size_bytes")

    def get_queryset(self, request):
        return super().get_queryset(request).defer("png").select_related("head")

    @admin.display(description="picture")
    def thumbnail(self, obj):
        return _picture(obj, C.ADMIN_THUMB_MAX_PX, lazy=True)

    @admin.display(description="picture")
    def picture(self, obj):
        return _picture(obj, C.ADMIN_PICTURE_MAX_PX, lazy=False)
