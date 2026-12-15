// Drafts stay separate from the editors (and any open audio review) until accepted.
function createWritingDialog({ run, cancel, accept, preferences, expansion, temperature }) {
  const field = name => document.getElementById("writing-" + name);
  const dialog = field("dialog");
  const source = field("source");
  const directions = field("directions");
  const draft = field("draft");
  const close = field("close");
  const use = field("use");
  const start = field("start");
  const level = field("expansion");
  const tempLabel = field("temperature-label");
  const tempDom = {
    input: field("temperature"),
    out: field("temperature-out"),
    defaultBtn: field("default-temp"),
    note: field("temp-note"),
    restoreBtn: field("restore-temp"),
    resetBtn: field("reset-temp"),
  };
  level.replaceChildren(...[...expansion.options].map(option => option.cloneNode(true)));
  level.onchange = () => {
    expansion.value = level.value;
    expansion.dispatchEvent(new Event("change"));
    updateCount();
  };
  function prefAction() {
    if (!session || running) return null;
    const hasDirections = Boolean(directions.value.trim());
    const canGenerate = session.develop || hasDirections;
    return {
      label: session.develop
        ? (result ? "Create new prompt draft" : "Create prompt draft")
        : (result ? "Create new script draft" : "Create script draft"),
      disabled: !canGenerate,
      title: canGenerate ? "" : "Describe what should change in the directions box first.",
      run: () => start.click(),
    };
  }
  const checkDraft = preferences.watch(draft, prefAction);
  const checkDirections = preferences.watch(directions, prefAction);
  const prefBtn = field("preferences");
  const prefCount = field("preferences-count");
  const prefNotice = field("pref-notice");
  const prefNoticeText = field("pref-notice-text");
  const prefManage = field("pref-manage");
  let prefNoticeTimer = null;
  let prefPulseTimer = null;
  let lastSavedRuleId = null;

  function clearPrefNotice() {
    clearTimeout(prefNoticeTimer);
    prefNoticeTimer = null;
    lastSavedRuleId = null;
    prefNotice?.classList.add("hidden");
  }

  preferences.subscribe?.(summary => {
    if (prefCount) prefCount.textContent = summary.pillText;
  });
  preferences.onSave?.(({ text, ruleId }) => {
    if (!dialog.open) return false;
    lastSavedRuleId = ruleId;
    if (prefNoticeText) prefNoticeText.textContent = text;
    prefNotice?.classList.remove("hidden");
    clearTimeout(prefNoticeTimer);
    prefNoticeTimer = setTimeout(clearPrefNotice, 8000);
    prefBtn?.classList.add("synced");
    clearTimeout(prefPulseTimer);
    prefPulseTimer = setTimeout(() => prefBtn?.classList.remove("synced"), 1500);
    return true;
  });
  prefBtn.onclick = () => {
    clearPrefNotice();
    preferences.openLibrary ? preferences.openLibrary(null, prefAction()) : preferences.open("", undefined, prefAction());
  };
  prefManage?.addEventListener("click", () => {
    const id = lastSavedRuleId;
    clearPrefNotice();
    preferences.openLibrary(id, prefAction());
  });
  dialog.addEventListener("close", clearPrefNotice);
  const segmenter = new Intl.Segmenter(undefined, {granularity: "sentence"});
  const ranges = {light: [4, 6], balanced: [8, 12], creative: [15, 20], unlimited: null};
  let session;
  let result;
  let running = false;

  function status(message, error = false) {
    field("status").textContent = message;
    field("status").classList.toggle("err", error);
  }

  function updateCount() {
    const words = draft.value.match(/\S+/g)?.length || 0;
    const sentences = words && session.develop && !result?.structured
      ? [...segmenter.segment(draft.value.trim())].length : 0;
    const range = ranges[level.value];
    const outside = Boolean(range) && sentences > 0 && (sentences < range[0] || sentences > range[1]);
    const counts = [];
    if (sentences) counts.push(sentences + (sentences === 1 ? " sentence" : " sentences"));
    if (outside) counts.push("target " + range[0] + "–" + range[1]);
    if (words) counts.push(words + (words === 1 ? " word" : " words"));
    field("count").classList.toggle("badge", outside);
    field("count").textContent = counts.join(" · ");
    use.disabled = !words;
  }

  function currentTempTarget() {
    return session?.develop ? "develop" : "generate";
  }

  function syncTemperature() {
    if (!session || !temperature || !tempDom.input) return;
    if (tempLabel) {
      tempLabel.textContent = session.develop ? "Prompt temperature" : "Script temperature";
    }
    temperature.renderControl(currentTempTarget(), tempDom, { disabled: running });
  }

  tempDom.input?.addEventListener("input", () => {
    if (!session || !temperature) return;
    temperature.setValue(currentTempTarget(), tempDom.input.value);
  });
  tempDom.defaultBtn?.addEventListener("click", () => {
    if (!session || !temperature) return;
    temperature.saveDefault(currentTempTarget());
  });
  tempDom.restoreBtn?.addEventListener("click", () => {
    if (!session || !temperature) return;
    temperature.restoreDefault(currentTempTarget());
  });
  tempDom.resetBtn?.addEventListener("click", () => {
    if (!session || !temperature) return;
    temperature.resetDefault(currentTempTarget());
  });
  temperature?.subscribe?.(() => {
    if (dialog.open) syncTemperature();
  });

  function controls(busy) {
    running = busy;
    source.disabled = busy || !!result || session.sources.length === 1;
    directions.disabled = busy;
    level.disabled = busy;
    field("preferences").disabled = busy;
    start.disabled = busy;
    start.textContent = busy ? "Writing…" : result ? "Try again" : "Create draft";
    start.classList.toggle("primary", !result);
    close.textContent = busy ? "Cancel" : result ? "Discard" : "Close";
    use.classList.toggle("hidden", busy || !result);
    draft.readOnly = busy || !result;
    syncTemperature();
    checkDraft();
    updateCount();
  }

  function showSource() {
    const selected = session.sources[source.selectedIndex];
    field("original").value = selected.script || selected.original.prompt;
    field("original").scrollTop = 0;
    if (session.rescripting) {
      field("context").textContent = session.context + " · Imagined response only";
      directions.placeholder = "For example, give me words to ask for a moment to think.";
      status("Only the imagined response will change. Review the draft before using it.");
      return;
    }
    field("context").textContent = session.context + " · " +
      (selected.script ? "Keep the script’s length unless directed otherwise" : session.length);
    directions.placeholder = session.develop
      ? "Give the scene a rainy evening setting. Build toward one moment of stillness."
      : selected.script
        ? "Keep the opening. Replace the countdown with a slower, quieter ending."
        : "Take a different approach. Use sounds instead of visual imagery.";
    status(session.develop ? "Your notes stay in place until you use the draft."
      : selected.script ? "Edit the script directly. The original prompt won’t be sent."
        : "Write a fresh script from this prompt. The previous script won’t be sent.");
  }

  source.addEventListener("change", showSource);
  draft.addEventListener("input", updateCount);
  close.addEventListener("click", () => running ? cancel() : dialog.close());
  dialog.addEventListener("cancel", event => {
    if (running) {
      event.preventDefault();
      cancel();
    }
  });
  use.addEventListener("click", () => {
    dialog.close();
    accept(session.develop, draft.value, session.sources[source.selectedIndex].original,
      draft.value === result.script ? result.lint : null);
  });

  start.addEventListener("click", () => {
    const changes = directions.value.trim();
    if (!session.develop && !changes) {
      status("Describe what you’d like to change first.", true);
      directions.focus();
      return;
    }
    const selected = session.sources[source.selectedIndex];
    const previous = draft.value;
    draft.value = "";
    controls(true);
    status("Starting the local model…");
    const replace = text => {
      draft.value = text;
      draft.scrollTop = draft.scrollHeight;
    };
    run(session.develop, selected, changes, {
      onStatus(data) { if (data.stage) status(data.stage); },
      onToken(piece) { replace(draft.value + piece); },
      onResetStream() { replace(""); },
      onReplaceStream: replace,
      onFailure(message) {
        draft.value = previous;
        controls(false);
        status(message, true);
      },
      onDone(data) {
        result = data;
        if (data.structured) level.classList.add("hidden");
        draft.value = session.develop ? data.prompt : data.script;
        draft.scrollTop = 0;
        controls(false);
        status("Select text to save preferences, dial strength in My preferences, then click Try again when ready.");
      },
    });
  });

  return function open(options) {
    session = options;
    result = null;
    clearPrefNotice();
    field("title").textContent = session.rescripting
      ? session.develop ? "Develop response" : "Revise imagined response"
      : session.develop ? "Develop prompt" : "Revise script";
    field("label").textContent = session.develop ? "Which direction should it take? (optional)" : "What should change?";
    use.textContent = session.develop ? "Use prompt" : "Use script";
    source.replaceChildren(...session.sources.map(item => new Option(item.label)));
    directions.value = draft.value = "";
    checkDirections();
    level.value = expansion.value;
    level.classList.toggle("hidden", !session.develop || expansion.classList.contains("hidden"));
    showSource();
    controls(false);
    dialog.showModal();
    if (session.autoStart) start.click();
    else directions.focus();
  };
}
