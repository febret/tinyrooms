/*
 * Zero-build boot guard for Tinyrooms.
 *
 * The application entrypoint is an ES module, which older engines silently
 * ignore, leaving an empty shell. This file is ES5-only so it can still run
 * there and render a readable diagnostic instead of a blank page.
 */
(function () {
  "use strict";

  var BOOT_TIMEOUT_MS = 20000;
  var POLL_INTERVAL_MS = 250;
  var shown = false;
  var captures = [];
  var pollTimer = null;
  var timeoutTimer = null;

  var PROBES = [
    ["ES modules", "92", function () { return "noModule" in document.createElement("script"); }],
    ["Promise", "32", function () { return typeof window.Promise === "function"; }],
    ["fetch", "42", function () { return typeof window.fetch === "function"; }],
    ["Object.fromEntries", "73", function () { return typeof Object.fromEntries === "function"; }],
    ["Promise.allSettled", "76", function () { return typeof Promise.allSettled === "function"; }],
    ["String.replaceAll", "85", function () { return typeof String.prototype.replaceAll === "function"; }],
    ["structuredClone", "98", function () { return typeof window.structuredClone === "function"; }],
    ["ResizeObserver", "64", function () { return typeof window.ResizeObserver === "function"; }],
    ["WebGL", "9", function () {
      var canvas = document.createElement("canvas");
      return Boolean(canvas.getContext("webgl2") || canvas.getContext("webgl"));
    }]
  ];

  function textOf(value) {
    return value === null || value === undefined ? "" : String(value);
  }

  function addCapture(kind, message, source, stack) {
    captures.push({ kind: textOf(kind), message: textOf(message), source: textOf(source), stack: textOf(stack) });
  }

  function appHasBooted() {
    var app = document.getElementById("app");
    var auth = app ? app.getAttribute("data-auth") : "";
    return Boolean(auth) && auth !== "booting";
  }

  function runProbes() {
    var results = [];
    for (var i = 0; i < PROBES.length; i++) {
      var entry = PROBES[i];
      var supported = false;
      var detail = "";
      try {
        supported = Boolean(entry[2]());
      } catch (error) {
        detail = error && error.message ? error.message : textOf(error);
      }
      results.push({ label: entry[0], minVersion: entry[1], supported: supported, detail: detail });
    }
    return results;
  }

  function element(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function addRow(list, label, value) {
    var row = element("li", "boot-guard-row");
    row.appendChild(element("span", "boot-guard-key", label));
    row.appendChild(element("span", "boot-guard-value", textOf(value)));
    list.appendChild(row);
  }

  function addSection(card, title) {
    var section = element("section", "boot-guard-section");
    section.appendChild(element("h2", null, title));
    var list = element("ul", "boot-guard-list");
    section.appendChild(list);
    card.appendChild(section);
    return list;
  }

  function leadFor(reason, missing) {
    if (reason === "modules") {
      return "This browser cannot run ES modules, which Tinyrooms requires. Update to a current Chrome, Edge, Firefox, or Safari.";
    }
    if (reason === "missing") {
      return "This browser is missing required JavaScript features: " + missing.join(", ") + ". Update your browser to continue.";
    }
    if (reason === "captured") {
      return "The application reported an error while starting. The details below may help identify the cause.";
    }
    if (reason === "module-load") {
      return "The application module could not be loaded. Check the network connection and try again.";
    }
    return "The application did not finish starting within " + Math.round(BOOT_TIMEOUT_MS / 1000) + " seconds. Reload the page or check the details below.";
  }

  function buildReport(reason, probes, missing) {
    var lines = ["Tinyrooms boot report", "Reason: " + reason, "URL: " + window.location.href];
    lines.push("User agent: " + navigator.userAgent);
    lines.push("Platform: " + textOf(navigator.platform));
    lines.push("Language: " + textOf(navigator.language));
    lines.push("Screen: " + window.screen.width + "x" + window.screen.height);
    lines.push("Pixel ratio: " + textOf(window.devicePixelRatio));
    lines.push("CPU cores: " + textOf(navigator.hardwareConcurrency));
    lines.push("Missing: " + (missing.length ? missing.join(", ") : "none"));
    lines.push("", "Feature probes:");
    for (var i = 0; i < probes.length; i++) {
      var probe = probes[i];
      lines.push("- " + probe.label + ": " + (probe.supported ? "supported" : "MISSING") + " (needs Chrome " + probe.minVersion + "+)" + (probe.detail ? " - " + probe.detail : ""));
    }
    lines.push("", "Reported errors:");
    if (!captures.length) {
      lines.push("- none captured");
    } else {
      for (var j = 0; j < captures.length; j++) {
        lines.push("- [" + captures[j].kind + "] " + captures[j].message + (captures[j].source ? " (" + captures[j].source + ")" : ""));
        if (captures[j].stack) lines.push(captures[j].stack);
      }
    }
    return lines.join("\n");
  }

  function copyReport(report, button) {
    function done() {
      button.textContent = "Copied";
      setTimeout(function () { button.textContent = "Copy details"; }, 2000);
    }
    function selectText() {
      var textarea = document.querySelector(".boot-guard-report");
      if (textarea && typeof textarea.select === "function") {
        textarea.focus();
        textarea.select();
      }
    }
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        navigator.clipboard.writeText(report).then(done, selectText);
        return;
      }
    } catch (error) {
      selectText();
      return;
    }
    selectText();
  }

  function showOverlay(reason) {
    if (shown) return;
    shown = true;
    var probes = runProbes();
    var missing = [];
    for (var i = 0; i < probes.length; i++) {
      if (!probes[i].supported) missing.push(probes[i].label);
    }
    var overlay = element("section", "boot-guard");
    overlay.id = "boot-guard";
    overlay.setAttribute("data-boot-guard", "visible");
    overlay.setAttribute("data-reason", reason);
    overlay.setAttribute("data-missing", missing.join(" "));
    overlay.setAttribute("role", "alertdialog");
    overlay.setAttribute("aria-labelledby", "boot-guard-title");
    var card = element("div", "boot-guard-card");
    overlay.appendChild(card);
    var heading = element("h1", null, "Tinyrooms can't start in this browser");
    heading.id = "boot-guard-title";
    card.appendChild(heading);
    card.appendChild(element("p", "boot-guard-lead", leadFor(reason, missing)));

    var browser = addSection(card, "Browser");
    addRow(browser, "User agent", navigator.userAgent);
    addRow(browser, "Platform", navigator.platform);
    var features = addSection(card, "Feature support");
    for (var probeIndex = 0; probeIndex < probes.length; probeIndex++) {
      addRow(features, probes[probeIndex].label, probes[probeIndex].supported ? "supported" : "MISSING");
    }
    var errors = addSection(card, "Reported error");
    if (!captures.length) {
      addRow(errors, "Error", "none captured");
    } else {
      for (var errorIndex = 0; errorIndex < captures.length; errorIndex++) {
        addRow(errors, captures[errorIndex].kind, captures[errorIndex].message);
      }
    }

    var report = buildReport(reason, probes, missing);
    var actions = element("div", "boot-guard-actions");
    var button = element("button", "boot-guard-copy", "Copy details");
    button.type = "button";
    button.onclick = function () { copyReport(report, button); };
    actions.appendChild(button);
    card.appendChild(actions);
    var textarea = element("textarea", "boot-guard-report");
    textarea.readOnly = true;
    textarea.setAttribute("aria-label", "Diagnostic report");
    textarea.value = report;
    card.appendChild(textarea);
    (document.body || document.documentElement).appendChild(overlay);
  }

  function evaluate() {
    if (shown || captures.length) {
      if (!captures.length) return;
      showOverlay("captured");
      return;
    }
    var probes = runProbes();
    var required = true;
    for (var i = 0; i < probes.length; i++) {
      if (probes[i].label === "ES modules") required = probes[i].supported;
    }
    if (!required) showOverlay("modules");
  }

  function start() {
    try {
      window.addEventListener("error", function (event) {
        addCapture("error", event && event.message, event && event.filename, event && event.error ? event.error.stack : "");
        if (!appHasBooted()) evaluate();
      }, false);
    } catch (error) { /* capture unavailable */ }
    try {
      window.addEventListener("unhandledrejection", function (event) {
        var reason = event ? event.reason : null;
        addCapture("unhandledrejection", reason && reason.message ? reason.message : textOf(reason), "", reason && reason.stack ? reason.stack : "");
      }, false);
    } catch (error) { /* capture unavailable */ }

    var entry = document.getElementById("tinyrooms-entry");
    if (entry && entry.addEventListener) {
      entry.addEventListener("error", function () {
        addCapture("module", "The application module script could not be loaded.", entry.getAttribute("src"), "");
        showOverlay("module-load");
      }, false);
    }

    if (!runProbes()[0].supported) {
      showOverlay("modules");
      return;
    }
    pollTimer = setInterval(function () {
      if (appHasBooted()) {
        if (pollTimer) clearInterval(pollTimer);
        if (timeoutTimer) clearTimeout(timeoutTimer);
        return;
      }
      evaluate();
    }, POLL_INTERVAL_MS);
    timeoutTimer = setTimeout(function () {
      if (!appHasBooted()) showOverlay("timeout");
    }, BOOT_TIMEOUT_MS);
  }

  if (document.body && document.getElementById("tinyrooms-entry")) {
    start();
  } else if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start, false);
  } else {
    start();
  }
})();
