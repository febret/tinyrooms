"""Built-in sign and whiteboard surfaces, styles, and complexity limits."""

from __future__ import annotations

from collections.abc import Mapping
import re
import unicodedata

from server.content.common import ContentError


SIGN_PROP_ID = "builtin:sign"
WHITEBOARD_PROP_ID = "builtin:whiteboard"

MAX_SIGN_TEXT_LENGTH = 240
MAX_SIGN_LINES = 8
MAX_SIGN_PROPS = 8
MAX_WHITEBOARD_PROPS = 4
DEFAULT_SIGN_TEXT = "New sign"
DEFAULT_SIGN_STYLE = "wood"

SIGN_STYLES = (
    ("wood", "Painted wood"),
    ("chalk", "Chalkboard"),
    ("brass", "Brass plaque"),
    ("paper", "Paper notice"),
    ("neon", "Neon"),
)

WHITEBOARD_WIDTH = 1024
WHITEBOARD_HEIGHT = 640
WHITEBOARD_COLORS = ("#1f2933", "#d64545", "#2f6fdb", "#2f8f5b", "#e08a1e")
WHITEBOARD_IMAGE_MAX_BYTES = 2 * 1024 * 1024
WHITEBOARD_FRAME_OUTERS = (
    ("float", "Float"),
    ("flat", "Flat"),
    ("bevel", "Bevel"),
    ("stepped", "Stepped"),
    ("ornate", "Ornate"),
)
WHITEBOARD_FRAME_INNERS = (
    ("none", "None"),
    ("hairline", "Hairline"),
    ("bevel", "Bevel"),
    ("double", "Double"),
    ("inlay", "Inlay"),
)
WHITEBOARD_FRAME_MATTES = (
    ("none", "No matte"),
    ("slim", "Slim"),
    ("gallery", "Gallery"),
    ("linen", "Linen"),
    ("shadowbox", "Shadowbox"),
)
WHITEBOARD_FRAME_COLOR_PRESETS = (
    "#7a5230", "#2f3b3a", "#101418", "#8b1e2d", "#14424f", "#c9a45c",
)
DEFAULT_WHITEBOARD_FRAME = {
    "outer": "bevel",
    "inner": "hairline",
    "matte": "gallery",
    "main": "#7a5230",
    "accent": "#c9a45c",
}
# Caps used only when rasterizing pre-image vector whiteboards.

DEFAULT_SIGN_SURFACE = {"text": DEFAULT_SIGN_TEXT}
DEFAULT_WHITEBOARD_SURFACE = {
    "image_url": "",
    "image_hash": "",
    "frame": dict(DEFAULT_WHITEBOARD_FRAME),
}

_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}\Z")
_IMAGE_HASH = re.compile(r"[0-9a-f]{64}\Z")
_IMAGE_ASSET_PREFIX = "/assets/whiteboards"
SIGN_STYLE_IDS = frozenset(style_id for style_id, _ in SIGN_STYLES)
WHITEBOARD_OUTER_IDS = frozenset(style_id for style_id, _ in WHITEBOARD_FRAME_OUTERS)
WHITEBOARD_INNER_IDS = frozenset(style_id for style_id, _ in WHITEBOARD_FRAME_INNERS)
WHITEBOARD_MATTE_IDS = frozenset(style_id for style_id, _ in WHITEBOARD_FRAME_MATTES)


def sign_options() -> dict[str, object]:
    """Return client-facing sign styles and authoritative editing limits."""

    return {
        "styles": [
            {"id": style_id, "label": label}
            for style_id, label in SIGN_STYLES
        ],
        "default_style": DEFAULT_SIGN_STYLE,
        "max_length": MAX_SIGN_TEXT_LENGTH,
        "max_lines": MAX_SIGN_LINES,
        "max_props": MAX_SIGN_PROPS,
    }


def whiteboard_options() -> dict[str, object]:
    """Return client-facing whiteboard image, palette, and frame limits."""

    def _styles(styles: tuple[tuple[str, str], ...]) -> list[dict[str, str]]:
        return [{"id": style_id, "label": label} for style_id, label in styles]

    return {
        "width": WHITEBOARD_WIDTH,
        "height": WHITEBOARD_HEIGHT,
        "colors": list(WHITEBOARD_COLORS),
        "max_image_bytes": WHITEBOARD_IMAGE_MAX_BYTES,
        "frame_styles": {
            "outer": _styles(WHITEBOARD_FRAME_OUTERS),
            "inner": _styles(WHITEBOARD_FRAME_INNERS),
            "matte": _styles(WHITEBOARD_FRAME_MATTES),
        },
        "default_frame": dict(DEFAULT_WHITEBOARD_FRAME),
        "frame_color_presets": list(WHITEBOARD_FRAME_COLOR_PRESETS),
        "max_props": MAX_WHITEBOARD_PROPS,
    }


def validate_sign_style(raw_value: object) -> str:
    """Normalize a sign background style, defaulting when omitted."""

    if raw_value is None:
        return DEFAULT_SIGN_STYLE
    style = str(raw_value).strip()
    if style not in SIGN_STYLE_IDS:
        raise ValueError(
            "Unknown sign style; expected one of "
            + ", ".join(style_id for style_id, _ in SIGN_STYLES)
            + "."
        )
    return style


def load_sign_style(
    raw_instance: Mapping[str, Any],
    render_kind: str,
    context: str,
) -> str | None:
    """Validate an instance's sign finish, rejecting it on other prop kinds."""

    if render_kind != "sign":
        if "sign_style" in raw_instance:
            raise ContentError(f"{context}: Only builtin:sign props may have a sign_style.")
        return None
    try:
        return validate_sign_style(raw_instance.get("sign_style"))
    except ValueError as exc:
        raise ContentError(f"{context} sign_style: {exc}") from exc


def load_authored_surface(
    raw_instance: Mapping[str, Any],
    render_kind: str,
    context: str,
) -> dict[str, object] | None:
    """Load an authored starting surface for a sign or whiteboard prop."""

    if "surface" not in raw_instance:
        return None
    raw_surface = raw_instance.get("surface")
    if render_kind == "sign":
        try:
            return dict(validate_sign_text(raw_surface))
        except ValueError as exc:
            raise ContentError(f"{context}: {exc}") from exc
    if render_kind == "whiteboard":
        try:
            return dict(validate_whiteboard(raw_surface))
        except ValueError as exc:
            raise ContentError(f"{context}: {exc}") from exc
    raise ContentError(f"{context}: Only builtin:sign and builtin:whiteboard props may have a surface.")


def validate_sign_text(raw_value: object) -> dict[str, str]:
    """Normalize and validate the text stored for a sign surface."""

    if isinstance(raw_value, str):
        raw_value = {"text": raw_value}
    if not isinstance(raw_value, dict) or set(raw_value) != {"text"}:
        raise ValueError("Sign surfaces must contain only text.")
    content = raw_value.get("text")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Sign text must be a non-empty string.")
    content = _normalize_text(content)
    if len(content) > MAX_SIGN_TEXT_LENGTH:
        raise ValueError(f"Sign text must be at most {MAX_SIGN_TEXT_LENGTH} characters.")
    if content.count("\n") + 1 > MAX_SIGN_LINES:
        raise ValueError(f"Sign text must be at most {MAX_SIGN_LINES} lines.")
    return {"text": content}


def validate_whiteboard_frame(raw_value: object) -> dict[str, str]:
    """Validate and normalize a whiteboard frame, defaulting when omitted."""

    if raw_value is None:
        return dict(DEFAULT_WHITEBOARD_FRAME)
    if not isinstance(raw_value, dict):
        raise ValueError("A whiteboard frame must be an object.")
    unknown = set(raw_value) - {"outer", "inner", "matte", "main", "accent"}
    if unknown:
        raise ValueError("A whiteboard frame may contain only outer, inner, matte, main, and accent.")
    outer = str(raw_value.get("outer", DEFAULT_WHITEBOARD_FRAME["outer"]))
    inner = str(raw_value.get("inner", DEFAULT_WHITEBOARD_FRAME["inner"]))
    matte = str(raw_value.get("matte", DEFAULT_WHITEBOARD_FRAME["matte"]))
    main = str(raw_value.get("main", DEFAULT_WHITEBOARD_FRAME["main"]))
    accent = str(raw_value.get("accent", DEFAULT_WHITEBOARD_FRAME["accent"]))
    if outer not in WHITEBOARD_OUTER_IDS:
        raise ValueError("Unknown whiteboard outer frame style.")
    if inner not in WHITEBOARD_INNER_IDS:
        raise ValueError("Unknown whiteboard inner border style.")
    if matte not in WHITEBOARD_MATTE_IDS:
        raise ValueError("Unknown whiteboard matte style.")
    if not _HEX_COLOR.fullmatch(main):
        raise ValueError("A whiteboard frame main color must be #rrggbb.")
    if not _HEX_COLOR.fullmatch(accent):
        raise ValueError("A whiteboard frame accent color must be #rrggbb.")
    return {
        "outer": outer,
        "inner": inner,
        "matte": matte,
        "main": main.lower(),
        "accent": accent.lower(),
    }


def validate_whiteboard(raw_value: object) -> dict[str, object]:
    """Validate and normalize an image-backed whiteboard surface."""

    if not isinstance(raw_value, dict):
        raise ValueError("Whiteboard content must be an image and frame object.")
    unknown = set(raw_value) - {"image_url", "image_hash", "frame"}
    if unknown:
        raise ValueError("Whiteboard content may contain only image_url, image_hash, and frame.")
    if "image" in raw_value:
        raise ValueError("Whiteboard image uploads must be stored as an image asset.")
    image_url = raw_value.get("image_url", "")
    image_hash = raw_value.get("image_hash", "")
    if not isinstance(image_url, str) or not isinstance(image_hash, str):
        raise ValueError("A whiteboard image reference must use strings.")
    if not image_url:
        if image_hash:
            raise ValueError("A blank whiteboard must not have an image hash.")
    else:
        prefix = f"{_IMAGE_ASSET_PREFIX}/"
        if not image_url.startswith(prefix) or not image_url.endswith(".png"):
            raise ValueError("A whiteboard image must use a whiteboard asset URL.")
        digest = image_url[len(prefix):-len(".png")]
        if not _IMAGE_HASH.fullmatch(digest) or digest != image_hash:
            raise ValueError("A whiteboard image URL and hash do not match.")
    return {
        "image_url": image_url,
        "image_hash": image_hash,
        "frame": validate_whiteboard_frame(raw_value.get("frame")),
    }


def _normalize_text(value: str) -> str:
    normalized = unicodedata.normalize("NFC", value).replace("\r\n", "\n").replace("\r", "\n")
    return normalized.strip("\n")
