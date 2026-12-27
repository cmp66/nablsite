from django import template

from league.site import site_context

register = template.Library()
register.simple_tag(site_context, name="league_site")
