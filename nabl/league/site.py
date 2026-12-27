"""Common display context for league pages, independent of operation permissions."""

from django.urls import NoReverseMatch, reverse

from .access import owned_teams
from .models import Season


def site_context(request):
    """Select an activated season and provide links to implemented screens.

    A display-season choice never grants team ownership or write permission.
    The development-only preview retains its existing staff and model grants.
    """
    if hasattr(request, "league_site_context"):
        return request.league_site_context

    seasons = list(Season.objects.exclude(phase=Season.Phase.PREPARING))
    play_season = next((s for s in seasons if s.play_started_at), None)
    current_season = play_season or (seasons[0] if seasons else None)
    selected_year = request.GET.get("year")
    selected_season = next(
        (s for s in seasons if str(s.year) == selected_year), current_season
    )
    teams = list(owned_teams(request.user, current_season)) if current_season else []

    preview_links = []
    if request.user.is_active and request.user.is_staff:
        for label, route, permissions in (
            (
                "APBA card import",
                "card-preview",
                ("player.view_players", "player.view_cardedplayers"),
            ),
            ("Player metadata", "metadata-preview", ("player.view_players",)),
        ):
            if request.user.has_perms(permissions):
                try:
                    preview_links.append((label, reverse(route)))
                except NoReverseMatch:
                    # Preview routes are registered only by development settings.
                    pass
    management_url = reverse("management-preview") if preview_links else None
    context = {
        "seasons": seasons,
        "selected_season": selected_season,
        "current_season": current_season,
        "owned_teams": teams,
        "preview_links": preview_links,
        "management_url": management_url,
    }
    request.league_site_context = context
    return context
