"""Transactional operations for reviewed player identity and metadata proposals."""

from dataclasses import dataclass

from django.db import transaction

from player.models import CardedPlayers, PlayerCreationDecision, Players


@dataclass(frozen=True)
class MetadataPreview:
    player_id: int
    bbref_id: str
    source_year: int
    source_provider: str
    before: tuple
    proposed: tuple | None
    status: str


def preview_metadata(snapshot, players, as_of_year):
    """Prepare career/position proposals using only stable, unambiguous source IDs."""
    results = []
    for player in players:
        before = (player.startyear, player.endyear, player.position)
        people = snapshot.by_bbref.get(player.bbrefid, ())
        proposed = None
        if as_of_year != snapshot.complete_through:
            status = "stale_source"
        elif not people:
            status = "missing_source"
        elif len(people) != 1:
            status = "conflicting_source"
        else:
            person = people[0]
            position = snapshot.position(person)
            if person.end_year < player.endyear:
                status = "stale_source"
            elif not position or not snapshot.final_club(person, person.end_year):
                status = "conflicting_source"
            else:
                proposed = (person.start_year, person.end_year, position)
                status = "unchanged" if before == proposed else "changed"
        results.append(
            MetadataPreview(
                player.pk,
                player.bbrefid,
                as_of_year,
                snapshot.provider,
                before,
                proposed,
                status,
            )
        )
    return results


@transaction.atomic
def apply_metadata(snapshot, previews):
    """Apply selected changes together, rechecking the displayed source and DB values."""
    changed = 0
    for preview in sorted(previews, key=lambda item: item.player_id):
        if preview.status != "changed":
            raise ValueError("Select only reviewed changed records")
        player = Players.objects.select_for_update().get(pk=preview.player_id)
        current = preview_metadata(snapshot, [player], preview.source_year)[0]
        if current != preview:
            raise ValueError("Metadata or source changed after preview")
        player.startyear, player.endyear, player.position = preview.proposed
        player.save(update_fields=["startyear", "endyear", "position"])
        changed += 1
    return changed


@transaction.atomic
def create_verified_player(
    snapshot,
    source_id,
    display_name,
    observation,
    reviewer,
    *,
    attach=None,
    reviewed_position=None,
    reviewed_team_difference=False,
):
    """Create or reuse a verified identity and optionally attach a source record.

    Callers must authorize the reviewer and confirm the source selection. The
    attachment callback runs in the same transaction and must be idempotent.
    """
    person = snapshot.verified_person(source_id)
    if not reviewer.strip() or not display_name.strip():
        raise ValueError("Reviewer and approved display name are required")
    if observation.get("source") not in {"apba", "rotowire"} or not observation.get(
        "name"
    ):
        raise ValueError("A raw APBA or RotoWire observation is required")
    if observation["source"] == "apba":
        if attach is None:
            raise ValueError("APBA creation requires an atomic card attachment")
        year = observation["year"]
        club = snapshot.apba_club(observation["team"], year)
        final_club = snapshot.final_club(person, year)
        if not club or not final_club:
            raise ValueError("Card year and club must agree with verified source")
        if final_club != club and not reviewed_team_difference:
            raise ValueError("Card year and club must agree with verified source")
    if snapshot.provider == "lahman":
        conflicting = PlayerCreationDecision.objects.filter(
            lahman_id=source_id
        ).exclude(player__bbrefid=person.bbref_id)
        if conflicting.exists():
            raise ValueError(
                "The previously reviewed Lahman identity has a different BBRef ID"
            )
    existing = Players.objects.filter(bbrefid=person.bbref_id).first()
    if existing is None:
        position = reviewed_position or snapshot.position(person)
        if not position or not snapshot.final_club(person, person.end_year):
            raise ValueError("The source career or position requires review")
        if not person.first_name or not person.last_name:
            raise ValueError("Source names are incomplete")
        player, created = Players.objects.get_or_create(
            bbrefid=person.bbref_id,
            defaults={
                "firstname": person.first_name,
                "lastname": person.last_name,
                "displayname": display_name,
                "startyear": person.start_year,
                "endyear": person.end_year,
                "position": position,
                "bbreflink": (
                    f"https://www.baseball-reference.com/players/"
                    f"{person.bbref_id[0]}/{person.bbref_id}.shtml"
                ),
            },
        )
        if created:
            PlayerCreationDecision.objects.create(
                player=player,
                lahman_id=source_id if snapshot.provider == "lahman" else None,
                source_provider=snapshot.provider,
                source_year=snapshot.complete_through,
                source_reference=(
                    player.bbreflink
                    if snapshot.provider == "bbref"
                    else f"{snapshot.provider} {snapshot.complete_through}: {source_id}"
                ),
                observation=observation,
                reviewed_by=reviewer,
            )
    else:
        player = existing
    player = Players.objects.select_for_update().get(pk=player.pk)
    if attach is not None:
        attach(player)
    return player


def create_carded_player(
    snapshot,
    source_id,
    display_name,
    name,
    team,
    year,
    reviewer,
    *,
    reviewed_position=None,
    reviewed_team_difference=False,
    review_evidence=None,
):
    """Create or reuse a reviewed identity and its APBA card atomically."""

    def attach(player):
        card, created = CardedPlayers.objects.get_or_create(
            playerid=player,
            season=year,
            defaults={"playername": name, "mlbteam": team},
        )
        same_club = snapshot.apba_club(card.mlbteam or "", year) == snapshot.apba_club(
            team, year
        )
        if not created and (card.playername != name or not same_club):
            raise ValueError("Existing card differs from the reviewed observation")

    return create_verified_player(
        snapshot,
        source_id,
        display_name,
        {
            "source": "apba",
            "name": name,
            "team": team,
            "year": year,
            "review_evidence": review_evidence,
        },
        reviewer,
        attach=attach,
        reviewed_position=reviewed_position,
        reviewed_team_difference=reviewed_team_difference,
    )
