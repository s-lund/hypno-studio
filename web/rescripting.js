// The same human-readable prompt travels through the library, script sidecar and CLI.
const rescriptingFields = {
  event: "Event", feeling: "Feeling", need: "Need", first: "First", then: "Then",
  recall: "Recall pause", settle: "Settling pause",
};

function rescriptingPrompt(values, title = "") {
  const data = {recall: 6, settle: 8, ...values};
  const lines = Object.entries(rescriptingFields).map(([field, label]) =>
    (label + ": " + (data[field] ?? "")).trimEnd());
  return (title ? title + "\n" : "") + "Session style: rescripting\n\n" + lines.join("\n");
}

function parseRescriptingPrompt(text) {
  const data = {title: ""};
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line || /^session style:\s*(imagery )?rescripting$/i.test(line)) continue;
    if (line.startsWith("#")) {
      data.title = [data.title, line].filter(Boolean).join("\n");
      continue;
    }
    const entry = Object.entries(rescriptingFields).find(([, label]) =>
      line.toLowerCase().startsWith(label.toLowerCase() + ":"));
    if (!entry || entry[0] in data) return null;
    const value = line.slice(line.indexOf(":") + 1).trim();
    const seconds = ["recall", "settle"].includes(entry[0]);
    if (seconds && !/^(?:[1-9]|10)$/.test(value)) return null;
    data[entry[0]] = seconds ? Number(value) : value;
  }
  return {recall: 6, settle: 8, ...data};
}

function createRescripting(els, notify) {
  const get = name => document.getElementById("rs-" + name);
  const form = document.getElementById("rescripting");
  const source = els.promptInput;
  const fields = Object.fromEntries(Object.keys(rescriptingFields).map(key => [key, get(key)]));
  const presets = get("pace").querySelectorAll("button");
  const role = document.getElementById("prompt-role-hint");
  const originalRole = role.innerHTML;
  const systemRole = document.querySelector(".sysprompt-role");
  const originalSystemRole = systemRole.textContent;
  const marker = /^# main - rescripting \(recall (?:[1-9]|10)s, settle (?:[1-9]|10)s\)$/m;
  let title = "", lastText, active = false;
  const read = () => Object.fromEntries(Object.entries(fields).map(([key, field]) => [key, field.value.trim()]));

  function display() {
    const {event, feeling, recall, settle} = read();
    const cue = [];
    if (event) cue.push("If you like, think of " + event + (/[.!?"”]$/.test(event) ? "" : "."));
    if (feeling) cue.push((event ? "Or just let" : "If you like, let") + " the " +
      (/\s/.test(feeling) ? "words" : "word") + " “" + feeling.replace(/\.+$/, "") + "” be enough.");
    get("cue").textContent = cue.length ? cue.join(" ") : "A short label like “that moment” is enough.";
    get("recall-out").textContent = recall + " s";
    get("settle-out").textContent = settle + " s";
    for (const button of presets) {
      button.setAttribute("aria-pressed", String(button.dataset.pace === recall + "," + settle));
    }
  }

  function changed() {
    display();
    lastText = source.value = rescriptingPrompt(read(), title);
    source.dispatchEvent(new Event("input", {bubbles: true}));
  }
  form.addEventListener("input", changed);
  for (const button of presets) button.onclick = () => {
    [fields.recall.value, fields.settle.value] = button.dataset.pace.split(",");
    changed();
  };

  function sync(selected) {
    const enabled = selected === "rescripting";
    if (active === enabled && (!enabled || source.value === lastText)) return;
    active = enabled;
    lastText = source.value;
    const data = enabled && parseRescriptingPrompt(lastText);
    form.classList.toggle("hidden", !data);
    source.classList.toggle("hidden", Boolean(data));
    document.getElementById("length-format").classList.toggle("hidden", enabled);
    els.develop.textContent = enabled ? "Develop response" : "Develop prompt";
    systemRole.textContent = enabled ? "Edits the imagined actions. Studio supplies the timing and return." : originalSystemRole;
    if (!enabled) {
      role.innerHTML = originalRole;
      return;
    }
    role.textContent = data
      ? "For everyday experiences. Keep imagination separate from what happened. Work with a qualified clinician for trauma or flashbacks."
      : "This text does not match the Rescripting fields. Load meeting_pause.md for an example or correct the field labels.";
    if (!data) return;
    title = data.title;
    for (const [key, field] of Object.entries(fields)) field.value = data[key] ?? "";
    if (!lastText.trim()) lastText = source.value = rescriptingPrompt(read(), title);
    display();
  }

  function validate(develop, main) {
    if (!active || form.classList.contains("hidden") || (!main && !develop)) return true;
    const {event, feeling, need, first} = read();
    if (!event && !feeling) {
      fields.event.focus();
      notify("Enter a familiar event, a feeling or both.", "error");
      return false;
    }
    if (!first && !(develop && need)) {
      fields.first.focus();
      notify(develop ? "Enter a need or imagined action first." : "Describe the response you would like to imagine.", "error");
      return false;
    }
    return true;
  }

  function timing(script) {
    const {recall, settle} = read();
    return script.replace(marker, "# main - rescripting (recall " + recall + "s, settle " + settle + "s)");
  }

  const player = els.audioPlayer;
  const wait = get("wait");
  function showWait() { wait.textContent = player.paused ? "Continue" : "More time"; }
  function play() { player.play().catch(err => notify(err.message, "error")); }
  wait.onclick = () => player.paused ? play() : player.pause();
  player.addEventListener("play", showWait);
  player.addEventListener("pause", showWait);
  function playback(times) {
    get("playback").classList.toggle("hidden", !Number.isFinite(times?.return));
    if (!Number.isFinite(times?.return)) return;
    showWait();
    get("skip").hidden = !Number.isFinite(times.imagine);
    get("skip").onclick = () => { player.currentTime = times.imagine; play(); };
    get("return").onclick = () => { player.currentTime = times.return; play(); };
  }
  return {sync, validate, timing, playback, focus: () => fields.first.focus(),
    updateApply(busy) { get("apply").disabled = busy || !marker.test(els.scriptInput.value); }};
}
