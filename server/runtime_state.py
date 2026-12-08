"""Application runtime state and service-graph construction."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, fields
import time

from server.accounts import AccountService
from server.behaviors.activity_ticker import ActivityTicker
from server.behaviors.dispatcher import BehaviorDispatcher
from server.behaviors.loader import BehaviorLoader
from server.behaviors.ticker import RoomTicker
from server.broadcast import broadcast_room_event as _broadcast_room_event
from server.broadcast import deliver_behavior_result as _deliver_behavior_result
from server.commands.core import build_registry
from server.commands.registry import CommandRegistry
from server.config import AppConfig
from server.connections import ConnectionRegistry
from server.content.bundle import WorldBundle, load_world_bundle
from server.content.cards import CardCatalog
from server.content.gameplay import GameplayContent
from server.content.worlds import WorldDefinition
from server.events import PendingRoomBroadcast
from server.instance_policy import InstancePolicyStore
from server.mods import LoadedMods
from server.profiles import ProfileRepository
from server.security import RateLimiter
from server.services.actions import ActionsService
from server.services.activities import ActivityService
from server.services.activity_results import ActivityResultService
from server.services.audit import AuditService
from server.services.card_database import CardDatabaseService
from server.services.cards import CardService
from server.services.containers import ContainerService
from server.services.crafting import CraftingService
from server.services.cross_world import CrossWorldService
from server.services.cutscenes import CutsceneService
from server.services.dialogs import DialogService
from server.services.dispensers import DispenserService
from server.services.dynamic_cards import DynamicCardDrops
from server.services.environment import EnvironmentService
from server.services.friends import FriendsService
from server.services.guest_invites import GuestInviteService
from server.services.inventory import InventoryService
from server.services.lighting import LightingService
from server.services.memories import MemoryService
from server.services.ownership import OwnershipService
from server.services.peep_collection import PeepCollectionService
from server.services.phone_messages import PhoneMessageService
from server.services.powers import PowersService
from server.services.pricing import CardPricingService
from server.services.progression import ProgressionService
from server.services.prop_editor import PropEditorService
from server.services.prop_runtime import PropRuntimeState
from server.services.prop_shop import PropShopService
from server.services.prop_surfaces import PropSurfaceService
from server.services.room_layout import RoomLayoutService
from server.services.rooms import RoomService
from server.services.shop import ShopService
from server.services.stats import StatsService
from server.services.tasks import TaskService
from server.services.titles import TitleService
from server.services.vibes import VibesService
from server.services.whiteboard_images import WhiteboardImageStore
from server.services.world_editor import WorldEditorService
from server.state.migrations import DatabaseHub
from server.state.npc_peep_states import NpcPeepStateRepository
from server.state.world_state import WorldStateRepository


@dataclass(slots=True)
class RuntimeState:
    """Shared application runtime state."""

    config: AppConfig
    hub: DatabaseHub
    catalog: CardCatalog
    content: GameplayContent
    world: WorldDefinition
    profiles: ProfileRepository
    world_state: WorldStateRepository
    peep_states: NpcPeepStateRepository
    accounts: AccountService
    cards: CardService
    activities: ActivityService
    activity_results: ActivityResultService
    cutscenes: CutsceneService
    connections: ConnectionRegistry
    rooms: RoomService
    registry: CommandRegistry
    stats: StatsService
    inventory: InventoryService
    progression: ProgressionService
    actions: ActionsService
    friends: FriendsService
    guest_invites: GuestInviteService
    phone_messages: PhoneMessageService
    peep_collection: PeepCollectionService
    shop: ShopService
    prop_shop: PropShopService
    surfaces: PropSurfaceService
    pricing: CardPricingService
    dialogs: DialogService
    tasks: TaskService
    titles: TitleService
    memories: MemoryService
    powers: PowersService
    audit: AuditService
    ownership: OwnershipService
    environment: EnvironmentService
    layout: RoomLayoutService
    prop_runtime: PropRuntimeState
    lighting: LightingService
    cross_world: CrossWorldService
    mods: dict[str, object]
    mod_definitions: tuple[ModDefinition, ...]
    dispensers: DispenserService
    crafting: CraftingService
    containers: ContainerService
    behaviors: BehaviorDispatcher
    ticker: RoomTicker
    vibes: VibesService
    card_drops: DynamicCardDrops
    started_at: float = field(default_factory=time.time)
    profile_revision: int = 0
    loaded_mods: object | None = None
    mutation_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    activity_ticker: ActivityTicker | None = None
    guest_invite_create_limiter: RateLimiter = field(default_factory=RateLimiter)
    guest_invite_redeem_limiter: RateLimiter = field(default_factory=RateLimiter)
    rtc_signal_limiter: RateLimiter = field(default_factory=RateLimiter)

    def start_mod_runtimes(self) -> None:
        """Start optional background work contributed by loaded mods."""

        for state in self.mods.values():
            start = getattr(state, "start", None)
            if callable(start):
                start()

    def stop_mod_runtimes(self) -> None:
        """Stop optional background work before replacing or closing the runtime."""

        for state in self.mods.values():
            stop = getattr(state, "stop", None)
            if callable(stop):
                stop()

    def start_tickers(self) -> None:
        """Start room + activity tickers; activity ticker is optional in tests."""

        self.ticker.start()
        if self.activity_ticker is not None:
            self.activity_ticker.start()

    def stop_tickers(self) -> None:
        """Stop room + activity tickers."""

        if self.activity_ticker is not None:
            self.activity_ticker.stop()
        self.ticker.stop()

    def editor_service(self) -> WorldEditorService:
        """Return a World Editor service bound to this runtime."""

        return WorldEditorService(
            self.config,
            self.hub,
            self.world_state,
            self.audit,
            self.loaded_mods,
        )

    def card_database_service(self) -> CardDatabaseService:
        """Return a Card Database service bound to the active world."""

        return CardDatabaseService(
            self.catalog,
            self.world.recipes,
            self.world.id,
            self.world.root_path,
        )

    def prop_editor_service(self) -> PropEditorService:
        """Return a Prop Editor service bound to this runtime."""

        return PropEditorService(
            self.config,
            self.loaded_mods,
            self.audit,
            card_ids=set(self.catalog.cards),
        )

    async def set_prop_active_effect(self, room_id: str, prop_instance_id: str, set_name: str) -> None:
        """Switch a prop's active effect set and broadcast it to the room."""

        event = self.rooms.set_prop_active_effect(room_id, prop_instance_id, set_name)
        await _broadcast_room_event(self, room_id=room_id, event=event)

    async def set_prop_state(self, room_id: str, prop_instance_id: str, state_name: str) -> None:
        """Switch a prop's active mesh state and broadcast it to the room."""

        event = self.rooms.set_prop_state(room_id, prop_instance_id, state_name)
        await _broadcast_room_event(self, room_id=room_id, event=event)

    async def reload_world(self) -> None:
        """Swap in the published world without rewriting unrelated live state.

        Publishing already removed rows orphaned by deleted rooms and seeded new
        rooms. This only rebuilds the service graph and broadcasts a reload so
        connected clients refresh their snapshots. The running process is mutated
        in place so existing websocket handlers keep the same RuntimeState.
        """

        async with self.mutation_lock:
            await self._apply_world_reload()

    async def _apply_world_reload(self) -> None:
        """Rebuild the service graph and broadcast a reload.

        Callers must already hold ``mutation_lock`` so a publish and its reload
        are applied as one serialized critical section.
        """

        old_world = self.world
        bundle = load_world_bundle(self.config, self.loaded_mods, self.config.world_path)
        self.stop_mod_runtimes()
        self.stop_tickers()
        rebuilt = _build_runtime(
            self.config,
            hub=self.hub,
            loaded_mods=self.loaded_mods,
            bundle=bundle,
            connections=self.connections,
            profiles=self.profiles,
            world_state=self.world_state,
        )
        for runtime_field in fields(RuntimeState):
            if runtime_field.name in {
                "config",
                "hub",
                "profiles",
                "world_state",
                "connections",
                "guest_invites",
                "mutation_lock",
            }:
                continue
            setattr(self, runtime_field.name, getattr(rebuilt, runtime_field.name))
        self.guest_invites.rebind(rebuilt.world, rebuilt.rooms)
        self.start_tickers()
        self.start_mod_runtimes()
        await self._broadcast_world_reloaded(old_world)

    async def _broadcast_world_reloaded(self, old_world: WorldDefinition) -> None:
        event = {
            "type": "world.reloaded",
            "world_id": self.world.id,
            "revision": self.world_state.read_world_meta("published_revision"),
        }
        for room_id in set(old_world.rooms) | set(self.world.rooms):
            await _broadcast_room_event(self, room_id=room_id, event=event)



def _build_runtime(
    config: AppConfig,
    *,
    hub: DatabaseHub,
    loaded_mods: LoadedMods,
    bundle: WorldBundle | None = None,
    connections: ConnectionRegistry | None = None,
    profiles: ProfileRepository | None = None,
    world_state: WorldStateRepository | None = None,
    initialize: bool = True,
) -> RuntimeState:
    """Build the full runtime service graph for an already-open hub."""

    if bundle is None:
        bundle = load_world_bundle(config, loaded_mods, config.world_path)
    catalog = bundle.catalog
    content = bundle.content
    world = bundle.world
    options = config.gameplay_options
    mods = loaded_mods
    policy_store = InstancePolicyStore(
        config.instance_policy_path or (config.users_path / "instance-policy.json"),
        fallback_invitation=config.new_account_passphrase,
    )
    profiles = profiles or ProfileRepository(hub, policy_store=policy_store)
    if getattr(profiles, "_policy_store", None) is None:
        profiles._policy_store = policy_store
    world_state = world_state or WorldStateRepository(hub)
    accounts = AccountService(
        config, profiles, world.id, world.entry_room_id, policy_store=policy_store
    )
    activities = ActivityService(config)
    connections = connections or ConnectionRegistry()
    equipped_caps = {level: definition.max_equipped for level, definition in content.levels.levels.items()}
    pricing = CardPricingService(hub, profiles, catalog, content, world.id)
    environment = EnvironmentService(hub, world, world_state)
    cards = CardService(hub, profiles, world_state, catalog, world.id, equipped_caps, pricing, environment)
    memories = MemoryService(
        hub,
        profiles,
        world.id,
        config.timezone,
        world_label=world.label,
    )
    cutscenes = CutsceneService(
        config, world=lambda: world, profiles=profiles, cards=cards,
        valid_stickers=frozenset(accounts.list_stickers()),
    )
    stats = StatsService(hub, profiles, catalog, content, world.id, options=options)
    inventory = InventoryService(hub, profiles, stats, catalog, content.levels, world.id)
    progression = ProgressionService(hub, profiles, stats, catalog, content, world.id)
    titles = TitleService(hub, profiles, content)
    tasks = TaskService(
        hub,
        profiles,
        stats,
        progression,
        content,
        world.id,
        world.tasks,
        config.timezone,
        memories=memories,
        cutscenes=cutscenes,
        world_label=world.label,
    )
    activity_results = ActivityResultService(
        hub, profiles, stats, progression, tasks, world.id, world.activities
    )
    actions = ActionsService(
        hub, profiles, stats, catalog, world.id, environment=environment, options=options
    )
    shop = ShopService(hub, profiles, catalog, content, world.id)
    prop_shop = PropShopService(hub, profiles, world)
    whiteboard_images = WhiteboardImageStore(config.whiteboard_images_path)
    surfaces = PropSurfaceService(hub, whiteboard_images)
    audit = AuditService(hub, world.id)
    powers = PowersService(hub, profiles, world, config.bootstrap_admins, audit)
    ownership = OwnershipService(hub, profiles, world_state, world, has_power=powers.has_power)
    prop_runtime = PropRuntimeState()
    lighting = LightingService(world)
    layout = RoomLayoutService(
        hub, world, world_state, ownership, environment, prop_shop, prop_runtime, surfaces
    )
    dispensers = DispenserService(hub, profiles, catalog, world, equipped_caps=equipped_caps, environment=environment, layout=layout)
    containers = ContainerService(hub, profiles, world_state, catalog, cards, world, equipped_caps=equipped_caps, environment=environment, layout=layout)
    crafting = CraftingService(hub, profiles, inventory, stats, catalog, content, world, world.recipes, environment=environment, layout=layout)
    registry = build_registry()
    for spec in mods.command_specs():
        registry.register(
            spec["name"],
            spec["summary"],
            spec["handler"],
            usage=spec["usage"],
            power=spec["power"],
            help=spec["help"],
            toast=spec["toast"],
            log=spec["log"],
        )
    peep_states = NpcPeepStateRepository(hub, world)
    card_drops = DynamicCardDrops(
        hub=hub,
        profiles=profiles,
        world_state=world_state,
        cards=cards,
        catalog=catalog,
        options=options,
    )
    vibes = VibesService(
        hub=hub,
        world=world,
        stats=stats,
        peep_states=peep_states,
        connections=connections,
        card_drops=card_drops,
        options=options,
    )
    friends = FriendsService(hub, profiles, is_online=connections.is_online, vibes=vibes)
    phone_messages = PhoneMessageService(hub, profiles)
    peep_collection = PeepCollectionService(
        hub=hub,
        profiles=profiles,
        progression=progression,
        world=world,
        stickers_root=config.custom_stickers_path,
        vibes=vibes,
    )
    cross_world = CrossWorldService(
        config=config,
        hub=hub,
        profiles=profiles,
        world_id=world.id,
        powers=powers,
    )
    rooms = RoomService(
        hub=hub,
        profiles=profiles,
        world_state=world_state,
        connections=connections,
        card_service=cards,
        activities=activities,
        world=world,
        stats=stats,
        command_verbs=frozenset(f".{spec.name}" for spec in registry.list()),
        environment=environment,
        layout=layout,
        ownership=ownership,
        prop_runtime=prop_runtime,
        peep_states=peep_states,
        lighting=lighting,
        surfaces=surfaces,
        powers=powers,
        vibes=vibes,
        options=options,
    )
    peep_states.set_room_change_listener(rooms.sprites.forget_npc)
    guest_invites = GuestInviteService(
        config,
        hub,
        profiles,
        accounts,
        connections,
        rooms,
        world,
    )
    dialogs = DialogService(
        hub=hub,
        profiles=profiles,
        stats=stats,
        catalog=catalog,
        progression=progression,
        world=world,
        tasks=tasks,
        peep_states=peep_states,
        vibes=vibes,
    )
    behavior_loader = BehaviorLoader()
    scripts = behavior_loader.load_world(world)
    behaviors = BehaviorDispatcher(
        hub=hub,
        profiles=profiles,
        stats=stats,
        progression=progression,
        activities=activities,
        cutscenes=cutscenes,
        catalog=catalog,
        dialogs=dialogs,
        connections=connections,
        scripts=scripts,
        world=world,
        tasks=tasks,
        environment=environment,
        peep_states=peep_states,
        world_state=world_state,
        prop_runtime=prop_runtime,
        sprites=rooms.sprites,
        equipped_caps=equipped_caps,
        loader=behavior_loader,
        powers=powers,
        vibes=vibes,
    )
    dialogs.attach_dispatcher(behaviors)
    rooms.attach_dispatcher(behaviors)
    rooms.attach_dialogs(dialogs)
    rooms.attach_titles(titles)
    tasks.attach_titles(titles)
    runtime_holder: dict[str, RuntimeState] = {}

    async def _deliver_tick_result(result: object) -> None:
        runtime = runtime_holder.get("runtime")
        if runtime is not None:
            await _deliver_behavior_result(runtime, result)

    ticker = RoomTicker(
        dispatcher=behaviors,
        world=world,
        connections=connections,
        environment=environment,
        on_result=_deliver_tick_result,
        interval=config.tick_seconds,
    )
    activity_ticker = ActivityTicker(
        dispatcher=behaviors,
        world=world,
        connections=connections,
        activities=activities,
        on_result=_deliver_tick_result,
    )
    runtime = RuntimeState(
        config=config,
        hub=hub,
        catalog=catalog,
        content=content,
        world=world,
        profiles=profiles,
        world_state=world_state,
        peep_states=peep_states,
        accounts=accounts,
        cards=cards,
        activities=activities,
        activity_results=activity_results,
        cutscenes=cutscenes,
        connections=connections,
        rooms=rooms,
        registry=registry,
        stats=stats,
        inventory=inventory,
        progression=progression,
        actions=actions,
        friends=friends,
        guest_invites=guest_invites,
        phone_messages=phone_messages,
        peep_collection=peep_collection,
        shop=shop,
        prop_shop=prop_shop,
        surfaces=surfaces,
        pricing=pricing,
        dialogs=dialogs,
        tasks=tasks,
        titles=titles,
        memories=memories,
        powers=powers,
        audit=audit,
        ownership=ownership,
        environment=environment,
        layout=layout,
        prop_runtime=prop_runtime,
        lighting=lighting,
        cross_world=cross_world,
        mods={},
        mod_definitions=mods.definitions,
        dispensers=dispensers,
        crafting=crafting,
        containers=containers,
        behaviors=behaviors,
        ticker=ticker,
        activity_ticker=activity_ticker,
        vibes=vibes,
        card_drops=card_drops,
        loaded_mods=loaded_mods,
    )
    for mod_id, factory in mods.state_factories():
        runtime.mods[mod_id] = factory(runtime)
    for state in runtime.mods.values():
        prepare = getattr(state, "prepare", None)
        if prepare is not None:
            prepare()
    if initialize:
        world_state.initialize_world(world)
    rooms.attach_mod_states(runtime.mods.values())
    for state in runtime.mods.values():
        tick_hook = getattr(state, "on_room_tick", None)
        if callable(tick_hook):
            ticker.add_tick_hook(tick_hook)

    def _lighting_cycle_tick(room_id: str) -> list[PendingRoomBroadcast]:
        del room_id
        changed = lighting.poll_cycle_change()
        if not changed:
            return []
        return [
            PendingRoomBroadcast(
                room_id=changed_room,
                event={"type": "room.refresh", "room_id": changed_room},
            )
            for changed_room in changed
        ]

    ticker.add_tick_hook(_lighting_cycle_tick)
    ticker.add_tick_hook(vibes.on_room_tick)
    runtime_holder["runtime"] = runtime
    return runtime
