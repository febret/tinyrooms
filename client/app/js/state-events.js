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

const REDUCED_MOTION = typeof window !== "undefined" && typeof window.matchMedia === "function"
  ? window.matchMedia("(prefers-reduced-motion: reduce)").matches
  : false;
const BUBBLE_LIMIT = 120;

function toastRecord(message, tone = "info", silent = false, sound = "") {
  return {
    id: crypto.randomUUID(),
    message: String(message || ""),
    tone,
    silent: Boolean(silent),
    sound: String(sound || ""),
  };
}

function applyBubble(peeps, key, label, text, style, imageUrl = "") {
  const url = withBase(String(imageUrl || ""));
  const wanted = String(label || "").toLowerCase();
  let next = peeps;
  for (let index = 0; index < peeps.length; index += 1) {
    const peep = peeps[index];
    if (peep.id !== key && peep.username.toLowerCase() !== wanted) continue;
    const updated = bubbleFor(peep, text, style, url);
    if (updated === null) continue;
    // Copy on first write so a no-op update leaves the caller's array intact.
    // The board and the peep panel both diff against this reference.
    if (next === peeps) next = peeps.slice();
    next[index] = updated;
  }
  return next;
}

/** Return the peep with its bubble replaced, or null when nothing would change. */
function bubbleFor(peep, text, style, url) {
  if (url) {
    const current = peep.bubble;
    if (
      current
      && !peep.bubbleDismissed
      && current.text === String(text || "")
      && current.style === style
      && current.imageUrl === url
    ) {
      return null;
    }
    return {
      ...peep,
      bubble: { text: String(text || ""), style, imageUrl: url },
      bubbleDismissed: false,
    };
  }
  const combined = peep.bubble && !peep.bubbleDismissed && !peep.bubble.imageUrl
    ? `${peep.bubble.text}\n${text}`
    : text;
  const trimmed = combined.length > BUBBLE_LIMIT ? combined.slice(combined.length - BUBBLE_LIMIT) : combined;
  const current = peep.bubble;
  if (!peep.bubbleDismissed && current && current.text === trimmed && current.style === style && !current.imageUrl) {
    return null;
  }
  return {
    ...peep,
    bubble: { text: trimmed, style },
    bubbleDismissed: false,
  };
}

function asSystemHistory(text) {
  return { id: crypto.randomUUID(), kind: "system", speaker: "", speakerId: "", style: "normal", text };
}

/** Merge a counter.updated event into an existing counters record, keeping untouched fields. */
function countersFromEvent(existing, event) {
  const current = existing && typeof existing === "object" ? existing : {};
  return {
    ...current,
    health: Number(event.health ?? current.health ?? 0),
    energy: Number(event.energy ?? current.energy ?? 0),
    cleanliness: Number(event.cleanliness ?? current.cleanliness ?? 0),
    maxHealth: Number(event.max_health ?? current.maxHealth ?? 0),
    maxEnergy: Number(event.max_energy ?? current.maxEnergy ?? 0),
    maxCleanliness: Number(event.max_cleanliness ?? current.maxCleanliness ?? 0),
    statuses: Array.isArray(event.statuses) ? [...event.statuses] : (current.statuses || []),
    decals: Array.isArray(event.decals) ? event.decals.map(entry => ({ ...entry })) : (current.decals || []),
  };
}

function updatePeepCounters(peeps, targetId, event) {
  return peeps.map(peep => {
    if (peep.id !== targetId) return peep;
    const counters = countersFromEvent(peep.counters, event);
    return {
      ...peep,
      counters,
      statuses: Array.isArray(event.statuses) ? [...event.statuses] : peep.statuses,
      decals: Array.isArray(event.decals) ? event.decals.map(entry => ({ ...entry })) : peep.decals,
    };
  });
}

/**
 * Mirror a counter.updated event aimed at the current user into the profile
 * record. Room broadcasts only patch occupants, but the ID card and other
 * profile views render state.user.counters, so without this the identity card
 * lags behind the wellbeing button for ambient or third-party changes.
 */
function applyCounterEventToSelf(state, event) {
  const targetId = String(event.target_id || "");
  const user = state.user;
  if (!user || !targetId || user.id !== targetId) return state;
  const counters = countersFromEvent(user.counters, event);
  return {
    ...state,
    user: {
      ...user,
      counters,
      statuses: Array.isArray(event.statuses) ? [...event.statuses] : user.statuses,
      sharedEnergy: counters.energy,
    },
  };
}

/** Mirror a normalized counters snapshot onto the self occupant, if present. */
function applyNormalizedCountersToSelfOccupant(room, accountId, counters) {
  if (!room || !accountId || !counters) return room;
  const patch = peeps => peeps.map(peep => {
    if (peep.id !== accountId) return peep;
    return {
      ...peep,
      counters: { ...(peep.counters || {}), ...counters },
      statuses: [...counters.statuses],
      decals: counters.decals.map(entry => ({ ...entry })),
    };
  });
  return { ...room, occupants: patch(room.occupants || []) };
}

function applyPhoneMessage(state, event) {
  const key = String(event.thread_key || "");
  if (!key) return state;
  const inbox = state.ui.phoneMessages || initialPhoneMessages();
  const viewing = state.views.main === "phone" && state.ui.phoneApp === "messages" && inbox.threadKey === key;
  const sender = String(event.sender_name || "Unknown");
  const body = String(event.body || event.preview || "");
  const preview = String(event.preview || body.slice(0, 48));
  const kind = key.startsWith("player:") ? "player" : key.startsWith("npc:") ? "npc" : "system";
  const prior = (inbox.threads || []).find(thread => thread.threadKey === key);
  const entry = {
    threadKey: key,
    kind: prior?.kind || kind,
    peerName: prior?.peerName || sender,
    preview,
    lastAt: new Date().toISOString(),
    unread: viewing ? 0 : (prior?.unread || 0) + 1,
  };
  const threads = [entry, ...(inbox.threads || []).filter(thread => thread.threadKey !== key)];
  let messages = inbox.messages || [];
  if (viewing && body) {
    messages = [...messages, {
      messageId: `live-${Date.now()}`,
      direction: "in",
      senderName: sender,
      body,
      createdAt: new Date().toISOString(),
      read: true,
    }].slice(-40);
  }
  const unread = typeof event.unread === "number" ? event.unread : (state.user?.phoneUnread || 0) + (viewing ? 0 : 1);
  let next = {
    ...state,
    user: state.user ? { ...state.user, phoneUnread: unread } : state.user,
    ui: { ...state.ui, phoneMessages: { ...inbox, threads, messages } },
  };
  if (!viewing && sender) {
    next = { ...next, ui: { ...next.ui, toasts: [...next.ui.toasts.slice(-2), toastRecord(`New text from ${sender}.`, "info")] } };
  }
  return next;
}

function applyDialogPayload(state, rawDialog) {
  const dialog = normalizeDialog(rawDialog);
  const room = state.room ? { ...state.room, dialog } : state.room;
  const next = { ...state, room };
  if (!dialog || !state.room) return next;
  const present = [...state.room.occupants, ...state.room.npcs].some(peep => peep.id === dialog.peepId);
  return present ? { ...next, selection: { kind: "peep", id: dialog.peepId } } : next;
}

function mergeActivitySnapshot(state, kind, nextState, dynamicDescription) {
  const activities = kind
    ? {
        ...(state.room.activities || {}),
        ...(state.room.activities?.[kind]
          ? { [kind]: { ...state.room.activities[kind], state: nextState } }
          : {}),
      }
    : state.room.activities;
  return {
    ...state,
    room: {
      ...state.room,
      description: typeof dynamicDescription === "string" && dynamicDescription.trim()
        ? dynamicDescription
        : state.room.baseDescription,
      activities,
    },
  };
}

function applyServerEvent(state, event) {
  if (!event || !state.room) return state;
  if (event.room_id && event.room_id !== state.room.id) return state;
  if (event.type === "phone.message") return applyPhoneMessage(state, event);
  if (event.type === "counter.updated") {
    const targetId = String(event.target_id || "");
    const withRoom = {
      ...state,
      room: {
        ...state.room,
        occupants: updatePeepCounters(state.room.occupants, targetId, event),
        npcs: updatePeepCounters(state.room.npcs, targetId, event),
      },
    };
    return applyCounterEventToSelf(withRoom, event);
  }
  if (event.type === "emote.bubble") {
    const bubble = event.bubble || {};
    const sourceId = String(event.source_id || "");
    const text = String(bubble.text || "");
    const updatedOccupants = applyBubble(state.room.occupants, sourceId, event.source, text, String(bubble.kind || "expression"), String(bubble.image_url || ""));
    const updatedNpcs = applyBubble(state.room.npcs, sourceId, event.source, text, String(bubble.kind || "expression"), String(bubble.image_url || ""));
    // User emotes are already logged via their command result; NPC speech and
    // emote labels have no such line, so add a label-derived log entry for them.
    const isUser = state.room.occupants.some(occupant => occupant.id === sourceId);
    const chatHistory = !isUser && text
      ? [...state.room.chatHistory, normalizeChatEntry({ speaker_id: sourceId, speaker: event.source, text, style: String(bubble.kind || "expression") })].slice(-50)
      : state.room.chatHistory;
    return {
      ...state,
      room: { ...state.room, occupants: updatedOccupants, npcs: updatedNpcs, chatHistory },
    };
  }
  if (event.type === "toast") {
    return {
      ...state,
      ui: {
        ...state.ui,
        toasts: [
          ...state.ui.toasts.slice(-2),
          toastRecord(event.text, event.tone || "info", event.silent, event.sound),
        ],
      },
    };
  }
  if (event.type === "action.log") {
    return state;
  }
  if (event.type === "chat.message") {
    const speaker = String(event.speaker_label || event.speaker || "");
    const updatedOccupants = applyBubble(state.room.occupants, String(event.speaker_id || ""), speaker, String(event.text || ""), String(event.style || "normal"));
    const updatedNpcs = applyBubble(state.room.npcs, String(event.speaker_id || ""), speaker, String(event.text || ""), String(event.style || "normal"));
    return {
      ...state,
      room: {
        ...state.room,
        occupants: updatedOccupants,
        npcs: updatedNpcs,
        chatHistory: [...state.room.chatHistory, normalizeChatEntry(event)].slice(-50),
      },
    };
  }
  if (event.type === "presence.enter") {
    const accountId = String(event.account_id || "");
    let occupants = state.room.occupants;
    if (accountId && !occupants.some(occupant => occupant.id === accountId)) {
      // Prefer the server's occupant payload; fall back to a minimal entry
      // built from the event so the list stays correct even when the payload
      // is absent (e.g. older behavior-generated events).
      const incoming = event.occupant && typeof event.occupant === "object"
        ? normalizeOccupant({ ...event.occupant, id: event.occupant.id || accountId })
        : normalizeOccupant({
          id: accountId,
          username: String(event.username || ""),
          label: String(event.label || event.username || "Peep"),
        });
      occupants = [...occupants, incoming];
    }
    return {
      ...state,
      room: {
        ...state.room,
        occupants,
        chatHistory: [...state.room.chatHistory, asSystemHistory(`${event.label || event.username} entered.`)].slice(-50),
      },
    };
  }
  if (event.type === "presence.leave") {
    const accountId = String(event.account_id || "");
    return {
      ...state,
      room: {
        ...state.room,
        occupants: accountId
          ? state.room.occupants.filter(occupant => occupant.id !== accountId)
          : state.room.occupants,
        chatHistory: [...state.room.chatHistory, asSystemHistory(`${event.label || event.username} left.`)].slice(-50),
      },
    };
  }
  if (event.type === "peep.enter") {
    const peepId = String(event.peep_id || "");
    let npcs = state.room.npcs;
    if (peepId && !npcs.some(npc => npc.id === peepId)) {
      const incoming = event.npc && typeof event.npc === "object"
        ? normalizeNpc({ ...event.npc, id: event.npc.id || peepId })
        : normalizeNpc({ id: peepId, label: String(event.label || peepId) });
      npcs = [...npcs, incoming];
    }
    return { ...state, room: { ...state.room, npcs } };
  }
  if (event.type === "peep.leave") {
    const peepId = String(event.peep_id || "");
    return {
      ...state,
      room: { ...state.room, npcs: peepId ? state.room.npcs.filter(npc => npc.id !== peepId) : state.room.npcs },
    };
  }
  if (event.type === "presence.title") {
    const targetId = String(event.account_id || "");
    const label = String(event.label || event.username || "");
    if (!targetId || !label) return state;
    return {
      ...state,
      room: {
        ...state.room,
        occupants: state.room.occupants.map(occupant => (
          occupant.id === targetId ? { ...occupant, label } : occupant
        )),
      },
    };
  }
  if (event.type === "presence.audio") {
    const targetId = String(event.account_id || "");
    return {
      ...state,
      room: {
        ...state.room,
        occupants: state.room.occupants.map(occupant => (
          occupant.id === targetId ? { ...occupant, audioEnabled: Boolean(event.enabled) } : occupant
        )),
      },
    };
  }
  if (event.type === "room.environment") {
    const revision = Number(event.revision || 0);
    if (revision <= Number(state.room.environmentRevision || 0)) return state;
    const environment = normalizeEnvironment(event.environment);
    const previousDiorama = state.room.environment?.diorama;
    if (!environment.diorama && previousDiorama) environment.diorama = previousDiorama;
    return {
      ...state,
      room: {
        ...state.room,
        environment,
        environmentRevision: revision,
      },
    };
  }
  if (event.type === "room.layout.updated") {
    const revision = Number(event.revision || 0);
    if (revision <= Number(state.room.layoutRevision || 0)) return state;
    const environment = event.environment && typeof event.environment === "object" ? event.environment : {};
    return {
      ...state,
      room: {
        ...state.room,
        layoutRevision: revision,
        props: Array.isArray(event.props) ? mergeLayoutProps(state.room.props, event.props) : state.room.props,
        board: {
          ...state.room.board,
          palette: Array.isArray(environment.palette) ? [...environment.palette] : state.room.board.palette,
          imageStyle: environment.board_image_style ? String(environment.board_image_style) : state.room.board.imageStyle,
          imageUrl: typeof environment.board_image === "string" && environment.board_image && state.user?.worldId
            ? assetOrEmpty(`/assets/world/${state.user.worldId}/rooms/${environment.board_image}`)
            : state.room.board.imageUrl,
        },
      },
    };
  }
  if (event.type === "room.activity.state" && state.room) {
    const nextState = normalizeActivityState(event.state);
    const kind = String(event.kind || "");
    const dynamicDescription = nextState?.room_description;
    return mergeActivitySnapshot(state, kind, nextState, dynamicDescription);
  }
  if (event.type === "room.activity.delta" && state.room) {
    const delta = normalizeActivityDelta(event.delta);
    const kind = String(event.kind || "");
    if (!delta || !kind || !state.room.activities?.[kind]?.state) return state;
    const nextActivityState = applyActivityDelta(state.room.activities[kind].state, delta);
    if (nextActivityState === state.room.activities[kind].state) return state;
    return mergeActivitySnapshot(state, kind, nextActivityState, nextActivityState?.room_description);
  }
  if (event.type === "room.prop.updated" && event.prop && state.room) {
    const targetId = String(event.prop.id || "");
    return {
      ...state,
      room: {
        ...state.room,
        props: state.room.props.map(prop => {
          if (prop.id !== targetId) return prop;
          if (event.prop.light && typeof event.prop.light === "object") {
            return {
              ...prop,
              light: {
                kind: String(event.prop.light.kind || prop.light?.kind || ""),
                on: event.prop.light.on !== false,
                color: typeof event.prop.light.color === "string"
                  ? event.prop.light.color
                  : (prop.light?.color || ""),
              },
            };
          }
          const nextState = typeof event.prop.active_state === "string"
            ? event.prop.active_state
            : event.prop.state;
          if (typeof nextState === "string") {
            return {
              ...prop,
              state: nextState,
              modelUrl: assetOrEmpty(event.prop.model_url || (prop.states || {})[nextState]),
            };
          }
          return { ...prop, activeEffect: String(event.prop.active_effect || "") };
        }),
      },
    };
  }
  if (event.type === "room.prop.surface" && event.prop_id && state.room) {
    const targetId = String(event.prop_id);
    const incoming = normalizeSurface(event.surface);
    return {
      ...state,
      room: {
        ...state.room,
        props: state.room.props.map(prop => {
          if (prop.id !== targetId) return prop;
          if (Number(prop.surface?.revision || 0) > incoming.revision) return prop;
          return { ...prop, surface: incoming };
        }),
      },
    };
  }
  if (event.type === "room.card.added" && event.stack) {
    return {
      ...state,
      room: {
        ...state.room,
        roomCards: [...state.room.roomCards, normalizeRoomCard(event.stack)],
        chatHistory: [...state.room.chatHistory, asSystemHistory(`${event.dropped_by || "Someone"} dropped a card.`)].slice(-50),
      },
    };
  }
  if (event.type === "room.card.updated") {
    return {
      ...state,
      room: {
        ...state.room,
        roomCards: state.room.roomCards.map(card => card.stackId === event.stack_id ? { ...card, quantity: Number(event.quantity || 0) } : card),
        chatHistory: [...state.room.chatHistory, asSystemHistory(`${event.picked_up_by || "Someone"} picked up a card.`)].slice(-50),
      },
    };
  }
  if (event.type === "room.card.removed") {
    return {
      ...state,
      room: {
        ...state.room,
        roomCards: state.room.roomCards.filter(card => card.stackId !== event.stack_id),
        chatHistory: [...state.room.chatHistory, asSystemHistory(`${event.picked_up_by || "Someone"} picked up the last card.`)].slice(-50),
      },
    };
  }
  if (event.type === "room.cards.reset" && Array.isArray(event.stacks)) {
    return {
      ...state,
      room: {
        ...state.room,
        roomCards: event.stacks.map(normalizeRoomCard),
        chatHistory: [...state.room.chatHistory, asSystemHistory(`${event.reset_by || "Someone"} reset the room.`)].slice(-50),
      },
    };
  }
  if (event.type === "visible.rejection") {
    return {
      ...state,
      ui: { ...state.ui, toasts: [...state.ui.toasts.slice(-2), toastRecord(event.message, "error")] },
      room: { ...state.room, chatHistory: [...state.room.chatHistory, asSystemHistory(event.message)].slice(-50) },
    };
  }
  if (event.type === "dialog.updated") {
    return applyDialogPayload(state, event.dialog);
  }
  if (event.type === "activity.started") {
    const activity = normalizeActivity(event.activity);
    return {
      ...state,
      user: state.user ? { ...state.user, activity } : state.user,
      activities: activity ? [activity] : [],
    };
  }
  if (event.type === "activity.closed") {
    return {
      ...state,
      user: state.user ? { ...state.user, activity: null } : state.user,
      activities: [],
      room: {
        ...state.room,
        chatHistory: [...state.room.chatHistory, asSystemHistory(`${event.activity?.title || "Activity"} closed.`)].slice(-50),
      },
    };
  }
  if (event.type === "task.updated" && event.tasks) {
    return { ...state, user: state.user ? { ...state.user, tasks: normalizeTasks(event.tasks) } : state.user };
  }
  if (event.type === "prop.unlocked" && event.prop_id) {
    if (!state.user) return state;
    const propId = String(event.prop_id);
    const owned = Array.isArray(state.user.unlockedProps) ? state.user.unlockedProps : [];
    if (owned.includes(propId)) return state;
    return { ...state, user: { ...state.user, unlockedProps: [...owned, propId] } };
  }
  return state;
}



export {
  REDUCED_MOTION,
  applyDialogPayload,
  applyNormalizedCountersToSelfOccupant,
  applyServerEvent,
  asSystemHistory,
  toastRecord,
};
