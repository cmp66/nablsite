"""Development-only Management workflow previews using verified player data."""

import csv
import json
from collections import Counter
from io import StringIO
from hashlib import sha256

from django import forms
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.db import IntegrityError, transaction
from django.urls import reverse

from league.models import Season
from league.site import site_context
from player.apba_pdf import extract_card_list
from player.identity import IdentityResolver, load_current_lahman
from player.identity_services import preview_metadata
from player.models import CardedPlayers, CardImportReview, Players
from player.card_review import (
    REVIEW_PERMISSIONS,
    apply_review,
    leading_position_games,
    save_decisions,
    suggested_card_candidate,
    suggested_card_explanation,
    source_version,
)
from player.retrosheet import load_card_snapshot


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
    players_by_fangraphs = {}
    for player in players:
        if player.fangraphsid and player.fangraphsid != "-1":
            players_by_fangraphs.setdefault(player.fangraphsid, []).append(player)
    rows = []
    for line, team, name in observations:
        resolution = resolver.resolve_apba(name, team, year)
        selected = resolution.selected
        pending_alias = getattr(snapshot, "pending_aliases", {}).get(
            (name, snapshot.apba_club(team, year), year)
        )
        candidate_options = resolution.candidates
        if pending_alias:
            suggested = resolver.candidates_by_bbref(pending_alias["bbref"], year)
            candidate_options = tuple(dict.fromkeys((*candidate_options, *suggested)))
            selected = None
        status = "review" if pending_alias else resolution.status
        reason = "Check the player name and MLB team."
        if selected:
            person = selected.source
            link = getattr(snapshot, "links", {}).get(person.source_id)
            fangraphs_conflict = link and players_by_fangraphs.get(link.fangraphs_id)
            name_conflict = any(
                candidate.player_id for candidate in resolution.candidates
            )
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
            elif all(
                (
                    status == "new",
                    snapshot.provider == "chadwick-retrosheet",
                    name_conflict or fangraphs_conflict,
                )
            ):
                status = "review"
                reason = "A player with the same name or FanGraphs ID already exists in NABL."
            elif status == "new" and not all(
                (
                    snapshot.position(person),
                    snapshot.final_club(person, person.end_year),
                    person.first_name,
                    person.last_name,
                )
            ):
                status = "review"
                reason = "Confirm the player’s MLB career years or position."
            else:
                reason = "Unique verified final-club match."
        elif pending_alias:
            reason = "The APBA name differs from the listed MLB name. Confirm the player match."
        elif year > snapshot.complete_through:
            reason = "Source does not cover this card year."
        elif not snapshot.apba_club(team, year):
            reason = "Unknown MLB club for this card year."
        elif any(
            candidate.player_id and not candidate.source
            for candidate in resolution.candidates
        ):
            reason = "An existing NABL player could not be matched to a Baseball-Reference record."
        candidates = []
        for candidate in candidate_options:
            candidates.append(
                {
                    "source": candidate.source,
                    "provider_link": (
                        getattr(snapshot, "links", {}).get(candidate.source.source_id)
                        if candidate.source
                        else None
                    ),
                    "bbref_url": (
                        f"https://www.baseball-reference.com/players/{candidate.source.bbref_id[0]}/{candidate.source.bbref_id}.shtml"
                        if candidate.source and candidate.source.bbref_id
                        else None
                    ),
                    "player": players_by_id.get(candidate.player_id),
                    "club": candidate.final_club,
                    "position": (
                        snapshot.position(candidate.source)
                        if candidate.source
                        else None
                    ),
                    "leading_positions": (
                        leading_position_games(snapshot, candidate.source)
                        if candidate.source
                        else []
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
                "pending_alias": pending_alias,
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


def review_rows(snapshot, review):
    return card_preview_rows(
        snapshot,
        list(Players.objects.all()),
        CardedPlayers.objects.filter(season=review.year),
        review.observations,
        review.year,
    )


def read_card_choices(request, review):
    choices = json.loads(request.POST.get("choices", "{}"))
    if not isinstance(choices, dict) or len(choices) > len(review.observations):
        raise ValueError("Invalid review selection.")
    return choices


def submit_card_review(request, snapshot, review):
    """Save selected choices and optionally apply all pending decisions atomically."""
    action = request.POST.get("action")
    if action not in {"save", "apply"}:
        raise ValueError("Choose a review action.")
    choices = read_card_choices(request, review)
    if action == "save" and not choices:
        raise ValueError("Select at least one decision to save.")
    with transaction.atomic():
        if choices:
            review = save_decisions(
                review.pk, snapshot, choices, request.user.get_username(), review_rows
            )
        if action == "apply":
            applied = apply_review(
                review.pk, snapshot, request.user.get_username(), review_rows
            )
    if action == "apply":
        messages.success(request, f"Applied {applied} card decisions successfully.")
    else:
        messages.success(request, f"Saved review updates for {len(choices)} rows.")
    return redirect(f"{reverse('card-preview')}?review={review.pk}#import-summary")


def restore_submitted_choices(request, review, rows, error_line, error_message):
    """Retain the entire unsaved batch after a failed validation."""
    try:
        choices = read_card_choices(request, review)
    except ValueError:
        return
    for row in rows:
        line = str(row["line"])
        choice = choices.get(line)
        if isinstance(choice, dict) and all(
            isinstance(value, str) for value in choice.values()
        ):
            row["submitted"] = True
            row["manual_choice"] = choice
        if line == error_line:
            row["row_error"] = error_message


def card_review_summary(review, rows):
    """Display persisted review outcomes ahead of current identity proposals."""
    status_labels = {
        "existing": "Add card",
        "new": "Create player and card",
        "review": "Needs review",
        "existing_card": "Existing card",
        "card_conflict": "Card conflict",
        "duplicate": "Duplicate",
        "saved": "Ready to apply",
        "held": "Held",
        "applied": "Applied",
    }
    for row in rows:
        decision = review.decisions.get(str(row["line"])) or {}
        row["decision"] = decision
        suggested = suggested_card_candidate(row)
        row["suggested_explanation"] = (
            suggested_card_explanation(row, suggested)
            if row["status"] == "review"
            else ""
        )
        row["suggested_bbref"] = suggested["source"].bbref_id if suggested else ""
        row["manual_choice"] = dict(decision.get("choice", {}))
        row["manual_choice"]["position"] = row["manual_choice"].get(
            "reviewed_position", ""
        )
        if decision.get("applied"):
            row["status"] = "applied"
            row["reason"] = (
                f"Card #{decision['applied']['card_id']} created for NABL #{decision['applied']['player_id']}."
            )
        elif decision.get("held"):
            row["status"] = "held"
            row["reason"] = decision["choice"]["notes"]
        elif decision:
            row["status"] = "saved"
            row["reason"] = f"Decision saved · BBRef {decision['choice']['bbref']}."
        row["status_label"] = status_labels[row["status"]]
        row["proposed_bbref"] = (
            decision.get("choice", {}).get("bbref") or row["suggested_bbref"]
        )
        row["proposal"] = next(
            (
                candidate
                for candidate in row["candidates"]
                if candidate["source"]
                if candidate["source"].bbref_id == row["proposed_bbref"]
            ),
            None,
        )
        if not decision and row["status"] == "review" and suggested:
            if suggested["player"]:
                row["manual_choice"]["nabl_id"] = suggested["player"].pk
    counts = Counter(row["status"] for row in rows)
    applied_new_count = sum(
        decision.get("applied") is not None and decision["choice"]["nabl_id"] is None
        for decision in review.decisions.values()
    )
    return dict(
        status_options=[
            (status, status_labels[status], count) for status, count in counts.items()
        ],
        pending_count=counts["saved"],
        held_count=counts["held"],
        applied_count=counts["applied"],
        existing_card_count=counts["existing_card"],
        applied_new_count=applied_new_count,
        applied_existing_count=counts["applied"] - applied_new_count,
        remaining_count=len(rows) - counts["applied"] - counts["existing_card"],
    )


@staff_member_required
@permission_required(
    ("player.view_players", "player.view_cardedplayers"), raise_exception=True
)
def cards(request):
    can_review = request.user.has_perms(REVIEW_PERMISSIONS)
    form = CardPreviewForm(
        (
            request.POST
            if request.method == "POST" and not request.POST.get("action")
            else None
        ),
        request.FILES if request.method == "POST" else None,
    )
    context = {"form": form, "can_review": can_review}
    review = None
    review_id = request.GET.get("review")
    if review_id:
        if not can_review:
            raise PermissionDenied
        review = get_object_or_404(CardImportReview, pk=review_id)
        year = review.year
    elif form.is_valid():
        year = form.cleaned_data["card_year"]
    else:
        if can_review:
            context["reviews"] = CardImportReview.objects.all()[:20]
        return render(request, "management_preview/cards.html", context)
    try:
        snapshot = load_card_snapshot(year)
        if review is None:
            review = CardImportReview(
                year=year,
                source_details=form.source_details,
                source_checksum=form.source_details["checksum"],
                source_version=source_version(snapshot),
                observations=form.cleaned_data["card_list"],
                uploaded_by=request.user.get_username(),
            )
            if can_review:
                review, _ = CardImportReview.objects.get_or_create(
                    year=year,
                    source_checksum=review.source_checksum,
                    source_version=review.source_version,
                    defaults={
                        "source_details": review.source_details,
                        "observations": review.observations,
                        "uploaded_by": review.uploaded_by,
                    },
                )
        if request.method == "POST" and review_id:
            return submit_card_review(request, snapshot, review)
        rows = review_rows(snapshot, review)
    except (OSError, ValueError, IntegrityError) as error:
        context["review_error"] = str(error)
        context["error_line"] = getattr(error, "line", None)
        if review and review.pk:
            review.refresh_from_db()
            context["review"] = review
            try:
                rows = review_rows(snapshot, review)
            except OSError, ValueError, UnboundLocalError:
                return render(request, "management_preview/cards.html", context)
        else:
            return render(request, "management_preview/cards.html", context)
    context.update(
        rows=rows,
        year=year,
        nabl_year=year + 1,
        source_details=review.source_details,
        source_year=snapshot.complete_through,
        source_provider=snapshot.provider,
        source_version=source_version(snapshot),
        review=review if review.pk else None,
    )
    context.update(card_review_summary(review, rows))
    if context.get("review_error") and request.method == "POST":
        restore_submitted_choices(
            request, review, rows, context.get("error_line"), context["review_error"]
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
