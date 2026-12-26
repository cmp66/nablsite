from django.apps import apps
from django.test import TestCase

from .models import Leagues


class LeagueDatabaseTests(TestCase):
    def test_create_league(self):
        league = Leagues.objects.create(name="Test League")
        self.assertEqual(Leagues.objects.get(pk=league.pk).name, "Test League")

    def test_managed_legacy_models_have_queryable_tables(self):
        for app_label in ("league", "player", "draft", "stats", "rotowire"):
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

    def test_historical_key_constraints_and_optional_players(self):
        from django.db import IntegrityError, transaction

        from draft.models import Draftpicks
        from player.models import CardedPlayers, Playercuts, Players
        from rotowire.models import Rotowire, Rotowiremissing
        from stats.models import Gameresults, Statrecords
        from .models import Members, Schedules, Teams

        member = Members.objects.create(firstname="Test", lastname="Member")
        team = Teams.objects.create(city="Test", nickname="Home", memberid=member)
        visitor = Teams.objects.create(city="Test", nickname="Visitor", memberid=member)
        player = Players.objects.create(
            firstname="A" * 40,
            lastname="Player",
            displayname="Test Player",
            startyear=2020,
            endyear=2026,
            position=None,
        )
        schedule = Schedules.objects.create(
            year=2026, hometeam=team, visitteam=visitor, playmonth=10, monthidx=4
        )
        schedule.full_clean()
        pick = Draftpicks.objects.create(
            draftyear=2027, slotteam=team, ownerteam=team, round=1
        )
        game = Gameresults.objects.create(
            scheduleid=schedule, gamenumber=1, homeruns=2, visitruns=1
        )
        pass_team = Teams.objects.create(
            id=0, city="Pass", nickname="Pass", memberid=member
        )
        forfeited_pick = Draftpicks.objects.create(
            draftyear=2027, slotteam=visitor, ownerteam=pass_team, round=1
        )
        pick.refresh_from_db()
        forfeited_pick.refresh_from_db()
        self.assertIsNone(pick.playerid)
        self.assertIsNone(forfeited_pick.playerid)
        self.assertEqual(pick.ownerteam_id, team.pk)
        self.assertEqual(forfeited_pick.ownerteam_id, 0)
        self.assertIsNone(game.homepitcher)
        self.assertIsNone(game.visitpitcher)

        card_fields = dict(playername="Test Player", playerid=player, season=2026)
        CardedPlayers.objects.create(**card_fields)
        with self.assertRaises(IntegrityError), transaction.atomic():
            CardedPlayers.objects.create(**card_fields)

        stat_fields = dict(playerid=player, teamid=team, season=2026)
        stat = Statrecords.objects.create(**stat_fields)
        self.assertEqual(Statrecords.objects.get(pk=stat.pk).playerid, player)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Statrecords.objects.create(**stat_fields)

        cut = Playercuts.objects.create(playerid=player, teamid=team, season=2026)
        self.assertEqual(cut.pk, player.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Playercuts.objects.create(playerid=player, teamid=visitor, season=2027)

        # Preserve historical news that references a removed player.
        news = Rotowire.objects.create(player_id=999999, mlbteam="Test")
        self.assertEqual(Rotowire.objects.get(pk=news.pk).player_id, 999999)
        missing = Rotowiremissing.objects.create(playername="Test", mlbteam="Test")
        self.assertEqual(missing.active_mlb, 0)

    def test_schedule_month_order_and_rollover(self):
        from django.core.exceptions import ValidationError

        from .management import LeagueManager
        from .models import Members, Schedules, Teams

        member = Members.objects.create(firstname="Test", lastname="Member")
        home = Teams.objects.create(city="Test", nickname="Home", memberid=member)
        visitor = Teams.objects.create(city="Test", nickname="Visitor", memberid=member)
        # Insert out of order to verify that January follows December in queries.
        schedule_slots = [(13, 2), (12, 4), (5, 1), (13, 1)]
        for month, index in schedule_slots:
            schedule = Schedules.objects.create(
                year=2026,
                hometeam=home,
                visitteam=visitor,
                playmonth=month,
                monthidx=index,
            )
            schedule.full_clean()

        self.assertEqual(schedule.get_playmonth_display(), "Jan")
        with self.assertRaises(ValidationError):
            Schedules._meta.get_field("playmonth").clean(1, schedule)

        LeagueManager().migrate_schedules(2027, 2026)
        expected_order = [(5, 1), (12, 4), (13, 1), (13, 2)]
        for year in (2026, 2027):
            with self.subTest(year=year):
                self.assertEqual(
                    list(
                        Schedules.objects.filter(year=year)
                        .order_by("playmonth", "monthidx")
                        .values_list("playmonth", "monthidx")
                    ),
                    expected_order,
                )
