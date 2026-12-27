"""Development routes for browser review of Management prototypes."""

from django.urls import path

from nabl.urls import urlpatterns as base_urlpatterns
from player import management_preview

urlpatterns = base_urlpatterns + [
    path("management/", management_preview.dashboard, name="management-preview"),
    path("management/cards/", management_preview.cards, name="card-preview"),
    path("management/metadata/", management_preview.metadata, name="metadata-preview"),
]
