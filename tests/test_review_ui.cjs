const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const context = {};
vm.runInNewContext(fs.readFileSync(require.resolve("../web/review.js"), "utf8"), context);
const { compareTranscriptWords, formatReviewSummary } = context;
const plain = (v) => JSON.parse(JSON.stringify(v));

test("compareTranscriptWords matches contractions, numbers, compounds, and spelling", () => {
  const res1 = plain(compareTranscriptWords(
    "You're safe, count to five and drift into an alright calm.",
    "You are safe, count to 5 and drift in to an all right calm."
  ));
  assert.equal(res1.matched, true);
  assert.deepEqual(res1.missingWords, []);
  assert.equal(res1.heardParts.some((p) => p.changed), false);

  const res2 = plain(compareTranscriptWords("On the third breath, visualise grey clouds.", "On the 3rd breath, visualize gray clouds."));
  assert.equal(res2.matched, true);
});

test("compareTranscriptWords highlights substitutions, omissions, and insertions", () => {
  const sub = plain(compareTranscriptWords("Watch the clouds drift by.", "Watch the plows drift by."));
  assert.equal(sub.matched, false);
  assert.deepEqual(sub.missingWords, ["clouds"]);
  assert.deepEqual(
    sub.heardParts.filter((p) => p.changed).map((p) => p.text),
    ["plows"]
  );

  const omit = plain(compareTranscriptWords("Take a slow gentle breath.", "Take a slow breath."));
  assert.equal(omit.matched, false);
  assert.deepEqual(omit.missingWords, ["gentle"]);
  assert.deepEqual(omit.heardParts.filter((p) => p.changed), []);

  const extra = plain(compareTranscriptWords("Breathe in.", "Breathe in in."));
  assert.equal(extra.matched, false);
  assert.deepEqual(extra.missingWords, []);
  assert.equal(extra.heardParts.filter((p) => p.changed).length, 1);
});

test("formatReviewSummary formats flagged, approved, and clear states", () => {
  assert.deepEqual(plain(formatReviewSummary({ total: 12, flagged: 3, dismissed: 0 })), {
    hasFlags: true,
    buttonLabel: "Review speech · 3 of 12 flagged ↓",
    badgeLabel: "3 of 12 flagged",
  });
  assert.deepEqual(plain(formatReviewSummary({ total: 12, flagged: 2, dismissed: 1 })), {
    hasFlags: true,
    buttonLabel: "Review speech · 2 of 12 flagged ↓",
    badgeLabel: "2 of 12 flagged · 1 approved",
  });
  assert.deepEqual(plain(formatReviewSummary({ total: 12, flagged: 0, dismissed: 2 })), {
    hasFlags: false,
    buttonLabel: "Review speech · All 12 clear (2 approved) ↓",
    badgeLabel: "All 12 clear · 2 approved",
  });
  assert.deepEqual(plain(formatReviewSummary({ total: 12, flagged: 0, dismissed: 0 })), {
    hasFlags: false,
    buttonLabel: "Review speech · All 12 clear ↓",
    badgeLabel: "All 12 clear",
  });
});
