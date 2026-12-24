"""Image sources. Importing this package registers the built-in adapters."""

from . import behance, dribbble, museums, openverse, stock, website, wikimedia  # noqa: F401
from .base import Candidate, Query, Reference, ResultPage, SourceAdapter, SourceContext, register, registry
from .website import WebsiteAdapter


def build_sources(ctx: SourceContext) -> dict[str, SourceAdapter]:
    """Every adapter, including one per website the user configured."""
    out: dict[str, SourceAdapter] = {name: cls(ctx) for name, cls in registry().items()}
    for site in ctx.store.get().custom_sites:
        out[f"site:{site.id}"] = WebsiteAdapter(ctx, site)
    return out


__all__ = ["Candidate", "Query", "Reference", "ResultPage", "SourceAdapter", "SourceContext",
           "build_sources", "register", "registry"]
