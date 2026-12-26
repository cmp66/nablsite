from django.apps import apps
from django.test import TestCase

from .models import Leagues


class LeagueDatabaseTests(TestCase):
    def test_create_league(self):
        league = Leagues.objects.create(name="Test League")
        self.assertEqual(Leagues.objects.get(pk=league.pk).name, "Test League")

    def test_managed_legacy_models_have_queryable_tables(self):
        for app_label in ("league", "player", "draft", "stats"):
            for model in apps.get_app_config(app_label).get_models():
                if model._meta.managed:
                    with self.subTest(model=model._meta.label):
                        # Selecting the model checks every mapped column, even on an empty table.
                        list(model.objects.all()[:1])

    def test_generated_ids_and_independent_sequences(self):
        from django.utils import timezone

        from draft.models import Draftpicks
        from player.models import CardedPlayers, Players, Rosterassign, Rostermove
        from player.models import Rosters, Transactions
        from .models import Members, Teams

        member = Members.objects.create(firstname="Test", lastname="Member")
        team = Teams.objects.create(city="Test", nickname="Team", memberid=member)
        roster = Rosters.objects.create(name="Test", season=2026, teamid=team)
        player = Players.objects.create(
            firstname="Test",
            lastname="Player",
            displayname="Test Player",
            startyear=2020,
            endyear=2026,
        )
        transaction = Transactions.objects.create(
            type=1, transdate=timezone.now(), team1=team.pk
        )
        pick = Draftpicks.objects.create(
            draftyear=2026, slotteam=team, ownerteam=team, round=1
        )
        move = Rostermove.objects.create(
            type=1,
            teamid=team,
            transactionid=transaction,
            resourcetype=2,
            resourceid=pick.pk,
        )
        card = CardedPlayers.objects.create(playername="Test Player", season=2026)
        Rosterassign.objects.create(playerid=player, teamid=team, year=2026)
        next_card = CardedPlayers.objects.create(playername="Test Player", season=2027)

        self.assertIsNotNone(roster.pk)
        self.assertEqual(move.transactionid_id, transaction.pk)
        self.assertEqual(move.resourceid, pick.pk)
        self.assertEqual(next_card.pk, card.pk + 1)
