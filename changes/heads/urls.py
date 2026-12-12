from django.urls import path

from . import views

app_name = "heads"

urlpatterns = [
    path("", views.heads_page, name="list"),
    path("add/", views.head_add, name="add"),
    path("backup/now/", views.backup_now, name="backup_now"),
    path("backup/file/<str:name>", views.backup_file, name="backup_file"),
    path("records.json", views.records_download, name="records_download"),
    path("records/add/", views.records_add, name="records_add"),
    path("head/<str:label>/", views.head_page, name="head"),
    path("head/<str:label>/change/", views.head_change, name="change"),
    path("head/<str:label>/readings/add/", views.reading_add, name="reading_add"),
    path("channel/", views.channel_lookup, name="channel"),
    path("capture/", views.capture_save, name="capture"),
    path("image/<int:pk>/", views.image_page, name="image"),
    path("image/<int:pk>/picture.png", views.image_png, name="image_png"),
]
