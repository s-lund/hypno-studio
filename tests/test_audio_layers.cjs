const test = require("node:test");
const assert = require("node:assert/strict");
const {
  DEFAULT_BINAURAL_PRESETS,
  DEFAULT_PULSE_PRESETS,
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
} = require("../web/audio-layers.js");

test("brainwave band and frequency labels include bands and slow BPM", () => {
  assert.equal(brainwaveBand(1), "Delta");
  assert.equal(brainwaveBand(6), "Theta");
  assert.equal(brainwaveBand(10), "Alpha");
  assert.equal(brainwaveBand(18), "Beta");
  assert.equal(brainwaveBand(36), "Gamma");
  assert.equal(formatFrequencyLabel(6), "6 Hz · Theta");
  assert.equal(formatFrequencyLabel(6.5), "6.5 Hz · Theta");
  assert.equal(formatFrequencyLabel(1, { showBpm: true }), "1 Hz · 60 BPM · Delta");
  assert.equal(formatFrequencyLabel(6, { showBpm: true }), "6 Hz · Theta");
  assert.equal(binauralChannelSummary(6, 180), "Left 177 Hz · Right 183 Hz · Use stereo headphones.");
  assert.equal(binauralChannelSummary(5.5, 200), "Left 197.25 Hz · Right 202.75 Hz · Use stereo headphones.");
});

test("preset matching and active layer descriptions track current settings", () => {
  assert.equal(matchesPreset({ beat_hz: 6, carrier_hz: 180, db: -24 }, DEFAULT_BINAURAL_PRESETS.theta), true);
  assert.equal(matchesPreset({ beat_hz: 6.5, carrier_hz: 180, db: -24 }, DEFAULT_BINAURAL_PRESETS.theta), false);
  assert.equal(
    matchesPreset({ rate_hz: 1, carrier_hz: 90, depth: 1, shape: "thump", db: -22 }, DEFAULT_PULSE_PRESETS.slow),
    true,
  );
  assert.deepEqual(
    describeActiveLayers({
      bed: "pink",
      binaural: true,
      binaural_beat_hz: 6,
      pulse: true,
      pulse_rate_hz: 1.5,
    }),
    ["Pink noise", "Binaural (6 Hz)", "Pulse (1.5 Hz)"],
  );
  assert.deepEqual(describeActiveLayers({ bed: "none", binaural: false, pulse: false }), []);
});

test("preview payloads isolate single layers or combine active ones", () => {
  const settings = {
    bed: "pink",
    bed_db: -26,
    binaural: true,
    binaural_beat_hz: 8,
    binaural_carrier_hz: 200,
    binaural_db: -22,
    pulse: true,
    pulse_rate_hz: 2,
    pulse_carrier_hz: 120,
    pulse_depth: 0.85,
    pulse_shape: "soft",
    pulse_db: -20,
  };
  const bOnly = buildAudioPreviewPayload("binaural", settings);
  assert.equal(bOnly.bed, "none");
  assert.equal(bOnly.binaural, true);
  assert.equal(bOnly.pulse, false);
  assert.equal(bOnly.binaural_beat_hz, 8);

  const pOnly = buildAudioPreviewPayload("pulse", settings);
  assert.equal(pOnly.bed, "none");
  assert.equal(pOnly.binaural, false);
  assert.equal(pOnly.pulse, true);
  assert.equal(pOnly.pulse_shape, "soft");

  const combined = buildAudioPreviewPayload("combined", settings);
  assert.equal(combined.bed, "pink");
  assert.equal(combined.binaural, true);
  assert.equal(combined.pulse, true);

  assert.equal(buildAudioPreviewPayload("binaural", { ...settings, binaural: false }), null);
  assert.equal(buildAudioPreviewPayload("pulse", { ...settings, pulse: false }), null);
  assert.equal(buildAudioPreviewPayload("combined", { ...settings, bed: "none", binaural: false, pulse: false }), null);
});

test("legacy binaural bed projects migrate cleanly to binaural layer settings", () => {
  const migrated = normalizeLegacyLayerSettings({ bed: "binaural", beat_hz: 4.5, bed_db: -20 });
  assert.equal(migrated.bed, "none");
  assert.equal(migrated.binaural, true);
  assert.equal(migrated.binaural_beat_hz, 4.5);
  assert.equal(migrated.binaural_carrier_hz, 180);
  assert.equal(migrated.binaural_db, -20);
  assert.equal(migrated.pulse, false);

  const modern = normalizeLegacyLayerSettings({
    bed: "pink",
    bed_db: -28,
    binaural: true,
    binaural_beat_hz: 10,
    binaural_carrier_hz: 220,
    binaural_db: -22,
    pulse: true,
    pulse_rate_hz: 1,
    pulse_carrier_hz: 90,
    pulse_depth: 0.9,
    pulse_shape: "thump",
    pulse_db: -18,
  });
  assert.equal(modern.bed, "pink");
  assert.equal(modern.bed_db, -28);
  assert.equal(modern.binaural, true);
  assert.equal(modern.binaural_carrier_hz, 220);
  assert.equal(modern.pulse, true);
  assert.equal(modern.pulse_shape, "thump");
});

test("default sound layer payload, equality, and bar states handle save/modify/reset transitions", () => {
  const factory = factoryLayerSettings();
  assert.equal(factory.bed, "none");
  assert.equal(factory.binaural, false);
  assert.equal(factory.pulse, false);

  // Fresh install with nothing active hides the default bar.
  assert.deepEqual(getDefaultBarState(factory, null), {
    visible: false,
    hasCustomDefault: false,
    matchesSaved: false,
    showRestore: false,
    showReset: false,
    note: "Loads on restart",
  });

  // Enabling layers without a saved default reveals Set as default.
  const tuned = buildAudioDefaultsPayload({
    bed: "none",
    bed_db: "-24",
    binaural: true,
    binaural_beat_hz: "1.5",
    binaural_carrier_hz: "180",
    binaural_db: "-39",
    pulse: true,
    pulse_rate_hz: "2",
    pulse_carrier_hz: "120",
    pulse_depth: 0.9,
    pulse_shape: "soft",
    pulse_db: "-35",
  });
  assert.deepEqual(getDefaultBarState(tuned, null), {
    visible: true,
    hasCustomDefault: false,
    matchesSaved: false,
    showRestore: false,
    showReset: false,
    note: "Loads on restart",
  });

  // Saving makes current settings match the default and enables Reset.
  assert.equal(layerSettingsEqual(tuned, { ...tuned, beat_hz: 1.5 }), true);
  assert.deepEqual(getDefaultBarState(tuned, tuned), {
    visible: true,
    hasCustomDefault: true,
    matchesSaved: true,
    showRestore: false,
    showReset: true,
    note: "Loads on restart",
  });

  // Tweaking any slider or turning everything off reveals Restore alongside Set as default & Reset.
  const modified = { ...tuned, binaural_db: -30 };
  assert.equal(layerSettingsEqual(modified, tuned), false);
  assert.deepEqual(getDefaultBarState(modified, tuned), {
    visible: true,
    hasCustomDefault: true,
    matchesSaved: false,
    showRestore: true,
    showReset: true,
    note: "",
  });

  // Even if all layers are unchecked while a saved default exists, bar stays visible so user can save off or restore.
  assert.deepEqual(getDefaultBarState(factory, tuned), {
    visible: true,
    hasCustomDefault: true,
    matchesSaved: false,
    showRestore: true,
    showReset: true,
    note: "",
  });
});
