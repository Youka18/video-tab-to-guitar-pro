---
name: video-tab-to-guitar-pro
description: >-
  Turn any YouTube, Bilibili, or local guitar TAB video (with on-screen TAB/notation) into a native
  Guitar Pro 8 (.gp) file containing Standard Notation, TAB, and the video's embedded MP3 audio
  track synchronized via millisecond-accurate SyncPoints. Works cross-platform (macOS, Windows,
  Linux) and across AI coding agents (Antigravity, Claude Code, Codex, Cursor, WorkBuddy, etc.).
  Use when the user shares a TAB video link or local video file and wants a synced Guitar Pro score.
---

# Video TAB to Synced Guitar Pro 8 (`video-tab-to-guitar-pro`)

Turn any guitar TAB transcription video (YouTube, Bilibili, or local `.mp4`) into:
1. A clean **native `.gp5`** score with both **Standard Notation + TAB** enabled.
2. A **320 kbps / 44.1 kHz stereo `.mp3`** extracted from the video.
3. A **native Guitar Pro 8 `.gp`** project with the MP3 embedded inside `Content/Assets/` and locked to the score via sample-accurate (`44100 Hz`) `<SyncPoint>` markers.

> **Scope note**: This skill transcribes **videos that show TAB / sheet music on screen**. It is not an audio-only automatic pitch transcription tool for videos without visible notation.

---

## Prerequisites & Setup

Required tools on the user's machine:
- **Python 3.10+**
- **ffmpeg / ffprobe** (on PATH)
- **Node.js** (recommended for `yt-dlp` YouTube EJS challenges)
- **Guitar Pro 8** (used once to convert `.gp5` → `.gp` container and for playback)

First-time dependency setup inside this skill folder:
- **macOS / Linux**: `bash scripts/setup.sh` (or `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`)
- **Windows (PowerShell)**: `powershell -ExecutionPolicy Bypass -File scripts/setup.ps1`

Always run the bundled Python scripts using this skill's `.venv` Python (`<SKILL_DIR>/.venv/bin/python` on macOS/Linux, `<SKILL_DIR>\.venv\Scripts\python.exe` on Windows).

---

## Step 1: Download Video & Extract 44.1 kHz MP3 Audio

Run `scripts/download_video_audio.py`:

```bash
<VENV_PY> <SKILL_DIR>/scripts/download_video_audio.py \
  "<VIDEO_URL_OR_LOCAL_MP4>" \
  "<WORK_DIR>/video.mp4" \
  "<OUTPUT_DIR>/<slug>.mp3"
```

- Handles YouTube, Bilibili, and local `.mp4`/`.mov`/`.mkv` files automatically.
- Automatically configures `certifi` SSL certificates and Node.js runtime (`--js-runtimes node`) to avoid common `yt-dlp` SSL / HTTP 403 errors.
- Extracts a standard `44100 Hz` stereo `320k` MP3 matching Guitar Pro 8's native `44100 Hz` sync frame timeline.

---

## Step 2: Extract Distinct TAB Pages / Scroll Strips

Run `scripts/extract_tab_pages.py`:

```bash
<VENV_PY> <SKILL_DIR>/scripts/extract_tab_pages.py \
  "<WORK_DIR>/video.mp4" \
  "<WORK_DIR>/tab_pages"
```

What this handles automatically (**v1.1.0**):
- **Auto TAB ROI & polarity detection**: Uses a thin-ridge horizontal staff-line detector to locate the exact 5-line staff + 6-line TAB band (croppping out guitarists in split-screen videos and black letterbox bars) and detect `dark_on_light` vs. `light_on_dark`. Pass `--tab-region y0,y1` (e.g. `0.55,1.0`) only if manual override is needed.
- **Auto intro/interlude/outro skipping**: Skips non-TAB title cards, MV interludes, and end screens.
- **3 video layouts supported automatically** (`--mode auto|page|scroll`):
  1. **Static full-screen page-flip**: Deduplicates cleanly and prints exact `ffmpeg` scene-change timestamps.
  2. **Split-screen / transparent live-video overlays (including half-screen block-jump GTP videos)**: Deduplicates strictly on TAB ink and applies **multi-frame temporal background erasure** (percentile compositing) to erase moving guitar hands and vertical playhead cursors! Pass `--invert-dark` if you prefer black-on-white output.
  3. **Continuous horizontal scrolling (GTP scroll view / Soundslice / Songsterr)**: Tracks horizontal pixel shift via 1D FFT correlation and captures crisp native-res TAB strips every ~72% screen-width advance (`--scroll-advance 0.72`), keeping ~28% overlap so no bar is ever split across edges.

### Visual Inspection Rules
1. Inspect **every** extracted page/strip image at high resolution with your image-reading tool.
2. **Deduplicate overlapping seam bars**: On block-jump or continuous-scroll videos, consecutive strips intentionally overlap by 1–2 bars at the left/right edges—match bar numbers (or musical motifs) across adjacent strips so each measure is transcribed exactly once.
3. For dense measures (32nd-note triplets, double-stops, grace notes, ties across barlines, multi-stage bends, ghost notes `(n)`), crop zoomed strips with Python/PIL and inspect them closely—never guess.
4. **Check for an intro / count-in before Bar 1**:
   - Inspect the first 10 seconds of audio energy (or listen to the intro if your agent supports audio input) and compare against Bar 1's first note / first page switch.
   - If the recording has a clean N-bar drum or band intro before Bar 1 drops on beat 1, prepend N rest measure(s) labeled `Intro (Drums)` with a right double barline (`hasDoubleBar=True`) so pressing Play in Guitar Pro 8 gives a natural studio count-in.

---

## Step 3: Transcribe & Build Native `.gp5` Score

Write a Python builder script in `<WORK_DIR>/build_score.py` importing helpers from `<SKILL_DIR>/scripts/gp5_helpers.py`.

### Transcription & `pyguitarpro` Rules
1. **Cross-check TAB vs. Standard Notation**: Keep the video's explicit `(string, fret)` positions and verify each one matches the pitch on the staff above it (catches string misreads, hidden barline ties, and tuplet beams). Flag any obvious source typos in the final summary.
2. **Exact `pyguitarpro` bend units** (`bendSemitone = 25`, `semitoneLength = 1`):
   - `BendPoint.value` is in **quarter-tones**: `1 = 1/4`, `2 = 1/2`, `3 = 3/4`, `4 = full`, `5 = 1 1/4`, `6 = 1 1/2`.
   - `BendEffect.value` is in **raw GP units**: `25`, `50`, `75`, `100`, `125`, `150`.
   - `BendPoint.position` ranges from `0` to `12`.
3. **Beat text**: `beat.text` is a plain `str` (there is no `BeatText` class in `pyguitarpro`).
4. **Ties across barlines**: Always create a matching `NoteType.tie` note on the exact same `(string, fret)` at beat 1 of the next measure.
5. **Mandatory automated checks before exporting**:
   - Assert every measure's beat ticks sum to exact bar ticks (`numerator * 960 * 4 / denominator`, e.g. `3840` in `4/4`).
   - Assert `1 <= string <= 6` and `0 <= fret <= 24` for every note.
   - Run `audit_track_playability(track)` and round-trip verify with `guitarpro.parse(out_gp5)`.

---

## Step 4: Measure Exact Audio Downbeats & True BPM

Run `scripts/analyze_audio_sync.py`:

```bash
<VENV_PY> <SKILL_DIR>/scripts/analyze_audio_sync.py \
  "<OUTPUT_DIR>/<slug>.mp3" \
  --bars <NUM_MAIN_BARS> \
  --bpm-hint <PRINTED_BPM> \
  --intro-bars <0_OR_N>
```

- On macOS, decodes via `afconvert` (CoreAudio) to match Guitar Pro 8's exact sample count; on Windows/Linux, decodes via `ffmpeg` at `44100 Hz`.
- Detects the true recording BPM (printed sheet tempos like `100 BPM` often differ from the real recording, e.g. `103.673 BPM`) and locates exact bar-1 transient onsets to ±2–5 ms.
- Checks per-bar transient deviations:
  - **Click-locked studio track** (P90 deviation ≤ 15 ms): place clean SyncPoints at section boundaries (Intro, Chorus 1/2/3, Outro, final bar).
  - **Live / human-drifting track** (P90 deviation > 15 ms): place SyncPoints every 2–4 bars using the measured bar transient timestamps.

---

## Step 5: Convert `.gp5` → `.gp` & Embed Synced Audio

Guitar Pro 8's `.gp` format is a ZIP archive containing `Content/score.gpif`, `Content/Preferences.json`, and `Content/Assets/<uuid>.mp3`. Let Guitar Pro 8 perform the clean `.gp5` → `.gp` conversion first, then inject the audio and SyncPoints programmatically.

### 5.1 Create Base `.gp` in Guitar Pro 8
- **Universal path (works on every Agent & OS)**:
  1. Open `<OUTPUT_DIR>/<slug>.gp5` in Guitar Pro 8 (`open -a "Guitar Pro 8" ...` on macOS, `start "" "..."` on Windows).
  2. Ask the user to press **`Cmd+S` / `Ctrl+S`** once to save `<OUTPUT_DIR>/<slug>.gp` in the same folder, then close that tab (`Cmd+W` / `Ctrl+W`) and reply "saved".
- **Optional hands-free path**: If a desktop GUI automation tool (e.g. `cua-driver`) is available, invoke `File → Save` (`文档 → 存储`), confirm the Save dialog, and invoke `File → Close` (`文档 → 关闭`) automatically.

### 5.2 Inject Embedded MP3 & Millisecond SyncPoints
Run `scripts/embed_gp8_audio.py`:

```bash
<VENV_PY> <SKILL_DIR>/scripts/embed_gp8_audio.py \
  --gp "<OUTPUT_DIR>/<slug>.gp" \
  --mp3 "<OUTPUT_DIR>/<slug>.mp3" \
  --original-tempo <SCORE_BPM> \
  --sync "0:<t0_sec>,1:<t1_sec>,..."
```

What it writes into `.gp` (and validates with XML parsing before saving):
- Embeds the MP3 uncompressed (`ZIP_STORED`) at `Content/Assets/<sha1-uuid>.mp3` for instant loading.
- Sets `<FramePadding>` = `-round(t0 * 44100)` and `<FrameOffset>` = `round((t_bar - t0) * 44100)` with exact `<ModifiedTempo>` for each anchor bar.
- Enables `"backingTrackVisible": true` in `Content/Preferences.json` so the Audio Track waveform and sync pins appear immediately when opened.

---

## Step 6: Reopen & Verify in Guitar Pro 8

1. Reopen `<OUTPUT_DIR>/<slug>.gp` in Guitar Pro 8.
2. Confirm:
   - Zero incomplete-bar warnings (green bar duration indicator).
   - Bottom **Audio Track** waveform is visible and vertical barlines align directly with the beat-1 attack transients.
3. Deliver a concise summary listing the `.gp`, `.gp5`, and `.mp3` paths, any added intro/count-in bar numbering offset, printed BPM vs. measured true BPM, and practice tips (Solo `Audio Track` to play along with the original recording; use Relative Speed `-` / `+` to slow down without pitch shift).
