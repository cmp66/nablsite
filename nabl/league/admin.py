from django.contrib import admin
from .models import Members, Teams, Leagues, Divisions
from .models import MembersAdmin, TeamsAdmin, LeaguesAdmin, DivisionsAdmin
from .models import Schedules, SchedulesAdmin
from .models import MemberAccount, Season

admin.site.register(Members, MembersAdmin)
admin.site.register(Teams, TeamsAdmin)
admin.site.register(Leagues, LeaguesAdmin)
admin.site.register(Divisions, DivisionsAdmin)
admin.site.register(Schedules, SchedulesAdmin)


@admin.register(MemberAccount)
class MemberAccountAdmin(admin.ModelAdmin):
    list_display = ("member", "user")
    search_fields = ("member__firstname", "member__lastname", "user__username")
    autocomplete_fields = ("member", "user")


@admin.register(Season)
class SeasonAdmin(admin.ModelAdmin):
    list_display = (
        "year",
        "card_year",
        "phase",
        "transactions_opened_at",
        "play_started_at",
    )
    list_filter = ("phase",)
    readonly_fields = (
        "year",
        "card_year",
        "phase",
        "transactions_opened_at",
        "play_started_at",
    )

    # Lifecycle changes will be performed by the guided management workflow.
    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
