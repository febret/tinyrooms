import { createToolApi } from "../../shared/tool-api.js";

const { request, loadSession } = createToolApi();

export { loadSession };

export function loadCatalog() {
  return request("GET", "/api/prop-editor/catalog");
}

export function loadProp(kind, source, propId) {
  const query = new URLSearchParams({ kind, source, prop_id: propId });
  return request("GET", `/api/prop-editor/prop?${query}`);
}

export function saveProp(payload) {
  return request("PUT", "/api/prop-editor/prop", payload);
}

export function loadEffects() {
  return request("GET", "/api/prop-editor/effects");
}

export function loadEffect(effectId) {
  const query = new URLSearchParams({ effect_id: effectId });
  return request("GET", `/api/prop-editor/effect?${query}`);
}

export function saveEffect(payload) {
  return request("PUT", "/api/prop-editor/effect", payload);
}

export function reloadWorld() {
  return request("POST", "/api/prop-editor/reload", {});
}
