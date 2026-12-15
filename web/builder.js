// Library entries point at fixed recordings. Projects own their row and mix settings.
function createSessionBuilder({apiFetch, showToast, browseFolder, editor, reviewId, stopPlayback, run, onSaveDefaultLayers, onResetDefaultLayers}) {
  const el = id => document.getElementById(id);
  const form = el("arrangement");
  const fields = form.elements;
  const dialog = el("section-dialog");
  const source = el("section-source");
  const player = el("session-player");
  const audition = el("section-player");
  const picker = el("projects");
  const types = {induction: "Induction", main: "Main", awakener: "Awakener"};
  let sections = new Map();
  let projects = [];
  let current = null;
  let entries = [];
  let dirty = false;
  let busy = false;
  let saving = false;
  let loadId = 0;

  function node(tag, className, text) {
    const n = document.createElement(tag);
    if (className) n.className = className;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function button(text, label, action, style = "btn") {
    const b = node("button", style, text);
    b.type = "button";
    b.title = label;
    b.setAttribute("aria-label", label);
    b.onclick = action;
    return b;
  }

  function time(seconds) {
    const s = Math.round(seconds);
    return [Math.floor(s / 60), s % 60].map(v => String(v).padStart(2, "0")).join(":");
  }

  function error(err) {
    showToast(err.message, "error");
  }

  function stop() {
    player.pause();
    audition.pause();
    builderLayers.stop();
    stopPlayback();
  }
  const builderLayers = createAudioLayersController({
    root: el("builder-sound-layers"),
    showToast,
    onSaveDefault: onSaveDefaultLayers,
    onResetDefault: onResetDefaultLayers,
    onChange() {
      setDirty(true);
      totals();
    },
    onPlayStart() {
      player.pause();
      audition.pause();
      stopPlayback();
    },
  });
  player.onplay = () => { audition.pause(); builderLayers.stop(); };
  audition.onplay = () => { player.pause(); builderLayers.stop(); };

  function view(builder) {
    stop();
    el("studio-tab").setAttribute("aria-pressed", String(!builder));
    el("builder-tab").setAttribute("aria-pressed", String(builder));
    el("studio-view").classList.toggle("hidden", builder);
    el("builder-view").classList.toggle("hidden", !builder);
    window.scrollTo(0, 0);
  }

  async function load() {
    const request = ++loadId;
    try {
      const library = await apiFetch("/api/builder");
      if (request !== loadId) return;
      sections = new Map(library.sections.map(s => [s.id, s]));
      projects = library.projects;
      render();
    } catch (err) { error(err); }
  }
  el("studio-tab").onclick = () => view(false);
  el("builder-tab").onclick = () => { view(true); load(); };

  function setDirty(value) {
    dirty = value;
    el("project-dirty").classList.toggle("hidden", !dirty);
    if (value) {
      player.pause();
      el("session-result").classList.add("hidden");
    }
  }

  function projectPicker() {
    picker.replaceChildren(new Option("Open project…", ""), ...projects.map(p =>
      new Option(p.name + " · " + new Date(p.updated * 1000).toLocaleString(), p.id)));
    picker.value = current?.id || "";
    el("project-copy").hidden = !current;
  }

  function openProject(project) {
    if (dirty && !confirm("Discard unsaved arrangement changes?")) {
      picker.value = current?.id || "";
      return;
    }
    form.reset();
    el("project-name").setCustomValidity("");
    current = project;
    entries = project ? project.entries.map(row => ({...row})) : [];
    for (const [key, value] of Object.entries(project || {})) {
      const control = fields.namedItem(key);
      if (!control) continue;
      if (control.type === "checkbox") control.checked = value;
      else control.value = value;
    }
    if (project) builderLayers.setSettings(project);
    else builderLayers.resetToDefault();
    if (!project) fields.output_dir.value = editor().output_dir;
    player.pause();
    el("session-result").classList.add("hidden");
    setDirty(false);
    render();
  }
  picker.onchange = () => openProject(projects.find(p => p.id === picker.value) || null);
  el("project-new").onclick = () => openProject(null);
  window.addEventListener("beforeunload", e => {
    if (dirty) { e.preventDefault(); e.returnValue = true; }
  });

  function settings() {
    return {
      name: el("project-name").value.trim(), entries,
      ...builderLayers.getSettings(),
      echo: fields.echo.value, reverb: fields.reverb.checked, export_flac: fields.export_flac.checked,
      output_dir: fields.output_dir.value.trim(),
    };
  }

  function valid(preview = false) {
    const name = el("project-name");
    name.required = !preview;
    name.setCustomValidity(!preview && !name.value.trim() ? "Name your session." : "");
    const ok = form.reportValidity();
    name.required = true;
    return ok;
  }

  async function save(copy) {
    if (!entries.length || !valid()) return;
    const payload = settings();
    if (!copy && current) Object.assign(payload, {id: current.id, revision: current.revision});
    saving = true;
    lock(busy);
    try {
      current = await apiFetch("/api/builder/projects", {method: "POST", body: JSON.stringify(payload)});
      projects = [current, ...projects.filter(p => p.id !== current.id)];
      projectPicker();
      setDirty(false);
      showToast("Project saved locally.");
    } catch (err) { error(err); }
    finally { saving = false; lock(busy); }
  }
  form.onsubmit = e => { e.preventDefault(); save(false); };
  el("project-copy").onclick = () => save(true);
  el("session-browse").onclick = e => browseFolder(e.currentTarget, fields.output_dir);

  function totals() {
    const opts = settings();
    const track = el("timeline");
    track.replaceChildren();
    let seconds = 0;
    let count = 0;
    let missing = false;
    function segment(duration, kind) {
      if (!duration) return;
      const bar = node("span", kind);
      bar.style.flexGrow = duration;
      track.append(bar);
      seconds += duration;
    }
    entries.forEach((row, i) => {
      const s = sections.get(row.section);
      if (!s) missing = true;
      count += row.repeats;
      const length = (s?.duration || 0) * row.repeats + row.repeat_pause * (row.repeats - 1);
      el("row-time-" + i).textContent = s ? time(length) : "—";
      segment(length, s?.kind);
      if (i < entries.length - 1) segment(row.pause, "gap");
    });
    if (count) seconds += 0.7 + (opts.reverb ? 0.688 : 0) + {off: 0, short: 0.12, long: 4}[opts.echo];
    el("session-duration").textContent = missing ? "—" : time(seconds);
    el("arrangement-count").textContent = count + (count === 1 ? " section" : " sections") + " including repeats";
    el("project-save").disabled = el("project-copy").disabled = el("session-export").disabled = !count || missing;
    el("session-preview").disabled = count < 2 || missing;
  }
  form.oninput = e => {
    if (e.target === picker) return;
    el("project-name").setCustomValidity("");
    setDirty(true);
    totals();
  };

  function change() {
    setDirty(true);
    renderRows();
  }
  function append(key) {
    if (entries.length >= 200) return showToast("This arrangement already has 200 rows.", "error");
    entries.push({section: key, repeats: 1, pause: 2, repeat_pause: 2});
    change();
  }
  function move(from, to) {
    if (from === to || to < 0 || to >= entries.length) return;
    entries.splice(to, 0, entries.splice(from, 1)[0]);
    change();
    el("session-rows").children[to].querySelector(".grip").focus();
  }

  function dragRow(grip, item, index) {
    let target;
    grip.onpointerdown = e => {
      if (e.button !== 0 || !e.isPrimary) return;
      grip.setPointerCapture(e.pointerId);
      item.classList.add("dragging");
    };
    grip.onpointermove = e => {
      if (!grip.hasPointerCapture(e.pointerId)) return;
      const over = document.elementFromPoint(e.clientX, e.clientY)?.closest(".session-row");
      target?.classList.remove("target");
      target = over === item ? null : over;
      target?.classList.add("target");
    };
    grip.onpointerup = e => {
      if (target && grip.hasPointerCapture(e.pointerId)) {
        move(index, [...item.parentElement.children].indexOf(target));
      }
    };
    grip.onlostpointercapture = () => {
      item.classList.remove("dragging");
      target?.classList.remove("target");
      target = null;
    };
  }

  function number(row, field, title, index) {
    const label = node("label", "stepper", title);
    const input = node("input");
    const repeat = field === "repeats";
    Object.assign(input, {type: "number", min: repeat ? 1 : 0, max: repeat ? 99 : 60,
      step: repeat ? 1 : 0.1, value: row[field], required: true});
    input.setAttribute("aria-label", title + " for section " + (index + 1));
    input.oninput = () => {
      if (!input.validity.valid) return;
      row[field] = input.valueAsNumber;
      if (repeat) label.nextElementSibling.hidden = row.repeats < 2;
    };
    input.onchange = () => { input.value = row[field]; };
    label.append(input);
    return label;
  }

  function renderRows() {
    const list = el("session-rows");
    list.replaceChildren();
    if (!entries.length) {
      list.append(node("p", "empty", "Add a recording from the library, or save your first section from a script or speech review."));
    }
    entries.forEach((row, i) => {
      const s = sections.get(row.section);
      const item = node("article", "session-row " + (s?.kind || "missing"));
      const line = node("div", "row");
      const grip = button("⠿", "Drag section " + (i + 1) + " or use arrow keys", null, "grip");
      dragRow(grip, item, i);
      grip.onkeydown = e => {
        if (["ArrowUp", "ArrowDown"].includes(e.key)) {
          e.preventDefault();
          move(i, i + (e.key === "ArrowUp" ? -1 : 1));
        }
      };
      const select = node("select", "grow");
      select.setAttribute("aria-label", "Replace section " + (i + 1));
      if (!s) select.add(new Option("Missing section · Replace…", row.section));
      for (const entry of sections.values()) {
        select.add(new Option(entry.name + " · " + time(entry.duration) + " · " + entry.voice, entry.id));
      }
      select.value = row.section;
      select.onchange = () => { row.section = select.value; change(); };
      const duration = node("strong", "row-duration");
      duration.id = "row-time-" + i;
      const up = button("↑", "Move section " + (i + 1) + " up", () => move(i, i - 1));
      const down = button("↓", "Move section " + (i + 1) + " down", () => move(i, i + 1));
      up.disabled = i === 0;
      down.disabled = i === entries.length - 1;
      const remove = button("×", "Remove section " + (i + 1), () => { entries.splice(i, 1); change(); }, "btn btn-danger");
      line.append(grip, node("span", "section-type", types[s?.kind] || "Missing"), select, duration, up, down, remove);
      const timing = node("div", "row timing");
      const between = number(row, "repeat_pause", "Between repeats (s)", i);
      between.hidden = row.repeats < 2;
      timing.append(number(row, "repeats", "Plays", i), between);
      if (i < entries.length - 1) timing.append(number(row, "pause", "Pause after (s)", i));
      item.append(line, timing);
      list.append(item);
    });
    totals();
  }

  function libraryList() {
    const list = el("library-list");
    const query = el("section-search").value.toLowerCase().trim();
    const filter = el("section-filter").value;
    list.replaceChildren();
    for (const s of sections.values()) {
      if ((filter && filter !== s.kind) || !(s.name + " " + s.voice).toLowerCase().includes(query)) continue;
      const item = node("div", "library-item row " + s.kind);
      const text = node("div", "grow");
      text.append(node("span", "section-type", types[s.kind]), node("strong", "", s.name),
        node("small", "", [time(s.duration), s.voice, s.review_id ? "Reviewed takes" : s.tts].join(" · ")));
      const play = button("▶", "Listen to " + s.name, () => {
        el("section-playing").textContent = s.name;
        el("section-audition").classList.remove("hidden");
        audition.src = "/api/builder/sections/" + s.id;
        audition.play().catch(err => { if (err.name !== "AbortError") error(new Error("Cannot play this recording.")); });
      });
      const add = button("+ Add", "Add " + s.name, () => {
        append(s.id);
        el("session-rows").lastElementChild.scrollIntoView({block: "nearest"});
      });
      item.append(text, play, add);
      list.append(item);
    }
    if (!list.childElementCount) list.append(node("p", "empty", sections.size ? "No matching sections." : "Your library is empty."));
  }
  el("section-search").oninput = el("section-filter").onchange = libraryList;
  el("section-add").onclick = () => {
    if (!sections.size) return openDialog();
    el("section-search").focus();
    el("section-library").scrollIntoView({block: "nearest"});
  };

  function render() {
    projectPicker();
    renderRows();
    libraryList();
  }

  function sourceInfo() {
    const draft = editor();
    const review = Boolean(source.value);
    const title = review ? source.selectedOptions[0].dataset.name : draft.filename;
    el("section-name").value = title.replace(/\.mp3$/i, "").slice(0, 120);
    const kinds = Object.keys(types).filter(k => title.toLowerCase().includes(k));
    el("section-kind").value = kinds.length === 1 ? kinds[0] : review ? "main" : draft.kind;
    el("section-help").textContent = review
      ? "Save the entire reviewed script with the currently selected takes. Later review changes won’t affect this recording."
      : "Render the full editor script with its voice and pacing. Studio reuses cached speech and generates any missing lines.";
    const empty = !review && !draft.script.trim();
    el("section-error").textContent = empty ? "Enter a script in Script studio or choose a saved review." : "";
    el("section-submit").disabled = empty;
  }
  async function openDialog(preferred = "") {
    try {
      const {reviews} = await apiFetch("/api/reviews");
      source.replaceChildren(new Option("Current script editor", ""));
      for (const r of reviews) {
        const option = new Option(r.filename + " · " + r.lines + " lines · " + new Date(r.updated * 1000).toLocaleString(), r.id);
        option.dataset.name = r.filename;
        source.add(option);
      }
      if (preferred && !reviews.some(r => r.id === preferred)) throw new Error("Reopen the saved review and try again.");
      source.value = preferred || (!editor().script.trim() && reviews.length ? reviews[0].id : "");
      sourceInfo();
      dialog.showModal();
      el("section-name").select();
    } catch (err) { error(err); }
  }
  source.onchange = sourceInfo;
  el("section-create").onclick = () => openDialog(reviewId());
  el("section-from-script").onclick = () => openDialog();
  el("section-from-review").onclick = () => openDialog(reviewId());
  el("section-cancel").onclick = () => dialog.close();
  el("section-form").onsubmit = e => {
    e.preventDefault();
    const name = el("section-name").value.trim();
    if (!name) { el("section-error").textContent = "Enter a section name."; return; }
    const add = el("section-append").checked;
    const data = {name, kind: el("section-kind").value};
    if (source.value) data.review_id = source.value;
    else data.editor = editor();
    dialog.close();
    stop();
    run("sections", data, "Saving section…", ({section}) => {
      sections.set(section.id, section);
      if (add) append(section.id);
      el("section-search").value = el("section-filter").value = "";
      view(true);
      render();
      load();
      showToast("Saved “" + section.name + "” to your library.");
    });
  };

  function mix(preview) {
    if (!valid(preview)) return;
    stop();
    const data = settings();
    if (!data.name) data.name = "Preview";
    run("mix", {...data, preview}, preview ? "Preparing transitions…" : "Exporting session…", result => {
      el("session-result").classList.remove("hidden");
      el("session-result-name").textContent = (result.filename || "Transition preview") + " · " + time(result.duration);
      el("session-path").textContent = result.output_mp3 || "";
      const download = el("session-download");
      download.hidden = preview;
      download.href = player.src = result.audio_url;
      download.download = result.filename || "";
      player.scrollIntoView({block: "nearest"});
      if (preview) player.play().catch(() => showToast("Press play to hear the transitions."));
    });
  }
  el("session-preview").onclick = () => mix(true);
  el("session-export").onclick = () => mix(false);

  function lock(value) {
    busy = value;
    const locked = busy || saving;
    el("builder-controls").disabled = locked;
    builderLayers.setLocked(locked);
    el("section-library").inert = locked;
    el("section-from-script").disabled = locked;
    el("studio-tab").disabled = el("builder-tab").disabled = locked;
    el("session-rows").inert = locked;
  }
  return {
    lock,
    stopPreview: () => builderLayers.stop(),
    setLayerPresets: (binaural, pulse, resetDefaults, savedDefault) =>
      builderLayers.setPresets(binaural, pulse, resetDefaults, savedDefault),
    setDefaultLayers(savedDefault) {
      builderLayers.setSavedDefault(savedDefault);
      if (!current && !dirty && !entries.length) builderLayers.resetToDefault();
    },
    setSavingDefaultLayers: (isSaving) => builderLayers.setSavingDefault(isSaving),
    resetLayersToFactory: (notify) => {
      if (notify) builderLayers.resetToFactory(true);
      else if (!current && !dirty && !entries.length) builderLayers.resetToFactory(false);
    },
  };
}
