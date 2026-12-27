"""Read-only league pages using the shared site layout."""

from itertools import groupby

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_safe

from player.models import Rosterassign
from stats.models import Teamresults

from .models import Teams
from .site import site_context


def standings_groups(season):
    """Return standings ordered by winning percentage within each division."""
    if season is None:
        return []
    results = Teamresults.objects.filter(year=season.year).exclude(teamid_id=0)
    results = results.select_related("teamid", "divisionid", "leagueid").order_by(
        "leagueid__name", "divisionid__name", "leagueid_id", "divisionid_id"
    )
    groups = []
    for _, division_results in groupby(
        results, key=lambda row: (row.leagueid_id, row.divisionid_id)
    ):
        rows = []
        for result in division_results:
            games = result.won + result.lost
            percentage = result.won / games if games else None
            rows.append({"result": result, "percentage": percentage})
        rows.sort(
            key=lambda row: (
                -(row["percentage"] if row["percentage"] is not None else -1),
                -row["result"].won,
                row["result"].teamid.city,
                row["result"].teamid.nickname,
            )
        )
        first = rows[0]["result"]
        groups.append(
            {
                "league": first.leagueid.name,
                "division": first.divisionid.name,
                "rows": rows,
            }
        )
    return groups


@require_safe
def home(request):
    return render(
        request,
        "league/standings.html",
        {
            "title": "League dashboard",
            "groups": standings_groups(site_context(request)["selected_season"]),
        },
    )


@require_safe
def standings(request):
    return render(
        request,
        "league/standings.html",
        {
            "title": "Standings",
            "groups": standings_groups(site_context(request)["selected_season"]),
        },
    )


@require_safe
def teams(request):
    season = site_context(request)["selected_season"]
    participants = Teams.objects.none()
    if season:
        participants = Teams.objects.filter(teamresults__year=season.year).exclude(pk=0)
    return render(
        request, "league/teams.html", {"teams": participants, "title": "Teams"}
    )


@require_safe
def roster(request, team_id):
    season = site_context(request)["selected_season"]
    queryset = (
        Teams.objects.filter(teamresults__year=season.year).exclude(pk=0)
        if season
        else Teams.objects.none()
    )
    team = get_object_or_404(queryset, pk=team_id)
    players = (
        Rosterassign.objects.filter(teamid=team, year=season.year)
        .select_related("playerid")
        .order_by("playerid__lastname", "playerid__firstname")
    )
    return render(request, "league/roster.html", {"team": team, "players": players})


@login_required
@require_safe
def my_team(request):
    context = site_context(request)
    if not context["owned_teams"]:
        raise PermissionDenied
    return render(
        request,
        "league/teams.html",
        {
            "teams": context["owned_teams"],
            "title": "My Team",
            "my_team": True,
        },
    )
