const test = require("node:test");
const assert = require("node:assert/strict");
const {
  TEMPERATURE_MIN,
  TEMPERATURE_MAX,
  TEMPERATURE_STEP,
  BUILTIN_DEFAULT_TEMPERATURE,
  normalizeTemperature,
  temperatureBand,
  formatTemperatureValue,
  formatTemperatureLabel,
  temperaturesEqual,
  getTemperatureDefaultState,
} = require("../web/temperature.js");

test("temperature normalization clamps and rounds safely", () => {
  assert.equal(TEMPERATURE_MIN, 0);
  assert.equal(TEMPERATURE_MAX, 2);
  assert.equal(TEMPERATURE_STEP, 0.05);
  assert.equal(BUILTIN_DEFAULT_TEMPERATURE, 1.0);

  assert.equal(normalizeTemperature("1.25"), 1.25);
  assert.equal(normalizeTemperature(-0.5), 0);
  assert.equal(normalizeTemperature(3.5), 2);
  assert.equal(normalizeTemperature(1.1500000001), 1.15);
  assert.equal(normalizeTemperature("not-a-number"), 1.0);
  assert.equal(normalizeTemperature("not-a-number", 1.3), 1.3);
});

test("temperature band and label formatting describe variation ranges", () => {
  assert.equal(temperatureBand(0), "Focused");
  assert.equal(temperatureBand(0.45), "Focused");
  assert.equal(temperatureBand(0.5), "Steady");
  assert.equal(temperatureBand(0.85), "Steady");
  assert.equal(temperatureBand(0.9), "Balanced");
  assert.equal(temperatureBand(1.0), "Balanced");
  assert.equal(temperatureBand(1.15), "Balanced");
  assert.equal(temperatureBand(1.2), "Varied");
  assert.equal(temperatureBand(1.5), "Varied");
  assert.equal(temperatureBand(1.55), "Experimental");
  assert.equal(temperatureBand(2.0), "Experimental");

  assert.equal(formatTemperatureValue(1), "1.00");
  assert.equal(formatTemperatureValue(1.25), "1.25");
  assert.equal(formatTemperatureLabel(1.0), "1.00 · Balanced");
  assert.equal(formatTemperatureLabel(1.35), "1.35 · Varied");
  assert.equal(temperaturesEqual(1.2, "1.20"), true);
  assert.equal(temperaturesEqual(1.2, 1.25), false);
});

test("default temperature state transitions cover built-in, modified, saved, and reset", () => {
  // Fresh state at built-in 1.00
  assert.deepEqual(getTemperatureDefaultState(1.0, null), {
    current: 1.0,
    effectiveDefault: 1.0,
    hasCustomDefault: false,
    matchesDefault: true,
    showRestore: false,
    showReset: false,
    note: "Higher adds wording variety",
  });

  // Experimenting at 1.30 without a saved default
  assert.deepEqual(getTemperatureDefaultState(1.3, null), {
    current: 1.3,
    effectiveDefault: 1.0,
    hasCustomDefault: false,
    matchesDefault: false,
    showRestore: true,
    showReset: false,
    note: "Default 1.00",
  });

  // Saved custom default at 1.30
  assert.deepEqual(getTemperatureDefaultState(1.3, 1.3), {
    current: 1.3,
    effectiveDefault: 1.3,
    hasCustomDefault: true,
    matchesDefault: true,
    showRestore: false,
    showReset: true,
    note: "Loads on restart",
  });

  // Experimenting at 1.55 while custom default is 1.30
  assert.deepEqual(getTemperatureDefaultState(1.55, 1.3), {
    current: 1.55,
    effectiveDefault: 1.3,
    hasCustomDefault: true,
    matchesDefault: false,
    showRestore: true,
    showReset: true,
    note: "Default 1.30",
  });
});
