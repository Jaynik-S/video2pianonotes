# video2pianonotes

**video2pianonotes** is a local two-stage pipeline that takes a piano video (or YouTube URL) and produces structured MIDI annotations — all in one command.

It combines two tools:
- [`video2midi`](https://github.com/svsdval/video2midi) *(forked from svsdval)* — converts a piano video into a MIDI file
- [`midi2annotations`](https://github.com/Jaynik-S/PianoAnnotations) *(by Jaynik-S)* — converts that MIDI file into JSON, ASCII, and HTML annotations

---

## Layout
```text
video2pianonotes/
├── video2midi/        # video → MIDI tool (forked from svsdval/video2midi)
├── midi2annotations/  # MIDI → annotations tool (Jaynik-S/PianoAnnotations)
├── data/
│   ├── videos/            # input videos (local or downloaded from YouTube)
│   │   └── configs/       # per-video calibration .ini files
│   ├── midi/              # intermediate MIDI files
│   └── annotations/       # final HTML annotations
│       └── artifacts/     # intermediate note-event JSON and ASCII .txt files
├── requirements.txt   # merged dependencies for the full pipeline
├── README.md
├── main.py            # central interactive CLI
├── workflows.py       # download and pipeline orchestration
└── run.sh             # compatibility launcher for the full pipeline
```

---

## Setup

Use **Python 3.10 or newer**. On Windows, use an **x64 Python environment** for
the validated OpenCV and PySide6 desktop stack.

```bash
python -m pip install -r requirements.txt
```

Use the Python environment where you installed these requirements. The Python
launcher and its child processes use the same interpreter. YouTube inputs also
require **FFmpeg on PATH** for MKV conversion.

---

## Usage

Start the streamlined interactive launcher:

```bash
python main.py
```

Choose a workflow:

```text
1. Full pipeline: video/URL -> piano annotations
2. Video/URL -> MIDI
3. MIDI -> piano annotations
0. Exit
```

- Select a discovered file by number, enter a file path, or paste a YouTube URL
  for either video workflow. Files are listed from `data/videos/` or `data/midi/`
  (and `data/annotations/artifacts/` in `--config` mode), with matching extensions
  regardless of case.
- Default `python main.py` runs immediately with sensible defaults (launching the
  GUI for video workflows and generating MIDI + JSON/TXT artifacts + HTML).
- Run `python main.py --config` for advanced workflows (including `4. Note-event
  JSON -> ASCII/HTML`) and detailed configuration prompts (output paths/names,
  video INI, JSON options, grouping tolerance, RH/LH split, render time step,
  wrapping width, or export formats).
- Video conversion opens the native **PySide6 calibration workspace**. Adjust
  the pins, sample the key colors, and choose **Export MIDI** (Q with the preview
  focused, or Ctrl+Enter). Annotation stages continue after successful export
  and closing the video workspace. Close-after-export is enabled by default.
- Existing output files ask for confirmation in interactive mode. Answering `n`
  preserves existing files and automatically saves with a numbered suffix
  (`_1`, `_2`, ...) instead of aborting. Downloaded videos with an existing title
  also receive a numbered suffix.
- Use `0` to exit/back out of file selection, `q` at prompts to cancel, or Ctrl+C
  to interrupt. Completed output paths are printed at the end.

The menu discovers inputs and chooses default outputs relative to the repository,
even when you launch `main.py` from another directory. Manually entered relative
paths can refer to your current directory or the repository.

### Video calibration workspace

Run `python main.py video` to open the desktop workspace, or pass a video path
directly. The preview supports silent playback, frame stepping, zoom and pan.
Settings appear in a resizable sidebar; advanced detection and output options
remain available in collapsed sections.

- Choose **Keyboard → Auto-place pins** on a clear frame. Check the first key
  and base octave, especially on cropped keyboards. Ctrl+Z restores your layout.
- Click a pin; Ctrl-click adds/removes pins; Shift-click selects a key range.
  Drag empty space for a rectangle selection, or Ctrl+A to select all pins.
- Drag the selection or use arrows to move it. Shift gives finer movement,
  Ctrl gives larger movement, and the toolbar sets the base pixel increment.
- Alt+wheel adjusts selected spacing; Shift+Alt+wheel makes smaller changes.
  Numeric X/Y/span fields, first/center/last anchors, rotation and row selection
  make regional and global adjustments precise without rebuilding the pins.
- Ctrl+wheel zooms; middle-drag pans; Fit and 100% set the view. Resizing and
  zooming do not change the engine's sample pixels.
- Select a color-map entry and choose **Pick from video** to sample its color.
  Ctrl+Z/Y undo and redo calibration/settings edits. F1 lists all shortcuts.

Existing INI profiles are supported and stored under `data/videos/configs/`.
Newly saved profiles record their fixed calibration dimensions. For old profiles
made in an automatically fitted window, use **Layout tools → Legacy coordinate
size** if their original window dimensions must be restored. Save defaults to a
per-video `data/videos/configs/<video>.ini`; Save As establishes the destination
for subsequent saves. The source video is never modified.

Conversion runs in a worker while the window remains responsive. **Stop and
save partial** flushes held notes and exports the processed portion; **Cancel**
discards the current conversion. See [the video workspace guide](video2midi/README.md)
for settings, shortcuts and compatibility details.

### Existing commands and noninteractive use

The shell launchers remain compatible and now forward to the central CLI. Their
existing project `.venv` / `venv` interpreter selection is retained. The original
module CLIs and their arguments remain available too.

```bash
python main.py full my-song.mkv
python main.py --config
python main.py video data/videos/my-song.mkv --output-midi data/midi/my-song.mid
python main.py annotations data/midi/my-song.mid --output data/annotations/artifacts/my-song.json
python main.py annotations data/annotations/artifacts/my-song.json --ascii data/annotations/artifacts/my-song.txt --html data/annotations/my-song.html

./run.sh https://www.youtube.com/watch?v=dQw4w9WgXcQ
./run.sh my-song
./run.sh my-song.mkv
```

`full` accepts a video path, filename/stem from `data/videos/`, or YouTube URL.
`video` and `annotations` forward the existing stage CLI arguments unchanged.
Noninteractive commands replace existing generated outputs, as the shell
launchers did; downloaded source videos remain protected by numbered names.
Use interactive mode for output overwrite confirmation. For the command summary,
run `python main.py --help`.

---

## Pipeline
```
YouTube URL / local video
        │
        ▼
  [ video2midi ]  →  data/midi/<stem>.mid
        │
        ▼
[ midi2annotations ] →  data/annotations/artifacts/<stem>.json
                        data/annotations/artifacts/<stem>.txt
                        data/annotations/<stem>.html
```

- YouTube downloads are handled by `yt-dlp` and saved to `data/videos/` as `.mkv` files
- `video2midi` is interactive — once you complete the MIDI capture step, the annotations stage runs automatically
- All outputs are organized under `data/` so nothing is hardcoded

---

## Credits

- [video2midi](https://github.com/svsdval/video2midi) by [@svsdval](https://github.com/svsdval)
- [PianoAnnotations](https://github.com/Jaynik-S/PianoAnnotations) by [@Jaynik-S](https://github.com/Jaynik-S)
