"""Root URL configuration for SmartDoc."""

from django.contrib import admin
from django.urls import include, path


urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("apps.templates_manager.urls")),
]
