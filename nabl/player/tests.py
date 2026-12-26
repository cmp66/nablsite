from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from tempfile import TemporaryDirectory
from pathlib import Path

from django.db import close_old_connections, connections
from django.test import TestCase, TransactionTestCase, SimpleTestCase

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
