import { withBase } from "../app/js/base-path.js";

const JSON_HEADERS = { "Content-Type": "application/json" };

/**
 * Create a CSRF-aware JSON client for a standalone editor tool.
 * Each tool keeps only its endpoint one-liners.
 */
export function createToolApi() {
  let csrfToken = "";

  async function request(method, url, payload) {
    const headers = { ...JSON_HEADERS };
    if (method !== "GET" && csrfToken) headers["X-CSRF-Token"] = csrfToken;
    const response = await fetch(withBase(url), {
      method,
      headers,
      credentials: "same-origin",
      body: payload === undefined ? undefined : JSON.stringify(payload),
    });
    let body = null;
    try {
      body = await response.json();
    } catch {
      body = null;
    }
    if (!response.ok) {
      const error = new Error(body?.message || body?.detail || `Request failed (${response.status})`);
      error.status = response.status;
      error.body = body || {};
      throw error;
    }
    return body;
  }

  async function loadSession() {
    const body = await request("GET", "/api/session");
    csrfToken = body?.csrf_token || "";
    return body;
  }

  return { request, loadSession };
}
