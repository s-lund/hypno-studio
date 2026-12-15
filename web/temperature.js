// Pure helpers for model temperature sliders and saved default state.
const TEMPERATURE_MIN = 0;
const TEMPERATURE_MAX = 2;
const TEMPERATURE_STEP = 0.05;
const BUILTIN_DEFAULT_TEMPERATURE = 1.0;

function normalizeTemperature(value, fallback = BUILTIN_DEFAULT_TEMPERATURE) {
  const num = Number(value);
  if (!Number.isFinite(num)) {
    return Number(Number(fallback).toFixed(2));
  }
  const clamped = Math.min(TEMPERATURE_MAX, Math.max(TEMPERATURE_MIN, num));
  return Number(clamped.toFixed(2));
}

function temperatureBand(value) {
  const t = normalizeTemperature(value);
  if (t < 0.5) return "Focused";
  if (t < 0.9) return "Steady";
  if (t <= 1.15) return "Balanced";
  if (t <= 1.5) return "Varied";
  return "Experimental";
}

function formatTemperatureValue(value) {
  return normalizeTemperature(value).toFixed(2);
}

function formatTemperatureLabel(value) {
  const norm = normalizeTemperature(value);
  return `${norm.toFixed(2)} · ${temperatureBand(norm)}`;
}

function temperaturesEqual(a, b) {
  return Math.abs(normalizeTemperature(a) - normalizeTemperature(b)) < 1e-6;
}

function getTemperatureDefaultState(current, savedDefault = null, builtinDefault = BUILTIN_DEFAULT_TEMPERATURE) {
  const normCurrent = normalizeTemperature(current, builtinDefault);
  const hasCustomDefault = savedDefault !== null && savedDefault !== undefined && Number.isFinite(Number(savedDefault));
  const effectiveDefault = hasCustomDefault
    ? normalizeTemperature(savedDefault, builtinDefault)
    : normalizeTemperature(builtinDefault);
  const matchesDefault = temperaturesEqual(normCurrent, effectiveDefault);

  let note = "";
  if (matchesDefault) {
    note = hasCustomDefault ? "Loads on restart" : "Higher adds wording variety";
  } else {
    note = `Default ${effectiveDefault.toFixed(2)}`;
  }

  return {
    current: normCurrent,
    effectiveDefault,
    hasCustomDefault,
    matchesDefault,
    showRestore: !matchesDefault,
    showReset: hasCustomDefault,
    note,
  };
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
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
  };
}
