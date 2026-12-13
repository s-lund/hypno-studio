# Hypno Studio roadmap

All three items are implemented in Studio. See the [usage guide](README.md#preview-a-passage) for the controls and local storage details.

## 1. Protect scripts and audio on repeat renders

Studio checks the script, MP3 and FLAC filenames before rendering. If any is taken, it uses the next available name for the whole set, such as `session-2`. It stages the files and publishes them only after encoding succeeds.

**Acceptance test** — Render twice with the same name, then cancel a third render and simulate a FLAC encoding failure. The first two sets remain intact and neither interrupted attempt leaves a partial set.

## 2. Resume a speech review after closing Studio

Studio saves each review with its script, voice and mix settings, flags, available takes, and selections. It tracks repeated lines separately and checks audio fingerprints on reopening and before export.

**Acceptance test** — Choose a different take for only the second occurrence of a repeated phrase. Refresh, restart Studio, reopen the review, and export the chosen version with no new speech synthesis. If a selected clip is missing, Studio identifies the affected line and blocks export.

## 3. Preview a passage with the current mix

**Preview selection** applies the voice, style, and speed in effect at the selection, preserves pauses, and includes the current background and reverb. The full render reuses the cached speech.

**Acceptance test** — Select a paragraph after a speed change and listen with two background levels. The second preview makes no new speech calls. A full render reuses the unchanged lines, and previewing leaves existing exports and review selections untouched.
