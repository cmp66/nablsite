from django.test import TestCase

from .models import Leagues


class LeagueDatabaseTests(TestCase):
    def test_create_league(self):
        league = Leagues.objects.create(name="Test League")
        self.assertEqual(Leagues.objects.get(pk=league.pk).name, "Test League")
