from django.contrib.auth import views as auth
from django.urls import include, path

from documents import views

urlpatterns = [
    path("login/", views.sign_in, name="login"),
    path("register/", views.register, name="register"),
    path("logout/", auth.LogoutView.as_view(), name="logout"),
    path("", include("documents.urls")),
]
