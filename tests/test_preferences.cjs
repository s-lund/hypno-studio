// Run with node --test tests/test_preferences.cjs. No browser or user profile required.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const context = {};
vm.runInNewContext(fs.readFileSync(require.resolve("../web/preferences.js"), "utf8"), context);
const match = context.firstExcludedWording;
const exact = text => ({kind: "avoid", match: "exact", text});

test("wording matches preserve editor offsets and find the earliest phrase", () => {
  const text = "🌙 Rainfall.\nSoft\t  RAIN\nand mist.";
  const hit = match(text, [exact("mist"), exact("soft rain"), exact("rain")]);
  assert.equal(hit.index, text.indexOf("Soft"));
  assert.equal(hit[0], "Soft\t  RAIN");
  assert.equal(match("Bären", [exact("Bär")]), null);
  assert.equal(match("BÄR!", [exact("Bär")])[0], "BÄR");
});

test("punctuation is literal and conceptual preferences are never flagged", () => {
  assert.equal(match("quiet rain", [exact("quiet.*rain")]), null);
  assert.equal(match("($5.00?)", [exact("($5.00?)")])[0], "($5.00?)");
  assert.equal(match("Rain", [{...exact("rain"), match: "concept"}, {...exact("rain"), kind: "prefer"}]), null);
});
