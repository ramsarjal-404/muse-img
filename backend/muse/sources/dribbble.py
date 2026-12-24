"""Dribbble. Opt-in; keeps links only."""

from __future__ import annotations

import re
from urllib.parse import quote

from .base import Query, register
from .website import BrowserSiteAdapter


@register
class Dribbble(BrowserSiteAdapter):
    name = "dribbble"
    label = "Dribbble"
    homepage = "https://dribbble.com"
    policy = ("Dribbble's terms restrict automated access and shots are all rights reserved, so this source is off until "
              "you turn it on, and shots are saved as links with artist credit.")
    project_link = re.compile(r"dribbble\.com/shots/\d+", re.I)
    image_host = re.compile(r"cdn\.dribbble\.com/(?!.*avatars)", re.I)
    wait_for = 'a[href*="/shots/"]'

    def listing_url(self, query: Query) -> str:
        return f"https://dribbble.com/search/{quote(query.text.replace(' ', '-'))}"
