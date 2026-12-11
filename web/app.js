(() => {
  const STYLE_STORAGE_KEY = "hypno_studio_session_style";

  const state = {
    styles: [],
    selectedStyle: "classic",
    voices: [],
    selectedVoice: "serena",
    defaultVoice: "serena",
    playingVoiceId: null,
    loadingSampleVoiceId: null,
    savingDefaultVoiceId: null,
    sampleObjectUrls: {},
    sampleRequestSeq: 0,
    systemPromptLoaded: "",
    systemPromptStyle: "classic",
    systemPromptVariant: "full",
    systemPromptDrafts: {},
    savedPrompts: [],
    loadedPromptFilename: null,
    loadedPromptSnapshot: null,
    lastAutoFilledOutputStem: null,
    deleteConfirmArmed: false,
    deleteConfirmTimer: null,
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
    savedPromptSelect: document.getElementById("saved-prompt-select"),
    deletePromptBtn: document.getElementById("delete-prompt-btn"),
    promptNameInput: document.getElementById("prompt-name-input"),
    savePromptBtn: document.getElementById("save-prompt-btn"),
    saveNextPromptBtn: document.getElementById("save-next-prompt-btn"),
    briefSelect: document.getElementById("brief-select"),
    promptMode: document.getElementById("prompt-mode"),
    promptInput: document.getElementById("prompt-input"),
    genAutoLint: document.getElementById("gen-auto-lint"),
    genNoIntroOutro: document.getElementById("gen-no-intro-outro"),
    maxTokens: document.getElementById("max-tokens"),
    generateBtn: document.getElementById("generate-btn"),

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

    voiceGrid: document.getElementById("voice-grid"),
    outputDir: document.getElementById("output-dir"),
    browseFolderBtn: document.getElementById("browse-folder-btn"),
    outputFilename: document.getElementById("output-filename"),
    renderAutoLint: document.getElementById("render-auto-lint"),
    optReverb: document.getElementById("opt-reverb"),
    optFlac: document.getElementById("opt-flac"),
    optBed: document.getElementById("opt-bed"),
    bedControls: document.getElementById("bed-controls"),
    beatHzWrap: document.getElementById("beat-hz-wrap"),
    optBeat: document.getElementById("opt-beat"),
    optBedDb: document.getElementById("opt-bed-db"),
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

  let toastTimer = null;
  function showToast(msg, kind = "ok") {
    els.toast.textContent = msg;
    els.toast.className = `toast ${kind}`;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => els.toast.classList.add("hidden"), 4000);
  }

  async function apiFetch(url, options = {}) {
    const resp = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.detail || `Request failed (${resp.status})`);
    }
    return data;
  }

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
    const text = els.scriptInput.value || "";
    let lines = 0;
    let words = 0;
    let pauses = 0;
    const tagRe = /^\[(style:|pause\s|speed\s|voice\s)/i;
    const pauseRe = /^\[\s*pause\s+(\d+(?:\.\d+)?)\s*\]$/i;
    for (const raw of text.split(/\r?\n/)) {
      const ln = raw.trim();
      if (!ln || ln.startsWith("#")) continue;
      const pm = ln.match(pauseRe);
      if (pm) {
        pauses += Math.min(10, Math.max(0.5, parseFloat(pm[1])));
        continue;
      }
      if (tagRe.test(ln)) continue;
      lines += 1;
      words += ln.split(/\s+/).filter(Boolean).length;
    }
    const est = words * 0.55 + pauses + Math.max(0, lines - 1) * 0.6;
    els.scriptStats.textContent = `${lines} spoken line${lines === 1 ? "" : "s"} · ${words} words · ${formatDuration(est)}`;
  }

  function updateVramAndLlm(vram, llmRunning) {
    if (vram) {
      const usedGb = (vram.used_mib / 1024).toFixed(1);
      const totalGb = (vram.total_mib / 1024).toFixed(1);
      els.vramPill.textContent = `VRAM: ${usedGb} / ${totalGb} GB`;
      els.vramPill.className = "pill";
    } else {
      els.vramPill.textContent = "VRAM: n/a";
      els.vramPill.className = "pill";
    }

    if (llmRunning) {
      els.llmPill.textContent = "LLM: Loaded";
      els.llmPill.className = "pill pill-ok";
    } else {
      els.llmPill.textContent = "LLM: Idle";
      els.llmPill.className = "pill";
    }
    els.stopLlmBtn.disabled = !llmRunning || state.busy;
  }

  function setBusy(isBusy) {
    state.busy = isBusy;
    els.generateBtn.disabled = isBusy;
    els.renderBtn.disabled = isBusy;
    els.lintBtn.disabled = isBusy;
    els.stopLlmBtn.disabled = isBusy || !els.llmPill.classList.contains("pill-ok");
    els.cancelJobBtn.classList.toggle("hidden", !isBusy);
    els.activitySpinner.classList.toggle("hidden", !isBusy);
  }

  function showActivity(stage, progress = null, mode = "running") {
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

  function stopSamplePlayback(rerender = true) {
    state.sampleRequestSeq += 1;
    sampleAudio.pause();
    sampleAudio.currentTime = 0;
    const changed = state.playingVoiceId !== null || state.loadingSampleVoiceId !== null;
    state.playingVoiceId = null;
    state.loadingSampleVoiceId = null;
    if (rerender && changed) {
      renderVoiceCards();
    }
  }

  sampleAudio.addEventListener("ended", () => {
    state.playingVoiceId = null;
    renderVoiceCards();
  });

  sampleAudio.addEventListener("error", () => {
    if (state.playingVoiceId !== null) {
      state.playingVoiceId = null;
      renderVoiceCards();
      showToast("Failed to play voice sample.", "error");
    }
  });

  async function toggleVoiceSample(voice) {
    if (state.playingVoiceId === voice.id || state.loadingSampleVoiceId === voice.id) {
      stopSamplePlayback(true);
      return;
    }

    // Stop any existing sample or main audio playback before starting the new sample
    sampleAudio.pause();
    sampleAudio.currentTime = 0;
    if (!els.audioPlayer.paused) {
      els.audioPlayer.pause();
    }

    const reqId = ++state.sampleRequestSeq;
    state.playingVoiceId = null;

    try {
      let objectUrl = state.sampleObjectUrls[voice.id];
      if (!objectUrl) {
        state.loadingSampleVoiceId = voice.id;
        renderVoiceCards();
        const sampleUrl = voice.sample_url || `/api/voices/${encodeURIComponent(voice.id)}/sample`;
        const resp = await fetch(sampleUrl);
        if (!resp.ok) {
          const data = await resp.json().catch(() => ({}));
          throw new Error(data.detail || `Sample request failed (${resp.status})`);
        }
        const blob = await resp.blob();
        objectUrl = URL.createObjectURL(blob);
        state.sampleObjectUrls[voice.id] = objectUrl;
        voice.sample_ready = true;
      }

      if (reqId !== state.sampleRequestSeq) {
        return;
      }

      state.loadingSampleVoiceId = null;
      state.playingVoiceId = voice.id;
      sampleAudio.src = objectUrl;
      sampleAudio.currentTime = 0;
      renderVoiceCards();
      await sampleAudio.play();
    } catch (err) {
      if (reqId !== state.sampleRequestSeq) {
        return;
      }
      state.loadingSampleVoiceId = null;
      state.playingVoiceId = null;
      renderVoiceCards();
      showToast(`Voice sample failed: ${err.message}`, "error");
    }
  }

  async function setDefaultVoice(voice) {
    if (voice.id === state.defaultVoice) {
      if (state.selectedVoice !== voice.id) {
        state.selectedVoice = voice.id;
        renderVoiceCards();
      }
      return;
    }

    state.savingDefaultVoiceId = voice.id;
    renderVoiceCards();
    try {
      const res = await apiFetch("/api/voices/default", {
        method: "PUT",
        body: JSON.stringify({ voice: voice.id }),
      });
      state.defaultVoice = res.default_voice || voice.id;
      state.selectedVoice = state.defaultVoice;
      if (Array.isArray(res.female_voices)) {
        state.voices = res.female_voices;
      }
      showToast(`${voice.name} set as default voice.`);
    } catch (err) {
      showToast(`Could not set default voice: ${err.message}`, "error");
    } finally {
      state.savingDefaultVoiceId = null;
      renderVoiceCards();
    }
  }

  function renderVoiceCards(voices = state.voices) {
    state.voices = voices;
    els.voiceGrid.innerHTML = "";
    voices.forEach((v) => {
      const isSelected = v.id === state.selectedVoice;
      const isDefault = v.id === state.defaultVoice;
      const isPlaying = v.id === state.playingVoiceId;
      const isLoadingSample = v.id === state.loadingSampleVoiceId;
      const isSavingDefault = v.id === state.savingDefaultVoiceId;

      const card = document.createElement("div");
      card.className = `voice-card${isSelected ? " selected" : ""}`;
      card.setAttribute("role", "radio");
      card.setAttribute("tabindex", "0");
      card.setAttribute("aria-checked", isSelected ? "true" : "false");
      card.setAttribute("aria-label", `${v.name} — ${v.description}`);
      card.dataset.voiceId = v.id;

      const sampleLabel = isLoadingSample
        ? (v.sample_ready ? "Loading…" : "Generating…")
        : (isPlaying ? "Stop" : "Sample");
      const sampleIcon = isLoadingSample
        ? '<span class="spinner-xs" aria-hidden="true"></span>'
        : (isPlaying ? ICONS.stop : ICONS.play);
      const sampleBtnClass = `voice-action-btn voice-sample-btn${isPlaying ? " playing" : ""}${isLoadingSample ? " loading" : ""}`;

      const defaultLabel = isSavingDefault
        ? "Saving…"
        : (isDefault ? "Default" : "Set default");
      const defaultIcon = isDefault ? ICONS.starFilled : ICONS.starOutline;
      const defaultBtnClass = `voice-action-btn voice-default-btn${isDefault ? " is-default" : ""}`;

      card.innerHTML = `
        <div class="voice-card-body">
          <div class="voice-card-name">
            <span>${escapeHtml(v.name)}</span>
            <span class="voice-check" aria-hidden="true">${isSelected ? "●" : ""}</span>
          </div>
          <div class="voice-card-desc">${escapeHtml(v.description)}</div>
        </div>
        <div class="voice-card-actions">
          <button
            type="button"
            class="${sampleBtnClass}"
            data-action="sample"
            aria-label="${isPlaying ? `Stop ${escapeHtml(v.name)} sample` : `Play ${escapeHtml(v.name)} voice sample`}"
            title="${isPlaying ? "Stop voice sample" : `Listen to a sample of ${escapeHtml(v.name)}`}"
          >
            ${sampleIcon}
            <span>${sampleLabel}</span>
          </button>
          <button
            type="button"
            class="${defaultBtnClass}"
            data-action="default"
            aria-pressed="${isDefault ? "true" : "false"}"
            ${isSavingDefault ? "disabled" : ""}
            title="${isDefault ? `${escapeHtml(v.name)} is the default voice` : `Mark ${escapeHtml(v.name)} as the default voice`}"
          >
            ${defaultIcon}
            <span>${defaultLabel}</span>
          </button>
        </div>
      `;

      const selectThisVoice = () => {
        if (state.selectedVoice !== v.id) {
          state.selectedVoice = v.id;
          renderVoiceCards();
        }
      };

      card.addEventListener("click", selectThisVoice);
      card.addEventListener("keydown", (e) => {
        if (e.target === card && (e.key === "Enter" || e.key === " ")) {
          e.preventDefault();
          selectThisVoice();
        }
      });

      const sampleBtn = card.querySelector('[data-action="sample"]');
      sampleBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        toggleVoiceSample(v);
      });

      const defaultBtn = card.querySelector('[data-action="default"]');
      defaultBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        setDefaultVoice(v);
      });

      els.voiceGrid.appendChild(card);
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

  function resetDeletePromptConfirm() {
    state.deleteConfirmArmed = false;
    if (state.deleteConfirmTimer) {
      clearTimeout(state.deleteConfirmTimer);
      state.deleteConfirmTimer = null;
    }
    els.deletePromptBtn.textContent = "Delete";
    els.deletePromptBtn.classList.remove("btn-danger");
    els.deletePromptBtn.classList.add("btn-ghost");
  }

  function updateDeletePromptBtnState() {
    const hasSelected = Boolean(els.savedPromptSelect.value);
    els.deletePromptBtn.disabled = !hasSelected;
    if (!hasSelected) {
      resetDeletePromptConfirm();
    }
  }

  function populateSavedPrompts(prompts = state.savedPrompts) {
    state.savedPrompts = Array.isArray(prompts) ? prompts : [];
    const targetVal = state.loadedPromptFilename || els.savedPromptSelect.value;
    const count = state.savedPrompts.length;
    const placeholder = count > 0 ? `Saved prompts (${count})…` : "Saved prompts…";
    els.savedPromptSelect.innerHTML = `<option value="">${escapeHtml(placeholder)}</option>`;
    state.savedPrompts.forEach((item) => {
      const opt = document.createElement("option");
      opt.value = item.filename;
      const styleMap = { classic: "Classic", mantra: "Mantra", identity: "Identity" };
      const styleTag = styleMap[item.style] || "Classic";
      const chainTag = item.no_intro_outro ? " · Chain" : "";
      opt.textContent = `${item.name} · ${styleTag}${chainTag}`;
      els.savedPromptSelect.appendChild(opt);
    });
    if (targetVal && state.savedPrompts.some((i) => i.filename === targetVal)) {
      els.savedPromptSelect.value = targetVal;
      state.loadedPromptFilename = targetVal;
    } else if (state.loadedPromptFilename && !state.savedPrompts.some((i) => i.filename === state.loadedPromptFilename)) {
      state.loadedPromptFilename = null;
      state.loadedPromptSnapshot = null;
    }
    updateDeletePromptBtnState();
    updatePromptDirty();
  }

  function maxTokensToLength(maxTokens) {
    if (maxTokens <= 2048) return "short";
    if (maxTokens <= 3840) return "standard";
    return "long";
  }

  function getCurrentPromptState() {
    const maxTokens = parseInt(els.maxTokens.value, 10) || 3072;
    return {
      prompt: (els.promptInput.value || "").replace(/\r\n/g, "\n").trimEnd(),
      style: state.selectedStyle,
      mode: els.promptMode.value,
      max_tokens: maxTokens,
      length: maxTokensToLength(maxTokens),
      no_intro_outro: Boolean(els.genNoIntroOutro && els.genNoIntroOutro.checked),
    };
  }

  function updatePromptDirty() {
    const snap = state.loadedPromptSnapshot;
    if (!snap) {
      els.promptDirty.classList.add("hidden");
      return;
    }
    const cur = getCurrentPromptState();
    const dirty =
      cur.prompt !== snap.prompt ||
      cur.style !== snap.style ||
      cur.mode !== snap.mode ||
      cur.max_tokens !== snap.max_tokens ||
      cur.no_intro_outro !== Boolean(snap.no_intro_outro);
    els.promptDirty.classList.toggle("hidden", !dirty);
  }

  function maybeAutoFillOutputFilename(stem) {
    if (!stem) return;
    const current = els.outputFilename.value.trim();
    if (!current || current === "session" || current === state.lastAutoFilledOutputStem) {
      els.outputFilename.value = stem;
      state.lastAutoFilledOutputStem = stem;
    }
  }

  function suggestNextPromptName(rawName) {
    const existing = new Set();
    state.savedPrompts.forEach((p) => {
      if (p.name) existing.add(p.name.trim().toLowerCase());
      if (p.stem) existing.add(p.stem.trim().toLowerCase());
    });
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

  async function selectSessionStyle(styleId) {
    if (!styleId || state.selectedStyle === styleId) return;
    stashCurrentSysPromptDraft();
    state.selectedStyle = styleId;
    try {
      window.localStorage.setItem(STYLE_STORAGE_KEY, styleId);
    } catch (_) {
      // Ignore storage restrictions
    }
    renderStyleCards();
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
    els.sysPromptStyleBadge.textContent = label;
    if (meta && meta.placeholder) {
      els.promptInput.placeholder = meta.placeholder;
    }
  }

  function renderStyleCards(styles = state.styles) {
    state.styles = styles;
    els.styleGrid.innerHTML = "";
    styles.forEach((s) => {
      const isSelected = s.id === state.selectedStyle;
      const card = document.createElement("div");
      card.className = `style-card${isSelected ? " selected" : ""}`;
      card.setAttribute("role", "radio");
      card.setAttribute("tabindex", "0");
      card.setAttribute("aria-checked", isSelected ? "true" : "false");
      card.setAttribute("aria-label", `${s.name} — ${s.subtitle}`);
      card.title = s.description || s.subtitle;
      card.dataset.styleId = s.id;

      card.innerHTML = `
        <div class="style-card-name">
          <span>${escapeHtml(s.name)}</span>
          <span class="style-check" aria-hidden="true">${isSelected ? "●" : ""}</span>
        </div>
        <div class="style-card-desc">${escapeHtml(s.subtitle)}</div>
      `;

      const selectThisStyle = async () => {
        await selectSessionStyle(s.id);
      };

      card.addEventListener("click", selectThisStyle);
      card.addEventListener("keydown", (e) => {
        if (e.target === card && (e.key === "Enter" || e.key === " ")) {
          e.preventDefault();
          selectThisStyle();
        }
      });

      els.styleGrid.appendChild(card);
    });
  }

  function updateSysPromptDirty() {
    const dirty = els.sysPromptInput.value !== state.systemPromptLoaded;
    els.sysPromptDirty.classList.toggle("hidden", !dirty);
  }

  async function loadSystemPrompt(style, variant, { forceReload = false } = {}) {
    const url = `/api/system-prompt?style=${encodeURIComponent(style)}&variant=${encodeURIComponent(variant)}`;
    const data = await apiFetch(url);
    state.systemPromptStyle = data.style || style;
    state.systemPromptVariant = data.variant || variant;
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
      updateVramAndLlm(status.vram, status.llm_running);
      populateSavedPrompts(status.saved_prompts || []);
      populateSelect(els.briefSelect, status.briefs || [], "Load brief…");
      populateSelect(els.scriptSelect, status.scripts || [], "Load script…");
      if (status.default_voice) {
        state.defaultVoice = status.default_voice;
      }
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
      }
      if (initDefaults) {
        if (!els.outputDir.value.trim()) {
          els.outputDir.value = status.default_output_dir || "";
        }
        state.selectedVoice = state.defaultVoice;
        renderVoiceCards(status.female_voices || []);
      } else if (Array.isArray(status.female_voices) && status.female_voices.length) {
        renderVoiceCards(status.female_voices);
      }
    } catch (err) {
      showToast(`Status check failed: ${err.message}`, "error");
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
      await apiFetch(`/api/jobs/${encodeURIComponent(state.activeJobId)}/cancel`, { method: "POST" });
      showActivity("Cancelling…", null, "running");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  els.stopLlmBtn.addEventListener("click", async () => {
    try {
      els.stopLlmBtn.disabled = true;
      const res = await apiFetch("/api/llm/stop", { method: "POST" });
      updateVramAndLlm(res.vram, res.llm_running);
      showToast("Stopped llama-server and freed VRAM.");
    } catch (err) {
      showToast(err.message, "error");
      refreshStatus(false);
    }
  });

  async function saveCurrentPrompt({ asNext = false } = {}) {
    const prompt = els.promptInput.value;
    if (!prompt.trim()) {
      showToast("Enter a prompt before saving.", "error");
      els.promptInput.focus();
      return;
    }
    let name = els.promptNameInput.value.trim();
    if (asNext) {
      name = suggestNextPromptName(name);
      els.promptNameInput.value = name;
    } else if (!name) {
      showToast("Enter a prompt name first.", "error");
      els.promptNameInput.focus();
      return;
    }

    try {
      const maxTokens = parseInt(els.maxTokens.value, 10) || 3072;
      const length = maxTokensToLength(maxTokens);
      const noIntroOutro = Boolean(els.genNoIntroOutro && els.genNoIntroOutro.checked);
      const res = await apiFetch("/api/prompts/save", {
        method: "POST",
        body: JSON.stringify({
          name,
          prompt,
          style: state.selectedStyle,
          mode: els.promptMode.value,
          max_tokens: maxTokens,
          length,
          no_intro_outro: noIntroOutro,
        }),
      });
      state.loadedPromptFilename = res.filename;
      state.loadedPromptSnapshot = {
        prompt: prompt.replace(/\r\n/g, "\n").trimEnd(),
        style: res.style || state.selectedStyle,
        mode: res.mode || els.promptMode.value,
        max_tokens: res.max_tokens || maxTokens,
        no_intro_outro: Boolean(res.no_intro_outro),
      };
      els.promptNameInput.value = res.name || name;
      populateSavedPrompts(res.prompts || []);
      els.savedPromptSelect.value = res.filename;
      updateDeletePromptBtnState();
      updatePromptDirty();
      maybeAutoFillOutputFilename(res.stem);
      showToast(asNext ? `Saved next step "${res.name}" locally.` : `Saved prompt "${res.name}" locally.`);
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  els.savedPromptSelect.addEventListener("change", async () => {
    resetDeletePromptConfirm();
    const filename = els.savedPromptSelect.value;
    updateDeletePromptBtnState();
    if (!filename) {
      state.loadedPromptFilename = null;
      state.loadedPromptSnapshot = null;
      updatePromptDirty();
      return;
    }
    try {
      const data = await apiFetch(`/api/prompts/${encodeURIComponent(filename)}`);
      els.promptInput.value = data.prompt || "";
      els.promptNameInput.value = data.name || data.stem || "";
      if (data.mode && [...els.promptMode.options].some((o) => o.value === data.mode)) {
        els.promptMode.value = data.mode;
      }
      if (data.max_tokens && [...els.maxTokens.options].some((o) => o.value === String(data.max_tokens))) {
        els.maxTokens.value = String(data.max_tokens);
      } else if (data.length) {
        const lengthMap = { short: "1536", standard: "3072", long: "5120" };
        if (lengthMap[data.length]) els.maxTokens.value = lengthMap[data.length];
      }
      if (els.genNoIntroOutro) {
        els.genNoIntroOutro.checked = Boolean(data.no_intro_outro);
      }
      if (data.style && state.styles.some((s) => s.id === data.style)) {
        await selectSessionStyle(data.style);
      }
      state.loadedPromptFilename = data.filename;
      state.loadedPromptSnapshot = {
        prompt: (data.prompt || "").replace(/\r\n/g, "\n").trimEnd(),
        style: data.style || state.selectedStyle,
        mode: els.promptMode.value,
        max_tokens: parseInt(els.maxTokens.value, 10) || 3072,
        no_intro_outro: Boolean(data.no_intro_outro),
      };
      maybeAutoFillOutputFilename(data.stem);
      updatePromptDirty();
      showToast(`Loaded prompt "${data.name || data.stem}".`);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  els.savePromptBtn.addEventListener("click", () => saveCurrentPrompt({ asNext: false }));
  els.saveNextPromptBtn.addEventListener("click", () => saveCurrentPrompt({ asNext: true }));

  els.promptNameInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      saveCurrentPrompt({ asNext: false });
    }
  });

  els.deletePromptBtn.addEventListener("click", async () => {
    const filename = els.savedPromptSelect.value;
    if (!filename) return;
    if (!state.deleteConfirmArmed) {
      state.deleteConfirmArmed = true;
      els.deletePromptBtn.textContent = "Confirm?";
      els.deletePromptBtn.classList.remove("btn-ghost");
      els.deletePromptBtn.classList.add("btn-danger");
      state.deleteConfirmTimer = setTimeout(() => resetDeletePromptConfirm(), 4000);
      return;
    }

    const currentMeta = state.savedPrompts.find((p) => p.filename === filename);
    resetDeletePromptConfirm();
    try {
      const res = await apiFetch(`/api/prompts/${encodeURIComponent(filename)}`, { method: "DELETE" });
      state.loadedPromptFilename = null;
      state.loadedPromptSnapshot = null;
      els.savedPromptSelect.value = "";
      populateSavedPrompts(res.prompts || []);
      showToast(`Deleted saved prompt "${currentMeta ? currentMeta.name : filename}".`);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  els.promptInput.addEventListener("input", updatePromptDirty);
  els.promptMode.addEventListener("change", updatePromptDirty);
  els.maxTokens.addEventListener("change", updatePromptDirty);
  if (els.genNoIntroOutro) {
    els.genNoIntroOutro.addEventListener("change", updatePromptDirty);
  }

  els.briefSelect.addEventListener("change", async () => {
    const filename = els.briefSelect.value;
    if (!filename) return;
    try {
      const data = await apiFetch(`/api/briefs/${encodeURIComponent(filename)}`);
      els.promptInput.value = data.content;
      if (!els.promptNameInput.value.trim()) {
        els.promptNameInput.value = data.stem;
      }
      state.loadedPromptFilename = null;
      state.loadedPromptSnapshot = null;
      els.savedPromptSelect.value = "";
      updateDeletePromptBtnState();
      updatePromptDirty();
      maybeAutoFillOutputFilename(data.stem);
      showToast(`Loaded brief ${data.filename}`);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  els.scriptSelect.addEventListener("change", async () => {
    const filename = els.scriptSelect.value;
    if (!filename) return;
    try {
      const data = await apiFetch(`/api/scripts/${encodeURIComponent(filename)}`);
      els.scriptInput.value = data.content;
      els.outputFilename.value = data.stem;
      els.lintBanner.classList.add("hidden");
      updateScriptStatsLocal();
      showToast(`Loaded script ${data.filename}`);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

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
      delete state.systemPromptDrafts[promptKey(state.selectedStyle, els.sysPromptVariant.value)];
      updateSysPromptDirty();
      const meta = getStyleMeta(res.style || state.selectedStyle);
      const styleLabel = meta ? meta.name : (res.style || state.selectedStyle);
      showToast(`Saved ${styleLabel} (${res.variant}) system prompt to disk.`);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  els.scriptInput.addEventListener("input", updateScriptStatsLocal);

  els.lintBtn.addEventListener("click", async () => {
    const script = els.scriptInput.value;
    if (!script.trim()) {
      showToast("Script editor is empty.", "error");
      return;
    }
    try {
      const res = await apiFetch("/api/lint", {
        method: "POST",
        body: JSON.stringify({ script }),
      });
      els.scriptInput.value = res.fixed_script;
      updateScriptStatsLocal();
      showLintBanner(res);
      showToast(res.changed ? `Applied ${res.fixes.length} lint auto-fix(es).` : "Script lint checked.");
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
    const baseName = els.outputFilename.value.trim().replace(/\.mp3$/i, "") || "session";
    try {
      const res = await apiFetch("/api/scripts/save", {
        method: "POST",
        body: JSON.stringify({ filename: baseName, script }),
      });
      populateSelect(els.scriptSelect, res.scripts || [], "Load script…");
      els.scriptSelect.value = res.filename;
      showToast(`Saved script to scripts/${res.filename}`);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  els.generateBtn.addEventListener("click", async () => {
    const prompt = els.promptInput.value.trim();
    const systemPrompt = els.sysPromptInput.value.trim();
    if (!prompt) {
      showToast("Please enter a prompt first.", "error");
      els.promptInput.focus();
      return;
    }
    if (!systemPrompt) {
      showToast("System prompt cannot be empty.", "error");
      els.sysPromptInput.focus();
      return;
    }

    clearLog();
    els.lintBanner.classList.add("hidden");
    els.scriptInput.value = "";
    updateScriptStatsLocal();
    setBusy(true);
    showActivity("Starting script generation…", null, "running");

    try {
      const maxTokens = parseInt(els.maxTokens.value, 10) || 3072;
      const { job_id } = await apiFetch("/api/generate", {
        method: "POST",
        body: JSON.stringify({
          prompt,
          system_prompt: systemPrompt,
          style: state.selectedStyle,
          mode: els.promptMode.value,
          max_tokens: maxTokens,
          length: maxTokensToLength(maxTokens),
          no_intro_outro: Boolean(els.genNoIntroOutro && els.genNoIntroOutro.checked),
          auto_lint: els.genAutoLint.checked,
        }),
      });

      subscribeJob(job_id, {
        onToken(piece) {
          els.scriptInput.value += piece;
          els.scriptInput.scrollTop = els.scriptInput.scrollHeight;
          updateScriptStatsLocal();
        },
        onResetStream() {
          els.scriptInput.value = "";
          updateScriptStatsLocal();
        },
        onReplaceStream(text) {
          els.scriptInput.value = text;
          els.scriptInput.scrollTop = els.scriptInput.scrollHeight;
          updateScriptStatsLocal();
        },
        onDone(result) {
          els.scriptInput.value = result.script || "";
          updateScriptStatsLocal();
          if (result.lint && result.lint.applied) {
            showLintBanner(result.lint);
          }
          showActivity("Script ready — review or edit below, then click Create MP3.", 1, "done");
          showToast(`Script generated (${result.mode_used} mode).`);
        },
      });
    } catch (err) {
      setBusy(false);
      showActivity(`Error: ${err.message}`, 0, "error");
      showToast(err.message, "error");
    }
  });

  els.browseFolderBtn.addEventListener("click", async () => {
    try {
      els.browseFolderBtn.disabled = true;
      const res = await apiFetch("/api/pick-folder", {
        method: "POST",
        body: JSON.stringify({ initial_dir: els.outputDir.value.trim() || null }),
      });
      if (!res.cancelled && res.path) {
        els.outputDir.value = res.path;
      }
    } catch (err) {
      showToast(`Folder picker error: ${err.message}`, "error");
    } finally {
      els.browseFolderBtn.disabled = false;
    }
  });

  els.optBed.addEventListener("change", () => {
    const val = els.optBed.value;
    els.bedControls.classList.toggle("hidden", val === "none");
    els.beatHzWrap.classList.toggle("hidden", val !== "binaural");
  });

  els.renderBtn.addEventListener("click", async () => {
    const script = els.scriptInput.value.trim();
    if (!script) {
      showToast("Script editor is empty. Generate or enter a script first.", "error");
      els.scriptInput.focus();
      return;
    }
    const filename = els.outputFilename.value.trim() || "session";
    const outputDir = els.outputDir.value.trim();

    clearLog();
    setBusy(true);
    showActivity("Preparing MP3 render…", 0.02, "running");

    try {
      const { job_id } = await apiFetch("/api/render", {
        method: "POST",
        body: JSON.stringify({
          script,
          output_dir: outputDir,
          filename,
          voice: state.selectedVoice,
          auto_lint: els.renderAutoLint.checked,
          reverb: els.optReverb.checked,
          bed: els.optBed.value,
          beat_hz: parseFloat(els.optBeat.value) || 6.0,
          bed_db: parseFloat(els.optBedDb.value) || -24.0,
          line_gap: parseFloat(els.optLineGap.value) || 0.6,
          para_gap: parseFloat(els.optParaGap.value) || 1.2,
          export_flac: els.optFlac.checked,
        }),
      });

      subscribeJob(job_id, {
        onDone(result) {
          if (result.script) {
            els.scriptInput.value = result.script;
            updateScriptStatsLocal();
          }
          if (result.lint && result.lint.applied) {
            showLintBanner(result.lint);
          }
          state.lastOutputPath = result.output_mp3;
          els.audioFilename.textContent = `${result.filename} (${formatBytes(result.file_size_bytes)})`;
          els.audioPath.textContent = result.output_mp3;
          const cacheBusted = `${result.audio_url}?t=${Date.now()}`;
          els.audioPlayer.src = cacheBusted;
          els.downloadMp3Link.href = result.audio_url;
          els.downloadMp3Link.download = result.filename;
          els.audioResult.classList.remove("hidden");
          showActivity(`MP3 created: ${result.filename}`, 1, "done");
          showToast(`MP3 saved to ${result.output_mp3}`);
        },
      });
    } catch (err) {
      setBusy(false);
      showActivity(`Error: ${err.message}`, 0, "error");
      showToast(err.message, "error");
    }
  });

  els.audioPlayer.addEventListener("play", () => {
    stopSamplePlayback(true);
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

  // --- Initial Boot ---
  async function init() {
    await refreshStatus(true);
    await loadSystemPrompt(state.selectedStyle, els.sysPromptVariant.value);
    updateScriptStatsLocal();
  }

  init();
})();
