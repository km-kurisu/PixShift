from django.urls import path

from converter_app import views


urlpatterns = [
    path("", views.index, name="index"),
    path("api/csrf/", views.csrf_cookie, name="csrf_cookie"),
    path("api/progress/<uuid:job_id>/", views.conversion_progress, name="conversion_progress"),
    path("api/convert/", views.convert_batch, name="convert_batch"),
    path("api/audit-log/", views.download_audit_log, name="download_audit_log"),
]
