"""Compatibility re-exports for prop model URLs and placeholder paths.

The definitions live in :mod:`server.content.prop_definitions`; this module is
kept so out-of-tree worlds and mods can keep importing the older path.
"""

from __future__ import annotations

from server.content.prop_definitions import (
    PROP_MODEL_PLACEHOLDER_PATH,
    PROP_MODEL_PLACEHOLDER_URL,
    prop_model_url,
)


__all__ = [
    "PROP_MODEL_PLACEHOLDER_PATH",
    "PROP_MODEL_PLACEHOLDER_URL",
    "prop_model_url",
]
