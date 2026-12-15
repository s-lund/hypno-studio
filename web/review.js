// Pure helpers (also loaded in Node tests via vm).
const REVIEW_CONTRACTIONS = {
  "i'm": "i am", "you're": "you are", "we're": "we are", "they're": "they are",
  "isn't": "is not", "aren't": "are not", "wasn't": "was not", "weren't": "were not",
  "don't": "do not", "doesn't": "does not", "didn't": "did not", "can't": "can not",
  "cannot": "can not", "won't": "will not", "wouldn't": "would not", "couldn't": "could not",
  "shouldn't": "should not", "mustn't": "must not", "haven't": "have not", "hasn't": "has not",
  "hadn't": "had not", "i'll": "i will", "you'll": "you will", "we'll": "we will",
  "they'll": "they will", "it'll": "it will", "that'll": "that will", "he'll": "he will",
  "she'll": "she will", "i've": "i have", "you've": "you have", "we've": "we have",
  "they've": "they have", "could've": "could have", "would've": "would have",
  "should've": "should have", "let's": "let us", "it's": "it is", "that's": "that is",
  "there's": "there is", "here's": "here is", "what's": "what is", "who's": "who is",
  "he's": "he is", "she's": "she is",
};

const REVIEW_SPELLING = {
  ok: "okay", alright: "allright", grey: "gray", towards: "toward",
  forwards: "forward", backwards: "backward", upwards: "upward", downwards: "downward",
  inwards: "inward", outwards: "outward", dreamt: "dreamed", leant: "leaned",
  colour: "color", colours: "colors", centre: "center", favour: "favor",
  favourite: "favorite", realise: "realize", realised: "realized", realising: "realizing",
  recognise: "recognize", recognised: "recognized", emphasise: "emphasize",
  visualise: "visualize", visualising: "visualizing", hypnotise: "hypnotize",
  hypnotised: "hypnotized", theatre: "theater",
};

const REVIEW_ONES = [
  "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
  "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
  "seventeen", "eighteen", "nineteen",
];
const REVIEW_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"];
const REVIEW_ORDINALS = {
  1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth",
  6: "sixth", 7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth",
  11: "eleventh", 12: "twelfth", 13: "thirteenth", 14: "fourteenth", 15: "fifteenth",
  16: "sixteenth", 17: "seventeenth", 18: "eighteenth", 19: "nineteenth", 20: "twentieth",
};

function reviewNumberWords(n) {
  if (n < 20) return [REVIEW_ONES[n]];
  if (n < 100) {
    const tens = Math.floor(n / 10);
    const rem = n % 10;
    return rem === 0 ? [REVIEW_TENS[tens]] : [REVIEW_TENS[tens], REVIEW_ONES[rem]];
  }
  if (n < 1000) {
    const hundreds = Math.floor(n / 100);
    const rem = n % 100;
    return rem === 0
      ? [REVIEW_ONES[hundreds], "hundred"]
      : [REVIEW_ONES[hundreds], "hundred", ...reviewNumberWords(rem)];
  }
  return [String(n)];
}

function reviewTokenKeys(rawWord) {
  const cleaned = rawWord.toLowerCase().replace(/[’‘]/g, "'");
  const expanded = cleaned.replace(/[a-z]+(?:'[a-z]+)?/g, m => REVIEW_CONTRACTIONS[m] || m).replace(/'/g, "");
  const parts = expanded.match(/[a-z0-9]+/g) || [];
  const keys = [];
  for (const part of parts) {
    if (/^\d+$/.test(part)) {
      const val = Number(part);
      if (val >= 0 && val <= 999) {
        keys.push(...reviewNumberWords(val));
      } else {
        keys.push(part);
      }
      continue;
    }
    const ord = part.match(/^(\d+)(?:st|nd|rd|th)$/);
    if (ord && REVIEW_ORDINALS[Number(ord[1])]) {
      keys.push(REVIEW_ORDINALS[Number(ord[1])]);
      continue;
    }
    keys.push(REVIEW_SPELLING[part] || part);
  }
  return keys;
}

function compareTranscriptWords(expected, heard) {
  const toEntries = text => {
    const words = String(text || "").trim().split(/\s+/).filter(Boolean);
    const entries = [];
    words.forEach((raw, wordIndex) => {
      const keys = reviewTokenKeys(raw);
      keys.forEach((key, subIndex) => {
        entries.push({ key, raw, wordIndex, subIndex, subCount: keys.length });
      });
    });
    return { words, entries };
  };

  const exp = toEntries(expected);
  const act = toEntries(heard);
  const m = exp.entries.length;
  const n = act.entries.length;

  // DP LCS on normalized sub-tokens.
  const dp = Array.from({ length: m + 1 }, () => new Uint16Array(n + 1));
  for (let i = m - 1; i >= 0; i--) {
    for (let j = n - 1; j >= 0; j--) {
      if (exp.entries[i].key === act.entries[j].key) {
        dp[i][j] = dp[i + 1][j + 1] + 1;
      } else {
        dp[i][j] = dp[i + 1][j] >= dp[i][j + 1] ? dp[i + 1][j] : dp[i][j + 1];
      }
    }
  }

  const matchedExp = new Array(m).fill(false);
  const matchedAct = new Array(n).fill(false);
  let i = 0;
  let j = 0;
  while (i < m && j < n) {
    if (exp.entries[i].key === act.entries[j].key) {
      matchedExp[i] = true;
      matchedAct[j] = true;
      i++;
      j++;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      i++;
    } else {
      j++;
    }
  }

  // Mark compound boundary splits/merges (e.g. "in to" vs "into") as matched.
  const markCompounds = () => {
    let ei = 0;
    let ai = 0;
    while (ei < m && ai < n) {
      if (matchedExp[ei]) { ei++; continue; }
      if (matchedAct[ai]) { ai++; continue; }
      let eEnd = ei;
      while (eEnd < m && !matchedExp[eEnd]) eEnd++;
      let aEnd = ai;
      while (aEnd < n && !matchedAct[aEnd]) aEnd++;
      const eJoined = exp.entries.slice(ei, eEnd).map(x => x.key).join("");
      const aJoined = act.entries.slice(ai, aEnd).map(x => x.key).join("");
      if (eJoined && eJoined === aJoined) {
        for (let k = ei; k < eEnd; k++) matchedExp[k] = true;
        for (let k = ai; k < aEnd; k++) matchedAct[k] = true;
      }
      ei = eEnd;
      ai = aEnd;
    }
  };
  markCompounds();

  const heardWordChanged = new Array(act.words.length).fill(false);
  act.entries.forEach((entry, idx) => {
    if (!matchedAct[idx]) heardWordChanged[entry.wordIndex] = true;
  });
  const expWordMissing = new Array(exp.words.length).fill(false);
  exp.entries.forEach((entry, idx) => {
    if (!matchedExp[idx]) expWordMissing[entry.wordIndex] = true;
  });

  const heardParts = act.words.map((word, idx) => ({ text: word, changed: heardWordChanged[idx] }));
  const missingWords = exp.words.filter((_, idx) => expWordMissing[idx]);
  return {
    matched: !heardParts.some(p => p.changed) && missingWords.length === 0,
    heardParts,
    missingWords,
  };
}

function formatReviewSummary({ total, flagged, dismissed = 0 }) {
  if (flagged > 0) {
    return {
      hasFlags: true,
      buttonLabel: `Review speech · ${flagged} of ${total} flagged ↓`,
      badgeLabel: dismissed > 0
        ? `${flagged} of ${total} flagged · ${dismissed} approved`
        : `${flagged} of ${total} flagged`,
    };
  }
  return {
    hasFlags: false,
    buttonLabel: dismissed > 0
      ? `Review speech · All ${total} clear (${dismissed} approved) ↓`
      : `Review speech · All ${total} clear ↓`,
    badgeLabel: dismissed > 0
      ? `All ${total} clear · ${dismissed} approved`
      : `All ${total} clear`,
  };
}

// The review always refers to a particular render, independent of editor changes.
function createSpeechReview({ mix, sample, passage, layers, stopLayers, submit, saveChoice, saveDismissal, notify }) {
  const byId = id => document.getElementById(id);
  const panel = byId("audio-review");
  const open = byId("open-review");
  const filter = byId("review-filter");
  const nextFlaggedBtn = byId("play-next-flagged");
  const retry = byId("retry-flagged");
  const save = byId("export-review");
  const list = byId("review-lines");
  const player = new Audio();
  let active;
  let activeLineIndex = null;
  let id;
  let lines = [];
  let hasMix = false;
  const recentlyResolved = new Set();

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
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

  function listen(take, control, lineIndex) {
    const playing = active === control;
    stop();
    if (playing) return;
    mix.pause();
    sample.pause();
    passage.pause();
    stopLayers?.();
    active = control;
    activeLineIndex = lineIndex;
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
  passage.addEventListener("play", stop);
  layers?.addEventListener("play", stop);

  const isDismissed = (line, take) => Boolean(take && !take.problem && line.dismissed.has(take.take));
  const takeFlagged = (line, take) => Boolean(take.problem || (take.issues.length > 0 && !isDismissed(line, take)));
  const flagged = line => takeFlagged(line, line.selected);
  const lineApproved = line => Boolean(!line.selected.problem && line.selected.issues.length > 0 && isDismissed(line, line.selected));
  const changed = line => line.selected.take !== line.exported;

  open.addEventListener("click", () => {
    if (lines.some(flagged) && !filter.checked) {
      filter.checked = true;
      recentlyResolved.clear();
      refresh();
    }
    panel.scrollIntoView({ behavior: "smooth", block: "start" });
  });
  byId("back-to-mix").addEventListener("click", () => mix.scrollIntoView({ behavior: "smooth", block: "center" }));

  function renderWordDiff(expectedText, transcript, dismissed) {
    const wrap = node("p", "hint transcript-diff" + (dismissed ? " is-muted" : ""));
    if (!transcript) {
      wrap.textContent = "No speech recognized by Whisper";
      return wrap;
    }
    const diff = compareTranscriptWords(expectedText, transcript);
    wrap.append(node("span", "diff-label", "Heard: "));
    diff.heardParts.forEach((part, idx) => {
      if (idx > 0) wrap.append(" ");
      if (part.changed) {
        wrap.append(node("mark", "diff-heard", part.text));
      } else {
        wrap.append(part.text);
      }
    });
    if (diff.missingWords.length > 0) {
      wrap.append(node("span", "diff-sep", " · Missing: "));
      wrap.append(node("del", "diff-missing", diff.missingWords.join(" ")));
    }
    return wrap;
  }

  async function toggleDismissal(line, take, nextDismissed) {
    const had = line.dismissed.has(take.take);
    if (nextDismissed) {
      line.dismissed.add(take.take);
      if (filter.checked && take === line.selected) recentlyResolved.add(line.index);
    } else {
      line.dismissed.delete(take.take);
      recentlyResolved.delete(line.index);
    }
    line.element.replaceWith(renderLine(line));
    refresh();
    byId("review-selection").textContent = nextDismissed ? "Saving approval…" : "Restoring flag…";
    try {
      await saveDismissal(id, line.index, take.take, nextDismissed);
    } catch (err) {
      if (had) {
        line.dismissed.add(take.take);
      } else {
        line.dismissed.delete(take.take);
      }
      recentlyResolved.delete(line.index);
      line.element.replaceWith(renderLine(line));
      notify("Flag status was not saved. " + err.message, "error");
    }
    refresh();
  }

  function takeRow(line, take, i) {
    const label = i === 0 ? "Original" : "Take " + (i + 1);
    const dismissed = isDismissed(line, take);
    const row = node("div", "take" + (dismissed ? " is-dismissed" : ""));
    const play = button("▶ Listen", `Listen to ${label}, line ${take.line_no}`, () => listen(take, play, line.index));
    const choice = node("label", "check");
    const radio = node("input");
    radio.type = "radio";
    radio.name = "take-" + line.index;
    radio.checked = take === line.selected;
    radio.disabled = play.disabled = Boolean(take.problem);
    if (take === line.selected) line.selectedPlayButton = play;
    radio.addEventListener("change", async () => {
      const previous = line.selected;
      line.selected = take;
      line.selectedPlayButton = play;
      if (filter.checked && !flagged(line)) recentlyResolved.add(line.index);
      line.element.replaceWith(renderLine(line));
      refresh();
      byId("review-selection").textContent = "Saving selection…";
      try {
        await saveChoice(id, line.index, take.take);
      } catch (err) {
        line.selected = previous;
        line.element.replaceWith(renderLine(line));
        notify("Selection was not saved. " + err.message, "error");
      }
      refresh();
    });
    choice.append(radio, label);

    const detail = node("div", "take-detail");
    const statusLine = node("div", "take-status");
    const hasIssues = Boolean(take.problem) || take.issues.length > 0;
    if (take.problem) {
      statusLine.append(node("span", "err", take.problem));
    } else if (dismissed) {
      statusLine.append(node("span", "passed", "Approved"));
      statusLine.append(node("span", "dismissed-note", `(${take.issues.join(" · ")})`));
    } else if (take.issues.length > 0) {
      statusLine.append(node("span", "warn", take.issues.join(" · ")));
    } else {
      statusLine.append(node("span", "passed", take.transcript === null ? "Audio checked" : "Words match"));
    }
    if (hasMix && line.takes.length > 1 && take.take === line.exported) {
      statusLine.append(node("span", "take-tag in-mix", "In mix"));
    }
    if (take._isNew) {
      statusLine.append(node("span", "take-tag is-new", "New"));
    }
    detail.append(statusLine);

    const hasWordIssue = take.issues.some(msg => /word|speech/i.test(msg));
    if (take.transcript !== null && !take.problem && hasIssues && (hasWordIssue || !take.transcript)) {
      detail.append(renderWordDiff(line.takes[0].text, take.transcript, dismissed));
    }

    const duration = node("small", "", take.final_duration_s.toFixed(1) + " s");
    const actions = node("div", "take-actions");
    if (!take.problem && take.issues.length > 0 && saveDismissal) {
      if (dismissed) {
        const restore = button(
          "Restore flag",
          `Restore flag on ${label}, line ${take.line_no}`,
          () => toggleDismissal(line, take, false),
          "text-btn btn-restore"
        );
        restore.title = "Bring this flag back";
        actions.append(restore);
      } else {
        const approve = button(
          "Approve",
          `Approve ${label}, line ${take.line_no} and clear flag`,
          () => toggleDismissal(line, take, true),
          "btn btn-approve"
        );
        approve.title = "Clip sounds good — clear this flag";
        actions.append(approve);
      }
    }
    row.append(choice, play, duration, detail, actions);
    return row;
  }

  function renderLine(line) {
    const first = line.takes[0];
    const lineState = flagged(line)
      ? " is-flagged"
      : changed(line)
        ? " is-changed"
        : lineApproved(line)
          ? " is-approved"
          : "";
    const row = node("article", "review-line" + lineState);
    row.dataset.lineIndex = String(line.index);
    const header = node("div", "row");
    const secs = Math.floor(line.start);
    const time = Math.floor(secs / 60) + ":" + String(secs % 60).padStart(2, "0");
    const jump = button(time, "Play mix from line " + first.line_no, () => {
      stop();
      mix.currentTime = line.start;
      mix.play().catch(() => notify("Could not start playback.", "error"));
      mix.scrollIntoView({ behavior: "smooth", block: "center" });
    }, "text-btn timecode");
    jump.disabled = !hasMix;
    const text = node("div", "grow");
    text.append(node("small", "", `Line ${first.line_no} · ${first.voice} · ${first.speed}×`),
                node("p", "", first.text));
    const redo = button("Regenerate", "Regenerate line " + first.line_no, () => {
      submit(id, { action: "retake", lines: [line.index] });
    });
    header.append(jump, text, redo);
    line.selectedPlayButton = null;
    row.append(header, ...line.takes.map((take, i) => takeRow(line, take, i)));
    line.element = row;
    return row;
  }

  function refresh() {
    const total = lines.length;
    const flaggedLines = lines.filter(flagged);
    const count = flaggedLines.length;
    const approvedCount = lines.filter(lineApproved).length;
    const changes = lines.filter(changed).length;
    const missing = lines.filter(line => line.selected.problem);
    const summary = formatReviewSummary({ total, flagged: count, dismissed: approvedCount });

    const countEl = byId("review-count");
    countEl.textContent = summary.badgeLabel;
    countEl.classList.toggle("has-flags", summary.hasFlags);
    countEl.classList.toggle("all-clear", !summary.hasFlags);

    open.textContent = summary.buttonLabel;
    open.classList.toggle("has-flags", summary.hasFlags);
    open.title = summary.hasFlags
      ? "Jump to the speech review panel below to audition flagged lines, approve false positives, or regenerate takes"
      : "Jump to the speech review panel below to audition individual lines or record alternate takes";

    retry.disabled = !count;
    retry.textContent = count > 0 ? `Regenerate flagged (${count})` : "Regenerate flagged";
    if (nextFlaggedBtn) {
      nextFlaggedBtn.disabled = !count;
    }

    save.disabled = missing.length > 0 || (!changes && hasMix);
    byId("review-selection").textContent = missing.length
      ? "Choose another take or regenerate line " + missing.map(line => line.selected.line_no).join(", ")
      : changes
        ? `${changes} replacement${changes === 1 ? "" : "s"} selected · Saved locally`
        : hasMix ? "Selections match the current mix" : "Mix missing · Ready to export";

    if (!count && !recentlyResolved.size) filter.checked = false;
    filter.disabled = !count && !recentlyResolved.size;
    for (const line of lines) {
      line.element.hidden = filter.checked && !flagged(line) && !recentlyResolved.has(line.index);
    }
  }

  filter.addEventListener("change", () => {
    if (!filter.checked) recentlyResolved.clear();
    refresh();
  });

  nextFlaggedBtn?.addEventListener("click", () => {
    const flaggedLines = lines.filter(flagged);
    if (!flaggedLines.length) return;
    let target = flaggedLines.find(line => activeLineIndex !== null && line.index > activeLineIndex) || flaggedLines[0];
    if (target.element.hidden) {
      filter.checked = false;
      refresh();
    }
    target.element.scrollIntoView({ behavior: "smooth", block: "nearest" });
    if (target.selectedPlayButton && !target.selectedPlayButton.disabled) {
      listen(target.selected, target.selectedPlayButton, target.index);
    } else {
      activeLineIndex = target.index;
    }
  });

  retry.addEventListener("click", () => submit(id, {
    action: "retake", lines: lines.filter(flagged).map(line => line.index),
  }));
  save.addEventListener("click", () => submit(id, {
    action: "export",
    takes: Object.fromEntries(lines.filter(line => line.selected.take).map(line => [line.index, line.selected.take])),
  }));

  async function persistAutoSelections(autoSelected) {
    if (!autoSelected.length) return;
    let savedCount = 0;
    for (const item of autoSelected) {
      try {
        await saveChoice(id, item.line.index, item.take.take);
        savedCount++;
      } catch (err) {
        item.line.selected = item.previous;
        item.line.element.replaceWith(renderLine(item.line));
        notify("Could not auto-select new take for line " + item.take.line_no + ". " + err.message, "error");
      }
    }
    refresh();
    if (savedCount > 0) {
      notify(`Selected ${savedCount} clean new ${savedCount === 1 ? "take" : "takes"}.`);
    }
  }

  function load(result) {
    stop();
    const review = result.review;
    panel.classList.toggle("hidden", !review);
    open.classList.toggle("hidden", !review);
    if (!review) {
      id = null;
      lines = [];
      activeLineIndex = null;
      recentlyResolved.clear();
      list.replaceChildren();
      return;
    }
    byId("review-warning").textContent = review.warning || "";
    if (result.filename) {
      hasMix = Boolean(result.audio_url);
      byId("back-to-mix").hidden = !hasMix;
      byId("review-source").textContent = result.filename + " · Retakes use this version. Edit the script and choose Update session to keep your selections.";
      const s = review.settings;
      byId("review-settings").textContent = [
        s.tts, s.voice, s.tts === "chatterbox" && `Expression ${s.exaggeration}, guidance ${s.cfg_weight}`,
        s.bed === "none" ? (!s.binaural && !s.pulse && "Voice only") : `${s.bed} ${s.bed_db} dB`,
        s.bed === "binaural" && !s.binaural && s.beat_hz + " Hz",
        s.binaural && `Binaural ${s.binaural_beat_hz} Hz (${s.binaural_carrier_hz} Hz · ${s.binaural_db} dB)`,
        s.pulse && `Pulse ${s.pulse_rate_hz} Hz (${s.pulse_shape} · ${s.pulse_carrier_hz} Hz · ${Math.round(s.pulse_depth * 100)}% · ${s.pulse_db} dB)`,
        s.reverb && "Reverb",
        s.echo && `Echo ${s.echo_delay_ms} ms · ${s.echo_db} dB · ${s.echo_repeats} ${s.echo_repeats === 1 ? "repeat" : "repeats"}`,
        `Line gap ${s.line_gap} s`, `Paragraph gap ${s.para_gap} s`,
        s.export_flac && "FLAC",
      ].filter(Boolean).join(" · ");
      byId("review-script").textContent = s.script;
    }
    let autoSelected = [];
    if (review.id !== id || review.selected) {
      id = review.id;
      activeLineIndex = null;
      filter.checked = false;
      recentlyResolved.clear();
      lines = review.lines.map(take => {
        const index = take.chunk_index;
        const takes = [take, ...(take.alternatives || [])];
        const selected = takes.find(row => row.take === review.selected?.[index]) || take;
        const dismissed = new Set(review.dismissed?.[index] || []);
        return {
          index,
          start: take.start_s,
          takes,
          selected,
          exported: review.exported?.[index] ?? take.take,
          dismissed,
        };
      });
      list.replaceChildren(...lines.map(renderLine));
    } else {
      for (const take of review.lines) {
        const line = lines[take.chunk_index - 1];
        if (result.filename) {
          line.start = take.start_s;
          line.exported = take.take;
          for (const row of line.takes) delete row._isNew;
        } else {
          const wasFlagged = flagged(line);
          const previous = line.selected;
          take._isNew = true;
          line.takes.push(take);
          if (wasFlagged && !take.problem && take.issues.length === 0) {
            line.selected = take;
            autoSelected.push({ line, take, previous });
            if (filter.checked) recentlyResolved.add(line.index);
          }
        }
        const previousEl = line.element;
        previousEl.replaceWith(renderLine(line));
      }
    }
    refresh();
    if (autoSelected.length) {
      persistAutoSelections(autoSelected);
    }
  }

  return {
    load,
    get id() { return id; },
    stop,
    lock(busy) {
      byId("review-actions").disabled = busy;
      if (busy) stop();
    },
  };
}
