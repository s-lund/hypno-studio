const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const ui = {};
for (const name of ["rescripting", "templates"]) {
  vm.runInNewContext(fs.readFileSync(require.resolve("../web/" + name + ".js"), "utf8"), ui);
}

test("the built-in meeting prompt and a new template round-trip through the editor", () => {
  const example = fs.readFileSync(require.resolve("../examples/meeting_pause.md"), "utf8").replace(/\r\n/g, "\n").trimEnd();
  const data = ui.parseRescriptingPrompt(example);
  assert.equal(data.feeling, "embarrassment");
  assert.equal(data.recall, 6);
  assert.equal(ui.rescriptingPrompt(data, data.title), example);
  const starter = ui.briefStarterTemplate("test", "rescripting");
  assert.equal(ui.parseRescriptingPrompt(starter).title, "# Session Brief: Test");
  assert.match(ui.briefOptionLabel({filename: "test.md", style: "rescripting"}), /Rescripting/);
  assert.match(ui.savedPromptOptionLabel({name: "Test", style: "rescripting"}), /Rescripting/);
  assert.equal(ui.parseRescriptingPrompt("ordinary text"), null);
  assert.equal(ui.parseRescriptingPrompt("Recall pause: 11"), null);
  assert.equal(ui.parseRescriptingPrompt("Event: one\nEvent: two"), null);
});

test("manual timing and punctuation in an imagined response survive a save", () => {
  const source = {feeling: "urgency", first: 'I say, "One thing: take time."', recall: "2", settle: "10"};
  const data = ui.parseRescriptingPrompt(ui.rescriptingPrompt(source));
  assert.equal(data.event, "");
  assert.equal(data.then, "");
  assert.equal(data.first, source.first);
  assert.equal(Number(data.recall), 2);
  assert.equal(Number(data.settle), 10);
});

test("player uses rendered positions and hides the controls for ordinary mixes", () => {
  const nodes = {};
  function node(id) {
    return nodes[id] ??= {querySelectorAll: () => [], addEventListener() {},
      classList: {toggle(name, value) {this[name] = value;}}};
  }
  ui.document = {getElementById: node, querySelector: node};
  const events = {};
  const player = {paused: true, addEventListener(name, callback) {events[name] = callback;},
    async play() {this.paused = false; events.play();}, pause() {this.paused = true; events.pause();}};
  const form = ui.createRescripting({audioPlayer: player}, assert.fail);
  form.playback({imagine: 20.25, return: 61.5});
  node("rs-skip").onclick();
  assert.equal(player.currentTime, 20.25);
  node("rs-wait").onclick();
  assert.equal(player.paused, true);
  assert.equal(node("rs-wait").textContent, "Continue");
  node("rs-return").onclick();
  assert.equal(player.currentTime, 61.5);
  assert.equal(player.paused, false);
  form.playback({});
  assert.equal(node("rs-playback").classList.hidden, true);
});
