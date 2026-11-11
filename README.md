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
│   ├── videos/        # input videos (local or downloaded from YouTube)
│   ├── midi/          # intermediate MIDI files
│   └── annotations/   # final annotation outputs
├── requirements.txt   # merged dependencies for the full pipeline
├── README.md
├── main.py            # central interactive CLI
├── workflows.py       # download and pipeline orchestration
└── run.sh             # compatibility launcher for the full pipeline
```

---

## Setup
```bash
python -m pip install -r requirements.txt
```

Use the Python environment where you installed these requirements. The Python
launcher and its child processes use the same interpreter. YouTube inputs also
require **FFmpeg on PATH** for MKV conversion.

---

## Usage

Start the interactive launcher:

```bash
python main.py
```

Choose a workflow:

```text
1. Full pipeline: video/URL -> piano annotations
2. Video/URL -> MIDI
3. MIDI -> piano annotations
4. Note-event JSON -> ASCII/HTML
0. Exit
```

- Select a discovered file by number, enter a file path, or paste a YouTube URL
  for either video workflow. Files are listed from `data/videos/`, `data/midi/`,
  or `data/annotations/`, with matching extensions regardless of case.
- Press Enter to accept defaults. Choose custom options to change output
  locations/names, the video INI, JSON options, grouping tolerance, RH/LH split,
  render time step, wrapping width, or export formats. MIDI workflows can also
  export JSON only.
- Video conversion still opens the existing calibration GUI. Adjust it as usual
  and press **Q** to convert; annotation stages then continue automatically for
  the full pipeline.
- Existing output files require confirmation in interactive mode. Downloaded
  videos with an existing title receive a numbered suffix instead of replacing
  a local video.
- Use `0` to exit/back out of file selection, `q` at prompts to cancel, or Ctrl+C
  to interrupt. Completed output paths are printed at the end.

The menu discovers inputs and chooses default outputs relative to the repository,
even when you launch `main.py` from another directory. Manually entered relative
paths can refer to your current directory or the repository.

### Existing commands and noninteractive use

The shell launchers remain compatible and now forward to the central CLI. Their
existing project `.venv` / `venv` interpreter selection is retained. The original
module CLIs and their arguments remain available too.

```bash
python main.py full my-song.mkv
python main.py video data/videos/my-song.mkv --output-midi data/midi/my-song.mid
python main.py annotations data/midi/my-song.mid --output data/annotations/my-song.json
python main.py annotations data/annotations/my-song.json --ascii data/annotations/my-song.txt --html data/annotations/my-song.html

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
[ midi2annotations ] →  data/annotations/<stem>.json
                        data/annotations/<stem>.txt
                        data/annotations/<stem>.html
```

- YouTube downloads are handled by `yt-dlp` and saved to `data/videos/` as `.mkv` files
- `video2midi` is interactive — once you complete the MIDI capture step, the annotations stage runs automatically
- All outputs are organized under `data/` so nothing is hardcoded

---

## Credits

- [video2midi](https://github.com/svsdval/video2midi) by [@svsdval](https://github.com/svsdval)
- [PianoAnnotations](https://github.com/Jaynik-S/PianoAnnotations) by [@Jaynik-S](https://github.com/Jaynik-S)
