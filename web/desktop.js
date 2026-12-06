"use strict";

const desktopActions = (() => {
  const element = (id) => document.getElementById(id);
  const dialog = element("actions");
  const form = element("actions-form");
  const confirmation = element("action-confirmation");
  const kind = element("action-kind");
  const target = element("action-target");
  const admin = element("action-admin");
  const status = element("action-status");
  const output = element("action-output");
  const run = element("action-run");
  let pending = null;
  let running = false;
  let sharedPage = null;
  const sites = {
    youtube: "https://www.youtube.com/", reddit: "https://www.reddit.com/",
    github: "https://github.com/", wikipedia: "https://www.wikipedia.org/",
    google: "https://www.google.com/", spotify: "https://open.spotify.com/",
    twitch: "https://www.twitch.tv/", gmail: "https://mail.google.com/",
    netflix: "https://www.netflix.com/", amazon: "https://www.amazon.com/",
  };

  function updateForm() {
    const labels = {
      open: ["Web address", "Leave blank to open the browser"],
      search: ["Search query", "What should I search for?"],
      command: ["Command", "For example, df -h"],
    };
    const [label, hint] = labels[kind.value];
    element("action-target-label").textContent = label;
    target.placeholder = hint;
    target.required = kind.value !== "open";
    element("action-admin-row").hidden = kind.value !== "command";
  }

  function review() {
    let text = target.value.trim();
    let elevated = false;
    if (kind.value === "command") {
      elevated = admin.checked || /^sudo(?:\s|$)/.test(text);
      text = text.replace(/^sudo(?:\s+--)?(?:\s+|$)/, "");
    }
    if (!text && kind.value !== "open") {
      status.textContent = "Enter the action details first.";
      return;
    }
    pending = {kind: kind.value, target: text, admin: elevated};
    const summaries = {
      open: "Open this address in your default browser?",
      search: "Search Google in your default browser?",
      command: elevated ? "Run this command as administrator? Linux will handle authentication." :
        "Run this command from the JARVIS project folder?",
    };
    element("action-summary").textContent = summaries[pending.kind];
    element("action-preview").textContent = text || "Google homepage";
    run.textContent = pending.kind === "command" ? "Run command" : "Open browser";
    status.textContent = "";
    form.hidden = true;
    confirmation.hidden = false;
    run.focus();
  }

  function show(action, reviewNow = true) {
    if (running) return;
    pending = null;
    kind.value = action?.kind ?? "open";
    target.value = action?.target ?? "";
    admin.checked = action?.admin ?? false;
    status.textContent = "";
    output.textContent = "";
    output.hidden = true;
    form.hidden = false;
    confirmation.hidden = true;
    updateForm();
    if (!dialog.open) dialog.showModal();
    if (action && reviewNow) review();
  }

  function parse(text) {
    text = text.replace(/^(?:(?:hey[, ]+)?jarvis[, ]+)?(?:(?:can|could|would) you\s+)?(?:please\s+)?/i, "");
    if (/^open (?:a |my |the |my default |the default )?browser[.!]?$/i.test(text)) {
      return {kind: "open", target: ""};
    }
    const open = text.match(/^(?:\/open\s+(.+)|open\s+(.+?)\s+in\s+(?:(?:my|the)\s+)?browser[.!]?)$/i);
    if (open) {
      const target = open[1] ?? open[2];
      const name = target.toLowerCase();
      return {kind: "open", target: Object.hasOwn(sites, name) ? sites[name] : target};
    }
    const named = text.match(/^(?:open|visit|go to|take me to)\s+([a-z]+)[.!]?$/i);
    if (named && Object.hasOwn(sites, named[1].toLowerCase())) {
      return {kind: "open", target: sites[named[1].toLowerCase()]};
    }
    // Spotify track links go to the native Spotify action in /api/chat.
    if (/^open\s+https:\/\/open\.spotify\.com\/(?:intl-[a-z-]+\/)?(?:embed\/)?track\/[0-9a-z]{22}(?:[?#]\S*)?[.!?]?$/i.test(text)) return null;
    const address = text.match(/^(?:open|visit|go to|take me to)\s+(https?:\/\/\S+|(?:[\w-]+\.)+[a-z]{2,}(?:\/\S*)?)[.!]?$/i);
    if (address) return {kind: "open", target: address[1]};
    const siteSearch = text.match(/^(?:search(?: for)?|look up|find)\s+(.+?)\s+(?:on|in)\s+(you\s*tube|reddit|github|wikipedia)(?:\.com|\.org)?[.!?]?$/i);
    if (siteSearch) return {kind: "search", target: siteSearch[1], site: siteSearch[2].toLowerCase().replace(/\s/g, "")};
    const siteFirst = text.match(/^(?:search\s+|(?:open|visit|go to)\s+)(you\s*tube|reddit|github|wikipedia)\s+(?:and\s+search\s+)?for\s+(.+?)\s*[.!?]?$/i);
    if (siteFirst) return {kind: "search", target: siteFirst[2], site: siteFirst[1].toLowerCase().replace(/\s/g, "")};
    const search = text.match(/^(?:search (?:(?:my|the) )?browser(?: for)?\s+(.+)|(?:search(?: for)?|look up|google)\s+(.+?)\s+in\s+(?:(?:my|the)\s+)?browser[.!]?)$/i);
    if (search) return {kind: "search", target: search[1] ?? search[2]};
    const command = text.match(/^(?:\/run\s+|run (?:the )?command\s+)([\s\S]+)$/i);
    if (command) return {kind: "command", target: command[1]};
    if (/^sudo\s+/i.test(text)) return {kind: "command", target: text.slice(5), admin: true};
    return null;
  }

  element("actions-open").addEventListener("click", () => show());
  kind.addEventListener("change", updateForm);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    review();
  });
  element("action-back").addEventListener("click", () => show(pending && {
    kind: pending.kind, target: pending.target, admin: pending.admin,
  }, false));

  function stopDismissal(event) {
    if (running) event.preventDefault();
  }
  async function execute(action, signal) {
    const response = await fetch("/api/desktop", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Jarvis-Action": "1"},
      body: JSON.stringify(action),
      signal,
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "The desktop action failed.");
    return result;
  }
  dialog.addEventListener("cancel", stopDismissal);
  run.addEventListener("click", async (event) => {
    if (!event.isTrusted || !pending || running) return;
    const action = pending;
    pending = null;
    running = true;
    confirmation.hidden = true;
    element("actions-close").disabled = true;
    status.textContent = action.admin ? "Waiting for the native Linux prompt and command…" :
      action.kind === "command" ? "Running command…" : "Opening browser…";
    try {
      const result = await execute(action);
      status.textContent = result.message;
      output.textContent = result.output || "";
      if (result.truncated) output.textContent += "\n[Output truncated]";
      output.hidden = !output.textContent;
    } catch (error) {
      status.textContent = error.message;
    } finally {
      running = false;
      element("actions-close").disabled = false;
      form.hidden = false;
    }
  });

  function clearPage() {
    sharedPage = null;
    element("shared-page").hidden = true;
    element("shared-title").textContent = "";
  }
  element("shared-remove").addEventListener("click", clearPage);
  document.addEventListener("jarvis:share-page", (event) => {
    if (typeof event.detail !== "string" || event.detail.length > 32_768) return;
    let page;
    try {
      page = JSON.parse(event.detail);
    } catch {
      return;
    }
    if (!page ||
        !["title", "url", "text"].every((key) => typeof page[key] === "string") ||
        !page.text.trim() || !/^https?:\/\//i.test(page.url)) return;
    sharedPage = {title: page.title.slice(0, 250), url: page.url.slice(0, 2048), text: page.text.slice(0, 6000)};
    element("shared-title").textContent = `Page attached · ${sharedPage.title || sharedPage.url}`;
    element("shared-page").hidden = false;
    event.preventDefault();
  });

  return {
    dialog, parse, show, execute, clearPage,
    takePage() {
      const page = sharedPage;
      clearPage();
      return page;
    },
  };
})();
