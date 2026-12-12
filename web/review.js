// The review always refers to a particular render, independent of editor changes.
function createSpeechReview({ mix, sample, submit, notify }) {
  const byId = id => document.getElementById(id);
  const panel = byId("audio-review");
  const open = byId("open-review");
  const filter = byId("review-filter");
  const retry = byId("retry-flagged");
  const save = byId("export-review");
  const list = byId("review-lines");
  const player = new Audio();
  let active;
  let id;
  let lines = [];

  function node(tag, className, text) {
    const element = document.createElement(tag);
    element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  function button(text, label, action, className = "btn") {
    const element = node("button", className, text);
    element.type = "button";
    element.setAttribute("aria-label", label);
    element.addEventListener("click", action);
    return element;
  }

  function stop() {
    player.pause();
    if (active) active.textContent = "▶ Listen";
    active = null;
  }

  function listen(take, control) {
    const playing = active === control;
    stop();
    if (playing) return;
    mix.pause();
    sample.pause();
    active = control;
    control.textContent = "■ Stop";
    player.src = take.audio_url;
    player.play().catch(err => {
      if (err.name !== "AbortError") {
        stop();
        notify("Cannot play this clip. Try rendering again.", "error");
      }
    });
  }

  player.addEventListener("ended", stop);
  mix.addEventListener("play", stop);
  sample.addEventListener("play", stop);
  open.addEventListener("click", () => panel.scrollIntoView({block: "start"}));
  byId("back-to-mix").addEventListener("click", () => mix.scrollIntoView({block: "center"}));

  const flagged = line => line.selected.issues.length > 0;
  const changed = line => line.selected.take !== line.exported;

  function takeRow(line, take, i) {
    const label = i === 0 ? "Original" : "Take " + (i + 1);
    const row = node("div", "take");
    const play = button("▶ Listen", `Listen to ${label}, line ${take.line_no}`, () => listen(take, play));
    const choice = node("label", "check");
    const radio = node("input");
    radio.type = "radio";
    radio.name = "take-" + line.index;
    radio.checked = take === line.selected;
    radio.addEventListener("change", () => {
      line.selected = take;
      refresh();
    });
    choice.append(radio, label);
    const detail = node("div", "take-detail");
    const issues = take.issues.join(" · ");
    const status = issues || (take.transcript === null ? "Audio checked" : "Words match");
    detail.append(node("span", issues ? "warn" : "passed", status));
    if (take.transcript !== null && issues) {
      detail.append(node("p", "hint", take.transcript ? "Heard “" + take.transcript + "”" : "No transcript"));
    }
    const duration = node("small", "", take.final_duration_s.toFixed(1) + " s");
    row.append(choice, play, duration, detail);
    return row;
  }

  function renderLine(line) {
    const first = line.takes[0];
    const row = node("article", "review-line");
    const header = node("div", "row");
    const secs = Math.floor(line.start);
    const time = Math.floor(secs / 60) + ":" + String(secs % 60).padStart(2, "0");
    const jump = button(time, "Play mix from line " + first.line_no, () => {
      stop();
      mix.currentTime = line.start;
      mix.play().catch(() => notify("Could not start playback.", "error"));
      mix.scrollIntoView({block: "center"});
    }, "text-btn timecode");
    const text = node("div", "grow");
    text.append(node("small", "", `Line ${first.line_no} · ${first.voice} · ${first.speed}×`),
                node("p", "", first.text));
    const redo = button("Regenerate", "Regenerate line " + first.line_no, () => {
      submit(id, {action: "retake", lines: [line.index]});
    });
    header.append(jump, text, redo);
    row.append(header, ...line.takes.map((take, i) => takeRow(line, take, i)));
    line.element = row;
    return row;
  }

  function refresh() {
    const total = lines.length;
    const count = lines.filter(flagged).length;
    const changes = lines.filter(changed).length;
    const summary = `${count} of ${total} flagged`;
    byId("review-count").textContent = summary;
    open.textContent = "Review speech · " + summary;
    retry.disabled = !count;
    save.disabled = !changes;
    byId("review-selection").textContent = changes
      ? `${changes} replacement${changes === 1 ? "" : "s"} selected`
      : "Selections match the current mix";
    if (!count) filter.checked = false;
    filter.disabled = !count;
    for (const line of lines) {
      line.element.hidden = filter.checked && !flagged(line);
    }
  }

  filter.addEventListener("change", refresh);
  retry.addEventListener("click", () => submit(id, {
    action: "retake", lines: lines.filter(flagged).map(line => line.index)
  }));
  save.addEventListener("click", () => submit(id, {
    action: "export",
    takes: Object.fromEntries(lines.filter(line => line.selected.take).map(line => [line.index, line.selected.take]))
  }));

  function load(result) {
    stop();
    const review = result.review;
    panel.classList.toggle("hidden", !review);
    open.classList.toggle("hidden", !review);
    if (!review) {
      lines = [];
      list.replaceChildren();
      return;
    }
    byId("review-warning").textContent = review.warning || "";
    if (result.filename) {
      byId("review-source").textContent = result.filename + " · Retakes use this render’s script and settings. Editor changes apply to a new render.";
    }
    if (review.id !== id) {
      id = review.id;
      filter.checked = false;
      lines = review.lines.map(take => ({
        index: take.chunk_index, start: take.start_s, takes: [take], selected: take, exported: take.take,
      }));
      list.replaceChildren(...lines.map(renderLine));
    } else {
      for (const take of review.lines) {
        const line = lines[take.chunk_index - 1];
        if (result.filename) {
          line.start = take.start_s;
          line.exported = take.take;
        } else {
          line.takes.push(take);
        }
        const previous = line.element;
        previous.replaceWith(renderLine(line));
      }
    }
    refresh();
  }

  return {
    load,
    lock(busy) {
      byId("review-actions").disabled = busy;
      if (busy) stop();
    },
  };
}
