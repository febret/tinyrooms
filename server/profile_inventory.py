"""Inventory and dynamic-card persistence for ProfileRepository."""

from __future__ import annotations

import sqlite3
import uuid

from server.content.music import normalize_track
from server.profile_types import DynamicCardRecord, InventoryStack
from server.security import utc_now


class InventoryMixin:
    """ProfileRepository methods for inventory stacks and dynamic cards."""

    def list_inventory(self, account_id: str, world_id: str) -> list[InventoryStack]:
        """List global and current-world inventory stacks."""

        with self._hub.locked() as connection:
            rows = connection.execute(
                """
                SELECT * FROM profile_card_stacks
                WHERE account_id = ? AND (world_id IS NULL OR world_id = ?)
                ORDER BY scope, created_at, stack_id
                """,
                (account_id, world_id),
            ).fetchall()
        return [self._stack_from_row(row) for row in rows]

    def get_user_profiles_by_ids(self, account_ids: list[str]) -> dict[str, UserProfileRecord]:
        """Fetch many per-user profiles with a single query.

        Room snapshots need every occupant's profile at once, so this avoids
        the per-occupant read that would otherwise dominate a busy room.
        """

        unique_ids = list(dict.fromkeys(account_ids))
        if not unique_ids:
            return {}
        placeholders = ", ".join("?" for _ in unique_ids)
        with self._hub.locked() as connection:
            rows = connection.execute(
                f"SELECT * FROM user_profiles WHERE account_id IN ({placeholders})",
                tuple(unique_ids),
            ).fetchall()
        return {row["account_id"]: self._user_profile_from_row(row) for row in rows}

    @staticmethod
    def _starred_entries(profile: dict[str, object]) -> list[dict[str, object]]:
        raw = profile.get("starred_tracks")
        if not isinstance(raw, list):
            return []
        entries: list[dict[str, object]] = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            song = str(entry.get("song") or "").strip()
            if song:
                entries.append({
                    "song": song,
                    "label": str(entry.get("label") or "").strip(),
                    "starred_at": str(entry.get("starred_at") or ""),
                })
        return entries

    def starred_tracks(self, account_id: str) -> list[dict[str, object]]:
        """Return a user's starred chiptune tracks, newest first."""

        profile = self.get_user_profile(account_id)
        return self._starred_entries(profile.profile) if profile is not None else []

    def set_starred_track(
        self, account_id: str, song: object, label: object = "", *, starred: bool = True
    ) -> list[dict[str, object]]:
        """Star or unstar one track and return the updated list."""

        track = normalize_track(song, label)

        def mutate(profile: dict[str, object]) -> None:
            entries = [entry for entry in self._starred_entries(profile) if entry["song"] != track.song]
            if starred:
                if len(entries) >= 100:
                    raise ValueError("Your starred track list is full.")
                entries.insert(0, {
                    "song": track.song,
                    "label": track.label,
                    "starred_at": utc_now().isoformat(),
                })
            profile["starred_tracks"] = entries

        updated = self.update_profile(account_id, mutate)
        return self._starred_entries(updated.profile)

    def starred_track_counts(
        self,
        exclude_account_id: str,
        limit: int = 20,
    ) -> list[dict[str, object]]:
        """Aggregate tracks starred by other users, most-starred first."""

        with self._hub.locked() as connection:
            rows = connection.execute(
                """
                SELECT
                    json_extract(track.value, '$.song') AS song,
                    COALESCE(json_extract(track.value, '$.label'), '') AS label,
                    COUNT(*) AS stars
                FROM user_profiles AS profiles,
                     json_each(profiles.profile_json, '$.starred_tracks') AS track
                WHERE profiles.account_id != ?
                  AND json_extract(track.value, '$.song') IS NOT NULL
                  AND json_extract(track.value, '$.song') != ''
                GROUP BY song
                ORDER BY stars DESC, song ASC
                LIMIT ?
                """,
                (exclude_account_id, max(1, int(limit))),
            ).fetchall()
        return [
            {"song": str(row["song"]), "label": str(row["label"] or ""), "stars": int(row["stars"])}
            for row in rows
        ]

    def list_inventories_by_accounts(
        self,
        account_ids: list[str],
        world_id: str,
    ) -> dict[str, list[InventoryStack]]:
        """Fetch visible inventory stacks for many accounts with a single query."""

        unique_ids = list(dict.fromkeys(account_ids))
        if not unique_ids:
            return {}
        placeholders = ", ".join("?" for _ in unique_ids)
        with self._hub.locked() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM profile_card_stacks
                WHERE account_id IN ({placeholders}) AND (world_id IS NULL OR world_id = ?)
                ORDER BY account_id, scope, created_at, stack_id
                """,
                (*unique_ids, world_id),
            ).fetchall()
        grouped: dict[str, list[InventoryStack]] = {account_id: [] for account_id in unique_ids}
        for row in rows:
            grouped.setdefault(row["account_id"], []).append(self._stack_from_row(row))
        return grouped

    def get_inventory_stack(self, account_id: str, world_id: str, stack_id: str) -> InventoryStack | None:
        """Fetch a visible inventory stack by ID."""

        with self._hub.locked() as connection:
            row = connection.execute(
                """
                SELECT * FROM profile_card_stacks
                WHERE account_id = ? AND stack_id = ? AND (world_id IS NULL OR world_id = ?)
                """,
                (account_id, stack_id, world_id),
            ).fetchone()
        return None if row is None else self._stack_from_row(row)

    @staticmethod
    def _dynamic_card_from_row(row: sqlite3.Row) -> DynamicCardRecord:
        return DynamicCardRecord(
            id=row["id"],
            base_card_id=row["base_card_id"],
            label=row["label"],
            description=row["description"],
            rarity=row["rarity"],
            creator_account_id=row["creator_account_id"],
            created_at=row["created_at"],
        )

    def create_dynamic_card(
        self,
        connection: sqlite3.Connection,
        *,
        card_id: str,
        base_card_id: str,
        label: str,
        description: str,
        rarity: str | None,
        creator_account_id: str | None,
    ) -> DynamicCardRecord:
        """Persist one dynamic card definition inside the caller's transaction."""

        now = utc_now().isoformat()
        connection.execute(
            """
            INSERT INTO dynamic_card_defs
                (id, base_card_id, label, description, rarity, creator_account_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (card_id, base_card_id, label, description, rarity, creator_account_id, now),
        )
        return DynamicCardRecord(
            id=card_id,
            base_card_id=base_card_id,
            label=label,
            description=description,
            rarity=rarity,
            creator_account_id=creator_account_id,
            created_at=now,
        )

    def get_dynamic_card(self, card_id: str) -> DynamicCardRecord | None:
        """Fetch one dynamic card definition by id."""

        with self._hub.locked() as connection:
            row = connection.execute(
                "SELECT * FROM dynamic_card_defs WHERE id = ?",
                (card_id,),
            ).fetchone()
        return None if row is None else self._dynamic_card_from_row(row)

    def list_dynamic_cards(self, card_ids: list[str]) -> dict[str, DynamicCardRecord]:
        """Fetch many dynamic card definitions with a single query."""

        unique_ids = list(dict.fromkeys(card_ids))
        if not unique_ids:
            return {}
        placeholders = ", ".join("?" for _ in unique_ids)
        with self._hub.locked() as connection:
            rows = connection.execute(
                f"SELECT * FROM dynamic_card_defs WHERE id IN ({placeholders})",
                tuple(unique_ids),
            ).fetchall()
        return {row["id"]: self._dynamic_card_from_row(row) for row in rows}

    def add_inventory_card(
        self,
        connection: sqlite3.Connection,
        *,
        account_id: str,
        world_id: str | None,
        card_def_id: str,
        quantity: int,
        scope: str,
        stack_limit: int,
    ) -> list[InventoryStack]:
        """Add cards to inventory while respecting the definition stack limit."""

        now = utc_now().isoformat()
        remaining = quantity
        updated_stacks: list[InventoryStack] = []
        rows = connection.execute(
            """
            SELECT * FROM profile_card_stacks
            WHERE account_id = ? AND card_def_id = ? AND COALESCE(world_id, '') = COALESCE(?, '')
              AND scope = ? AND pinned = 0
            ORDER BY equipped DESC, created_at, stack_id
            """,
            (account_id, card_def_id, world_id, scope),
        ).fetchall()
        for row in rows:
            if remaining <= 0:
                break
            current = self._stack_from_row(row)
            free_space = stack_limit - current.quantity
            if free_space <= 0:
                continue
            add_here = min(remaining, free_space)
            connection.execute(
                "UPDATE profile_card_stacks SET quantity = quantity + ?, updated_at = ? WHERE stack_id = ?",
                (add_here, now, current.stack_id),
            )
            updated_stacks.append(
                InventoryStack(
                    stack_id=current.stack_id,
                    account_id=current.account_id,
                    world_id=current.world_id,
                    card_def_id=current.card_def_id,
                    quantity=current.quantity + add_here,
                    scope=current.scope,
                    equipped=current.equipped,
                    pinned=current.pinned,
                    created_at=current.created_at,
                    updated_at=now,
                )
            )
            remaining -= add_here
        while remaining > 0:
            add_here = min(remaining, stack_limit)
            stack_id = f"inv:{uuid.uuid4()}"
            connection.execute(
                """
                INSERT INTO profile_card_stacks (
                    stack_id, account_id, world_id, card_def_id, quantity, scope,
                    equipped, pinned, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, 0, ?, ?)
                """,
                (stack_id, account_id, world_id, card_def_id, add_here, scope, now, now),
            )
            updated_stacks.append(
                InventoryStack(
                    stack_id=stack_id,
                    account_id=account_id,
                    world_id=world_id,
                    card_def_id=card_def_id,
                    quantity=add_here,
                    scope=scope,
                    equipped=False,
                    pinned=False,
                    created_at=now,
                    updated_at=now,
                )
            )
            remaining -= add_here
        return updated_stacks

    def set_stack_equipped(
        self,
        connection: sqlite3.Connection,
        *,
        account_id: str,
        world_id: str,
        stack_id: str,
        equipped: bool,
    ) -> None:
        """Set the equipped flag on a visible inventory stack."""

        cursor = connection.execute(
            """
            UPDATE profile_card_stacks SET equipped = ?, updated_at = ?
            WHERE account_id = ? AND stack_id = ? AND (world_id IS NULL OR world_id = ?)
            """,
            (1 if equipped else 0, utc_now().isoformat(), account_id, stack_id, world_id),
        )
        if cursor.rowcount != 1:
            raise ValueError("That card stack is not in your inventory.")

    def create_inventory_stack(
        self,
        connection: sqlite3.Connection,
        *,
        account_id: str,
        world_id: str | None,
        card_def_id: str,
        quantity: int,
        scope: str,
        equipped: bool = False,
    ) -> InventoryStack:
        """Insert a brand-new inventory stack without merging into existing ones."""

        now = utc_now().isoformat()
        stack_id = f"inv:{uuid.uuid4()}"
        connection.execute(
            """
            INSERT INTO profile_card_stacks (
                stack_id, account_id, world_id, card_def_id, quantity, scope,
                equipped, pinned, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                stack_id,
                account_id,
                world_id,
                card_def_id,
                quantity,
                scope,
                1 if equipped else 0,
                now,
                now,
            ),
        )
        return InventoryStack(
            stack_id=stack_id,
            account_id=account_id,
            world_id=world_id,
            card_def_id=card_def_id,
            quantity=quantity,
            scope=scope,
            equipped=equipped,
            pinned=False,
            created_at=now,
            updated_at=now,
        )

    def set_stack_quantity(
        self,
        connection: sqlite3.Connection,
        *,
        account_id: str,
        stack_id: str,
        quantity: int,
    ) -> None:
        """Set an absolute quantity on an owned stack, deleting it at zero."""

        if quantity < 0:
            raise ValueError("Stack quantity cannot be negative.")
        if quantity == 0:
            connection.execute(
                "DELETE FROM profile_card_stacks WHERE account_id = ? AND stack_id = ?",
                (account_id, stack_id),
            )
            return
        cursor = connection.execute(
            "UPDATE profile_card_stacks SET quantity = ?, updated_at = ? WHERE account_id = ? AND stack_id = ?",
            (quantity, utc_now().isoformat(), account_id, stack_id),
        )
        if cursor.rowcount != 1:
            raise ValueError("That card stack is not in your inventory.")

    def remove_inventory_quantity(
        self,
        connection: sqlite3.Connection,
        *,
        account_id: str,
        world_id: str,
        stack_id: str,
        quantity: int,
    ) -> tuple[InventoryStack, bool]:
        """Remove quantity from an owned stack and report whether it was deleted."""

        row = connection.execute(
            """
            SELECT * FROM profile_card_stacks
            WHERE account_id = ? AND stack_id = ? AND (world_id IS NULL OR world_id = ?)
            """,
            (account_id, stack_id, world_id),
        ).fetchone()
        if row is None:
            raise ValueError("That card stack is not in your inventory.")
        stack = self._stack_from_row(row)
        if stack.pinned:
            raise ValueError("Pinned cards cannot be dropped.")
        if quantity < 1 or quantity > stack.quantity:
            raise ValueError("Invalid quantity for that card stack.")
        if quantity == stack.quantity:
            connection.execute("DELETE FROM profile_card_stacks WHERE stack_id = ?", (stack_id,))
            return stack, True
        now = utc_now().isoformat()
        connection.execute(
            "UPDATE profile_card_stacks SET quantity = quantity - ?, updated_at = ? WHERE stack_id = ?",
            (quantity, now, stack_id),
        )
        return (
            InventoryStack(
                stack_id=stack.stack_id,
                account_id=stack.account_id,
                world_id=stack.world_id,
                card_def_id=stack.card_def_id,
                quantity=stack.quantity - quantity,
                scope=stack.scope,
                equipped=stack.equipped,
                pinned=stack.pinned,
                created_at=stack.created_at,
                updated_at=now,
            ),
            False,
        )

    def clear_inventory_card(self, account_id: str, world_id: str, card_def_id: str) -> int:
        """Delete every stack of one card and return the total quantity removed."""

        with self._hub.transaction() as connection:
            return self.remove_inventory_card_in_transaction(connection, account_id, world_id, card_def_id)

    def remove_inventory_card_in_transaction(
        self,
        connection: sqlite3.Connection,
        account_id: str,
        world_id: str,
        card_def_id: str,
    ) -> int:
        """Delete every stack of one card inside a caller-owned transaction."""

        rows = connection.execute(
            """
            SELECT quantity FROM profile_card_stacks
            WHERE account_id = ? AND card_def_id = ? AND (world_id IS NULL OR world_id = ?)
            """,
            (account_id, card_def_id, world_id),
        ).fetchall()
        total = sum(int(row["quantity"]) for row in rows)
        if total:
            connection.execute(
                """
                DELETE FROM profile_card_stacks
                WHERE account_id = ? AND card_def_id = ? AND (world_id IS NULL OR world_id = ?)
                """,
                (account_id, card_def_id, world_id),
            )
        return total

