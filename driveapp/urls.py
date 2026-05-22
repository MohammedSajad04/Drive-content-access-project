from django.urls import path
from .views import google_login, auth_callback

urlpatterns = [
    path('login/', google_login),
    path('callback', auth_callback),
]
