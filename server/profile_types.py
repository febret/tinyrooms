"""Immutable record types shared by profile repositories."""

from __future__ import annotations

from dataclasses import dataclass

from server.macros import normalize_macros


@dataclass(frozen=True, slots=True)
class AccountRecord:
    """A stored account record."""

    id: str
    username_display: str
    username_key: str
    password_hash: str
    sticker: str | None
    sticker_design: str | None
    initial_sticker_complete: bool
    level: int
    kudos: int
    bops: int
    shared_energy: float
    last_energy_at: str
    last_daily_claim: str | None
    active_session_generation: int
    created_at: str
    updated_at: str
    is_guest: bool = False
    guest_fingerprint: str | None = None


@dataclass(frozen=True, slots=True)
class SessionRecord:
    """A stored authenticated session."""

    token_hash: str
    account_id: str
    csrf_token: str
    generation: int
    created_at: str
    expires_at: str
    last_seen_at: str
    account: AccountRecord


@dataclass(frozen=True, slots=True)
class InventoryStack:
    """A persisted inventory card stack."""

    stack_id: str
    account_id: str
    world_id: str | None
    card_def_id: str
    quantity: int
    scope: str
    equipped: bool
    pinned: bool
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class DynamicCardRecord:
    """An override-only dynamic card definition minted at runtime.

    Only label/description/rarity are custom; art, sounds, type, stack limit,
    and gameplay fields are inherited from the authored base card so the id
    stays valid in every world that can resolve the base.
    """

    id: str
    base_card_id: str
    label: str
    description: str
    rarity: str | None
    creator_account_id: str | None
    created_at: str


@dataclass(frozen=True, slots=True)
class UserProfileRecord:
    """One account-wide profile, including navigation context for the last world.

    Switching worlds preserves gameplay blobs; only resume context is refreshed.
    """

    account_id: str
    last_world_id: str
    remembered_room: str | None
    last_instance_id: str | None
    health: float
    cleanliness: float
    buffs: dict[str, object]
    profile: dict[str, object]
    last_visit_at: str

    @property
    def friends(self) -> tuple[str, ...]:
        raw = self.profile.get("friends")
        return tuple(raw) if isinstance(raw, list) else ()

    @property
    def show_activity_log(self) -> bool:
        return bool(self.profile.get("show_activity_log", False))

    @property
    def multiverse_access(self) -> bool:
        """Return whether cross-world travel is enabled for this profile."""

        return bool(self.profile.get("multiverse_access", True))

    @property
    def macros(self) -> tuple[str, ...]:
        """Return the player's five pages of chat macros in display order."""

        settings = self.profile.get("ui_settings")
        raw = settings.get("macros") if isinstance(settings, dict) else None
        return tuple(normalize_macros(raw))

    @property
    def pinned_peeps(self) -> tuple[str, ...]:
        raw = self.profile.get("pinned_peeps")
        return tuple(raw) if isinstance(raw, list) else ()

    @property
    def skills(self) -> tuple[str | None, ...]:
        raw = self.profile.get("skills")
        if not isinstance(raw, list):
            return ()
        return tuple(str(entry) if isinstance(entry, str) else None for entry in raw)

    @property
    def decals(self) -> tuple[dict[str, object], ...]:
        raw = self.profile.get("decals")
        return tuple(entry for entry in raw if isinstance(entry, dict)) if isinstance(raw, list) else ()

    @property
    def active_statuses(self) -> tuple[str, ...]:
        raw = self.profile.get("statuses")
        if not isinstance(raw, list):
            return ()
        return tuple(str(entry) for entry in raw)

    @property
    def unlocked_props(self) -> tuple[str, ...]:
        raw = self.profile.get("unlocked_props")
        return tuple(str(entry) for entry in raw) if isinstance(raw, list) else ()

    @property
    def unlocked_titles(self) -> tuple[str, ...]:
        raw = self.profile.get("unlocked_titles")
        return tuple(str(entry) for entry in raw) if isinstance(raw, list) else ()

    @property
    def title_selection(self) -> dict[str, object]:
        raw = self.profile.get("titles")
        if not isinstance(raw, dict):
            return {"salutation": None, "nickname": None, "suffix": None, "crew_name": ""}
        return {
            "salutation": raw.get("salutation") if isinstance(raw.get("salutation"), str) else None,
            "nickname": raw.get("nickname") if isinstance(raw.get("nickname"), str) else None,
            "suffix": raw.get("suffix") if isinstance(raw.get("suffix"), str) else None,
            "crew_name": raw.get("crew_name") if isinstance(raw.get("crew_name"), str) else "",
        }

    @property
    def cooked_count(self) -> int:
        try:
            return max(0, int(self.profile.get("cooked_count", 0) or 0))
        except (TypeError, ValueError):
            return 0

    @property
    def taught_count(self) -> int:
        try:
            return max(0, int(self.profile.get("taught_count", 0) or 0))
        except (TypeError, ValueError):
            return 0

    @property
    def known_recipes(self) -> tuple[str, ...]:
        raw = self.profile.get("known_recipes")
        return tuple(str(entry) for entry in raw) if isinstance(raw, list) else ()


