// Run with node --test tests/test_preferences.cjs. No browser or user profile required.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const context = {};
vm.runInNewContext(fs.readFileSync(require.resolve("../web/preferences.js"), "utf8"), context);
const match = context.firstExcludedWording;
const normalizeStrength = context.normalizeStrength;
const describeStrength = context.describeStrength;
const isRuleNeutral = context.isRuleNeutral;
const isRuleActive = context.isRuleActive;
const summarize = context.summarizePreferences;
const filter = context.filterPreferences;
const applyRuleChange = context.applyRuleChange;
const formatSavedNotice = context.formatSavedNotice;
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

test("strength normalization and descriptions cover 0-10 and ignore avoid rules", () => {
  assert.equal(normalizeStrength("avoid", 8), null);
  assert.equal(normalizeStrength("prefer", undefined), 5);
  assert.equal(normalizeStrength("include", undefined), 7);
  assert.equal(normalizeStrength("prefer", 0), 0);
  assert.equal(normalizeStrength("include", 10), 10);
  assert.equal(normalizeStrength("prefer", 14), 10);
  assert.equal(normalizeStrength("prefer", -3), 0);

  assert.equal(describeStrength(0), "0 / 10 · Neutral");
  assert.equal(describeStrength(2), "2 / 10 · Subtle");
  assert.equal(describeStrength(5), "5 / 10 · Moderate");
  assert.equal(describeStrength(8), "8 / 10 · Strong");
  assert.equal(describeStrength(10), "10 / 10 · Same as prompt");

  assert.equal(isRuleNeutral({kind: "prefer", strength: 0}), true);
  assert.equal(isRuleNeutral({kind: "include", strength: 1}), false);
  assert.equal(isRuleNeutral({kind: "avoid", strength: null}), false);
  assert.equal(isRuleActive({id: "1", kind: "prefer", enabled: true, strength: 0}), false);
  assert.equal(isRuleActive({id: "2", kind: "prefer", enabled: true, strength: 4}), true);
});

test("summarizePreferences reports empty and mixed active/tab/neutral/paused/off counts", () => {
  const empty = summarize([], [], new Set());
  assert.equal(empty.total, 0);
  assert.equal(empty.summaryText, "No rules yet · Saved locally");
  assert.equal(empty.pillText, "0 rules");
  assert.equal(empty.manageLabel, "Manage");
  assert.equal(empty.viewAllLabel, "View all");

  const globalRules = [
    {id: "g1", kind: "avoid", text: "Clocks", match: "concept", enabled: true, strength: null},
    {id: "g2", kind: "prefer", text: "Warm rain", match: "concept", enabled: true, strength: 6},
    {id: "g3", kind: "include", text: "Quiet breath", match: "concept", enabled: false, strength: 7},
    {id: "g4", kind: "prefer", text: "Slow ocean", match: "concept", enabled: true, strength: 0},
  ];
  const tabRules = [
    {id: "t1", kind: "avoid", text: "Bells", match: "exact", enabled: true, strength: null},
  ];
  const paused = new Set(["g2", "g3"]);
  const s = summarize(globalRules, tabRules, paused);
  assert.equal(s.total, 5);
  assert.equal(s.active, 2);
  assert.equal(s.tab, 1);
  assert.equal(s.neutral, 1);
  assert.equal(s.paused, 1);
  assert.equal(s.disabled, 1);
  assert.equal(s.summaryText, "2 active · 1 this tab · 1 neutral · 1 paused · 1 off");
  assert.equal(s.pillText, "2 active · 1 tab · 1 neutral · 1 paused");
  assert.equal(s.manageLabel, "Manage (5)");
  assert.equal(s.viewAllLabel, "View all (5)");
});

test("filterPreferences filters by query, kind, scope, and neutral/paused/off states", () => {
  const rules = [
    {id: "1", kind: "avoid", text: "Loud   ticking clocks", match: "concept", enabled: true, strength: null},
    {id: "2", kind: "prefer", text: "Evening rain", match: "concept", enabled: true, strength: 5},
    {id: "3", kind: "include", text: "Soft candlelight", match: "concept", enabled: false, strength: 7},
    {id: "4", kind: "avoid", text: "Harsh bells", match: "exact", enabled: true, strength: null},
    {id: "5", kind: "include", text: "Distant waves", match: "concept", enabled: true, strength: 0},
  ];
  const paused = new Set(["2"]);
  const tabIds = new Set(["4"]);

  assert.deepEqual(filter(rules, {query: "  TICKING   clocks "}, paused, tabIds).map(r => r.id), ["1"]);
  assert.deepEqual(filter(rules, {kind: "avoid"}, paused, tabIds).map(r => r.id), ["1", "4"]);
  assert.deepEqual(filter(rules, {state: "active"}, paused, tabIds).map(r => r.id), ["1", "4"]);
  assert.deepEqual(filter(rules, {state: "global"}, paused, tabIds).map(r => r.id), ["1", "2", "3", "5"]);
  assert.deepEqual(filter(rules, {state: "tab"}, paused, tabIds).map(r => r.id), ["4"]);
  assert.deepEqual(filter(rules, {state: "inactive"}, paused, tabIds).map(r => r.id), ["2", "3", "5"]);
  assert.deepEqual(filter(rules, {kind: "avoid", state: "tab", query: "bells"}, paused, tabIds).map(r => r.id), ["4"]);
});

test("applyRuleChange prepends new rules, edits in place by id, and deletes cleanly", () => {
  const a = {id: "a", text: "First"};
  const b = {id: "b", text: "Second"};
  const c = {id: "c", text: "New"};
  const ids = list => Array.from(list, r => r.id);
  const added = applyRuleChange([a, b], null, c, true);
  assert.deepEqual(ids(added), ["c", "a", "b"]);

  // Edit matching by id even with a cloned previous reference
  const editedB = {id: "b", text: "Second updated"};
  const edited = applyRuleChange(added, {id: "b", text: "Second"}, editedB, true);
  assert.deepEqual(ids(edited), ["c", "a", "b"]);
  assert.equal(edited[2].text, "Second updated");

  const removed = applyRuleChange(edited, a, null, true);
  assert.deepEqual(ids(removed), ["c", "b"]);

  const movedOut = applyRuleChange(removed, editedB, editedB, false);
  assert.deepEqual(ids(movedOut), ["c"]);
});

test("formatSavedNotice stays privacy-safe and reflects scope", () => {
  assert.equal(formatSavedNotice(false, false), "Saved to My preferences · All sessions");
  assert.equal(formatSavedNotice(true, false), "Saved to My preferences · This tab only");
  assert.equal(formatSavedNotice(false, true), "Preference updated");
});
