"""SQLite schema initialization and validation for profile and world-state databases."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3

from server.state.connection import DatabaseHub, connect_database as _connect
from server.state.schema import (
    _PROFILE_SCHEMA_SQL,
    _PROFILE_TABLES,
    _WORLD_SCHEMA_SQL,
    _WORLD_TABLES,
)


from server.state.encountered_peeps_schema import (
    ENCOUNTERED_PEEPS_COLUMNS,
    ENCOUNTERED_PEEPS_FRESH_SQL,
    ENCOUNTERED_PEEPS_INDEXES,
    ENCOUNTERED_PEEPS_MIGRATION,
    ENCOUNTERED_PEEPS_REBUILD_MIGRATION,
)
from server.state.phone_messages_schema import (
    PHONE_MESSAGES_COLUMNS,
    PHONE_MESSAGES_FRESH_SQL,
    PHONE_MESSAGES_INDEXES,
    PHONE_MESSAGES_MIGRATION,
)


PROFILE_SCHEMA_VERSION = 20
WORLD_SCHEMA_VERSION = 20


def read_behavior_state(
    connection: sqlite3.Connection,
    namespace: str,
    instance_id: str,
) -> dict[str, object] | None:
    """Return one behavior-state mapping, or None when absent or invalid."""

    row = connection.execute(
        "SELECT state_json FROM world.behavior_state WHERE namespace = ? AND instance_id = ?",
        (namespace, instance_id),
    ).fetchone()
    if row is None:
        return None
    try:
        raw = json.loads(row["state_json"])
    except (TypeError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None



_PROFILE_MIGRATIONS: dict[int, str] = {
    3: """
    BEGIN;
    CREATE TABLE IF NOT EXISTS reward_ledger (
        ledger_key TEXT NOT NULL,
        account_id TEXT NOT NULL,
        world_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        payload_json TEXT NOT NULL CHECK (json_valid(payload_json)),
        created_at TEXT NOT NULL,
        PRIMARY KEY (ledger_key, account_id),
        FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_reward_ledger_owner ON reward_ledger(account_id, world_id);
    CREATE TABLE IF NOT EXISTS pack_purchases (
        operation_id TEXT NOT NULL,
        account_id TEXT NOT NULL,
        pack_id TEXT NOT NULL,
        results_json TEXT NOT NULL CHECK (json_valid(results_json)),
        created_at TEXT NOT NULL,
        PRIMARY KEY (account_id, operation_id),
        FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_pack_purchases_owner ON pack_purchases(account_id);
    PRAGMA user_version = 3;
    COMMIT;
    """,
    4: """
    BEGIN;
    PRAGMA user_version = 4;
    COMMIT;
    """,
    5: """
    BEGIN;
    CREATE TABLE IF NOT EXISTS task_progress (
        account_id TEXT NOT NULL,
        task_id TEXT NOT NULL,
        world_id TEXT NOT NULL,
        scope TEXT NOT NULL CHECK (scope IN ('personal', 'shared')),
        status TEXT NOT NULL CHECK (status IN ('active', 'completed')),
        steps_json TEXT NOT NULL CHECK (json_valid(steps_json)),
        started_at TEXT NOT NULL,
        completed_at TEXT,
        definition_revision INTEGER NOT NULL DEFAULT 0,
        reward_operation_id TEXT,
        shared_owner_id TEXT,
        PRIMARY KEY (account_id, task_id),
        FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_task_progress_owner ON task_progress(account_id, world_id);
    CREATE TABLE IF NOT EXISTS memories (
        memory_id TEXT PRIMARY KEY,
        account_id TEXT NOT NULL,
        world_id TEXT NOT NULL,
        author TEXT NOT NULL,
        source_type TEXT NOT NULL CHECK (source_type IN ('game', 'manual')),
        text TEXT NOT NULL,
        tags_json TEXT NOT NULL CHECK (json_valid(tags_json)),
        task_id TEXT,
        created_at TEXT NOT NULL,
        editable INTEGER NOT NULL DEFAULT 0 CHECK (editable IN (0, 1)),
        FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_memories_owner ON memories(account_id, world_id, created_at);
    CREATE INDEX IF NOT EXISTS idx_memories_task ON memories(account_id, task_id);
    PRAGMA user_version = 5;
    COMMIT;
    """,
    6: """
    BEGIN;
    ALTER TABLE accounts ADD COLUMN powers TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(powers));
    ALTER TABLE accounts ADD COLUMN muted_until TEXT;
    ALTER TABLE accounts ADD COLUMN muted_by TEXT;
    CREATE TABLE IF NOT EXISTS audit_log (
        audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
        world_id TEXT NOT NULL,
        actor_account_id TEXT NOT NULL,
        action TEXT NOT NULL,
        target TEXT,
        result TEXT NOT NULL,
        detail_json TEXT NOT NULL CHECK (json_valid(detail_json)),
        created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_audit_log_world ON audit_log(world_id, created_at);
    PRAGMA user_version = 6;
    COMMIT;
    """,
    7: """
    BEGIN;
    ALTER TABLE accounts ADD COLUMN sticker_design TEXT;
    PRAGMA user_version = 7;
    COMMIT;
    """,
    8: """
    BEGIN;
    CREATE TABLE IF NOT EXISTS pack_opens (
        operation_id TEXT NOT NULL,
        account_id TEXT NOT NULL,
        pack_id TEXT NOT NULL,
        results_json TEXT NOT NULL CHECK (json_valid(results_json)),
        created_at TEXT NOT NULL,
        PRIMARY KEY (account_id, operation_id),
        FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_pack_opens_owner ON pack_opens(account_id);
    PRAGMA user_version = 8;
    COMMIT;
    """,
    9: """
    BEGIN;
    -- Rebuild task_progress to scope identities by world and denormalize the task
    -- definition so one shared profile database can render a journal across worlds.
    CREATE TABLE task_progress_new (
        account_id TEXT NOT NULL,
        task_id TEXT NOT NULL,
        world_id TEXT NOT NULL,
        world_label TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL DEFAULT '',
        description TEXT NOT NULL DEFAULT '',
        scope TEXT NOT NULL CHECK (scope IN ('personal', 'shared')),
        status TEXT NOT NULL CHECK (status IN ('active', 'completed')),
        steps_json TEXT NOT NULL CHECK (json_valid(steps_json)),
        steps_meta_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(steps_meta_json)),
        reward_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(reward_json)),
        memory_tags_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(memory_tags_json)),
        repeatable INTEGER NOT NULL DEFAULT 0 CHECK (repeatable IN (0, 1)),
        reset_policy TEXT,
        started_at TEXT NOT NULL,
        completed_at TEXT,
        definition_revision INTEGER NOT NULL DEFAULT 0,
        reward_operation_id TEXT,
        shared_owner_id TEXT,
        PRIMARY KEY (account_id, world_id, task_id),
        FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
    );
    INSERT INTO task_progress_new (
        account_id, task_id, world_id, scope, status, steps_json,
        started_at, completed_at, definition_revision, reward_operation_id, shared_owner_id
    )
    SELECT account_id, task_id, world_id, scope, status, steps_json,
        started_at, completed_at, definition_revision, reward_operation_id, shared_owner_id
    FROM task_progress;
    DROP TABLE task_progress;
    ALTER TABLE task_progress_new RENAME TO task_progress;
    CREATE INDEX IF NOT EXISTS idx_task_progress_owner ON task_progress(account_id, world_id);
    ALTER TABLE memories ADD COLUMN world_label TEXT NOT NULL DEFAULT '';
    PRAGMA user_version = 9;
    COMMIT;
    """,
    10: """
    BEGIN;
    -- Drop the unused screenshot column while preserving every memory row.
    CREATE TABLE memories_new (
        memory_id TEXT PRIMARY KEY,
        account_id TEXT NOT NULL,
        world_id TEXT NOT NULL,
        author TEXT NOT NULL,
        source_type TEXT NOT NULL CHECK (source_type IN ('game', 'manual')),
        text TEXT NOT NULL,
        tags_json TEXT NOT NULL CHECK (json_valid(tags_json)),
        task_id TEXT,
        created_at TEXT NOT NULL,
        editable INTEGER NOT NULL DEFAULT 0 CHECK (editable IN (0, 1)),
        world_label TEXT NOT NULL DEFAULT '',
        FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
    );
    INSERT INTO memories_new (
        memory_id, account_id, world_id, author, source_type, text,
        tags_json, task_id, created_at, editable, world_label
    )
    SELECT memory_id, account_id, world_id, author, source_type, text,
        tags_json, task_id, created_at, editable, world_label
    FROM memories;
    DROP TABLE memories;
    ALTER TABLE memories_new RENAME TO memories;
    CREATE INDEX IF NOT EXISTS idx_memories_owner ON memories(account_id, world_id, created_at);
    CREATE INDEX IF NOT EXISTS idx_memories_task ON memories(account_id, task_id);
    PRAGMA user_version = 10;
    COMMIT;
    """,
    11: """
    BEGIN;
    CREATE TABLE IF NOT EXISTS vibes (
        world_id TEXT NOT NULL,
        source_peep_id TEXT NOT NULL,
        target_peep_id TEXT NOT NULL,
        value INTEGER NOT NULL CHECK (value BETWEEN -100 AND 100),
        updated_at TEXT NOT NULL,
        PRIMARY KEY (world_id, source_peep_id, target_peep_id)
    );
    CREATE INDEX IF NOT EXISTS idx_vibes_target ON vibes(world_id, target_peep_id);
    PRAGMA user_version = 11;
    COMMIT;
    """,
    12: """
    BEGIN;
    CREATE TABLE IF NOT EXISTS dynamic_card_defs (
        id TEXT PRIMARY KEY,
        base_card_id TEXT NOT NULL,
        label TEXT NOT NULL,
        description TEXT NOT NULL,
        rarity TEXT,
        creator_account_id TEXT,
        created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_dynamic_card_defs_base ON dynamic_card_defs(base_card_id);
    PRAGMA user_version = 12;
    COMMIT;
    """,
    13: PHONE_MESSAGES_MIGRATION,
    14: """
    BEGIN;
    -- The Multiverse Map is no longer a slotted skill card: owning it unlocks
    -- the shared multiverse_access profile flag, and any legacy slotted copies
    -- are removed from skill slots without touching other slotted skills.
    UPDATE user_profiles
    SET profile_json = json_set(profile_json, '$.multiverse_access', json('true'))
    WHERE account_id IN (
        SELECT account_id FROM profile_card_stacks WHERE card_def_id = 'multiverse-map'
    );
    UPDATE user_profiles
    SET profile_json = json_set(
        profile_json,
        '$.skills',
        (
            SELECT COALESCE(json_group_array(value), json('[]'))
            FROM json_each(json_extract(user_profiles.profile_json, '$.skills'))
            WHERE value NOT IN (
                SELECT stack_id FROM profile_card_stacks WHERE card_def_id = 'multiverse-map'
            )
        )
    )
    WHERE json_type(profile_json, '$.skills') = 'array'
        AND EXISTS (
            SELECT 1
            FROM json_each(json_extract(user_profiles.profile_json, '$.skills'))
            WHERE value IN (
                SELECT stack_id FROM profile_card_stacks WHERE card_def_id = 'multiverse-map'
            )
        );
    PRAGMA user_version = 14;
    COMMIT;
    """,
    15: """
    BEGIN;
    ALTER TABLE accounts ADD COLUMN is_guest INTEGER NOT NULL DEFAULT 0
        CHECK (is_guest IN (0, 1));
    ALTER TABLE accounts ADD COLUMN guest_fingerprint TEXT;
    CREATE UNIQUE INDEX IF NOT EXISTS idx_accounts_guest_fingerprint
        ON accounts(guest_fingerprint) WHERE guest_fingerprint IS NOT NULL;
    PRAGMA user_version = 15;
    COMMIT;
    """,
    16: ENCOUNTERED_PEEPS_MIGRATION,
    17: """
    BEGIN;
    INSERT INTO vibes (world_id, source_peep_id, target_peep_id, value, updated_at)
        SELECT '',
            CASE WHEN source_peep_id IN (SELECT id FROM accounts)
                THEN source_peep_id ELSE world_id || ':' || source_peep_id END,
            CASE WHEN target_peep_id IN (SELECT id FROM accounts)
                THEN target_peep_id ELSE world_id || ':' || target_peep_id END,
            value, updated_at
        FROM vibes WHERE world_id <> '' ORDER BY updated_at
    ON CONFLICT(world_id, source_peep_id, target_peep_id) DO UPDATE SET
        value = excluded.value,
        updated_at = excluded.updated_at
        WHERE excluded.updated_at >= vibes.updated_at;
    DELETE FROM vibes WHERE world_id <> '';
    PRAGMA user_version = 17;
    COMMIT;
    """,
    18: ENCOUNTERED_PEEPS_REBUILD_MIGRATION,
    19: """
    BEGIN;
    -- Promote live vitals and the saved destination instance into columns,
    -- then drop the reserved compatibility blobs. Selection order defines the
    -- final column order validated by ensure_profile_database().
    CREATE TABLE user_profiles_new (
        account_id TEXT PRIMARY KEY,
        last_world_id TEXT NOT NULL,
        remembered_room TEXT,
        last_instance_id TEXT,
        health REAL NOT NULL DEFAULT 50 CHECK (health >= 0),
        cleanliness REAL NOT NULL DEFAULT 100 CHECK (cleanliness >= 0),
        buffs_json TEXT NOT NULL CHECK (json_valid(buffs_json)),
        profile_json TEXT NOT NULL CHECK (json_valid(profile_json)),
        last_visit_at TEXT NOT NULL,
        FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
    );
    INSERT INTO user_profiles_new (
        account_id, last_world_id, remembered_room, last_instance_id,
        health, cleanliness, buffs_json, profile_json, last_visit_at
    )
    SELECT
        profiles.account_id,
        profiles.last_world_id,
        profiles.remembered_room,
        CASE
            WHEN json_type(profiles.profile_json, '$.last_instance_id') = 'text'
            THEN json_extract(profiles.profile_json, '$.last_instance_id')
        END,
        COALESCE(
            json_extract(profiles.counters_json, '$.health'),
            json_extract(profiles.counters_json, '$.max_health'),
            50
        ),
        COALESCE(
            json_extract(profiles.counters_json, '$.cleanliness'),
            json_extract(profiles.counters_json, '$.max_cleanliness'),
            100
        ),
        profiles.buffs_json,
        json_remove(profiles.profile_json, '$.last_instance_id', '$.seen_cutscenes'),
        profiles.last_visit_at
    FROM user_profiles AS profiles
    WHERE EXISTS (SELECT 1 FROM accounts AS account WHERE account.id = profiles.account_id);
    DROP TABLE user_profiles;
    ALTER TABLE user_profiles_new RENAME TO user_profiles;
    CREATE INDEX IF NOT EXISTS idx_user_profiles_instance
        ON user_profiles(last_instance_id) WHERE last_instance_id IS NOT NULL;
    PRAGMA user_version = 19;
    COMMIT;
    """,
    20: """
    BEGIN;
    -- Cross-world travel is enabled by default. The Multiverse Map reward is
    -- retired, so clear any stacks left behind by earlier profiles.
    UPDATE user_profiles
    SET profile_json = json_set(profile_json, '$.multiverse_access', json('true'));
    DELETE FROM profile_card_stacks WHERE card_def_id = 'multiverse-map';
    PRAGMA user_version = 20;
    COMMIT;
    """,
}

_WORLD_MIGRATIONS: dict[int, str] = {
    7: """
    BEGIN;
    CREATE TABLE IF NOT EXISTS behavior_state (
        namespace TEXT NOT NULL,
        instance_id TEXT NOT NULL,
        state_json TEXT NOT NULL CHECK (json_valid(state_json)),
        updated_at TEXT NOT NULL,
        PRIMARY KEY (namespace, instance_id)
    );
    PRAGMA user_version = 7;
    COMMIT;
    """,
    8: """
    BEGIN;
    ALTER TABLE room_states ADD COLUMN environment_json TEXT NOT NULL DEFAULT '{}';
    ALTER TABLE room_states ADD COLUMN layout_revision INTEGER NOT NULL DEFAULT 0;
    PRAGMA user_version = 8;
    COMMIT;
    """,
    9: """
    BEGIN;
    PRAGMA user_version = 9;
    COMMIT;
    """,
    10: """
    BEGIN;
    ALTER TABLE room_states ADD COLUMN door_json TEXT NOT NULL DEFAULT '{}';
    PRAGMA user_version = 10;
    COMMIT;
    """,
    11: """
    BEGIN;
    ALTER TABLE room_cards ADD COLUMN placed_by_account_id TEXT;
    CREATE TABLE IF NOT EXISTS world_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    PRAGMA user_version = 11;
    COMMIT;
    """,
    12: """
    BEGIN;
    CREATE TABLE IF NOT EXISTS activity_records (
        account_id TEXT NOT NULL,
        activity_kind TEXT NOT NULL,
        best_seconds REAL NOT NULL CHECK (best_seconds >= 0),
        updated_at TEXT NOT NULL,
        PRIMARY KEY (account_id, activity_kind)
    );
    CREATE INDEX IF NOT EXISTS idx_activity_records_kind ON activity_records(activity_kind);
    PRAGMA user_version = 12;
    COMMIT;
    """,
    13: """
    BEGIN;
    CREATE TABLE IF NOT EXISTS peep_locations (
        peep_id TEXT PRIMARY KEY,
        room_id TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    PRAGMA user_version = 13;
    COMMIT;
    """,
    14: """
    BEGIN;
    CREATE TABLE IF NOT EXISTS npc_peep_states (
        peep_id TEXT PRIMARY KEY,
        room_id TEXT NOT NULL,
        counters_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(counters_json)),
        buffs_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(buffs_json)),
        memories_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(memories_json)),
        updated_at TEXT NOT NULL
    );
    INSERT INTO npc_peep_states (peep_id, room_id, updated_at)
        SELECT peep_id, room_id, updated_at FROM peep_locations;
    DROP TABLE peep_locations;
    PRAGMA user_version = 14;
    COMMIT;
    """,
    15: """
    BEGIN;
    DROP INDEX IF EXISTS idx_room_states_player_owner;
    PRAGMA user_version = 15;
    COMMIT;
    """,
    16: """
    BEGIN;
    CREATE TABLE IF NOT EXISTS prop_surfaces (
        room_id TEXT NOT NULL,
        instance_id TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('sign', 'whiteboard')),
        content_json TEXT NOT NULL CHECK (json_valid(content_json)),
        revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
        updated_by_account_id TEXT,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (room_id, instance_id)
    );
    CREATE INDEX IF NOT EXISTS idx_prop_surfaces_room ON prop_surfaces(room_id);
    PRAGMA user_version = 16;
    COMMIT;
    """,
    17: """
    BEGIN;
    CREATE TABLE IF NOT EXISTS vibes (
        world_id TEXT NOT NULL,
        source_peep_id TEXT NOT NULL,
        target_peep_id TEXT NOT NULL,
        value INTEGER NOT NULL CHECK (value BETWEEN -100 AND 100),
        updated_at TEXT NOT NULL,
        PRIMARY KEY (world_id, source_peep_id, target_peep_id)
    );
    CREATE INDEX IF NOT EXISTS idx_vibes_target ON vibes(world_id, target_peep_id);
    PRAGMA user_version = 17;
    COMMIT;
    """,
    18: """
    BEGIN;
    ALTER TABLE prop_surfaces ADD COLUMN locked INTEGER NOT NULL DEFAULT 0 CHECK (locked IN (0, 1));
    ALTER TABLE prop_surfaces ADD COLUMN locked_by_account_id TEXT;
    ALTER TABLE prop_surfaces ADD COLUMN locked_at TEXT;
    PRAGMA user_version = 18;
    COMMIT;
    """,
    19: """
BEGIN;
CREATE TABLE IF NOT EXISTS container_cards (
    stack_id TEXT PRIMARY KEY,
    room_id TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    card_def_id TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    placed_by_account_id TEXT,
    UNIQUE (room_id, instance_id, card_def_id)
);
CREATE INDEX IF NOT EXISTS idx_container_cards_lookup ON container_cards(room_id, instance_id);
PRAGMA user_version = 19;
COMMIT;
    """,
    20: """
BEGIN;
-- Authored initial room cards were removed: delete old seed stacks. Seed
-- stack IDs embed the authored key after the room id, so they always carry
-- more than one colon; player drops are room:<uuid> and are left alone.
DELETE FROM room_cards WHERE stack_id GLOB 'room:*:*';
PRAGMA user_version = 20;
COMMIT;
    """,
}

_REWARD_LEDGER_COLUMNS = (
    "ledger_key",
    "account_id",
    "world_id",
    "kind",
    "payload_json",
    "created_at",
)

_PACK_PURCHASES_COLUMNS = (
    "operation_id",
    "account_id",
    "pack_id",
    "results_json",
    "created_at",
)

_PACK_OPENS_COLUMNS = (
    "operation_id",
    "account_id",
    "pack_id",
    "results_json",
    "created_at",
)

_TASK_PROGRESS_COLUMNS = (
    "account_id",
    "task_id",
    "world_id",
    "world_label",
    "title",
    "description",
    "scope",
    "status",
    "steps_json",
    "steps_meta_json",
    "reward_json",
    "memory_tags_json",
    "repeatable",
    "reset_policy",
    "started_at",
    "completed_at",
    "definition_revision",
    "reward_operation_id",
    "shared_owner_id",
)

_MEMORIES_COLUMNS = (
    "memory_id",
    "account_id",
    "world_id",
    "author",
    "source_type",
    "text",
    "tags_json",
    "task_id",
    "created_at",
    "editable",
    "world_label",
)

_AUDIT_LOG_COLUMNS = (
    "audit_id",
    "world_id",
    "actor_account_id",
    "action",
    "target",
    "result",
    "detail_json",
    "created_at",
)

_ACCOUNTS_COLUMNS = (
    "id",
    "username_display",
    "username_key",
    "password_hash",
    "sticker",
    "initial_sticker_complete",
    "level",
    "kudos",
    "bops",
    "shared_energy",
    "last_energy_at",
    "last_daily_claim",
    "active_session_generation",
    "created_at",
    "updated_at",
    "powers",
    "muted_until",
    "muted_by",
    "sticker_design",
    "is_guest",
    "guest_fingerprint",
)

_SESSIONS_COLUMNS = (
    "token_hash",
    "account_id",
    "csrf_token",
    "generation",
    "created_at",
    "expires_at",
    "last_seen_at",
)

_PROFILE_CARDS_COLUMNS = (
    "stack_id",
    "account_id",
    "world_id",
    "card_def_id",
    "quantity",
    "scope",
    "equipped",
    "pinned",
    "created_at",
    "updated_at",
)

_USER_PROFILES_COLUMNS = (
    "account_id",
    "last_world_id",
    "remembered_room",
    "last_instance_id",
    "health",
    "cleanliness",
    "buffs_json",
    "profile_json",
    "last_visit_at",
)

_ROOM_STATES_COLUMNS = (
    "room_id",
    "initialized",
    "owner_account_id",
    "props_json",
    "environment_json",
    "layout_revision",
    "door_json",
)

_BEHAVIOR_STATE_COLUMNS = (
    "namespace",
    "instance_id",
    "state_json",
    "updated_at",
)

_ROOM_CARDS_COLUMNS = (
    "stack_id",
    "room_id",
    "card_def_id",
    "quantity",
    "position_json",
    "scope",
    "pinned",
    "created_at",
    "updated_at",
    "placed_by_account_id",
)

_CONTAINER_CARDS_COLUMNS = (
    "stack_id",
    "room_id",
    "instance_id",
    "card_def_id",
    "quantity",
    "created_at",
    "updated_at",
    "placed_by_account_id",
)

_ACTIVITY_RECORDS_COLUMNS = (
    "account_id",
    "activity_kind",
    "best_seconds",
    "updated_at",
)

_NPC_PEEP_STATES_COLUMNS = (
    "peep_id",
    "room_id",
    "counters_json",
    "buffs_json",
    "memories_json",
    "updated_at",
)

_VIBES_COLUMNS = (
    "world_id",
    "source_peep_id",
    "target_peep_id",
    "value",
    "updated_at",
)

_DYNAMIC_CARD_COLUMNS = (
    "id",
    "base_card_id",
    "label",
    "description",
    "rarity",
    "creator_account_id",
    "created_at",
)

_PROP_SURFACES_COLUMNS = (
    "room_id",
    "instance_id",
    "kind",
    "content_json",
    "revision",
    "updated_by_account_id",
    "updated_at",
    "locked",
    "locked_by_account_id",
    "locked_at",
)


def _user_version(connection: sqlite3.Connection) -> int:
    return int(connection.execute("PRAGMA user_version").fetchone()[0])


def _table_names(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {str(row[0]) for row in rows}


def _column_names(connection: sqlite3.Connection, table: str) -> list[str]:
    return [str(row["name"]) for row in connection.execute(f'PRAGMA table_info("{table}")').fetchall()]


def _ensure_database(
    path: Path,
    *,
    expected_version: int,
    error_label: str,
    schema_sql: str,
    expected_tables: frozenset[str],
    column_specs: dict[str, tuple[str, ...]] | None = None,
    extra_indexes: tuple[str, ...] = (),
    migrations: dict[int, str] | None = None,
) -> None:
    """Create *path* when empty, migrate forward, or fail on an unknown version.

    Supported older versions follow every available forward step in place;
    migrations may copy/drop old tables, not just add columns. Newer versions,
    missing steps/tables, and unexpected column names or order fail startup.
    Use a compatible backup or fresh database when no supported upgrade exists.
    """

    connection = _connect(path)
    try:
        version = _user_version(connection)
        if version == 0:
            connection.executescript(schema_sql)
            version = _user_version(connection)
        if version > expected_version:
            raise RuntimeError(
                f"{error_label} database at {path} has schema version {version}, "
                f"newer than this build supports ({expected_version}). "
                "Restore a matching backup or start this build against a fresh database."
            )
        steps = migrations or {}
        while version < expected_version:
            next_version = version + 1
            script = steps.get(next_version)
            if script is None:
                raise RuntimeError(
                    f"{error_label} database at {path} has schema version {version} but no "
                    f"migration to {next_version} is available. Restore a compatible backup "
                    "or start this build against a fresh database."
                )
            connection.executescript(script)
            version = _user_version(connection)
        missing = sorted(expected_tables - _table_names(connection))
        if missing:
            raise RuntimeError(
                f"{error_label} database at {path} is incompatible: "
                f"missing tables {missing}. Restore a compatible backup or start this "
                "build against a fresh database."
            )
        for table, expected_columns in (column_specs or {}).items():
            actual = _column_names(connection, table)
            if list(actual) != list(expected_columns):
                raise RuntimeError(
                    f"{error_label} database at {path} is incompatible: "
                    f'table "{table}" has columns {actual}, expected {list(expected_columns)}. '
                    "Restore a compatible backup or start this build against a fresh database."
                )
        for index_sql in extra_indexes:
            connection.execute(index_sql)
    finally:
        connection.close()


def ensure_profile_database(path: Path) -> None:
    """Create or validate the profile database schema, failing on mismatch."""

    _ensure_database(
        path,
        expected_version=PROFILE_SCHEMA_VERSION,
        error_label="Profile",
        schema_sql=_PROFILE_SCHEMA_SQL,
        expected_tables=_PROFILE_TABLES,
        column_specs={
            "accounts": _ACCOUNTS_COLUMNS,
            "sessions": _SESSIONS_COLUMNS,
            "profile_card_stacks": _PROFILE_CARDS_COLUMNS,
            "user_profiles": _USER_PROFILES_COLUMNS,
            "reward_ledger": _REWARD_LEDGER_COLUMNS,
            "pack_purchases": _PACK_PURCHASES_COLUMNS,
            "pack_opens": _PACK_OPENS_COLUMNS,
            "task_progress": _TASK_PROGRESS_COLUMNS,
            "memories": _MEMORIES_COLUMNS,
            "audit_log": _AUDIT_LOG_COLUMNS,
            "vibes": _VIBES_COLUMNS,
            "dynamic_card_defs": _DYNAMIC_CARD_COLUMNS,
            "phone_messages": PHONE_MESSAGES_COLUMNS,
            "encountered_peeps": ENCOUNTERED_PEEPS_COLUMNS,
        },
        extra_indexes=(
            *PHONE_MESSAGES_INDEXES,
            *ENCOUNTERED_PEEPS_INDEXES,
            "CREATE INDEX IF NOT EXISTS idx_dynamic_card_defs_base ON dynamic_card_defs(base_card_id)",
            "CREATE INDEX IF NOT EXISTS idx_sessions_account_id ON sessions(account_id)",
            "CREATE INDEX IF NOT EXISTS idx_profile_cards_owner ON profile_card_stacks(account_id, world_id)",
            "CREATE INDEX IF NOT EXISTS idx_profile_cards_lookup ON profile_card_stacks(account_id, card_def_id, scope)",
            "CREATE INDEX IF NOT EXISTS idx_user_profiles_instance "
            "ON user_profiles(last_instance_id) WHERE last_instance_id IS NOT NULL",
            "CREATE INDEX IF NOT EXISTS idx_reward_ledger_owner ON reward_ledger(account_id, world_id)",
            "CREATE INDEX IF NOT EXISTS idx_pack_purchases_owner ON pack_purchases(account_id)",
            "CREATE INDEX IF NOT EXISTS idx_pack_opens_owner ON pack_opens(account_id)",
            "CREATE INDEX IF NOT EXISTS idx_task_progress_owner ON task_progress(account_id, world_id)",
            "CREATE INDEX IF NOT EXISTS idx_memories_owner ON memories(account_id, world_id, created_at)",
            "CREATE INDEX IF NOT EXISTS idx_memories_task ON memories(account_id, task_id)",
            "CREATE INDEX IF NOT EXISTS idx_audit_log_world ON audit_log(world_id, created_at)",
            "CREATE INDEX IF NOT EXISTS idx_vibes_target ON vibes(world_id, target_peep_id)",
        ),
        migrations=_PROFILE_MIGRATIONS,
    )


def ensure_world_database(path: Path) -> None:
    """Create or validate the world-state database schema, failing on mismatch."""

    _ensure_database(
        path,
        expected_version=WORLD_SCHEMA_VERSION,
        error_label="World",
        schema_sql=_WORLD_SCHEMA_SQL,
        expected_tables=_WORLD_TABLES,
        column_specs={
            "room_cards": _ROOM_CARDS_COLUMNS,
            "room_states": _ROOM_STATES_COLUMNS,
            "behavior_state": _BEHAVIOR_STATE_COLUMNS,
            "activity_records": _ACTIVITY_RECORDS_COLUMNS,
            "npc_peep_states": _NPC_PEEP_STATES_COLUMNS,
            "prop_surfaces": _PROP_SURFACES_COLUMNS,
            "vibes": _VIBES_COLUMNS,
            "container_cards": _CONTAINER_CARDS_COLUMNS,
        },
        extra_indexes=(
            "CREATE INDEX IF NOT EXISTS idx_room_cards_room_id ON room_cards(room_id)",
            "CREATE INDEX IF NOT EXISTS idx_room_cards_order ON room_cards(room_id, created_at, stack_id)",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_room_states_player_owner "
            "ON room_states(owner_account_id) WHERE room_id LIKE 'classroom:%'",
            "CREATE INDEX IF NOT EXISTS idx_activity_records_kind ON activity_records(activity_kind)",
            "CREATE INDEX IF NOT EXISTS idx_vibes_target ON vibes(world_id, target_peep_id)",
            "CREATE INDEX IF NOT EXISTS idx_container_cards_lookup ON container_cards(room_id, instance_id)",
        ),
        migrations=_WORLD_MIGRATIONS,
    )
