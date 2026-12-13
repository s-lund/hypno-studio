// Drafts stay separate from the editors (and any open audio review) until accepted.
function createWritingDialog({ run, cancel, accept }) {
  const field = name => document.getElementById("writing-" + name);
  const dialog = field("dialog");
  const source = field("source");
  const directions = field("directions");
  const draft = field("draft");
  const close = field("close");
  const use = field("use");
  const start = field("start");
  let session;
  let result;
  let running = false;

  function status(message, error = false) {
    field("status").textContent = message;
    field("status").classList.toggle("err", error);
  }

  function updateCount() {
    const words = draft.value.match(/\S+/g)?.length || 0;
    field("count").textContent = words ? words + " words" : "";
    use.disabled = !words;
  }

  function controls(busy) {
    running = busy;
    source.disabled = busy || !!result || session.sources.length === 1;
    directions.disabled = busy;
    start.disabled = busy;
    start.textContent = busy ? "Writing…" : result ? "Try again" : "Create draft";
    start.classList.toggle("primary", !result);
    close.textContent = busy ? "Cancel" : result ? "Discard" : "Close";
    use.classList.toggle("hidden", busy || !result);
    draft.readOnly = busy || !result;
    updateCount();
  }

  function showSource() {
    const selected = session.sources[source.selectedIndex];
    field("original").value = selected.script || selected.original.prompt;
    field("original").scrollTop = 0;
    field("context").textContent = session.context + " · " +
      (selected.script ? "Keep the script’s length unless directed otherwise" : session.length);
    directions.placeholder = session.develop
      ? "Give the scene a rainy evening setting. Build toward one moment of stillness."
      : selected.script
        ? "Keep the opening. Replace the countdown with a slower, quieter ending."
        : "Take a different approach. Use sounds instead of visual imagery.";
    status(session.develop ? "Your notes stay in place until you use the draft."
      : selected.script ? "Edit the script directly. The original prompt won’t be sent."
        : "Write a fresh script from this prompt. The previous script won’t be sent.");
  }

  source.addEventListener("change", showSource);
  draft.addEventListener("input", updateCount);
  close.addEventListener("click", () => running ? cancel() : dialog.close());
  dialog.addEventListener("cancel", event => {
    if (running) {
      event.preventDefault();
      cancel();
    }
  });
  use.addEventListener("click", () => {
    dialog.close();
    accept(session.develop, draft.value, session.sources[source.selectedIndex].original,
      draft.value === result.script ? result.lint : null);
  });

  start.addEventListener("click", () => {
    const changes = directions.value.trim();
    if (!session.develop && !changes) {
      status("Describe what you’d like to change first.", true);
      directions.focus();
      return;
    }
    const selected = session.sources[source.selectedIndex];
    const previous = draft.value;
    draft.value = "";
    controls(true);
    status("Starting the local model…");
    const replace = text => {
      draft.value = text;
      draft.scrollTop = draft.scrollHeight;
    };
    run(session.develop, selected, changes, {
      onStatus(data) { if (data.stage) status(data.stage); },
      onToken(piece) { replace(draft.value + piece); },
      onResetStream() { replace(""); },
      onReplaceStream: replace,
      onFailure(message) {
        draft.value = previous;
        controls(false);
        status(message, true);
      },
      onDone(data) {
        result = data;
        draft.value = session.develop ? data.prompt : data.script;
        draft.scrollTop = 0;
        controls(false);
        status("Edit this draft or try again from the same source with new directions.");
      },
    });
  });

  return function open(options) {
    session = options;
    result = null;
    field("title").textContent = session.develop ? "Develop prompt" : "Revise script";
    field("label").textContent = session.develop ? "Which direction should it take? (optional)" : "What should change?";
    use.textContent = session.develop ? "Use prompt" : "Use script";
    source.replaceChildren(...session.sources.map(item => new Option(item.label)));
    directions.value = draft.value = "";
    showSource();
    controls(false);
    dialog.showModal();
    directions.focus();
  };
}
