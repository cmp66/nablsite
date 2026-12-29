"""Read-only player identity and MLB season evidence from a Lahman snapshot."""

import csv
from difflib import get_close_matches
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from unidecode import unidecode

APBA_CLUBS = dict(
    zip(
        (
            "Arizona Atlanta Baltimore Boston ChiSox ChiCubs Cincinnati Cleveland Colorado "
            "Detroit Houston KansasCity LAAngels LosAngeles Miami Milwaukee Minnesota "
            "NYYankees NYMets Oakland Philadelphia Pittsburgh SanDiego Seattle SanFrancisco "
            "StLouis TampaBay Texas Toronto Washington"
        ).split(),
        (
            "ARI ATL BAL BOS CHA CHN CIN CLE COL DET HOU KCA LAA LAN MIA MIL MIN NYA NYN "
            "OAK PHI PIT SDN SEA SFN SLN TBA TEX TOR WAS"
        ).split(),
        strict=True,
    )
)
POSITIONS = {
    "G_p": "P",
    "G_c": "C",
    "G_1b": "1B",
    "G_2b": "2B",
    "G_3b": "3B",
    "G_ss": "SS",
    "G_lf": "LF",
    "G_cf": "CF",
    "G_rf": "RF",
    "G_dh": "DH",
}


def apba_club_code(label, year):
    """Translate APBA club labels, including its retained Oakland label."""
    label = label.lstrip("\ufeff").strip()
    club = APBA_CLUBS.get(label)
    if label == "Athletics" or club == "OAK":
        return "ATH" if year >= 2025 else "OAK"
    return club


def name_keys(name):
    """Search literal, transliterated and punctuation/suffix variants."""
    literal = " ".join(unicodedata.normalize("NFC", name).casefold().split())
    ascii_name = unidecode(literal)
    compact = re.sub(r"[^a-z0-9 ]", "", ascii_name)
    suffixless = re.sub(r" (jr|sr|ii|iii|iv)$", "", compact)
    return {key for key in (literal, ascii_name, compact, suffixless) if key}


@dataclass(frozen=True)
class SourcePlayer:
    source_id: str
    bbref_id: str
    first_name: str
    last_name: str
    given_name: str
    start_year: int
    end_year: int


@dataclass(frozen=True)
class Candidate:
    source: SourcePlayer | None
    player_id: int | None
    final_club: str | None


@dataclass(frozen=True)
class Resolution:
    status: str
    candidates: tuple[Candidate, ...]
    selected: Candidate | None = None


class LahmanSnapshot:
    """Load all identity/stint tables and cross-check ordered clubs with appearances."""

    provider = "lahman"
    complete_population = True

    def __init__(self, directory, complete_through):
        self.complete_through = complete_through
        self.people = {}
        self.by_bbref = defaultdict(list)
        self.appearances = defaultdict(set)
        self.positions = defaultdict(Counter)
        self.stints = defaultdict(lambda: defaultdict(set))
        self.clubs = defaultdict(set)
        for row in self._rows(directory, "Teams"):
            self.clubs[int(row["yearID"])].add(row["teamID"])
        for row in self._rows(directory, "Appearances"):
            key = (row["playerID"], int(row["yearID"]))
            self.appearances[key].add(row["teamID"])
            for column, position in POSITIONS.items():
                self.positions[key][position] += int(row[column] or 0)
        for table in ("Batting", "Pitching", "Fielding"):
            for row in self._rows(directory, table):
                key = (row["playerID"], int(row["yearID"]))
                self.stints[key][int(row["stint"])].add(row["teamID"])
        # Active players have blank finalGame in the 2025 release. Derive
        # career bounds from actual season records, including ordered-only rows.
        years_by_player = defaultdict(set)
        for lahman_id, year in self.appearances.keys() | self.stints.keys():
            years_by_player[lahman_id].add(year)
        for row in self._rows(directory, "People"):
            years = years_by_player.get(row["playerID"], set())
            start_year = (
                int(row["debut"][:4]) if row["debut"] else min(years, default=0)
            )
            end_year = max(
                max(years, default=0),
                int(row["finalGame"][:4]) if row["finalGame"] else 0,
            )
            person = SourcePlayer(
                row["playerID"],
                row["bbrefID"],
                row["nameFirst"],
                row["nameLast"],
                row["nameGiven"],
                start_year,
                end_year,
            )
            self.people[person.source_id] = person
            if person.bbref_id:
                self.by_bbref[person.bbref_id].append(person)
        if any(
            complete_through not in years
            for years in (
                self.clubs,
                {year for _, year in self.appearances},
                {year for _, year in self.stints},
            )
        ):
            raise ValueError("Snapshot does not contain the declared complete season")

    @staticmethod
    def _rows(directory, table):
        with (Path(directory) / f"{table}.csv").open(encoding="utf-8-sig") as file:
            yield from csv.DictReader(file)

    def final_club(self, person, year):
        """Return a club only when the ordered and unordered team evidence agree."""
        if year > self.complete_through:
            return None
        key = (person.source_id, year)
        stints = self.stints.get(key, {})
        if not stints or set(stints) != set(range(1, max(stints) + 1)):
            return None
        if any(len(teams) != 1 for teams in stints.values()):
            return None
        clubs = set.union(*stints.values())
        if clubs != self.appearances.get(key) or not clubs <= self.clubs[year]:
            return None
        return next(iter(stints[max(stints)]))

    def position(self, person):
        """Most games by individual position in the latest MLB season; ties need review."""
        games = self.positions.get((person.source_id, person.end_year), Counter())
        ranked = games.most_common(2)
        if not ranked or not ranked[0][1]:
            return None
        if len(ranked) == 2 and ranked[0][1] == ranked[1][1]:
            return None
        return ranked[0][0]

    def verified_person(self, lahman_id):
        person = self.people.get(lahman_id)
        if person and person.bbref_id and self.by_bbref[person.bbref_id] == [person]:
            return person
        raise ValueError("Missing or conflicting source identity")

    def apba_club(self, label, year):
        club = apba_club_code(label, year)
        return club if club in self.clubs.get(year, set()) else None


@dataclass(frozen=True)
class ReviewedAlias:
    name: str
    source_id: str
    source: str
    year: int | None = None
    club: str | None = None


class IdentityResolver:
    """Index source and NABL names together; aliases must be reviewed by the caller."""

    def __init__(self, snapshot, players, aliases=()):
        self.snapshot = snapshot
        self.names = defaultdict(set)
        self.players_by_bbref = {}
        self.players = {}
        for player in players:
            self.players[player.pk] = player
            if player.bbrefid:
                self.players_by_bbref[player.bbrefid] = player.pk
            for name in (player.displayname, f"{player.firstname} {player.lastname}"):
                self._index(name, ("nabl", player.pk))
        for person in snapshot.people.values():
            names = (
                snapshot.names_for(person)
                if hasattr(snapshot, "names_for")
                else (
                    f"{person.first_name} {person.last_name}",
                    f"{person.given_name} {person.last_name}",
                )
            )
            for name in names:
                self._index(name, ("source", person.source_id))
        self.aliases = tuple(aliases)
        for alias in self.aliases:
            snapshot.verified_person(alias.source_id)

    def _index(self, name, identity):
        for key in name_keys(name):
            self.names[key].add(identity)

    def candidates(self, name, year=None, *, source=None, club=None):
        """Enumerate identities, retaining ambiguous and source-less NABL matches."""
        matches = set()
        for key in name_keys(name):
            matches.update(self.names.get(key, ()))
        for alias in self.aliases:
            if all(
                (
                    alias.source == source,
                    alias.year is None or alias.year == year,
                    alias.club is None or alias.club == club,
                    name_keys(alias.name) & name_keys(name),
                )
            ):
                matches.add(("source", alias.source_id))
        identities = set()
        for source, identifier in matches:
            if source == "source":
                identities.add((identifier, None))
            else:
                player = self.players[identifier]
                people = self.snapshot.by_bbref.get(player.bbrefid, ())
                if people:
                    identities.update((person.source_id, None) for person in people)
                else:
                    identities.add((None, identifier))
        candidates = []
        for source_id, player_id in sorted(identities, key=str):
            person = self.snapshot.people.get(source_id)
            if person:
                player_id = self.players_by_bbref.get(person.bbref_id)
            candidates.append(
                Candidate(
                    person,
                    player_id,
                    self.snapshot.final_club(person, year) if person and year else None,
                )
            )
        return tuple(candidates)

    def candidates_by_bbref(self, bbref_id, year=None):
        """Return all source candidates for an explicit, provider-specific ID."""
        if not bbref_id:
            return ()
        player_id = self.players_by_bbref.get(bbref_id)
        people = self.snapshot.by_bbref.get(bbref_id, ())
        if not people and player_id:
            return (Candidate(None, player_id, None),)
        return tuple(
            Candidate(
                person,
                player_id,
                self.snapshot.final_club(person, year) if year else None,
            )
            for person in people
        )

    def suggest_names(self, name, limit=5):
        """Return similar indexed names for manual review of a possible typo."""
        if not name.strip():
            return ()
        key = unidecode(unicodedata.normalize("NFC", name).casefold())
        return tuple(get_close_matches(key, self.names, n=limit))

    def resolve_apba(self, name, team, year):
        club = self.snapshot.apba_club(team, year)
        candidates = self.candidates(name, year, source="apba", club=club)
        if not all(
            (
                self.snapshot.complete_population,
                year <= self.snapshot.complete_through,
                club,
            )
        ):
            return Resolution("review", candidates)
        possible = []
        uncertain = False
        for candidate in candidates:
            person = candidate.source
            if person and person.start_year and person.end_year:
                if not person.start_year <= year <= person.end_year:
                    continue
            if person and not person.end_year:
                uncertain = True
                continue
            if not person or not candidate.final_club:
                uncertain = True
            elif candidate.final_club == club:
                possible.append(candidate)
        if len(possible) == 1 and not uncertain:
            selected = possible[0]
            try:
                self.snapshot.verified_person(selected.source.source_id)
            except ValueError:
                return Resolution("review", candidates)
            return Resolution(
                "existing" if selected.player_id else "new", candidates, selected
            )
        return Resolution("review", candidates)


@dataclass(frozen=True)
class ReviewedBBRefEvidence:
    """Manually verified Baseball Reference seasons and individual position."""

    person: SourcePlayer
    season_clubs: dict[int, tuple[str, ...]]
    position: str
    url: str


class ReviewedBBRefSnapshot:
    """Selected, reviewed fallback records; never claims population coverage."""

    provider = "bbref"
    complete_population = False

    def __init__(self, records, as_of_year):
        self.complete_through = as_of_year
        self.people = {}
        self.by_bbref = {}
        self.records = {}
        valid_clubs = set(APBA_CLUBS.values()) | {"ATH"}
        for evidence in records:
            person = evidence.person
            identity = person.bbref_id
            if not re.fullmatch(r"[a-z0-9]{1,16}", identity):
                raise ValueError("Invalid Baseball Reference ID")
            expected_url = f"https://www.baseball-reference.com/players/{identity[0]}/{identity}.shtml"
            valid_seasons = all(
                all(
                    (
                        person.start_year <= year <= person.end_year,
                        clubs,
                        set(clubs) <= valid_clubs,
                    )
                )
                for year, clubs in evidence.season_clubs.items()
            )
            if not all(
                (
                    identity == person.source_id,
                    identity not in self.records,
                    evidence.url == expected_url,
                    0 < person.start_year <= person.end_year <= as_of_year,
                    evidence.position in POSITIONS.values(),
                    person.end_year in evidence.season_clubs,
                    valid_seasons,
                )
            ):
                raise ValueError("Invalid reviewed Baseball Reference evidence")
            self.records[identity] = evidence
            self.people[identity] = person
            self.by_bbref[identity] = [person]

    def verified_person(self, source_id):
        if source_id not in self.people:
            raise ValueError("No reviewed Baseball Reference identity")
        return self.people[source_id]

    def final_club(self, person, year):
        clubs = self.records[person.source_id].season_clubs.get(year, ())
        return clubs[-1] if clubs else None

    def position(self, person):
        return self.records[person.source_id].position

    def apba_club(self, label, year):
        return apba_club_code(label, year) if year <= self.complete_through else None


def load_current_lahman():
    """Load the pinned, checksum-verified 2025 source for Management previews."""
    import hashlib

    root = Path(__file__).resolve().parents[2]
    manifest = root / "files/lahman/2025.sha256"
    for line in manifest.read_text().splitlines():
        expected, relative_path = line.split(maxsplit=1)
        source_file = root / relative_path
        with source_file.open("rb") as file:
            actual = hashlib.file_digest(file, "sha256").hexdigest()
        if expected != actual:
            raise ValueError(f"Lahman snapshot checksum mismatch: {source_file.name}")
    return LahmanSnapshot(root / "files/lahman/2025", 2025)
