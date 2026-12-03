# Video-to-MIDI Detection Engine Handoff

## 1. Project Context & Overall Objective

Repository: `C:\Users\jay03\Jaynik\Projects\video2pianonotes`.

We are improving an existing video-to-MIDI application so it recognizes falling-note piano videos across solid colors, gradients, transparency, glow, particles, dark backgrounds and hollow/outlined bars. Every target has a visible keyboard; real piano performances with hands are outside scope. The PySide6 desktop GUI was already complete before this work.

The user first requested investigation, failure reproduction, benchmarks and an implementation plan without implementation. They subsequently **approved implementation and incremental local commits**, explicitly requiring the existing engine to remain selectable. The audit-only approval gate is superseded.

### Constraints to preserve

- Keep **Legacy selectable and the default**, including old/new profiles and profiles missing adaptive settings. Do not automatically promote Adaptive or silently migrate profiles.
- Preserve manual pin-based key calibration, compatible INI settings, existing GUI layout/gestures/undo/redo and conversion lifecycle. Automatic keyboard calibration is unnecessary.
- Preserve Video → MIDI → note-event JSON → piano annotation, including ASCII/HTML rendering, pitch/channel/program semantics and source timing.
- Improve recognition itself; fewer output notes, valid serialization or before/after parity alone do not establish accuracy.
- Generated MIDI files are compatibility artifacts, **not ground truth**. Use source-first visual references with explicit uncertainty, coverage and pitch origin.
- Prefer efficient OpenCV/NumPy techniques and existing dependencies. No per-song/pitch/time/palette exceptions, event-time suppression, speculative dependencies, learned-model downloads, audio transcription or unrelated GUI redesign.
- Keep original media, supplied profiles, references, outputs and unrelated/user work intact. No push, merge, deploy or destructive cleanup was authorized.
- Preserve unique ignored research evidence in `.superpowers/sdd/falling-note-detection/`; do not delete it under generic skill cleanup instructions.
- Computer Use was stopped with Escape during the earlier native GUI smoke. Do not resume it without user direction. Native save/undo smoke is incomplete; automated coverage exists.

**Current user instruction:** this handoff was requested as a stopping point. The persistent goal was cleared. Do not automatically resume work merely because this file describes remaining tasks; await the next user's instruction. This file was written from the conversation record without fresh shell inspection or test execution.

## 2. Session Summary & Key Decisions

### Investigation and sample identities

| Case | User video | Local source | Role |
|---|---|---|---|
| Lala | https://www.youtube.com/watch?v=D-X1CwyQLYo | `data/videos/lala.mkv` | Working conventional-style baseline |
| Agra | https://www.youtube.com/watch?v=sM2aD_tyEg4 | `data/videos/agra.mp4` | Failing colorful/glowing example; local clip roughly23seconds |
| Grenade | https://www.youtube.com/watch?v=4idiUM4SpUA | `data/videos/grenade.mp4` | Difficult hollow red bars and particles; recovered30second sample |

Source SHA-256 identities:

- Agra: `c5b4d1f81932f1ff66d2bfe09a4f303ecef9b1e220d3956d331b0236eb53aed0`.
- Lala: `9e7396e0dfc44270e6e88f8a9bfb213c00fd222dc8b37d85391779ed6e7a0dc2`.
- Grenade: `bfce560eafa6a23548f334c1d5e40a40b2df03c4b90e4806e43f91b08260a26d`,4203601bytes,1280×720,60000/1001fps,1799frames. The lost temporary clip was recovered byte-identically and also saved persistently in `data/videos`.

The original detector sampled one RGB pixel per calibrated key, assigned a palette channel, and tracked an active state per key. Actual failures included hollow bars with dark centers, weak black-key samples, channel flicker inside one note, lighting-driven durations, fragmented identity and wrong edge timing. Color tolerance alone could not solve these.

Original supplied profiles placed the visible first C1 pin at MIDI36. Accuracy clones explicitly use `octave=2`, first pin MIDI24. Compatibility runs retain historical settings. Never silently transpose an output or overwrite the original profiles.

Agra has694 actual frames and some nonzero indexed seeks return neighboring content. Lala has3491 actual versus3492 reported frames. Adaptive therefore decodes sequentially with validated presentation timestamps, actual EOF and a lookahead exclusive end boundary. Legacy seek/frame-FPS behavior remains unchanged for compatibility. Unsupported/nonmonotonic PTS fails explicitly rather than silently assuming CFR.

### Implemented architecture

1. `Calibration`/`DetectionRegion` translate existing manual geometry into source-space lanes, analysis band and a separate physical strike line, retaining original key indices when invalid pins are omitted.
2. `SpatialBarDetector` extracts palette-independent bright/dark/contrast proposals using morphology, component geometry, opposing edges, side/row support and appearance. Palette agreement optionally assigns channels; it does not establish presence.
3. `BarTracker` associates multiple physical bars per lane, estimates exposed edge trajectories, distinguishes ROI-clipped edges from observations, and infers leading/trailing strike crossings. Repeats are geometric identities, not color changes. Stops/reversals invalidate unsupported projections.
4. `AdaptiveSession` owns geometry, detector/tracker state, selected-range warm-up/clipping and raw `TimedNote` events. Minimum duration, dropping short notes, snapping and start synchronization are separate output policies.
5. Adaptive-only MIDI tick normalization coalesces indistinguishable same-tick attacks and truncates earlier overlapping same-channel/pitch voices at a distinct new attack, preventing unbalanced MIDIUtil streams. Raw recognition remains unchanged by this output policy; counts must be reported separately. Legacy writer construction/bytes remain intact.
6. Existing GUI controls expose engine selection, adaptive sensitivity and optional strike/top/bottom guides. Preview is explicitly **spatial/upcoming candidates**, not sounding temporal notes. Existing stale-response guards and bounded worker caches remain.

MIDI quantization detail: the established writer truncates onset and duration independently, then adds the two integer tick values. End error can approach two ticks. Do not impose a false one-tick endpoint bound or recover raw duration through floating end-minus-start subtraction. JSON does not preserve original MIDI channel directly; strict checking reconstructs instrument/program/pitch/time relationships.

### Task10 design evolution and ruled-out approaches

Grenade exposed a continuing physical identity problem: independently moving spray joins/occludes note rims, producing changing widths, fragments, missed caps and duplicate identities.

- Motion-aligned median images visually recovered bars but were **rejected as a final measurement source**: repeatedly reusing old pictures can make an old particle/glyph appear to move across new timestamps. A synthetic image is not a fresh motion measurement.
- The current experimental `MotionEvidence` keeps bounded original source ROIs/geometry and uses history only to guide **current-source cap/rail searches**. Current declared ceilings are0.75seconds,7samples and32MiB retained image/feature storage; check actual code before relying on them.
- `BarObservation` gained immutable default-false `top_occluded`/`bottom_occluded` fields and derived measured-edge properties. In-band occlusion differs from ROI clipping. Unknown caps cannot enter edge fits or length measurements. Metadata must survive copying/diagnostic roundtrip.
- Partials cannot seed identities. Ordinary current measurements precede partial-only fallback, then cover. A private retained tracker callback was tested, worsened source F1 and was removed; it is not approved for retention. Any future tracker context needs an explicit, justified immutable data flow.
- A freshly measured cap cannot independently renew two competing identities. Ownership uses actual same-kind cap geometry, not an onset-time merge rule. Curvature tolerance was grounded by an original-pixel rounded-cap fixture; preserve independent close-repeat/overlap controls.
- Matching previously ran before expiry cleanup and could revive an identity beyond the existing unexplained-missing deadline. The fix shares the existing `>=.2s`/exited/`_clipped_gap` eligibility semantics; it does not extend lifetimes.
- A ghost under full-band texture led to an evidence guard: cover may retain identity, but unsupported projected crossing needs last measured edge support near ROI exit. Preserve true clipped/long holds and stop/reversal behavior.
- The proposed rim classifier requires original measured ancestry and current undilated/unclosed foreground-material connectivity, with current contrast at both rails. No larger-box preference, height cutoff, morphological bridge or blanket gap closing is authorized.

### Reference policy

-169 additional source-only attacks were committed in Task9: Agra early38, Agra late56, Lala80–88seconds44, Grenade31. Releases/channels are unknown, so aggregate release/duration/repetition metrics stay unscored. Fully labeled earlier references retain their old scorer behavior.
- These169 are now development/regression data. Agra early overlaps seed/phrase labels; never blindly aggregate. Agra late has an attack-free15ms overlap with a prior window, but an unmatched prediction can still count twice if scores are pooled. Report windows separately or deduplicate labels and score the window union once.
- Grenade development coverage is all pitches in ordinals[602,650) and[666,896). The unresolved interval[650,666) is excluded **at every pitch**, not treated as negative truth.
- Source-only later Grenade validation has32attacks in[1010,1283),16widened brackets, unknown releases/channels. Root verified410images and adopted it before scoring. It remains private and unscored; do not let recognition implementers read its source/review/adoption trees before algorithm freeze and preservation of first predictions. It is a new passage of a seen video/style, not unseen-style evidence. Review was proposal-aware because a panel script exposed contacts.
- A separate source adjudication corrected development event018 from F4/MIDI65 to E4/MIDI64. Original reference SHA955e... remains unchanged; revision2 SHA`a47833bf8d34159a0c0f737c3130dfa07e83f8dacb53074130833b587986e96b` changes only that pitch plus metadata, preserving31events/onset intervals/selection. Initial/public scores happen to remain numerically identical; matching identities change. Do not credit reference correction as engine improvement.
- Fresh source reviewer initially made three pitch-index arithmetic errors, corrected against exact calibrated pin coordinates before comparison. Later clean-field zooms confirmed017/019/020 as independent short closed sprites rather than old trailing rims. Their crossing remains obscured; supplemental source bounds are754–761,770–778,787–794. These broader uncertainties are preserved in an addendum; operational original/revision2 timing intervals remain frozen. Any uncertainty-envelope evaluation must be separately versioned and applied to all compared algorithms.
- FFmpeg and OpenCV BGR normalization can differ. File/ordinal/PTS identity does not imply cross-decoder pixel equality.

## 3. Current State

### Branch, commits and verification

Last observed branch: `feat/adaptive-note-detection`.

Last committed HEAD: **`a0451522c637fc10b26306d23b941b3e351f75e9`**. Branch base: `098923356dc7ccc44bc64e163f3b3ce6e4891102`.

Accepted incremental commits:

| Commit | Stage |
|---|---|
| `ead8d4f` | Benchmark/scorer foundation |
| `4958cb5` | Black-key source references |
| `06d865e` | Spatial observer |
| `35ce17a` | Complete Agra phrase reference |
| `f262c0a` | Temporal tracking/adaptive conversion |
| `2e950ae9` | GUI mode selector and spatial diagnostics |
| `92fcf1bb` | Source clock, efficiency and MIDI integrity |
| `7102d8f0` |106 separated-window source events |
| `e1a89701` | Task6a recognition corrections |
| `51a8ba19` | Task6b body ownership/release cadence |
| `e1c35447` | Nullable/onset-only evaluation |
| `1290add0` | Exact observer efficiency optimization |
| `a0451522` | Task9 expanded source-only references |

Verified accepted snapshots, not claims about the current dirty recognizer:

- Exact legacy compatibility: archived Agra311/Lala460note outputs.
- Task6b actual Agra331/Lala381observed frames:67/63raw=MIDI=JSON, strict annotations, no normalization changes. Annotated development scores50/0/0Agra and56/0/0Lala for onset/joint/one-frame agreement. These do not verify all67/63notes as truth.
- Task7:784repository tests; honest unknown-release scoring and fully known report compatibility.
- Task8:800pathless repository tests passed46.46s; all712Agra/Lala frames preserved and paired270Grenade frames per version matched masks/tracks/raw/MIDI. Grenade52raw→51serialized was parity, not accuracy evidence.
- Task8 isolated720p observer throughput was only1.70–4.15fps;30fps target was unmet.
- Task9:102implementation focused tests,67independent reviewer tests, four JSONs byte-identical to adopted originals including staged CRLF bytes. For these files Git staging used per-command `core.autocrlf=false`; cached whitespace check used `core.whitespace=cr-at-eol`.

### Uncommitted Task10

Last observed dirty paths are exclusively:

```text
video2midi/detection/observations.py
video2midi/detection/session.py
video2midi/detection/tracking.py
video2midi/detection/motion.py                 # new
video2midi/tests/test_bar_tracking.py
video2midi/tests/test_motion_evidence.py       # new
```

**Task10 is not accepted, reviewed or committed.** Do not claim older green suites cover its latest bytes.

Actual public Grenade development runs, same original31reference and frozen calibration:

| Run | Onset TP/FP/FN | F1 | Raw→MIDI | Notes |
|---|---|---:|---|---|
| Clean initial1290add |20/62/11|0.354|104→104|26earlier durations truncated |
| `public-grenade-review1` |21/15/10|0.627|46→46|1duration truncated;133.83s instrumented |
| `public-grenade-dec2-singlecap-1` |25/19/6|0.667|57→57|7durations truncated;336.48s instrumented |

Both Task10 real runs checked all511actual ordered source BGR/PTS values and bound inputs before/after. Raw/MIDI scores agree; strict MIDI/JSON/ASCII/HTML and byte-exact raw reserialization passed. Root independently audited8artifacts/13archived code files. No coalescing/sub-tick drops explain these recognition errors. Revision2 pitch-corrected scores are numerically the same on these preserved runs.

Newer **candidate/tracker-only replay**, with curvature ownership and expiry-order fixes, is25/16/6(F1~0.694), one-frame16/25/15. This is not a new public conversion. Guarded code snapshot: `task10/dec2-owner-expiry-product-1-code/manifest.json`.

### Current failing frontier

- Earlier covering snapshot passed259tests. Later motion/tracker snapshot passed108tests. New real-pixel regressions remain intentionally red; there is no current whole-suite green claim.
- Initial attribution of an isolated duration loss to NMS was corrected by instrumentation: the helper returned at `if not active` after clutter left the ROI. Root approved a bounded ROI-open-body search cue using measured downward motion, two original same-body measurements, projected upper cap inside a present raw component and opposite cap past ROI. Projection activates a search only, never a measurement.
- That cue produced3passed/1failed on the targeted cases. The broader real spray + independently capped short-repeat case remains broken.
- Exact broader failure: true short-note ID4 retains length10 and source crossings~2.1105/2.2155s. Last validated upper cap150 is atn58/t1.933; lower edge is explicitly unknown. At n59 raw observer supplies bottom-ROI-clipped`x84,y148,w16,h14`, but helper discards it and returns none; n60/61are also discarded. ID4becomes missing at1.966 and closes before onset, producing no raw note. This is a validation/recovery failure before tracker expiration, not writer timing or proven wrong identity. See `dec2-short-repeat-loss-stages.json`.
- Source rim fragments remain: a tiny complete component can represent one cap of a larger partial body. Source n724/726 examples show tiny11×6bounds competing with a broad partial. Classification must preserve ancestry before lossy NMS, but this is separate from the activation-gate regression above.
- Proposed bounded classifier is experimental/unpromoted: current parent cap inside rim interval; at least two original fully measured ancestors with independent opposite cap beyond it; original signed foreground-material connectivity to one continuing rail plus independent current contrast at the other. Current Canny curves alone can be disconnected despite touching material. No dilation/closing/padding/artificial ROI cap may establish the connection. Independently capped short sprites must survive.
- Additional false classes include lateral/wrong-lane glow valleys, shallow rims/droplets, delayed reacquisition and competing identities. The original residual classification and source panels are in `task-10-report.md`/`review1-*`.
- Known earlier spatial limitations still need final triage: square filled body with contained full-width overprint loses23pixels in the observer; downstream MIDI effect unmeasured. A three-row gap with flanking bars lost the lower candidate on an earlier preimage. Do not silently claim these fixed.

### Worker/process state at stop

The most recent implementation owner was `/root/task10_recovery_dec2` on `gpt-6.1-sol/high`; it ended on a usage limit. Earlier `/root/outline_accuracy` and a source worker also hit limits. Do not force retries before checking actual current time/availability.

Known completed handles include92465/84965(actual public flows),95227(components),28191/81332/27249/85897/23420/39940(covering variants),43503(memo A/B),39081/45520/82216(cached comparisons). Handle42610was missing when polled; its completed guided result exists, but exact terminal exit was no longer retrievable. Never restart a job solely because a previous observation expired; inspect the same handle/process state first. No live process inventory was performed for writing this file.

## 4. Remaining Work — Ordered Checklist

- [ ] Await user instruction to resume; then inspect actual branch, six dirty files, agent/process/handle state and latest report. Do not repeat accepted stages or overwrite exploratory receipts. Existing Python environment is `.venv/Scripts/python.exe`; global Python is not the project test environment. Use explicit UTF-8 for text files on Windows.
- [ ] Resume the current physical-edge/identity correction as one product implementer. Fix the broader short-repeat loss at raw proposal → validation → identity → crossing boundaries. Preserve a supported clipped body without inventing new cap measurements or extending unexplained lifetimes.
- [ ] Finish isolated rim/body-ancestry classification before lossy proposal deduplication. Prove the classifier on real pixels, retain true short sprites/repeats/overlaps, stopped/reversed/individual-body motion, cuts, missing visibility, copied/serialized edge provenance and memory bounds. Do not claim the classifier fixed the separate activation branch.
- [ ] Preserve source-explained causal RED/GREEN and run covering tests after relevant changes. Use guarded cached raw-spatial+BGR comparisons to iterate; label candidate-only/tracker-only replays accurately. New outputs must be exclusive/revision-tagged.
- [ ] Resolve remaining actual Grenade misses/false attacks and timing pairs. Keep source references/tolerances/pins unchanged during comparisons; evaluate original and separately revised references consistently. Do not suppress a visible note because it was absent from an old label.
- [ ] Once a promising coherent result exists, run a fresh public Grenade flow with raw/MIDI scoring and strict downstream/source/input verification. The proposed difficult-style gate is onsetF1≥0.90, precision/recall≥0.85; conventional-style gateF1≥0.95. Do not revise targets to disguise regression. Actual current result fails them.
- [ ] Freeze/report exact implementation bytes and obtain Task10 independent spec/quality review. Follow scoped fix/rereview rules; preserve preimages. Root/controller must resolve cross-task verification gaps before acceptance.
- [ ] Run settled actual Agra/Lala regressions, retaining the50/56known development results, plus the four169-label passage evaluations as post-tuning development results. Verify raw→MIDI→JSON→ASCII/HTML, programs/channels/ticks, cancellation/partial/EOF/range behavior, immutable source frames, retained/derived memory and timing. The initial30fps target remains a measured limitation unless genuinely achieved.
- [ ] Run one settled **pathless whole-repository suite**, inspect final diff/staging and make the authorized local incremental commit. No current Task10/full-suite acceptance or commit exists.
- [ ] Only after algorithm freeze and preservation of first validation predictions, root scores private32attack reference. Do not expose it to recognition tuning beforehand. Preserve first-pass failures and call later tuned results development data. Keep within-video versus unseen-style claims distinct.
- [ ] Preserve final adopted reference/provenance fixtures as appropriate, including source correction/confidence addenda. Keep originals; avoid blind window aggregation. If an uncertainty-envelope evaluation is introduced, use a separate version and rescore all compared engines without attributing label changes to engine improvement.
- [ ] Complete final whole-branch review from`098923356dc7ccc44bc64e163f3b3ce6e4891102`, with one consolidated fix wave and one scoped rereview under the applied workflow. Triage deferred adjacent-float64 threshold regression, Agra window aggregation wording and known spatial ambiguities.
- [ ] Perform requirement-by-requirement completion audit against final actual evidence. Finish a consolidated external implementation report with working links, architecture, before/after metrics, error/duration limits, performance, exact tests/commits and exhaustive chronological **Rulings I made** with costs. Final user response should contain **Summary** and **Developer Breakdown**. Do not mark the overall goal achieved while accuracy/review/verification remains missing.

## 5. Key Files to Read First

Start in this order; do not read the enormous historical ledger as if every lower checkpoint were current:

1. **This file** — latest consolidated stopping point.
2. `.superpowers/sdd/falling-note-detection/task-10-brief.md` — requirements and approved scope/contract addenda.
3. `.superpowers/sdd/falling-note-detection/task-10-recovery-dec2.md` — recovery baseline and failed guided callback warning. Some later code results supersede its metric frontier.
4. `.superpowers/sdd/falling-note-detection/task-10-report.md` — durable diagnosis, failed prototypes, residual/source attribution and test evidence. Read recent messages reflected here if report lags.
5. `.superpowers/sdd/falling-note-detection/progress.md` — authorization, ownership, rulings and chronological receipts; newest checkpoints supersede lower ones. It may lag the last short-repeat finding in this handoff.
6. `.superpowers/sdd/falling-note-detection/completion-audit-current.md`, `plan.md`, `final-review-brief.md` — requirements/audit preparation and deferred review items; not completion proofs.
7. Active source: `video2midi/detection/{regions,observations,motion,tracking,session}.py`, `video2midi/engine.py`, `video2midi/video_clock.py`, `video2midi/transcription.py`, `video2midi/midi.py`.
8. Active tests: `video2midi/tests/test_motion_evidence.py`, `test_bar_tracking.py`, `test_spatial_observations.py`, `test_adaptive_conversion.py`, `test_midi_serialization.py`, `test_video_clock.py`; existing Qt/settings tests protect the GUI/defaults.
9. Benchmark tools/contracts: `tools/benchmark_detection.py`, `video2midi/evaluation.py`, `video2midi/tests/fixtures/detection/README.md` and committed reference/manifest JSONs. `.superpowers/.../stage4_downstream.py` is the strict research checker.
10. Primary immutable evidence: `.superpowers/sdd/falling-note-detection/reserved-first-pass/`, `task10/public-grenade-review1/`, `task10/public-grenade-dec2-singlecap-1/` and their sibling code archives. These include actual source/inputs/raw/MIDI/JSON/render verification.
11. Current debug evidence: `task10/dec2-short-repeat-loss-stages.json`, `dec2-open-body-cue-1.log`, `dec2-rim-repeat-red.log`, `dec2-owner-expiry-product-1/`, `dec2-owner-expiry-product-1-code/`, `dec2-source-cap-probe-1/` and causal/source logs referenced by the report. The open IDE tab `task6b_suite.py` is an older accepted-stage helper, not the current frontier.
12. Development-source adjudication: `source-adjudication-report.md`, `source-adjudication-followup.md`, and `source-adjudication-750-795/{revised-reference.json,revised-reference-adoption.json,confidence-followup-adoption.json}`. Old operational reference remains under`reserved-source-review/adopted-references/grenade_reference.json` and in committed fixtures.
13. **SEALED until permitted:** `future-grenade-source/`, `future-grenade-independent-review/`, `future-grenade-adopted/`. Private adopted reference SHA`3b78b6db8562d546d37510078fdc742e34ea12aa075109edfec3f4534d3d37ea`; prepared validation profile selects960..1320with warm-up840, source-only geometry unchanged. Do not inspect labels to tune recognition.
14. External report draft: `%TEMP%/video2pianonotes-adaptive-20261116/implementation-report.md`. It is chronological and incomplete, not final acceptance. Original audit snapshot is `.superpowers/sdd/falling-note-detection/design.md`; the older temporary audit `REPORT.md` was lost, so verify links instead of assuming it exists.

All paths/statuses above are recorded conversation evidence, not a fresh filesystem audit performed while creating this handoff. Source/test files and commands were deliberately untouched for this final handoff request.