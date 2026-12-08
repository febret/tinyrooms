import { editorReducer } from "./editing/edit-reducer.js";
import { annotateRoom } from "./eligibility.js";
import { dismissInvalidSelection, inspectCardState, inventoryTabState, openInventoryState } from "./inventory-state.js";
import { withBase } from "./base-path.js";
import { MACRO_PAGES, normalizeMacros } from "./macros.js";
import {
  assetOrEmpty,
  clone,
  applyActivityDelta,
  initialPhoneMessages,
  mergeLayoutProps,
  mergePhoneMessages,
  normalizeActivity,
  normalizeActivityState,
  normalizeActivityDelta,
  normalizeCardDefinition,
  normalizeChatEntry,
  normalizeContainer,
  normalizeCounters,
  normalizeDialog,
  normalizeEnvironment,
  normalizeInventoryStack,
  normalizeJournal,
  normalizeMultiverseWorlds,
  normalizeNpc,
  normalizeOccupant,
  normalizePack,
  normalizeRoom,
  normalizeRoomCard,
  normalizeSurface,
  normalizeTasks,
  normalizeUser,
} from "./normalize.js";
import {
  saveBubbleTimeout,
  savedBubbleTimeout,
  savedInventoryCompact,
  saveInventoryCompact,
  savedOutlineActiveProps,
  saveOutlineActiveProps,
  savedPhoneMusicEnabled,
  savedPhoneTrack,
  savedSidebarSize,
  savedToolbarSize,
  saveSidebarSize,
  saveToolbarSize,
} from "./preferences.js";

import {
  REDUCED_MOTION,
  applyDialogPayload,
  applyNormalizedCountersToSelfOccupant,
  applyServerEvent,
  asSystemHistory,
  toastRecord,
} from "./state-events.js";

function initialMultiverse() {
  return { status: "idle", worlds: [], selectedId: "", travelingId: "", error: "" };
}

/** Keep the previous selection when it still exists; otherwise prefer the current world. */
function nextMultiverseSelection(previous, worlds) {
  if (previous && worlds.some(world => world.id === previous)) return previous;
  const current = worlds.find(world => world.current);
  return current?.id || worlds[0]?.id || "";
}

function mergeResultPayload(state, payload) {
  if (!payload) return state;
  let next = state;
  if (payload.user) {
    const user = normalizeUser(payload.user);
    next = { ...next, user, ui: { ...next.ui, actionLogVisible: Boolean(user?.showActivityLog) || next.ui.actionLogVisible } };
  }
  if (payload.counters) {
    const counters = normalizeCounters(payload.counters);
    if (counters && next.user) {
      next = {
        ...next,
        user: {
          ...next.user,
          counters,
          stats: counters.stats,
          statuses: counters.statuses,
          sharedEnergy: counters.energy,
        },
      };
      // Command results carry fresh counters without a counter.updated
      // broadcast (e.g. skill slotting, level up), so patch the self occupant
      // too; otherwise the wellbeing button lags behind the identity card.
      if (next.room) {
        next = {
          ...next,
          room: applyNormalizedCountersToSelfOccupant(next.room, next.user.id, counters),
        };
      }
    }
  }
  if (Array.isArray(payload.pinned_peeps)) {
    next = { ...next, user: next.user ? { ...next.user, pinnedPeeps: [...payload.pinned_peeps] } : next.user };
  }
  if (Array.isArray(payload.packs)) {
    next = {
      ...next,
          user: next.user
        ? { ...next.user, packs: payload.packs.map(normalizePack) }
        : next.user,
    };
  }
  if (payload.tasks) {
    next = { ...next, user: next.user ? { ...next.user, tasks: normalizeTasks(payload.tasks) } : next.user };
  }
  if (payload.journal) {
    next = { ...next, user: next.user ? { ...next.user, journal: normalizeJournal(payload.journal) } : next.user };
  }
  if (payload.phone_messages) {
    const inbox = mergePhoneMessages(next.ui.phoneMessages, payload.phone_messages);
    const user = next.user && typeof payload.phone_messages.unread === "number"
      ? { ...next.user, phoneUnread: payload.phone_messages.unread }
      : next.user;
    next = { ...next, user, ui: { ...next.ui, phoneMessages: inbox } };
  }
  if (Array.isArray(payload.commands)) {
    next = {
      ...next,
      commandCatalog: payload.commands.map(item => {
        const name = String(item.name || "");
        return {
          name: name.startsWith(".") || name.startsWith("\\") ? name : `.${name}`,
          summary: String(item.summary || ""),
          usage: String(item.usage || ""),
          power: item.power ? String(item.power) : null,
          help: String(item.help || item.summary || ""),
        };
      }),
    };
  }
  if (Array.isArray(payload.inventory)) {
    const inventory = payload.inventory.map(normalizeInventoryStack);
    next = {
      ...next,
      user: next.user ? { ...next.user, inventory } : next.user,
      room: next.room ? { ...next.room, inventory } : next.room,
    };
  }
  if (typeof payload.show_activity_log === "boolean") {
    next = {
      ...next,
      user: next.user
        ? { ...next.user, showActivityLog: payload.show_activity_log }
        : next.user,
      ui: { ...next.ui, actionLogVisible: payload.show_activity_log },
    };
  }
  if (Array.isArray(payload.macros)) {
    next = {
      ...next,
      user: next.user ? { ...next.user, macros: normalizeMacros(payload.macros) } : next.user,
    };
  }
  if ("activity" in payload) {
    const activity = normalizeActivity(payload.activity);
    next = {
      ...next,
      user: next.user ? { ...next.user, activity } : next.user,
      activities: activity ? [activity] : [],
    };
  }
  if ("dialog" in payload) {
    next = applyDialogPayload(next, payload.dialog);
  }
  if (Array.isArray(payload.worlds)) {
    const worlds = normalizeMultiverseWorlds(payload.worlds);
    const travelingId = next.multiverse.travelingId && worlds.some(world => world.id === next.multiverse.travelingId)
      ? next.multiverse.travelingId
      : "";
    next = {
      ...next,
      multiverse: {
        ...next.multiverse,
        status: "ready",
        worlds,
        selectedId: nextMultiverseSelection(next.multiverse.selectedId, worlds),
        travelingId,
        error: "",
      },
    };
  }
  if (payload.entity) {
    next = { ...next, describedEntity: clone(payload.entity) };
  }
  if (payload.container) {
    next = { ...next, container: normalizeContainer(payload.container) };
  }
  return next;
}

function initialPhoneMusic() {
  const track = savedPhoneTrack();
  return {
    track,
    enabled: Boolean(track) && savedPhoneMusicEnabled(),
    mode: "suggestions",
    path: "",
    query: "",
    items: [],
    top: [],
    community: [],
    queue: [],
    queueIndex: 0,
    loading: false,
    error: "",
    loaded: false,
  };
}

function initialPhoneInvite() {
  return { loading: false, error: "", invite: null };
}

function createInitialState() {
  return {
    sessionChecked: false,
    loggedIn: false,
    csrfToken: "",
    auth: { mode: "login", busy: false, error: "" },
    transport: { connected: false, status: "idle", message: "" },
    user: null,
    room: null,
    stickers: [],
    activities: [],
    multiverse: initialMultiverse(),
    rtc: { iceServers: [] },
    selection: { kind: "none", id: "" },
    views: { auth: true, main: null, commandPalette: false, propId: null, skillStackId: null, skillPickerSlot: null },
    ui: { actionLogVisible: false, soundEnabled: true, outlineActiveProps: savedOutlineActiveProps(), bubbleTimeout: savedBubbleTimeout(), sidebarSize: savedSidebarSize(), toolbarSize: savedToolbarSize(), inventoryCompact: savedInventoryCompact(), fullscreen: false, audioEnabled: false, audioMuted: false, reducedMotion: REDUCED_MOTION, toasts: [], emoteMenuOpen: false, macroMenuOpen: false, macroPage: 0, macroEditing: false, roomPickerOpen: false, containerOpen: false, peepsVisible: true, journalTab: "Tasks", inventoryTab: "Items", idCardSide: "self", journalMonthOffset: 0, journalTagFilter: "", phoneApp: "apps", phoneFriendIndex: 0, phoneMessages: initialPhoneMessages(), phoneMusic: initialPhoneMusic(), phoneInvite: initialPhoneInvite(), targeting: null, dropTargeting: null, sellMode: false, titlesOpen: false },
    commandCatalog: [],
    describedEntity: null,
    container: null,
    editor: null,
  };
}

function reduce(state, action) {
  if (typeof action.type === "string" && action.type.startsWith("editor-")) {
    return editorReducer(state, action);
  }
  if (action.type === "session") {
    const user = normalizeUser(action.user);
    return {
      ...state,
      sessionChecked: true,
      loggedIn: Boolean(action.loggedIn),
      csrfToken: String(action.csrfToken || ""),
      user,
      room: action.loggedIn ? state.room : null,
      activities: user?.activity ? [user.activity] : [],
      multiverse: action.loggedIn ? state.multiverse : initialMultiverse(),
      ui: { ...state.ui, actionLogVisible: Boolean(user?.showActivityLog), soundEnabled: state.ui.soundEnabled, audioEnabled: false, audioMuted: false, phoneApp: action.loggedIn ? state.ui.phoneApp : "apps", phoneMusic: action.loggedIn ? state.ui.phoneMusic : { ...initialPhoneMusic(), enabled: false }, phoneInvite: action.loggedIn ? state.ui.phoneInvite : initialPhoneInvite(), dropTargeting: action.loggedIn ? state.ui.dropTargeting : null, macroMenuOpen: false, macroEditing: false },
      views: { auth: !action.loggedIn, main: null, commandPalette: false, skillStackId: null, skillPickerSlot: null },
      auth: { ...state.auth, busy: false, error: "" },
      selection: action.loggedIn ? state.selection : { kind: "none", id: "" },
      commandCatalog: action.loggedIn ? state.commandCatalog : [],
      describedEntity: null,
      editor: action.loggedIn ? state.editor : null,
    };
  }
  if (action.type === "bootstrap") {
    const user = normalizeUser(action.user);
    return {
      ...state,
      loggedIn: Boolean(user),
      user,
      activities: user?.activity ? [user.activity] : [],
      rtc: action.rtc ? { iceServers: Array.isArray(action.rtc.ice_servers) ? action.rtc.ice_servers : [] } : state.rtc,
      ui: { ...state.ui, actionLogVisible: Boolean(user?.showActivityLog) || state.ui.actionLogVisible },
      views: { ...state.views, auth: !user },
      auth: { ...state.auth, busy: false, error: "" },
    };
  }
  if (action.type === "auth-busy") return { ...state, auth: { ...state.auth, busy: action.busy, error: action.error || "" } };
  if (action.type === "auth-mode") return { ...state, auth: { ...state.auth, mode: action.mode, error: "" } };
  if (action.type === "transport") return { ...state, transport: { ...state.transport, ...action.transport } };
  if (action.type === "stickers") return { ...state, stickers: Array.isArray(action.stickers) ? [...action.stickers] : [] };
  if (action.type === "select") {
    if (!selectionIsEligible(state, action.selection)) return state;
    return { ...state, selection: action.selection, ui: { ...state.ui, targeting: null, dropTargeting: null } };
  }
  if (action.type === "start-drop") {
    if (state.room?.board?.type === "diorama") return state;
    const stack = findInventoryCard(state, action.stackId);
    if (!stack || stack.quantity < 1) return state;
    const requested = Number(action.quantity);
    const quantity = Number.isFinite(requested)
      ? Math.min(stack.quantity, Math.max(1, Math.trunc(requested)))
      : 1;
    return {
      ...state,
      selection: { kind: "inventory-card", id: stack.stackId },
      views: { ...state.views, main: null },
      ui: {
        ...state.ui,
        dropTargeting: { stackId: stack.stackId, quantity, label: stack.definition?.label || "card" },
        targeting: null,
        emoteMenuOpen: false,
        macroMenuOpen: false,
        macroEditing: false,
        roomPickerOpen: false,
        sellMode: false,
      },
    };
  }
  if (action.type === "cancel-drop") {
    const drop = state.ui.dropTargeting;
    const stack = findInventoryCard(state, drop?.stackId);
    const selection = stack && action.restoreSelection !== false
      ? { kind: "inventory-card", id: stack.stackId }
      : state.room ? { kind: "room", id: state.room.id } : state.selection;
    return { ...state, selection, ui: { ...state.ui, dropTargeting: null } };
  }
  if (action.type === "start-targeting") {
    const stack = findInventoryCard(state, action.stackId);
    if (!isTargetableStack(stack)) return state;
    return {
      ...state,
      selection: { kind: "inventory-card", id: stack.stackId },
      views: { ...state.views, main: null },
      ui: { ...state.ui, targeting: { stackId: stack.stackId, label: stack.definition.label }, dropTargeting: null, emoteMenuOpen: false, macroMenuOpen: false, macroEditing: false },
    };
  }
  if (action.type === "open-view") {
    if (action.view === "prop-details" && !selectionIsEligible(state, { kind: "prop", id: action.propId })) return state;
    const idSide = { self: "self", skills: "skills" }[action.view];
    const view = idSide ? "id" : action.view;
    let selection = view === "prop-details" ? { kind: "prop", id: action.propId } : { kind: "core", id: view };
    if (view === "multiverse") {
      selection = state.room ? { kind: "room", id: state.room.id } : { kind: "none", id: "" };
    }
    let inventoryTab = state.ui.inventoryTab;
    if (view === "inventory") {
      const next = openInventoryState(state);
      selection = next.selection;
      inventoryTab = next.tab;
    }
    return {
      ...state,
      selection,
      views: {
        ...state.views,
        main: view,
        propId: action.view === "prop-details" ? action.propId || null : null,
        skillStackId: action.view === "skills" ? action.stackId || null : null,
        skillPickerSlot: null,
      },
      ui: { ...state.ui, idCardSide: idSide || state.ui.idCardSide, inventoryTab, phoneApp: view === "phone" ? "apps" : state.ui.phoneApp, phoneMessages: view === "phone" ? { ...state.ui.phoneMessages, threadKey: null, picking: false } : state.ui.phoneMessages, targeting: null, dropTargeting: null, sellMode: false, emoteMenuOpen: false, macroMenuOpen: false, macroEditing: false, roomPickerOpen: false },
    };
  }
  if (action.type === "id-flip") {
    const side = state.ui.idCardSide === "skills" ? "self" : "skills";
    return { ...state, ui: { ...state.ui, idCardSide: side } };
  }
  if (action.type === "close-view") return { ...state, selection: state.room ? { kind: "room", id: state.room.id } : state.selection, views: { ...state.views, main: null, skillStackId: null, skillPickerSlot: null }, ui: { ...state.ui, phoneApp: "apps", phoneMessages: { ...state.ui.phoneMessages, threadKey: null, picking: false }, targeting: null, dropTargeting: null, sellMode: false, emoteMenuOpen: false, macroMenuOpen: false, macroEditing: false, roomPickerOpen: false }, multiverse: { ...state.multiverse, travelingId: "" } };
  if (action.type === "multiverse-loading") {
    return { ...state, multiverse: { ...state.multiverse, status: "loading", error: "" } };
  }
  if (action.type === "multiverse-error") {
    return {
      ...state,
      multiverse: {
        ...state.multiverse,
        status: "error",
        travelingId: "",
        error: String(action.message || action.error || "The Multiverse could not be reached."),
      },
    };
  }
  if (action.type === "multiverse-select") {
    const id = String(action.id || "");
    if (!id || !state.multiverse.worlds.some(world => world.id === id)) return state;
    if (state.multiverse.selectedId === id) return state;
    return { ...state, multiverse: { ...state.multiverse, selectedId: id } };
  }
  if (action.type === "multiverse-traveling") {
    const id = String(action.id || "");
    if (!id) return state;
    return { ...state, multiverse: { ...state.multiverse, travelingId: id, error: "" } };
  }
  if (action.type === "multiverse-travel-failed") {
    return {
      ...state,
      multiverse: {
        ...state.multiverse,
        travelingId: "",
        status: state.multiverse.worlds.length ? state.multiverse.status : "error",
        error: String(action.message || action.error || "That portal did not open."),
      },
    };
  }
  if (action.type === "multiverse-reset") return { ...state, multiverse: initialMultiverse() };
  if (action.type === "toggle-room-picker") return { ...state, views: { ...state.views, skillPickerSlot: null }, ui: { ...state.ui, roomPickerOpen: !state.ui.roomPickerOpen, emoteMenuOpen: false, macroMenuOpen: false, macroEditing: false } };
  if (action.type === "close-room-picker") return { ...state, views: { ...state.views, skillPickerSlot: null }, ui: { ...state.ui, roomPickerOpen: false } };
  if (action.type === "open-container") {
    const container = normalizeContainer(action.container);
    if (!container) return state;
    return { ...state, container, ui: { ...state.ui, containerOpen: true } };
  }
  if (action.type === "close-container") {
    const selection = state.selection?.kind === "container-card" && state.room
      ? { kind: "room", id: state.room.id }
      : state.selection;
    return { ...state, selection, container: null, ui: { ...state.ui, containerOpen: false } };
  }
  if (action.type === "phone-app") return { ...state, selection: { kind: "core", id: "phone" }, views: { ...state.views, main: "phone" }, ui: { ...state.ui, phoneApp: action.app || "apps", phoneFriendIndex: 0, phoneMessages: { ...state.ui.phoneMessages, threadKey: null, picking: false }, emoteMenuOpen: false, macroMenuOpen: false, macroEditing: false, roomPickerOpen: false, dropTargeting: null } };
  if (action.type === "phone-home") return { ...state, ui: { ...state.ui, phoneApp: "apps", phoneMessages: { ...state.ui.phoneMessages, threadKey: null, picking: false } } };
  if (action.type === "guest-invite-loading") return { ...state, ui: { ...state.ui, phoneInvite: { ...(state.ui.phoneInvite || initialPhoneInvite()), loading: true, error: "" } } };
  if (action.type === "guest-invite-loaded") return { ...state, ui: { ...state.ui, phoneInvite: { loading: false, error: "", invite: action.invite || null } } };
  if (action.type === "guest-invite-error") return { ...state, ui: { ...state.ui, phoneInvite: { ...(state.ui.phoneInvite || initialPhoneInvite()), loading: false, error: String(action.error || "The invite could not be created.") } } };
  if (action.type === "phone-messages-select") return { ...state, ui: { ...state.ui, phoneMessages: { ...state.ui.phoneMessages, threadKey: String(action.threadKey || ""), picking: false, messages: [] } } };
  if (action.type === "phone-messages-new") return { ...state, ui: { ...state.ui, phoneMessages: { ...state.ui.phoneMessages, threadKey: null, picking: true } } };
  if (action.type === "phone-messages-back") return { ...state, ui: { ...state.ui, phoneMessages: { ...state.ui.phoneMessages, threadKey: null, picking: false } } };
  if (action.type === "phone-friend-step") {
    const count = (state.user?.friends?.friends || []).length;
    if (!count) return state;
    const current = Number(state.ui.phoneFriendIndex || 0);
    const next = (current + Number(action.delta || 0) + count * 1000) % count;
    return { ...state, ui: { ...state.ui, phoneFriendIndex: next } };
  }
  if (action.type === "phone-music-play") {
    const queue = Array.isArray(action.queue) ? action.queue.filter(track => track && typeof track.song === "string" && track.song) : state.ui.phoneMusic.queue;
    const queueIndex = Number.isFinite(action.queueIndex) ? Math.max(0, Number(action.queueIndex)) : state.ui.phoneMusic.queueIndex;
    return { ...state, ui: { ...state.ui, phoneMusic: { ...state.ui.phoneMusic, track: action.track || state.ui.phoneMusic.track, queue, queueIndex, enabled: true } } };
  }
  if (action.type === "phone-music-stop") return { ...state, ui: { ...state.ui, phoneMusic: { ...state.ui.phoneMusic, enabled: false } } };
  if (action.type === "phone-music-toggle") return { ...state, ui: { ...state.ui, phoneMusic: { ...state.ui.phoneMusic, enabled: !state.ui.phoneMusic.enabled } } };
  if (action.type === "phone-music-mode") return { ...state, ui: { ...state.ui, phoneMusic: { ...state.ui.phoneMusic, mode: action.mode || "suggestions", path: action.path || "", query: action.query || "", items: [], loading: Boolean(action.load), error: "", loaded: false } } };
  if (action.type === "phone-music-loading") return { ...state, ui: { ...state.ui, phoneMusic: { ...state.ui.phoneMusic, loading: Boolean(action.loading), error: "" } } };
  if (action.type === "phone-music-loaded") return { ...state, ui: { ...state.ui, phoneMusic: { ...state.ui.phoneMusic, top: Array.isArray(action.top) ? action.top : state.ui.phoneMusic.top, community: Array.isArray(action.community) ? action.community : state.ui.phoneMusic.community, items: Array.isArray(action.items) ? action.items : state.ui.phoneMusic.items, loading: false, error: "", loaded: true } } };
  if (action.type === "phone-music-error") return { ...state, ui: { ...state.ui, phoneMusic: { ...state.ui.phoneMusic, loading: false, error: String(action.error || "The chiptune catalog is unavailable."), loaded: true } } };
  if (action.type === "starred-tracks") return { ...state, user: state.user ? { ...state.user, starredTracks: Array.isArray(action.tracks) ? action.tracks.map(track => ({ song: String(track.song || ""), label: String(track.label || ""), starredAt: String(track.starred_at || "") })).filter(track => track.song) : state.user.starredTracks } : state.user };
  if (action.type === "open-skill-picker") return { ...state, views: { ...state.views, skillPickerSlot: Number(action.slot) }, ui: { ...state.ui, roomPickerOpen: true, emoteMenuOpen: false, macroMenuOpen: false, macroEditing: false } };
  if (action.type === "inventory-tab") {
    const next = inventoryTabState(state, action.tab);
    return { ...state, selection: next.selection, ui: { ...state.ui, inventoryTab: next.tab } };
  }
  if (action.type === "open-macro-menu") return { ...state, ui: { ...state.ui, macroMenuOpen: true, macroEditing: false, emoteMenuOpen: false, roomPickerOpen: false, dropTargeting: null } };
  if (action.type === "close-macro-menu") return { ...state, ui: { ...state.ui, macroMenuOpen: false, macroEditing: false } };
  if (action.type === "macro-page") return { ...state, ui: { ...state.ui, macroPage: Math.min(Math.max(Number(action.page) || 0, 0), MACRO_PAGES - 1) } };
  if (action.type === "toggle-macro-edit") return { ...state, ui: { ...state.ui, macroEditing: !state.ui.macroEditing } };
  if (action.type === "macros") return { ...state, user: state.user ? { ...state.user, macros: normalizeMacros(action.macros) } : state.user };
  if (action.type === "toggle-emote-menu") return { ...state, ui: { ...state.ui, emoteMenuOpen: !state.ui.emoteMenuOpen, macroMenuOpen: false, macroEditing: false, roomPickerOpen: false, dropTargeting: null } };
  if (action.type === "toggle-peeps") return { ...state, ui: { ...state.ui, peepsVisible: !state.ui.peepsVisible } };
  if (action.type === "close-emote-menu") return { ...state, ui: { ...state.ui, emoteMenuOpen: false } };
  if (action.type === "journal-tab") return { ...state, selection: { kind: "core", id: "journal" }, views: { ...state.views, skillStackId: null, skillPickerSlot: null }, ui: { ...state.ui, journalTab: action.tab, journalTagFilter: action.tag ? String(action.tag) : "", roomPickerOpen: false } };
  if (action.type === "journal-sticker") return { ...state, ui: { ...state.ui, journalStickerKey: String(action.key || "") } };
  if (action.type === "journal-month") return { ...state, ui: { ...state.ui, journalMonthOffset: (state.ui.journalMonthOffset || 0) + Number(action.delta || 0) } };
  if (action.type === "toggle-sell-mode") return { ...state, ui: { ...state.ui, sellMode: !state.ui.sellMode } };
  if (action.type === "toggle-titles") return { ...state, ui: { ...state.ui, titlesOpen: !state.ui.titlesOpen } };
  if (action.type === "toggle-inventory-compact") {
    const enabled = !state.ui.inventoryCompact;
    saveInventoryCompact(enabled);
    return { ...state, ui: { ...state.ui, inventoryCompact: enabled } };
  }
  if (action.type === "cancel-targeting") {
    const stack = findInventoryCard(state, state.ui.targeting?.stackId);
    const selection = stack && action.restoreSelection !== false
      ? { kind: "inventory-card", id: stack.stackId }
      : state.room ? { kind: "room", id: state.room.id } : { kind: "none", id: "" };
    return { ...state, selection, ui: { ...state.ui, targeting: null } };
  }
  if (action.type === "inspect-card") {
    const next = inspectCardState(state, action.stackId);
    if (!next) return state;
    return {
      ...state,
      selection: next.selection,
      views: { ...state.views, main: "inventory", propId: null, skillStackId: null, skillPickerSlot: null },
      ui: { ...state.ui, inventoryTab: next.tab, targeting: null, dropTargeting: null, sellMode: false, emoteMenuOpen: false, macroMenuOpen: false, macroEditing: false, roomPickerOpen: false },
    };
  }
  if (action.type === "command-palette") return { ...state, views: { ...state.views, commandPalette: action.open } };
  if (action.type === "dismiss-toast") return { ...state, ui: { ...state.ui, toasts: state.ui.toasts.filter(toast => toast.id !== action.id) } };
  if (action.type === "toast") return { ...state, ui: { ...state.ui, toasts: [...state.ui.toasts.slice(-2), toastRecord(action.message, action.tone)] } };
  if (action.type === "toggle-log") return { ...state, ui: { ...state.ui, actionLogVisible: !state.ui.actionLogVisible } };
  if (action.type === "toggle-sound") return { ...state, ui: { ...state.ui, soundEnabled: !state.ui.soundEnabled } };
  if (action.type === "fullscreen-state") {
    const active = Boolean(action.active);
    if (state.ui.fullscreen === active) return state;
    return { ...state, ui: { ...state.ui, fullscreen: active } };
  }
  if (action.type === "toggle-outline-active-props") {
    const enabled = !state.ui.outlineActiveProps;
    saveOutlineActiveProps(enabled);
    return { ...state, ui: { ...state.ui, outlineActiveProps: enabled } };
  }
  if (action.type === "set-bubble-timeout") {
    const timeout = Number(action.timeout) || 0;
    saveBubbleTimeout(timeout);
    return { ...state, ui: { ...state.ui, bubbleTimeout: timeout } };
  }
  if (action.type === "set-sidebar-size" && ["compact", "normal", "large"].includes(action.size)) {
    saveSidebarSize(action.size);
    return { ...state, ui: { ...state.ui, sidebarSize: action.size } };
  }
  if (action.type === "set-toolbar-size" && ["compact", "normal", "large"].includes(action.size)) {
    saveToolbarSize(action.size);
    return { ...state, ui: { ...state.ui, toolbarSize: action.size } };
  }
  if (action.type === "audio-state") return { ...state, ui: { ...state.ui, audioEnabled: Boolean(action.enabled), audioMuted: Boolean(action.muted) } };
  if (action.type === "log-line" && state.room && action.text) {
    return {
      ...state,
      room: {
        ...state.room,
        chatHistory: [...state.room.chatHistory, asSystemHistory(String(action.text))].slice(-50),
      },
    };
  }
  if (action.type === "dismiss-bubble" && state.room) {
    const mutate = peep => peep.id === action.id ? { ...peep, bubbleDismissed: true } : peep;
    return { ...state, room: { ...state.room, occupants: state.room.occupants.map(mutate), npcs: state.room.npcs.map(mutate) } };
  }
  if (action.type === "snapshot") {
    const previousRoom = state.room;
    const room = normalizeRoom(action.room, previousRoom);
    const sameRoom = room && room.id === previousRoom?.id;
    if (sameRoom) {
      const previousPeeps = new Map([...previousRoom.occupants, ...previousRoom.npcs].map(peep => [peep.id, peep]));
      const preserveBubble = peep => {
        const previous = previousPeeps.get(peep.id);
        return previous ? { ...peep, bubble: previous.bubble, bubbleDismissed: previous.bubbleDismissed } : peep;
      };
      room.occupants = room.occupants.map(preserveBubble);
      room.npcs = room.npcs.map(preserveBubble);
    }
    const next = {
      ...state,
      room,
      selection: sameRoom ? state.selection : room ? { kind: "room", id: room.id } : state.selection,
      views: sameRoom ? state.views : { ...state.views, main: null, skillStackId: null, skillPickerSlot: null },
      ui: sameRoom ? state.ui : { ...state.ui, targeting: null, dropTargeting: null, sellMode: false, emoteMenuOpen: false, macroMenuOpen: false, macroEditing: false, roomPickerOpen: false, containerOpen: false },
      container: sameRoom ? state.container : null,
      editor: sameRoom ? state.editor : null,
      user: state.user ? { ...state.user, rememberedRoom: room?.id || state.user.rememberedRoom, inventory: room?.inventory || state.user.inventory } : state.user,
    };
    return next;
  }
  if (action.type === "result") {
    let next = mergeResultPayload(state, action.payload);
    const priorToastIds = new Set(next.ui.toasts.map(item => item.id));
    for (const event of action.events || []) next = applyServerEvent(next, event);
    const announcedByEvent = next.ui.toasts.some(item => !priorToastIds.has(item.id));
    if (action.log !== false && action.message && next.room && next.room.chatHistory.at(-1)?.text !== action.message) {
      next = { ...next, room: { ...next.room, chatHistory: [...next.room.chatHistory, asSystemHistory(action.message)].slice(-50) } };
    }
    if (action.ok && action.toast !== false && action.message && !announcedByEvent) next = { ...next, ui: { ...next.ui, toasts: [...next.ui.toasts.slice(-2), toastRecord(action.message, "success")] } };
    if (!action.ok && action.message && !next.ui.toasts.some(item => item.tone === "error" && item.message === action.message)) {
      next = { ...next, ui: { ...next.ui, toasts: [...next.ui.toasts.slice(-2), toastRecord(action.message, "error")] } };
    }
    return next;
  }
  if (action.type === "room-event") return applyServerEvent(state, action.event);
  if (action.type === "session-replaced") {
    const state = createInitialState();
    return {
      ...state,
      sessionChecked: true,
      transport: { connected: false, status: "replaced", message: action.message || "This session was replaced elsewhere." },
      ui: { ...state.ui, phoneMusic: { ...state.ui.phoneMusic, enabled: false }, toasts: [toastRecord(action.message || "This session was replaced elsewhere.", "error")] },
    };
  }
  return state;
}

export function createStore({ now = Date.now, setTimer = setTimeout, clearTimer = clearTimeout } = {}) {
  let state = createInitialState();
  const listeners = new Set();
  let timer = null;
  let deadline = null;
  let disposed = false;
  function dispatch(action) {
    if (disposed) return state;
    const previous = state.room;
    let next = reduce(state, action);
    const room = next.room;
    if (room && (action.type === "eligibility-expired" || !previous || room.board !== previous.board
        || room.environment !== previous.environment || room.props !== previous.props || room.roomCards !== previous.roomCards)) {
      const annotated = annotateRoom(room, now());
      if (annotated !== room) next = { ...next, room: annotated };
    }
    state = next.room !== previous || action.type === "result" ? dismissInvalidSelection(next, selectionIsEligible) : next;
    const expires = state.room?.eligibilityExpiresAt ?? null;
    if (expires !== deadline || action.type === "eligibility-expired") {
      if (timer !== null) clearTimer(timer);
      deadline = expires;
      timer = expires === null ? null : setTimer(() => dispatch({ type: "eligibility-expired" }),
        Math.min(2147483647, Math.max(0, expires - now())));
      timer?.unref?.();
    }
    listeners.forEach(listener => listener(state, action));
    return state;
  }
  return {
    getState() {
      return state;
    },
    subscribe(listener) {
      listeners.add(listener);
      listener(state);
      return () => listeners.delete(listener);
    },
    dispatch,
    dispose() {
      disposed = true;
      if (timer !== null) clearTimer(timer);
      timer = null;
      listeners.clear();
    },
  };
}

export function findRoomCard(state, stackId) {
  return state.room?.roomCards.find(card => card.stackId === stackId) || null;
}

export function findContainerCard(state, stackId) {
  return state.container?.cards.find(card => card.stackId === stackId) || null;
}

export function findInventoryCard(state, stackId) {
  return state.room?.inventory?.find(card => card.stackId === stackId)
    || state.user?.inventory?.find(card => card.stackId === stackId)
    || null;
}

export function isTargetableStack(stack) {
  const definition = stack?.definition;
  const type = definition?.type || "item";
  return Boolean(["prop", "peep"].includes(definition?.target) && (type === "item" || type === "action")
    && (definition.target === "prop" || definition.effect) && !definition.passive && !definition.decorative);
}

export function findSelectedEntity(state) {
  if (!state.room) return null;
  return findEntity(state, state.selection);
}

export function findHouse(state, houseId) {
  const houses = state.room?.environment?.diorama?.houses;
  return Array.isArray(houses) ? houses.find(house => house.id === houseId) || null : null;
}

function selectionIsEligible(state, selection) {
  return !["prop", "room-card", "container-card", "house"].includes(selection?.kind) || Boolean(findEntity(state, selection));
}

export function findEntity(state, selection) {
  const entity = resolveEntity(state, selection);
  return entity?.selectable === false ? null : entity;
}

function resolveEntity(state, selection) {
  if (!state.room) return null;
  if (selection.kind === "room") return state.room;
  if (selection.kind === "core") {
    if (selection.id === "id") {
      return { id: "id", label: "ID Card", description: "Your identity and skills.", imageUrl: "" };
    }
    return state.user?.coreCards?.[selection.id] || null;
  }
  if (selection.kind === "task") return findTask(state, selection.id);
  if (selection.kind === "room-card") return findRoomCard(state, selection.id);
  if (selection.kind === "container-card") return findContainerCard(state, selection.id);
  if (selection.kind === "inventory-card") return findInventoryCard(state, selection.id);
  if (selection.kind === "prop") return state.room.props.find(prop => prop.id === selection.id) || null;
  if (selection.kind === "house") return findHouse(state, selection.id);
  if (selection.kind === "peep") return state.room.occupants.find(peep => peep.id === selection.id)
    || state.room.npcs.find(peep => peep.id === selection.id) || null;
  return null;
}

export function findTask(state, taskId) {
  const tasks = state.user?.tasks;
  if (!tasks) return null;
  return (tasks.active || []).find(task => task.id === taskId)
    || (tasks.completed || []).find(task => task.id === taskId)
    || null;
}
