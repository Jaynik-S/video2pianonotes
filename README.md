# video2pianonotes

**Turn falling-note piano videos or YouTube links into structured MIDI and readable RH/LH piano annotations in one local workflow.**

[![CI](https://github.com/Jaynik-S/video2pianonotes/actions/workflows/python-package.yml/badge.svg)](https://github.com/Jaynik-S/video2pianonotes/actions/workflows/python-package.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776ab)
[![License: GPL v3](https://img.shields.io/badge/license-GPLv3-blue.svg)](LICENSE)

---

## Overview

**video2pianonotes** connects a desktop video-to-MIDI transcriber ([`video2midi`](video2midi/README.md)) with a two-hand note-timeline generator ([`midi2annotations`](midi2annotations/README.md)) behind a single CLI ([`main.py`](main.py)). Drop in a local piano video, a YouTube URL, or an existing MIDI file to generate playable right-hand/left-hand annotations as plain ASCII text, structured JSON, and color-coded HTML.

### Why It's Unique

- **One-command local pipeline:** Downloads YouTube videos via `yt-dlp` + FFmpeg, opens the native calibration workspace, exports MIDI, and chains directly into annotation generation—keeping videos, configs, MIDI files, and annotations neatly organized under `data/`.
- **Adaptive scroll-space detection:** Instead of relying solely on fixed pixel color thresholds, the default `adaptive` engine tracks the vertical scroll clock across frames and uses multi-height temporal median accumulation to filter out strike-line bloom, particles, and watermarks while preserving sustained and gradient bars. (The legacy Synthesia color-threshold engine remains available.)
- **Single-frame keyboard auto-calibration:** **Auto-place pins** analyzes repeating two- and three-black-key groups on a single clear frame to position pins, detect the starting white key (including full 88-key `A0`–`C8` keyboards), and estimate the base octave—backed by full undo/redo and pin locking.
- **Readable, copy-paste-ready two-hand output:** Hand inference respects explicit MIDI track/channel separation when present and falls back to playable-span and continuity heuristics, while stage-two rendering uses group-anchored, rhythm-adaptive spacing and octave-colored HTML designed to paste cleanly into editors like Google Docs.

---

## Visuals

> [!NOTE]
> **Screenshots pending capture:** The repository does not yet include tracked screenshots of the current PySide6 desktop workspace or rendered HTML annotations (the legacy screenshots in `video2midi/docs/` belong to the original upstream UI and are kept only as historical reference).
>
> Recommended captures to add:
> - Save a screenshot of the PySide6 calibration workspace (with auto-placed pins and adaptive bar preview) to `docs/images/calibration-workspace.png`
> - Save a screenshot of a rendered octave-colored HTML annotation to `docs/images/html-annotation.png`

Example monospaced ASCII annotation produced by `midi2annotations`:

```text
RH:|f-------f--d#----|
LH:|g#d#f#---c#---g#c| 0:00
```

HTML output preserves the exact same column alignment, wraps chords in bold, and highlights each note with an octave-based background color.

---

## Key Features & Use Cases

### Core Capabilities

- **Desktop PySide6 calibration workspace:** Silent playback, frame stepping, zoom/pan, single-frame **Auto-place pins**, multi-pin selection, pin locking (`L`/`U`), numeric alignment/spacing controls, eyedropper color sampling, and responsive background conversion with **Stop and save partial** or **Cancel**.
- **Dual detection engines:** Default **Adaptive (falling bars)** scroll-space recognizer with configurable sensitivity and analysis bounds, plus **Legacy (Synthesia)** per-color sampling, optional unpressed reference colors, spark filtering, and neighbor roll-check suppression.
- **Persistent per-video calibration:** Atomic `.ini` saves stored in `data/videos/configs/` with legacy profile compatibility and unknown-key preservation.
- **Two-stage MIDI annotation engine:** Deterministic onset chord grouping, track-aware or register/span RH/LH inference, rhythm-adaptive compact spacing (or fixed `--time-step`), and synchronized ASCII + HTML rendering.
- **Safe file handling:** Interactive runs prompt before overwriting existing outputs and automatically assign numbered suffixes (`_1`, `_2`, ...) when you decline; downloaded YouTube videos never overwrite existing files in `data/videos/`.

### Supported Formats & Scope

| Stage | Inputs | Outputs | Default Location |
| --- | --- | --- | --- |
| **Video → MIDI** | `.mp4`, `.mkv`, `.avi`, `.webm`, `.mpg`, `.mpeg`, `.mov`, `.m4v`, YouTube URLs (`youtube.com`, `youtu.be`) | `.mid` (plus optional per-channel `.mid` files), per-video `.ini` calibration | `data/midi/`, `data/videos/configs/` |
| **MIDI → JSON** | `.mid`, `.midi` | Structured note-event `.json` (notes, chord groups, RH/LH labels, metadata) | `data/annotations/artifacts/` |
| **JSON → Annotations** | Stage-one `.json` | Monospaced ASCII `.txt` and octave-colored `.html` | `data/annotations/artifacts/` (`.txt`), `data/annotations/` (`.html`) |

### Typical Use Cases

- **Learning from falling-note tutorials:** Paste a YouTube piano tutorial URL, calibrate the keyboard in seconds, and get a printable or Google-Docs-ready RH/LH note sheet.
- **Annotating existing MIDI files:** Skip video capture entirely and turn any `.mid`/`.midi` file into aligned ASCII and color-coded HTML timelines with custom chord tolerances or hand splits.
- **Re-rendering without re-transcribing:** Tweak `--time-step`, `--system-width`, or output formats directly from an existing stage-one `.json` file via `--config` mode or the `annotations` subcommand.

---

## Getting Started & Usage

### Prerequisites

- **Python 3.10+** (on Windows, use an **x64 Python environment** for the OpenCV + PySide6 stack)
- **FFmpeg on `PATH`** (required only when downloading YouTube URLs to `.mkv`)

### Installation

```bash
python -m venv .venv
```

Activate the virtual environment and install dependencies:

```powershell
# Windows (PowerShell)
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

```bash
# macOS / Linux
source .venv/bin/activate
python -m pip install -r requirements.txt
```

### Interactive Launcher

Start the streamlined interactive menu from anywhere in the repository:

```bash
python main.py
```

```text
Video-to-Piano-Notes
  1. Full pipeline: video/URL -> piano annotations
  2. Video/URL -> MIDI
  3. MIDI -> piano annotations
  0. Exit
```

- Pick a discovered file from `data/` by number, type a local path, or paste a YouTube URL.
- Run `python main.py --config` to unlock workflow `4. Note-event JSON -> ASCII/HTML` and customize output directories, filenames, `.ini` config paths, chord grouping tolerance, RH/LH split note, time step, system width, and output formats.
- Press `0` to go back/exit, `q` to cancel at any prompt, or `Ctrl+C` to interrupt.

### Direct CLI & Shell Commands

Run individual stages or automate the full pipeline directly:

```bash
# Full pipeline from a local video, filename/stem in data/videos/, or YouTube URL
python main.py full my-song.mkv
python main.py full https://www.youtube.com/watch?v=dQw4w9WgXcQ --config

# Open the PySide6 calibration workspace directly (forwards video2midi.v2m args)
python main.py video
python main.py video data/videos/my-song.mkv --output-midi data/midi/my-song.mid

# Run MIDI -> JSON and JSON -> ASCII/HTML directly (forwards midi2annotations.main args)
python main.py annotations data/midi/my-song.mid --output data/annotations/artifacts/my-song.json
python main.py annotations data/annotations/artifacts/my-song.json \
  --ascii data/annotations/artifacts/my-song.txt \
  --html data/annotations/my-song.html

# Bash compatibility wrapper (auto-detects project .venv/venv)
./run.sh my-song.mkv
```

> [!TIP]
> Noninteractive commands (`python main.py full ...`, `./run.sh ...`) overwrite existing generated outputs in place while still protecting downloaded source videos with numbered filenames. Use interactive mode (`python main.py`) for overwrite prompts.

### Calibration Workspace Controls

1. Scrub to a clear frame with visible keys and click **Keyboard → Auto-place pins** (verify **First key**, **Base octave**, and **Pin count**, especially on cropped keyboards).
2. Fine-tune pin placement if needed; optionally sample lit key colors with **Pick from video** to map colors to MIDI channels.
3. Click **Export MIDI** (`Q` with preview focused, or `Ctrl+Enter`). With **Close after successful export** enabled (default), the workspace closes automatically and the pipeline continues to annotation generation.

| Action | Control |
| --- | --- |
| Select pin / box select | Click / drag empty space |
| Toggle / add pins / range select | `Ctrl+Click` / `Ctrl+Drag` / `Shift+Click` |
| Step selection / select to end | `Shift+←` or `→` / `Ctrl+Shift+←` or `→` |
| Select black / white key row | `Shift+↑` / `Shift+↓` |
| Select all unlocked pins | `Ctrl+A` |
| Lock (green) / unlock pins | `L` / `U` |
| Move / nudge selected pins | Drag pin or Arrow keys (`Alt`: ×0.1, `Ctrl`: ×10) |
| Adjust selected horizontal spacing | `Ctrl+Wheel` (`Shift`: 0.5% steps) |
| Zoom / pan canvas | `Alt+Wheel` / middle-drag |
| Play / pause | `Space` |
| Step ±1 / ±100 frames | `,` / `.` and `PgDn` / `PgUp` |
| First / last frame | `Home` / `End` |
| Set conversion start / end frame | `S` / `E` |
| Undo / redo | `Ctrl+Z` / `Ctrl+Y` (or `Ctrl+Shift+Z`) |
| Save / Save As / Load calibration | `Ctrl+S` or `F2` / `Ctrl+Shift+S` / `Ctrl+Shift+O` or `F3` |
| Export MIDI (during export: partial / cancel) | `Q` or `Ctrl+Enter` (`Space`: stop & save partial, `Esc`: cancel) |
| Shortcut reference | `F1` |

### Key Annotation Options (`midi2annotations`)

Pass these flags via `python main.py annotations ...` (or `python -m midi2annotations.main ...`):

- `--group-tolerance <sec>` — maximum onset gap to group notes into a chord (default: `0.03`).
- `--hand-mode auto|split` — `auto` (default) uses explicit or pitch-separated MIDI tracks when available before falling back to playable-span/continuity inference; `split` forces register/span splitting.
- `--hand-split-midi <int>` — MIDI split point for RH/LH fallback (default: `60`, middle C).
- `--time-step <sec>` — omit for rhythm-adaptive compact spacing (default); set a positive float (e.g. `0.05`) for fixed linear column spacing.
- `--system-width <int>` — target visible width per wrapped system in characters (default: `50`).

### Running Tests

```bash
python -m pytest
```

---

## How It Works

```mermaid
flowchart LR
    Input["Local Video or YouTube URL"] -->|"yt-dlp + FFmpeg (URLs)"| Videos["data/videos/*.mkv"]
    Videos --> Workspace["PySide6 Calibration Workspace (video2midi/gui)"]
    Workspace -->|"Auto-place or manual pins + .ini"| Engine["Adaptive Scroll-Space or Legacy Engine (video2midi/engine.py)"]
    Engine --> Midi["data/midi/song.mid"]
    Midi --> Parse["MIDI Parser + Chord Grouping + RH/LH Inference"]
    Parse --> Json["data/annotations/artifacts/song.json"]
    Json --> Render["Group-Anchored Quantizer + ASCII/HTML Renderers"]
    Render --> OutTxt["data/annotations/artifacts/song.txt"]
    Render --> OutHtml["data/annotations/song.html"]
```

### Architecture & Layout

```text
video2pianonotes/
├── main.py                  # Interactive CLI and stage command forwarding
├── workflows.py             # Input discovery, yt-dlp download, and pipeline orchestration
├── run.sh                   # Bash launcher with automatic .venv/venv detection
├── video2midi/              # Stage 1: PySide6 workspace, auto-calibration, adaptive & legacy engines
│   ├── gui/                 # Native Qt widgets, painted preview canvas, background workers
│   ├── detection/           # Streaming scroll-space recognizer, spatial bar detector, regions
│   ├── auto_calibration.py  # Single-frame keyboard & octave detector
│   ├── engine.py            # Headless video-to-MIDI conversion engine
│   └── README.md            # Detailed calibration, INI compatibility, and engine guide
├── midi2annotations/        # Stage 2: MIDI parser, chord grouper, hand inference, ASCII/HTML renderers
│   └── README.md            # Detailed JSON schema, hand inference, and rendering guide
├── tools/
│   └── benchmark_detection.py  # Headless conversion & reference evaluation harness
├── tests/                   # End-to-end launcher, workflow, and Qt UI test suites
└── data/                    # Managed workspace for videos, configs, MIDI, artifacts, and HTML
```

- **Stage 1 ([`video2midi/README.md`](video2midi/README.md)):** Decodes video on dedicated worker threads while keeping the Qt UI responsive. `AdaptiveSession` and `ScrollRollRecognizer` estimate global scroll speed and reconstruct bars in scroll space with bounded memory before writing standard MIDI via `MIDIUtil`; `Legacy` mode samples calibrated key/spark pixels directly.
- **Stage 2 ([`midi2annotations/README.md`](midi2annotations/README.md)):** Loads MIDI with `pretty_midi`, normalizes note timings, clusters simultaneous onsets, infers `RH`/`LH` assignments, estimates the rhythmic pulse to size inter-event dashes without splitting chords, and emits aligned ASCII and standalone HTML.

### Tech Stack

- **Core:** Python 3.10+, OpenCV (`opencv-python`), NumPy
- **Desktop GUI:** PySide6 (`PySide6-Essentials`)
- **MIDI & Media:** `MIDIUtil`, `pretty_midi`, `yt-dlp`, FFmpeg
- **Testing & Linting:** `pytest`, `flake8`, Ruff config in [`pyproject.toml`](pyproject.toml)

---

## License & Credits

Licensed under the **GNU General Public License v3.0** — see [LICENSE](LICENSE) for full terms.

- [`video2midi`](https://github.com/svsdval/video2midi) by [@svsdval](https://github.com/svsdval) — original video-to-MIDI converter foundation
- [`PianoAnnotations`](https://github.com/Jaynik-S/PianoAnnotations) by [@Jaynik-S](https://github.com/Jaynik-S) — MIDI-to-annotations pipeline
