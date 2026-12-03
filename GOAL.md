Goal: implement a reliable Video → MIDI engine for varied falling-note styles, while preserving **Legacy as selectable and default**, manual pins, the PySide6 GUI, and MIDI → JSON → annotations. Make incremental local commits.

**Thread-based handoff; no fresh commands or edits performed.** Branch: `feat/adaptive-note-detection`. Last committed HEAD: `a045152`.

## 1. Fully done and verified

- [x] Investigated original failures; established reproducible benchmarks and manually reviewed references. Generated MIDI remains compatibility evidence, **not ground truth**.
- [x] Implemented palette-independent spatial detection, temporal tracking, source timestamps/EOF handling, engine selection, calibration controls and spatial diagnostics.
- [x] Preserved exact legacy compatibility: **311 Agra / 460 Lala notes**, including archived output comparisons.
- [x] Accepted development results: **Agra 50/0/0 and Lala 56/0/0 TP/FP/FN**, including onset/joint timing checks and actual MIDI/JSON/ASCII/HTML flows. These cover annotated windows, not entire videos.
- [x] Task8 optimization committed as `1290add`: **800 repository tests passed**, exact comparison across 712 Agra/Lala frames and paired Grenade processing. Grenade parity was **not accuracy validation**.
- [x] Task9 committed as `a045152`: four byte-preserved fixtures containing **169 onset-only annotations**; 102 implementation and 67 independent-review focused tests passed.
- [x] Additional **32-attack Grenade validation reference** adopted and kept private/unscored. Review was proposal-aware, not blind.
- [x] Independent source adjudication corrected development event018 **F4/MIDI65 → E4/MIDI64** in a separate reference. Originals remain unchanged; three short sprites were subsequently confirmed as independent bodies.

## 2. Partially done or broken

- [ ] **Task10 remains uncommitted and unaccepted.** Six affected files:
  `observations.py`, `session.py`, `tracking.py`, new `motion.py`, `test_bar_tracking.py`, new `test_motion_evidence.py`.
- [ ] Latest verified **actual full Grenade conversion**: **25 TP / 19 FP / 6 FN**, F1 **0.667**, versus initial **20/62/11**. All 511 source frames/PTS matched; raw/MIDI scores agree; downstream checks passed. Still below the accuracy gate.
- [ ] Newer expiry/cap-ownership changes yield **25/16/6 only in cached candidate/tracker replay**. This is not a fresh conversion result.
- [ ] Earlier snapshots passed 259 covering tests and later 108 focused tests. **Current work contains a failing real-pixel short-repeat regression**, so those are not current all-green claims.
- [ ] Latest isolated loss: short-note ID4 has valid crossings near **2.1105/2.2155s**, but the helper discards raw ROI-clipped observations at **n59–61**. The track closes before onset and emits nothing. Fix validation/recovery, not writer policy or longer lifetimes.
- [ ] ROI-open search-cue repair passed three cases; the broader spray/short-repeat case remains red. Rim-ancestry classification remains experimental.
- [ ] Performance remains inadequate: the latest instrumented public flow took **336.48s**. The initial 720p/30 target is unmet.
- [ ] No Task10 independent review, settled multi-style acceptance, final repository suite, or final whole-branch review has completed.

## 3. Exact remaining tasks

- [ ] Recheck current worktree, workers and process handles before resuming; the last implementation worker hit a usage limit. Preserve existing snapshots/results.
- [ ] Fix the **n59–61 helper rejection**, tracing raw proposals → validated candidates → identities → crossings.
- [ ] Complete physical rim/body classification using original-source ancestry and current cap/rail support. Preserve genuine tiny notes, close repeats and overlaps; avoid height/time gates, fake measurements and blanket gap closing.
- [ ] Pass causal and covering regressions, then guarded cached full-source comparisons. Run a new actual Grenade conversion only after a promising, explained result.
- [ ] Obtain Task10 independent review; fix findings, then verify Agra/Lala regressions, all development passages, strict downstream output, cancellation, resources and the **full repository suite**.
- [ ] Commit the accepted stage locally. Keep Legacy default; do not push/deploy.
- [ ] Freeze the algorithm and preserve first predictions before scoring the **private 32-attack reference**. Keep original and revised-reference results distinct.
- [ ] Complete whole-branch review from `098923356dc7ccc44bc64e163f3b3ce6e4891102`, required fixes/rereview, completion audit and final implementation report.

Start with `.superpowers/sdd/falling-note-detection/task-10-brief.md`, `task-10-recovery-dec2.md`, `task-10-report.md`, and `progress.md`. This checklist supersedes older checkpoint prose where inconsistent.