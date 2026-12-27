from django.db import models
from django.contrib import admin
from player.models import Players


class Rotowire(models.Model):
    id = models.AutoField(primary_key=True)
    # Historical news includes IDs whose player records no longer exist.
    player = models.ForeignKey(
        Players, models.DO_NOTHING, db_column="player", db_constraint=False
    )
    mlbteam = models.CharField(max_length=32)
    reportdate = models.DateTimeField(blank=True, null=True)
    news = models.CharField(max_length=2048)
    comment = models.CharField(max_length=2048)

    class Meta:
        db_table = "rotowire"
        verbose_name = "Rotowire Record"
        verbose_name_plural = "Rotowire Records"


class RotowireAdmin(admin.ModelAdmin):
    fields = ["player", "mlbteam", "reportdate", "news", "comment"]
    list_display = (
        "player_reference",
        "mlbteam",
        "reportdate",
    )

    @admin.display(description="Player", ordering="player_id")
    def player_reference(self, obj):
        try:
            return obj.player
        except Players.DoesNotExist:
            return f"Missing player ({obj.player_id})"

    search_fields = [
        "player__displayname",
        "reportdate",
    ]


class Rotowiremissing(models.Model):
    id = models.AutoField(primary_key=True)
    playername = models.CharField(max_length=128)
    mlbteam = models.CharField(max_length=32)
    reportdate = models.DateTimeField(blank=True, null=True)
    news = models.CharField(max_length=2048)
    comment = models.CharField(max_length=2048)
    active_mlb = models.IntegerField(db_default=0)

    class Meta:
        db_table = "rotowiremissing"
        verbose_name = "Rotowire Missing Record"
        verbose_name_plural = "Rotowire Missing Records"


class RotowiremissingAdmin(admin.ModelAdmin):
    fields = ["playername", "mlbteam", "reportdate", "news", "comment"]
    list_display = (
        "playername",
        "mlbteam",
        "reportdate",
    )
    search_fields = [
        "playername",
        "reportdate",
    ]
