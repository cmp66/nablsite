"""Validate saved APBA review choices and apply them as an audited transaction."""

from django.db import transaction
from django.utils import timezone

from player.identity_services import create_carded_player
from player.models import CardedPlayers, CardImportReview, Players

REVIEW_PERMISSIONS = (
    "player.apply_card_import",
    "player.add_players",
    "player.add_cardedplayers",
)


class CardReviewChoiceError(ValueError):
    """A decision failed validation for a specific observation."""

    def __init__(self, row, message):
        self.line = str(row["line"])
        super().__init__(f"Row {self.line} ({row['name']}, {row['team']}): {message}")


def source_version(snapshot):
    return getattr(snapshot, "version", f"Lahman {snapshot.complete_through}")


def suggested_card_candidate(row):
    """Return the supported proposal offered to the reviewer, if one exists."""
    eligible = [
        candidate
        for candidate in row["candidates"]
        if candidate["source"] and candidate["club"]
    ]
    alias_bbref = (row["pending_alias"] or {}).get("bbref")
    for candidate in eligible:
        if candidate["selected"] or candidate["source"].bbref_id == alias_bbref:
            return candidate
    if len(eligible) == 1:
        return eligible[0]
    return None


def suggested_card_explanation(row, candidate):
    """Describe source evidence for an offered choice without claiming a human finding."""
    if candidate is None:
        return ""
    person = candidate["source"]
    player = candidate["player"]
    identity = f"existing NABL #{player.pk}" if player else "new NABL identity"
    explanation = (
        f"Source-backed proposal: {person.first_name} {person.last_name} "
        f"(BBRef {person.bbref_id}, {identity}); verified final MLB club "
        f"{candidate['club']}. APBA printed {row['name']}, {row['team']}. "
        f"{row['reason']}"
    )
    if row["pending_alias"]:
        explanation += f" Name reference: {row['pending_alias']['evidence']}"
    return explanation


def leading_position_games(snapshot, person):
    """Return the leading positions and their game counts for manual tie review."""
    link = getattr(snapshot, "links", {}).get(person.source_id)
    games = getattr(snapshot, "positions", {}).get(
        link.retro_id if link else (person.source_id, person.end_year), {}
    )
    if not games:
        return []
    return sorted(
        (position, count)
        for position, count in games.items()
        if count == max(games.values()) and count > 0
    )


def validate_choice(snapshot, year, row, choice):
    """Resolve an explicit BBRef selection against pinned season and current cards."""
    if row["status"] in {"duplicate", "card_conflict", "existing_card"}:
        raise ValueError(
            "This observation cannot add a card until its conflict is resolved."
        )
    bbref = choice.get("bbref", "").strip()
    notes = choice.get("notes", "").strip()
    display = choice.get("display_name", "").strip() or row["name"]
    if len(notes) > 4000 or len(display) > 255 or len(bbref) > 16:
        raise ValueError("Review information exceeds the supported length.")
    matches = snapshot.by_bbref.get(bbref, ())
    if len(matches) != 1 or year > snapshot.complete_through:
        raise ValueError(
            "Enter a unique Baseball-Reference ID in the verified card-year source."
        )
    person = snapshot.verified_person(matches[0].source_id)
    existing = Players.objects.filter(bbrefid=bbref).first()
    player_id = existing.pk if existing else None
    if choice.get("nabl_id") and str(player_id) != str(choice["nabl_id"]).strip():
        raise ValueError(
            "The NABL player ID does not match the Baseball-Reference identity."
        )
    club = snapshot.apba_club(row["team"], year)
    final_club = snapshot.final_club(person, year)
    if not club or not final_club:
        raise ValueError("Verified card-year club evidence is required.")
    proposed = any(
        candidate["selected"] and candidate["source"] == person
        for candidate in row["candidates"]
    )
    manual = row["status"] == "review" or not proposed or club != final_club
    if manual and not notes:
        suggested = suggested_card_candidate(row)
        if suggested and suggested["source"] == person:
            notes = suggested_card_explanation(row, suggested)
        else:
            raise ValueError(
                "Explain the manual identity or team decision in the review notes."
            )
    position = snapshot.position(person)
    reviewed_position = choice.get("position", "").strip().upper()
    if not existing:
        if not all(
            (
                person.first_name,
                person.last_name,
                snapshot.final_club(person, person.end_year),
            )
        ):
            raise ValueError("The new player's career or name evidence is incomplete.")
        if not position:
            leading_positions = {
                position for position, _ in leading_position_games(snapshot, person)
            }
            if not notes or reviewed_position not in leading_positions:
                raise ValueError("Choose a tied leading position listed in the review.")
            position = reviewed_position
        elif reviewed_position and reviewed_position != position:
            raise ValueError(
                "The selected position disagrees with verified season evidence."
            )
    existing_card = (
        CardedPlayers.objects.filter(season=year, playerid_id=player_id).exists()
        if player_id is not None
        else False
    )
    if existing_card:
        raise ValueError("The selected player already has a card for this year.")
    if CardedPlayers.objects.filter(
        season=year, playerid__isnull=True, playername=row["name"], mlbteam=row["team"]
    ).exists():
        raise ValueError("An unlinked card already contains this observation.")
    link = getattr(snapshot, "links", {}).get(person.source_id)
    return {
        "bbref": bbref,
        "source_id": person.source_id,
        "nabl_id": player_id,
        "display_name": display,
        "notes": notes,
        "position": position,
        "reviewed_position": reviewed_position,
        "final_club": final_club,
        "team_difference": club != final_club,
        "start_year": person.start_year,
        "end_year": person.end_year,
        "provider_ids": (
            {
                "retro": link.retro_id,
                "mlbam": link.mlbam_id,
                "fangraphs": link.fangraphs_id,
            }
            if link
            else {}
        ),
    }


def check_unique_decisions(decisions):
    identities = [
        decision["choice"]["bbref"]
        for decision in decisions.values()
        if not decision.get("held")
    ]
    if len(identities) != len(set(identities)):
        raise ValueError("Multiple reviewed observations select the same player.")


@transaction.atomic
def save_decisions(review_id, snapshot, choices, reviewer, build_rows):
    review = CardImportReview.objects.select_for_update().get(pk=review_id)
    if review.source_version != source_version(snapshot):
        raise ValueError("The identity source changed. Upload the card list again.")
    rows = {str(row["line"]): row for row in build_rows(snapshot, review)}
    for line, choice in choices.items():
        if line not in rows or not isinstance(choice, dict):
            raise ValueError("Invalid review selection.")
        if not all(isinstance(value, str) for value in choice.values()):
            raise ValueError("Invalid review selection.")
        if review.decisions.get(line, {}).get("applied"):
            raise ValueError("An applied decision cannot be changed.")
        if choice.get("remove") == "yes":
            review.decisions.pop(line, None)
            continue
        held = choice.get("hold") == "yes"
        if held:
            notes = choice.get("notes", "").strip()
            bbref = choice.get("bbref", "").strip()
            if not notes or len(notes) > 4000 or len(bbref) > 16:
                raise ValueError("Enter a reason for holding the observation.")
            selection = {"bbref": bbref, "notes": notes}
        else:
            try:
                selection = validate_choice(snapshot, review.year, rows[line], choice)
            except ValueError as error:
                raise CardReviewChoiceError(rows[line], str(error)) from error
        review.decisions[line] = {
            "choice": selection,
            "held": held,
            "reviewed_by": reviewer,
            "reviewed_at": timezone.now().isoformat(),
        }
    check_unique_decisions(review.decisions)
    review.save(update_fields=["decisions"])
    return review


@transaction.atomic
def apply_review(review_id, snapshot, reviewer, build_rows):
    review = CardImportReview.objects.select_for_update().get(pk=review_id)
    if review.source_version != source_version(snapshot):
        raise ValueError("The identity source changed. Upload the card list again.")
    check_unique_decisions(review.decisions)
    rows = {str(row["line"]): row for row in build_rows(snapshot, review)}
    pending = [
        (line, decision)
        for line, decision in review.decisions.items()
        if not any((decision.get("applied"), decision.get("held")))
    ]
    for line, decision in pending:
        choice = decision["choice"]
        current = validate_choice(
            snapshot, review.year, rows[line], choice_with_strings(choice)
        )
        if current != choice:
            raise ValueError(f"Row {line} changed since review. Review it again.")
    for line, decision in sorted(pending, key=lambda item: item[1]["choice"]["bbref"]):
        choice = decision["choice"]
        row = rows[line]
        player = create_carded_player(
            snapshot,
            choice["source_id"],
            choice["display_name"],
            row["name"],
            row["team"],
            review.year,
            decision["reviewed_by"],
            reviewed_position=(
                choice["position"] if choice["reviewed_position"] else None
            ),
            reviewed_team_difference=choice["team_difference"],
            review_evidence=choice,
        )
        decision["applied"] = {
            "player_id": player.pk,
            "card_id": CardedPlayers.objects.get(
                playerid=player, season=review.year
            ).pk,
            "applied_by": reviewer,
            "applied_at": timezone.now().isoformat(),
        }
    review.save(update_fields=["decisions"])
    return len(pending)


def choice_with_strings(choice):
    return {
        "bbref": choice["bbref"],
        "nabl_id": str(choice["nabl_id"] or ""),
        "display_name": choice["display_name"],
        "notes": choice["notes"],
        "position": choice["reviewed_position"],
    }
