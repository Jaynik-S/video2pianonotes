# Detection benchmark seed

Run from the repository root with the existing environment. The runner never downloads inputs. Every destination is under the caller's `--output-dir`, which must **not exist**, even as an empty directory. The runner atomically creates and reserves that directory before conversion; another invocation cannot reuse it or alter its MIDI/report. Choose a new path for each run without creating it first. Existing destinations and input/reference aliases remain rejected. If a run fails after reservation, use another new path for a retry; the runner does not remove partial outputs.

```powershell
# Compatibility: saved profile and archived MIDI, with raw exact-pitch seed scores.
.\.venv\Scripts\python.exe tools/benchmark_detection.py --case agra --predicted-midi data/midi/agra.mid --compatibility --output-dir "$env:TEMP\agra-compatibility"

# Recognition: explicitly correct first pin C1=MIDI24, preserving the original INI.
.\.venv\Scripts\python.exe tools/benchmark_detection.py --case agra --mode legacy --octave 2 --output-dir "$env:TEMP\agra-accuracy"

# Any independently annotated video/profile or already generated MIDI.
.\.venv\Scripts\python.exe tools/benchmark_detection.py --source source.avi --settings profile.ini --reference reference.json --output-dir "$env:TEMP\custom-benchmark"
.\.venv\Scripts\python.exe tools/benchmark_detection.py --predicted-midi result.mid --reference reference.json --output-dir "$env:TEMP\midi-benchmark"
```

`--case lala` and `--case agra` resolve the frozen assets relative to the repository and verify SHA-256 before running. Explicit experimental settings can be supplied with `--settings`; the original frozen profile is still checked. `--mode` sets `VideoSettings.detection_mode` when that field is available; older revisions accept only legacy conversion. Existing MIDI mode is a declaration recorded in the report, not proof of its origin. `--octave` only changes conversion settings and is rejected for existing MIDI.

The manifest includes the exact audit-copy identity for the third video, its URL, 0–30 second source section, re-encoding method, and nominal clock. Grenade has no default reference. `--case grenade` requires `--source` pointing to that exact external copy, `--settings`, and a separately reviewed `--reference`. A fresh download may have different bytes and is not interchangeable with the frozen audit copy. Do not treat the video of hands below the strike line as falling-bar reference material.

## Reference format

The two seed JSON files are examples. Times are absolute source seconds; frames are zero-based. `fps` sets the one-frame onset tolerance. The audited labels use actual image presentation timestamps after independent BGR pixel-hash matching of seek images against sequentially decoded frames. The fixture's `decoded_frame` identifies the reviewed image; `audit_requested_frame` and `audit_nominal_time` preserve the original audit request and frame/FPS time. The manifest records timestamp deviations and the `lala` reported-versus-decoded frame-count discrepancy. Legacy conversion still uses nominal frame/FPS timing, so that clock difference remains visible in measured errors.

Four audited `agra` snapshot seeks returned sequential frame requested+1 (75→76, 90→91, 108→109, 180→181); 300→300, and all `lala` indexes match. Timing-reference boundaries were corrected in the same way. The audit's raw classifier snapshot F1 of approximately 0.632 is **historical and superseded**, because requested-frame measurements did not describe the exact reviewed images. Corrected raw classifier counts are TP8/FP3/FN1 (F1 0.80). These are separate from exported-MIDI activity counts TP6/FP9/FN3 (F1 0.50), which are unchanged at the corrected image timestamps. Neither measurement constitutes complete note-event accuracy.

```json
{
  "fps": 30,
  "pitch_origin": {"first_pin_midi": 24, "first_pin_name": "C1"},
  "coverage": "Describe exactly which events/pitches/times were independently reviewed.",
  "events": [{"pitch": 60, "onset": [1.0, 1.033333333], "offset": [2.0, 2.033333333], "channel": 0}],
  "snapshots": [{"time": 1.5, "frame": 45, "pitches": [60]}]
}
```

Use identical interval endpoints for exact boundaries. Unknown channels should be omitted or `null`. Overlapping onset/offset uncertainty is valid if at least one positive-duration realization exists (`offset.upper > onset.lower`). Predictions must always have positive duration. Boundary errors are zero inside each interval and signed nearest-bound distance outside it. Feasible reference duration bounds are `[max(0, offset.lower - onset.upper), offset.upper - onset.lower]`; their midpoint determines offset tolerance, and duration error measures distance to those bounds.

Every event needs onset bounds. If the release is unknown, omit `offset` or set it to `null`. All labeled attacks count in onset and one-frame onset scores. If any reference offset is unknown, `events.boundary_coverage` counts onset labels (`onset`), known offsets (`offset_known`), and unknown offsets (`offset_unknown`). The aggregate `offset`, `offset_matches`, `offset_error_seconds`, `duration_error_seconds`, and `repetitions` fields are `null` because release coverage is incomplete. Individual onset matches carry offset and duration diagnostics when their reference offset is known. Those fields are `null` for matches with an unknown offset.

Without `event_selection`, **all supplied predicted events are scored** against the event references. Only use this for complete annotated coverage or a deliberately cropped prediction set; do not invent missing truth from an existing MIDI. The `agra` seed uses explicit `target_only` pitch/onset windows around one F4 event and two simultaneous Db5/Bb5 black-key targets. The `lala` reference has seven independently inspected events in `complete_windows` onset coverage `[3.15, 9.25]`, which includes **all pitches**: a spurious attack at another pitch inside the window counts as a false positive. Predictions outside the declared windows are excluded, with original input indices/counts recorded. Windows must cover each labeled onset interval plus onset tolerance. Target-recovery precision is not full-transcription precision and cannot diagnose arbitrary false attacks or octave substitutions elsewhere. Snapshot scoring still uses all predictions.

## Metrics and provenance

Onset matching is one-to-one at **exact MIDI pitch**, with tolerance `max(50 ms, 1/fps)`. Augmenting paths give maximum cardinality. Candidate ties use nearest interval error then reference input index; predictions are processed in input order. This is deterministic, not a claim of globally minimum timing error. The report includes a stricter one-frame onset score, unmatched indices, and matched timing-error distributions. Offset F1 uses an **independent maximum-cardinality joint matching**, with edges requiring both onset tolerance and offset tolerance `max(50 ms, 20% midpoint feasible duration)`; its explicit prediction/reference indices are `offset_matches`. It retains all event predictions/references in its denominator. Timing-error distributions and `matches[*].offset_correct` describe the chosen onset pairing, which can differ from the independent joint pairing; those flags do not determine offset F1. Channel accuracy uses only onset matches with a labeled reference channel; absent channel labels do not penalize note presence. Repeated-note merge/split overlap candidates are diagnostic flags, not causal classifications or extra matching rules. Coincident duplicate predictions remain false positives rather than split diagnoses.

Sustained snapshots independently compare active pitch sets (`start <= t < end`), collapse duplicate active pitches, and ignore channels. Their F1 and exact-snapshot fraction are **not event F1**. Both-empty event sets yield precision/recall/F1 1; otherwise a zero denominator yields 0. Absent reference categories are reported as `null`, not empty perfect scores.

`report.json` records effective recognized settings, explicit overrides, source/profile/reference/prediction hashes, canonical event hash, Git revision and dirty state, Python/package/platform versions, elapsed run time, operation/mode provenance, output identities, and coverage. Unknown INI sections are excluded from effective-settings serialization; the original profile SHA still identifies the whole file. A conflicting explicit first-pin profile marks the accuracy pitch contract ineligible; raw literal-pitch scores remain diagnostic. Without a supplied profile, existing MIDI calibration provenance is unverified. No score silently transposes or aligns predictions. MIDI parsing preserves actual channels and tempo, pairs repeated overlapping notes FIFO, ignores sustain controllers, and rejects dangling/zero-duration events and asynchronous type 2 files. Debug profiles are rejected because the application writes debug frames outside the selected output directory.

The audit's original saved profiles use octave 3 (first pin MIDI36), while their visible first pin is C1 (MIDI24). Its historical −12 normalization is recorded solely as provenance. Use the explicit octave-2 conversion override for accuracy. `--compatibility` compares original bytes and canonical parsed events against the archived local MIDI; preserving an old output does not prove recognition accuracy.

## Coverage limits

The original seed coverage comprised **12 selected single-reviewer sustained snapshots, three bounded Agra targets, and seven independently inspected bounded events from the first monophonic Synthesia phrase**. Those phrase boundaries were inspected frame by frame from visual strike/key-fill transitions, with source PTS and BGR hashes; MIDI was used only to locate approximate inspection windows. The original F4/snapshot/phrase labels still lack independent second review. Later sections describe the additional 13-event complete Agra phrase and the separate 50-event Agra and 56-event Lala complete windows, including their review limits. The latter passages supplied first-pass held-out evaluation and are now development/regression data after error analysis; they are not untouched validation for future tuning. Coverage remains narrow and does not establish whole-video accuracy, representative dense-polyphonic accuracy, unseen videos/styles, or adaptive release gates. Source/INI/MIDI binaries and audit images remain external; provenance includes the artifact names and hashes.

The added Agra Db5/Bb5 targets were reviewed independently against sequential source frames. Both attacks lie in frames 180..181. Db5 release retains the conservative union 184..187 of reviewer intervals 184..186 and 186..187; Bb5 release is 186..188. The fixture records exact source PTS, BGR hashes, contact-sheet/review hashes, and moderate release confidence. These are bounded visual labels with strike-glow uncertainty, not exact acoustic note releases. Earlier one-target Agra event scores describe the F4 target only; rerun reports for the expanded three-target set.

## Complete Agra phrase

`agra_phrase_reference.json` adds a separate **all-pitch onset window [2.30, 4.35]** with 13 visually reviewed attacks across seven pitches. It includes two voices, chords, short repeats and a held note. Every extra attack at any pitch inside the window counts as a false positive. Pre-window F3/C6 attacks and the later Bb5 attack are excluded; the final included C6 release remains bounded outside the selection window. The default Agra reference remains the original three-target file. Select the phrase explicitly:

```powershell
.\.venv\Scripts\python.exe tools/benchmark_detection.py --case agra --mode legacy --octave 2 --reference video2midi/tests/fixtures/detection/agra_phrase_reference.json --output-dir "$env:TEMP\agra-phrase-legacy"
```

Labels came from sequential source images, keyboard/bar pitch labels and visual strike crossings. Two model visual passes support the inventory; the second read the proposed labels before corroborating them. Root separately reviewed the inventory and selected detailed transitions. No generated MIDI or detector predictions supplied the labels. The fixture binds source/profile identities, raw BGR boundary-frame hashes, actual source PTS, inspection artifacts and provenance validation. Re-decoding verified all 694 source frames, the 101 recorded frame identities, 16 full PNGs, 13 unchanged lane crops and 23 supplied-grid frame identities; images/media stay external.

Glow-obscured edges retain visual uncertainty. F4 release combines the earlier frames 85..87 and phrase-review frames 84..86 into the conservative union **84..87**, approximately 100.207 ms wide. Other intervals span one or two source steps. The narrower F4 onset 79..80 lies within the earlier 79..81 interval. The old reference is unchanged. **F4 appears in both Agra datasets; do not naively aggregate their event counts or F1 scores.** Report each dataset separately or explicitly deduplicate that event.

This adds 2.05 seconds of complete-window coverage; it does not establish whole-video, broad polyphonic, held-out-style, acoustic-release or adaptive-promotion accuracy. Channels are unlabelled. Raw timing benchmarks should disable minimum-duration padding, snapping and start alignment in an explicit experimental profile; ordinary exported MIDI policies are a separate measurement.

## Accepted separated-window references

These two additional fixtures preserve the accepted Stage 4 source-only annotations byte-for-byte, including their original provenance and historical held-out descriptions:

| Explicit reference | Complete all-pitch onset window | Events | Distinct pitches | Window length |
|---|---|---:|---:|---:|
| `agra_heldout_reference.json` | [8.05, 15.90] seconds | 50 | 20 | 7.85 seconds |
| `lala_heldout_reference.json` | [39.98, 48.0] seconds | 56 | 22 | 8.02 seconds |

The 106 events were frozen before the first held-out predictions and scores. They were separate passages within the same videos, with source-first inventories, independent corroborating review after reading the proposals, and root review of selected source panels. The independent review was not blind annotation; root did not independently inventory every event. Subsequent error analysis and future tuning make these windows **development/regression data**. Future tuned results on them must not be described as untouched held-out validation or evidence of unseen-video/style accuracy. The filenames and embedded historical acceptance text are preserved to retain provenance.

Both windows count extra attacks at **any MIDI pitch** as false positives and retain full releases after the onset-window end: Agra through approximately 16.006413 seconds and Lala through 49.716 seconds. Agra's end is deliberately 15.90 rather than 16.0 because the next attack's exact membership is visually ambiguous. Lala's 39.98 start extends the requested 40.0 start into a source-verified gap to retain the scorer's 50 ms onset margin, without adding attacks. Carry-in bodies and later attacks remain excluded. These passages do not overlap the earlier complete-window references; the earlier F4 duplication warning still applies to the two older Agra references.

The files bind the frozen source identity, actual decoded-frame PTS and raw BGR endpoint hashes, candidate references, independent source/provenance checks, and independent/root review artifact hashes. They preserve source-dependent metadata shapes rather than normalizing or narrowing accepted intervals. Media, panels and review artifacts remain external; normal CI checks the embedded identities and consistency without decoding media or asserting that external files are present. Agra has 101 unique endpoint frames, Lala 87. Agra timing remains moderate confidence; Lala release brackets retain approximately 100–134 ms of glow uncertainty. No exact acoustic release, pedal or MIDI channel truth is asserted.

Default case references remain the original seed files. Select these references explicitly, for example:

```powershell
.\.venv\Scripts\python.exe tools/benchmark_detection.py --case agra --mode legacy --octave 2 --reference video2midi/tests/fixtures/detection/agra_heldout_reference.json --output-dir "$env:TEMP\agra-separated-window-legacy"
.\.venv\Scripts\python.exe tools/benchmark_detection.py --case lala --mode legacy --octave 2 --reference video2midi/tests/fixtures/detection/lala_heldout_reference.json --output-dir "$env:TEMP\lala-separated-window-legacy"
```

Use a new output destination on each run and explicit experimental settings for raw timing comparisons as described above. Fixture preservation does not change recognition behavior or promote the adaptive engine.

## Adopted reserved source-only attack references

The four fixtures preserve 169 visual source-only attacks with uncertain onset intervals and unknown releases and MIDI channels. They use first pin C1 (MIDI 24) and complete-window onset scoring. An extra attack at any pitch in a selected window counts as a false positive. Source windows are half-open.

| Explicit reference | Source window | Attacks |
|---|---|---:|
| `agra_early_reference.json` | [0, 7.85) seconds | 38 |
| `agra_late_reference.json` | [15.885, 23.15428552341506) seconds | 56 |
| `lala_80_88_reference.json` | [80, 88) seconds | 44 |
| `grenade_reference.json` | Source frame ordinals [602, 650) and [666, 896) | 31 |

Grenade excludes all pitches in ordinals [650, 666). The source review could not resolve a possible D4 attack there. Agra early overlaps the prior seed and phrase development references and needs event deduplication before aggregation. Agra late overlaps a development window by 15 ms in an attack-free guard, and its attack labels are distinct. Lala covers a new passage in an existing video. Grenade’s style and some source images had been inspected earlier, and these labels were withheld from the recognition implementation until the freeze.

Reviewers read the proposed labels before corroborating them against source images. The implementation was frozen before recognition implementers accessed the labels. The external report records those first-pass results. The references are now development and regression data for subsequent tuning. These passages support within-video evaluation. Unseen-video and unseen-style validation require separate evidence. The embedded pending-scoring status is historical, and this section gives the current status. Media and review artifacts remain external. Select the fixtures by passing their paths to `--reference`.
