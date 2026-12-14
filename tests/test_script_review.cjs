const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const context = {};
vm.runInNewContext(fs.readFileSync(require.resolve("../web/script-review.js"), "utf8"), context);
const replace = context.replaceReviewedLine;
const script = "# Main\n🌙\nRest.\n\n[pause 2]\n  Rest. \t\nStay.\n";
const first = {line: 6, original: "Rest.", replacement: "Let go."};
const second = {line: 7, original: "Stay.", replacement: "Stay here."};

test("accept targets one occurrence and undo preserves other decisions and spacing", () => {
  const updated = replace(script, first);
  assert.equal(updated, "# Main\n🌙\nRest.\n\n[pause 2]\n  Let go. \t\nStay.\n");
  const both = replace(updated, second);
  assert.equal(replace(both, first, true), replace(script, second));
  assert.equal(replace(replace(both, second, true), first, true), script);
});

test("outdated edits, missing lines and line breaks cannot move another suggestion", () => {
  assert.equal(replace(script, first, true), null);
  assert.equal(replace(script, {...first, line: 42}), null);
  assert.equal(replace(script, {...first, line: 5}), null);
  assert.equal(replace(script, {...first, replacement: "Two\nlines"}), null);
  assert.equal(replace(script, {...first, replacement: "  "}), null);
  assert.equal(replace(script, {...first, replacement: "$&"}), script.replace("  Rest.", "  $$&"));
});
