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


class SeasonAndMemberAccessTests(TestCase):
    def test_season_selectors_keep_preparation_separate_from_play(self):
        from django.utils import timezone
        from .models import Season

        opened_at = timezone.now()
        previous = Season.objects.create(
            year=2026,
            card_year=2025,
            phase=Season.Phase.PLAYING,
            transactions_opened_at=opened_at,
            play_started_at=opened_at,
        )
        upcoming = Season.objects.create(year=2027, card_year=2026)
        self.assertEqual(Season.current_transaction_season(), previous)
        self.assertEqual(Season.current_play_season(), previous)

        previous.phase = Season.Phase.CLOSED
        previous.save()
        upcoming.phase = Season.Phase.OFFSEASON
        upcoming.transactions_opened_at = timezone.now()
        upcoming.save()
        self.assertEqual(Season.current_transaction_season(), upcoming)
        self.assertEqual(Season.current_play_season(), previous)

    def test_access_is_limited_to_linked_owner_and_season_participants(self):
        from django.contrib.auth import get_user_model
        from django.contrib.auth.models import AnonymousUser
        from stats.models import Teamresults
        from .access import owned_teams
        from .models import Divisions, MemberAccount, Members, Season, Teams

        user = get_user_model().objects.create_user(username="owner")
        member = Members.objects.create(firstname="Test", lastname="Owner")
        other_member = Members.objects.create(firstname="Other", lastname="Owner")
        team = Teams.objects.create(city="Current", nickname="Team", memberid=member)
        Teams.objects.create(city="Historical", nickname="Team", memberid=member)
        other_team = Teams.objects.create(
            city="Other", nickname="Team", memberid=other_member
        )
        pass_team = Teams.objects.create(
            id=0, city="Pass", nickname="", memberid=member
        )
        league = Leagues.objects.create(name="Test League")
        division = Divisions.objects.create(name="Test Division", leagueid=league)
        season = Season.objects.create(year=2027, card_year=2026)
        for participant in (team, other_team, pass_team):
            Teamresults.objects.create(
                teamid=participant,
                divisionid=division,
                leagueid=league,
                year=season.year,
                won=0,
                lost=0,
            )

        self.assertFalse(owned_teams(user, season).exists())
        self.assertFalse(owned_teams(AnonymousUser(), season).exists())
        MemberAccount.objects.create(user=user, member=member)
        self.assertEqual(list(owned_teams(user, season)), [team])
        team.memberid = other_member
        team.save()
        self.assertFalse(owned_teams(user, season).exists())
        team.memberid = member
        team.save()
        user.is_active = False
        user.save()
        self.assertFalse(owned_teams(user, season).exists())

    def test_legacy_markers_initialize_seasons_and_preserve_future_picks(self):
        from datetime import datetime, timezone
        from importlib import import_module
        from types import SimpleNamespace

        from django.db import connection
        from draft.models import Draftpicks
        from player.models import Transactions
        from .models import MemberAccount, Members, Season, Teams

        earlier = datetime(2025, 4, 30, tzinfo=timezone.utc)
        later = datetime(2026, 4, 30, tzinfo=timezone.utc)
        Transactions.objects.create(type=5, team1=2025, transdate=earlier)
        Transactions.objects.create(type=6, team1=2025, transdate=earlier)
        Transactions.objects.create(type=5, team1=2026, transdate=later)
        member = Members.objects.create(firstname="Test", lastname="Owner")
        slot = Teams.objects.create(city="Original", nickname="Team", memberid=member)
        owner = Teams.objects.create(city="Traded", nickname="Team", memberid=member)
        pick = Draftpicks.objects.create(
            draftyear=2027, slotteam=slot, ownerteam=owner, round=1
        )

        migration = import_module("league.migrations.0009_season_and_member_account")
        migration.initialize_seasons(apps, SimpleNamespace(connection=connection))

        self.assertEqual(Season.objects.get(year=2025).phase, Season.Phase.CLOSED)
        active = Season.current_transaction_season()
        self.assertEqual(active.year, 2026)
        self.assertEqual(active.phase, Season.Phase.OFFSEASON)
        self.assertEqual(active.transactions_opened_at, later)
        self.assertEqual(Season.current_play_season().year, 2025)
        future = Season.objects.get(year=2027)
        self.assertEqual(future.phase, Season.Phase.PREPARING)
        self.assertEqual(future.card_year, 2026)
        self.assertIsNone(future.transactions_opened_at)
        self.assertIsNone(future.play_started_at)
        pick.refresh_from_db()
        self.assertEqual(pick.ownerteam, owner)
        self.assertEqual(Transactions.objects.count(), 3)
        self.assertEqual(MemberAccount.objects.count(), 0)


class SharedSiteTests(TestCase):
    """Exercise public historical displays and authenticated navigation."""

    @classmethod
    def setUpTestData(cls):
        from django.contrib.auth import get_user_model
        from django.utils import timezone

        from player.models import Players, Rosterassign
        from stats.models import Teamresults
        from .models import Divisions, MemberAccount, Members, Season, Teams

        cls.owner = get_user_model().objects.create_user(
            username="owner", password="test-owner-password"
        )
        cls.unlinked = get_user_model().objects.create_user(username="unlinked")
        member = Members.objects.create(firstname="Private", lastname="Owner")
        MemberAccount.objects.create(user=cls.owner, member=member)
        cls.team = Teams.objects.create(
            city="Harbor", nickname="Kings", memberid=member
        )
        other_member = Members.objects.create(firstname="Other", lastname="Owner")
        other = Teams.objects.create(
            city="Valley", nickname="Bears", memberid=other_member
        )
        league = Leagues.objects.create(name="NABL")
        division = Divisions.objects.create(name="East", leagueid=league)
        for year, phase in ((2025, Season.Phase.CLOSED), (2026, Season.Phase.PLAYING)):
            Season.objects.create(
                year=year,
                card_year=year - 1,
                phase=phase,
                play_started_at=timezone.now(),
                transactions_opened_at=timezone.now(),
            )
            Teamresults.objects.create(
                year=year,
                teamid=cls.team,
                divisionid=division,
                leagueid=league,
                won=60 if year == 2025 else 25,
                lost=40 if year == 2025 else 25,
            )
        Teamresults.objects.create(
            year=2026, teamid=other, divisionid=division, leagueid=league, won=0, lost=0
        )
        Season.objects.create(year=2027, card_year=2026)
        player = Players.objects.create(
            firstname="Evan",
            lastname="Brooks",
            displayname="Evan Brooks",
            startyear=2020,
            endyear=2026,
        )
        Rosterassign.objects.create(playerid=player, teamid=cls.team, year=2025)

    def test_public_standings_use_play_season_and_hide_owner_identity(self):
        response = self.client.get("/")
        self.assertContains(response, "League dashboard")
        self.assertContains(response, "Harbor Kings")
        self.assertContains(response, "0.500")
        self.assertContains(response, "—")
        self.assertNotContains(response, "Private Owner")
        self.assertNotContains(response, "My Team")
        self.assertNotContains(response, "Management dashboard")
        self.assertNotContains(response, 'value="2027"')
        historical = self.client.get("/league/standings/", {"year": "2025"})
        self.assertContains(historical, "0.600")
        self.assertNotContains(historical, "Valley Bears")
        invalid = self.client.get("/league/standings/", {"year": "2027"})
        self.assertContains(invalid, "0.500")

    def test_public_historical_roster_uses_selected_year(self):
        path = f"/league/teams/{self.team.pk}/roster/"
        response = self.client.get(path, {"year": "2025"})
        self.assertContains(response, "Evan Brooks")
        self.assertNotContains(response, "Private Owner")
        response = self.client.get(path, {"year": "2026"})
        self.assertNotContains(response, "Evan Brooks")
        self.assertContains(response, "No roster assignments")

    def test_my_team_requires_linked_owner(self):
        response = self.client.get("/my-team/")
        self.assertRedirects(response, "/accounts/login/?next=/my-team/")
        self.client.force_login(self.unlinked)
        self.assertEqual(self.client.get("/my-team/").status_code, 403)
        self.assertNotContains(self.client.get("/"), "My Team")
        response = self.client.post(
            "/accounts/login/",
            {
                "username": "owner",
                "password": "test-owner-password",
                "next": "/my-team/",
            },
        )
        self.assertRedirects(response, "/my-team/")
        response = self.client.get("/my-team/")
        self.assertContains(response, "My Team")
        self.assertContains(response, f"/league/teams/{self.team.pk}/roster/?year=2026")
        self.assertNotContains(response, "Valley Bears")
        self.assertNotContains(response, "Private Owner")
        self.assertNotContains(response, "Management dashboard")
        self.assertEqual(self.client.post("/accounts/logout/").status_code, 302)
        self.assertEqual(self.client.get("/my-team/").status_code, 302)
