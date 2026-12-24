"""Behance. Opt-in; keeps links unless a project states a Creative Commons licence."""

from __future__ import annotations

import re
from urllib.parse import quote

from .base import Query, register
from .website import BrowserSiteAdapter


@register
class Behance(BrowserSiteAdapter):
    name = "behance"
    label = "Behance"
    homepage = "https://www.behance.net"
    policy = ("Behance's terms restrict automated access, so this source is off until you turn it on. Projects are saved as "
              "links with artist credit; files are only downloaded when the project carries a Creative Commons licence.")
    project_link = re.compile(r"behance\.net/gallery/\d+/", re.I)
    image_host = re.compile(r"mir-[\w-]+\.behance\.net/project_modules/", re.I)
    wait_for = 'a[href*="/gallery/"]'

    def listing_url(self, query: Query) -> str:
        return f"https://www.behance.net/search/projects/{quote(query.text)}"
