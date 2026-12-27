from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from tempfile import TemporaryDirectory
from pathlib import Path

from django.db import close_old_connections, connections
from django.test import TestCase, TransactionTestCase, SimpleTestCase, override_settings

from player.identity import IdentityResolver, LahmanSnapshot, SourcePlayer
from player.identity_services import (
    apply_metadata,
    create_carded_player,
    create_verified_player,
    preview_metadata,
)
from player.models import CardedPlayers, PlayerCreationDecision, Players


def snapshot_fixture():
    snapshot = LahmanSnapshot.__new__(LahmanSnapshot)
    snapshot.complete_through = 2025
    people = [
        SourcePlayer("smithwi01", "smithwi01", "Will", "Smith", "William", 2019, 2025),
        SourcePlayer("smithwi02", "smithwi02", "Will", "Smith", "Will", 2012, 2025),
    ]
    snapshot.people = {person.source_id: person for person in people}
    snapshot.by_bbref = {person.bbref_id: [person] for person in people}
    snapshot.clubs = {2025: {"LAN", "ATL", "HOU"}}
    snapshot.appearances = {
        ("smithwi01", 2025): {"LAN"},
        ("smithwi02", 2025): {"ATL", "HOU"},
    }
    snapshot.stints = {
        ("smithwi01", 2025): {1: {"LAN"}},
        ("smithwi02", 2025): {1: {"ATL"}, 2: {"HOU"}},
    }
    snapshot.positions = {
        ("smithwi01", 2025): Counter({"C": 100, "DH": 25}),
        ("smithwi02", 2025): Counter({"P": 60}),
    }
    return snapshot


class PlayerIdentityTests(TestCase):
    def setUp(self):
        self.snapshot = snapshot_fixture()

    def test_same_name_final_club_and_missing_evidence(self):
        resolver = IdentityResolver(self.snapshot, [])
        self.assertEqual(
            resolver.resolve_apba(
                "Will Smith", "Houston", 2025
            ).selected.source.bbref_id,
            "smithwi02",
        )
        self.assertEqual(
            resolver.resolve_apba(
                "Will Smith", "LosAngeles", 2025
            ).selected.source.bbref_id,
            "smithwi01",
        )
        self.snapshot.stints[("smithwi02", 2025)] = {1: {"ATL"}}
        self.assertEqual(
            resolver.resolve_apba("Will Smith", "LosAngeles", 2025).status, "review"
        )
        self.assertEqual(
            resolver.resolve_apba("Will Smith", "Houston", 2026).status, "review"
        )

    def test_news_first_then_card_preserves_identity(self):
        player = create_verified_player(
            self.snapshot,
            "smithwi01",
            "William Smith",
            {"source": "rotowire", "name": "Will Smith"},
            "commissioner",
        )
        card_player = create_carded_player(
            self.snapshot,
            "smithwi01",
            "Will Smith",
            "Will Smith",
            "LosAngeles",
            2025,
            "commissioner",
        )
        self.assertEqual(player.pk, card_player.pk)
        self.assertEqual(card_player.displayname, "William Smith")
        self.assertEqual(CardedPlayers.objects.count(), 1)
        self.assertEqual(PlayerCreationDecision.objects.count(), 1)
        create_carded_player(
            self.snapshot,
            "smithwi01",
            "Will Smith",
            "Will Smith",
            "LosAngeles",
            2025,
            "commissioner",
        )
        self.assertEqual(CardedPlayers.objects.count(), 1)

    def test_failed_attachment_rolls_back_creation(self):
        def fail(player):
            raise ValueError("Attachment failed")

        with self.assertRaises(ValueError):
            create_verified_player(
                self.snapshot,
                "smithwi01",
                "Will Smith",
                {"source": "rotowire", "name": "Will Smith"},
                "commissioner",
                attach=fail,
            )
        self.assertFalse(Players.objects.exists())
        self.assertFalse(PlayerCreationDecision.objects.exists())

    def test_metadata_preserves_names_and_ids_and_checks_staleness(self):
        player = Players.objects.create(
            firstname="William",
            lastname="Smith",
            displayname="Will Smith (C)",
            bbrefid="smithwi01",
            fangraphsid="123",
            rotowireid="123",
            startyear=2020,
            endyear=2024,
            position="DH",
            bbreflink="historical",
        )
        preview = preview_metadata(self.snapshot, [player], 2025)[0]
        self.assertEqual(preview.status, "changed")
        self.assertEqual(
            preview_metadata(self.snapshot, [player], 2026)[0].status, "stale_source"
        )
        self.assertEqual(apply_metadata(self.snapshot, [preview]), 1)
        player.refresh_from_db()
        self.assertEqual(
            (player.startyear, player.endyear, player.position), (2019, 2025, "C")
        )
        self.assertEqual(
            (
                player.firstname,
                player.displayname,
                player.fangraphsid,
                player.rotowireid,
            ),
            ("William", "Will Smith (C)", "123", "123"),
        )
        with self.assertRaises(ValueError):
            apply_metadata(self.snapshot, [preview])

    def test_name_variants_and_typo_suggestions_are_conservative(self):
        from player.identity import name_keys

        self.assertTrue(name_keys("José Luis Núñez Jr.") & name_keys("Jose Luis Nunez"))
        self.assertTrue(name_keys("J.D. Martinez") & name_keys("JD Martinez"))
        self.assertTrue(name_keys("O’Neill") & name_keys("O'Neill"))
        resolver = IdentityResolver(self.snapshot, [])
        self.assertEqual(
            resolver.resolve_apba("Wil Smith", "Houston", 2025).status, "review"
        )
        self.assertIn("will smith", resolver.suggest_names("Wil Smith"))
        self.assertEqual(
            resolver.candidates_by_bbref("smithwi02", 2025)[0].final_club, "HOU"
        )
        self.assertEqual(
            resolver.resolve_apba("Will Smith", "Unknown", 2025).status, "review"
        )

    def test_reviewed_alias_is_source_and_season_specific(self):
        from player.identity import ReviewedAlias

        resolver = IdentityResolver(
            self.snapshot,
            [],
            [ReviewedAlias("W. M. Smith", "smithwi02", "apba", 2025, "HOU")],
        )
        self.assertEqual(
            resolver.resolve_apba("W. M. Smith", "Houston", 2025).status, "new"
        )
        self.assertFalse(resolver.candidates("W. M. Smith", 2025, source="rotowire"))

    def test_reviewed_baseball_reference_fallback(self):
        from player.identity import ReviewedBBRefEvidence, ReviewedBBRefSnapshot

        person = SourcePlayer(
            "rookiex01", "rookiex01", "Rookie", "Example", "Rookie", 2026, 2026
        )
        evidence = ReviewedBBRefEvidence(
            person,
            {2026: ("ATL", "HOU")},
            "DH",
            "https://www.baseball-reference.com/players/r/rookiex01.shtml",
        )
        fallback = ReviewedBBRefSnapshot([evidence], 2026)
        resolver = IdentityResolver(fallback, [])
        # The reviewed evidence covers only one player, so no automatic match.
        self.assertEqual(
            resolver.resolve_apba("Rookie Example", "Houston", 2026).status, "review"
        )
        player = create_carded_player(
            fallback,
            person.source_id,
            "Rookie Example",
            "Rookie Example",
            "Houston",
            2026,
            "commissioner",
        )
        self.assertEqual(player.position, "DH")
        decision = PlayerCreationDecision.objects.get(player=player)
        self.assertEqual(decision.source_provider, "bbref")
        self.assertIsNone(decision.lahman_id)
        self.assertEqual(decision.source_reference, evidence.url)

    def test_same_team_same_name_and_position_tie_require_review(self):
        self.snapshot.stints[("smithwi01", 2025)] = {1: {"HOU"}}
        self.snapshot.appearances[("smithwi01", 2025)] = {"HOU"}
        resolver = IdentityResolver(self.snapshot, [])
        self.assertEqual(
            resolver.resolve_apba("Will Smith", "Houston", 2025).status, "review"
        )
        self.snapshot.positions[("smithwi01", 2025)] = Counter({"C": 50, "DH": 50})
        with self.assertRaises(ValueError):
            create_verified_player(
                self.snapshot,
                "smithwi01",
                "Will Smith",
                {"source": "rotowire", "name": "Will Smith"},
                "commissioner",
            )


class SourceSnapshotTests(SimpleTestCase):
    def test_blank_and_stale_final_game_use_latest_observed_season(self):
        tables = {
            "People": (
                "playerID,bbrefID,nameFirst,nameLast,nameGiven,debut,finalGame\n"
                "active01,active01,Active,Player,Active,2024-04-01,\n"
                "return01,return01,Returning,Player,Returning,2023-04-01,2023-09-03\n"
            ),
            "Teams": "yearID,teamID\n2025,HOU\n",
            "Appearances": (
                "playerID,yearID,teamID,G_p,G_c,G_1b,G_2b,G_3b,G_ss,G_lf,G_cf,G_rf,G_dh\n"
                "active01,2025,HOU,0,0,0,0,0,0,0,0,0,50\n"
                "return01,2025,HOU,20,0,0,0,0,0,0,0,0,0\n"
            ),
            "Batting": "playerID,yearID,stint,teamID\nactive01,2025,1,HOU\n",
            "Pitching": "playerID,yearID,stint,teamID\nreturn01,2025,1,HOU\n",
            "Fielding": "playerID,yearID,stint,teamID\n",
        }
        with TemporaryDirectory() as directory:
            for table, contents in tables.items():
                (Path(directory) / f"{table}.csv").write_text(contents)
            snapshot = LahmanSnapshot(directory, 2025)
        for identifier, position in (("active01", "DH"), ("return01", "P")):
            person = snapshot.verified_person(identifier)
            self.assertEqual(person.end_year, 2025)
            self.assertEqual(snapshot.final_club(person, 2025), "HOU")
            self.assertEqual(snapshot.position(person), position)


class ConcurrentCreationTests(TransactionTestCase):
    def test_apba_and_news_discovery_converge_on_one_identity(self):
        snapshot = snapshot_fixture()
        barrier = Barrier(2)

        def discover(source):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                if source == "apba":
                    player = create_carded_player(
                        snapshot,
                        "smithwi01",
                        "Will Smith",
                        "Will Smith",
                        "LosAngeles",
                        2025,
                        "commissioner",
                    )
                else:
                    player = create_verified_player(
                        snapshot,
                        "smithwi01",
                        "Will Smith",
                        {"source": "rotowire", "name": "Will Smith"},
                        "commissioner",
                    )
                return player.pk
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            player_ids = list(executor.map(discover, ("apba", "rotowire")))
        self.assertEqual(player_ids[0], player_ids[1])
        self.assertEqual(Players.objects.count(), 1)
        self.assertEqual(CardedPlayers.objects.count(), 1)
        self.assertEqual(PlayerCreationDecision.objects.count(), 1)


@override_settings(ROOT_URLCONF="nabl.urls_dev")
class ManagementPreviewTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model

        self.user = get_user_model().objects.create_superuser(
            username="preview", password="preview"
        )
        self.client.force_login(self.user)
        self.snapshot = snapshot_fixture()
        self.player = Players.objects.create(
            firstname="William",
            lastname="Smith",
            displayname="Will Smith",
            bbrefid="smithwi01",
            bbreflink="",
            startyear=2019,
            endyear=2024,
            position="DH",
        )

    def test_card_preview_classifies_without_writes(self):
        from unittest.mock import patch
        from django.core.files.uploadedfile import SimpleUploadedFile

        CardedPlayers.objects.create(
            playerid=self.player,
            season=2025,
            playername="Will Smith",
            mlbteam="LosAngeles",
        )
        upload = SimpleUploadedFile(
            "cards.csv",
            b"\xef\xbb\xbfLosAngeles,Will Smith,\r\nHouston,Will Smith,,\r\nUnknown,Will Smith,\r\nAtlanta,Unknown Player,\r\nAtlanta,Unknown Player,\r\n",
        )
        with patch(
            "player.management_preview.load_current_lahman", return_value=self.snapshot
        ):
            response = self.client.post(
                "/management/cards/", {"card_year": 2025, "card_list": upload}
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [row["status"] for row in response.context["rows"]],
            ["existing_card", "new", "review", "duplicate", "duplicate"],
        )
        self.assertContains(response, "Proposed NABL display name")
        self.assertEqual(Players.objects.count(), 1)
        self.assertEqual(CardedPlayers.objects.count(), 1)

    def test_pdf_preview_uses_printed_year_and_holds_stale_source(self):
        from unittest.mock import patch
        from django.core.files.uploadedfile import SimpleUploadedFile
        from player.apba_pdf import CardList

        response = self.client.get("/management/cards/")
        self.assertContains(response, "APBA card list (PDF)")
        self.assertContains(response, 'accept=".pdf,.csv,application/pdf,text/csv"')
        parsed = CardList(2026, "11/20/2026", [(1, "LosAngeles", "Will Smith")])
        with (
            patch("player.management_preview.extract_card_list", return_value=parsed),
            patch(
                "player.management_preview.load_current_lahman",
                return_value=self.snapshot,
            ),
        ):
            response = self.client.post(
                "/management/cards/",
                {"card_list": SimpleUploadedFile("cards.pdf", b"%PDF-1.4")},
            )
            self.assertContains(response, "2027 NABL season")
            self.assertContains(response, "11/20/2026")
            self.assertEqual(response.context["rows"][0]["status"], "review")
            response = self.client.post(
                "/management/cards/",
                {
                    "card_year": 2025,
                    "card_list": SimpleUploadedFile("cards.pdf", b"%PDF-1.4"),
                },
            )
            self.assertContains(response, "Entered year does not match the PDF title")
        self.assertEqual(CardedPlayers.objects.count(), 0)

    def test_metadata_preview_selection_and_staleness(self):
        from unittest.mock import patch

        with patch(
            "player.management_preview.load_current_lahman", return_value=self.snapshot
        ):
            response = self.client.post(
                "/management/metadata/",
                {"as_of_year": 2025, "player_ids": str(self.player.pk)},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.context["rows"][0][1].status, "changed")
            self.assertContains(response, "2019 / 2025 / C")
            response = self.client.post("/management/metadata/", {"as_of_year": 2026})
            self.assertEqual(response.context["rows"][0][1].status, "stale_source")
        self.player.refresh_from_db()
        self.assertEqual((self.player.endyear, self.player.position), (2024, "DH"))

    def test_prototype_access_and_validation(self):
        from django.contrib.auth import get_user_model
        from django.core.files.uploadedfile import SimpleUploadedFile

        response = self.client.post(
            "/management/cards/",
            {
                "card_year": 2025,
                "card_list": SimpleUploadedFile("invalid.csv", b"invalid"),
            },
        )
        self.assertContains(response, "expected team and player name")
        response = self.client.post(
            "/management/metadata/", {"as_of_year": 2025, "player_ids": "bad"}
        )
        self.assertContains(response, "Enter comma-separated numeric player IDs")
        self.client.force_login(
            get_user_model().objects.create_user(username="staff", is_staff=True)
        )
        self.assertNotContains(self.client.get("/"), "Management dashboard")
        self.assertEqual(self.client.get("/management/").status_code, 403)
        self.assertEqual(self.client.get("/management/cards/").status_code, 403)
        self.assertEqual(self.client.get("/management/metadata/").status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get("/management/").status_code, 302)

    def test_management_navigation_matches_preview_permissions(self):
        from django.contrib.auth import get_user_model
        from django.contrib.auth.models import Permission
        from django.test import override_settings

        staff = get_user_model().objects.create_user(
            username="metadata-staff", is_staff=True
        )
        staff.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="player", codename="view_players"
            )
        )
        self.client.force_login(staff)
        response = self.client.get("/management/")
        self.assertContains(response, "Management dashboard")
        self.assertContains(response, "Player metadata")
        self.assertNotContains(response, "/management/cards/")
        self.assertEqual(self.client.get("/management/cards/").status_code, 403)
        self.assertEqual(self.client.get("/management/metadata/").status_code, 200)
        with override_settings(ROOT_URLCONF="nabl.urls"):
            self.assertNotContains(self.client.get("/"), "Management dashboard")
            self.assertEqual(self.client.get("/management/").status_code, 404)


class APBACardPDFTests(SimpleTestCase):
    def setUp(self):
        from player.apba_pdf import AMERICAN_LEAGUE, NATIONAL_LEAGUE

        headers = list(NATIONAL_LEAGUE) + list(AMERICAN_LEAGUE)
        self.pages = []
        for page in range(5):
            start = page * 6
            end = start + 6
            columns = headers[start:end]
            lines = [
                "APBA Pro Baseball 2026 Season Carded Player List for 900-card Base Set Revised 11/20/2026",
                "    ".join(columns),
            ]
            lines.extend(
                "    ".join(f"Player {page}-{row}-{column}" for column in range(6))
                for row in range(30)
            )
            lines.append(f"Page {page + 1} of 5")
            self.pages.append("\n".join(lines))

    def test_full_list_and_city_disambiguation(self):
        from player.apba_pdf import parse_card_table

        result = parse_card_table(self.pages)
        self.assertEqual((result.year, result.revision), (2026, "11/20/2026"))
        self.assertEqual(len(result.observations), 900)
        counts = Counter(team for _, team, _ in result.observations)
        self.assertEqual(len(counts), 30)
        self.assertEqual(set(counts.values()), {30})
        self.assertEqual(result.observations[2], (3, "ChiCubs", "Player 0-0-2"))
        self.assertEqual(result.observations[365], (366, "ChiSox", "Player 2-0-5"))

    def test_reject_incomplete_or_changed_layout(self):
        from player.apba_pdf import extract_card_list, parse_card_table

        with self.assertRaisesMessage(ValueError, "five APBA"):
            parse_card_table(self.pages[:-1])
        corrupted = self.pages.copy()
        corrupted[0] = corrupted[0].replace("ATLANTA", "ARIZONA")
        with self.assertRaisesMessage(ValueError, "repeated team"):
            parse_card_table(corrupted)
        corrupted[0] = self.pages[0].replace("Player 0-0-0    ", "")
        with self.assertRaisesMessage(ValueError, "expected six names"):
            parse_card_table(corrupted)
        with self.assertRaisesMessage(ValueError, "Unable to read"):
            extract_card_list(b"%PDF-1.4\ninvalid")
