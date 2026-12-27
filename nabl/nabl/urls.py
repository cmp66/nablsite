"""Common NABL site routes."""

from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path

from league import views

urlpatterns = [
    path("", views.home, name="home"),
    path("league/standings/", views.standings, name="standings"),
    path("league/teams/", views.teams, name="teams"),
    path("league/teams/<int:team_id>/roster/", views.roster, name="roster"),
    path("my-team/", views.my_team, name="my-team"),
    path(
        "accounts/login/",
        auth_views.LoginView.as_view(template_name="league/login.html"),
        name="login",
    ),
    path(
        "accounts/logout/",
        auth_views.LogoutView.as_view(next_page="home"),
        name="logout",
    ),
    path("admin/", admin.site.urls),
]
