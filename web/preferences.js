// Global rules live in the local backend. Tab rules and pauses live only in this closure.
function createPreferences(apiFetch) {
  const field = name => document.getElementById("preferences-" + name);
  const dialog = field("dialog");
  const form = field("form");
  const kind = field("kind");
  const match = field("match");
  const scope = field("scope");
  const text = field("text");
  const error = field("error");
  const list = field("list");
  const url = "/api/writing-preferences";
  const names = {avoid: "Never", prefer: "Prefer", include: "Include when relevant"};
  const paused = new Set();
  const watchers = [];
  window.addEventListener("focus", () => {
    if (!dialog.open && !saving) load();
  });
  let profile = {rules: []};
  let temporary = [];
  let editing, retry, fromSelection, saving = false;

  function all() { return [...profile.rules, ...temporary]; }
  function active(rule) { return rule.enabled && !paused.has(rule.id); }
  function refresh() {
    const count = all().filter(active).length;
    field("count").textContent = count + " active · Local";
    watchers.forEach(update => update());
  }

  async function load() {
    try {
      profile = await apiFetch(url, {cache: "no-store"});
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
    el.className = "text-btn " + style;
    el.textContent = label;
    el.onclick = action;
    return el;
  }

  function library() {
    error.textContent = text.value = "";
    form.classList.add("hidden");
    field("library").classList.remove("hidden");
    field("title").textContent = "My preferences";
    list.replaceChildren();
    if (!all().length) {
      list.textContent = "Select text in a prompt, draft or script to remember it here.";
      list.className = "hint";
    } else list.className = "";
    for (const [type, name] of Object.entries(names)) {
      const entries = all().filter(r => r.kind === type);
      if (!entries.length) continue;
      const heading = document.createElement("h3");
      heading.textContent = name;
      list.append(heading);
      for (const rule of entries) {
        const row = document.createElement("div");
        row.className = "row";
        const label = document.createElement("label");
        label.className = "check";
        const enabled = document.createElement("input");
        enabled.type = "checkbox";
        enabled.checked = rule.enabled;
        enabled.onchange = async () => {
          if (!await change(rule, {...rule, enabled: enabled.checked})) enabled.checked = rule.enabled;
        };
        const copy = document.createElement("span");
        copy.textContent = rule.text;
        const meta = document.createElement("small");
        const tab = temporary.includes(rule);
        meta.textContent = (tab ? "This tab" : "Global") +
          (type === "avoid" ? (rule.match === "exact" ? " · Exact wording" : " · Idea") : "") +
          (paused.has(rule.id) ? " · Paused here" : "");
        copy.append(meta);
        label.append(enabled, copy);
        row.append(label);
        if (!tab && rule.enabled) {
          row.append(button(paused.has(rule.id) ? "Resume" : "Pause here", () => {
            if (!paused.delete(rule.id)) paused.add(rule.id);
            refresh();
            library();
          }));
        }
        row.append(button("Edit", () => edit(rule)), button("Delete", () => {
          if (confirm("Delete this preference?")) change(rule, null);
        }, "btn-danger"));
        list.append(row);
      }
    }
  }

  // Persist the global part first so failed saves never discard a tab rule.
  async function change(previous, next, tab = temporary.includes(previous)) {
    if (saving) return false;
    saving = true;
    dialog.setAttribute("aria-busy", "true");
    try {
      const replace = (rules, add) => {
        const updated = rules.filter(r => r !== previous);
        if (next && add) updated.push(next);
        return updated;
      };
      if (profile.rules.includes(previous) || (next && !tab)) {
        const body = {...profile, rules: replace(profile.rules, !tab)};
        profile = await apiFetch(url, {method: "PUT", body: JSON.stringify(body)});
      }
      temporary = replace(temporary, tab);
      if (previous && (!next || tab || !next.enabled)) paused.delete(previous.id);
      refresh();
      library();
      return true;
    } catch (e) {
      error.textContent = e.message;
      return false;
    } finally {
      saving = false;
      dialog.removeAttribute("aria-busy");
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
    editing = rule;
    field("title").textContent = rule ? "Edit preference" : "Remember a preference";
    form.classList.remove("hidden");
    field("library").classList.add("hidden");
    kind.value = rule?.kind || type;
    match.value = rule?.match || "concept";
    scope.value = temporary.includes(rule) ? "tab" : "global";
    text.value = rule?.text || selection;
    error.textContent = text.value.length > 400 ? "Shorten this selection to 400 characters or fewer." : "";
    field("retry").classList.toggle("hidden", !retry);
    field("save").classList.toggle("primary", !retry);
    explain();
    text.focus();
  }

  async function open(selection = "", type, again) {
    retry = again;
    fromSelection = !!selection;
    error.textContent = "";
    field("library").classList.add("hidden");
    form.classList.add("hidden");
    dialog.showModal();
    if (await load() && dialog.open) {
      if (selection) edit(null, selection, type);
      else library();
    }
  }

  field("open").onclick = () => open();
  field("add").onclick = () => edit(null);
  field("back").onclick = () => fromSelection ? dialog.close() : library();
  field("close").onclick = () => dialog.close();
  dialog.oncancel = event => { if (saving) event.preventDefault(); };
  dialog.onclose = () => {
    list.replaceChildren();
    text.value = "";
    editing = retry = null;
  };
  kind.onchange = match.onchange = explain;
  form.onsubmit = async event => {
    event.preventDefault();
    const again = event.submitter === field("retry") && retry;
    const rule = {id: editing?.id || crypto.randomUUID(), kind: kind.value, text: text.value.trim(),
      match: kind.value === "avoid" ? match.value : "concept", enabled: editing?.enabled ?? true};
    if (!rule.text || rule.text.length > 400) {
      error.textContent = "Use between 1 and 400 characters.";
      return;
    }
    const key = r => r.text.toLowerCase().replace(/\s+/g, " ");
    if (all().some(r => r !== editing && rule.kind === r.kind && rule.match === r.match && key(rule) === key(r))) {
      error.textContent = "This preference already exists.";
      return;
    }
    if (await change(editing, rule, scope.value === "tab") && (again || fromSelection)) {
      dialog.close();
      if (again) again();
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

  return {open, load, watch, request: () => ({session_rules: temporary, paused_rules: [...paused]})};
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
