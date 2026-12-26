from django.contrib.auth import views as auth
from django.urls import include, path

from documents import template_views, views

urlpatterns = [
    path("healthz/", views.healthz, name="healthz"),
    path("login/", views.sign_in, name="login"),
    path("demo-login/", views.demo_sign_in, name="demo-login"),
    path("register/", views.register, name="register"),
    path("preferences/language/", views.set_language, name="set-language"),
    path("preferences/theme/", views.set_theme, name="set-theme"),
    path("settings/database/", views.database_status, name="database-settings"),
    path("templates/", template_views.template_list, name="template-list"),
    path("templates/new/", template_views.template_editor, name="template-create"),
    path("templates/<int:pk>/edit/", template_views.template_editor, name="template-edit"),
    path("templates/<int:pk>/test/", template_views.template_test, name="template-test"),
    path("logout/", auth.LogoutView.as_view(), name="logout"),
    path("", include("documents.urls")),
]
