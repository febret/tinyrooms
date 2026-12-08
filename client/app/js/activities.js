function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

// High-frequency paintball movement input must not round-trip full state.
const SILENT_ACTIVITY_PREFIX = ".activity_input ";

function isSilentActivityCommand(command) {
  return String(command || "").startsWith(SILENT_ACTIVITY_PREFIX);
}

export function isSilentEnvelope(envelope) {
  return envelope?.toast === false && envelope?.log === false
    && (!envelope?.payload || Object.keys(envelope.payload).length === 0)
    && !(Array.isArray(envelope?.events) && envelope.events.length);
}

function hostPayload(state, activity) {
  return {
    user: state.user,
    room: state.room,
    stickers: state.stickers,
    activity,
    config: {
      soundEnabled: state.ui.soundEnabled,
      reducedMotion: state.ui.reducedMotion,
    },
  };
}

/**
 * Fields activities actually consume from the host payload. Chat-only room
 * updates keep every one of these references stable, so a busy room does not
 * clone the whole payload into an iframe for every line of chat.
 */
export function hostStateSignature(state, activity) {
  const room = state?.room || null;
  return {
    user: state?.user || null,
    stickers: state?.stickers || null,
    soundEnabled: Boolean(state?.ui?.soundEnabled),
    reducedMotion: Boolean(state?.ui?.reducedMotion),
    roomId: room?.id || "",
    roomLabel: room?.label || "",
    roomDescription: room?.description || "",
    roomBoard: room?.board || null,
    roomEnvironment: room?.environment || null,
    roomProps: room?.props || null,
    roomOccupants: room?.occupants || null,
    roomNpcs: room?.npcs || null,
    roomInventory: room?.inventory || null,
    roomCards: room?.roomCards || null,
    roomActivities: room?.activities || null,
    roomGrid: room?.grid || null,
    roomMinimap: room?.minimap || null,
    roomExits: room?.exits || null,
    activityId: activity?.id || "",
    activityKind: activity?.kind || "",
    activityTitle: activity?.title || "",
    activityAttention: Boolean(activity?.attention),
    activityState: activity?.state || null,
  };
}

/** True when two signatures point at the same host state. */
export function sameHostState(a, b) {
  if (!a || !b) return false;
  for (const key of Object.keys(a)) {
    if (a[key] !== b[key]) return false;
  }
  return true;
}

/** Host activity iframes and bridge strict same-origin messages to HTTP or WebSocket actions. */
export function createActivityManager({
  layer,
  pillRoot,
  titlebar,
  getState,
  onActivityBridge,
  onCommand,
  onStickerConfirm,
  onToast,
  onMaximizedChange,
}) {
  const windows = new Map();
  const inertBackground = new Set();
  const shell = layer.closest(".app-shell") || document.body;
  let modalEntry = null;
  let activeEntry = null;
  let previousFocus = null;
  let titleSequence = 0;
  let maximized = false;

  function toolbarEntry() {
    return activeEntry && !activeEntry.minimized && !activeEntry.required ? activeEntry : null;
  }

  function pickActive() {
    const candidates = [...windows.values()].filter(entry => !entry.minimized && !entry.required);
    candidates.sort((a, b) => Number(b.node.style.zIndex || 0) - Number(a.node.style.zIndex || 0));
    return candidates[0] || null;
  }

  /** Mirror the front activity into the shared toolbar title bar. */
  function syncTitlebar() {
    if (!titlebar?.root) return;
    const entry = toolbarEntry();
    const hidden = !entry;
    const wasHidden = titlebar.root.hidden;
    if (wasHidden !== hidden) titlebar.root.hidden = hidden;
    if (wasHidden && !hidden && titlebar.root.parentElement) titlebar.root.parentElement.scrollLeft = 0;
    if (!entry) return;
    const title = entry.activity.title;
    if (titlebar.title.textContent !== title) titlebar.title.textContent = title;
    const subtitle = entry.subtitle.textContent;
    if (titlebar.subtitle.textContent !== subtitle) titlebar.subtitle.textContent = subtitle;
    const attention = Boolean(entry.activity.attention);
    if (titlebar.root.classList.contains("attention") !== attention) titlebar.root.classList.toggle("attention", attention);
    if (titlebar.min.disabled !== Boolean(entry.closing)) titlebar.min.disabled = Boolean(entry.closing);
    if (titlebar.close.disabled !== Boolean(entry.closing)) titlebar.close.disabled = Boolean(entry.closing);
  }

  function syncMaximized() {
    const next = [...windows.values()].some(entry => !entry.minimized);
    shell.classList.toggle("activity-maximized", next);
    syncTitlebar();
    if (next === maximized) return;
    maximized = next;
    onMaximizedChange?.(next);
  }

  function bringToFront(entry) {
    const ordered = [...windows.values()].filter(item => item !== entry);
    ordered.push(entry);
    ordered.sort((a, b) => Number(a.required) - Number(b.required));
    ordered.forEach((item, index) => { item.node.style.zIndex = String(index + 1); });
    entry.node.classList.remove("attention");
    activeEntry = entry;
    syncTitlebar();
  }

  function requiredSticker(activity) {
    return activity.kind === "sticker-designer" && !getState().user?.initialStickerComplete;
  }

  function syncModal() {
    const next = [...windows.values()].find(entry => entry.required) || null;
    const changed = next !== modalEntry;
    if (!next && !changed) return;
    const globalLayer = document.querySelector("#global-modal-layer");
    const globalModalOpen = Boolean(globalLayer?.childElementCount);
    const wasModal = Boolean(modalEntry);
    if (changed) {
      for (const element of inertBackground) {
        if (!globalModalOpen || element.parentElement !== globalLayer.parentElement) element.inert = false;
      }
      inertBackground.clear();
    }
    modalEntry = next;
    if (next) {
      if (!wasModal) previousFocus = document.activeElement;
      // Global confirmations sit above onboarding and temporarily own focus/inert.
      if (globalModalOpen) return;
      // Inert siblings at every ancestor level, never the board containing the iframe.
      for (let branch = next.node; branch.parentElement; branch = branch.parentElement) {
        for (const sibling of branch.parentElement.children) {
          if (sibling === globalLayer || sibling.id === "toast-stack") continue;
          if (sibling !== branch && !sibling.inert) {
            sibling.inert = true;
            inertBackground.add(sibling);
          }
        }
        if (branch.parentElement === document.body) break;
      }
      if (changed || !next.node.contains(document.activeElement)) next.node.focus({ preventScroll: true });
    } else if (previousFocus?.isConnected && !previousFocus.closest("[inert]")) {
      previousFocus.focus({ preventScroll: true });
      previousFocus = null;
    }
  }

  document.addEventListener("focusin", event => {
    if (modalEntry && !modalEntry.node.closest("[inert]") && !document.querySelector("#global-modal-layer")?.childElementCount && !modalEntry.node.contains(event.target)) {
      modalEntry.node.focus({ preventScroll: true });
    }
  });

  new MutationObserver(syncModal).observe(layer.closest(".app-shell") || document.body, {
    subtree: true,
    childList: true,
    attributes: true,
    attributeFilter: ["inert"],
  });

  function sendState(entry, { force = false } = {}) {
    const state = getState();
    const signature = hostStateSignature(state, entry.activity);
    if (!force && entry.hostSignature && sameHostState(entry.hostSignature, signature)) return;
    entry.hostSignature = signature;
    entry.iframe.contentWindow?.postMessage({
      type: "tinyrooms.host.state",
      activityId: entry.activity.id,
      state: hostPayload(state, entry.activity),
    }, window.location.origin);
  }

  function sendDelta(entry, kind, delta) {
    entry.iframe.contentWindow?.postMessage({
      type: "tinyrooms.host.activity.delta",
      activityId: entry.activity.id,
      kind,
      delta,
    }, window.location.origin);
  }

  function syncPill(entry) {
    if (!entry.pill) return;
    const label = `Restore ${entry.activity.title}`;
    if (entry.pill.hidden !== !entry.minimized) entry.pill.hidden = !entry.minimized;
    if (entry.pill.textContent !== entry.activity.title) entry.pill.textContent = entry.activity.title;
    entry.pill.classList.toggle("attention", entry.minimized && Boolean(entry.activity.attention));
    if (entry.pill.getAttribute("aria-label") !== label) entry.pill.setAttribute("aria-label", label);
    if (entry.pill.title !== label) entry.pill.title = label;
  }

  const layout = { width: 0, height: 0, top: 0, topbarBottom: 0 };

  /** Cache the two layout reads the activity windows depend on. */
  function measureLayout() {
    const bounds = layer.getBoundingClientRect();
    layout.width = layer.clientWidth || bounds.width;
    layout.height = layer.clientHeight || bounds.height;
    layout.top = bounds.top;
    layout.topbarBottom = document.querySelector(".topbar")?.getBoundingClientRect().bottom ?? bounds.top;
  }

  /**
   * Ordinary activities replace the room and fill everything below the shared
   * toolbar title bar. Required onboarding activities stay centered windows.
   */
  function applyGeometry(entry) {
    if (entry.minimized) return;
    const key = `${layout.width}x${layout.height}:${layout.top}:${layout.topbarBottom}:${entry.required ? 1 : 0}`;
    if (entry.geometryKey === key) return;
    entry.geometryKey = key;
    const frame = layout;
    if (entry.required) {
      const margin = Math.min(8, frame.width / 4, frame.height / 4);
      const availableWidth = Math.max(0, frame.width - margin * 2);
      const availableHeight = Math.max(0, frame.height - margin * 2);
      entry.node.style.width = `${Math.min(900, availableWidth)}px`;
      entry.node.style.height = `${Math.min(entry.height, availableHeight)}px`;
      const actualWidth = entry.node.getBoundingClientRect().width;
      const actualHeight = entry.node.getBoundingClientRect().height;
      entry.node.style.left = `${Math.max(0, (frame.width - actualWidth) / 2)}px`;
      entry.node.style.top = `${Math.max(0, (frame.height - actualHeight) / 2)}px`;
      return;
    }
    const top = clamp(frame.topbarBottom - frame.top, 0, frame.height);
    entry.node.style.left = "0px";
    entry.node.style.top = `${top}px`;
    entry.node.style.width = `${frame.width}px`;
    entry.node.style.height = `${Math.max(0, frame.height - top)}px`;
  }

  function refreshGeometry() {
    measureLayout();
    for (const entry of windows.values()) {
      entry.geometryKey = "";
      applyGeometry(entry);
    }
  }

  function updateControls(entry) {
    const wasRequired = entry.required;
    entry.required = requiredSticker(entry.activity);
    if (entry.required) entry.minimized = false;
    entry.node.classList.toggle("required", entry.required);
    const ariaModal = String(entry.required);
    if (entry.node.getAttribute("aria-modal") !== ariaModal) entry.node.setAttribute("aria-modal", ariaModal);
    if (entry.min.hidden !== entry.required) entry.min.hidden = entry.required;
    if (entry.close.hidden !== entry.required) entry.close.hidden = entry.required;
    if (entry.node.hidden !== entry.minimized) entry.node.hidden = entry.minimized;
    if (entry.iframe.title !== entry.activity.title) entry.iframe.title = entry.activity.title;
    if (wasRequired !== entry.required) {
      entry.geometryKey = "";
      if (entry.node.isConnected) applyGeometry(entry);
    }
    syncPill(entry);
    if (activeEntry === entry) syncTitlebar();
  }

  function restoreActivity(entry) {
    if (entry.required || !entry.minimized) return;
    entry.minimized = false;
    bringToFront(entry);
    updateControls(entry);
    applyGeometry(entry);
    sendState(entry);
    syncMaximized();
    entry.node.focus({ preventScroll: true });
  }

  function minimizeActivity(entry) {
    if (entry.required || entry.minimized) return;
    bringToFront(entry);
    entry.minimized = true;
    updateControls(entry);
    activeEntry = pickActive();
    syncMaximized();
  }

  function removeWindow(id) {
    const entry = windows.get(id);
    if (!entry) return;
    entry.node.remove();
    entry.pill?.remove();
    windows.delete(id);
    if (activeEntry === entry) activeEntry = pickActive();
    syncMaximized();
  }

  async function closeActivity(entry, bridgeType = "activity.cancel") {
    if (requiredSticker(entry.activity) || entry.closing) return;
    entry.closing = true;
    entry.close.disabled = true;
    syncTitlebar();
    try {
      const flush = await flushActivity(entry);
      if (!flush.ok && !flush.timedOut) {
        onToast(flush.message || "The whiteboard could not be saved before closing.", "error");
        return;
      }
      if (!flush.ok && flush.timedOut) {
        onToast(flush.message || "The whiteboard did not respond before closing.", "error");
      }
      await onActivityBridge(entry.activity, bridgeType);
    } catch (error) {
      onToast(error instanceof Error ? error.message : String(error), "error");
    } finally {
      entry.closing = false;
      entry.close.disabled = false;
      syncTitlebar();
    }
  }

  let flushSequence = 0;
  const flushWaiters = new Map();

  function flushActivity(entry) {
    if (entry.activity.kind !== "whiteboard" || !entry.iframe.contentWindow) {
      return Promise.resolve({ ok: true });
    }
    const requestId = `flush-${Date.now()}-${++flushSequence}`;
    return new Promise(resolve => {
      const timer = window.setTimeout(() => {
        flushWaiters.delete(requestId);
        resolve({ ok: false, timedOut: true, message: "The whiteboard did not respond before closing." });
      }, 6000);
      flushWaiters.set(requestId, { resolve, timer });
      entry.iframe.contentWindow.postMessage({
        type: "tinyrooms.host.before-close",
        activityId: entry.activity.id,
        requestId,
      }, window.location.origin);
    });
  }

  function makeWindow(activity) {
    const node = document.createElement("section");
    node.className = "activity-window reveal";
    node.setAttribute("role", "dialog");
    node.tabIndex = -1;
    node.innerHTML = `
      <header class="activity-titlebar" aria-label="Activity window">
        <div class="activity-title">
          <strong></strong>
          <span class="activity-subtitle"></span>
        </div>
        <div class="activity-controls">
          <button type="button" class="quiet activity-min" aria-label="Minimize activity" title="Minimize activity">—</button>
          <button type="button" class="quiet activity-close" aria-label="Close activity" title="Close activity">✕</button>
        </div>
      </header>
      <div class="activity-body">
        <iframe referrerpolicy="same-origin" sandbox="allow-scripts allow-same-origin allow-forms"></iframe>
      </div>
    `;
    const entry = {
      activity,
      node,
      iframe: node.querySelector("iframe"),
      title: node.querySelector("strong"),
      subtitle: node.querySelector(".activity-subtitle"),
      min: node.querySelector(".activity-min"),
      close: node.querySelector(".activity-close"),
      minimized: false,
      height: activity.kind === "sticker-designer" ? 640 : 560,
      geometryKey: "",
      hostSignature: null,
    };
    if (pillRoot) {
      entry.pill = document.createElement("button");
      entry.pill.type = "button";
      entry.pill.className = "activity-pill";
      entry.pill.hidden = true;
      entry.pill.onclick = () => restoreActivity(entry);
      pillRoot.append(entry.pill);
    }
    entry.title.textContent = activity.title;
    entry.title.id = `activity-title-${++titleSequence}`;
    node.setAttribute("aria-labelledby", entry.title.id);
    updateControls(entry);
    const iframeControls = () => [...(entry.iframe.contentDocument?.querySelectorAll(
      'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], [tabindex]:not([tabindex="-1"])',
    ) || [])].filter(element => !element.closest("[hidden], [inert]") && element.getClientRects().length);
    node.addEventListener("keydown", event => {
      if (!entry.required || event.key !== "Tab") return;
      const controls = iframeControls();
      event.preventDefault();
      if (controls.length) controls[event.shiftKey ? controls.length - 1 : 0].focus();
    });
    entry.iframe.addEventListener("load", () => {
      const iframeDocument = entry.iframe.contentDocument;
      if (!iframeDocument) {
        onToast("The activity must load from this Tinyrooms host.", "error");
        return;
      }
      iframeDocument.addEventListener("keydown", event => {
        if (!entry.required || event.key !== "Tab") return;
        const controls = iframeControls();
        const first = controls[0];
        const last = controls.at(-1);
        if (!first) {
          event.preventDefault();
          node.focus();
        } else if ((event.shiftKey && iframeDocument.activeElement === first) || (!event.shiftKey && iframeDocument.activeElement === last)) {
          event.preventDefault();
          (event.shiftKey ? last : first).focus();
        }
      });
    });
    entry.iframe.src = activity.iframeUrl;
    node.addEventListener("pointerdown", () => bringToFront(entry));
    node.addEventListener("focusin", () => bringToFront(entry));
    entry.min.onclick = () => minimizeActivity(entry);
    entry.close.onclick = () => {
      void closeActivity(entry);
    };
    layer.append(node);
    windows.set(activity.id, entry);
    applyGeometry(entry);
    bringToFront(entry);
    syncMaximized();
    return entry;
  }

  function replyToActivity(entry, requestId, { ok, message, payload = null, state = null }) {
    entry.iframe.contentWindow?.postMessage({
      type: "tinyrooms.host.result",
      activityId: entry.activity.id,
      requestId,
      ok,
      message,
      payload,
      state,
    }, window.location.origin);
  }

  function errorMessage(error) {
    return error instanceof Error ? error.message : String(error);
  }

  window.addEventListener("message", async event => {
    if (event.origin !== window.location.origin || !event.data || typeof event.data.type !== "string") return;
    const entry = [...windows.values()].find(item => item.iframe.contentWindow === event.source);
    if (!entry) return;
    if (event.data.activityId && event.data.activityId !== entry.activity.id) return;
    if (event.data.type === "tinyrooms.activity.ready") {
      try {
        await onActivityBridge(entry.activity, "activity.ready");
      } catch (error) {
        onToast(`Activity could not report ready: ${error instanceof Error ? error.message : String(error)}`, "error");
      }
      sendState(entry, { force: true });
      return;
    }
    if (event.data.type === "tinyrooms.activity.before-close-result") {
      const waiter = flushWaiters.get(event.data.requestId);
      if (waiter) {
        window.clearTimeout(waiter.timer);
        flushWaiters.delete(event.data.requestId);
        waiter.resolve({
          ok: event.data.ok !== false,
          message: String(event.data.message || ""),
        });
      }
      return;
    }
    if (event.data.type === "tinyrooms.activity.command") {
      try {
        const result = await onCommand(String(event.data.command || ""));
        const silent = isSilentEnvelope(result) || isSilentActivityCommand(event.data.command);
        replyToActivity(entry, event.data.requestId, {
          ok: true,
          message: result?.message || "Done.",
          payload: result?.payload || null,
          state: silent ? null : hostPayload(getState(), entry.activity),
        });
      } catch (error) {
        replyToActivity(entry, event.data.requestId, {
          ok: false,
          message: errorMessage(error),
          state: isSilentActivityCommand(event.data.command) ? null : hostPayload(getState(), entry.activity),
        });
      }
      return;
    }
    if (event.data.type === "tinyrooms.activity.result") {
      try {
        const response = await onActivityBridge(entry.activity, "activity.result", {
          result: event.data.result,
          token: entry.activity.token,
        });
        replyToActivity(entry, event.data.requestId, {
          ok: true,
          message: "Result recorded.",
          payload: {
            records: response.records || null,
            recorded: Boolean(response.recorded),
            seconds: response.seconds ?? null,
          },
          state: hostPayload(getState(), entry.activity),
        });
      } catch (error) {
        replyToActivity(entry, event.data.requestId, {
          ok: false,
          message: errorMessage(error),
          state: hostPayload(getState(), entry.activity),
        });
      }
      return;
    }
    if (event.data.type === "tinyrooms.activity.surface.save") {
      try {
        const response = await onActivityBridge(entry.activity, "activity.surface", {
          content: event.data.content || {},
        });
        replyToActivity(entry, event.data.requestId, {
          ok: true,
          message: "Whiteboard saved.",
          payload: { surface: response.surface || null },
          state: hostPayload(getState(), entry.activity),
        });
      } catch (error) {
        replyToActivity(entry, event.data.requestId, {
          ok: false,
          message: errorMessage(error),
          state: hostPayload(getState(), entry.activity),
        });
      }
      return;
    }
    if (event.data.type === "tinyrooms.activity.sticker.confirm") {
      try {
        const selection = { sticker: String(event.data.sticker || "") };
        if (typeof event.data.image === "string" && event.data.image) selection.image = event.data.image;
        if (event.data.design && typeof event.data.design === "object") selection.design = event.data.design;
        await onStickerConfirm(selection);
        replyToActivity(entry, event.data.requestId, {
          ok: true,
          message: "Sticker confirmed.",
          state: hostPayload(getState(), getState().activities[0] || null),
        });
      } catch (error) {
        replyToActivity(entry, event.data.requestId, {
          ok: false,
          message: errorMessage(error),
          state: hostPayload(getState(), entry.activity),
        });
      }
      return;
    }
    if (event.data.type === "tinyrooms.activity.attention") {
      try {
        const response = await onActivityBridge(entry.activity, "activity.attention", { message: String(event.data.message || "") });
        entry.activity = response.activity || entry.activity;
      } catch (error) {
        onToast(`Activity attention could not be saved: ${error instanceof Error ? error.message : String(error)}`, "error");
        entry.subtitle.textContent = "Attention could not be saved";
        return;
      }
      entry.subtitle.textContent = String(event.data.message || "Needs attention");
      syncPill(entry);
      if (activeEntry === entry) syncTitlebar();
      onToast(String(event.data.message || `${entry.activity.title} needs attention.`), "info");
      return;
    }
    if (event.data.type === "tinyrooms.activity.close") {
      await closeActivity(entry, event.data.reason === "complete" ? "activity.complete" : "activity.cancel");
    }
  });

  measureLayout();
  const layerObserver = new ResizeObserver(refreshGeometry);
  layerObserver.observe(layer);
  const topbar = document.querySelector(".topbar");
  const topbarObserver = topbar ? new ResizeObserver(refreshGeometry) : null;
  topbarObserver?.observe(topbar);
  if (titlebar?.root) {
    titlebar.min.onclick = () => {
      const entry = toolbarEntry();
      if (entry) minimizeActivity(entry);
    };
    titlebar.close.onclick = () => {
      const entry = toolbarEntry();
      if (entry) void closeActivity(entry);
    };
  }

  return {
    streamActivityDelta(kind, delta) {
      for (const entry of windows.values()) {
        if (String(entry.activity?.kind || "") !== String(kind || "")) continue;
        sendDelta(entry, kind, delta);
      }
    },
    async sync(activities) {
      const nextIds = new Set((activities || []).map(activity => activity.id));
      for (const id of [...windows.keys()]) {
        if (!nextIds.has(id)) removeWindow(id);
      }
      for (const activity of activities || []) {
        const entry = windows.get(activity.id) || makeWindow(activity);
        entry.activity = activity;
        if (entry.title.textContent !== activity.title) entry.title.textContent = activity.title;
        const subtitle = activity.attention ? "Needs attention" : "";
        if (entry.subtitle.textContent !== subtitle) entry.subtitle.textContent = subtitle;
        entry.node.classList.toggle("attention", Boolean(activity.attention));
        updateControls(entry);
        const nextUrl = new URL(activity.iframeUrl, window.location.origin).href;
        if (entry.iframe.src !== nextUrl) entry.iframe.src = nextUrl;
        applyGeometry(entry);
        sendState(entry);
      }
      syncMaximized();
      syncModal();
    },
  };
}
