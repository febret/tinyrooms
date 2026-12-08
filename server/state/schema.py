"""Profile and world SQLite schema DDL and expected table sets."""

from __future__ import annotations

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


_PROFILE_SCHEMA_SQL = """
BEGIN;
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    -- Preserve display casing; normalize_username() casefolds the login/uniqueness key.
    username_display TEXT NOT NULL,
    username_key TEXT NOT NULL UNIQUE,
    -- Encoded scrypt parameters, salt and digest; never the plaintext password.
    password_hash TEXT NOT NULL,
    -- Preset or rendered custom sticker filename; confirmation gates world entry.
    sticker TEXT,
    initial_sticker_complete INTEGER NOT NULL DEFAULT 0 CHECK (initial_sticker_complete IN (0, 1)),
    -- Live, account-wide progression: Kudos buys levels; Bops is spendable currency.
    level INTEGER NOT NULL DEFAULT 0 CHECK (level >= 0),
    kudos INTEGER NOT NULL DEFAULT 0 CHECK (kudos >= 0),
    bops INTEGER NOT NULL DEFAULT 10 CHECK (bops >= 0),
    shared_energy INTEGER NOT NULL DEFAULT 80 CHECK (shared_energy >= 0),
    -- Recharge baseline for the shared energy pool, not a per-world counter.
    last_energy_at TEXT NOT NULL,
    -- ISO claim timestamp (NULL before the first daily Bops claim).
    last_daily_claim TEXT,
    -- Incremented by issue_session(); older socket generations lose gameplay authority.
    active_session_generation INTEGER NOT NULL DEFAULT 0 CHECK (active_session_generation >= 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    -- JSON array of granted power names; PowersService records changes in audit_log.
    powers TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(powers)),
    -- Current mute expiry and applying moderator; NULL expiry means unmuted.
    muted_until TEXT,
    muted_by TEXT,
    -- Optional JSON design recipe for re-editing a custom sticker, not rendered image data.
    sticker_design TEXT,
    -- Guest accounts are reusable invite-created identities; regular accounts stay 0.
    is_guest INTEGER NOT NULL DEFAULT 0 CHECK (is_guest IN (0, 1)),
    -- SHA-256 of the client device fingerprint; NULL for regular accounts.
    guest_fingerprint TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_accounts_guest_fingerprint
    ON accounts(guest_fingerprint) WHERE guest_fingerprint IS NOT NULL;
CREATE TABLE IF NOT EXISTS sessions (
    -- SHA-256 of the opaque token; only the HttpOnly tr_session cookie holds plaintext.
    token_hash TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    -- Matched against the tr_csrf cookie and X-CSRF-Token request header.
    csrf_token TEXT NOT NULL,
    -- Snapshot of accounts.active_session_generation when this session was issued.
    generation INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    -- touch_session() throttles activity writes by SESSION_TOUCH_INTERVAL_SECONDS.
    last_seen_at TEXT NOT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_sessions_account_id ON sessions(account_id);
CREATE TABLE IF NOT EXISTS profile_card_stacks (
    -- Command target identity: global:<account>:<card> starters, inv:<uuid> new stacks.
    stack_id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    -- NULL stacks are visible across worlds; otherwise visible only in this world.
    world_id TEXT,
    card_def_id TEXT NOT NULL,
    -- Repository merges/splits enforce the catalog definition's stack_limit.
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    scope TEXT NOT NULL CHECK (scope IN ('global', 'world')),
    -- Live item/action equipment; equipped stacks are preferred inventory merge targets.
    equipped INTEGER NOT NULL DEFAULT 0 CHECK (equipped IN (0, 1)),
    -- Excluded from inventory merges and rejected by the drop/removal path.
    pinned INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1)),
    -- Creation time orders listing and fills after equipped-first merge priority.
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_profile_cards_owner ON profile_card_stacks(account_id, world_id);
CREATE INDEX IF NOT EXISTS idx_profile_cards_lookup ON profile_card_stacks(account_id, card_def_id, scope);
CREATE TABLE IF NOT EXISTS user_profiles (
    -- One row per account: navigation, live vitals, buffs, and settings.
    account_id TEXT PRIMARY KEY,
    -- Resume/navigation context; world changes reset the remembered room to entry.
    last_world_id TEXT NOT NULL,
    remembered_room TEXT,
    -- Stable destination instance recorded by mission-control entry, distinct from world ID.
    last_instance_id TEXT,
    -- Live shared counters, clamped by StatsService; not partitioned by world.
    health REAL NOT NULL DEFAULT 50 CHECK (health >= 0),
    cleanliness REAL NOT NULL DEFAULT 100 CHECK (cleanliness >= 0),
    -- Object with instances:[BuffInstance payloads] and sources:{name:[modifiers]}.
    -- Initially {}; source contributions and timed instances are preserved separately.
    buffs_json TEXT NOT NULL CHECK (json_valid(buffs_json)),
    -- Extensible settings/social/skills object; _normalize_profile() supplies defaults.
    profile_json TEXT NOT NULL CHECK (json_valid(profile_json)),
    -- Updated together with remembered_room/last_world_id on navigation.
    last_visit_at TEXT NOT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_user_profiles_instance
    ON user_profiles(last_instance_id) WHERE last_instance_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS reward_ledger (
    -- Stable caller key (tasks/dialogs/etc.), unique per account across all worlds.
    -- Encode any intended world/day distinction in the key itself.
    ledger_key TEXT NOT NULL,
    account_id TEXT NOT NULL,
    -- Grant provenance only: world_id does not partition idempotency identity.
    world_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    -- {kudos:int,bops:int,cards:[card_id,...]}; monthly memories read Kudos totals.
    -- Retained for broader audit/replay intent; not a general replay engine today.
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json)),
    created_at TEXT NOT NULL,
    PRIMARY KEY (ledger_key, account_id),
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_reward_ledger_owner ON reward_ledger(account_id, world_id);
CREATE TABLE IF NOT EXISTS pack_purchases (
    -- Client purchase key, per account across worlds; independent of pack_opens keys.
    -- ShopService commits this claim with the Bops debit and sealed-pack grant.
    operation_id TEXT NOT NULL,
    account_id TEXT NOT NULL,
    pack_id TEXT NOT NULL,
    -- Reserved, currently []; contents are drawn at open time, not purchase time.
    results_json TEXT NOT NULL CHECK (json_valid(results_json)),
    created_at TEXT NOT NULL,
    PRIMARY KEY (account_id, operation_id),
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_pack_purchases_owner ON pack_purchases(account_id);
CREATE TABLE IF NOT EXISTS pack_opens (
    -- Client open key, per account across worlds; replay does not consume another pack.
    operation_id TEXT NOT NULL,
    account_id TEXT NOT NULL,
    pack_id TEXT NOT NULL,
    -- Ordered list of drawn card definition IDs, persisted with consumption/grants.
    -- Duplicate operations replay these results rather than drawing again.
    results_json TEXT NOT NULL CHECK (json_valid(results_json)),
    created_at TEXT NOT NULL,
    PRIMARY KEY (account_id, operation_id),
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_pack_opens_owner ON pack_opens(account_id);
CREATE TABLE IF NOT EXISTS task_progress (
    -- Identity is account/world/task; world_id identifies which world defined it.
    account_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    -- Display label of the defining world, denormalized so any world can render it.
    world_label TEXT NOT NULL DEFAULT '',
    -- Definition snapshot, denormalized so the shared journal spans all worlds.
    title TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    scope TEXT NOT NULL CHECK (scope IN ('personal', 'shared')),
    status TEXT NOT NULL CHECK (status IN ('active', 'completed')),
    -- Ordered [{step_id, progress}] entries reconciled against the task definition.
    steps_json TEXT NOT NULL CHECK (json_valid(steps_json)),
    -- Ordered [{step_id, title, trigger, amount, memory_tag}] definition snapshot.
    steps_meta_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(steps_meta_json)),
    -- {kudos:int, cards:[card_id,...]} definition snapshot for display.
    reward_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(reward_json)),
    -- Task-level memory tags snapshot.
    memory_tags_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(memory_tags_json)),
    repeatable INTEGER NOT NULL DEFAULT 0 CHECK (repeatable IN (0, 1)),
    reset_policy TEXT,
    started_at TEXT NOT NULL,
    -- NULL while active; completed repeatable tasks reset by definition reset policy.
    completed_at TEXT,
    -- Definition revision mismatch resets stale progress; daily resets use game timezone.
    definition_revision INTEGER NOT NULL DEFAULT 0,
    -- Reward ledger key, e.g. task:<id> or a game-day-qualified repeat key.
    reward_operation_id TEXT,
    -- World ID for shared tasks, NULL for personal; not a second account owner.
    shared_owner_id TEXT,
    PRIMARY KEY (account_id, world_id, task_id),
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_task_progress_owner ON task_progress(account_id, world_id);
CREATE TABLE IF NOT EXISTS memories (
    memory_id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    -- Display name captured at write time, not a live account-name lookup.
    author TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK (source_type IN ('game', 'manual')),
    text TEXT NOT NULL,
    -- JSON tag list, including task:<id> for task-generated journal entries.
    tags_json TEXT NOT NULL CHECK (json_valid(tags_json)),
    task_id TEXT,
    created_at TEXT NOT NULL,
    -- Game memories are immutable; only owner-authored manual memories may be edited.
    editable INTEGER NOT NULL DEFAULT 0 CHECK (editable IN (0, 1)),
    -- Display label of the world that captured it, for the cross-world journal.
    world_label TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_memories_owner ON memories(account_id, world_id, created_at);
CREATE INDEX IF NOT EXISTS idx_memories_task ON memories(account_id, task_id);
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
CREATE TABLE IF NOT EXISTS vibes (
    world_id TEXT NOT NULL,
    source_peep_id TEXT NOT NULL,
    target_peep_id TEXT NOT NULL,
    value INTEGER NOT NULL CHECK (value BETWEEN -100 AND 100),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (world_id, source_peep_id, target_peep_id)
);
CREATE INDEX IF NOT EXISTS idx_vibes_target ON vibes(world_id, target_peep_id);
-- dynamic_card_defs stores override-only dynamic card definitions minted at
-- runtime (custom label/description/rarity over an authored base card's art).
-- Definitions live in the shared profile database so every world process can
-- resolve the same dynamic card id; stacks stay in profile_card_stacks/room_cards.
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
"""

# Phone inbox rows live in the shared profile database so the phone follows the
# player across worlds; the fresh-database script gains the v13 table in place.
_PROFILE_SCHEMA_SQL = _PROFILE_SCHEMA_SQL.replace(
    "PRAGMA user_version = 12;",
    PHONE_MESSAGES_FRESH_SQL + "\nPRAGMA user_version = 14;",
)
_PROFILE_SCHEMA_SQL = _PROFILE_SCHEMA_SQL.replace(
    "PRAGMA user_version = 14;",
    "PRAGMA user_version = 15;",
)
# Encountered peeps (the journal sticker collection) follow the player across worlds.
_PROFILE_SCHEMA_SQL = _PROFILE_SCHEMA_SQL.replace(
    "PRAGMA user_version = 15;",
    ENCOUNTERED_PEEPS_FRESH_SQL + "\nPRAGMA user_version = 16;",
)
# Vibes involving a player are global (world_id = '') with "<world>:<peep>" NPC ids.
_PROFILE_SCHEMA_SQL = _PROFILE_SCHEMA_SQL.replace(
    "PRAGMA user_version = 16;",
    "PRAGMA user_version = 17;",
)
# v18 only repairs encountered_peeps rows written by early v16 builds; fresh
# databases already create the current shape.
_PROFILE_SCHEMA_SQL = _PROFILE_SCHEMA_SQL.replace(
    "PRAGMA user_version = 17;",
    "PRAGMA user_version = 18;",
)
# v19 promotes health/cleanliness and last_instance_id into columns and drops
# the reserved compatibility blobs; fresh databases already create that shape.
_PROFILE_SCHEMA_SQL = _PROFILE_SCHEMA_SQL.replace(
    "PRAGMA user_version = 18;",
    "PRAGMA user_version = 19;",
)
# v20 enables cross-world travel for existing profiles and retires the map card.
_PROFILE_SCHEMA_SQL = _PROFILE_SCHEMA_SQL.replace(
    "PRAGMA user_version = 19;",
    "PRAGMA user_version = 20;",
)

_WORLD_SCHEMA_SQL = """
BEGIN;
CREATE TABLE IF NOT EXISTS room_cards (
    -- Player drops use room:<uuid> command targets.
    -- No seed ledger: restart safety comes from room_states.initialized.
    stack_id TEXT PRIMARY KEY,
    room_id TEXT NOT NULL,
    card_def_id TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    -- Board position [x,y,z]: x/y floor percentages, z elevation; YAML pos or drop input.
    position_json TEXT NOT NULL CHECK (json_valid(position_json)),
    scope TEXT NOT NULL DEFAULT 'room',
    -- Pinned room stacks reject pickup (distinct from inventory drop/merge pinning).
    pinned INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1)),
    -- Snapshot order is creation time then stack ID.
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    placed_by_account_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_room_cards_room_id ON room_cards(room_id);
CREATE INDEX IF NOT EXISTS idx_room_cards_order ON room_cards(room_id, created_at, stack_id);
-- door_json: classroom: rooms store {style:{...},locked:bool,grade:int}; ordinary rooms keep {}.
-- idx_room_states_player_owner limits purchased rooms to one per account in this world DB.
-- initialized: missing/0 makes initialize_world() replace all cards AND reseed YAML props;
-- 1 preserves player drops/layout across restarts and YAML edits.
-- reset_room_cards() clears all stacks (including drops), sets 1, leaves layout alone.
-- Authored templates are skipped until materialized as live rooms.
-- owner_account_id is world-local authority; grants/revokes update the profile mirror.
-- props_json is an editable prop-instance list; default {} falls back to YAML.
-- environment_json is an object of visual/gameplay overrides, separate from that list.
-- layout_revision is the compare-and-swap revision; environment writers also use it.
CREATE TABLE IF NOT EXISTS room_states (
    room_id TEXT PRIMARY KEY,
    initialized INTEGER NOT NULL DEFAULT 0 CHECK (initialized IN (0, 1)),
    owner_account_id TEXT,
    props_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(props_json)),
    environment_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(environment_json)),
    layout_revision INTEGER NOT NULL DEFAULT 0 CHECK (layout_revision >= 0),
    door_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(door_json))
);
CREATE TABLE IF NOT EXISTS behavior_state (
    -- Trusted peep/prop script instance identity, scoped to this world database.
    namespace TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    -- Script-managed JSON persisted by BehaviorDispatcher inside the intent transaction.
    state_json TEXT NOT NULL CHECK (json_valid(state_json)),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (namespace, instance_id)
);
CREATE TABLE IF NOT EXISTS world_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS activity_records (
    account_id TEXT NOT NULL,
    activity_kind TEXT NOT NULL,
    best_seconds REAL NOT NULL CHECK (best_seconds >= 0),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (account_id, activity_kind)
);
CREATE INDEX IF NOT EXISTS idx_activity_records_kind ON activity_records(activity_kind);
CREATE TABLE IF NOT EXISTS npc_peep_states (
    peep_id TEXT PRIMARY KEY,
    -- Persisted location overrides the authored spawn room after an NPC moves.
    room_id TEXT NOT NULL,
    -- Reserved per-NPC stats/buffs/memories objects; currently left at empty defaults.
    counters_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(counters_json)),
    buffs_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(buffs_json)),
    memories_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(memories_json)),
    updated_at TEXT NOT NULL
);
-- prop_surfaces stores user-authored sign text and whiteboard drawings apart
-- from props_json so every room visitor can edit them without layout ownership.
-- revision increments on every save; clients apply the newest revision.
CREATE TABLE IF NOT EXISTS prop_surfaces (
    room_id TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('sign', 'whiteboard')),
    content_json TEXT NOT NULL CHECK (json_valid(content_json)),
    revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
    updated_by_account_id TEXT,
    updated_at TEXT NOT NULL,
    locked INTEGER NOT NULL DEFAULT 0 CHECK (locked IN (0, 1)),
    locked_by_account_id TEXT,
    locked_at TEXT,
    PRIMARY KEY (room_id, instance_id)
);
CREATE INDEX IF NOT EXISTS idx_prop_surfaces_room ON prop_surfaces(room_id);
CREATE TABLE IF NOT EXISTS vibes (
    world_id TEXT NOT NULL,
    source_peep_id TEXT NOT NULL,
    target_peep_id TEXT NOT NULL,
    value INTEGER NOT NULL CHECK (value BETWEEN -100 AND 100),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (world_id, source_peep_id, target_peep_id)
);
CREATE INDEX IF NOT EXISTS idx_vibes_target ON vibes(world_id, target_peep_id);
-- container_cards holds shared per-container card storage: deposits move cards
-- out of inventory into (room_id, instance_id) stacks; the Open action reads
-- them back. One row per card per container; quantity accumulates on deposit.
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
PRAGMA user_version = 20;
COMMIT;
"""

_PROFILE_TABLES = frozenset(
    {
        "accounts",
        "sessions",
        "profile_card_stacks",
        "user_profiles",
        "reward_ledger",
        "pack_purchases",
        "pack_opens",
        "task_progress",
        "memories",
        "audit_log",
        "vibes",
        "dynamic_card_defs",
        "phone_messages",
        "encountered_peeps",
    }
)

_WORLD_TABLES = frozenset(
    {
        "room_cards",
        "room_states",
        "behavior_state",
        "world_meta",
        "activity_records",
        "npc_peep_states",
        "prop_surfaces",
        "vibes",
        "container_cards",
    }
)
