"""Pinned Chadwick identities and completed regular-season Retrosheet evidence."""

import csv
import hashlib
import io
import json
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from player.identity import SourcePlayer, apba_club_code, load_current_lahman


@dataclass(frozen=True)
class ProviderLink:
    """External identifiers from the pinned Chadwick register."""

    retro_id: str
    mlbam_id: str
    fangraphs_id: str


def csv_rows(archive, member, required):
    with archive.open(member) as source:
        reader = csv.DictReader(io.TextIOWrapper(source, encoding="utf-8-sig"))
        if not set(required) <= set(reader.fieldnames or ()):
            raise ValueError(f"Unexpected source columns in {member}")
        yield from reader


def verified_archive(directory, filename, checksum):
    path = directory / filename
    with path.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != checksum:
            raise ValueError(f"Identity snapshot checksum mismatch: {filename}")
    return zipfile.ZipFile(path)


def normalize_club(club, year):
    if club == "ANA":
        return "LAA"
    if club == "OAK" and year >= 2025:
        return "ATH"
    return club


class RetrosheetSnapshot:
    """Season-scoped appearance evidence, with full MLB identity crosswalk.

    Career spans come from Chadwick. Final club and position require actual
    regular-season game evidence. Position is available for the loaded year
    only, so historical imports cannot infer a player's later position.
    """

    provider = "chadwick-retrosheet"
    complete_population = True

    def __init__(self, directory, manifest, year):
        self.complete_through = year
        self.version = (
            f"Chadwick {manifest['chadwick_commit']} / "
            f"Retrosheet {manifest['retrosheet_release']}"
        )
        self.people = {}
        self.by_bbref = defaultdict(list)
        self.links = {}
        self.extra_names = defaultdict(set)
        season = manifest["seasons"][str(year)]
        with verified_archive(
            directory, f"{year}csvs.zip", season["sha256"]
        ) as archive:
            self._load_season(archive, year, season)
        with verified_archive(
            directory, "register.zip", manifest["register_sha256"]
        ) as archive:
            self._load_register(archive, manifest["chadwick_commit"])
        self.pending_aliases = {}
        for alias in manifest.get("pending_aliases", ()):
            if alias["year"] != year:
                continue
            person = self.verified_person(alias["uuid"])
            if not all(
                (
                    person.bbref_id == alias["bbref"],
                    self.final_club(person, year) == alias["club"],
                )
            ):
                raise ValueError("Pending alias no longer agrees with pinned crosswalk")
            self.pending_aliases[(alias["name"], alias["club"], year)] = alias

    def _load_season(self, archive, year, expected):
        summary = defaultdict(set)
        self.season_names = defaultdict(set)
        for row in csv_rows(
            archive, f"{year}allplayers.csv", ("id", "team", "first", "last")
        ):
            summary[row["id"]].add(row["team"])
            self.season_names[row["id"]].add(f"{row['first']} {row['last']}")
        games = {}
        for row in csv_rows(
            archive,
            f"{year}gameinfo.csv",
            ("gid", "date", "gametype", "box", "hometeam", "visteam", "season"),
        ):
            if row["gametype"] != "regular":
                continue
            if row["gid"] in games or row["box"] != "y" or row["season"] != str(year):
                raise ValueError("Duplicate, incomplete or wrong-year regular game")
            games[row["gid"]] = row
        self.clubs = {
            normalize_club(row[field], year)
            for row in games.values()
            for field in ("hometeam", "visteam")
        }
        if len(self.clubs) != 30 or len(games) != expected["games"]:
            raise ValueError("Retrosheet season game coverage mismatch")
        appearances = defaultdict(set)
        positions = defaultdict(lambda: defaultdict(set))
        played_games = set()
        fielding_positions = dict(
            zip(
                "123456789",
                ("P", "C", "1B", "2B", "3B", "SS", "LF", "CF", "RF"),
                strict=True,
            )
        )
        for table, extra in (
            ("batting", ("dh",)),
            ("pitching", ()),
            ("fielding", ("d_pos",)),
        ):
            for row in csv_rows(
                archive,
                f"{year}{table}.csv",
                ("gid", "id", "team", "date", "stattype", *extra),
            ):
                game = games.get(row["gid"])
                if game is None or row["stattype"] != "value":
                    continue
                if not all(
                    (
                        row["id"],
                        row["team"] in (game["hometeam"], game["visteam"]),
                        row["date"] == game["date"],
                    )
                ):
                    raise ValueError("Invalid Retrosheet appearance")
                player = row["id"]
                played_games.add(row["gid"])
                appearances[player].add((row["date"], row["team"]))
                if table == "fielding":
                    positions[player][fielding_positions[row["d_pos"]]].add(row["gid"])
                elif table == "batting" and row["dh"] == "1":
                    positions[player]["DH"].add(row["gid"])
        if played_games != games.keys() or len(appearances) != expected["players"]:
            raise ValueError("Retrosheet appearance coverage mismatch")
        self.retro_players = set(appearances)
        self.final_clubs = {}
        self.positions = {}
        for identifier, records in appearances.items():
            teams = {team for _, team in records}
            summary_teams = {
                team
                for team in summary[identifier]
                if normalize_club(team, year) in self.clubs
            }
            if teams != summary_teams:
                continue
            latest_date = max(date for date, _ in records)
            latest_clubs = {
                normalize_club(team, year)
                for date, team in records
                if date == latest_date
            }
            if len(latest_clubs) == 1:
                self.final_clubs[identifier] = latest_clubs.pop()
            self.positions[identifier] = Counter(
                {pos: len(ids) for pos, ids in positions[identifier].items()}
            )

    def _load_register(self, archive, commit):
        prefix = f"register-{commit}/data/"
        members = sorted(
            member
            for member in archive.namelist()
            if member.startswith(prefix + "people-") and member.endswith(".csv")
        )
        if not members:
            raise ValueError("Missing pinned Chadwick register shards")
        counts = {
            key: Counter()
            for key in (
                "key_uuid",
                "key_bbref",
                "key_retro",
                "key_mlbam",
                "key_fangraphs",
            )
        }
        records = []
        required = (
            *counts,
            "key_person",
            "name_first",
            "name_last",
            "name_given",
            "name_nick",
            "name_suffix",
            "mlb_played_first",
            "mlb_played_last",
        )
        for member in members:
            for row in csv_rows(archive, member, required):
                for key, index in counts.items():
                    if row[key]:
                        index[row[key]] += 1
                if row["key_bbref"] or row["key_retro"] in self.retro_players:
                    records.append(row)
        alias_ids = {}
        linked_retro = set()
        for row in records:
            uuid = row["key_uuid"]
            retro = row["key_retro"]
            bbref = row["key_bbref"]
            person = SourcePlayer(
                uuid,
                bbref,
                row["name_first"],
                row["name_last"],
                row["name_given"],
                int(row["mlb_played_first"] or 0),
                int(row["mlb_played_last"] or 0),
            )
            if not uuid or counts["key_uuid"][uuid] != 1:
                raise ValueError("Missing or duplicate Chadwick person UUID")
            self.people[uuid] = person
            if bbref:
                self.by_bbref[bbref].append(person)
            if all(
                (
                    retro in self.retro_players,
                    counts["key_retro"][retro] == 1,
                    bbref,
                    counts["key_bbref"][bbref] == 1,
                )
            ):
                linked_retro.add(retro)
                self.links[uuid] = ProviderLink(
                    retro,
                    (
                        row["key_mlbam"]
                        if counts["key_mlbam"][row["key_mlbam"]] == 1
                        else ""
                    ),
                    (
                        row["key_fangraphs"]
                        if counts["key_fangraphs"][row["key_fangraphs"]] == 1
                        else ""
                    ),
                )
            # Only names with actual appearances enter the source name index;
            # historical identities still resolve through their NABL BBRef IDs.
            if retro in self.retro_players:
                alias_ids[row["key_person"]] = uuid
                self.extra_names[uuid].update(self.season_names[retro])
                self.extra_names[uuid].add(
                    f"{row['name_first']} {row['name_last']} {row['name_suffix']}"
                )
                if row["name_nick"]:
                    self.extra_names[uuid].add(f"{row['name_nick']} {row['name_last']}")
        if linked_retro != self.retro_players:
            raise ValueError("Incomplete or ambiguous season crosswalk")
        for row in csv_rows(
            archive,
            prefix + "names.csv",
            ("key_person", "altname_first", "altname_last", "altname_given"),
        ):
            uuid = alias_ids.get(row["key_person"])
            if uuid and row["altname_last"]:
                for first in (row["altname_first"], row["altname_given"]):
                    if first:
                        self.extra_names[uuid].add(f"{first} {row['altname_last']}")

    def names_for(self, person):
        if person.source_id not in self.links:
            return ()
        names = set(self.extra_names[person.source_id])
        for first in (person.first_name, person.given_name):
            if first and person.last_name:
                names.add(f"{first} {person.last_name}")
        return names

    def verified_person(self, source_id):
        person = self.people.get(source_id)
        if person is None or source_id not in self.links:
            raise ValueError("Missing or conflicting season identity")
        if not 0 < person.start_year <= self.complete_through <= person.end_year:
            raise ValueError("Chadwick career span does not cover the season")
        return person

    def final_club(self, person, year):
        link = self.links.get(person.source_id)
        if link and year == self.complete_through:
            return self.final_clubs.get(link.retro_id)
        return None

    def position(self, person):
        link = self.links.get(person.source_id)
        if not link or person.end_year != self.complete_through:
            return None
        ranked = self.positions.get(link.retro_id, Counter()).most_common(2)
        if ranked and (len(ranked) == 1 or ranked[0][1] > ranked[1][1]):
            return ranked[0][0]
        return None

    def apba_club(self, label, year):
        club = apba_club_code(label, year)
        if year == self.complete_through and club in self.clubs:
            return club
        return None


def load_card_snapshot(year):
    """Use the reviewed pinned season when available, otherwise use Lahman."""
    directory = Path(__file__).resolve().parents[2] / "files/identity"
    manifest = json.loads((directory / "sources.json").read_text())
    latest_year = max(map(int, manifest["seasons"]))
    evidence_year = min(year, latest_year)
    if str(evidence_year) in manifest["seasons"]:
        try:
            return RetrosheetSnapshot(directory, manifest, evidence_year)
        except (KeyError, zipfile.BadZipFile) as error:
            raise ValueError("Invalid pinned identity snapshot") from error
    return load_current_lahman()
