// Run with node --test tests/test_templates.cjs. No browser required.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const context = {};
vm.runInNewContext(fs.readFileSync(require.resolve("../web/templates.js"), "utf8"), context);

test("template picker values encode and decode cleanly without collisions", () => {
  const briefVal = context.encodeTemplateValue("brief", "morning_pause.md");
  const promptVal = context.encodeTemplateValue("prompt", "morning_pause.json");
  assert.equal(briefVal, "brief:morning_pause.md");
  assert.equal(promptVal, "prompt:morning_pause.json");
  assert.deepEqual({ ...context.decodeTemplateValue(briefVal) }, { kind: "brief", filename: "morning_pause.md" });
  assert.deepEqual({ ...context.decodeTemplateValue(promptVal) }, { kind: "prompt", filename: "morning_pause.json" });
  assert.equal(context.decodeTemplateValue(""), null);
  assert.equal(context.decodeTemplateValue("other:foo.md"), null);
  assert.equal(context.decodeTemplateValue("brief:"), null);
});

test("option labels reflect built-in, overridden, custom briefs and saved prompts", () => {
  assert.equal(
    context.briefOptionLabel({ filename: "morning_pause.md", source: "example" }),
    "morning_pause.md · Built-in",
  );
  assert.equal(
    context.briefOptionLabel({ filename: "morning_pause.md", source: "override" }),
    "morning_pause.md · Edited",
  );
  assert.equal(
    context.briefOptionLabel({ filename: "rainy_evening.md", source: "local" }),
    "rainy_evening.md · Custom",
  );
  assert.equal(
    context.briefOptionLabel({ filename: "morning_pause.md", source: "example", style: "classic" }),
    "morning_pause.md · Trance · Built-in",
  );
  assert.equal(
    context.briefOptionLabel({ filename: "daily_focus.md", source: "local", style: "mantra" }),
    "daily_focus.md · Mantra · Custom",
  );
  assert.equal(
    context.savedPromptOptionLabel({ name: "calm_1", style: "identity", parts: ["main", "awakener"] }),
    "calm_1 · Identity · main + awakener",
  );
});

test("dirty detection tracks text only for briefs and full session state for saved prompts", () => {
  const brief = { kind: "brief", filename: "morning_pause.md", content: "# Title\nLine one" };
  const baseState = {
    prompt: "# Title\r\nLine one\n",
    style: "classic",
    mode: "auto",
    max_tokens: 3072,
    parts: ["induction", "main", "awakener"],
  };
  assert.equal(context.isTemplateDirty(brief, baseState), false);
  assert.equal(context.isTemplateDirty(brief, { ...baseState, style: "mantra", parts: ["main"] }), false);
  assert.equal(context.isTemplateDirty(brief, { ...baseState, prompt: "# Title\nEdited line" }), true);

  const saved = {
    kind: "prompt",
    filename: "calm_1.json",
    snapshot: {
      prompt: "Quiet rain",
      style: "classic",
      mode: "freeform",
      max_tokens: 1536,
      parts: ["main"],
    },
  };
  const matching = { prompt: "Quiet rain\n", style: "classic", mode: "freeform", max_tokens: 1536, parts: ["main"] };
  assert.equal(context.isTemplateDirty(saved, matching), false);
  assert.equal(context.isTemplateDirty(saved, { ...matching, style: "identity" }), true);
  assert.equal(context.isTemplateDirty(saved, { ...matching, parts: ["induction", "main"] }), true);
  assert.equal(context.isTemplateDirty(saved, { ...matching, max_tokens: 3072 }), true);
  assert.equal(context.isTemplateDirty(saved, { ...matching, mode: "brief" }), true);
  assert.equal(context.isTemplateDirty(saved, { ...matching, prompt: "Quiet rain now" }), true);
});

test("next prompt version naming preserves zero-padding and skips collisions", () => {
  const existing = [
    { name: "calm_series_01", stem: "calm_series_01" },
    { name: "calm_series_02", stem: "calm_series_02" },
    { name: "focus", stem: "focus" },
    { name: "focus_2", stem: "focus_2" },
  ];
  assert.equal(context.suggestNextPromptName("calm_series_01", existing), "calm_series_03");
  assert.equal(context.suggestNextPromptName("focus", existing), "focus_3");
  assert.equal(context.suggestNextPromptName("", existing), "prompt_1");
});

test("stem preview and brief starter generate clean names and structured markdown", () => {
  assert.equal(context.sanitizeTemplateStemPreview("  evening:rain.md  ", ".md"), "evening_rain");
  assert.equal(context.sanitizeTemplateStemPreview("calm.json", ".json"), "calm");
  const starter = context.briefStarterTemplate("evening_rain.md");
  assert.match(starter, /^# Session Brief: Evening Rain\n/);
  assert.match(starter, /## Sections/);
  assert.match(starter, /### induction/);
  assert.match(starter, /### core suggestions/);
  assert.match(starter, /### emergence/);

  const mantraStarter = context.briefStarterTemplate("daily_calm", "mantra");
  assert.match(mantraStarter, /^# Session Brief: Daily Calm\nSession style: mantra\n/);
  assert.match(mantraStarter, /### framing/);
  assert.match(mantraStarter, /### mantra cycle one/);
  assert.doesNotMatch(mantraStarter, /\[(pause|speed|style)/i);

  const identityStarter = context.briefStarterTemplate("steady_focus", "identity");
  assert.match(identityStarter, /^# Session Brief: Steady Focus\nSession style: identity\n/);
  assert.match(identityStarter, /### identity imprint/);
});
