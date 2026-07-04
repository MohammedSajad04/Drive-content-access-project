from django.urls import path
from .views import (
    get_google_auth_url,
    auth_callback,
    google_status,
    google_disconnect,
    list_drive_files,
    stream_media,
    favorites_list,
    favorite_detail,
    albums_list,
    album_detail,
    album_remove_file
)

urlpatterns = [
    path('auth-url/', get_google_auth_url),
    path('callback', auth_callback),
    path('status/', google_status),
    path('disconnect/<int:account_id>/', google_disconnect),
    path('files/', list_drive_files),
    path('stream/<str:file_id>/', stream_media),
    path('favorites/', favorites_list),
    path('favorites/<str:file_id>/', favorite_detail),
    path('albums/', albums_list),
    path('albums/<int:album_id>/', album_detail),
    path('albums/<int:album_id>/files/<str:file_id>/', album_remove_file),
]
