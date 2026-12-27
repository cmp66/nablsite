"""Owner-based team scope for authenticated league features."""

from .models import Teams


def owned_teams(user, season):
    """Teams whose recorded owner is the linked user and that play in this year.

    Callers must also enforce the operation's permission and season phase.
    Historical teams and the special Pass team do not grant implicit access.
    """
    if not user.is_authenticated or not user.is_active:
        return Teams.objects.none()

    return Teams.objects.filter(
        memberid__memberaccount__user=user, teamresults__year=season.year
    ).exclude(pk=0)
