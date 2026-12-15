// Global rules live in the local backend. Tab rules and pauses live only in this closure.
const DEFAULT_PREFERENCE_STRENGTH = {prefer: 5, include: 7};

function normalizeStrength(kind, value) {
  if (kind === "avoid") return null;
  const parsed = Number(value);
  if (Number.isInteger(parsed)) return Math.min(10, Math.max(0, parsed));
  return DEFAULT_PREFERENCE_STRENGTH[kind] ?? 5;
}

function describeStrength(value) {
  const n = Math.min(10, Math.max(0, Math.round(Number(value) || 0)));
  if (n === 0) return "0 / 10 · Neutral";
  if (n <= 3) return n + " / 10 · Subtle";
  if (n <= 6) return n + " / 10 · Moderate";
  if (n <= 9) return n + " / 10 · Strong";
  return "10 / 10 · Same as prompt";
}

function isRuleNeutral(rule) {
  return rule.kind !== "avoid" && normalizeStrength(rule.kind, rule.strength) === 0;
}

function isRuleActive(rule, pausedIds = new Set()) {
  return Boolean(rule.enabled) && !pausedIds.has(rule.id) && !isRuleNeutral(rule);
}

function summarizePreferences(globalRules, tabRules, pausedIds = new Set()) {
  const all = [...globalRules, ...tabRules];
  const total = all.length;
  const paused = globalRules.filter(r => r.enabled && pausedIds.has(r.id)).length;
  const disabled = all.filter(r => !r.enabled).length;
  const neutral = all.filter(r => r.enabled && !pausedIds.has(r.id) && isRuleNeutral(r)).length;
  const active = all.filter(r => isRuleActive(r, pausedIds)).length;
  const tab = tabRules.length;
  const global = globalRules.length;

  let summaryText = "No rules yet · Saved locally";
  let pillText = "0 rules";
  if (total) {
    const parts = [active + " active"];
    if (tab) parts.push(tab + " this tab");
    if (neutral) parts.push(neutral + " neutral");
    if (paused) parts.push(paused + " paused");
    if (disabled) parts.push(disabled + " off");
    summaryText = parts.join(" · ");

    const pillParts = [active + " active"];
    if (tab) pillParts.push(tab + " tab");
    if (neutral) pillParts.push(neutral + " neutral");
    if (paused) pillParts.push(paused + " paused");
    pillText = pillParts.join(" · ");
  }

  return {
    total,
    active,
    neutral,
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
    const isActive = isRuleActive(rule, pausedIds);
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
  const index = previous
    ? rules.findIndex(r => r === previous || (r.id && r.id === previous.id))
    : -1;
  if (index !== -1) {
    if (next && shouldInclude) {
      const updated = rules.slice();
      updated[index] = next;
      return updated;
    }
    return rules.filter((_, i) => i !== index);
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

function normalizeRule(rule) {
  return {
    ...rule,
    match: rule.kind === "avoid" ? (rule.match || "concept") : "concept",
    strength: normalizeStrength(rule.kind, rule.strength),
  };
}

function createPreferences(apiFetch, options = {}) {
  const field = name => document.getElementById("preferences-" + name);
  const dialog = field("dialog");
  const form = field("form");
  const kind = field("kind");
  const match = field("match");
  const scope = field("scope");
  const strengthField = field("strength-field");
  const strengthInput = field("strength");
  const strengthOut = field("strength-out");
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
  const saveStatus = field("save-status");
  const doneBtn = field("done");
  const applyBtn = field("apply");
  const saveManageBtn = field("save-manage");
  const url = "/api/writing-preferences";
  const names = {avoid: "Never", prefer: "Prefer", include: "Include when relevant"};
  const paused = new Set();
  const watchers = [];
  const subscribers = [];
  const saveListeners = [];
  window.addEventListener("focus", () => {
    if (!dialog.open && !saveInFlight && !saveDirty) load();
  });
  let profile = {version: 1, revision: 0, rules: []};
  let temporary = [];
  let editing = null;
  let generateAction = null;
  let fromSelection = false;
  let strengthTouched = false;
  let searchQuery = "";
  let kindFilter = "all";
  let stateFilterValue = "all";
  let highlightedId = null;
  let highlightTimer = null;
  let confirmDeleteId = null;
  let confirmDeleteTimer = null;
  let syncPulseTimer = null;

  // Non-blocking coalesced save queue so users can dial multiple sliders/toggles freely.
  let saveDirty = false;
  let saveInFlight = null;
  let saveDebounceTimer = null;
  let lastSaveError = null;

  function all() { return [...profile.rules, ...temporary]; }
  function active(rule) { return isRuleActive(rule, paused); }
  function currentSummary() { return summarizePreferences(profile.rules, temporary, paused); }

  function resolveAction(actionOrGetter) {
    const resolved = typeof actionOrGetter === "function" ? actionOrGetter() : actionOrGetter;
    if (resolved && typeof resolved === "object" && typeof resolved.run === "function") return resolved;
    return null;
  }

  function setSaveStatus(message, isError = false) {
    if (!saveStatus) return;
    saveStatus.textContent = message;
    saveStatus.classList.toggle("err", isError);
  }

  function updateFooter() {
    if (!applyBtn) return;
    const hasAction = Boolean(generateAction?.run);
    applyBtn.classList.toggle("hidden", !hasAction);
    if (hasAction) {
      applyBtn.textContent = generateAction.label || "Create new draft";
      applyBtn.disabled = Boolean(generateAction.disabled);
      applyBtn.title = generateAction.title || "";
    }
    if (doneBtn) doneBtn.classList.toggle("primary", !hasAction);
  }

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

  function updateSummaryBar() {
    const entries = all();
    const total = entries.length;
    if (!total || !summaryText) return;
    const tabIds = new Set(temporary.map(r => r.id));
    const summary = currentSummary();
    const filtered = filterPreferences(
      entries,
      {query: searchQuery, kind: kindFilter, state: stateFilterValue},
      paused,
      tabIds,
    );
    summaryText.textContent = hasActiveFilters()
      ? `Showing ${filtered.length} of ${total} · ${summary.summaryText}`
      : `${total} ${total === 1 ? "rule" : "rules"} · ${summary.summaryText}`;
    resumeAllBtn?.classList.toggle("hidden", summary.paused === 0);
  }

  async function load() {
    try {
      const loaded = await apiFetch(url, {cache: "no-store"});
      profile = {
        ...loaded,
        rules: (loaded.rules || []).map(normalizeRule),
      };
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

  async function drainSaveQueue() {
    if (saveInFlight) return saveInFlight;
    saveInFlight = (async () => {
      while (saveDirty) {
        saveDirty = false;
        lastSaveError = null;
        setSaveStatus("Saving…");
        const payload = {
          version: profile.version ?? 1,
          revision: profile.revision ?? 0,
          rules: profile.rules.map(normalizeRule),
        };
        try {
          const saved = await apiFetch(url, {method: "PUT", body: JSON.stringify(payload)});
          profile = {
            ...saved,
            rules: saveDirty ? profile.rules : (saved.rules || []).map(normalizeRule),
          };
          error.textContent = "";
          if (!saveDirty) {
            setSaveStatus("Saved locally");
            pulseOpenButton();
          }
        } catch (e) {
          lastSaveError = e;
          saveDirty = false;
          error.textContent = e.message;
          setSaveStatus("Could not save changes", true);
          break;
        }
      }
    })();
    try {
      await saveInFlight;
    } finally {
      saveInFlight = null;
      if (saveDirty) return drainSaveQueue();
    }
    return !lastSaveError;
  }

  function scheduleGlobalSave(immediate = false) {
    saveDirty = true;
    lastSaveError = null;
    setSaveStatus("Saving…");
    clearTimeout(saveDebounceTimer);
    saveDebounceTimer = null;
    if (immediate) return drainSaveQueue();
    saveDebounceTimer = setTimeout(() => {
      saveDebounceTimer = null;
      drainSaveQueue();
    }, 220);
    return null;
  }

  async function flushSaves() {
    if (saveDebounceTimer) {
      clearTimeout(saveDebounceTimer);
      saveDebounceTimer = null;
    }
    if (saveDirty || saveInFlight) {
      await drainSaveQueue();
    }
    return !lastSaveError;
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

  function renderRowMeta(meta, rule, isTab, isPaused) {
    meta.replaceChildren();
    meta.append(badge(isTab ? "This tab" : "All sessions", isTab ? "is-tab" : ""));
    if (rule.kind === "avoid") {
      meta.append(badge(rule.match === "exact" ? "Exact wording" : "Idea", rule.match === "exact" ? "is-exact" : ""));
    } else {
      const s = normalizeStrength(rule.kind, rule.strength);
      if (s === 0) meta.append(badge("Neutral (ignored)", "is-neutral"));
      else if (s === 10) meta.append(badge("Same as prompt", "is-core"));
    }
    if (isPaused) meta.append(badge("Paused here", "is-paused"));
    if (!rule.enabled) meta.append(badge("Off", "is-off"));
  }

  function library() {
    text.value = "";
    form.classList.add("hidden");
    field("library").classList.remove("hidden");
    viewAllBtn?.classList.add("hidden");
    field("title").textContent = "My preferences";
    updateFooter();
    if (!saveDirty && !saveInFlight && !lastSaveError) setSaveStatus("");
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
        const isNeutral = rule.enabled && !isPaused && isRuleNeutral(rule);
        const row = document.createElement("div");
        row.className = "pref-row" +
          (!rule.enabled ? " is-off" : "") +
          (isPaused ? " is-paused" : "") +
          (isNeutral ? " is-neutral" : "") +
          (highlightedId === rule.id ? " is-highlight" : "");
        row.dataset.ruleId = rule.id;

        const currentRule = () => (isTab ? temporary : profile.rules).find(r => r.id === rule.id) || rule;

        const enabled = document.createElement("input");
        enabled.type = "checkbox";
        enabled.checked = rule.enabled;
        enabled.setAttribute("aria-label", (rule.enabled ? "Disable" : "Enable") + " preference");
        enabled.title = rule.enabled ? "Turn off this preference" : "Turn on this preference";
        enabled.onchange = () => {
          clearDeleteConfirm();
          const cur = currentRule();
          mutateRule(cur, {...cur, enabled: enabled.checked}, isTab, {immediate: true, render: true});
        };

        const content = document.createElement("div");
        content.className = "pref-content";

        const body = document.createElement("button");
        body.type = "button";
        body.className = "pref-body";
        body.title = "Click to edit preference";
        body.onclick = () => {
          clearDeleteConfirm();
          fromSelection = false;
          edit(currentRule());
        };

        const copy = document.createElement("span");
        copy.className = "pref-text";
        copy.textContent = rule.text;

        const meta = document.createElement("span");
        meta.className = "pref-meta";
        renderRowMeta(meta, rule, isTab, isPaused);

        body.append(copy, meta);
        content.append(body);

        if (type !== "avoid") {
          const strengthRow = document.createElement("div");
          strengthRow.className = "pref-strength";
          const slider = document.createElement("input");
          slider.type = "range";
          slider.min = "0";
          slider.max = "10";
          slider.step = "1";
          const currentVal = normalizeStrength(type, rule.strength);
          slider.value = String(currentVal);
          slider.setAttribute("aria-label", "Influence strength for " + rule.text + " (0 to 10)");
          slider.title = "0 = neutral (ignored this round) · 1–9 = scaled below prompt · 10 = same as original prompt";

          const out = document.createElement("output");
          out.className = "pref-strength-out" +
            (currentVal === 0 ? " is-neutral" : currentVal === 10 ? " is-core" : "");
          out.textContent = describeStrength(currentVal);

          const applySliderValue = (immediate) => {
            clearDeleteConfirm();
            const cur = currentRule();
            const val = normalizeStrength(type, slider.value);
            cur.strength = val;
            out.textContent = describeStrength(val);
            out.classList.toggle("is-neutral", val === 0);
            out.classList.toggle("is-core", val === 10);
            const nowPaused = !isTab && cur.enabled && paused.has(cur.id);
            row.classList.toggle("is-neutral", cur.enabled && !nowPaused && val === 0);
            renderRowMeta(meta, cur, isTab, nowPaused);
            refresh();
            updateSummaryBar();
            if (!isTab) scheduleGlobalSave(immediate);
            else setSaveStatus("Tab preference updated");
          };

          slider.addEventListener("input", () => applySliderValue(false));
          slider.addEventListener("change", () => applySliderValue(true));

          strengthRow.append(slider, out);
          content.append(strengthRow);
        }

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
            const cur = currentRule();
            const key = r => r.text.toLowerCase().replace(/\s+/g, " ");
            if (profile.rules.some(r => r.kind === cur.kind && r.match === cur.match && key(r) === key(cur))) {
              error.textContent = "This preference already exists in All sessions.";
              return;
            }
            const ok = await mutateRuleAndFlush(cur, cur, false, true);
            if (ok) {
              setHighlight(cur.id);
              library();
              scrollToHighlighted();
            }
          }));
        }
        actions.append(button("Edit", () => {
          clearDeleteConfirm();
          fromSelection = false;
          edit(currentRule());
        }));

        const confirming = confirmDeleteId === rule.id;
        actions.append(button(confirming ? "Confirm?" : "Delete", () => {
          if (confirmDeleteId === rule.id) {
            clearDeleteConfirm();
            mutateRule(currentRule(), null, isTab, {immediate: true, render: true});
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

        row.append(enabled, content, actions);
        list.append(row);
      }
    }
  }

  function mutateRule(previous, next, tab = temporary.includes(previous), {immediate = true, render = true} = {}) {
    const normalized = next ? normalizeRule(next) : null;
    const prevInGlobal = Boolean(previous && profile.rules.some(r => r === previous || r.id === previous.id));
    const touchesGlobal = prevInGlobal || Boolean(normalized && !tab);
    if (touchesGlobal) {
      profile = {...profile, rules: applyRuleChange(profile.rules, previous, normalized, !tab)};
    }
    temporary = applyRuleChange(temporary, previous, normalized, tab);
    if (previous && (!normalized || tab || !normalized.enabled)) paused.delete(previous.id);
    refresh();
    if (render) library();
    if (touchesGlobal) return scheduleGlobalSave(immediate);
    setSaveStatus("Tab preference updated");
    return null;
  }

  async function mutateRuleAndFlush(previous, next, tab = temporary.includes(previous), render = true) {
    const prevGlobal = profile.rules;
    const prevTemp = temporary;
    const prevPaused = new Set(paused);
    mutateRule(previous, next, tab, {immediate: true, render: false});
    const ok = await flushSaves();
    if (!ok) {
      profile = {...profile, rules: prevGlobal};
      temporary = prevTemp;
      paused.clear();
      for (const id of prevPaused) paused.add(id);
      refresh();
      if (render) library();
      return false;
    }
    if (render) library();
    return true;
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

  function updateStrengthOutput() {
    if (!strengthInput || !strengthOut) return;
    const val = normalizeStrength(kind.value, strengthInput.value);
    if (val === null) return;
    strengthOut.textContent = describeStrength(val);
    strengthOut.classList.toggle("is-neutral", val === 0);
    strengthOut.classList.toggle("is-core", val === 10);
  }

  function explain() {
    const avoid = kind.value === "avoid";
    const exact = avoid && match.value === "exact";
    field("match-label").classList.toggle("hidden", !avoid);
    strengthField?.classList.toggle("hidden", avoid);
    if (!avoid && !editing && !strengthTouched && strengthInput) {
      strengthInput.value = String(DEFAULT_PREFERENCE_STRENGTH[kind.value] ?? 5);
    }
    updateStrengthOutput();
    field("label").textContent = exact ? "Words to avoid" : avoid ? "Idea to avoid" : "What should the writer " + kind.value + "?";
    field("help").textContent = exact
      ? "Studio flags matching words in the editor, ignoring case and extra spaces."
      : avoid ? "Describe the unwanted idea. The model will try to avoid paraphrases too. Review the result."
        : "Describe what you want in your own words. Use 0 to ignore it for this round, or 10 for the same priority as the original prompt.";
  }

  function edit(rule, selection = "", type = "avoid") {
    clearDeleteConfirm();
    editing = rule;
    strengthTouched = Boolean(rule);
    field("title").textContent = rule ? "Edit preference" : "Remember a preference";
    form.classList.remove("hidden");
    field("library").classList.add("hidden");
    viewAllBtn?.classList.toggle("hidden", !fromSelection);
    if (viewAllBtn) viewAllBtn.textContent = currentSummary().viewAllLabel;
    field("back").textContent = fromSelection ? "Cancel" : "Back to list";
    saveManageBtn?.classList.toggle("hidden", !fromSelection);
    kind.value = rule?.kind || type;
    match.value = rule?.match || "concept";
    scope.value = temporary.includes(rule) ? "tab" : "global";
    if (strengthInput) {
      const initialStrength = rule?.kind && rule.kind !== "avoid"
        ? normalizeStrength(rule.kind, rule.strength)
        : (DEFAULT_PREFERENCE_STRENGTH[kind.value] ?? 5);
      strengthInput.value = String(initialStrength);
    }
    text.value = rule?.text || selection;
    error.textContent = text.value.length > 400 ? "Shorten this selection to 400 characters or fewer." : "";
    explain();
    updateChars();
    text.focus();
  }

  async function open(selection = "", type, action = null) {
    generateAction = resolveAction(action);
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

  async function openLibrary(highlightId = null, action = null) {
    generateAction = resolveAction(action);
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

  async function closeSafely() {
    await flushSaves();
    if (dialog.open) dialog.close();
  }

  openBtn.onclick = () => open();
  field("add").onclick = () => {
    fromSelection = false;
    edit(null);
  };
  field("back").onclick = () => fromSelection ? closeSafely() : library();
  viewAllBtn?.addEventListener("click", () => {
    fromSelection = false;
    library();
  });
  field("close").onclick = () => closeSafely();
  doneBtn?.addEventListener("click", () => closeSafely());
  applyBtn?.addEventListener("click", async () => {
    const ok = await flushSaves();
    if (!ok) return;
    const run = generateAction?.run;
    if (dialog.open) dialog.close();
    run?.();
  });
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
  strengthInput?.addEventListener("input", () => {
    strengthTouched = true;
    updateStrengthOutput();
  });
  text.addEventListener("input", updateChars);
  text.addEventListener("keydown", event => {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      event.preventDefault();
      form.requestSubmit(field("save"));
    }
  });
  dialog.oncancel = event => {
    if (saveDirty || saveInFlight) {
      event.preventDefault();
      closeSafely();
    }
  };
  dialog.onclose = () => {
    clearDeleteConfirm();
    list.replaceChildren();
    text.value = "";
    editing = generateAction = null;
  };
  kind.onchange = match.onchange = explain;
  form.onsubmit = async event => {
    event.preventDefault();
    const goToLibrary = event.submitter === saveManageBtn;
    const isEdit = Boolean(editing);
    const isTab = scope.value === "tab";
    const rule = normalizeRule({
      id: editing?.id || crypto.randomUUID(),
      kind: kind.value,
      text: text.value.trim(),
      match: kind.value === "avoid" ? match.value : "concept",
      enabled: editing?.enabled ?? true,
      strength: kind.value === "avoid" ? null : Number(strengthInput?.value ?? DEFAULT_PREFERENCE_STRENGTH[kind.value]),
    });
    if (!rule.text || rule.text.length > 400) {
      error.textContent = "Use between 1 and 400 characters.";
      return;
    }
    const key = r => r.text.toLowerCase().replace(/\s+/g, " ");
    if (all().some(r => r.id !== editing?.id && rule.kind === r.kind && rule.match === r.match && key(rule) === key(r))) {
      error.textContent = "This preference already exists.";
      return;
    }
    if (await mutateRuleAndFlush(editing, rule, isTab, false)) {
      pulseOpenButton();
      if (fromSelection && !goToLibrary) {
        dialog.close();
        notifySaved({ruleId: rule.id, isTab, isEdit, text: formatSavedNotice(isTab, isEdit)});
      } else {
        fromSelection = false;
        ensureVisible(rule.id);
        setHighlight(rule.id);
        library();
        scrollToHighlighted();
      }
    }
  };

  function watch(editor, actionOrGetter = null) {
    const tools = document.createElement("div");
    tools.className = "row preference-tools hidden";
    const warning = button("", () => {
      editor.focus();
      editor.setSelectionRange(hit.index, hit.index + hit[0].length);
    });
    warning.className = "preference-warning hidden";
    const selection = () => editor.value.slice(editor.selectionStart, editor.selectionEnd).trim();
    for (const [type, label] of [["avoid", "Avoid this"], ["prefer", "Prefer this"], ["include", "Include this"]]) {
      tools.append(button(label, () => open(selection(), type, actionOrGetter)));
    }
    const manage = button(currentSummary().manageLabel, () => openLibrary(null, actionOrGetter), "pref-tools-manage");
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
