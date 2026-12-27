"""Development-only Management workflow previews using verified player data."""

import csv
from collections import Counter
from io import StringIO
from hashlib import sha256

from django import forms
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import render

from league.models import Season
from league.site import site_context
from player.apba_pdf import extract_card_list
from player.identity import IdentityResolver, load_current_lahman
from player.identity_services import preview_metadata
from player.models import CardedPlayers, Players


class CardPreviewForm(forms.Form):
    card_list = forms.FileField(
        label="APBA card list (PDF)",
        help_text="Choose the annual APBA PDF. Historical CSV files are also supported.",
        widget=forms.ClearableFileInput(
            attrs={"accept": ".pdf,.csv,application/pdf,text/csv"}
        ),
    )
    card_year = forms.IntegerField(
        label="MLB card year (CSV uploads only)",
        min_value=1871,
        max_value=2100,
        required=False,
        help_text="Leave blank for a PDF. The card year is read from its title.",
    )

    def clean_card_list(self):
        upload = self.cleaned_data["card_list"]
        if upload.size > 2_000_000:
            raise forms.ValidationError("Choose a card list under 2 MB.")
        content = upload.read()
        self.source_details = {
            "filename": upload.name,
            "checksum": sha256(content).hexdigest(),
        }
        if content.startswith(b"%PDF-"):
            try:
                card_list = extract_card_list(content)
            except ValueError as error:
                raise forms.ValidationError(str(error)) from error
            self.source_details.update(year=card_list.year, revision=card_list.revision)
            return card_list.observations
        try:
            records = list(
                csv.reader(StringIO(content.decode("utf-8-sig")), strict=True)
            )
        except (UnicodeError, csv.Error) as error:
            raise forms.ValidationError("Invalid UTF-8 CSV.") from error
        rows = []
        for line, record in enumerate(records, 1):
            if not record or not any(record):
                continue
            valid_columns = len(record) >= 2 and not any(record[3:])
            valid_values = all(
                value.strip() and len(value) <= 64 for value in record[:2]
            )
            if not all((valid_columns, valid_values)):
                raise forms.ValidationError(
                    f"Record {line}: expected team and player name (1–64 characters each)."
                )
            rows.append((line, record[0], record[1]))
        if not rows or len(rows) > 2000:
            raise forms.ValidationError("Provide between 1 and 2,000 observations.")
        return rows

    def clean(self):
        cleaned = super().clean()
        if "card_list" not in cleaned:
            return cleaned
        printed_year = self.source_details.get("year")
        entered_year = cleaned.get("card_year")
        if printed_year is not None:
            if entered_year is not None and entered_year != printed_year:
                self.add_error(
                    "card_year", "Entered year does not match the PDF title."
                )
            elif not 1871 <= printed_year <= 2100:
                self.add_error(
                    "card_year", "PDF card year is outside the supported range."
                )
            else:
                cleaned["card_year"] = printed_year
        elif entered_year is None:
            self.add_error("card_year", "Enter the MLB card year for a CSV upload.")
        return cleaned


class MetadataPreviewForm(forms.Form):
    as_of_year = forms.IntegerField(min_value=1871, max_value=2100, initial=2025)
    player_ids = forms.CharField(
        required=False,
        help_text="Comma-separated NABL player IDs. Leave blank to preview all players.",
    )

    def clean_player_ids(self):
        raw = self.cleaned_data["player_ids"].strip()
        if not raw:
            return []
        try:
            ids = [int(value.strip()) for value in raw.split(",")]
        except ValueError as error:
            raise forms.ValidationError(
                "Enter comma-separated numeric player IDs."
            ) from error
        if any(not 0 < value <= 2147483647 for value in ids):
            raise forms.ValidationError("Player IDs must be positive integers.")
        return ids


def card_preview_rows(snapshot, players, cards, observations, year):
    """Classify observations without mutating identities or existing cards."""
    resolver = IdentityResolver(snapshot, players)
    players_by_id = {player.pk: player for player in players}
    cards_by_player = {card.playerid_id: card for card in cards if card.playerid_id}
    unlinked_cards = {
        (card.playername, card.mlbteam) for card in cards if not card.playerid_id
    }
    rows = []
    for line, team, name in observations:
        resolution = resolver.resolve_apba(name, team, year)
        selected = resolution.selected
        status = resolution.status
        reason = "Review candidate identity and team evidence."
        if selected:
            person = selected.source
            card = cards_by_player.get(selected.player_id)
            if card:
                same_club = (
                    snapshot.apba_club(card.mlbteam or "", year) == selected.final_club
                )
                status = (
                    "existing_card"
                    if card.playername == name and same_club
                    else "card_conflict"
                )
                reason = f"Stored card: {card.playername}, {card.mlbteam}"
            elif (name, team) in unlinked_cards:
                status = "card_conflict"
                reason = "An unlinked card already contains this observation."
            elif status == "new" and not all(
                (
                    snapshot.position(person),
                    snapshot.final_club(person, person.end_year),
                    person.first_name,
                    person.last_name,
                )
            ):
                status = "review"
                reason = "Career or current position evidence requires review."
            else:
                reason = "Unique verified final-club match."
        elif year > snapshot.complete_through:
            reason = "Source does not cover this card year."
        elif not snapshot.apba_club(team, year):
            reason = "Unknown MLB club for this card year."
        candidates = []
        for candidate in resolution.candidates:
            candidates.append(
                {
                    "source": candidate.source,
                    "player": players_by_id.get(candidate.player_id),
                    "club": candidate.final_club,
                    "position": (
                        snapshot.position(candidate.source)
                        if candidate.source
                        else None
                    ),
                    "selected": candidate == selected,
                }
            )
        rows.append(
            {
                "line": line,
                "team": team,
                "name": name,
                "status": status,
                "reason": reason,
                "candidates": candidates,
                "suggestions": resolver.suggest_names(name) if not candidates else (),
                "selected": selected,
            }
        )
    identity_counts = Counter(
        row["selected"].source.source_id for row in rows if row["selected"]
    )
    observation_counts = Counter((row["name"], row["team"]) for row in rows)
    for row in rows:
        selected = row.pop("selected")
        if observation_counts[(row["name"], row["team"])] > 1 or (
            selected and identity_counts[selected.source.source_id] > 1
        ):
            row["status"] = "duplicate"
            row["reason"] = (
                "Repeated observation or multiple rows selecting the same identity."
            )
    return rows


@staff_member_required
def dashboard(request):
    if not site_context(request)["preview_links"]:
        raise PermissionDenied
    return render(
        request,
        "management_preview/dashboard.html",
        {
            "seasons": Season.objects.all()[:3],
            "transaction_season": Season.current_transaction_season(),
            "play_season": Season.current_play_season(),
        },
    )


@staff_member_required
@permission_required(
    ("player.view_players", "player.view_cardedplayers"), raise_exception=True
)
def cards(request):
    form = CardPreviewForm(
        request.POST if request.method == "POST" else None,
        request.FILES if request.method == "POST" else None,
    )
    context = {"form": form}
    if form.is_valid():
        year = form.cleaned_data["card_year"]
        try:
            snapshot = load_current_lahman()
        except (OSError, ValueError) as error:
            form.add_error(None, f"Source snapshot unavailable: {error}")
        else:
            rows = card_preview_rows(
                snapshot,
                list(Players.objects.all()),
                CardedPlayers.objects.filter(season=year),
                form.cleaned_data["card_list"],
                year,
            )
            context.update(
                rows=rows,
                counts=Counter(row["status"] for row in rows).items(),
                year=year,
                nabl_year=year + 1,
                source_details=form.source_details,
                source_year=snapshot.complete_through,
            )
    return render(request, "management_preview/cards.html", context)


@staff_member_required
@permission_required("player.view_players", raise_exception=True)
def metadata(request):
    form = MetadataPreviewForm(request.POST if request.method == "POST" else None)
    context = {"form": form}
    if form.is_valid():
        ids = form.cleaned_data["player_ids"]
        players = list(
            Players.objects.filter(pk__in=ids) if ids else Players.objects.all()
        )
        missing = set(ids) - {player.pk for player in players}
        if missing:
            form.add_error(
                "player_ids",
                f"Unknown player IDs: {', '.join(map(str, sorted(missing)))}",
            )
        else:
            try:
                snapshot = load_current_lahman()
            except (OSError, ValueError) as error:
                form.add_error(None, f"Source snapshot unavailable: {error}")
            else:
                previews = preview_metadata(
                    snapshot, players, form.cleaned_data["as_of_year"]
                )
                context.update(
                    rows=list(zip(players, previews)),
                    counts=Counter(item.status for item in previews).items(),
                    source_year=snapshot.complete_through,
                )
    return render(request, "management_preview/metadata.html", context)
