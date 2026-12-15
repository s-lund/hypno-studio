(() => {
  const STYLE_STORAGE_KEY = "hypno_studio_session_style";

  const state = {
    styles: [],
    selectedStyle: "classic",
    llms: [],
    ttsModels: [],
    echoPresets: null,
    defaultAudioLayers: null,
    lastVoices: {},
    loadingSample: false,
    playing: false,
    savingDefault: false,
    savingTake: false,
    openingReview: false,
    canUnload: false,
    systemPromptLoaded: "",
    systemPromptStyle: "classic",
    systemPromptVariant: "full",
    systemPromptSource: "default",
    systemPromptFilename: "",
    systemPromptLoadSeq: 0,
    systemPromptSyncTimer: null,
    systemPromptDrafts: {},
    briefs: [],
    savedPrompts: [],
    activeTemplate: null,
    savingTemplate: false,
    originalPrompt: null,
    rendered: null,
    outputBase: "session",
    scriptStem: null,
    lastAutoFilledOutputStem: "session",
    confirmAction: null,
    confirmTimer: null,
    activeJobId: null,
    activeEventSource: null,
    lastOutputPath: null,
    busy: false,
  };

  const sampleAudio = new Audio();
  sampleAudio.preload = "auto";

  const ICONS = {
    play: '<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M4.2 2.7a.75.75 0 0 1 1.13-.65l8.2 5.3a.75.75 0 0 1 0 1.3l-8.2 5.3A.75.75 0 0 1 4.2 13.3V2.7Z"/></svg>',
    stop: '<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><rect x="3.5" y="3.5" width="9" height="9" rx="1.5"/></svg>',
    starFilled: '<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M8 1.5l2.02 4.1 4.52.66-3.27 3.19.77 4.5L8 11.82l-4.04 2.13.77-4.5L1.46 6.26l4.52-.66L8 1.5Z"/></svg>',
    starOutline: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.35" stroke-linejoin="round" aria-hidden="true"><path d="M8 1.9l1.86 3.77 4.16.6-3.01 2.94.71 4.14L8 11.4l-3.72 1.95.71-4.14-3.01-2.94 4.16-.6L8 1.9Z"/></svg>',
  };

  const els = {
    vramPill: document.getElementById("vram-pill"),
    llmPill: document.getElementById("llm-pill"),
    stopLlmBtn: document.getElementById("stop-llm-btn"),
    activityBar: document.getElementById("activity-bar"),
    activitySpinner: document.getElementById("activity-spinner"),
    activityStage: document.getElementById("activity-stage"),
    activityLog: document.getElementById("activity-log"),
    toggleLogBtn: document.getElementById("toggle-log-btn"),
    cancelJobBtn: document.getElementById("cancel-job-btn"),
    progressFill: document.getElementById("progress-fill"),

    styleGrid: document.getElementById("style-grid"),
    promptDirty: document.getElementById("prompt-dirty"),
    templateSource: document.getElementById("template-source"),
    templateHint: document.getElementById("template-hint"),
    briefSelect: document.getElementById("brief-select"),
    newTemplateBtn: document.getElementById("new-template-btn"),
    saveTemplateBtn: document.getElementById("save-template-btn"),
    saveNextPromptBtn: document.getElementById("save-next-prompt-btn"),
    deleteTemplateBtn: document.getElementById("delete-template-btn"),
    resetTemplateBtn: document.getElementById("reset-template-btn"),
    discardTemplateBtn: document.getElementById("discard-template-btn"),
    promptMode: document.getElementById("prompt-mode"),
    promptInput: document.getElementById("prompt-input"),
    genAutoLint: document.getElementById("gen-auto-lint"),
    parts: [...document.querySelectorAll(".session-parts input")],
    maxTokens: document.getElementById("max-tokens"),
    generateBtn: document.getElementById("generate-btn"),
    develop: document.getElementById("develop-prompt"),
    restorePrompt: document.getElementById("restore-prompt"),
    revise: document.getElementById("revise-script"),
    reviewWriting: document.getElementById("review-writing"),
    reviseMix: document.getElementById("revise-mix"),

    writingOptions: document.getElementById("writing-options"),
    sysPromptBar: document.getElementById("sysprompt-bar"),
    sysPromptSummary: document.getElementById("sysprompt-summary"),
    sysPromptBarDirty: document.getElementById("sysprompt-bar-dirty"),
    inspectSysPromptBtn: document.getElementById("inspect-sysprompt-btn"),
    sysPromptStyleBadge: document.getElementById("sysprompt-style-badge"),
    sysPromptVariant: document.getElementById("sysprompt-variant"),
    sysPromptDirty: document.getElementById("sysprompt-dirty"),
    reloadSysPromptBtn: document.getElementById("reload-sysprompt-btn"),
    saveSysPromptBtn: document.getElementById("save-sysprompt-btn"),
    sysPromptInput: document.getElementById("sysprompt-input"),

    scriptSelect: document.getElementById("script-select"),
    scriptStats: document.getElementById("script-stats"),
    lintBtn: document.getElementById("lint-btn"),
    saveScriptBtn: document.getElementById("save-script-btn"),
    lintBanner: document.getElementById("lint-banner"),
    scriptInput: document.getElementById("script-input"),

    profile: document.getElementById("profile"),
    llm: document.getElementById("llm-model"),
    llmQuant: document.getElementById("llm-quant"),
    llmHint: document.getElementById("llm-hint"),
    tts: document.getElementById("tts-model"),
    ttsHint: document.getElementById("tts-hint"),
    voice: document.getElementById("voice-select"),
    voiceDesc: document.getElementById("voice-description"),
    voiceHelp: document.getElementById("voice-help"),
    preview: document.getElementById("preview-voice"),
    previewSelection: document.getElementById("preview-selection"),
    passagePlayer: document.getElementById("passage-player"),
    savedReview: document.getElementById("saved-review"),
    resumeReview: document.getElementById("resume-review"),
    previewLabel: document.getElementById("preview-label"),
    previewIcon: document.getElementById("preview-icon"),
    defaultVoice: document.getElementById("default-voice"),
    chatterboxControls: document.getElementById("chatterbox-controls"),
    exaggeration: document.getElementById("exaggeration"),
    cfg: document.getElementById("cfg-weight"),
    importVoice: document.getElementById("import-voice"),
    referenceFile: document.getElementById("reference-file"),
    undo: document.getElementById("undo-generation"),
    outputDir: document.getElementById("output-dir"),
    browseFolderBtn: document.getElementById("browse-folder-btn"),
    outputFilename: document.getElementById("output-filename"),
    renderAutoLint: document.getElementById("render-auto-lint"),
    optReverb: document.getElementById("opt-reverb"),
    optEcho: document.getElementById("opt-echo"),
    echoControls: document.getElementById("echo-controls"),
    optFlac: document.getElementById("opt-flac"),
    studioLayersRoot: document.getElementById("studio-sound-layers"),
    optLineGap: document.getElementById("opt-line-gap"),
    optParaGap: document.getElementById("opt-para-gap"),
    renderBtn: document.getElementById("render-btn"),

    audioResult: document.getElementById("audio-result"),
    audioFilename: document.getElementById("audio-filename"),
    audioPath: document.getElementById("audio-path"),
    audioPlayer: document.getElementById("audio-player"),
    openFolderBtn: document.getElementById("open-folder-btn"),
    downloadMp3Link: document.getElementById("download-mp3-link"),

    toast: document.getElementById("toast"),
  };

  async function saveAudioLayerDefaults(payload) {
    state.savingDefault = true;
    studioLayers.setSavingDefault(true);
    builder?.setSavingDefaultLayers(true);
    updateControls();
    try {
      const data = await apiFetch("/api/audio-options/default", {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      state.defaultAudioLayers = data.default_audio_layers ?? null;
      studioLayers.setSavedDefault(state.defaultAudioLayers);
      builder?.setDefaultLayers(state.defaultAudioLayers);
      showToast("Sound layer settings saved as default.");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      state.savingDefault = false;
      studioLayers.setSavingDefault(false);
      builder?.setSavingDefaultLayers(false);
      updateControls();
    }
  }

  async function resetAudioLayerDefaults(source = "studio") {
    const studioMatched = studioLayers.matchesSavedDefault();
    state.savingDefault = true;
    studioLayers.setSavingDefault(true);
    builder?.setSavingDefaultLayers(true);
    updateControls();
    try {
      await apiFetch("/api/audio-options/default", { method: "DELETE" });
      state.defaultAudioLayers = null;
      studioLayers.setSavedDefault(null);
      if (source === "studio" || studioMatched) studioLayers.resetToFactory(false);
      builder?.setDefaultLayers(null);
      builder?.resetLayersToFactory(source === "builder");
      showToast("Sound layer defaults reset.");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      state.savingDefault = false;
      studioLayers.setSavingDefault(false);
      builder?.setSavingDefaultLayers(false);
      updateControls();
    }
  }

  const studioLayers = createAudioLayersController({
    root: els.studioLayersRoot,
    showToast,
    onSaveDefault: saveAudioLayerDefaults,
    onResetDefault: () => resetAudioLayerDefaults("studio"),
    onPlayStart() {
      speechReview.stop();
      stopSamplePlayback();
      els.passagePlayer.pause();
      els.audioPlayer.pause();
      builder?.stopPreview();
    },
  });

  const speechReview = createSpeechReview({
    mix: els.audioPlayer, sample: sampleAudio, passage: els.passagePlayer,
    layers: studioLayers.audio, stopLayers: () => studioLayers.stop(),
    submit: submitReview, saveChoice: saveTakeChoice, saveDismissal: saveFlagDismissal, notify: showToast,
  });
  const qualityMode = document.getElementById("quality-mode");
  const updatePanel = document.getElementById("session-update");
  const updateButton = document.getElementById("update-session");
  const editReview = document.getElementById("edit-review-script");
  let changeTimer, changeRequest, readyUpdate;
  function describeReview() {
    document.getElementById("quality-hint").textContent = {
      full: "Check timing and volume, then compare words with local Whisper. Adds processing time.",
      quick: "Check timing and volume. Listen and regenerate lines without transcription.",
      off: "Skip checks and line previews for this render.",
    }[qualityMode.value];
  }
  try {
    const saved = localStorage.getItem("hypno_quality");
    if (["full", "quick", "off"].includes(saved)) qualityMode.value = saved;
  } catch { /* Optional preference */ }
  describeReview();
  qualityMode.addEventListener("change", () => {
    remember("quality", qualityMode.value);
    describeReview();
  });

  let toastTimer = null;
  function showToast(msg, kind = "ok", action = null) {
    els.toast.replaceChildren();
    const text = document.createElement("span");
    text.textContent = msg;
    els.toast.append(text);
    if (action?.label && action?.onClick) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "text-btn toast-action";
      btn.textContent = action.label;
      btn.onclick = () => {
        clearTimeout(toastTimer);
        els.toast.classList.add("hidden");
        action.onClick();
      };
      els.toast.append(btn);
    }
    els.toast.className = `toast ${kind}`;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => els.toast.classList.add("hidden"), action ? 6500 : 4000);
  }

  async function apiFetch(url, options = {}) {
    let resp;
    try {
      resp = await fetch(url, {
        headers: { "Content-Type": "application/json", ...(options.headers || {}) },
        ...options,
      });
    } catch (_) {
      throw new Error(
        "Cannot reach the local Hypno Studio server (app.py). Make sure start_app.ps1 is running, then try again."
      );
    }
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const detail = Array.isArray(data.detail)
        ? data.detail.map((d) => d.msg || JSON.stringify(d)).join("; ")
        : data.detail;
      throw new Error(detail || `Request failed (${resp.status})`);
    }
    return data;
  }

  const preferences = createPreferences(apiFetch, {
    onSaved({ text, ruleId }) {
      showToast(text + ".", "ok", {
        label: "Manage",
        onClick: () => preferences.openLibrary(ruleId),
      });
    },
  });
  const checkPrompt = preferences.watch(els.promptInput);
  const checkScript = preferences.watch(els.scriptInput);
  const rescripting = createRescripting(els, showToast);
  const expansion = document.getElementById("expansion");
  const developOptions = document.getElementById("develop-options");
  try {
    const saved = localStorage.getItem("hypno_expansion");
    if ([...expansion.options].some(o => o.value === saved)) expansion.value = saved;
  } catch { /* Optional preference */ }
  expansion.onchange = () => remember("expansion", expansion.value);

  const temperatureControls = (() => {
    const panelDom = {
      develop: {
        input: document.getElementById("develop-temperature"),
        out: document.getElementById("develop-temperature-out"),
        defaultBtn: document.getElementById("default-develop-temp"),
        note: document.getElementById("develop-temp-note"),
        restoreBtn: document.getElementById("restore-develop-temp"),
        resetBtn: document.getElementById("reset-develop-temp"),
      },
      generate: {
        input: document.getElementById("generate-temperature"),
        out: document.getElementById("generate-temperature-out"),
        defaultBtn: document.getElementById("default-generate-temp"),
        note: document.getElementById("generate-temp-note"),
        restoreBtn: document.getElementById("restore-generate-temp"),
        resetBtn: document.getElementById("reset-generate-temp"),
      },
    };
    const labels = { develop: "prompt", generate: "script" };
    let builtinDefault = BUILTIN_DEFAULT_TEMPERATURE;
    const values = { develop: builtinDefault, generate: builtinDefault };
    const savedDefaults = { develop: null, generate: null };
    let locked = false;
    const listeners = [];

    function getValue(target) {
      return normalizeTemperature(values[target], builtinDefault);
    }

    function getState(target) {
      return getTemperatureDefaultState(values[target], savedDefaults[target], builtinDefault);
    }

    function renderControl(target, dom, { disabled = false } = {}) {
      if (!dom?.input) return;
      const st = getState(target);
      const label = formatTemperatureLabel(st.current);
      const noun = labels[target] || "model";
      dom.input.value = String(st.current);
      dom.input.setAttribute("aria-valuetext", label);
      if (dom.out) dom.out.textContent = label;
      if (dom.defaultBtn) {
        dom.defaultBtn.innerHTML = (st.matchesDefault ? ICONS.starFilled : ICONS.starOutline)
          + (st.matchesDefault ? "Default" : "Set default");
        dom.defaultBtn.setAttribute("aria-pressed", String(st.matchesDefault));
        dom.defaultBtn.title = st.matchesDefault
          ? (st.hasCustomDefault
            ? `Saved as default ${noun} temperature`
            : `Using built-in default ${noun} temperature (${builtinDefault.toFixed(2)})`)
          : `Save ${st.current.toFixed(2)} as default ${noun} temperature`;
      }
      if (dom.note) dom.note.textContent = st.note;
      if (dom.restoreBtn) {
        dom.restoreBtn.classList.toggle("hidden", !st.showRestore);
        dom.restoreBtn.title = `Return to default ${noun} temperature (${st.effectiveDefault.toFixed(2)})`;
      }
      if (dom.resetBtn) {
        dom.resetBtn.classList.toggle("hidden", !st.showReset);
        dom.resetBtn.title = `Clear saved default and return to built-in ${builtinDefault.toFixed(2)}`;
      }
      const isDisabled = Boolean(disabled || state.savingDefault);
      dom.input.disabled = isDisabled;
      if (dom.defaultBtn) dom.defaultBtn.disabled = isDisabled;
      if (dom.restoreBtn) dom.restoreBtn.disabled = isDisabled;
      if (dom.resetBtn) dom.resetBtn.disabled = isDisabled;
    }

    function syncAll() {
      renderControl("develop", panelDom.develop, { disabled: locked });
      renderControl("generate", panelDom.generate, { disabled: locked });
      for (const fn of listeners) fn();
    }

    function setValue(target, raw) {
      values[target] = normalizeTemperature(raw, builtinDefault);
      syncAll();
    }

    function applyServerDefaults(defaultTemps, savedTemps, initDefaults = false, limits = null) {
      if (limits && Number.isFinite(Number(limits.builtin_default))) {
        builtinDefault = normalizeTemperature(limits.builtin_default);
      }
      for (const target of ["develop", "generate"]) {
        if (savedTemps && Object.hasOwn(savedTemps, target)) {
          savedDefaults[target] = savedTemps[target] == null
            ? null
            : normalizeTemperature(savedTemps[target], builtinDefault);
        }
        if (initDefaults) {
          const initial = defaultTemps?.[target] ?? savedDefaults[target] ?? builtinDefault;
          values[target] = normalizeTemperature(initial, builtinDefault);
        }
      }
      syncAll();
    }

    async function saveDefault(target) {
      const st = getState(target);
      if (st.matchesDefault) return;
      state.savingDefault = true;
      updateControls();
      try {
        const data = await apiFetch("/api/temperature/default", {
          method: "PUT",
          body: JSON.stringify({ target, temperature: st.current }),
        });
        applyServerDefaults(data.default_temperatures, data.saved_temperatures, false);
        showToast(`${formatTemperatureValue(data.temperature)} is now the default ${labels[target]} temperature.`);
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        state.savingDefault = false;
        updateControls();
      }
    }

    function restoreDefault(target) {
      const st = getState(target);
      values[target] = st.effectiveDefault;
      syncAll();
    }

    async function resetDefault(target) {
      const st = getState(target);
      if (!st.hasCustomDefault) return;
      state.savingDefault = true;
      updateControls();
      try {
        const data = await apiFetch(`/api/temperature/default/${encodeURIComponent(target)}`, {
          method: "DELETE",
        });
        values[target] = normalizeTemperature(data.temperature, builtinDefault);
        applyServerDefaults(data.default_temperatures, data.saved_temperatures, false);
        const cap = target === "develop" ? "Prompt" : "Script";
        showToast(`${cap} temperature default reset to ${formatTemperatureValue(data.temperature)}.`);
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        state.savingDefault = false;
        updateControls();
      }
    }

    function setLocked(isLocked) {
      locked = Boolean(isLocked);
      syncAll();
    }

    function subscribe(fn) {
      listeners.push(fn);
    }

    for (const target of ["develop", "generate"]) {
      const dom = panelDom[target];
      dom.input?.addEventListener("input", () => setValue(target, dom.input.value));
      dom.defaultBtn?.addEventListener("click", () => saveDefault(target));
      dom.restoreBtn?.addEventListener("click", () => restoreDefault(target));
      dom.resetBtn?.addEventListener("click", () => resetDefault(target));
    }

    syncAll();

    return {
      getValue,
      setValue,
      applyServerDefaults,
      saveDefault,
      restoreDefault,
      resetDefault,
      renderControl,
      setLocked,
      subscribe,
    };
  })();

  function formatDuration(seconds) {
    const s = Math.max(0, Math.round(seconds || 0));
    const m = Math.floor(s / 60);
    const rem = s % 60;
    return m > 0 ? `~${m}m ${rem}s` : `~${rem}s`;
  }

  function formatBytes(bytes) {
    if (!bytes && bytes !== 0) return "";
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }

  function updateScriptStatsLocal() {
    rescripting.updateApply(state.busy);
    if (!state.busy) checkScript();
    checkSessionChanges();
    const text = els.scriptInput.value || "";
    let lines = 0;
    let words = 0;
    let est = 0;
    let speed = 1;
    let afterSpeech = false;
    const lineGap = Number(els.optLineGap.value || 0.6);
    const paraGap = Number(els.optParaGap.value || 1.2);
    for (const raw of text.split(/\r?\n/)) {
      const ln = raw.trim();
      if (!ln) {
        if (afterSpeech) est += paraGap;
        afterSpeech = false;
        continue;
      }
      if (ln.startsWith("#") || /^\[\s*(style\s*:|voice\s)/i.test(ln)) continue;
      const tag = ln.match(/^\[\s*(pause|speed)\s+(\d+(?:\.\d+)?)\s*\]$/i);
      if (tag) {
        if (tag[1].toLowerCase() === "pause") {
          est += Math.min(10, Math.max(0.5, Number(tag[2])));
          afterSpeech = false;
        } else {
          speed = Math.min(1, Math.max(0.6, Number(tag[2])));
        }
        continue;
      }
      const count = ln.split(/\s+/).length;
      est += count * 0.55 / speed + (afterSpeech ? lineGap : 0);
      afterSpeech = true;
      lines += 1;
      words += count;
    }
    els.scriptStats.textContent = `${lines} spoken line${lines === 1 ? "" : "s"} · ${words} words · ${formatDuration(est)}`;
  }

  function updateVramAndLlm(vram, running, loadedId, managed, speechId, parkedId) {
    const meter = document.getElementById("vram-meter");
    meter.hidden = !vram;
    if (vram) {
      meter.value = 100 * vram.used_mib / vram.total_mib;
      els.vramPill.textContent = `VRAM ${(vram.used_mib / 1024).toFixed(1)} / ${(vram.total_mib / 1024).toFixed(1)} GB`;
    } else {
      els.vramPill.textContent = "VRAM unavailable";
    }
    const model = state.llms.find(m => m.id === loadedId);
    const speech = state.ttsModels.find(m => m.id === speechId);
    const name = speech?.name || model?.name || (running ? "External model" : null);
    const parked = state.ttsModels.find(m => m.id === parkedId);
    els.llmPill.textContent = [name && name + " loaded", parked && parked.name + " in RAM"]
      .filter(Boolean).join(" · ") || "No model loaded";
    els.llmPill.classList.toggle("loaded", Boolean(name || parked));
    state.canUnload = Boolean(speech || parked) || (running && managed);
    updateControls();
  }

  function setBusy(isBusy) {
    state.busy = isBusy;
    if (isBusy) {
      stopSamplePlayback();
      studioLayers.stop();
      els.passagePlayer.pause();
    }
    updateControls();
    els.lintBtn.disabled = isBusy;
    els.scriptSelect.disabled = isBusy;
    els.scriptInput.readOnly = isBusy;
    els.undo.disabled = isBusy;
    els.saveScriptBtn.disabled = isBusy;
    for (const button of document.querySelectorAll("[data-tag]")) button.disabled = isBusy;
    els.cancelJobBtn.classList.toggle("hidden", !isBusy);
    els.activitySpinner.classList.toggle("hidden", !isBusy);
    if (!isBusy) checkSessionChanges();
  }

  function showActivity(stage, progress = null, mode = "running") {
    els.activitySpinner.classList.toggle("hidden", mode !== "running");
    els.activityBar.classList.remove("hidden", "state-error", "state-done");
    if (mode === "error") els.activityBar.classList.add("state-error");
    if (mode === "done") els.activityBar.classList.add("state-done");
    els.activityStage.textContent = stage;
    if (progress === null && mode === "running") {
      els.progressFill.classList.add("indeterminate");
      els.progressFill.style.width = "";
    } else {
      els.progressFill.classList.remove("indeterminate");
      const pct = Math.max(0, Math.min(100, Math.round((progress ?? (mode === "done" ? 1 : 0)) * 100)));
      els.progressFill.style.width = `${pct}%`;
    }
  }

  function appendLog(line) {
    if (!line) return;
    els.activityLog.textContent += (els.activityLog.textContent ? "\n" : "") + line;
    els.activityLog.scrollTop = els.activityLog.scrollHeight;
  }

  function clearLog() {
    els.activityLog.textContent = "";
  }

  function selectedEngine() {
    return state.ttsModels.find(model => model.id === els.tts.value);
  }

  function selectedVoice() {
    return selectedEngine()?.voices.find(voice => voice.id === els.voice.value);
  }

  function remember(key, value) {
    try { localStorage.setItem("hypno_" + key, value); } catch { /* Optional preference */ }
  }

  function populateModels(select, models, init) {
    let choice = select.value;
    if (init) {
      try { choice = localStorage.getItem("hypno_" + select.id); } catch { /* Use default */ }
    }
    select.replaceChildren(...models.map(m => new Option(m.name + (m.ready ? "" : " · Setup needed"), m.id)));
    if (select === els.llm && !models.some(m => m.id === choice && m.ready) && init) {
      choice = state.defaultLlm;
    }
    if (models.some(m => m.id === choice)) select.value = choice;
  }

  function updateControls() {
    const llm = state.llms.find(m => m.id === els.llm.value);
    const engine = selectedEngine();
    const waiting = state.busy || state.loadingSample || state.savingDefault || state.savingTake || state.openingReview;
    rescripting.updateApply(waiting);
    speechReview.lock(waiting);
    editReview.disabled = waiting;
    updateButton.disabled = waiting || !readyUpdate;
    builder.lock(waiting);
    qualityMode.disabled = waiting;
    els.generateBtn.disabled = waiting || !llm?.ready;
    els.reviewWriting.disabled = els.generateBtn.disabled;
    developOptions.disabled = els.develop.disabled = els.revise.disabled = els.reviseMix.disabled = els.generateBtn.disabled;
    els.renderBtn.disabled = waiting || !engine?.ready || !selectedVoice();
    els.previewSelection.disabled = els.renderBtn.disabled;
    els.savedReview.disabled = waiting;
    els.resumeReview.disabled = waiting || !els.savedReview.value;
    els.stopLlmBtn.disabled = waiting || !state.canUnload;
    els.preview.disabled = waiting || !engine?.ready;
    els.defaultVoice.disabled = waiting;
    els.optEcho.disabled = waiting || !state.echoPresets;
    els.echoControls.disabled = waiting || !state.echoPresets;
    studioLayers.setLocked(waiting);
    temperatureControls.setLocked(waiting);
    for (const control of [els.profile, els.llm, els.tts, els.voice, els.exaggeration, els.cfg, els.importVoice]) {
      control.disabled = waiting;
    }
  }

  function updateModels() {
    const model = state.llms.find(m => m.id === els.llm.value);
    const engine = selectedEngine();
    if (!model || !engine) return;
    els.llmQuant.textContent = model.quant;
    els.llmHint.classList.toggle("hidden", model.ready);
    els.llmHint.textContent = !state.serverInstalled
      ? "Install llama-server in bin/llama. See README.md."
      : model.id === "qwen4"
        ? "Run .\\setup_models.ps1 -Model qwen4 in PowerShell, then refresh."
        : "Install the local Gemma GGUF. See README.md.";
    els.ttsHint.classList.toggle("hidden", engine.ready);
    const chatterbox = engine.id !== "qwen3";
    els.ttsHint.textContent = chatterbox
      ? `Run .\\setup_models.ps1 -Model ${engine.id} in PowerShell, then refresh.`
      : "Install Qwen3-TTS in the main environment. See README.md.";
    els.importVoice.classList.toggle("hidden", !chatterbox);
    els.chatterboxControls.classList.toggle("hidden", engine.id !== "chatterbox");
    for (const el of document.querySelectorAll("[data-qwen-only]")) el.classList.toggle("hidden", chatterbox);
    els.voiceHelp.textContent = engine.id === "turbo"
      ? "Ignores style and voice tags. Use a WAV you have permission to use. It must be longer than 5 seconds and at most 30 seconds."
      : chatterbox
      ? "Ignores style and voice tags. Use a 3–30 second WAV you have permission to use."
      : "Voice tags override this speaker from that point in the script.";
    els.voice.replaceChildren(...engine.voices.map(v => new Option(v.name, v.id)));
    const voice = engine.voices.find(v => v.id === state.lastVoices[engine.id])
      || engine.voices.find(v => v.is_default) || engine.voices[0];
    els.voice.value = voice.id;
    updateVoice();
  }

  function updateVoice() {
    const voice = selectedVoice();
    if (!voice) return;
    state.lastVoices[els.tts.value] = voice.id;
    els.voiceDesc.textContent = voice.description;
    if (els.tts.value === "qwen3") {
      const tag = document.getElementById("voice-tag");
      tag.dataset.tag = `[voice ${voice.id}]`;
      tag.title = "Switch to " + voice.name + " at the cursor";
      document.getElementById("voice-example").textContent = tag.dataset.tag;
    }
    els.defaultVoice.innerHTML = (voice.is_default ? ICONS.starFilled : ICONS.starOutline)
      + (voice.is_default ? "Default" : "Set default");
    els.defaultVoice.setAttribute("aria-pressed", String(voice.is_default));
    els.defaultVoice.title = "Default voice for " + selectedEngine().name;
    els.previewIcon.innerHTML = state.loadingSample ? '<span class="spinner"></span>'
        : state.playing ? ICONS.stop : ICONS.play;
    els.previewLabel.textContent = state.loadingSample ? "Preparing…" : state.playing ? "Stop" : "Preview";
    els.preview.title = "Play a local sample. Preparing a new sample unloads the text model.";
    els.preview.setAttribute("aria-label", els.previewLabel.textContent + " " + voice.name);
    els.preview.classList.toggle("playing", state.playing);
    updateControls();
  }

  function stopSamplePlayback() {
    sampleAudio.pause();
    sampleAudio.currentTime = 0;
    state.playing = false;
    updateVoice();
  }

  // A decorative waveform doubles as the preview's playback indicator.
  const wave = document.getElementById("wave");
  for (let i = 0; i < 44; i++) {
    const bar = document.createElementNS("http://www.w3.org/2000/svg", "path");
    const scale = 0.5 + 0.5 * Math.sin(i * 0.53 - 1.1);
    const h = 2 + scale * (6 + 8 * Math.cos(i * 2.44) ** 2);
    bar.setAttribute("d", `M${2 + 3.92 * i} ${18 - h}v${2 * h}`);
    wave.appendChild(bar);
  }
  sampleAudio.addEventListener("timeupdate", () => {
    const place = sampleAudio.currentTime / sampleAudio.duration;
    [...wave.children].forEach((bar, i) => bar.classList.toggle("elapsed", i / wave.children.length < place));
  });
  sampleAudio.addEventListener("ended", stopSamplePlayback);

  function speechSettings() {
    const settings = {tts: els.tts.value, profile: els.profile.value};
    if (els.tts.value === "chatterbox") {
      settings.exaggeration = Number(els.exaggeration.value);
      settings.cfg_weight = Number(els.cfg.value);
    }
    return settings;
  }

  els.preview.addEventListener("click", async () => {
    if (state.playing) return stopSamplePlayback();
    studioLayers.stop();
    els.passagePlayer.pause();
    els.audioPlayer.pause();
    const voice = selectedVoice();
    const url = new URL(voice.sample_url, location.href);
    url.search = new URLSearchParams(speechSettings());
    state.loadingSample = true;
    updateVoice();
    try {
      const resp = await fetch(url);
      if (!resp.ok) throw new Error((await resp.json()).detail || "Preview failed.");
      if (sampleAudio.src) URL.revokeObjectURL(sampleAudio.src);
      sampleAudio.src = URL.createObjectURL(await resp.blob());
      state.playing = true;
      await sampleAudio.play();
    } catch (err) {
      state.playing = false;
      showToast(err.message, "error");
    } finally {
      state.loadingSample = false;
      updateVoice();
      refreshStatus();
    }
  });

  els.defaultVoice.addEventListener("click", async () => {
    const voice = selectedVoice();
    if (voice.is_default) return;
    state.savingDefault = true;
    updateControls();
    try {
      const data = await apiFetch("/api/voices/default", {
        method: "PUT", body: JSON.stringify({tts: els.tts.value, voice: voice.id}),
      });
      selectedEngine().voices = data.voices;
      updateModels();
      showToast(voice.name + " is now the default for " + selectedEngine().name + ".");
    } catch (err) { showToast(err.message, "error"); }
    finally { state.savingDefault = false; updateControls(); }
  });

  els.importVoice.addEventListener("click", () => els.referenceFile.click());
  els.referenceFile.addEventListener("change", async () => {
    const file = els.referenceFile.files[0];
    if (!file) return;
    els.referenceFile.value = "";
    if (file.size > 12 * 1024 * 1024) return showToast("Choose a WAV under 12 MiB.", "error");
    stopSamplePlayback();
    const form = new FormData();
    form.append("file", file);
    try {
      const engine = els.tts.value;
      const resp = await fetch("/api/voices/reference?tts=" + encodeURIComponent(engine), {method: "POST", body: form});
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || "Could not import reference.");
      for (const model of state.ttsModels) {
        if (data.by_engine[model.id]) model.voices = data.by_engine[model.id];
      }
      state.lastVoices[engine] = data.id;
      updateModels();
      showToast("Voice saved locally.");
    } catch (err) { showToast(err.message, "error"); }
  });

  const profileHints = {
    balanced: "Adapts to available GPU memory.",
    speed: "Keeps GPU buffers ready between renders.",
    background: "Leaves more room for other apps.",
  };
  function updateProfile() {
    document.getElementById("profile-help").textContent = profileHints[els.profile.value];
  }
  try {
    const saved = localStorage.getItem("hypno_profile");
    if (Object.hasOwn(profileHints, saved)) els.profile.value = saved;
  } catch { /* Optional preference */ }
  updateProfile();
  els.profile.addEventListener("change", () => {
    remember("profile", els.profile.value);
    updateProfile();
  });

  for (const select of [els.tts, els.llm]) {
    select.addEventListener("change", () => {
      if (select === els.tts) stopSamplePlayback();
      remember(select.id, select.value);
      updateModels();
    });
  }
  els.voice.addEventListener("change", stopSamplePlayback);
  for (const slider of [els.exaggeration, els.cfg]) {
    slider.addEventListener("input", () => {
      document.querySelector(`output[for="${slider.id}"]`).textContent = Number(slider.value).toFixed(2);
      stopSamplePlayback();
    });
  }

  function escapeHtml(str) {
    return String(str)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function populateSelect(selectEl, items, placeholder) {
    const prev = selectEl.value;
    selectEl.innerHTML = `<option value="">${escapeHtml(placeholder)}</option>`;
    items.forEach((item) => {
      const opt = document.createElement("option");
      opt.value = item.filename;
      opt.textContent = item.filename;
      selectEl.appendChild(opt);
    });
    if (prev && items.some((i) => i.filename === prev)) {
      selectEl.value = prev;
    }
  }

  function resetTemplateConfirm() {
    state.confirmAction = null;
    if (state.confirmTimer) {
      clearTimeout(state.confirmTimer);
      state.confirmTimer = null;
    }
    els.deleteTemplateBtn.textContent = "Delete";
    els.deleteTemplateBtn.classList.remove("btn-danger");
    els.resetTemplateBtn.textContent = "Reset default";
    els.resetTemplateBtn.classList.remove("btn-danger");
  }

  function populateTemplatePicker(briefs = state.briefs, prompts = state.savedPrompts) {
    state.briefs = Array.isArray(briefs) ? briefs : [];
    state.savedPrompts = Array.isArray(prompts) ? prompts : [];

    const active = state.activeTemplate;
    let selectedVal = active
      ? encodeTemplateValue(active.kind, active.filename)
      : els.briefSelect.value;

    els.briefSelect.replaceChildren(new Option("Templates & saved prompts…", ""));

    if (state.briefs.length) {
      const group = document.createElement("optgroup");
      group.label = `Starting templates (${state.briefs.length})`;
      for (const item of state.briefs) {
        group.appendChild(new Option(briefOptionLabel(item), encodeTemplateValue("brief", item.filename)));
      }
      els.briefSelect.appendChild(group);
    }

    if (state.savedPrompts.length) {
      const group = document.createElement("optgroup");
      group.label = `Saved prompts (${state.savedPrompts.length})`;
      for (const item of state.savedPrompts) {
        group.appendChild(new Option(savedPromptOptionLabel(item), encodeTemplateValue("prompt", item.filename)));
      }
      els.briefSelect.appendChild(group);
    }

    if (active?.kind === "brief") {
      const match = state.briefs.find((b) => b.filename === active.filename);
      if (match) {
        active.source = match.source;
        active.style = match.style || null;
        active.is_example = match.is_example;
        active.has_local = match.has_local;
        active.is_overridden = match.is_overridden;
      } else {
        state.activeTemplate = null;
        selectedVal = "";
      }
    } else if (active?.kind === "prompt") {
      const match = state.savedPrompts.find((p) => p.filename === active.filename);
      if (match) {
        active.name = match.name || active.name;
      } else {
        state.activeTemplate = null;
        selectedVal = "";
      }
    }

    const validValues = new Set([...els.briefSelect.options].map((o) => o.value));
    els.briefSelect.value = selectedVal && validValues.has(selectedVal) ? selectedVal : "";
    updatePromptDirty();
  }

  function maxTokensToLength(maxTokens) {
    if (maxTokens <= 2048) return "short";
    if (maxTokens <= 3840) return "standard";
    if (maxTokens <= 7168) return "long";
    return "extended";
  }

  function selectedParts() {
    return els.parts.filter(box => box.checked).map(box => box.value);
  }

  function updatePartControls() {
    const single = selectedParts().length === 1;
    for (const box of els.parts) box.disabled = single && box.checked;
    updatePromptDirty();
  }

  for (const box of els.parts) {
    box.addEventListener("change", () => {
      updatePartControls();
      maybeAutoFillOutputFilename();
    });
  }

  function getCurrentPromptState() {
    const maxTokens = parseInt(els.maxTokens.value, 10) || 3072;
    return {
      prompt: normalizePromptText(els.promptInput.value),
      style: state.selectedStyle,
      mode: els.promptMode.value,
      max_tokens: maxTokens,
      length: maxTokensToLength(maxTokens),
      parts: selectedParts(),
    };
  }

  function updatePromptDirty() {
    rescripting.sync(state.selectedStyle);
    checkPrompt();
    expansion.classList.toggle("hidden", state.selectedStyle === "rescripting" || els.promptMode.value === "brief");
    const active = state.activeTemplate;
    const dirty = isTemplateDirty(active, getCurrentPromptState());
    els.promptDirty.classList.toggle("hidden", !dirty);
    els.newTemplateBtn.disabled = state.savingTemplate;
    els.briefSelect.disabled = state.savingTemplate;

    if (!active) {
      resetTemplateConfirm();
      els.templateSource.className = "template-tag hidden";
      els.templateSource.textContent = "";
      els.saveTemplateBtn.textContent = "Save as…";
      els.saveTemplateBtn.title = "Save the current prompt as a starting template or saved prompt";
      els.saveTemplateBtn.disabled = state.savingTemplate;
      els.saveTemplateBtn.classList.remove("writing-action");
      els.saveNextPromptBtn.classList.add("hidden");
      els.deleteTemplateBtn.classList.add("hidden");
      els.resetTemplateBtn.classList.add("hidden");
      els.discardTemplateBtn.classList.add("hidden");
      els.templateHint.classList.add("hidden");
      return;
    }

    if (active.kind === "brief") {
      if (active.source === "override") {
        els.templateSource.className = "template-tag is-override";
        els.templateSource.textContent = "Local override";
      } else if (active.source === "local") {
        els.templateSource.className = "template-tag is-local";
        els.templateSource.textContent = "Custom · .md";
      } else {
        els.templateSource.className = "template-tag";
        els.templateSource.textContent = "Built-in";
      }

      els.saveTemplateBtn.textContent = "Save";
      els.saveTemplateBtn.title = active.is_example
        ? `Save edits locally to briefs/${active.filename} (keeps built-in example unchanged)`
        : `Save changes to briefs/${active.filename}`;
      els.saveTemplateBtn.disabled = state.savingTemplate || !dirty;
      els.saveTemplateBtn.classList.toggle("writing-action", dirty);

      els.saveNextPromptBtn.classList.add("hidden");
      const canDelete = !active.is_example;
      const canReset = Boolean(active.is_overridden);
      els.deleteTemplateBtn.classList.toggle("hidden", !canDelete);
      els.deleteTemplateBtn.disabled = state.savingTemplate;
      els.resetTemplateBtn.classList.toggle("hidden", !canReset);
      els.resetTemplateBtn.disabled = state.savingTemplate;
      els.discardTemplateBtn.classList.toggle("hidden", !dirty);
      els.discardTemplateBtn.disabled = state.savingTemplate;
      if ((state.confirmAction === "delete" && !canDelete) || (state.confirmAction === "reset" && !canReset)) {
        resetTemplateConfirm();
      }

      if (active.source === "example" && dirty) {
        els.templateHint.textContent = "Saving writes a local copy in briefs/. The built-in example stays unchanged.";
        els.templateHint.classList.remove("hidden");
      } else if (active.source === "override") {
        els.templateHint.textContent = "Local override in briefs/. Reset default restores the built-in example.";
        els.templateHint.classList.remove("hidden");
      } else {
        els.templateHint.classList.add("hidden");
      }
      return;
    }

    els.templateSource.className = "template-tag is-prompt";
    els.templateSource.textContent = "Saved prompt";
    els.saveTemplateBtn.textContent = "Save";
    els.saveTemplateBtn.title = `Save prompt text and session settings to saved_prompts/${active.filename}`;
    els.saveTemplateBtn.disabled = state.savingTemplate || !dirty;
    els.saveTemplateBtn.classList.toggle("writing-action", dirty);
    els.saveNextPromptBtn.classList.remove("hidden");
    els.saveNextPromptBtn.disabled = state.savingTemplate;
    els.deleteTemplateBtn.classList.remove("hidden");
    els.deleteTemplateBtn.disabled = state.savingTemplate;
    els.resetTemplateBtn.classList.add("hidden");
    if (state.confirmAction === "reset") resetTemplateConfirm();
    els.discardTemplateBtn.classList.toggle("hidden", !dirty);
    els.discardTemplateBtn.disabled = state.savingTemplate;
    els.templateHint.classList.add("hidden");
  }

  function outputSettings() {
    return {output_dir: els.outputDir.value.trim(), filename: els.outputFilename.value.trim() || defaultOutputStem()};
  }

  let nameTimer;
  function suggestExportName() {
    clearTimeout(nameTimer);
    nameTimer = setTimeout(async () => {
      const body = JSON.stringify(outputSettings());
      const hint = document.getElementById("export-hint");
      try {
        const next = await apiFetch("/api/render/name", {method: "POST", body});
        if (body !== JSON.stringify(outputSettings())) return;
        hint.textContent = (next.renamed ? "Name taken · Next export " : "Next export ") + next.filename;
        hint.classList.toggle("warn", next.renamed);
      } catch {
        hint.classList.remove("warn");
        hint.textContent = "Studio will check for existing files before rendering.";
      }
    }, 250);
  }
  els.outputFilename.addEventListener("input", suggestExportName);
  els.outputDir.addEventListener("input", suggestExportName);

  function defaultOutputStem() {
    return state.scriptStem || sessionStem();
  }

  function sessionStem() {
    return [state.outputBase, state.selectedStyle, selectedParts().join("-")].join("_");
  }

  function maybeAutoFillOutputFilename(base = state.outputBase) {
    state.outputBase = base;
    const stem = defaultOutputStem();
    const current = els.outputFilename.value.trim();
    if (!current || current === state.lastAutoFilledOutputStem) {
      els.outputFilename.value = stem;
      suggestExportName();
      state.lastAutoFilledOutputStem = stem;
    }
  }

  // Keep the structured exercise and ordinary prompt independent when switching cards.
  const styleDrafts = new Map();
  async function selectSessionStyle(styleId, manual = false) {
    if (!styleId || state.selectedStyle === styleId) return;
    const structured = styleId === "rescripting";
    if (manual && structured !== (state.selectedStyle === "rescripting")) {
      styleDrafts.set(!structured, {text: els.promptInput.value, template: state.activeTemplate,
        base: state.outputBase, mode: els.promptMode.value});
      const saved = styleDrafts.get(structured);
      els.promptInput.value = saved?.text || "";
      els.promptMode.value = saved?.mode || "auto";
      state.activeTemplate = saved?.template || null;
      state.outputBase = saved?.base || "session";
      els.briefSelect.value = saved?.template ? encodeTemplateValue(saved.template.kind, saved.template.filename) : "";
      els.restorePrompt.classList.add("hidden");
    }
    stashCurrentSysPromptDraft();
    state.selectedStyle = styleId;
    try {
      window.localStorage.setItem(STYLE_STORAGE_KEY, styleId);
    } catch (_) {
      // Ignore storage restrictions
    }
    renderStyleCards();
    maybeAutoFillOutputFilename();
    updateStyleBadgeAndPlaceholder();
    updatePromptDirty();
    try {
      await loadSystemPrompt(state.selectedStyle, els.sysPromptVariant.value);
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function showLintBanner(lintData) {
    if (!lintData) {
      els.lintBanner.classList.add("hidden");
      return;
    }
    const { fixes = [], warnings = [], errors = [] } = lintData;
    if (errors.length === 0 && warnings.length === 0 && fixes.length === 0) {
      els.lintBanner.className = "lint-banner ok";
      els.lintBanner.innerHTML = "<strong>Lint clean:</strong> No formatting issues found.";
      return;
    }
    const cls = errors.length > 0 ? "err" : "warn";
    const summaryParts = [];
    if (fixes.length) summaryParts.push(`${fixes.length} auto-fix${fixes.length === 1 ? "" : "es"}`);
    if (warnings.length) summaryParts.push(`${warnings.length} warning${warnings.length === 1 ? "" : "s"}`);
    if (errors.length) summaryParts.push(`${errors.length} error${errors.length === 1 ? "" : "s"}`);

    const items = [...errors.map((e) => `Error: ${e}`), ...warnings.map((w) => `Warning: ${w}`), ...fixes.slice(0, 6).map((f) => `Fixed: ${f}`)];
    if (fixes.length > 6) items.push(`…and ${fixes.length - 6} more auto-fixes`);

    els.lintBanner.className = `lint-banner ${cls}`;
    els.lintBanner.innerHTML =
      `<strong>Lint summary (${summaryParts.join(", ")}):</strong>` +
      `<ul>${items.map((it) => `<li>${escapeHtml(it)}</li>`).join("")}</ul>`;
  }

  function promptKey(style, variant) {
    return `${style}:${variant}`;
  }

  function getStyleMeta(styleId) {
    return state.styles.find((s) => s.id === styleId) || null;
  }

  function stashCurrentSysPromptDraft() {
    const key = promptKey(state.systemPromptStyle, state.systemPromptVariant);
    if (els.sysPromptInput.value !== state.systemPromptLoaded) {
      state.systemPromptDrafts[key] = els.sysPromptInput.value;
    } else {
      delete state.systemPromptDrafts[key];
    }
  }

  function updateStyleBadgeAndPlaceholder() {
    const meta = getStyleMeta(state.selectedStyle);
    const fallbackNames = {
      classic: "Classic Trance",
      mantra: "Mantra & Affirmations",
      identity: "Identity Imprint",
    };
    const label = meta ? meta.name : (fallbackNames[state.selectedStyle] || "Classic Trance");
    const variantLabel = els.sysPromptVariant.value === "compact" ? "Compact" : "Full";
    const sourceLabel = state.systemPromptSource === "local" ? "Local" : "Default";
    els.sysPromptSummary.textContent = `${label} · ${variantLabel} · ${sourceLabel}`;
    els.sysPromptBar.title = state.systemPromptFilename
      ? `${state.systemPromptSource === "local" ? "prompts" : "defaults"}/${state.systemPromptFilename}`
      : "";
    els.sysPromptStyleBadge.textContent = state.systemPromptFilename
      ? `${label} · ${sourceLabel} (${state.systemPromptFilename})`
      : label;
    if (meta && meta.placeholder) {
      els.promptInput.placeholder = meta.placeholder;
    }
  }

  function pulseSysPromptBar() {
    els.sysPromptBar.classList.add("synced");
    clearTimeout(state.systemPromptSyncTimer);
    state.systemPromptSyncTimer = setTimeout(() => {
      els.sysPromptBar.classList.remove("synced");
    }, 1000);
  }

  function syncInspectSysPromptBtn() {
    const isOpen = Boolean(els.writingOptions.open);
    els.inspectSysPromptBtn.setAttribute("aria-expanded", String(isOpen));
    els.inspectSysPromptBtn.textContent = isOpen ? "Hide" : "Inspect / edit";
  }

  function renderStyleCards(styles = state.styles) {
    state.styles = styles;
    const names = {classic: "Trance", mantra: "Mantra", identity: "Identity"};
    els.styleGrid.replaceChildren(...styles.map(style => {
      const button = document.createElement("button");
      button.textContent = names[style.id] || style.name;
      button.title = style.name;
      button.setAttribute("aria-pressed", String(style.id === state.selectedStyle));
      button.addEventListener("click", () => selectSessionStyle(style.id, true));
      return button;
    }));
    document.getElementById("style-help").textContent = getStyleMeta(state.selectedStyle)?.subtitle || "";
  }

  function updateSysPromptDirty() {
    const dirty = els.sysPromptInput.value !== state.systemPromptLoaded;
    els.sysPromptDirty.classList.toggle("hidden", !dirty);
    els.sysPromptBarDirty.classList.toggle("hidden", !dirty);
  }

  async function loadSystemPrompt(style, variant, { forceReload = false } = {}) {
    const seq = ++state.systemPromptLoadSeq;
    const url = `/api/system-prompt?style=${encodeURIComponent(style)}&variant=${encodeURIComponent(variant)}`;
    const data = await apiFetch(url);
    if (seq !== state.systemPromptLoadSeq) return;
    state.systemPromptStyle = data.style || style;
    state.systemPromptVariant = data.variant || variant;
    state.systemPromptSource = data.source || "default";
    state.systemPromptFilename = data.filename || "";
    state.systemPromptLoaded = data.content;
    const key = promptKey(state.systemPromptStyle, state.systemPromptVariant);
    if (forceReload) {
      delete state.systemPromptDrafts[key];
    }
    const draft = state.systemPromptDrafts[key];
    els.sysPromptInput.value = draft !== undefined ? draft : data.content;
    updateStyleBadgeAndPlaceholder();
    updateSysPromptDirty();
  }

  async function refreshStatus(initDefaults = false) {
    try {
      const status = await apiFetch("/api/status");
      if (status.studio_api !== 1 || !status.session_styles?.some(s => s.id === "rescripting") ||
          !Array.isArray(status.session_parts) ||
          !Array.isArray(status.llms) || !Array.isArray(status.tts_models)) {
        throw new Error("This page and the running Studio server use different versions. Restart Studio with .\\start_app.ps1 and click Retry.");
      }
      state.llms = status.llms;
      state.defaultLlm = status.default_llm;
      state.serverInstalled = status.server_installed;
      state.ttsModels = status.tts_models;
      state.echoPresets = status.echo_presets;
      document.getElementById("echo-unavailable").classList.toggle("hidden", !!state.echoPresets);
      if (initDefaults || !state.echoPresets) els.optEcho.checked = false;
      if (initDefaults && state.echoPresets) setEchoPreset("long");
      else updateEchoControls();
      state.defaultAudioLayers = status.default_audio_layers ?? null;
      studioLayers.setPresets(status.binaural_presets, status.pulse_presets, initDefaults, state.defaultAudioLayers);
      builder.setLayerPresets(status.binaural_presets, status.pulse_presets, initDefaults, state.defaultAudioLayers);
      temperatureControls.applyServerDefaults(
        status.default_temperatures,
        status.saved_temperatures,
        initDefaults,
        status.temperature_limits,
      );
      populateModels(els.llm, state.llms, initDefaults);
      populateModels(els.tts, state.ttsModels, initDefaults);
      updateModels();
      updateVramAndLlm(status.vram, status.llm_running, status.loaded_llm, status.llm_managed, status.loaded_tts, status.parked_tts);
      clearTimeout(state.idleCheck);
      if ((status.loaded_tts || status.parked_tts) && status.tts_expires_in != null) {
        state.idleCheck = setTimeout(() => {
          if (!state.busy && !state.loadingSample) refreshStatus();
        }, 1000 * status.tts_expires_in + 750);
      }
      populateTemplatePicker(status.briefs || [], status.saved_prompts || []);
      populateSelect(els.scriptSelect, status.scripts || [], "Load script…");
      if (Array.isArray(status.session_styles) && status.session_styles.length) {
        if (initDefaults) {
          let storedStyle = null;
          try {
            storedStyle = window.localStorage.getItem(STYLE_STORAGE_KEY);
          } catch (_) {
            storedStyle = null;
          }
          const validIds = new Set(status.session_styles.map((s) => s.id));
          if (storedStyle && validIds.has(storedStyle)) {
            state.selectedStyle = storedStyle;
          } else if (status.default_style && validIds.has(status.default_style)) {
            state.selectedStyle = status.default_style;
          } else {
            state.selectedStyle = status.session_styles[0].id;
          }
        }
        renderStyleCards(status.session_styles);
        updateStyleBadgeAndPlaceholder();
        updatePromptDirty();
      }
      if (initDefaults) {
        if (!els.outputDir.value.trim()) {
          els.outputDir.value = status.default_output_dir || "";
        }
        maybeAutoFillOutputFilename();
      }
      document.getElementById("startup-error").classList.add("hidden");
      return true;
    } catch (err) {
      document.getElementById("startup-message").textContent = err.message;
      document.getElementById("startup-error").classList.remove("hidden");
      els.llmPill.textContent = "Studio unavailable";
      return false;
    }
  }

  function subscribeJob(jobId, handlers) {
    if (state.activeEventSource) {
      state.activeEventSource.close();
      state.activeEventSource = null;
    }
    state.activeJobId = jobId;
    const es = new EventSource(`/api/jobs/${encodeURIComponent(jobId)}/events`);
    state.activeEventSource = es;

    es.addEventListener("status", (e) => {
      const data = JSON.parse(e.data);
      if ("vram" in data) {
        updateVramAndLlm(data.vram, Boolean(data.loaded_llm), data.loaded_llm, data.llm_managed, data.loaded_tts, data.parked_tts);
      }
      if (data.stage) showActivity(data.stage, data.progress ?? null, "running");
      if (data.log) appendLog(data.log);
      if (handlers.onStatus) handlers.onStatus(data);
    });

    es.addEventListener("token", (e) => {
      const data = JSON.parse(e.data);
      if (handlers.onToken) handlers.onToken(data.text || "");
    });

    es.addEventListener("reset_stream", (e) => {
      const data = JSON.parse(e.data);
      if (handlers.onResetStream) handlers.onResetStream(data);
    });

    es.addEventListener("replace_stream", (e) => {
      const data = JSON.parse(e.data);
      if (handlers.onReplaceStream) handlers.onReplaceStream(data.text || "");
    });

    const finalize = (kind, e) => {
      es.close();
      state.activeEventSource = null;
      state.activeJobId = null;
      setBusy(false);
      const payload = JSON.parse(e.data);
      if (kind !== "done") handlers.onFailure?.(payload.error || "Generation stopped.");
      if (kind === "done") {
        if (handlers.onDone) handlers.onDone(payload.result);
      } else if (kind === "cancelled") {
        showActivity(payload.error || "Cancelled", 0, "error");
        appendLog(payload.error || "Cancelled.");
        showToast("Operation cancelled.", "error");
      } else {
        showActivity(`Error: ${payload.error || "Unknown error"}`, 0, "error");
        appendLog(`ERROR: ${payload.error || "Unknown error"}`);
        els.activityLog.classList.remove("hidden");
        els.toggleLogBtn.textContent = "Hide Log";
        showToast(payload.error || "Operation failed.", "error");
      }
      refreshStatus(false);
    };

    es.addEventListener("done", (e) => finalize("done", e));
    es.addEventListener("error", (e) => {
      if (e.data) {
        finalize("error", e);
      } else if (state.activeJobId === jobId) {
        es.close();
        state.activeEventSource = null;
        state.activeJobId = null;
        setBusy(false);
        handlers.onFailure?.("Connection lost to job stream.");
        showActivity("Connection lost to job stream", 0, "error");
      }
    });
    es.addEventListener("cancelled", (e) => finalize("cancelled", e));
  }

  // --- Event Listeners ---

  els.toggleLogBtn.addEventListener("click", () => {
    const hidden = els.activityLog.classList.toggle("hidden");
    els.toggleLogBtn.textContent = hidden ? "Show Log" : "Hide Log";
  });

  els.cancelJobBtn.addEventListener("click", async () => {
    if (!state.activeJobId) return;
    try {
      const job = state.activeJobId;
      const response = await apiFetch(`/api/jobs/${encodeURIComponent(job)}/cancel`, { method: "POST" });
      if (response.cancelled && job === state.activeJobId) showActivity("Cancelling…", null, "running");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  els.stopLlmBtn.addEventListener("click", async () => {
    try {
      els.stopLlmBtn.disabled = true;
      const res = await apiFetch("/api/llm/stop", { method: "POST" });
      clearTimeout(state.idleCheck);
      updateVramAndLlm(res.vram, res.llm_running);
      showToast("Model unloaded.");
    } catch (err) {
      showToast(err.message, "error");
      refreshStatus(false);
    }
  });

  async function saveSavedPromptByName(name, promptText, { asNext = false } = {}) {
    const maxTokens = parseInt(els.maxTokens.value, 10) || 3072;
    const length = maxTokensToLength(maxTokens);
    const res = await apiFetch("/api/prompts/save", {
      method: "POST",
      body: JSON.stringify({
        name,
        prompt: promptText,
        style: state.selectedStyle,
        mode: els.promptMode.value,
        max_tokens: maxTokens,
        length,
        parts: selectedParts(),
      }),
    });
    els.restorePrompt.classList.add("hidden");
    els.promptInput.value = promptText;
    state.activeTemplate = {
      kind: "prompt",
      filename: res.filename,
      stem: res.stem,
      name: res.name || name,
      snapshot: {
        prompt: normalizePromptText(promptText),
        style: res.style || state.selectedStyle,
        mode: res.mode || els.promptMode.value,
        max_tokens: res.max_tokens || maxTokens,
        parts: res.parts,
      },
    };
    populateTemplatePicker(state.briefs, res.prompts || []);
    maybeAutoFillOutputFilename(res.stem);
    showToast(asNext ? `Saved next version "${res.name}" locally.` : `Saved prompt "${res.name}" locally.`);
    return res;
  }

  const openTemplateDialog = createTemplateDialog({
    getSelectedStyle() {
      return state.selectedStyle;
    },
    getSessionContext() {
      const styleMeta = getStyleMeta(state.selectedStyle);
      const styleLabel = styleMeta ? styleMeta.name : state.selectedStyle;
      const lengthLabel = els.maxTokens.selectedOptions[0]?.textContent.split(" · ")[0] || "Standard";
      return [styleLabel, selectedParts().join(" + "), state.selectedStyle === "rescripting" ? "Custom pauses" : lengthLabel].join(" · ");
    },
    async onSaveBrief(name, content) {
      const res = await apiFetch("/api/briefs", {
        method: "POST",
        body: JSON.stringify({ name, content }),
      });
      els.restorePrompt.classList.add("hidden");
      els.promptInput.value = res.content;
      state.activeTemplate = {
        kind: "brief",
        filename: res.filename,
        stem: res.stem,
        source: res.source,
        style: res.style || null,
        is_example: res.is_example,
        has_local: res.has_local,
        is_overridden: res.is_overridden,
        content: normalizePromptText(res.content),
      };
      if (res.style && state.styles.some((s) => s.id === res.style) && state.selectedStyle !== res.style) {
        await selectSessionStyle(res.style);
        pulseSysPromptBar();
      }
      populateTemplatePicker(res.briefs || state.briefs, state.savedPrompts);
      maybeAutoFillOutputFilename(res.stem);
      showToast(`Created template "${res.filename}" locally.`);
    },
    async onSavePrompt(name, content) {
      await saveSavedPromptByName(name, content, { asNext: false });
    },
  });

  els.newTemplateBtn.addEventListener("click", () => {
    resetTemplateConfirm();
    const dirty = isTemplateDirty(state.activeTemplate, getCurrentPromptState());
    const hasText = Boolean(els.promptInput.value.trim());
    openTemplateDialog({
      mode: "new",
      defaultKind: "brief",
      currentText: els.promptInput.value,
      preferCurrent: hasText && (!state.activeTemplate || dirty),
    });
  });

  els.saveTemplateBtn.addEventListener("click", async () => {
    resetTemplateConfirm();
    const text = els.promptInput.value;
    if (!text.trim()) {
      showToast("Enter a prompt before saving.", "error");
      els.promptInput.focus();
      return;
    }
    const active = state.activeTemplate;
    if (!active) {
      openTemplateDialog({
        mode: "save-as",
        defaultKind: state.selectedStyle === "rescripting" ? "prompt" : "brief",
        currentText: text,
        preferCurrent: true,
      });
      return;
    }
    state.savingTemplate = true;
    updatePromptDirty();
    try {
      if (active.kind === "brief") {
        const res = await apiFetch(`/api/briefs/${encodeURIComponent(active.filename)}`, {
          method: "PUT",
          body: JSON.stringify({ content: text }),
        });
        els.promptInput.value = res.content;
        state.activeTemplate = {
          kind: "brief",
          filename: res.filename,
          stem: res.stem,
          source: res.source,
          style: res.style || null,
          is_example: res.is_example,
          has_local: res.has_local,
          is_overridden: res.is_overridden,
          content: normalizePromptText(res.content),
        };
        if (res.style && state.styles.some((s) => s.id === res.style) && state.selectedStyle !== res.style) {
          await selectSessionStyle(res.style);
          pulseSysPromptBar();
        }
        populateTemplatePicker(res.briefs || state.briefs, state.savedPrompts);
        showToast(
          res.is_overridden
            ? `Saved local override for "${res.filename}" in briefs/.`
            : `Saved template "${res.filename}" locally.`
        );
      } else {
        await saveSavedPromptByName(active.name, text, { asNext: false });
      }
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      state.savingTemplate = false;
      updatePromptDirty();
    }
  });

  els.saveNextPromptBtn.addEventListener("click", async () => {
    resetTemplateConfirm();
    const active = state.activeTemplate;
    if (!active || active.kind !== "prompt") return;
    const text = els.promptInput.value;
    if (!text.trim()) {
      showToast("Enter a prompt before saving.", "error");
      els.promptInput.focus();
      return;
    }
    const nextName = suggestNextPromptName(active.name, state.savedPrompts);
    state.savingTemplate = true;
    updatePromptDirty();
    try {
      await saveSavedPromptByName(nextName, text, { asNext: true });
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      state.savingTemplate = false;
      updatePromptDirty();
    }
  });

  els.discardTemplateBtn.addEventListener("click", async () => {
    resetTemplateConfirm();
    const active = state.activeTemplate;
    if (!active) return;
    if (active.kind === "brief") {
      els.promptInput.value = active.content;
      updatePromptDirty();
      showToast("Discarded unsaved edits.");
      return;
    }
    const snap = active.snapshot;
    els.promptInput.value = snap.prompt;
    if (snap.mode && [...els.promptMode.options].some((o) => o.value === snap.mode)) {
      els.promptMode.value = snap.mode;
    }
    if (snap.max_tokens && [...els.maxTokens.options].some((o) => o.value === String(snap.max_tokens))) {
      els.maxTokens.value = String(snap.max_tokens);
    }
    for (const box of els.parts) box.checked = snap.parts.includes(box.value);
    updatePartControls();
    if (snap.style && state.styles.some((s) => s.id === snap.style)) {
      await selectSessionStyle(snap.style);
    }
    updatePromptDirty();
    showToast("Discarded unsaved edits.");
  });

  els.deleteTemplateBtn.addEventListener("click", async () => {
    const active = state.activeTemplate;
    if (!active || (active.kind === "brief" && active.is_example)) return;
    if (state.confirmAction !== "delete") {
      resetTemplateConfirm();
      state.confirmAction = "delete";
      els.deleteTemplateBtn.textContent = "Confirm?";
      els.deleteTemplateBtn.classList.add("btn-danger");
      state.confirmTimer = setTimeout(() => resetTemplateConfirm(), 4000);
      return;
    }

    resetTemplateConfirm();
    state.savingTemplate = true;
    updatePromptDirty();
    try {
      if (active.kind === "brief") {
        const res = await apiFetch(`/api/briefs/${encodeURIComponent(active.filename)}`, { method: "DELETE" });
        state.activeTemplate = null;
        els.briefSelect.value = "";
        populateTemplatePicker(res.briefs || [], state.savedPrompts);
        showToast(`Deleted template "${active.filename}".`);
      } else {
        const res = await apiFetch(`/api/prompts/${encodeURIComponent(active.filename)}`, { method: "DELETE" });
        state.activeTemplate = null;
        els.briefSelect.value = "";
        populateTemplatePicker(state.briefs, res.prompts || []);
        showToast(`Deleted saved prompt "${active.name}".`);
      }
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      state.savingTemplate = false;
      updatePromptDirty();
    }
  });

  els.resetTemplateBtn.addEventListener("click", async () => {
    const active = state.activeTemplate;
    if (!active || active.kind !== "brief" || !active.is_overridden) return;
    if (state.confirmAction !== "reset") {
      resetTemplateConfirm();
      state.confirmAction = "reset";
      els.resetTemplateBtn.textContent = "Confirm reset?";
      els.resetTemplateBtn.classList.add("btn-danger");
      state.confirmTimer = setTimeout(() => resetTemplateConfirm(), 4000);
      return;
    }

    resetTemplateConfirm();
    state.savingTemplate = true;
    updatePromptDirty();
    try {
      const res = await apiFetch(`/api/briefs/${encodeURIComponent(active.filename)}`, { method: "DELETE" });
      els.restorePrompt.classList.add("hidden");
      els.promptInput.value = res.content || "";
      state.activeTemplate = {
        kind: "brief",
        filename: res.filename,
        stem: res.stem,
        source: res.source,
        style: res.style || null,
        is_example: res.is_example,
        has_local: res.has_local,
        is_overridden: res.is_overridden,
        content: normalizePromptText(res.content),
      };
      if (res.style && state.styles.some((s) => s.id === res.style) && state.selectedStyle !== res.style) {
        await selectSessionStyle(res.style);
        pulseSysPromptBar();
      }
      populateTemplatePicker(res.briefs || [], state.savedPrompts);
      showToast(`Reset "${res.filename}" to built-in default.`);
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      state.savingTemplate = false;
      updatePromptDirty();
    }
  });

  els.promptInput.addEventListener("input", updatePromptDirty);
  els.promptMode.addEventListener("change", updatePromptDirty);
  els.maxTokens.addEventListener("change", updatePromptDirty);

  els.briefSelect.addEventListener("change", async () => {
    resetTemplateConfirm();
    const rawVal = els.briefSelect.value;
    const decoded = decodeTemplateValue(rawVal);
    if (!decoded) {
      state.activeTemplate = null;
      updatePromptDirty();
      return;
    }
    try {
      if (decoded.kind === "brief") {
        const data = await apiFetch(`/api/briefs/${encodeURIComponent(decoded.filename)}`);
        if (els.briefSelect.value !== rawVal) return;
        els.restorePrompt.classList.add("hidden");
        els.promptInput.value = data.content || "";
        state.activeTemplate = {
          kind: "brief",
          filename: data.filename,
          stem: data.stem,
          source: data.source,
          style: data.style || null,
          is_example: data.is_example,
          has_local: data.has_local,
          is_overridden: data.is_overridden,
          content: normalizePromptText(data.content),
        };
        let switchedStyle = false;
        if (!data.style && state.selectedStyle === "rescripting") await selectSessionStyle("classic");
        if (data.style && state.styles.some((s) => s.id === data.style)) {
          switchedStyle = state.selectedStyle !== data.style;
          await selectSessionStyle(data.style);
          if (switchedStyle) pulseSysPromptBar();
        }
        els.briefSelect.value = encodeTemplateValue("brief", data.filename);
        maybeAutoFillOutputFilename(data.stem);
        updatePromptDirty();
        const styleMeta = data.style ? getStyleMeta(data.style) : null;
        showToast(
          switchedStyle && styleMeta
            ? `Loaded ${data.filename} · Switched style to ${styleMeta.name}`
            : styleMeta
              ? `Loaded ${data.filename} (${styleMeta.name})`
              : `Loaded template ${data.filename}`
        );
      } else {
        const data = await apiFetch(`/api/prompts/${encodeURIComponent(decoded.filename)}`);
        if (els.briefSelect.value !== rawVal) return;
        els.restorePrompt.classList.add("hidden");
        els.promptInput.value = data.prompt || "";
        if (data.mode && [...els.promptMode.options].some((o) => o.value === data.mode)) {
          els.promptMode.value = data.mode;
        }
        if (data.max_tokens && [...els.maxTokens.options].some((o) => o.value === String(data.max_tokens))) {
          els.maxTokens.value = String(data.max_tokens);
        } else if (data.length) {
          const lengthMap = { short: "1536", standard: "3072", long: "5120", extended: "12288" };
          if (lengthMap[data.length]) els.maxTokens.value = lengthMap[data.length];
        }
        for (const box of els.parts) box.checked = data.parts.includes(box.value);
        state.activeTemplate = {
          kind: "prompt",
          filename: data.filename,
          stem: data.stem,
          name: data.name || data.stem,
          snapshot: {
            prompt: normalizePromptText(data.prompt),
            style: data.style || state.selectedStyle,
            mode: els.promptMode.value,
            max_tokens: parseInt(els.maxTokens.value, 10) || 3072,
            parts: data.parts,
          },
        };
        updatePartControls();
        if (data.style && state.styles.some((s) => s.id === data.style)) {
          await selectSessionStyle(data.style);
        }
        els.briefSelect.value = encodeTemplateValue("prompt", data.filename);
        maybeAutoFillOutputFilename(data.stem);
        updatePromptDirty();
        showToast(`Loaded saved prompt "${state.activeTemplate.name}".`);
      }
    } catch (err) {
      els.briefSelect.value = state.activeTemplate
        ? encodeTemplateValue(state.activeTemplate.kind, state.activeTemplate.filename)
        : "";
      updatePromptDirty();
      showToast(err.message, "error");
    }
  });

  els.scriptSelect.addEventListener("change", async () => {
    const filename = els.scriptSelect.value;
    if (!filename) return;
    try {
      const data = await apiFetch(`/api/scripts/${encodeURIComponent(filename)}`);
      if (state.busy || filename !== els.scriptSelect.value) return;
      els.scriptInput.value = data.content;
      state.originalPrompt = data.original_prompt;
      els.undo.classList.add("hidden");
      state.scriptStem = state.lastAutoFilledOutputStem = data.stem;
      els.outputFilename.value = data.stem;
      suggestExportName();
      els.lintBanner.classList.add("hidden");
      updateScriptStatsLocal();
      showToast(`Loaded script ${data.filename}`);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  els.inspectSysPromptBtn.addEventListener("click", () => {
    const nextOpen = !els.writingOptions.open;
    els.writingOptions.open = nextOpen;
    syncInspectSysPromptBtn();
    if (nextOpen) {
      els.writingOptions.scrollIntoView({ behavior: "smooth", block: "nearest" });
      els.sysPromptInput.focus();
      els.sysPromptInput.setSelectionRange(0, 0);
      els.sysPromptInput.scrollTop = 0;
    }
  });

  els.writingOptions.addEventListener("toggle", syncInspectSysPromptBtn);
  syncInspectSysPromptBtn();

  els.sysPromptVariant.addEventListener("change", async () => {
    stashCurrentSysPromptDraft();
    try {
      await loadSystemPrompt(state.selectedStyle, els.sysPromptVariant.value);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  els.sysPromptInput.addEventListener("input", () => {
    stashCurrentSysPromptDraft();
    updateSysPromptDirty();
  });

  els.reloadSysPromptBtn.addEventListener("click", async () => {
    try {
      await loadSystemPrompt(state.selectedStyle, els.sysPromptVariant.value, { forceReload: true });
      showToast("Reloaded system prompt from disk.");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  els.saveSysPromptBtn.addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/system-prompt", {
        method: "PUT",
        body: JSON.stringify({
          style: state.selectedStyle,
          variant: els.sysPromptVariant.value,
          content: els.sysPromptInput.value,
        }),
      });
      state.systemPromptLoaded = els.sysPromptInput.value;
      state.systemPromptSource = res.source || "local";
      state.systemPromptFilename = res.filename || state.systemPromptFilename;
      delete state.systemPromptDrafts[promptKey(state.selectedStyle, els.sysPromptVariant.value)];
      updateStyleBadgeAndPlaceholder();
      updateSysPromptDirty();
      const meta = getStyleMeta(res.style || state.selectedStyle);
      const styleLabel = meta ? meta.name : (res.style || state.selectedStyle);
      showToast(`Saved ${styleLabel} (${res.variant}) system prompt to disk.`);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  for (const input of [els.scriptInput, els.optLineGap, els.optParaGap]) {
    input.addEventListener("input", updateScriptStatsLocal);
  }

  els.lintBtn.addEventListener("click", async () => {
    const script = els.scriptInput.value;
    if (!script.trim()) {
      showToast("Script editor is empty.", "error");
      return;
    }
    try {
      const res = await apiFetch("/api/lint", {
        method: "POST",
        body: JSON.stringify({ script, style: state.selectedStyle }),
      });
      els.scriptInput.value = res.fixed_script;
      updateScriptStatsLocal();
      showLintBanner(res);
      showToast(res.changed ? `Applied ${res.fixes.length} lint auto-fix(es).` : "Script lint checked.");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.getElementById("rs-apply").addEventListener("click", async () => {
    const previous = scriptSnapshot();
    const script = rescripting.timing(previous.script);
    try {
      const result = await apiFetch("/api/rescripting/retime", {method: "POST", body: JSON.stringify({script})});
      if (state.busy || previous.script !== els.scriptInput.value || state.selectedStyle !== "rescripting") return;
      if (result.script !== previous.script) {
        state.previousScript = previous;
        els.undo.classList.remove("hidden");
        els.scriptInput.value = result.script;
        updateScriptStatsLocal();
      }
      showLintBanner(result);
      showToast("Pauses applied. Preview the passage or render to hear the new timing.");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  els.saveScriptBtn.addEventListener("click", async () => {
    const script = els.scriptInput.value;
    if (!script.trim()) {
      showToast("Nothing to save.", "error");
      return;
    }
    const baseName = outputSettings().filename.replace(/\.mp3$/i, "");
    try {
      const res = await apiFetch("/api/scripts/save", {
        method: "POST",
        body: JSON.stringify({ filename: baseName, script, original_prompt: state.originalPrompt }),
      });
      populateSelect(els.scriptSelect, res.scripts || [], "Load script…");
      els.scriptSelect.value = res.filename;
      suggestExportName();
      showToast(`Saved script to scripts/${res.filename}`);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  function currentPrompt() {
    return {prompt: els.promptInput.value.trim(), mode: els.promptMode.value};
  }

  function scriptSnapshot() {
    return {script: els.scriptInput.value, original: state.originalPrompt,
      filename: els.scriptSelect.value, stem: state.scriptStem};
  }

  function applyScript(text, original, lint, previous = scriptSnapshot(), stem = sessionStem()) {
    state.previousScript = previous;
    els.undo.classList.toggle("hidden", !previous.script.trim());
    els.scriptSelect.value = "";
    els.scriptInput.value = text;
    state.originalPrompt = original;
    state.scriptStem = stem;
    maybeAutoFillOutputFilename();
    els.scriptInput.scrollTop = 0;
    updateScriptStatsLocal();
    showLintBanner(lint?.applied || lint?.warnings?.length ? lint : null);
  }

  // A full paste or clearing the editor starts an unrelated script.
  els.scriptInput.addEventListener("beforeinput", event => {
    const editor = els.scriptInput;
    if (event.inputType === "insertFromPaste" && !editor.selectionStart && editor.selectionEnd === editor.value.length) {
      state.originalPrompt = null;
      state.scriptStem = null;
      maybeAutoFillOutputFilename();
    }
  });
  els.scriptInput.addEventListener("input", () => {
    if (!els.scriptInput.value.trim()) {
      state.originalPrompt = null;
      state.scriptStem = null;
      maybeAutoFillOutputFilename();
    }
  });

  function runWriting(develop, source, directions, handlers) {
    const {style, max_tokens, length, parts} = getCurrentPromptState();
    const target = develop ? "develop" : "generate";
    const body = {llm: els.llm.value, profile: els.profile.value, style, max_tokens, length, parts,
      temperature: temperatureControls.getValue(target),
      directions, ...preferences.request(), ...(source.script ? {script: source.script} : source.original)};
    if (develop) body.expansion = expansion.value;
    const url = develop ? "/api/prompts/develop" : source.script ? "/api/scripts/revise" : "/api/generate";
    if (!develop) {
      body.system_prompt = els.sysPromptInput.value.trim();
      body.auto_lint = els.genAutoLint.checked;
    }
    const message = directions === undefined ? "Script ready. Review the text and choose a voice." : "Draft ready.";
    return startWritingJob(url, body, handlers, message);
  }

  async function startWritingJob(url, body, handlers, message) {
    clearLog();
    setBusy(true);
    showActivity("Starting local writing session…");
    try {
      const {job_id} = await apiFetch(url, {method: "POST", body: JSON.stringify(body)});
      subscribeJob(job_id, {
        ...handlers,
        onDone(result) {
          showActivity(message, 1, "done");
          handlers.onDone(result);
        },
      });
    } catch (err) {
      setBusy(false);
      handlers.onFailure(err.message);
      showActivity(err.message, 0, "error");
    }
  }

  const openWriting = createWritingDialog({
    preferences, expansion, temperature: temperatureControls,
    run: runWriting,
    cancel: () => els.cancelJobBtn.click(),
    accept(develop, text, original, lint) {
      if (develop) {
        state.previousPrompt = els.promptInput.value;
        els.restorePrompt.classList.remove("hidden");
        els.promptInput.value = text;
        updatePromptDirty();
      } else {
        applyScript(text, original, lint);
      }
      if (develop && state.selectedStyle === "rescripting" && els.promptInput.classList.contains("hidden")) {
        rescripting.focus();
        showActivity("Review the imagined response before generating your script.", 1, "done");
        return;
      }
      const editor = develop ? els.promptInput : els.scriptInput;
      editor.focus();
      editor.scrollIntoView({block: "center"});
      showActivity(develop ? "Prompt updated. Develop it again or generate a script." : "Script updated. Review it before rendering.", 1, "done");
    },
  });

  els.restorePrompt.addEventListener("click", () => {
    els.promptInput.value = state.previousPrompt;
    els.restorePrompt.classList.add("hidden");
    updatePromptDirty();
  });

  function readyToWrite() {
    if (state.systemPromptStyle !== state.selectedStyle || state.systemPromptVariant !== els.sysPromptVariant.value) {
      showToast("Waiting for the selected system prompt. Reload it if needed.", "error");
      return false;
    }
    if (els.sysPromptInput.value.trim()) return true;
    showToast("System prompt cannot be empty.", "error");
    document.getElementById("writing-options").open = true;
    els.sysPromptInput.focus();
    return false;
  }

  function writingOptions() {
    return {
      rescripting: state.selectedStyle === "rescripting",
      context: [els.llm.selectedOptions[0].textContent, getStyleMeta(state.selectedStyle).name,
        selectedParts().join(" + ")].filter(Boolean).join(" · "),
      length: els.maxTokens.selectedOptions[0].textContent,
    };
  }

  function developPrompt(autoStart) {
    if (!rescripting.validate(true, true)) return;
    const original = currentPrompt();
    if (!original.prompt) {
      showToast("Enter a few notes in Prompt first.", "error");
      els.promptInput.focus();
      return;
    }
    openWriting({...writingOptions(), develop: true, autoStart, sources: [{label: "Current prompt", original}]});
  }
  els.develop.addEventListener("click", () => developPrompt(true));
  developOptions.addEventListener("click", () => developPrompt(false));

  function revise(fromMix) {
    if (!readyToWrite()) return;
    const {script, original_prompt: original} = fromMix ? state.rendered
      : {script: els.scriptInput.value, original_prompt: state.originalPrompt};
    const prompt = currentPrompt();
    const sources = [];
    if (script.trim()) sources.push({label: fromMix ? "Rendered script" : "Current script", script, original});
    if (original) sources.push({label: "Original prompt", original});
    if (prompt.prompt && (prompt.prompt !== original?.prompt || prompt.mode !== original.mode)) {
      sources.push({label: "Current prompt", original: prompt});
    }
    if (!sources.length) {
      showToast("Enter a prompt or load a script to revise.", "error");
      els.scriptInput.focus();
      return;
    }
    openWriting({...writingOptions(), sources});
  }

  els.revise.addEventListener("click", () => revise(false));
  els.reviseMix.addEventListener("click", () => revise(true));

  const openScriptReview = createScriptReview({
    snapshot: () => ({...scriptSnapshot(), restore: els.undo.classList.contains("hidden") ? null : state.previousScript}),
    cancel: () => els.cancelJobBtn.click(),
    run(body, handlers) {
      startWritingJob("/api/scripts/review", body, handlers, "Writing review ready.");
    },
    apply(text, {restore, ...previous}) {
      state.previousScript = text === previous.script ? restore : previous;
      els.undo.classList.toggle("hidden", !state.previousScript);
      els.scriptInput.value = text;
      showLintBanner(null);
      updateScriptStatsLocal();
    },
  });
  els.reviewWriting.addEventListener("click", () => {
    if (!els.scriptInput.value.trim()) {
      showToast("Enter a script to review first.", "error");
      els.scriptInput.focus();
      return;
    }
    openScriptReview(writingOptions().context, {
      llm: els.llm.value, profile: els.profile.value, style: state.selectedStyle,
      parts: selectedParts(), ...preferences.request(),
    });
  });

  els.generateBtn.addEventListener("click", () => {
    if (!rescripting.validate(false, selectedParts().includes("main"))) return;
    const original = currentPrompt();
    if (!original.prompt) {
      showToast("Please enter a prompt first.", "error");
      els.promptInput.focus();
      return;
    }
    if (!readyToWrite()) return;
    const previous = scriptSnapshot();
    // Keep this file's name if the next piece is configured while writing.
    const stem = sessionStem();
    let streamed = "";
    function replace(text) {
      streamed = text;
      els.scriptInput.value = text;
      els.scriptInput.scrollTop = els.scriptInput.scrollHeight;
      updateScriptStatsLocal();
    }
    runWriting(false, {original}, undefined, {
      onToken(piece) { replace(streamed + piece); },
      onResetStream() { replace(""); },
      onReplaceStream: replace,
      onFailure() { replace(previous.script); },
      onDone(result) {
        applyScript(result.script, original, result.lint, previous, stem);
        showToast(`Script generated (${result.mode_used} mode).`);
      },
    });
  });

  async function browseFolder(button, field) {
    try {
      button.disabled = true;
      const res = await apiFetch("/api/pick-folder", {
        method: "POST",
        body: JSON.stringify({ initial_dir: field.value.trim() || null }),
      });
      if (!res.cancelled && res.path) {
        field.value = res.path;
        field.dispatchEvent(new Event("input", {bubbles: true}));
      }
    } catch (err) {
      showToast(`Folder picker error: ${err.message}`, "error");
    } finally {
      button.disabled = false;
    }
  }
  els.browseFolderBtn.addEventListener("click", () => browseFolder(els.browseFolderBtn, els.outputDir));

  const echoFields = {
    delay_ms: document.getElementById("echo-delay-ms"),
    db: document.getElementById("echo-db"),
    repeats: document.getElementById("echo-repeats"),
  };
  const echoButtons = els.echoControls.querySelectorAll("[data-echo-preset]");

  function setEchoPreset(name) {
    const preset = state.echoPresets[name];
    for (const [key, field] of Object.entries(echoFields)) field.value = preset[key];
    updateEchoControls();
  }

  function updateEchoControls() {
    els.echoControls.classList.toggle("hidden", !els.optEcho.checked);
    if (!els.optEcho.checked) return;
    for (const button of echoButtons) {
      const preset = state.echoPresets[button.dataset.echoPreset];
      const matches = Object.entries(echoFields).every(([key, field]) => Number(field.value) === preset[key]);
      button.setAttribute("aria-pressed", String(matches));
    }
    const units = {delay_ms: " ms", db: " dB", repeats: ""};
    for (const [key, field] of Object.entries(echoFields)) {
      const value = field.value + units[key];
      field.setAttribute("aria-valuetext", value);
      document.querySelector(`output[for="${field.id}"]`).textContent = value;
    }
    const tail = echoFields.delay_ms.value * echoFields.repeats.value / 1000;
    document.getElementById("echo-tail").textContent = `Adds ${tail} s at the end.`;
  }

  els.optEcho.addEventListener("change", updateEchoControls);
  for (const field of Object.values(echoFields)) field.addEventListener("input", updateEchoControls);
  for (const button of echoButtons) {
    button.addEventListener("click", () => setEchoPreset(button.dataset.echoPreset));
  }

  async function loadReviews(preferred = els.savedReview.value) {
    try {
      const {reviews} = await apiFetch("/api/reviews");
      els.savedReview.replaceChildren(...reviews.map(review => {
        const date = new Date(review.updated * 1000).toLocaleString();
        return new Option(`${review.filename} · ${review.lines} lines · ${date}`, review.id);
      }));
      if (reviews.some(review => review.id === preferred)) els.savedReview.value = preferred;
      document.getElementById("resume-row").classList.toggle("hidden", !reviews.length);
      updateControls();
    } catch (err) {
      showToast("Could not list saved reviews. " + err.message, "error");
    }
  }

  async function saveTakeChoice(id, line, take) {
    state.savingTake = true;
    updateControls();
    try {
      await apiFetch("/api/reviews/" + encodeURIComponent(id) + "/selection", {
        method: "PUT", keepalive: true, body: JSON.stringify({line, take}),
      });
    } finally {
      state.savingTake = false;
      updateControls();
    }
  }

  async function saveFlagDismissal(id, line, take, dismissed) {
    state.savingTake = true;
    updateControls();
    try {
      await apiFetch("/api/reviews/" + encodeURIComponent(id) + "/dismiss", {
        method: "PUT", keepalive: true, body: JSON.stringify({line, take, dismissed}),
      });
    } finally {
      state.savingTake = false;
      updateControls();
    }
  }

  els.resumeReview.addEventListener("click", async () => {
    state.openingReview = true;
    els.resumeReview.textContent = "Checking…";
    updateControls();
    try {
      const result = await apiFetch("/api/reviews/" + encodeURIComponent(els.savedReview.value));
      showOutput(result, true);
      document.getElementById("audio-review").scrollIntoView({block: "start"});
    } catch (err) {
      showToast(err.message, "error");
      loadReviews();
    } finally {
      state.openingReview = false;
      els.resumeReview.textContent = "Open review";
      updateControls();
    }
  });

  function showOutput(result, reopened = false) {
    state.rendered = result.review?.settings || {script: result.script, original_prompt: state.originalPrompt};
    speechReview.load(result);
    state.reviewFilename = result.filename;
    checkSessionChanges();
    state.lastOutputPath = result.output_mp3;
    els.audioPath.textContent = result.output_mp3;
    const available = Boolean(result.audio_url);
    rescripting.playback(available ? result.playback : null);
    for (const element of [els.audioPlayer, els.downloadMp3Link, els.openFolderBtn]) {
      element.classList.toggle("hidden", !available);
    }
    els.audioPlayer.pause();
    if (available) {
      els.audioFilename.textContent = `${result.filename} (${formatBytes(result.file_size_bytes)})`;
      els.audioPlayer.src = result.audio_url;
      els.downloadMp3Link.href = result.audio_url;
      els.downloadMp3Link.download = result.filename;
    } else {
      els.audioPlayer.removeAttribute("src");
      els.audioPlayer.load();
      els.audioFilename.textContent = "Mix missing · Export a revised copy to restore playback.";
    }
    els.audioResult.classList.remove("hidden");
    if (reopened) {
      showActivity("Review opened · " + result.filename, 1, "done");
    } else {
      if (result.review) loadReviews(result.review.id);
      suggestExportName();
      showActivity(`MP3 created: ${result.filename}`, 1, "done");
      showToast(`MP3 saved to ${result.output_mp3}`);
    }
  }

  editReview.addEventListener("click", () => {
    const saved = state.rendered;
    if (els.scriptInput.value !== saved.script) {
      applyScript(saved.script, saved.original_prompt, null, scriptSnapshot(), state.reviewFilename.replace(/\.mp3$/i, ""));
    }
    els.scriptInput.focus();
    els.scriptInput.scrollIntoView({block: "center"});
  });

  function showUpdatePanel(visible) {
    updatePanel.classList.toggle("hidden", !visible);
    els.renderBtn.classList.toggle("primary", !visible);
    document.getElementById("render-label").textContent = visible ? "Create MP3 with default takes" : "Create MP3";
  }

  function checkSessionChanges() {
    clearTimeout(changeTimer);
    changeRequest?.abort();
    readyUpdate = null;
    updateButton.disabled = true;
    const id = speechReview.id;
    const script = els.scriptInput.value;
    if (!id || !script.trim() || script.trim() === state.rendered.script.trim() || state.busy) {
      showUpdatePanel(false);
      return;
    }
    const body = JSON.stringify({script, auto_lint: els.renderAutoLint.checked});
    const url = "/api/reviews/" + encodeURIComponent(id);
    const counts = document.getElementById("change-counts");
    const summary = document.getElementById("change-summary");
    document.getElementById("update-source").textContent =
      `Save a new version of ${state.reviewFilename} with its saved voice, mix settings and export folder.`;
    showUpdatePanel(true);
    counts.replaceChildren();
    summary.textContent = "Comparing spoken lines…";
    summary.classList.remove("warn");
    const controller = new AbortController();
    changeRequest = controller;
    changeTimer = setTimeout(async () => {
      try {
        const changes = await apiFetch(url + "/changes", {method: "POST", body, signal: controller.signal});
        if (controller.signal.aborted) return;
        if (!changes.changed) return showUpdatePanel(false);
        for (const [key, symbol] of [["unchanged", "✓"], ["modified", "✎"], ["added", "+"], ["removed", "−"]]) {
          const item = document.createElement("span");
          const n = changes[key];
          item.textContent = `${symbol} ${n} ${n === 1 ? "line" : "lines"} ${key}` +
            (key === "unchanged" && n ? " · Keeping selected takes" : "");
          counts.append(item);
        }
        const n = changes.generate;
        summary.textContent = n ? `${n} ${n === 1 ? "line needs" : "lines need"} speech generation.` : "No new speech needed.";
        readyUpdate = {url: url + "/update", body};
        updateControls();
      } catch (err) {
        if (controller.signal.aborted) return;
        summary.classList.add("warn");
        summary.textContent = err.message;
      }
    }, 350);
  }

  els.renderAutoLint.addEventListener("change", checkSessionChanges);
  updateButton.addEventListener("click", () => {
    if (readyUpdate) renderScript(false, readyUpdate);
  });

  async function submitReview(id, edit) {
    const recording = edit.action === "retake";
    els.audioPlayer.pause();
    clearLog();
    setBusy(true);
    showActivity(recording ? "Preparing new takes…" : "Exporting a revised copy…", 0.02);
    try {
      const job = await apiFetch("/api/reviews/" + encodeURIComponent(id), {
        method: "POST", body: JSON.stringify(edit),
      });
      subscribeJob(job.job_id, {
        onDone(result) {
          if (recording) {
            speechReview.load(result);
            showActivity("New takes ready. Compare them and choose which to keep.", 1, "done");
          } else {
            showOutput(result);
            els.audioPlayer.scrollIntoView({block: "center"});
          }
        },
      });
    } catch (err) {
      setBusy(false);
      showActivity(err.message, 0, "error");
      showToast(err.message, "error");
    }
  }

  function mixSettings() {
    return {
      ...speechSettings(),
      voice: els.voice.value,
      auto_lint: els.renderAutoLint.checked,
      reverb: els.optReverb.checked,
      ...(els.optEcho.checked ? {
        echo: true,
        echo_delay_ms: Number(echoFields.delay_ms.value),
        echo_db: Number(echoFields.db.value),
        echo_repeats: Number(echoFields.repeats.value),
      } : {echo: false}),
      ...studioLayers.getSettings(),
      line_gap: Number(els.optLineGap.value || 0.6),
      para_gap: Number(els.optParaGap.value || 1.2),
    };
  }

  function selectedLines(editor) {
    // The end offset is exclusive. A drag to column one excludes the next line.
    const start = editor.selectionStart;
    const last = Math.max(start, editor.selectionEnd - 1);
    const lineAt = offset => editor.value.slice(0, offset).split("\n").length;
    return {first_line: lineAt(start), last_line: lineAt(last)};
  }

  function playPassage(result) {
    const range = result.first_line === result.last_line
      ? "Line " + result.first_line : `Lines ${result.first_line}–${result.last_line}`;
    document.getElementById("passage-label").textContent = range + " · Last preview";
    document.getElementById("passage-result").classList.remove("hidden");
    els.passagePlayer.src = result.audio_url;
    showActivity("Preview ready · " + range, 1, "done");
    els.passagePlayer.play().catch(err => {
      if (err.name !== "AbortError") showToast("Press play to hear the preview.");
    });
  }

  els.previewSelection.addEventListener("click", () => renderScript(true));
  els.renderBtn.addEventListener("click", () => renderScript(false));

  async function renderScript(preview, update = null) {
    const script = els.scriptInput.value;
    if (!script.trim()) {
      showToast("Script editor is empty. Generate or enter a script first.", "error");
      els.scriptInput.focus();
      return;
    }
    const options = preview ? selectedLines(els.scriptInput) : {
      ...outputSettings(),
      original_prompt: state.originalPrompt,
      review: qualityMode.value,
      export_flac: els.optFlac.checked,
    };
    clearLog();
    els.audioPlayer.pause();
    setBusy(true);
    showActivity(update ? "Updating session…" : preview ? "Preparing passage preview…" : "Preparing MP3 render…", 0.02, "running");

    try {
      const { job_id } = await apiFetch(update?.url || (preview ? "/api/preview" : "/api/render"), {
        method: "POST",
        body: update?.body || JSON.stringify({script, ...mixSettings(), ...options}),
      });

      subscribeJob(job_id, {
        onDone(result) {
          if (preview) return playPassage(result);
          if (update) state.originalPrompt = result.review.settings.original_prompt;
          if (result.script) {
            els.scriptInput.value = result.script;
            updateScriptStatsLocal();
          }
          if (result.lint && result.lint.applied) {
            showLintBanner(result.lint);
          }
          showOutput(result);
        },
      });
    } catch (err) {
      setBusy(false);
      showActivity(`Error: ${err.message}`, 0, "error");
      showToast(err.message, "error");
    }
  }

  els.passagePlayer.addEventListener("play", () => {
    els.audioPlayer.pause();
    stopSamplePlayback();
    studioLayers.stop();
  });
  els.audioPlayer.addEventListener("play", () => {
    els.passagePlayer.pause();
    stopSamplePlayback();
    studioLayers.stop();
  });

  els.openFolderBtn.addEventListener("click", async () => {
    if (!state.lastOutputPath) return;
    try {
      await apiFetch("/api/open-folder", {
        method: "POST",
        body: JSON.stringify({ path: state.lastOutputPath }),
      });
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  for (const button of document.querySelectorAll("[data-tag]")) {
    button.addEventListener("click", () => {
      const editor = els.scriptInput;
      const pos = editor.selectionStart;
      const prefix = pos && editor.value[pos - 1] !== "\n" ? "\n" : "";
      editor.setRangeText(prefix + button.dataset.tag + "\n", pos, pos, "end");
      editor.focus();
      updateScriptStatsLocal();
    });
  }
  els.undo.addEventListener("click", () => {
    els.scriptInput.value = state.previousScript.script;
    state.originalPrompt = state.previousScript.original;
    state.scriptStem = state.previousScript.stem;
    maybeAutoFillOutputFilename();
    els.scriptSelect.value = state.previousScript.filename;
    els.undo.classList.add("hidden");
    els.lintBanner.classList.add("hidden");
    updateScriptStatsLocal();
  });

  // --- Initial Boot ---
  const builder = createSessionBuilder({
    apiFetch, showToast, browseFolder,
    onSaveDefaultLayers: saveAudioLayerDefaults,
    onResetDefaultLayers: () => resetAudioLayerDefaults("builder"),
    editor() {
      return {
        script: els.scriptInput.value, ...mixSettings(), ...outputSettings(),
        kind: selectedParts().length === 1 ? selectedParts()[0] : "main",
      };
    },
    reviewId: () => speechReview.id,
    stopPlayback() {
      speechReview.stop();
      stopSamplePlayback();
      studioLayers.stop();
      els.passagePlayer.pause();
      els.audioPlayer.pause();
    },
    async run(path, data, stage, done) {
      clearLog();
      setBusy(true);
      showActivity(stage, 0.02);
      try {
        const job = await apiFetch("/api/builder/" + path, {method: "POST", body: JSON.stringify(data)});
        subscribeJob(job.job_id, {
          onDone(result) {
            showActivity(result.section ? "Section saved" : result.filename || "Transitions ready", 1, "done");
            done(result);
          },
        });
      } catch (err) {
        setBusy(false);
        showActivity(err.message, 0, "error");
        showToast(err.message, "error");
      }
    },
  });
  const retryStartup = document.getElementById("retry-startup");
  async function init() {
    retryStartup.disabled = true;
    try {
      if (!await refreshStatus(true)) return;
      preferences.load();
      loadReviews();
      await loadSystemPrompt(state.selectedStyle, els.sysPromptVariant.value);
      updateScriptStatsLocal();
    } finally {
      retryStartup.disabled = false;
    }
  }

  retryStartup.addEventListener("click", init);
  init();
})();
