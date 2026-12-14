// All decisions preserve physical line numbers, including blank lines and tags.
function replaceReviewedLine(script, item, undo) {
  const lines = script.split("\n");
  const index = item.line - 1;
  const before = undo ? item.replacement : item.original;
  const after = undo ? item.original : item.replacement;
  const raw = lines[index];
  if (!before || raw?.trim() !== before || !after?.trim() || /[\r\n]/.test(after)) return null;
  lines[index] = raw.replace(before, () => after);
  return lines.join("\n");
}

function createScriptReview({ snapshot, run, cancel, apply }) {
  const field = name => document.getElementById("quality-" + name);
  const dialog = field("dialog");
  const list = field("list");
  const close = field("close");
  const again = field("again");
  const labels = {
    repetition: "Repetition", transition: "Transition", contradiction: "Contradiction",
    continuity: "Imagery or perspective", phrasing: "Spoken phrasing", pacing: "Pacing", ending: "Ending",
  };
  let review;
  let options;
  let running = false;

  function status(message, error = false) {
    field("status").textContent = message;
    field("status").classList.toggle("err", error);
  }

  function busy(value) {
    running = value;
    close.textContent = value ? "Cancel" : "Close";
    field("spinner").hidden = !value;
    again.hidden = value;
    for (const button of list.querySelectorAll("button")) button.disabled = value;
  }

  function summary() {
    const { entries, skipped } = review;
    const accepted = entries.filter(entry => entry.decision === "Accepted").length;
    const rejected = entries.filter(entry => entry.decision === "Rejected").length;
    const counts = (entries.length - accepted - rejected) + " pending · " +
      accepted + " accepted · " + rejected + " rejected";
    status(entries.length ? counts + (skipped ? " · " + skipped + " invalid or duplicate skipped" : "")
      : "The model found no changes to suggest.");
  }

  function showContext(entry) {
    const line = entry.item.line;
    const start = Math.max(0, line - 4);
    entry.card.querySelector("pre").textContent = review.script.split("\n").slice(start, line + 3)
      .map((text, i) => (start + i + 1 === line ? "› " : "  ") + (start + i + 1) + "  " + text).join("\n");
  }

  function decide(entry, decision) {
    if (snapshot().script !== review.script) return status("The script changed. Review it again.", true);
    if (decision === "Accepted" || entry.decision === "Accepted") {
      const text = replaceReviewedLine(review.script, entry.item, !decision);
      if (text === null) return status("The line no longer matches. Review the script again.", true);
      review.script = text;
      apply(text, review.before);
      for (const row of review.entries) {
        if (!row.card.querySelector("pre").hidden) showContext(row);
      }
    }
    entry.decision = decision;
    const card = entry.card;
    card.classList.toggle("accepted", decision === "Accepted");
    card.querySelector(".decision").textContent = decision;
    card.querySelector(".actions").hidden = !!decision;
    card.querySelector(".undo").hidden = !decision;
    card.querySelector(decision ? ".undo" : ".accept").focus({preventScroll: true});
    summary();
  }

  function createEntry(item) {
    const card = field("item").content.firstElementChild.cloneNode(true);
    const entry = {item, card, decision: ""};
    const get = selector => card.querySelector(selector);
    get("h3").textContent = "Line " + item.line + " · " + labels[item.category];
    get(".reason").textContent = item.reason;
    get(".original").textContent = item.original;
    get(".replacement").textContent = item.replacement;
    get(".accept").onclick = () => decide(entry, "Accepted");
    get(".reject").onclick = () => decide(entry, "Rejected");
    get(".undo").onclick = () => decide(entry, "");
    get(".regenerate").onclick = () => request(entry);
    get(".context").onclick = () => {
      const context = get("pre");
      context.hidden = !context.hidden;
      get(".context").textContent = context.hidden ? "Show context" : "Hide context";
      get(".context").setAttribute("aria-expanded", String(!context.hidden));
      if (!context.hidden) showContext(entry);
    };
    return entry;
  }

  function request(entry) {
    const before = snapshot();
    if (entry && before.script !== review.script) return status("The script changed. Review it again.", true);
    busy(true);
    status("Starting the local model…");
    run({...options, script: before.script, regenerate: entry?.item}, {
      onStatus(data) { if (data.stage) status(data.stage); },
      onFailure(message) {
        busy(false);
        status(message, true);
      },
      onDone({suggestions, skipped}) {
        busy(false);
        if (snapshot().script !== before.script) return status("The script changed. Review it again.", true);
        if (entry) {
          entry.item = suggestions[0];
          entry.card.querySelector(".replacement").textContent = entry.item.replacement;
          entry.card.querySelector(".regenerate").focus({preventScroll: true});
        } else {
          review = {before, script: before.script, key: JSON.stringify(options),
            entries: suggestions.map(createEntry), skipped};
          list.replaceChildren(...review.entries.map(row => row.card));
          list.scrollTop = 0;
        }
        summary();
      },
    });
  }

  again.onclick = () => request();
  close.onclick = () => running ? cancel() : dialog.close();
  dialog.oncancel = event => {
    if (running) {
      event.preventDefault();
      cancel();
    }
  };
  return function open(context, settings) {
    options = settings;
    field("context").textContent = context;
    const current = snapshot();
    if (review && (review.script !== current.script || review.before.original !== current.original ||
        review.before.stem !== current.stem || review.key !== JSON.stringify(options))) {
      review = null;
      list.replaceChildren();
    }
    dialog.showModal();
    if (review) summary();
    else request();
  };
}
