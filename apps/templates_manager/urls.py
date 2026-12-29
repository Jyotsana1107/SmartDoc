"""Browser routes for template setup and document generation."""

from django.urls import path

from apps.templates_manager import views


app_name = "templates_manager"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("templates/upload/", views.upload_template, name="upload_template"),
    path(
        "templates/configure/",
        views.configure_template,
        name="configure_template",
    ),
    path(
        "templates/configure/cancel/",
        views.cancel_template_upload,
        name="cancel_template_upload",
    ),
    path(
        "templates/<uuid:template_id>/generate/",
        views.generate_document,
        name="generate_document",
    ),
]
