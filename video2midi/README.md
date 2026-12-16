# Video-to-MIDI desktop workspace

A native Windows calibration interface built with PySide6 Qt Widgets. It uses
OpenCV and the existing Synthesia-style color detector, note tracker and MIDI
writer. Playback is silent. Place pins automatically or adjust them by hand.

## Setup and launch

Use Python 3.10+ and an x64 Python environment on Windows. From the repository
root, install the full project requirements and launch its central CLI:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

Choose a video workflow to select a local file or YouTube URL. Downloads require
FFmpeg on PATH. The standalone workspace accepts the original module arguments:

```powershell
.\.venv\Scripts\python.exe -m video2midi.v2m
.\.venv\Scripts\python.exe -m video2midi.v2m data/videos/song.mp4 --config video2midi/.v2m.ini --output-midi data/midi/song.mid
```

An explicit output path is fixed in the workspace so pipeline staging stays
reliable. Without one, the workspace suggests `data/midi/<video>.mid` and avoids
replacing existing MIDI outputs. MIDI-only and annotation CLI commands continue
to work independently of opening the desktop interface.

## Calibrate and convert

1. Open a video and move to a useful frame with highlighted piano keys. Use the
   timeline, frame field, frame buttons or silent playback.
2. Choose **Keyboard → Auto-place pins** on a frame with a clear view of the
   keys. Check **First key**, **Base octave** and **Pin count**. To place pins
   manually, select all and drag, then use Alt+wheel to adjust the span.
3. Use individual selection, Ctrl-click or Shift-click to tune a pin or region.
   Drag or nudge with arrows; the toolbar controls the pixel increment and anchor.
   Numeric First X/Y and Span fields allow precise placement.
4. Select a color-map entry and choose **Pick from video**, then click a lit key.
   Set the MIDI channel for that color. Repeat for white/black note colors as
   required. Black RGB entries are disabled colors.
5. Set the base octave, sensitivity, output tempo and conversion range. Preview
   pins reflect the existing detector; sparks retain their separate preview
   and conversion policies. Hollow dashed pins indicate color matches filtered
   by the spark check. Frame indices start at zero; the range end is inclusive.
6. Save the calibration and choose **Export MIDI**. With Close after export
   enabled, the window closes after a successful export and the central launcher
   continues the requested downstream stages. With it disabled, close the window
   when ready to return to the terminal workflow.

Pin positions remain stable across resizing, sidebar movement, display scaling,
zoom and pan. Spacing and rotation transform existing adjustments. **Rebuild pin
layout** intentionally generates a new keyboard pattern; Undo restores the old
layout. The pattern fields in Layout tools apply when rebuilding.

### Automatic placement

Auto-place pauses playback and reads the displayed frame once. It uses the
repeating groups of two and three black keys to estimate spacing and fill
occasional gaps from lit or covered keys. It works best with a level keyboard
and at least two visible octaves. If the frame is unclear or pins are locked,
the current layout stays in place. Try a clearer frame or unlock pins with U.
Ctrl+Z restores the previous layout and pitch settings in one step.

The shape of the keys gives the first note name. The octave is estimated by
placing middle C near the center, so verify it for cropped or unusual ranges.
The app counts base octaves from MIDI 0. A full 88-key piano uses first key
**A** and base octave **1** (A0 through C8, MIDI 21–108). Older profiles
without `first_note` still start on C. Auto-placement leaves the color map
and per-pin reference colors unchanged. Recapture reference colors if the
sampling positions changed and you use that legacy option.

## Keyboard and mouse

Canvas shortcuts apply when the preview has focus. Text fields keep their normal
editing shortcuts.

| Action | Control |
| --- | --- |
| Select one / toggle / continuous key range | Click / Ctrl-click / Shift-click |
| Select rectangle / add rectangle | Drag empty space / Ctrl-drag |
| Select all pins | Ctrl+A |
| Move selected pins | Drag or arrow keys |
| Fine / coarse nudge | Shift ?0.1 / Ctrl ?10 |
| Selected horizontal spacing | Alt+wheel; Shift+Alt+wheel for finer steps |
| Zoom / pan | Ctrl+wheel / middle-drag |
| Frame backward / forward | Comma / period |
| Jump 100 frames backward / forward | Page Down / Page Up |
| First / last frame | Home / End |
| Play / pause | Space |
| Set start / end frame | S / E |
| Export MIDI | Q in preview, or Ctrl+Enter |
| Undo / redo | Ctrl+Z / Ctrl+Y |
| Save calibration / Save As | Ctrl+S or F2 / Ctrl+Shift+S |
| Load calibration | Ctrl+Shift+O or F3 |
| Cancel gesture or eyedropper | Escape |
| Shortcut reference | F1 |

During conversion, Space means **Stop and save partial**, and Escape means
**Cancel**. Partial export closes active notes at the boundary after the last
processed frame. Cancellation creates no output for the current conversion;
completed exports from earlier runs remain intact.

## Settings and compatibility

The shared startup profile is `video2midi/.v2m.ini`; `--config` selects another.
Save initially uses the per-video `<video>.ini`. Explicit Load or Save As selects
an active profile destination for subsequent Save operations. Saving is atomic;
unknown INI keys and sections survive, including when saving to another file.
Invalid loads leave the current calibration intact.

New metadata records the calibration reference width/height. Legacy `resize=1`
profiles retain their recorded dimensions and original sampling arithmetic.
Older `resize=0` profiles lack the automatically fitted window size: source video
dimensions are assumed. **Layout tools ? Legacy coordinate size** can restore
that original reference explicitly. Opening a profile does not rewrite it.

Advanced sections preserve per-color sensitivity, alternate unpressed reference
colors, per-pin offsets, sparks, neighboring-key suppression, minimum duration,
overlap, onset synchronization, grid snapping, MIDI formats, program changes,
forced two-channel splitting and per-channel exports. The split pin and lower
indices use MIDI channel 2; higher indices use channel 1, matching the original
converter. Tempo is expressed in BPM; video timing remains absolute source-frame
time. Trimming the range does not move notes to time zero.

Video decoding and conversion use separate worker-owned captures. Preview
requests are coalesced and its frame cache is bounded. Conversion processes every
frame independently of preview playback. Loading, seeking, worker errors and
output paths appear in the workspace; the launcher only continues after a
successful staged MIDI export.

## Development

`engine.py` performs conversion without importing a GUI framework. `calibration.py`
contains reference-space geometry and transforms. `prefs.py` and `settings.py`
provide session settings and backward-compatible INI APIs. `gui/` contains native
controls, the painted canvas and Qt worker controllers; `v2m.py` is an import-safe
CLI entrypoint. `transcription.py` and `midi.py` retain the existing recognition,
note tracking and MIDI generation logic.

Run the tests from the repository root with the same environment:

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Qt tests select an offscreen platform for automation. Native Windows rendering,
playback and DPI checks should also be performed when changing presentation or
worker scheduling. The original synthetic MIDI event baselines remain in the
regression suite; successful execution alone is insufficient proof of parity.

This converter originated from [svsdval/video2midi](https://github.com/svsdval/video2midi).
The original visual examples and installation screenshots remain in `docs/` as
historical reference.
