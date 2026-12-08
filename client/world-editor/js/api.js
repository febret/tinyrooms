import { createToolApi } from "../../shared/tool-api.js";

const { request, loadSession: loadToolSession } = createToolApi();

export { loadToolSession as loadSession };

export function loadDraft() {
  return request("GET", "/api/world-editor/draft");
}

export function saveDraft(draft) {
  return request("PUT", "/api/world-editor/draft", { draft });
}

export function discardDraft() {
  return request("POST", "/api/world-editor/discard", {});
}

export function validateDraft(draft) {
  return request("POST", "/api/world-editor/validate", { draft });
}

export function publishDraft(draft, confirm = false) {
  return request("POST", "/api/world-editor/publish", { draft, confirm });
}

export function resetRoom(roomId) {
  return request("POST", "/api/world-editor/reset-room", { room_id: roomId });
}

export function resetAllRooms() {
  return request("POST", "/api/world-editor/reset-rooms", {});
}
