"""A presentation-only label, never a server identity or filesystem path."""

from unicodedata import category

from ..error import ConfigParseError

DISPLAY_NAME_KEY = "bsm_display_name"
MAX_DISPLAY_NAME_LENGTH = 80


def normalize_display_name(value: object) -> str | None:
    """Validate a display label; null or whitespace resets the original label."""
    if value is None:
        return None
    if not isinstance(value, str) or any(
        category(char) in {"Cc", "Cf", "Cs"} for char in value
    ):
        raise ConfigParseError("Display name must be text without control characters.")
    value = value.strip()
    if len(value) > MAX_DISPLAY_NAME_LENGTH:
        raise ConfigParseError("Display name must be at most 80 characters.")
    return value or None


def display_name_or_none(value: object) -> str | None:
    """Ignore invalid legacy/custom values rather than breaking fleet status."""
    try:
        return normalize_display_name(value)
    except ConfigParseError:
        return None
