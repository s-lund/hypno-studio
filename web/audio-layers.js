// Pure helpers and shared controller for Pink noise, Binaural Beats, and Pulse layers.
const DEFAULT_BINAURAL_PRESETS = {
  delta: { beat_hz: 2, carrier_hz: 140, db: -24 },
  theta: { beat_hz: 6, carrier_hz: 180, db: -24 },
  alpha: { beat_hz: 10, carrier_hz: 200, db: -24 },
  beta: { beat_hz: 16, carrier_hz: 240, db: -26 },
};

const DEFAULT_PULSE_PRESETS = {
  slow: { rate_hz: 1, carrier_hz: 90, depth: 1, shape: "thump", db: -22 },
  delta: { rate_hz: 2, carrier_hz: 120, depth: 0.9, shape: "soft", db: -24 },
  theta: { rate_hz: 6, carrier_hz: 160, depth: 1, shape: "isochronic", db: -24 },
  alpha: { rate_hz: 10, carrier_hz: 200, depth: 0.9, shape: "isochronic", db: -24 },
};

const PULSE_SHAPE_HINTS = {
  soft: "Smooth breathing wave. Works on speakers or headphones.",
  isochronic: "Distinct rhythmic pulses. Works on speakers or headphones.",
  thump: "Warm percussive pulse, ideal for slow 1–2 Hz rhythms. Works on speakers or headphones.",
};

function formatCompactNumber(value, maxDecimals = 2) {
  const num = Number(value);
  if (!Number.isFinite(num)) return "0";
  return Number(num.toFixed(maxDecimals)).toString();
}

function brainwaveBand(hz) {
  const f = Number(hz);
  if (!Number.isFinite(f)) return "";
  if (f < 4) return "Delta";
  if (f < 8) return "Theta";
  if (f < 14) return "Alpha";
  if (f <= 30) return "Beta";
  return "Gamma";
}

function formatFrequencyLabel(hz, { showBpm = false } = {}) {
  const f = Number(hz);
  const parts = [`${formatCompactNumber(f, 1)} Hz`];
  if (showBpm && f <= 3) {
    parts.push(`${Math.round(f * 60)} BPM`);
  }
  const band = brainwaveBand(f);
  if (band) parts.push(band);
  return parts.join(" · ");
}

function binauralChannelSummary(beatHz, carrierHz) {
  const beat = Number(beatHz);
  const carrier = Number(carrierHz);
  const left = formatCompactNumber(carrier - beat / 2, 2);
  const right = formatCompactNumber(carrier + beat / 2, 2);
  return `Left ${left} Hz · Right ${right} Hz · Use stereo headphones.`;
}

function matchesPreset(values, preset) {
  if (!values || !preset) return false;
  return Object.entries(preset).every(([key, target]) => {
    const actual = values[key];
    if (typeof target === "number") {
      return Math.abs(Number(actual) - target) < 1e-6;
    }
    return actual === target;
  });
}

function describeActiveLayers(settings) {
  const names = [];
  if (settings.bed === "pink") names.push("Pink noise");
  if (settings.binaural) names.push(`Binaural (${formatCompactNumber(settings.binaural_beat_hz, 1)} Hz)`);
  if (settings.pulse) names.push(`Pulse (${formatCompactNumber(settings.pulse_rate_hz, 1)} Hz)`);
  return names;
}

function buildAudioPreviewPayload(mode, settings) {
  const bed = settings.bed === "pink" ? "pink" : "none";
  if (mode === "pink") {
    if (bed !== "pink") return null;
    return {
      bed: "pink",
      bed_db: Number(settings.bed_db),
      binaural: false,
      pulse: false,
      duration_s: 8,
      loop: true,
    };
  }
  if (mode === "binaural") {
    if (!settings.binaural) return null;
    return {
      bed: "none",
      binaural: true,
      binaural_beat_hz: Number(settings.binaural_beat_hz),
      binaural_carrier_hz: Number(settings.binaural_carrier_hz),
      binaural_db: Number(settings.binaural_db),
      pulse: false,
      duration_s: 8,
      loop: true,
    };
  }
  if (mode === "pulse") {
    if (!settings.pulse) return null;
    return {
      bed: "none",
      binaural: false,
      pulse: true,
      pulse_rate_hz: Number(settings.pulse_rate_hz),
      pulse_carrier_hz: Number(settings.pulse_carrier_hz),
      pulse_depth: Number(settings.pulse_depth),
      pulse_shape: settings.pulse_shape,
      pulse_db: Number(settings.pulse_db),
      duration_s: 8,
      loop: true,
    };
  }
  if (mode === "combined") {
    if (bed === "none" && !settings.binaural && !settings.pulse) return null;
    return {
      bed,
      bed_db: Number(settings.bed_db),
      binaural: Boolean(settings.binaural),
      binaural_beat_hz: Number(settings.binaural_beat_hz),
      binaural_carrier_hz: Number(settings.binaural_carrier_hz),
      binaural_db: Number(settings.binaural_db),
      pulse: Boolean(settings.pulse),
      pulse_rate_hz: Number(settings.pulse_rate_hz),
      pulse_carrier_hz: Number(settings.pulse_carrier_hz),
      pulse_depth: Number(settings.pulse_depth),
      pulse_shape: settings.pulse_shape,
      pulse_db: Number(settings.pulse_db),
      duration_s: 8,
      loop: true,
    };
  }
  return null;
}

function factoryLayerSettings(
  binauralPresets = DEFAULT_BINAURAL_PRESETS,
  pulsePresets = DEFAULT_PULSE_PRESETS,
) {
  const bTheta = binauralPresets?.theta || DEFAULT_BINAURAL_PRESETS.theta;
  const pTheta = pulsePresets?.theta || DEFAULT_PULSE_PRESETS.theta;
  return {
    bed: "none",
    bed_db: -24,
    binaural: false,
    binaural_beat_hz: Number(bTheta.beat_hz),
    binaural_carrier_hz: Number(bTheta.carrier_hz),
    binaural_db: Number(bTheta.db),
    pulse: false,
    pulse_rate_hz: Number(pTheta.rate_hz),
    pulse_carrier_hz: Number(pTheta.carrier_hz),
    pulse_depth: Number(pTheta.depth),
    pulse_shape: pTheta.shape,
    pulse_db: Number(pTheta.db),
  };
}

function normalizeLegacyLayerSettings(raw = {}) {
  const legacyBinaural = raw.bed === "binaural" && !raw.binaural;
  return {
    bed: raw.bed === "pink" ? "pink" : "none",
    bed_db: Number(raw.bed_db ?? -24),
    binaural: Boolean(raw.binaural || legacyBinaural),
    binaural_beat_hz: Number(legacyBinaural ? (raw.beat_hz ?? 6) : (raw.binaural_beat_hz ?? DEFAULT_BINAURAL_PRESETS.theta.beat_hz)),
    binaural_carrier_hz: Number(legacyBinaural ? 180 : (raw.binaural_carrier_hz ?? DEFAULT_BINAURAL_PRESETS.theta.carrier_hz)),
    binaural_db: Number(legacyBinaural ? (raw.bed_db ?? -24) : (raw.binaural_db ?? DEFAULT_BINAURAL_PRESETS.theta.db)),
    pulse: Boolean(raw.pulse),
    pulse_rate_hz: Number(raw.pulse_rate_hz ?? DEFAULT_PULSE_PRESETS.theta.rate_hz),
    pulse_carrier_hz: Number(raw.pulse_carrier_hz ?? DEFAULT_PULSE_PRESETS.theta.carrier_hz),
    pulse_depth: Number(raw.pulse_depth ?? DEFAULT_PULSE_PRESETS.theta.depth),
    pulse_shape: raw.pulse_shape ?? DEFAULT_PULSE_PRESETS.theta.shape,
    pulse_db: Number(raw.pulse_db ?? DEFAULT_PULSE_PRESETS.theta.db),
  };
}

function buildAudioDefaultsPayload(settings = {}) {
  return normalizeLegacyLayerSettings(settings);
}

function layerSettingsEqual(a, b) {
  if (!a || !b) return false;
  const na = normalizeLegacyLayerSettings(a);
  const nb = normalizeLegacyLayerSettings(b);
  return Object.keys(na).every((key) => {
    const va = na[key];
    const vb = nb[key];
    if (typeof va === "number" && typeof vb === "number") {
      return Math.abs(va - vb) < 1e-6;
    }
    return va === vb;
  });
}

function getDefaultBarState(settings, savedDefault) {
  const hasCustomDefault = savedDefault !== null && savedDefault !== undefined;
  const matchesSaved = hasCustomDefault && layerSettingsEqual(settings, savedDefault);
  const visible = describeActiveLayers(settings).length > 0 || hasCustomDefault;
  return {
    visible,
    hasCustomDefault,
    matchesSaved,
    showRestore: hasCustomDefault && !matchesSaved,
    showReset: hasCustomDefault,
    note: !hasCustomDefault || matchesSaved ? "Loads on restart" : "",
  };
}

function createAudioLayersController({ root, onChange, onPlayStart, showToast, onSaveDefault, onResetDefault }) {
  const q = sel => root.querySelector(sel);
  const qa = sel => [...root.querySelectorAll(sel)];

  const bedSelect = q('[data-layer="bed"]');
  const pinkControls = q('[data-layer="pink-controls"]');
  const bedDbInput = q('[data-layer="bed-db"]');
  const bedDbOut = q('[data-layer-out="bed-db"]');

  const binauralToggle = q('[data-layer="binaural-toggle"]');
  const binauralControls = q('[data-layer="binaural-controls"]');
  const binauralBeatInput = q('[data-layer="binaural-beat-hz"]');
  const binauralCarrierInput = q('[data-layer="binaural-carrier-hz"]');
  const binauralDbInput = q('[data-layer="binaural-db"]');
  const binauralBeatOut = q('[data-layer-out="binaural-beat-hz"]');
  const binauralCarrierOut = q('[data-layer-out="binaural-carrier-hz"]');
  const binauralDbOut = q('[data-layer-out="binaural-db"]');
  const binauralChannels = q('[data-layer="binaural-channels"]');
  const binauralPresetBtns = qa('[data-binaural-preset]');

  const pulseToggle = q('[data-layer="pulse-toggle"]');
  const pulseControls = q('[data-layer="pulse-controls"]');
  const pulseRateInput = q('[data-layer="pulse-rate-hz"]');
  const pulseCarrierInput = q('[data-layer="pulse-carrier-hz"]');
  const pulseDepthInput = q('[data-layer="pulse-depth"]');
  const pulseDbInput = q('[data-layer="pulse-db"]');
  const pulseRateOut = q('[data-layer-out="pulse-rate-hz"]');
  const pulseCarrierOut = q('[data-layer-out="pulse-carrier-hz"]');
  const pulseDepthOut = q('[data-layer-out="pulse-depth"]');
  const pulseDbOut = q('[data-layer-out="pulse-db"]');
  const pulseShapeHint = q('[data-layer="pulse-shape-hint"]');
  const pulsePresetBtns = qa('[data-pulse-preset]');
  const pulseShapeBtns = qa('[data-pulse-shape]');

  const combinedBar = q('[data-layer="combined-bar"]');
  const combinedSummary = q('[data-layer="combined-summary"]');
  const defaultBar = q('[data-layer="default-bar"]');
  const setDefaultBtn = q('[data-layer="set-default"]');
  const defaultNote = q('[data-layer="default-note"]');
  const restoreDefaultBtn = q('[data-layer="restore-default"]');
  const resetDefaultBtn = q('[data-layer="reset-default"]');
  const previewButtons = {
    pink: q('[data-preview-layer="pink"]'),
    binaural: q('[data-preview-layer="binaural"]'),
    pulse: q('[data-preview-layer="pulse"]'),
    combined: q('[data-preview-layer="combined"]'),
  };

  const PLAY_SVG = '<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M4.2 2.7a.75.75 0 0 1 1.13-.65l8.2 5.3a.75.75 0 0 1 0 1.3l-8.2 5.3A.75.75 0 0 1 4.2 13.3V2.7Z"/></svg>';
  const STOP_SVG = '<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><rect x="3.5" y="3.5" width="9" height="9" rx="1.5"/></svg>';
  const STAR_FILLED_SVG = '<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M8 1.5l2.02 4.1 4.52.66-3.27 3.19.77 4.5L8 11.82l-4.04 2.13.77-4.5L1.46 6.26l4.52-.66L8 1.5Z"/></svg>';
  const STAR_OUTLINE_SVG = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.35" stroke-linejoin="round" aria-hidden="true"><path d="M8 1.9l1.86 3.77 4.16.6-3.01 2.94.71 4.14L8 11.4l-3.72 1.95.71-4.14-3.01-2.94 4.16-.6L8 1.9Z"/></svg>';
  const DEFAULT_LABELS = {
    pink: "Preview pink noise",
    binaural: "Preview binaural",
    pulse: "Preview pulse",
    combined: "Preview combined mix",
  };

  let binauralPresets = { ...DEFAULT_BINAURAL_PRESETS };
  let pulsePresets = { ...DEFAULT_PULSE_PRESETS };
  let pulseShape = DEFAULT_PULSE_PRESETS.theta.shape;
  let savedDefault = null;
  let savingDefault = false;
  let locked = false;

  const audio = new Audio();
  audio.loop = true;
  let activeMode = null;
  let loadingMode = null;
  let blobUrl = null;
  let abortCtrl = null;
  let refreshTimer = null;
  let requestSeq = 0;

  function currentBinauralValues() {
    return {
      beat_hz: Number(binauralBeatInput.value),
      carrier_hz: Number(binauralCarrierInput.value),
      db: Number(binauralDbInput.value),
    };
  }

  function currentPulseValues() {
    return {
      rate_hz: Number(pulseRateInput.value),
      carrier_hz: Number(pulseCarrierInput.value),
      depth: Number(pulseDepthInput.value) / 100,
      shape: pulseShape,
      db: Number(pulseDbInput.value),
    };
  }

  function getSettings() {
    const b = currentBinauralValues();
    const p = currentPulseValues();
    return {
      bed: bedSelect.value === "pink" ? "pink" : "none",
      beat_hz: b.beat_hz,
      bed_db: Number(bedDbInput.value),
      binaural: Boolean(binauralToggle.checked),
      binaural_beat_hz: b.beat_hz,
      binaural_carrier_hz: b.carrier_hz,
      binaural_db: b.db,
      pulse: Boolean(pulseToggle.checked),
      pulse_rate_hz: p.rate_hz,
      pulse_carrier_hz: p.carrier_hz,
      pulse_depth: p.depth,
      pulse_shape: p.shape,
      pulse_db: p.db,
    };
  }

  function updatePreviewButtons() {
    for (const [mode, btn] of Object.entries(previewButtons)) {
      if (!btn) continue;
      const isLoading = loadingMode === mode;
      const isPlaying = activeMode === mode && !isLoading;
      btn.classList.toggle("playing", isPlaying);
      btn.setAttribute("aria-pressed", String(isPlaying));
      btn.disabled = locked;
      if (isLoading) {
        btn.innerHTML = `<span class="spinner" aria-hidden="true"></span><span>Preparing…</span>`;
      } else if (isPlaying) {
        btn.innerHTML = `${STOP_SVG}<span>Stop preview</span>`;
      } else {
        btn.innerHTML = `${PLAY_SVG}<span>${DEFAULT_LABELS[mode]}</span>`;
      }
    }
  }

  function syncUi() {
    const settings = getSettings();
    const pinkOn = settings.bed === "pink";
    pinkControls.classList.toggle("hidden", !pinkOn);
    const bedDbText = `${formatCompactNumber(settings.bed_db, 0)} dB`;
    bedDbOut.textContent = bedDbText;
    bedDbInput.setAttribute("aria-valuetext", bedDbText);

    binauralControls.classList.toggle("hidden", !settings.binaural);
    const bVals = currentBinauralValues();
    const beatText = formatFrequencyLabel(bVals.beat_hz);
    const carrierText = `${formatCompactNumber(bVals.carrier_hz, 0)} Hz`;
    const bDbText = `${formatCompactNumber(bVals.db, 0)} dB`;
    binauralBeatOut.textContent = beatText;
    binauralBeatInput.setAttribute("aria-valuetext", beatText);
    binauralCarrierOut.textContent = carrierText;
    binauralCarrierInput.setAttribute("aria-valuetext", carrierText);
    binauralDbOut.textContent = bDbText;
    binauralDbInput.setAttribute("aria-valuetext", bDbText);
    binauralChannels.textContent = binauralChannelSummary(bVals.beat_hz, bVals.carrier_hz);
    for (const btn of binauralPresetBtns) {
      const preset = binauralPresets[btn.dataset.binauralPreset];
      btn.setAttribute("aria-pressed", String(matchesPreset(bVals, preset)));
    }

    pulseControls.classList.toggle("hidden", !settings.pulse);
    const pVals = currentPulseValues();
    const rateText = formatFrequencyLabel(pVals.rate_hz, { showBpm: true });
    const pCarrierText = `${formatCompactNumber(pVals.carrier_hz, 0)} Hz`;
    const depthText = `${Math.round(pVals.depth * 100)}%`;
    const pDbText = `${formatCompactNumber(pVals.db, 0)} dB`;
    pulseRateOut.textContent = rateText;
    pulseRateInput.setAttribute("aria-valuetext", rateText);
    pulseCarrierOut.textContent = pCarrierText;
    pulseCarrierInput.setAttribute("aria-valuetext", pCarrierText);
    pulseDepthOut.textContent = depthText;
    pulseDepthInput.setAttribute("aria-valuetext", depthText);
    pulseDbOut.textContent = pDbText;
    pulseDbInput.setAttribute("aria-valuetext", pDbText);
    pulseShapeHint.textContent = PULSE_SHAPE_HINTS[pVals.shape] || "";
    for (const btn of pulseShapeBtns) {
      btn.setAttribute("aria-pressed", String(btn.dataset.pulseShape === pVals.shape));
    }
    for (const btn of pulsePresetBtns) {
      const preset = pulsePresets[btn.dataset.pulsePreset];
      btn.setAttribute("aria-pressed", String(matchesPreset(pVals, preset)));
    }

    const activeNames = describeActiveLayers(settings);
    combinedBar.classList.toggle("hidden", activeNames.length < 2);
    if (activeNames.length >= 2) {
      combinedSummary.textContent = activeNames.join(" + ");
    }

    updateDefaultBar(settings);
    updatePreviewButtons();
  }

  function updateDefaultBar(settings = getSettings()) {
    if (!defaultBar || !setDefaultBtn) return;
    const bar = getDefaultBarState(settings, savedDefault);
    defaultBar.classList.toggle("hidden", !bar.visible);
    if (savingDefault) {
      setDefaultBtn.innerHTML = '<span class="spinner" aria-hidden="true"></span><span>Saving…</span>';
    } else if (bar.matchesSaved) {
      setDefaultBtn.innerHTML = `${STAR_FILLED_SVG}<span>Default</span>`;
    } else {
      setDefaultBtn.innerHTML = `${STAR_OUTLINE_SVG}<span>Set as default</span>`;
    }
    setDefaultBtn.setAttribute("aria-pressed", String(bar.matchesSaved));
    setDefaultBtn.title = bar.matchesSaved
      ? "Current background noise, binaural beats, and pulse settings are saved as your default"
      : "Save current background noise, binaural beats, and pulse settings as your default";
    setDefaultBtn.disabled = locked || savingDefault;
    if (defaultNote) {
      defaultNote.textContent = bar.note;
      defaultNote.classList.toggle("hidden", !bar.note);
    }
    if (restoreDefaultBtn) {
      restoreDefaultBtn.classList.toggle("hidden", !bar.showRestore);
      restoreDefaultBtn.disabled = locked || savingDefault;
    }
    if (resetDefaultBtn) {
      resetDefaultBtn.classList.toggle("hidden", !bar.showReset);
      resetDefaultBtn.disabled = locked || savingDefault;
    }
  }

  function stopPreview() {
    clearTimeout(refreshTimer);
    refreshTimer = null;
    if (abortCtrl) {
      abortCtrl.abort();
      abortCtrl = null;
    }
    requestSeq += 1;
    audio.pause();
    audio.currentTime = 0;
    if (blobUrl) {
      URL.revokeObjectURL(blobUrl);
      blobUrl = null;
    }
    activeMode = null;
    loadingMode = null;
    updatePreviewButtons();
  }

  async function startPreview(mode, { liveRefresh = false } = {}) {
    const payload = buildAudioPreviewPayload(mode, getSettings());
    if (!payload) {
      stopPreview();
      return;
    }
    clearTimeout(refreshTimer);
    refreshTimer = null;
    if (!liveRefresh) {
      onPlayStart?.();
    }
    if (abortCtrl) abortCtrl.abort();
    const ctrl = new AbortController();
    abortCtrl = ctrl;
    const seq = ++requestSeq;
    if (!liveRefresh) {
      loadingMode = mode;
      activeMode = mode;
      updatePreviewButtons();
    }
    try {
      const resp = await fetch("/api/audio-options/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        signal: ctrl.signal,
      });
      if (!resp.ok) {
        const errData = await resp.json().catch(() => ({}));
        const detail = Array.isArray(errData.detail)
          ? errData.detail.map(d => d.msg || JSON.stringify(d)).join("; ")
          : errData.detail;
        throw new Error(detail || `Preview failed (${resp.status})`);
      }
      const blob = await resp.blob();
      if (seq !== requestSeq || ctrl.signal.aborted) return;
      const nextUrl = URL.createObjectURL(blob);
      const prevUrl = blobUrl;
      blobUrl = nextUrl;
      audio.src = nextUrl;
      audio.loop = true;
      await audio.play();
      if (prevUrl) URL.revokeObjectURL(prevUrl);
      if (seq !== requestSeq) return;
      activeMode = mode;
      loadingMode = null;
      updatePreviewButtons();
    } catch (err) {
      if (err.name === "AbortError" || seq !== requestSeq) return;
      stopPreview();
      showToast?.(err.message || "Could not play sound preview.", "error");
    }
  }

  function maybeRefreshLivePreview(changedLayer) {
    if (!activeMode) return;
    const settings = getSettings();
    const stillValid = buildAudioPreviewPayload(activeMode, settings) !== null;
    if (!stillValid) {
      stopPreview();
      return;
    }
    if (activeMode === "combined" || changedLayer === "all" || activeMode === changedLayer) {
      clearTimeout(refreshTimer);
      refreshTimer = setTimeout(() => {
        if (activeMode) startPreview(activeMode, { liveRefresh: true });
      }, 180);
    }
  }

  function notifyChange(changedLayer) {
    syncUi();
    maybeRefreshLivePreview(changedLayer);
    onChange?.(getSettings());
  }

  function applyBinauralPreset(name, notify = true) {
    const preset = binauralPresets[name];
    if (!preset) return;
    binauralBeatInput.value = String(preset.beat_hz);
    binauralCarrierInput.value = String(preset.carrier_hz);
    binauralDbInput.value = String(preset.db);
    if (notify) notifyChange("binaural");
    else syncUi();
  }

  function applyPulsePreset(name, notify = true) {
    const preset = pulsePresets[name];
    if (!preset) return;
    pulseRateInput.value = String(preset.rate_hz);
    pulseCarrierInput.value = String(preset.carrier_hz);
    pulseDepthInput.value = String(Math.round(preset.depth * 100));
    pulseShape = preset.shape;
    pulseDbInput.value = String(preset.db);
    if (notify) notifyChange("pulse");
    else syncUi();
  }

  function applyLayerValues(raw) {
    const norm = normalizeLegacyLayerSettings(raw);
    bedSelect.value = norm.bed;
    bedDbInput.value = String(norm.bed_db);
    binauralToggle.checked = norm.binaural;
    binauralBeatInput.value = String(norm.binaural_beat_hz);
    binauralCarrierInput.value = String(norm.binaural_carrier_hz);
    binauralDbInput.value = String(norm.binaural_db);
    pulseToggle.checked = norm.pulse;
    pulseRateInput.value = String(norm.pulse_rate_hz);
    pulseCarrierInput.value = String(norm.pulse_carrier_hz);
    pulseDepthInput.value = String(Math.round(norm.pulse_depth * 100));
    pulseShape = norm.pulse_shape;
    pulseDbInput.value = String(norm.pulse_db);
  }

  function setSavedDefault(nextDefault) {
    savedDefault = nextDefault ? buildAudioDefaultsPayload(nextDefault) : null;
    syncUi();
  }

  function setSavingDefault(isSaving) {
    savingDefault = Boolean(isSaving);
    updateDefaultBar();
  }

  function setPresets(nextBinaural, nextPulse, resetDefaults = false, nextSavedDefault = undefined) {
    if (nextBinaural && Object.keys(nextBinaural).length) {
      binauralPresets = nextBinaural;
    }
    if (nextPulse && Object.keys(nextPulse).length) {
      pulsePresets = nextPulse;
    }
    if (nextSavedDefault !== undefined) {
      savedDefault = nextSavedDefault ? buildAudioDefaultsPayload(nextSavedDefault) : null;
    }
    if (resetDefaults) {
      applyLayerValues(savedDefault || factoryLayerSettings(binauralPresets, pulsePresets));
      syncUi();
    } else {
      syncUi();
    }
  }

  function setSettings(raw) {
    stopPreview();
    applyLayerValues(raw);
    syncUi();
  }

  function resetToDefault() {
    setSettings(savedDefault || factoryLayerSettings(binauralPresets, pulsePresets));
  }

  function resetToFactory(notify = false) {
    stopPreview();
    applyLayerValues(factoryLayerSettings(binauralPresets, pulsePresets));
    if (notify) notifyChange("all");
    else syncUi();
  }

  function matchesSavedDefault() {
    return savedDefault !== null && layerSettingsEqual(getSettings(), savedDefault);
  }

  function setLocked(isLocked) {
    locked = Boolean(isLocked);
    if (locked) stopPreview();
    bedSelect.disabled = locked;
    bedDbInput.disabled = locked;
    binauralToggle.disabled = locked;
    binauralControls.disabled = locked;
    pulseToggle.disabled = locked;
    pulseControls.disabled = locked;
    updateDefaultBar();
    updatePreviewButtons();
  }

  bedSelect.addEventListener("change", () => notifyChange("pink"));
  bedDbInput.addEventListener("input", () => notifyChange("pink"));

  binauralToggle.addEventListener("change", () => notifyChange("binaural"));
  for (const input of [binauralBeatInput, binauralCarrierInput, binauralDbInput]) {
    input.addEventListener("input", () => notifyChange("binaural"));
  }
  for (const btn of binauralPresetBtns) {
    btn.addEventListener("click", () => applyBinauralPreset(btn.dataset.binauralPreset, true));
  }

  pulseToggle.addEventListener("change", () => notifyChange("pulse"));
  for (const input of [pulseRateInput, pulseCarrierInput, pulseDepthInput, pulseDbInput]) {
    input.addEventListener("input", () => notifyChange("pulse"));
  }
  for (const btn of pulsePresetBtns) {
    btn.addEventListener("click", () => applyPulsePreset(btn.dataset.pulsePreset, true));
  }
  for (const btn of pulseShapeBtns) {
    btn.addEventListener("click", () => {
      if (pulseShape === btn.dataset.pulseShape) return;
      pulseShape = btn.dataset.pulseShape;
      notifyChange("pulse");
    });
  }

  for (const [mode, btn] of Object.entries(previewButtons)) {
    if (!btn) continue;
    btn.addEventListener("click", () => {
      if (activeMode === mode) {
        stopPreview();
      } else {
        startPreview(mode);
      }
    });
  }

  if (setDefaultBtn) {
    setDefaultBtn.addEventListener("click", () => {
      if (locked || savingDefault || matchesSavedDefault()) return;
      onSaveDefault?.(buildAudioDefaultsPayload(getSettings()));
    });
  }
  if (restoreDefaultBtn) {
    restoreDefaultBtn.addEventListener("click", () => {
      if (locked || savingDefault || !savedDefault) return;
      applyLayerValues(savedDefault);
      notifyChange("all");
    });
  }
  if (resetDefaultBtn) {
    resetDefaultBtn.addEventListener("click", () => {
      if (locked || savingDefault || !savedDefault) return;
      onResetDefault?.();
    });
  }

  audio.addEventListener("ended", () => {
    if (!audio.loop) stopPreview();
  });

  // Initialize default readout values immediately.
  applyBinauralPreset("theta", false);
  applyPulsePreset("theta", false);

  return {
    getSettings,
    setSettings,
    setPresets,
    setSavedDefault,
    setSavingDefault,
    resetToDefault,
    resetToFactory,
    matchesSavedDefault,
    setLocked,
    stop: stopPreview,
    audio,
  };
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    DEFAULT_BINAURAL_PRESETS,
    DEFAULT_PULSE_PRESETS,
    formatCompactNumber,
    brainwaveBand,
    formatFrequencyLabel,
    binauralChannelSummary,
    matchesPreset,
    describeActiveLayers,
    buildAudioPreviewPayload,
    factoryLayerSettings,
    normalizeLegacyLayerSettings,
    buildAudioDefaultsPayload,
    layerSettingsEqual,
    getDefaultBarState,
  };
}
