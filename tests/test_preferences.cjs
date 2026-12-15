// Run with node --test tests/test_preferences.cjs. No browser or user profile required.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const context = {};
vm.runInNewContext(fs.readFileSync(require.resolve("../web/preferences.js"), "utf8"), context);
const match = context.firstExcludedWording;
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

test("summarizePreferences reports empty and mixed active/tab/paused/off counts", () => {
  const empty = summarize([], [], new Set());
  assert.equal(empty.total, 0);
  assert.equal(empty.summaryText, "No rules yet · Saved locally");
  assert.equal(empty.pillText, "0 rules");
  assert.equal(empty.manageLabel, "Manage");
  assert.equal(empty.viewAllLabel, "View all");

  const globalRules = [
    {id: "g1", kind: "avoid", text: "Clocks", match: "concept", enabled: true},
    {id: "g2", kind: "prefer", text: "Warm rain", match: "concept", enabled: true},
    {id: "g3", kind: "include", text: "Quiet breath", match: "concept", enabled: false},
  ];
  const tabRules = [
    {id: "t1", kind: "avoid", text: "Bells", match: "exact", enabled: true},
  ];
  const paused = new Set(["g2", "g3"]); // Disabled rule shouldn't count as paused
  const s = summarize(globalRules, tabRules, paused);
  assert.equal(s.total, 4);
  assert.equal(s.active, 2);
  assert.equal(s.tab, 1);
  assert.equal(s.paused, 1);
  assert.equal(s.disabled, 1);
  assert.equal(s.summaryText, "2 active · 1 this tab · 1 paused · 1 off");
  assert.equal(s.pillText, "2 active · 1 tab · 1 paused");
  assert.equal(s.manageLabel, "Manage (4)");
  assert.equal(s.viewAllLabel, "View all (4)");
});

test("filterPreferences filters by normalized query, kind, scope, and active state", () => {
  const rules = [
    {id: "1", kind: "avoid", text: "Loud   ticking clocks", match: "concept", enabled: true},
    {id: "2", kind: "prefer", text: "Evening rain", match: "concept", enabled: true},
    {id: "3", kind: "include", text: "Soft candlelight", match: "concept", enabled: false},
    {id: "4", kind: "avoid", text: "Harsh bells", match: "exact", enabled: true},
  ];
  const paused = new Set(["2"]);
  const tabIds = new Set(["4"]);

  assert.deepEqual(filter(rules, {query: "  TICKING   clocks "}, paused, tabIds).map(r => r.id), ["1"]);
  assert.deepEqual(filter(rules, {kind: "avoid"}, paused, tabIds).map(r => r.id), ["1", "4"]);
  assert.deepEqual(filter(rules, {state: "active"}, paused, tabIds).map(r => r.id), ["1", "4"]);
  assert.deepEqual(filter(rules, {state: "global"}, paused, tabIds).map(r => r.id), ["1", "2", "3"]);
  assert.deepEqual(filter(rules, {state: "tab"}, paused, tabIds).map(r => r.id), ["4"]);
  assert.deepEqual(filter(rules, {state: "inactive"}, paused, tabIds).map(r => r.id), ["2", "3"]);
  assert.deepEqual(filter(rules, {kind: "avoid", state: "tab", query: "bells"}, paused, tabIds).map(r => r.id), ["4"]);
});

test("applyRuleChange prepends new rules, edits in place, and deletes cleanly", () => {
  const a = {id: "a", text: "First"};
  const b = {id: "b", text: "Second"};
  const c = {id: "c", text: "New"};
  const ids = list => Array.from(list, r => r.id);
  const added = applyRuleChange([a, b], null, c, true);
  assert.deepEqual(ids(added), ["c", "a", "b"]);

  const editedB = {id: "b", text: "Second updated"};
  const edited = applyRuleChange(added, b, editedB, true);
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
