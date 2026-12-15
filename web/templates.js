// Pure helpers and modal controller for starting templates (.md) and saved prompts (.json).
function encodeTemplateValue(kind, filename) {
  if (!kind || !filename) return "";
  return `${kind}:${filename}`;
}

function decodeTemplateValue(value) {
  if (!value || typeof value !== "string") return null;
  const idx = value.indexOf(":");
  if (idx <= 0) return null;
  const kind = value.slice(0, idx);
  const filename = value.slice(idx + 1);
  if ((kind !== "brief" && kind !== "prompt") || !filename) return null;
  return { kind, filename };
}

function normalizePromptText(text) {
  return String(text || "").replace(/\r\n/g, "\n").trimEnd();
}

function briefOptionLabel(item) {
  const styleMap = { classic: "Trance", mantra: "Mantra", identity: "Identity", rescripting: "Rescripting" };
  const styleTag = item.style && styleMap[item.style] ? ` · ${styleMap[item.style]}` : "";
  const suffix = item.source === "override"
    ? "Edited"
    : item.source === "local"
      ? "Custom"
      : "Built-in";
  return `${item.filename}${styleTag} · ${suffix}`;
}

function savedPromptOptionLabel(item) {
  const styleMap = { classic: "Classic", mantra: "Mantra", identity: "Identity", rescripting: "Rescripting" };
  const styleTag = styleMap[item.style] || "Classic";
  const parts = Array.isArray(item.parts) && item.parts.length ? item.parts.join(" + ") : "main";
  return `${item.name} · ${styleTag} · ${parts}`;
}

function sanitizeTemplateStemPreview(rawName, ext = ".md") {
  const invalid = /[<>:"/\\|?*\x00-\x1f]+/g;
  let cleaned = String(rawName || "").trim().replace(invalid, "_");
  if (ext && cleaned.toLowerCase().endsWith(ext.toLowerCase())) {
    cleaned = cleaned.slice(0, -ext.length);
  }
  cleaned = cleaned.replace(/^[ .]+|[ .]+$/g, "");
  return cleaned;
}

function suggestNextPromptName(rawName, savedPrompts = []) {
  const existing = new Set();
  for (const p of savedPrompts) {
    if (p.name) existing.add(p.name.trim().toLowerCase());
    if (p.stem) existing.add(p.stem.trim().toLowerCase());
  }
  const base = (rawName || "").trim();
  if (!base) {
    let n = 1;
    while (existing.has(`prompt_${n}`)) n += 1;
    return `prompt_${n}`;
  }

  const trailingNum = base.match(/^(.*?)(\d+)$/);
  if (trailingNum) {
    const prefix = trailingNum[1];
    const numStr = trailingNum[2];
    const width = numStr.length;
    let nextNum = parseInt(numStr, 10) + 1;
    let candidate = `${prefix}${String(nextNum).padStart(width, "0")}`;
    while (existing.has(candidate.trim().toLowerCase())) {
      nextNum += 1;
      candidate = `${prefix}${String(nextNum).padStart(width, "0")}`;
    }
    return candidate;
  }

  let n = 2;
  let candidate = `${base}_${n}`;
  while (existing.has(candidate.trim().toLowerCase())) {
    n += 1;
    candidate = `${base}_${n}`;
  }
  return candidate;
}

function isTemplateDirty(activeTemplate, currentState) {
  if (!activeTemplate || !currentState) return false;
  if (activeTemplate.kind === "brief") {
    return normalizePromptText(currentState.prompt) !== normalizePromptText(activeTemplate.content);
  }
  if (activeTemplate.kind === "prompt") {
    const snap = activeTemplate.snapshot;
    if (!snap) return false;
    return (
      normalizePromptText(currentState.prompt) !== normalizePromptText(snap.prompt) ||
      currentState.style !== snap.style ||
      currentState.mode !== snap.mode ||
      currentState.max_tokens !== snap.max_tokens ||
      (currentState.parts || []).join() !== (snap.parts || []).join()
    );
  }
  return false;
}

function briefStarterTemplate(name = "", style = "") {
  const raw = String(name || "").replace(/\.md$/i, "").replace(/[_-]+/g, " ").trim();
  const title = raw ? raw.replace(/\b\w/g, (ch) => ch.toUpperCase()) : "New Session";
  if (style === "rescripting") return "# Session Brief: " + title + "\n" + rescriptingPrompt({});
  const normStyle = ["classic", "mantra", "identity"].includes(style) ? style : "";
  const header = normStyle
    ? [`# Session Brief: ${title}`, `Session style: ${normStyle}`]
    : [`# Session Brief: ${title}`];
  let sections;
  if (normStyle === "mantra") {
    sections = [
      "### framing",
      "- Target words: 100",
      "- Instructions: Introduce the session topic and goal.",
      "",
      "### mantra cycle one",
      "- Target words: 180",
      "- Instructions: Outline the core mantra themes and angles to practice.",
      "",
      "### closing",
      "- Target words: 80",
      "- Instructions: Wrap up and return attention to the listener's surroundings.",
    ];
  } else if (normStyle === "identity") {
    sections = [
      "### induction",
      "- Target words: 90",
      "- Instructions: Settle attention into calm, focused readiness.",
      "",
      "### identity imprint",
      "- Target words: 200",
      "- Instructions: Describe the core traits, mindset, and everyday situations to reinforce.",
      "",
      "### emergence",
      "- Target words: 80",
      "- Instructions: Return attention to the room, clear and steady.",
    ];
  } else {
    sections = [
      "### induction",
      "- Target words: 100",
      "- Instructions: Invite the listener to settle in and notice the breath.",
      "",
      "### core suggestions",
      "- Target words: 180",
      "- Instructions: Describe the main topic, imagery, and suggestions.",
      "",
      "### emergence",
      "- Target words: 90",
      "- Instructions: Return attention to the room, awake and refreshed.",
    ];
  }
  return [
    ...header,
    "",
    "## Overall Tone and Notes",
    "Describe the session topic, imagery, and theme (voice persona and TTS tags come from the system prompt).",
    "",
    "## Sections",
    "",
    ...sections,
  ].join("\n");
}

function createTemplateDialog({ onSaveBrief, onSavePrompt, getSessionContext, getSelectedStyle = () => "" }) {
  const el = (id) => document.getElementById(id);
  const dialog = el("template-dialog");
  const form = el("template-form");
  const title = el("template-dialog-title");
  const kindSelect = el("template-kind");
  const kindHelp = el("template-kind-help");
  const nameInput = el("template-name");
  const pathHint = el("template-path-hint");
  const contentInput = el("template-content");
  const useCurrentBtn = el("template-use-current");
  const useStarterBtn = el("template-use-starter");
  const clearContentBtn = el("template-clear-content");
  const errorEl = el("template-error");
  const cancelBtn = el("template-cancel");
  const submitBtn = el("template-submit");

  let saving = false;
  let dialogMode = "new";
  let usingAutoStarter = false;
  let editorSnapshot = "";

  function updateHints() {
    const isBrief = kindSelect.value === "brief";
    if (dialogMode === "new") {
      title.textContent = isBrief ? "New starting template" : "New saved prompt";
    }
    kindHelp.textContent = isBrief
      ? "Markdown brief stored locally in briefs/. Focus on topic, imagery, and section goals; a 'Session style:' header auto-selects that style and system prompt."
      : "Snapshot stored locally in saved_prompts/ with your current style, parts, length, and prompt format.";
    submitBtn.textContent = isBrief ? "Create template" : "Save prompt";
    nameInput.placeholder = isBrief ? "e.g. evening_rain" : "e.g. calm_series_1";
    useStarterBtn.classList.toggle("hidden", !isBrief);
    useCurrentBtn.classList.toggle("hidden", !editorSnapshot.trim());

    const stem = sanitizeTemplateStemPreview(nameInput.value, isBrief ? ".md" : ".json");
    if (isBrief) {
      pathHint.textContent = stem
        ? `Saves locally to briefs/${stem}.md`
        : "Saved locally in gitignored briefs/. Never modifies built-in examples.";
    } else {
      const ctx = getSessionContext();
      const filePart = stem ? `saved_prompts/${stem}.json` : "saved_prompts/";
      pathHint.textContent = `Saves locally to ${filePart} (${ctx})`;
    }
  }

  function setBusy(isBusy) {
    saving = isBusy;
    dialog.setAttribute("aria-busy", String(isBusy));
    for (const ctrl of [kindSelect, nameInput, contentInput, useCurrentBtn, useStarterBtn, clearContentBtn, cancelBtn, submitBtn]) {
      ctrl.disabled = isBusy;
    }
  }

  nameInput.addEventListener("input", () => {
    errorEl.textContent = "";
    if (usingAutoStarter && kindSelect.value === "brief") {
      contentInput.value = briefStarterTemplate(nameInput.value, getSelectedStyle());
    }
    updateHints();
  });

  contentInput.addEventListener("input", () => {
    usingAutoStarter = false;
    errorEl.textContent = "";
  });

  kindSelect.addEventListener("change", () => {
    errorEl.textContent = "";
    if (kindSelect.value === "prompt" && usingAutoStarter && editorSnapshot.trim()) {
      contentInput.value = editorSnapshot;
      usingAutoStarter = false;
    } else if (kindSelect.value === "brief" && !contentInput.value.trim()) {
      contentInput.value = briefStarterTemplate(nameInput.value, getSelectedStyle());
      usingAutoStarter = true;
    }
    updateHints();
  });

  useCurrentBtn.addEventListener("click", () => {
    contentInput.value = editorSnapshot;
    usingAutoStarter = false;
    errorEl.textContent = "";
    contentInput.focus();
  });

  useStarterBtn.addEventListener("click", () => {
    contentInput.value = briefStarterTemplate(nameInput.value, getSelectedStyle());
    usingAutoStarter = true;
    errorEl.textContent = "";
    contentInput.focus();
  });

  clearContentBtn.addEventListener("click", () => {
    contentInput.value = "";
    usingAutoStarter = false;
    errorEl.textContent = "";
    contentInput.focus();
  });

  cancelBtn.addEventListener("click", () => {
    if (!saving) dialog.close();
  });

  dialog.addEventListener("cancel", (event) => {
    if (saving) event.preventDefault();
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (saving) return;
    const name = nameInput.value.trim();
    const content = contentInput.value;
    if (!name) {
      errorEl.textContent = "Enter a name first.";
      nameInput.focus();
      return;
    }
    if (!content.trim()) {
      errorEl.textContent = "Content cannot be empty.";
      contentInput.focus();
      return;
    }
    errorEl.textContent = "";
    setBusy(true);
    try {
      if (kindSelect.value === "brief") {
        await onSaveBrief(name, content);
      } else {
        await onSavePrompt(name, content);
      }
      dialog.close();
    } catch (err) {
      errorEl.textContent = err.message || "Could not save.";
    } finally {
      setBusy(false);
    }
  });

  return function open({
    mode = "new",
    defaultKind = "brief",
    currentText = "",
    preferCurrent = false,
    suggestedName = "",
  } = {}) {
    editorSnapshot = currentText || "";
    dialogMode = mode;
    errorEl.textContent = "";
    title.textContent = mode === "save-as" ? "Save as template or prompt" : "New starting template";
    kindSelect.value = defaultKind;
    nameInput.value = suggestedName || "";
    if (defaultKind === "brief" && (!preferCurrent || !editorSnapshot.trim())) {
      contentInput.value = briefStarterTemplate(nameInput.value, getSelectedStyle());
      usingAutoStarter = true;
    } else {
      contentInput.value = editorSnapshot;
      usingAutoStarter = false;
    }
    setBusy(false);
    updateHints();
    dialog.showModal();
    nameInput.focus();
    nameInput.select();
  };
}
