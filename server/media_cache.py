"""Cache-control policy for media and binary asset responses."""

from __future__ import annotations

from pathlib import Path


MEDIA_CACHE_CONTROL = "public, max-age=2592000"
PEEP_STICKER_CACHE_CONTROL = "public, max-age=600"

_MEDIA_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".avif",
    ".wav", ".mp3", ".ogg", ".oga", ".m4a", ".flac", ".aac",
    ".mp4", ".webm", ".ogv", ".mov",
    ".glb", ".gltf", ".bin", ".spz", ".ply",
    ".woff", ".woff2", ".ttf", ".otf",
})


def is_media_path(path: Path | str) -> bool:
    """Return whether *path* names a media or binary asset."""

    return Path(path).suffix.lower() in _MEDIA_EXTENSIONS


def media_headers(path: Path | str) -> dict[str, str] | None:
    """Return the 30-day cache headers for media *path*, else ``None``."""

    if is_media_path(path):
        return {"Cache-Control": MEDIA_CACHE_CONTROL}
    return None
