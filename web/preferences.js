// Global rules live in the local backend. Tab rules and pauses live only in this closure.
function summarizePreferences(globalRules, tabRules, pausedIds = new Set()) {
  const all = [...globalRules, ...tabRules];
  const total = all.length;
  const paused = globalRules.filter(r => r.enabled && pausedIds.has(r.id)).length;
  const disabled = all.filter(r => !r.enabled).length;
  const active = all.filter(r => r.enabled && !pausedIds.has(r.id)).length;
  const tab = tabRules.length;
  const global = globalRules.length;

  let summaryText = "No rules yet · Saved locally";
  let pillText = "0 rules";
  if (total) {
    const parts = [active + " active"];
    if (tab) parts.push(tab + " this tab");
    if (paused) parts.push(paused + " paused");
    if (disabled) parts.push(disabled + " off");
    summaryText = parts.join(" · ");

    const pillParts = [active + " active"];
    if (tab) pillParts.push(tab + " tab");
    if (paused) pillParts.push(paused + " paused");
    pillText = pillParts.join(" · ");
  }

  return {
    total,
    active,
    paused,
    disabled,
    tab,
    global,
    summaryText,
    pillText,
    manageLabel: total ? "Manage (" + total + ")" : "Manage",
    viewAllLabel: total ? "View all (" + total + ")" : "View all",
  };
}

function filterPreferences(entries, filters = {}, pausedIds = new Set(), tabIds = new Set()) {
  const query = (filters.query || "").trim().toLowerCase().replace(/\s+/g, " ");
  const kind = filters.kind || "all";
  const state = filters.state || "all";
  return entries.filter(rule => {
    if (kind !== "all" && rule.kind !== kind) return false;
    const isTab = tabIds.has(rule.id);
    const isPaused = !isTab && rule.enabled && pausedIds.has(rule.id);
    const isActive = rule.enabled && !isPaused;
    if (state === "active" && !isActive) return false;
    if (state === "global" && isTab) return false;
    if (state === "tab" && !isTab) return false;
    if (state === "inactive" && isActive) return false;
    if (query) {
      const normalized = rule.text.toLowerCase().replace(/\s+/g, " ");
      if (!normalized.includes(query)) return false;
    }
    return true;
  });
}

function applyRuleChange(rules, previous, next, shouldInclude) {
  const index = previous ? rules.indexOf(previous) : -1;
  if (index !== -1) {
    if (next && shouldInclude) {
      const updated = rules.slice();
      updated[index] = next;
      return updated;
    }
    return rules.filter(r => r !== previous);
  }
  if (next && shouldInclude) return [next, ...rules];
  return rules.slice();
}

function formatSavedNotice(isTab, isEdit = false) {
  if (isEdit) return "Preference updated";
  return isTab
    ? "Saved to My preferences · This tab only"
    : "Saved to My preferences · All sessions";
}

function createPreferences(apiFetch, options = {}) {
  const field = name => document.getElementById("preferences-" + name);
  const dialog = field("dialog");
  const form = field("form");
  const kind = field("kind");
  const match = field("match");
  const scope = field("scope");
  const text = field("text");
  const chars = field("chars");
  const error = field("error");
  const list = field("list");
  const openBtn = field("open");
  const searchInput = field("search");
  const kindFilterGroup = field("kind-filter");
  const stateFilter = field("state-filter");
  const filtersRow = field("filters");
  const summaryBar = field("summary-bar");
  const summaryText = field("summary-text");
  const resumeAllBtn = field("resume-all");
  const viewAllBtn = field("view-all");
  const url = "/api/writing-preferences";
  const names = {avoid: "Never", prefer: "Prefer", include: "Include when relevant"};
  const paused = new Set();
  const watchers = [];
  const subscribers = [];
  const saveListeners = [];
  window.addEventListener("focus", () => {
    if (!dialog.open && !saving) load();
  });
  let profile = {rules: []};
  let temporary = [];
  let editing, retry, fromSelection, saving = false;
  let searchQuery = "";
  let kindFilter = "all";
  let stateFilterValue = "all";
  let highlightedId = null;
  let highlightTimer = null;
  let confirmDeleteId = null;
  let confirmDeleteTimer = null;
  let syncPulseTimer = null;

  function all() { return [...profile.rules, ...temporary]; }
  function active(rule) { return rule.enabled && !paused.has(rule.id); }
  function currentSummary() { return summarizePreferences(profile.rules, temporary, paused); }

  function pulseOpenButton() {
    if (!openBtn) return;
    openBtn.classList.add("synced");
    clearTimeout(syncPulseTimer);
    syncPulseTimer = setTimeout(() => openBtn.classList.remove("synced"), 1500);
  }

  function clearDeleteConfirm() {
    confirmDeleteId = null;
    clearTimeout(confirmDeleteTimer);
    confirmDeleteTimer = null;
  }

  function setHighlight(ruleId) {
    highlightedId = ruleId || null;
    clearTimeout(highlightTimer);
    if (highlightedId) {
      highlightTimer = setTimeout(() => {
        highlightedId = null;
        const el = list?.querySelector(".pref-row.is-highlight");
        el?.classList.remove("is-highlight");
      }, 2400);
    }
  }

  function refresh() {
    const summary = currentSummary();
    field("count").textContent = summary.summaryText;
    if (viewAllBtn) viewAllBtn.textContent = summary.viewAllLabel;
    subscribers.forEach(update => update(summary));
    watchers.forEach(update => update());
  }

  async function load() {
    try {
      profile = await apiFetch(url, {cache: "no-store"});
      const globalIds = new Set(profile.rules.map(r => r.id));
      for (const id of [...paused]) {
        if (!globalIds.has(id)) paused.delete(id);
      }
      refresh();
      return true;
    } catch (e) {
      field("count").textContent = "Unavailable";
      error.textContent = e.message;
      return false;
    }
  }

  function button(label, action, style = "") {
    const el = document.createElement("button");
    el.type = "button";
    el.className = ("text-btn " + style).trim();
    el.textContent = label;
    el.onclick = action;
    return el;
  }

  function badge(label, style = "") {
    const el = document.createElement("span");
    el.className = ("pref-badge " + style).trim();
    el.textContent = label;
    return el;
  }

  function updateKindFilterUI() {
    if (!kindFilterGroup) return;
    kindFilterGroup.querySelectorAll("button[data-pref-kind]").forEach(btn => {
      btn.setAttribute("aria-pressed", String(btn.dataset.prefKind === kindFilter));
    });
  }

  function resetFilters() {
    searchQuery = "";
    kindFilter = "all";
    stateFilterValue = "all";
    if (searchInput) searchInput.value = "";
    if (stateFilter) stateFilter.value = "all";
    updateKindFilterUI();
  }

  function hasActiveFilters() {
    return Boolean(searchQuery.trim() || kindFilter !== "all" || stateFilterValue !== "all");
  }

  function ensureVisible(ruleId) {
    if (!ruleId) return;
    const tabIds = new Set(temporary.map(r => r.id));
    const visible = filterPreferences(
      all(),
      {query: searchQuery, kind: kindFilter, state: stateFilterValue},
      paused,
      tabIds,
    );
    if (!visible.some(r => r.id === ruleId)) resetFilters();
  }

  function scrollToHighlighted() {
    if (!highlightedId) return;
    const row = [...list.querySelectorAll(".pref-row")].find(el => el.dataset.ruleId === highlightedId);
    row?.scrollIntoView({block: "nearest", behavior: "smooth"});
  }

  function library() {
    error.textContent = text.value = "";
    form.classList.add("hidden");
    field("library").classList.remove("hidden");
    viewAllBtn?.classList.add("hidden");
    field("title").textContent = "My preferences";
    list.replaceChildren();

    const entries = all();
    const total = entries.length;
    const tabIds = new Set(temporary.map(r => r.id));
    const summary = currentSummary();

    searchInput?.classList.toggle("hidden", !total);
    filtersRow?.classList.toggle("hidden", !total);
    summaryBar?.classList.toggle("hidden", !total);

    if (!total) {
      const empty = document.createElement("p");
      empty.className = "pref-empty";
      empty.textContent = "No preferences yet. Select text in a prompt, draft, directions, or script — or click + Add preference — to save rules here.";
      list.append(empty);
      return;
    }

    const filtered = filterPreferences(
      entries,
      {query: searchQuery, kind: kindFilter, state: stateFilterValue},
      paused,
      tabIds,
    );

    if (summaryText) {
      summaryText.textContent = hasActiveFilters()
        ? `Showing ${filtered.length} of ${total} · ${summary.summaryText}`
        : `${total} ${total === 1 ? "rule" : "rules"} · ${summary.summaryText}`;
    }
    resumeAllBtn?.classList.toggle("hidden", summary.paused === 0);

    if (!filtered.length) {
      const empty = document.createElement("div");
      empty.className = "row pref-empty";
      const msg = document.createElement("span");
      msg.textContent = "No preferences match the current search or filter.";
      empty.append(msg, button("Clear filters", () => {
        resetFilters();
        library();
      }));
      list.append(empty);
      return;
    }

    for (const [type, name] of Object.entries(names)) {
      const group = filtered.filter(r => r.kind === type);
      if (!group.length) continue;
      const heading = document.createElement("h3");
      heading.textContent = name;
      const countBadge = document.createElement("span");
      countBadge.className = "pref-group-count";
      countBadge.textContent = String(group.length);
      heading.append(countBadge);
      list.append(heading);

      for (const rule of group) {
        const isTab = tabIds.has(rule.id);
        const isPaused = !isTab && rule.enabled && paused.has(rule.id);
        const row = document.createElement("div");
        row.className = "pref-row" +
          (!rule.enabled ? " is-off" : "") +
          (isPaused ? " is-paused" : "") +
          (highlightedId === rule.id ? " is-highlight" : "");
        row.dataset.ruleId = rule.id;

        const enabled = document.createElement("input");
        enabled.type = "checkbox";
        enabled.checked = rule.enabled;
        enabled.setAttribute("aria-label", (rule.enabled ? "Disable" : "Enable") + " preference");
        enabled.title = rule.enabled ? "Turn off this preference" : "Turn on this preference";
        enabled.onchange = async () => {
          clearDeleteConfirm();
          if (!await change(rule, {...rule, enabled: enabled.checked})) enabled.checked = rule.enabled;
        };

        const body = document.createElement("button");
        body.type = "button";
        body.className = "pref-body";
        body.title = "Click to edit preference";
        body.onclick = () => {
          clearDeleteConfirm();
          fromSelection = false;
          edit(rule);
        };

        const copy = document.createElement("span");
        copy.className = "pref-text";
        copy.textContent = rule.text;

        const meta = document.createElement("span");
        meta.className = "pref-meta";
        meta.append(badge(isTab ? "This tab" : "All sessions", isTab ? "is-tab" : ""));
        if (type === "avoid") {
          meta.append(badge(rule.match === "exact" ? "Exact wording" : "Idea", rule.match === "exact" ? "is-exact" : ""));
        }
        if (isPaused) meta.append(badge("Paused here", "is-paused"));
        if (!rule.enabled) meta.append(badge("Off", "is-off"));

        body.append(copy, meta);

        const actions = document.createElement("div");
        actions.className = "pref-actions";
        if (!isTab && rule.enabled) {
          actions.append(button(isPaused ? "Resume" : "Pause here", () => {
            clearDeleteConfirm();
            if (!paused.delete(rule.id)) paused.add(rule.id);
            refresh();
            library();
          }));
        } else if (isTab) {
          actions.append(button("Save globally", async () => {
            clearDeleteConfirm();
            const key = r => r.text.toLowerCase().replace(/\s+/g, " ");
            if (profile.rules.some(r => r.kind === rule.kind && r.match === rule.match && key(r) === key(rule))) {
              error.textContent = "This preference already exists in All sessions.";
              return;
            }
            if (await change(rule, rule, false)) {
              setHighlight(rule.id);
              pulseOpenButton();
              library();
              scrollToHighlighted();
            }
          }));
        }
        actions.append(button("Edit", () => {
          clearDeleteConfirm();
          fromSelection = false;
          edit(rule);
        }));

        const confirming = confirmDeleteId === rule.id;
        actions.append(button(confirming ? "Confirm?" : "Delete", () => {
          if (confirmDeleteId === rule.id) {
            clearDeleteConfirm();
            change(rule, null);
            return;
          }
          clearDeleteConfirm();
          confirmDeleteId = rule.id;
          library();
          confirmDeleteTimer = setTimeout(() => {
            confirmDeleteId = null;
            if (dialog.open && !field("library").classList.contains("hidden")) library();
          }, 4000);
        }, confirming ? "btn-confirm" : "btn-danger"));

        row.append(enabled, body, actions);
        list.append(row);
      }
    }
  }

  // Persist the global part first so failed saves never discard a tab rule.
  async function change(previous, next, tab = temporary.includes(previous), render = true) {
    if (saving) return false;
    saving = true;
    dialog.setAttribute("aria-busy", "true");
    try {
      if (profile.rules.includes(previous) || (next && !tab)) {
        const body = {...profile, rules: applyRuleChange(profile.rules, previous, next, !tab)};
        profile = await apiFetch(url, {method: "PUT", body: JSON.stringify(body)});
      }
      temporary = applyRuleChange(temporary, previous, next, tab);
      if (previous && (!next || tab || !next.enabled)) paused.delete(previous.id);
      refresh();
      if (render) library();
      return true;
    } catch (e) {
      error.textContent = e.message;
      return false;
    } finally {
      saving = false;
      dialog.removeAttribute("aria-busy");
    }
  }

  function updateChars() {
    const len = text.value.length;
    if (chars) {
      chars.textContent = len + " / 400";
      chars.classList.toggle("warn", len >= 360 && len <= 400);
      chars.classList.toggle("err", len > 400);
    }
    if (len <= 400 && error.textContent.startsWith("Shorten this selection")) {
      error.textContent = "";
    }
  }

  function explain() {
    const avoid = kind.value === "avoid";
    const exact = avoid && match.value === "exact";
    field("match-label").classList.toggle("hidden", !avoid);
    field("label").textContent = exact ? "Words to avoid" : avoid ? "Idea to avoid" : "What should the writer " + kind.value + "?";
    field("help").textContent = exact
      ? "Studio flags matching words in the editor, ignoring case and extra spaces."
      : avoid ? "Describe the unwanted idea. The model will try to avoid paraphrases too. Review the result."
        : "Describe what you want in your own words. Unrelated topics are skipped.";
  }

  function edit(rule, selection = "", type = "avoid") {
    clearDeleteConfirm();
    editing = rule;
    field("title").textContent = rule ? "Edit preference" : "Remember a preference";
    form.classList.remove("hidden");
    field("library").classList.add("hidden");
    viewAllBtn?.classList.toggle("hidden", !fromSelection);
    if (viewAllBtn) viewAllBtn.textContent = currentSummary().viewAllLabel;
    field("back").textContent = fromSelection ? "Cancel" : "Back to list";
    kind.value = rule?.kind || type;
    match.value = rule?.match || "concept";
    scope.value = temporary.includes(rule) ? "tab" : "global";
    text.value = rule?.text || selection;
    error.textContent = text.value.length > 400 ? "Shorten this selection to 400 characters or fewer." : "";
    field("retry").classList.toggle("hidden", !retry);
    field("save").classList.toggle("primary", !retry);
    explain();
    updateChars();
    text.focus();
  }

  async function open(selection = "", type, again) {
    retry = again;
    fromSelection = !!selection;
    clearDeleteConfirm();
    error.textContent = "";
    field("library").classList.add("hidden");
    form.classList.add("hidden");
    viewAllBtn?.classList.add("hidden");
    dialog.showModal();
    if (await load() && dialog.open) {
      if (selection) edit(null, selection, type);
      else library();
    }
  }

  async function openLibrary(highlightId = null, again = null) {
    retry = again;
    fromSelection = false;
    clearDeleteConfirm();
    error.textContent = "";
    field("library").classList.add("hidden");
    form.classList.add("hidden");
    viewAllBtn?.classList.add("hidden");
    dialog.showModal();
    if (await load() && dialog.open) {
      if (highlightId) {
        ensureVisible(highlightId);
        setHighlight(highlightId);
      }
      library();
      scrollToHighlighted();
    }
  }

  function notifySaved(payload) {
    let handled = false;
    for (const listener of saveListeners) {
      if (listener(payload) === true) handled = true;
    }
    if (!handled) options.onSaved?.(payload);
  }

  openBtn.onclick = () => open();
  field("add").onclick = () => {
    fromSelection = false;
    edit(null);
  };
  field("back").onclick = () => fromSelection ? dialog.close() : library();
  viewAllBtn?.addEventListener("click", () => {
    fromSelection = false;
    library();
  });
  field("close").onclick = () => dialog.close();
  searchInput?.addEventListener("input", () => {
    searchQuery = searchInput.value;
    clearDeleteConfirm();
    library();
  });
  kindFilterGroup?.addEventListener("click", event => {
    const btn = event.target.closest("button[data-pref-kind]");
    if (!btn) return;
    kindFilter = btn.dataset.prefKind;
    updateKindFilterUI();
    clearDeleteConfirm();
    library();
  });
  stateFilter?.addEventListener("change", () => {
    stateFilterValue = stateFilter.value;
    clearDeleteConfirm();
    library();
  });
  resumeAllBtn?.addEventListener("click", () => {
    paused.clear();
    refresh();
    library();
  });
  text.addEventListener("input", updateChars);
  text.addEventListener("keydown", event => {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      event.preventDefault();
      form.requestSubmit(field("save"));
    }
  });
  dialog.oncancel = event => { if (saving) event.preventDefault(); };
  dialog.onclose = () => {
    clearDeleteConfirm();
    list.replaceChildren();
    text.value = "";
    editing = retry = null;
  };
  kind.onchange = match.onchange = explain;
  form.onsubmit = async event => {
    event.preventDefault();
    const again = event.submitter === field("retry") && retry;
    const isEdit = Boolean(editing);
    const isTab = scope.value === "tab";
    const rule = {
      id: editing?.id || crypto.randomUUID(),
      kind: kind.value,
      text: text.value.trim(),
      match: kind.value === "avoid" ? match.value : "concept",
      enabled: editing?.enabled ?? true,
    };
    if (!rule.text || rule.text.length > 400) {
      error.textContent = "Use between 1 and 400 characters.";
      return;
    }
    const key = r => r.text.toLowerCase().replace(/\s+/g, " ");
    if (all().some(r => r !== editing && rule.kind === r.kind && rule.match === r.match && key(rule) === key(r))) {
      error.textContent = "This preference already exists.";
      return;
    }
    if (await change(editing, rule, isTab, false)) {
      pulseOpenButton();
      if (again || fromSelection) {
        dialog.close();
        if (again) again();
        else notifySaved({ruleId: rule.id, isTab, isEdit, text: formatSavedNotice(isTab, isEdit)});
      } else {
        ensureVisible(rule.id);
        setHighlight(rule.id);
        library();
        scrollToHighlighted();
      }
    }
  };

  function watch(editor, again) {
    const tools = document.createElement("div");
    tools.className = "row preference-tools hidden";
    const warning = button("", () => {
      editor.focus();
      editor.setSelectionRange(hit.index, hit.index + hit[0].length);
    });
    warning.className = "preference-warning hidden";
    const selection = () => editor.value.slice(editor.selectionStart, editor.selectionEnd).trim();
    for (const [type, label] of [["avoid", "Avoid this"], ["prefer", "Prefer this"], ["include", "Include this"]]) {
      tools.append(button(label, () => open(selection(), type, again)));
    }
    const manage = button(currentSummary().manageLabel, () => openLibrary(null, again), "pref-tools-manage");
    tools.append(manage);
    subscribers.push(summary => { manage.textContent = summary.manageLabel; });
    editor.after(tools, warning);
    const showTools = () => tools.classList.toggle("hidden", editor.readOnly || editor.disabled || !selection());
    for (const event of ["select", "keyup", "click", "selectionchange"]) editor.addEventListener(event, showTools);
    let hit;
    function check() {
      showTools();
      hit = firstExcludedWording(editor.value, all().filter(active));
      warning.classList.toggle("hidden", !hit);
      if (hit) {
        const line = editor.value.slice(0, hit.index).split("\n").length;
        warning.textContent = "Excluded wording on line " + line + " · Select to review";
      }
    }
    watchers.push(check);
    editor.addEventListener("input", check);
    return check;
  }

  function subscribe(listener) {
    subscribers.push(listener);
    listener(currentSummary());
  }

  function onSave(listener) {
    saveListeners.push(listener);
  }

  return {
    open,
    openLibrary,
    load,
    watch,
    subscribe,
    onSave,
    request: () => ({session_rules: temporary, paused_rules: [...paused]}),
  };
}

// Match whole words in the editor, including across line breaks. Never put the rule in a warning.
function firstExcludedWording(value, rules) {
  let first = null;
  for (const rule of rules) {
    if (rule.kind !== "avoid" || rule.match !== "exact") continue;
    const words = rule.text.replace(/[.*+?^$(){}|[\]\\]/g, "\\$&").replace(/\s+/g, "\\s+");
    const left = /^[\p{L}\p{N}]/u.test(rule.text) ? "(?<![\\p{L}\\p{N}])" : "";
    const right = /[\p{L}\p{N}]$/u.test(rule.text) ? "(?![\\p{L}\\p{N}])" : "";
    const hit = new RegExp(left + words + right, "iu").exec(value);
    if (hit && (!first || hit.index < first.index)) first = hit;
  }
  return first;
}
